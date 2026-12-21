"""M1.10: ``eval-replay``'s measure step (``es-eval replay run``; spec Part 10 §10.12; ADR-039). The pure parts, the
constants and the command line are ``es_eval.replay``'s; this module drives the database and the shipped pipeline.

Order: a fresh evaluation database; ingest of the cached records (the product's ``ingest_file`` handler over a source
that reads the copy cache, S3 and S4 in process) and the embed stage on FakeVoyage in strict replay; ``VACUUM (FULL,
ANALYZE)``; the latency proxy; two passes; the Ask replay (``es_eval.askreplay``, M3.8); the filter invariants (rerank
off, so a filtered list needs no score the superset lacks); the teaser-only check; an injected suppression last (it
changes the corpus).
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg_pool import AsyncConnectionPool

from es.clock import Clock
from es.ops.copy_cache import CopyCache
from es.sources.ccnews.locator import LocatorEntry, read
from es.sources.port import Checkpoint, Discovered, Item, RecordPointer, WorkUnit
from es_eval import askreplay, gaterun, golden, recordings, replay, searchruns, writerside

__all__ = ["CachedRecords", "conclude", "measure", "summarize"]


class CachedRecords:
    """A CC-NEWS document source over the copy cache: one unit a WARC file, its slice records only, in offset order,
    through the same pre-filter and extractor as ``CcNewsSource`` (S3, S4), one checkpoint a file."""

    adapter_id = 1

    def __init__(self, cache: CopyCache, entries: Mapping[str, Sequence[LocatorEntry]], matcher: Any, extract: Any):
        self.cache, self.entries, self.matcher, self.extract = cache, entries, matcher, extract
        self.vids: set[str] = set()

    def scopes(self) -> list[str]:
        return [""]

    def discover(self, scope: str, cursor: dict[str, Any] | None, limit: int) -> Discovered:
        return Discovered([], dict(cursor or {}), truncated=False)

    def read(self, unit: WorkUnit) -> Iterator[Item]:
        from es.registry.hosts import PrefilterOutcome  # noqa: PLC0415
        from es.sources.ccnews.prefilter import Prefilter  # noqa: PLC0415
        from es.sources.ccnews.records import Extracted, from_capture  # noqa: PLC0415

        prefilter = Prefilter(self.matcher)
        pending, pointers = [], {}
        for entry in self.entries[unit.unit_key]:
            capture = read(self.cache, entry)  # refused past 97 days from its fetch (§11.4.4)
            outcome, row = prefilter.classify(capture)
            if outcome is PrefilterOutcome.ALLOWLISTED and row is not None:
                pending.append(from_capture(capture, capture.offset))
                pointers[capture.offset] = RecordPointer(capture.length, capture.record_id)
        vid = None
        if pending:
            batch = self.extract(pending)
            vid = batch.extraction_vid
            self.vids.add(vid)
            yield from (r.observation for r in batch.results if isinstance(r, Extracted))
        last = max((e.offset for e in self.entries[unit.unit_key]), default=0)
        yield Checkpoint({"next_seq": last + 1}, counters=dict(prefilter.counters()), done=True,
                         extraction_vid=vid, records=pointers)  # fmt: skip


_INGESTED_THROUGH = (
    "INSERT INTO instance_state (key, value) VALUES ('ingested_through', to_jsonb(%s::text)) "
    "ON CONFLICT (key) DO UPDATE SET value = excluded.value"
)


async def _ingest(dsn: str, cache: CopyCache, entries: Mapping[str, Sequence[LocatorEntry]], *,
                  header: Mapping[str, Any], client: Any, opt_out_at: str) -> dict[str, Any]:  # fmt: skip
    from es.ingest.embed import EmbedStage, make_embed_handler  # noqa: PLC0415
    from es.ingest.run import make_ingest_handler  # noqa: PLC0415
    from es.ingest.write import read_outlets  # noqa: PLC0415
    from es.ops.policy import parse_value, set_policy  # noqa: PLC0415
    from es.registry.hosts import HostMatcher  # noqa: PLC0415
    from es.sources.ccnews.adapter import production_pipeline, unit_of  # noqa: PLC0415
    from es.worker import queue  # noqa: PLC0415
    from es_eval import s1  # noqa: PLC0415
    from tests.support.pipeline import in_process_extract  # noqa: PLC0415

    pins = s1.Pins(str(header["commit"]), str(header["extraction_vid"]), int(header["registry_version"]),
                   int(header["space_id"]))  # fmt: skip
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(dsn, min_size=1, max_size=3, open=False,
                                                         kwargs={"autocommit": True})  # fmt: skip
    await pool.open()
    try:
        async with pool.connection() as conn:
            await s1._space_and_registry(conn, pins, None)
            # The opt-out M1.9's recordings were paid under (I-4: the embed stage reads it before any call), and S1's
            # ingested_through, from which recency measures age (ADR-039).
            opt_out = parse_value(s1.OPT_OUT_KEY, opt_out_at)
            why = "the opt-out the CI recordings were paid under (eval/reports/m1.9-ci-recordings.json)"
            await set_policy(conn, s1.OPT_OUT_KEY, opt_out, actor="eval-replay", reason=why)
            await conn.execute(_INGESTED_THROUGH, [replay.S1_INGESTED_THROUGH])
            outlets = await read_outlets(conn)
            for path in entries:
                row = await (await conn.execute("INSERT INTO ingest_files (adapter_id, path) VALUES (1, %s) "
                                                "RETURNING file_id", [path])).fetchone()  # fmt: skip
                if row is None:
                    raise RuntimeError(f"{path}: no ingest_files row")
                await queue.enqueue(conn, "ingest_file", path, payload={"file_id": int(row[0]), "path": path})
        source = CachedRecords(
            cache, entries, HostMatcher({d: o.rights for d, o in outlets.items()}), in_process_extract
        )

        async def source_factory(_conn: Any) -> CachedRecords:
            return source

        started = time.monotonic()
        files = await s1._drain(
            pool,
            "ingest_file",
            make_ingest_handler(source_factory, production_pipeline, unit_of),
            rerun="es-eval replay run",
        )
        ingest_s = time.monotonic() - started
        stage = EmbedStage(lambda: client)
        embeds = await s1._drain(
            pool, "embed", make_embed_handler(stage.client_factory, stage=stage), rerun="es-eval replay run"
        )
        return {"files": files, "embed_jobs": embeds, "vids": sorted(source.vids), "ingest_s": round(ingest_s, 1),
                "embed_s": round(time.monotonic() - started - ingest_s, 1)}  # fmt: skip
    finally:
        await pool.close()


class _RecordingCursor:
    def __init__(self, cursor: Any, seen: list[tuple[str, Any]]) -> None:
        self.cursor, self.seen = cursor, seen

    async def __aenter__(self) -> _RecordingCursor:
        await self.cursor.__aenter__()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.cursor.__aexit__(*exc)

    async def execute(self, statement: str, params: Any = None) -> Any:
        self.seen.append((statement, params))
        return await self.cursor.execute(statement, params)


class _Recorder:
    """A connection whose cursors note each statement the legs send (the latency proxy explains them)."""

    def __init__(self, conn: Any, seen: list[tuple[str, Any]]) -> None:
        self.conn, self.seen = conn, seen

    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)

    def cursor(self, *args: Any, **kwargs: Any) -> _RecordingCursor:
        return _RecordingCursor(self.conn.cursor(*args, **kwargs), self.seen)


class _Explained:
    def __init__(self, inner: Any, seen: list[tuple[str, Any]]) -> None:
        self.inner, self.seen = inner, seen

    async def retrieve(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        return await self.inner.retrieve(_Recorder(conn, self.seen), *args, **kwargs)


def _pipeline(pool: Any, client: Any, gate: Any, settings: Any, **legs: Any) -> Any:
    from es.search.pipeline import PoolConnections, SearchPipeline  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder, QueryEmbeddingCache  # noqa: PLC0415
    from es.search.rerank import Reranker  # noqa: PLC0415

    return SearchPipeline(
        PoolConnections(pool),
        QueryEmbedder(lambda: client, gate=gate, cache=QueryEmbeddingCache(max_entries=10_000, ttl_s=86_400.0)),
        Reranker(lambda: client, gate=gate, settings=settings.rerank),
        settings=settings,
        **legs,
    )


async def _explain(dsn: str, statements: Sequence[tuple[str, Any]]) -> list[dict[str, Any]]:
    """Each statement under ``EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`` as the API role, run twice: the second, warm
    reading is kept (the first sets hint bits and reads cold pages)."""
    shapes = []
    async with await psycopg.AsyncConnection.connect(replay.api_dsn(dsn), autocommit=True) as conn:
        for statement, params in statements:
            for _ in range(2):
                row = await (
                    await conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, params)
                ).fetchone()
            if row is None:
                raise RuntimeError("EXPLAIN returned no row")
            shapes.append(replay.plan_shape(row[0]))
    return shapes


async def _search_all(pipe: Any, queries: Sequence[tuple[str, str]], request: Any, names: Mapping[UUID, str]
                      ) -> tuple[dict[str, list[str]], Counter[str]]:  # fmt: skip
    ranked: dict[str, list[str]] = {}
    served: Counter[str] = Counter()
    for query_id, text in queries:
        result = await pipe.search(request(text))
        served[f"{result.served}{'+rerank' if result.reranked else ''}"] += 1
        ranked[query_id] = [names.get(i, str(i)) for i in result.ids]
    return ranked, served


async def measure(dsn: str, cache: CopyCache, clock: Clock) -> dict[str, Any]:  # noqa: PLR0915 -- the job, in order
    from es.config.search import load_search_settings  # noqa: PLC0415
    from es.search.dense import SqlDenseRetriever  # noqa: PLC0415
    from es.search.lexical import SqlLexicalRetriever  # noqa: PLC0415
    from es.search.pipeline import SearchRequest  # noqa: PLC0415
    from es.vendors.voyage import OptOutGate  # noqa: PLC0415
    from tests.fakes.voyage import FakeVoyage  # noqa: PLC0415

    started = time.monotonic()
    sliced, header, entries = replay._slice_and_rows()
    recorded = json.loads(replay.RECORDING_REPORT.read_text(encoding="utf-8"))
    opt_out_at = str(recorded["voyage_training_opt_out_at"])
    rerank = json.loads(recordings.RERANK.read_text(encoding="utf-8"))
    client = FakeVoyage(mode="replay", recordings=recordings.read_vectors(recordings.VECTORS), scores=rerank["scores"])
    report: dict[str, Any] = {"banner": golden.BANNER, "started": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                              "slice_sha256": searchruns.file_sha256(recordings.SLICE),
                              "failures": [], "annotations": []}  # fmt: skip
    fail: list[str] = report["failures"]
    target = replay.fresh_database(dsn, date.fromisoformat(str(header["first_day"])))
    report["ingest"] = await _ingest(target, cache, entries, header=header, client=client, opt_out_at=opt_out_at)
    keep = {k for keys in sliced["documents"].values() for k in keys}
    with psycopg.connect(target, autocommit=True) as conn:
        names = {UUID(str(i)): str(k) for i, k in conn.execute(
            "SELECT document_id, url_key FROM listable_documents").fetchall()}  # fmt: skip
        titles: dict[str, str] = dict(
            conn.execute(recordings._ANCHOR_TITLES, [[r["anchor"] for r in sliced["gs_k"]]]).fetchall()
        )
        # FULL rewrites every table and index compactly: the embed stage's updates, page pruning and autovacuum leave
        # free space where their timing puts it, which moves a small statement's shared buffers past 25% between two
        # fresh databases (35 against 25 read at M1.10); the latency proxy compares the plans, not that noise.
        conn.execute("VACUUM (FULL, ANALYZE)")
    if report["ingest"]["vids"] != [header["extraction_vid"]]:
        fail.append(f"extraction_vid {report['ingest']['vids']} is not S1's {header['extraction_vid']}: re-record")
    if set(names.values()) != keep:
        fail.append(f"listable documents: {len(set(names.values()) - keep)} outside the slice, "
                    f"{len(keep - set(names.values()))} of the slice missing")  # fmt: skip
    if client.misses:
        fail.append(f"unrecorded-call: {len(client.misses)} vector(s) while embedding")
    texts, grades = replay.gs_t_grades(sliced)
    queries = _queries(sliced, texts, titles)
    settings = load_search_settings()
    gate = OptOutGate()
    gate.observe(datetime.fromisoformat(opt_out_at))
    measured = time.monotonic()
    async with AsyncConnectionPool(replay.api_dsn(target), min_size=2, max_size=2, kwargs={"autocommit": True},
                                   open=False) as pool:  # fmt: skip
        await pool.wait()
        # The latency proxy (REQ-D3-24) before anything changes the corpus: the legs' statements, rerank off.
        unranked = replace(settings, rerank=replace(settings.rerank, rerank_enabled=False))
        plans: dict[str, list[dict[str, Any]]] = {}
        by_id = dict(queries)
        for query_id in replay.plan_query_ids(sliced):
            seen: list[tuple[str, Any]] = []
            legs = {"lexical": _Explained(SqlLexicalRetriever(settings.lexical), seen),
                    "dense": _Explained(SqlDenseRetriever(settings.dense), seen)}  # fmt: skip
            pipe = _pipeline(pool, client, gate, unranked, **legs)
            await pipe.search(SearchRequest(by_id[query_id], mode="hybrid"))
            plans[query_id] = await _explain(target, seen)
        report["plans"] = plans
        # Two passes (REQ-D3-21): rerank replayed; every search must be served hybrid and reranked. Each pass has its
        # own pipeline, so the second embeds its queries again instead of reading the first pass's cache. Rerank is on
        # here whatever the shipped default (off since M3.9's gate, ADR-058): the replay keeps the reranked path and
        # its recorded scores under test, against the baseline M1.10 read with it.
        reranked = replace(settings, rerank=replace(settings.rerank, rerank_enabled=True))
        passes, served = [], Counter[str]()
        for _ in range(2):
            shipped = _pipeline(pool, client, gate, reranked)
            ranked, counts = await _search_all(shipped, queries, lambda q: SearchRequest(q, mode="hybrid"), names)
            passes.append(ranked)
            served.update(counts)
        report["passes"] = {"identical_ranked_ids": passes[0] == passes[1], "served": dict(served),
                            "queries": len(queries)}  # fmt: skip
        if passes[0] != passes[1]:
            fail.append("the two passes' ranked ids differ")
        if served.get("hybrid+rerank", 0) != 2 * len(queries):
            fail.append(f"degraded searches: {dict(served)} (each must be served hybrid and reranked)")
        if client.misses:
            fail.append(f"unrecorded-call: {len(client.misses)} key(s) the recordings lack")
        report["metrics"] = replay.query_metrics(passes[0], grades, replay.gs_k_groups(sliced))
        replayed = await askreplay.tier2(replay.api_dsn(target), askreplay.read_recordings())
        report["asks"] = {"replayed": len(replayed.verdicts), "names": replayed.names}
        report["ask_replay"] = replayed
        # The filter invariants: sources, excluded sources and a date range, on every GS-T query, rerank off.
        report["invariants"] = {
            "filters": await _filters(pool, client, gate, unranked, queries=queries[:20], target=target)
        }
    report["invariants"]["teaser_only"] = _teasers(target)
    report["invariants"]["suppression"] = await _suppression(
        target, client, gate, unranked, queries=queries[:20], ranked=passes[0]
    )
    fail.extend(replay.invariant_failures(report["invariants"]))
    if client.misses:  # the invariant searches too: a miss anywhere fails
        fail.append(f"unrecorded-call: {len(client.misses)} key(s) the recordings lack, by the end of the run")
    report["search_s"] = round(time.monotonic() - measured, 1)
    report["measure_s"] = round(time.monotonic() - started, 1)  # the whole step: §10.12's limit counts from here
    report["finished"] = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    return report


def _queries(sliced: Mapping[str, Any], texts: Mapping[str, str], titles: Mapping[str, str]) -> list[tuple[str, str]]:
    """The 120 CI queries: GS-T's texts, then each GS-K query rebuilt from its anchor's materialized headline (the
    headline, or its rare keywords by position; §10.6: queries are computed, never written)."""
    queries = [(q, texts[q]) for q in sorted(texts)]
    for r in sorted(sliced["gs_k"], key=lambda r: r["item_id"]):
        if r["anchor"] not in titles:  # the listable check already failed; the query is left empty
            queries.append((r["item_id"], ""))
            continue
        title = str(titles[r["anchor"]])
        rare = gaterun.keywords_at(recordings._split_words(title), r["query_words"]) if r["query_words"] else ""
        queries.append((r["item_id"], title if r["mode"] == "headline" else rare))
    return queries


async def _suppression(target: str, client: Any, gate: Any, settings: Any, *, queries: Sequence[tuple[str, str]],
                       ranked: Mapping[str, Sequence[str]]) -> dict[str, Any]:  # fmt: skip
    """An injected suppression never ranks (§10.12 "Invariants"): each query's top document removed through the
    product's one write path (``apply_suppression``, basis ``policy``), then the queries again."""
    from es.db.suppressions import Scope, Suppression, apply_suppression  # noqa: PLC0415
    from es.domain.rights import SuppressionBasis, SuppressionEffect  # noqa: PLC0415
    from es.search.pipeline import SearchRequest  # noqa: PLC0415

    async with await psycopg.AsyncConnection.connect(replay.api_dsn(target), autocommit=True) as conn:
        names = {str(k): UUID(str(i)) for i, k in await (await conn.execute(
            "SELECT document_id, url_key FROM listable_documents")).fetchall()}  # fmt: skip
        removed = sorted({ranked[q][0] for q, _ in queries if ranked[q]})
        for key in removed:
            await apply_suppression(conn, Suppression(Scope.document(names[key]), SuppressionEffect.REMOVE,
                                                      SuppressionBasis.POLICY, "eval-replay", "invariant"))  # fmt: skip
    async with AsyncConnectionPool(replay.api_dsn(target), min_size=2, max_size=2, kwargs={"autocommit": True},
                                   open=False) as pool:  # fmt: skip
        await pool.wait()
        back = {v: k for k, v in names.items()}
        pipe = _pipeline(pool, client, gate, settings)
        after, served = await _search_all(pipe, queries, lambda q: SearchRequest(q, mode="hybrid"), back)
    return {"removed": len(removed), "ranked_after": sorted({k for r in after.values() for k in r} & set(removed)),
            "degraded": sum(n for mode, n in served.items() if mode != "hybrid")}  # fmt: skip


async def _filters(pool: Any, client: Any, gate: Any, settings: Any, *, queries: Sequence[tuple[str, str]],
                   target: str) -> dict[str, Any]:  # fmt: skip
    from es.search.pipeline import SearchRequest  # noqa: PLC0415

    pipe = _pipeline(pool, client, gate, settings)
    with psycopg.connect(target, autocommit=True) as conn:
        meta = {UUID(str(r[0])): (UUID(str(r[1])), r[2]) for r in conn.execute(
            "SELECT document_id, outlet_id, published_at FROM listable_documents").fetchall()}  # fmt: skip
    violations: list[str] = []
    checked = degraded = 0
    for query_id, text in queries:
        free = await pipe.search(SearchRequest(text, mode="hybrid"))
        degraded += f"{free.served}" != "hybrid"
        if not free.ids:
            continue
        outlet = meta[free.ids[0]][0]
        lo, hi = replay.window_bounds([meta[i][1] for i in free.ids])
        for f in (replay.Filter(f"{query_id} sources", sources=(outlet,)),
                  replay.Filter(f"{query_id} exclude", exclude_sources=(outlet,)),
                  replay.Filter(f"{query_id} dates", published_after=lo, published_before=hi)):  # fmt: skip
            got = await pipe.search(SearchRequest(text, mode="hybrid", sources=f.sources,
                                                  exclude_sources=f.exclude_sources,
                                                  published_after=f.published_after,
                                                  published_before=f.published_before))  # fmt: skip
            violations += replay.filter_violations(f, [(i, *meta[i]) for i in got.ids])
            checked += len(got.ids)
            degraded += f"{got.served}" != "hybrid"
    return {"requests": 3 * len(queries), "results_checked": checked, "degraded": degraded, "violations": violations}


def _teasers(target: str) -> dict[str, Any]:
    """Teaser-only documents carry no body tokens (§10.12 "Invariants"): no weight-D lexeme in either lexical vector
    and no stored body (Part 04, Q-33)."""
    with psycopg.connect(target, autocommit=True) as conn:
        row = conn.execute(writerside.TEASERS).fetchone()
    if row is None:
        raise RuntimeError("the teaser-only check returned no row")
    teasers, with_tokens, with_body = (int(x) for x in row)
    return {"teaser_only": teasers, "violations": with_tokens + with_body}


def conclude(
    report: dict[str, Any], *, write_baseline: bool, reason: str, clock: Clock, write_verdicts: bool = False
) -> bool:
    """Compare with ``baseline.json``, ``plans.json`` and the Ask verdict file (or write the named ones), add the time
    limit; True when it passes."""
    fail: list[str] = report["failures"]
    replayed: askreplay.Replayed = report.pop("ask_replay")
    fail.extend(replayed.failures)
    if report["measure_s"] > replay.MEASURE_LIMIT_S:
        fail.append(f"the measure steps took {report['measure_s']} s, past §10.12's {replay.MEASURE_LIMIT_S} s")
    if not write_verdicts:
        fail.extend(askreplay.compare(replayed, json.loads(askreplay.VERDICTS.read_text(encoding="utf-8"))))
    if fail and (write_baseline or write_verdicts):
        return False  # either is written only from a clean run
    if write_verdicts:
        askreplay.write_verdicts(replayed, clock, reason=reason)
        report["annotations"].append(f"ask_verdicts.json rewritten: {reason}")
    if write_baseline:
        provenance = {"written_at": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "reason": reason,
                      "slice_sha256": report["slice_sha256"], "commit": recordings._commit(replay.REPO),
                      "recordings": {"vectors_sha256": searchruns.file_sha256(recordings.VECTORS),
                                     "rerank_sha256": searchruns.file_sha256(recordings.RERANK)}}  # fmt: skip
        body = {"what": "eval-replay's baseline (§10.12 'Compare'): nDCG@10 a GS-T query over its committed grades, "
                "MRR@10 a GS-K query over its group, on the CI slice", **provenance, **report["metrics"]}  # fmt: skip
        replay.BASELINE.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        plans = {"what": "eval-replay's latency proxy (§10.12): node types and shared buffers a leg statement",
                 **provenance, "queries": report["plans"]}  # fmt: skip
        replay.PLANS.write_text(json.dumps(plans, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        report["annotations"].append(f"baseline.json and plans.json rewritten: {reason}")
        return True
    comparison = replay.compare(json.loads(replay.BASELINE.read_text(encoding="utf-8")), report["metrics"])
    fail.extend(comparison.failures)
    report["annotations"].extend(comparison.annotations)
    fail.extend(replay.compare_plans(json.loads(replay.PLANS.read_text(encoding="utf-8"))["queries"], report["plans"]))
    return not fail


def summarize(report: Mapping[str, Any], *, annotate: bool = False, summary: Path | None = None) -> None:
    """The job's log; under Actions (the Makefile passes ``--annotate`` and ``--summary $GITHUB_STEP_SUMMARY``), its
    annotations and step summary."""
    m = report.get("metrics", {})
    lines = [
        f"eval-replay: {'PASS' if not report['failures'] else 'FAIL'}",
        f"- ingest {report['ingest']['files']} files, {report['ingest']['embed_jobs']} embed jobs "
        f"({report['ingest']['ingest_s']} s + {report['ingest']['embed_s']} s); searches {report['search_s']} s; "
        f"the step {report['measure_s']} s (limit {replay.MEASURE_LIMIT_S} s)",
        f"- passes: {report.get('passes')}",
        f"- GS-T mean nDCG@10 {m.get('gs_t', {}).get('mean')}; GS-K MRR@10 {m.get('gs_k', {}).get('mean')}",
        f"- Ask replay: {report.get('asks')}",
        *(f"- failure: {f}" for f in report["failures"]),
        *(f"- note: {a}" for a in report["annotations"]),
    ]
    print("\n".join(lines))
    if annotate:
        for f in report["failures"]:
            print(f"::error title=eval-replay::{f}")
        for a in report["annotations"]:
            print(f"::notice title=eval-replay::{a}")
    if summary is not None:
        with summary.open("a", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
