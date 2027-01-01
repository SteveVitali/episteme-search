"""The relevance pools' runs on S1 and Luna's judgments of the pools (spec Part 10 §10.8 "Pools and grades"; REQ-D3-06;
M1.9 pass 2, ADR-034).

- :data:`RUN_PLAN` is §10.8's five runs plus the uncollapsed top 10 (``es_eval.pools.RUNS``, ``UNCOLLAPSED``), each a
  configuration of the product's own pipeline (``es.search.pipeline``): ``lexical``; ``dense_exact``, the dense leg as
  an exact cosine scan over every stored vector of the space (:class:`ExactDenseRetriever`, no binary candidate stage);
  ``hybrid`` fused; ``hybrid_rerank``; ``production``, the shipped settings with their recency and rerank flag; and the
  fused hybrid with ``collapse_syndicated=false``. Every run but ``production`` holds recency neutral (floor 1).
- :func:`run_queries` runs each query through every configuration at S1's watermark, embedding the query once and
  sharing the vector across the runs (Voyage's vectors vary call to call, ADR-029), and returns each run's ranked
  ``url_key`` list (at most 100). Every Voyage call is a ``spend_calls`` row of the evaluation database (§5.1.3,
  step 11). A search that is not whole (:func:`whole`: served in another mode, or a rerank run that did not rerank)
  is never kept as its run's list: :class:`DegradedSearchError` names it and stops the runs, for the operator.
- :func:`judge_pools` sends each pooled document of each query to Luna once (``es_eval.pools.build_pool``: syndication
  copies inherit, denied documents never sent), 10 a call in a seeded random order, in one Batch through the vendor
  gate and the stop rule; a document the payload audit will not read for relevance (a denied or rights-restricted
  one) stays unjudged, and the condensed lists remove it. Before calibration the session is a calibration input
  (§10.8: Luna's grades of the reference pairs are what calibration compares), so its labels are provisional.

No article text is written by this module: runs and pools are ``url_key`` lists and grades.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from es.config.search import SearchSettings
from es.search.dense import DenseHit, DenseResult, RescoreTrace, search_docs_predicates
from es.search.lexical import LIST_LENGTH, LexicalFilters
from es.search.query_embedding import Mode, QueryVector
from es_eval import pools
from es_eval.audit import DEEP_DETAIL_WORDS, JUDGE_WORDS, AuthoredItem, DocumentView, relevance_payload
from es_eval.judges import JudgeCall, JudgeSession

__all__ = [
    "JUDGE_SCHEMA",
    "RELEVANCE_PROMPT",
    "RUN_PLAN",
    "DegradedSearchError",
    "ExactDenseRetriever",
    "Judged",
    "RunSpec",
    "judge_pools",
    "pool_queries",
    "run_queries",
    "settings_for",
    "slice_documents",
    "whole",
]

RELEVANCE_PROMPT = "rel-1"
JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["grades"],
    "properties": {"grades": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["document_id", "grade"],
        "properties": {"document_id": {"type": "string"}, "grade": {"type": "integer", "enum": [0, 1, 2, 3]}},
    }}},
}  # fmt: skip


@dataclass(frozen=True)
class RunSpec:
    mode: Mode  # the pipeline's mode: lexical, semantic or hybrid
    rerank: bool | None  # None: the shipped settings' flag
    recency: bool  # the shipped recency; False holds it neutral (floor 1)
    collapse: bool = True
    exact: bool = False  # the dense leg is the exact scan


RUN_PLAN: Mapping[str, RunSpec] = {
    "lexical": RunSpec("lexical", rerank=False, recency=False),
    "dense_exact": RunSpec("semantic", rerank=False, recency=False, exact=True),
    "hybrid": RunSpec("hybrid", rerank=False, recency=False),
    "hybrid_rerank": RunSpec("hybrid", rerank=True, recency=False),
    "production": RunSpec("hybrid", rerank=None, recency=True),
    pools.UNCOLLAPSED: RunSpec("hybrid", rerank=False, recency=False, collapse=False),
}
assert tuple(RUN_PLAN) == (*pools.RUNS, pools.UNCOLLAPSED)  # noqa: S101 -- §10.8's runs, in its order


def settings_for(spec: RunSpec, shipped: SearchSettings) -> SearchSettings:
    """The shipped settings with this run's rerank flag and recency (neutral: floor 1, every age weighs 1)."""
    rerank = shipped.rerank if spec.rerank is None else replace(shipped.rerank, rerank_enabled=spec.rerank)
    recency = shipped.recency if spec.recency else replace(shipped.recency, recency_floor=1.0)
    return replace(shipped, rerank=rerank, recency=recency)


# The exact scan: every listable document of the space with a vector, by cosine on its stored vector, under the same
# predicates as the launch leg (``es.search.dense``), with no candidate stage (the denominator of rho, §10.9).
_EXACT = """
SELECT s.document_id, s.syndication_group_id, s.is_group_canonical, s.published_at,
       1 - (e.emb <=> %(qv)s::halfvec(1024)) AS cos
FROM search_docs s JOIN doc_embeddings e USING (document_id)
WHERE s.listable AND s.space_id = %(space)s AND s.published_at >= %(lo)s{predicates}
ORDER BY e.emb <=> %(qv)s::halfvec(1024), s.document_id LIMIT {length}
"""


class ExactDenseRetriever:
    """The dense leg as an exact cosine scan (``dense_exact`` of §10.8; the denominator of rho, §10.9)."""

    async def retrieve(
        self, conn: psycopg.AsyncConnection[Any], query: QueryVector, filters: LexicalFilters, *,
        active_space_id: int | None,
    ) -> DenseResult:  # fmt: skip
        if query.space_id != active_space_id or filters.matches_nothing:
            return DenseResult(trace=RescoreTrace("dense.exact", 0, 0, ()))
        params = {"qv": query.literal(), "space": query.space_id, "lo": filters.lo, "hi": filters.published_before,
                  "src": list(filters.sources or ()), "ex": list(filters.exclude_sources)}  # fmt: skip
        sql = _EXACT.format(predicates=_qualified(filters), length=LIST_LENGTH)
        async with conn.cursor(row_factory=dict_row) as cur:
            rows = await (await cur.execute(sql, params)).fetchall()
        hits = tuple(DenseHit(r["document_id"], r["syndication_group_id"], r["is_group_canonical"], r["published_at"],
                              0, float(r["cos"])) for r in rows)  # fmt: skip
        return DenseResult(hits, RescoreTrace("dense.exact", 0, len(hits), tuple(h.document_id for h in hits)))


def _qualified(filters: LexicalFilters) -> str:
    """The launch leg's predicates on ``search_docs`` (``es.search.dense.search_docs_predicates``), qualified ``s.``."""
    predicates = search_docs_predicates(filters)
    for column in ("published_at", "outlet_id", "ai_input", "teaser_only"):
        predicates = predicates.replace(f" {column}", f" s.{column}").replace(f"({column}", f"(s.{column}")
    return predicates


@dataclass
class Runs:
    """Each run's ranked ``url_key`` lists by query id, and what the runs read and spent."""

    ranked: dict[str, dict[str, list[str]]] = field(default_factory=dict)  # run -> query id -> url_keys
    served: dict[str, dict[str, int]] = field(default_factory=dict)  # run -> served mode -> count
    watermarks: set[int] = field(default_factory=set)
    voyage_calls: dict[str, int] = field(default_factory=dict)
    voyage_tokens: int = 0
    reranked: dict[str, int] = field(default_factory=dict)  # run -> queries whose window was reranked


def fallbacks(
    runs: Runs, queries: int, plan: Mapping[str, RunSpec] = RUN_PLAN, shipped_rerank: bool = True
) -> list[str]:
    """Each run that did not run as planned: a query served in another mode (an embedding failure falls back to
    lexical), or a rerank run that skipped its rerank; pools built from such runs would be the wrong runs'."""
    wrong = []
    for name, spec in plan.items():
        off = {mode: n for mode, n in runs.served.get(name, {}).items() if mode != spec.mode}
        if off:
            wrong.append(f"{name}: {sum(off.values())} of {queries} queries served {sorted(off)}, not {spec.mode}")
        if (spec.rerank if spec.rerank is not None else shipped_rerank) and runs.reranked.get(name, 0) != queries:
            wrong.append(f"{name}: reranked {runs.reranked.get(name, 0)} of {queries} queries")
    return wrong


class DegradedSearchError(RuntimeError):
    """A search served in another mode than its run's, or a rerank run's search that did not rerank, after any
    retries: its list would score a configuration that did not run (OPEN FINDINGS 2027-01-01T10:03:49Z). The runs stop
    and the operator is asked."""

    def __init__(self, query_id: str, run: str, served: str, reranked: bool, *, mode: str, rerank: bool) -> None:
        self.query_id, self.run = query_id, run
        wanted = f"{mode}{', reranked' if rerank and mode != 'lexical' else ''}"
        got = f"{served}{', reranked' if reranked else ', not reranked'}"
        super().__init__(f"{run}: query {query_id} served {got}, not {wanted}; no list is kept for a degraded search, "
                         "so the runs stop: ask the operator")  # fmt: skip


def whole(served: str, reranked: bool, *, mode: str, rerank: bool) -> bool:
    """Whether a search ran as its run: served in the run's mode and, for a rerank run in a fused or dense mode,
    reranked. A lexical search reranks nothing, whatever the flag."""
    return served == mode and (not rerank or mode == "lexical" or reranked)


_URL_KEY_CHUNK = 1_000  # about 0.13 s a chunk on S1; 18,000 ids in one statement passed es_api's 5 s timeout
_URL_KEYS = "SELECT document_id, url_key FROM listable_documents WHERE document_id = ANY (%s::uuid[])"


async def _run_all(
    dsn_api: str,
    queries: Sequence[tuple[str, str]],
    pipeline_factory: Callable[[Any, SearchSettings, Any, RunSpec], Any],
    shipped: SearchSettings,
    plan: Mapping[str, RunSpec],
) -> Runs:
    from es.search.budget import SpendLedger  # noqa: PLC0415 -- the product's meter, read at run time
    from es.search.pipeline import PoolConnections, SearchRequest  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbeddingCache  # noqa: PLC0415

    runs = Runs({name: {} for name in plan}, {name: {} for name in plan})
    cache = QueryEmbeddingCache(max_entries=100_000, ttl_s=7 * 86_400.0)  # one vector a query, shared by every run
    async with AsyncConnectionPool(dsn_api, min_size=2, max_size=2, kwargs={"autocommit": True}, open=False) as pool:
        await pool.wait()
        connections = PoolConnections(pool)
        pipelines = {name: pipeline_factory(connections, settings_for(spec, shipped), cache, spec)
                     for name, spec in plan.items()}  # fmt: skip
        ledger = SpendLedger()
        rerank = {name: settings_for(spec, shipped).rerank.rerank_enabled for name, spec in plan.items()}
        for query_id, text in queries:
            for name, spec in plan.items():
                result = await pipelines[name].search(SearchRequest(text, mode=spec.mode, collapse=spec.collapse))
                await ledger.record(pool.connection, list(result.calls))  # paid, so metered, whether kept or not
                if not whole(result.served, result.reranked, mode=spec.mode, rerank=rerank[name]):
                    raise DegradedSearchError(query_id, name, result.served, result.reranked, mode=spec.mode,
                                              rerank=rerank[name])  # fmt: skip
                runs.watermarks.add(result.watermark)
                runs.served[name][result.served] = runs.served[name].get(result.served, 0) + 1
                runs.reranked[name] = runs.reranked.get(name, 0) + bool(result.reranked)
                for call in result.calls:
                    runs.voyage_calls[str(call.feature)] = runs.voyage_calls.get(str(call.feature), 0) + 1
                    runs.voyage_tokens += call.tokens
                runs.ranked[name][query_id] = [str(i) for i in result.ids]
        ids = sorted({i for lists in runs.ranked.values() for ranked in lists.values() for i in ranked})
        rows = []
        async with pool.connection() as conn:  # in chunks: one array of every id outlasts the API role's timeout
            for start in range(0, len(ids), _URL_KEY_CHUNK):
                rows += await (await conn.execute(_URL_KEYS, [ids[start : start + _URL_KEY_CHUNK]])).fetchall()
    keys = {str(row[0]): str(row[1]) for row in rows}
    runs.ranked = {name: {q: [keys[i] for i in ranked] for q, ranked in lists.items()}
                   for name, lists in runs.ranked.items()}  # fmt: skip
    return runs


def run_queries(
    dsn_api: str,
    queries: Sequence[tuple[str, str]],
    pipeline_factory: Callable[[Any, SearchSettings, Any, RunSpec], Any],
    shipped: SearchSettings,
    plan: Mapping[str, RunSpec] = RUN_PLAN,
) -> Runs:
    """Every (query id, query text) through every run of ``plan`` (``pipeline_factory(connections, settings, cache,
    spec)`` builds each run's pipeline; the shared ``cache`` makes one embedding a query)."""
    return asyncio.run(_run_all(dsn_api, queries, pipeline_factory, shipped, plan))


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---- pools and Luna's judgments ----------------------------------------------------------------------------------


def pool_queries(
    ranked: Mapping[str, Mapping[str, Sequence[str]]], members: Mapping[str, pools.Member]
) -> dict[str, pools.Pool]:
    """Each query's pool from its runs (``es_eval.pools.build_pool``)."""
    queries = sorted({q for lists in ranked.values() for q in lists})
    return {q: pools.build_pool(q, {name: lists.get(q, []) for name, lists in ranked.items()}, members)
            for q in queries}  # fmt: skip


@dataclass
class Judged:
    """Luna's grades by query id and ``url_key``, the documents left unjudged because the audit would not read them,
    and the session's report."""

    grades: dict[str, dict[str, int]] = field(default_factory=dict)
    unreadable: dict[str, list[str]] = field(default_factory=dict)
    failed_calls: int = 0
    sessions: list[dict[str, Any]] = field(default_factory=list)


def judge_words(item: Mapping[str, Any]) -> int:
    """The judge view's body length for an item (§10.8 "Judge view"): 2,000 words for a deep-detail query."""
    return DEEP_DETAIL_WORDS if "deep-detail" in item.get("tags", ()) else JUDGE_WORDS


def authored(item: Mapping[str, Any]) -> AuthoredItem:
    """A golden query as the judge and the reference sessions read it: its text and what counts as relevant."""
    return AuthoredItem(str(item["item_id"]), f"{item['text']}\nWhat counts as relevant: {item['narrative']}")


def _grades(call: JudgeCall, wanted: Sequence[UUID]) -> dict[UUID, int] | None:
    """The call's grades when they grade each of its documents exactly once, else None (a failed call)."""
    graded = [(str(g.get("document_id")), g.get("grade")) for g in call.output.get("grades", [])]
    if sorted(d for d, _g in graded) != sorted(str(i) for i in wanted):
        return None
    if any(grade not in (0, 1, 2, 3) for _d, grade in graded):
        return None
    by_id = {str(i): i for i in wanted}
    return {by_id[d]: int(g) for d, g in graded}


def judge_pools(
    items: Mapping[str, Mapping[str, Any]],
    pooled: Mapping[str, pools.Pool],
    read_views: Callable[[Sequence[str]], Mapping[str, DocumentView]],
    open_judge: Callable[[int], JudgeSession],
    *,
    seed: int,
    done: Mapping[str, Mapping[str, int]] | None = None,
    rounds: int = 2,
    save: Callable[[Judged], None] | None = None,
) -> Judged:
    """Luna's grades of every pool's judge list, 10 documents a call in a seeded order (``pools.judge_calls``), each
    round one Batch session (``open_judge(calls)``); calls that fail are sent again in the next round, at most
    ``rounds`` rounds. ``read_views(url_keys)`` returns the audited relevance views by ``url_key`` (a document it does
    not return is unreadable: never sent, unjudged). ``done`` holds grades already paid for; they are not sent again.
    ``save(judged)`` runs after every round, and after a round that raised, so no paid grade is lost."""
    judged = Judged({q: dict(g) for q, g in (done or {}).items()})
    pending: list[tuple[str, list[str]]] = []
    views: dict[str, DocumentView] = {}
    for query_id, pool in sorted(pooled.items()):
        have = judged.grades.get(query_id, {})
        todo = [key for key in pool.judge if key not in have]
        if not todo:
            continue
        read = dict(read_views(todo))
        for key in [key for key in todo if key not in read]:
            stand_in = _promote(pool, key, read_views)
            if stand_in is not None:
                read[stand_in[0]] = stand_in[1]
                todo[todo.index(key)] = stand_in[0]
        views.update(read)
        missing = sorted(key for key in todo if key not in read)
        if missing:
            judged.unreadable[query_id] = missing
        readable = [key for key in todo if key in read]
        pending += [(query_id, call) for call in pools.judge_calls(readable, seed=_query_seed(seed, query_id))]
    for _round in range(rounds):
        if not pending:
            break
        session = open_judge(len(pending))
        payloads = [relevance_payload(session.prompt, authored(items[q]), [views[k] for k in call],
                                      words=judge_words(items[q])) for q, call in pending]  # fmt: skip
        try:
            session.judge_batch(payloads)
        finally:  # a Batch that fails or overruns has still settled (and billed) what it answered: keep those grades
            judged.sessions.append(session.report())
            pending = _apply(judged, session, pending, views)
            if save is not None:
                save(judged)
    judged.failed_calls = len(pending)
    return judged


def _promote(
    pool: pools.Pool, member: str, read_views: Callable[[Sequence[str]], Mapping[str, DocumentView]]
) -> tuple[str, DocumentView] | None:
    """An unreadable judged member's first readable copy, in pool order, judged in its place: the member and its other
    copies inherit the copy's grade (§10.8 "Copies"), so a group is not left unjudged for one restricted member."""
    copies = [copy for copy, rep in pool.copies.items() if rep == member]
    read = read_views(copies) if copies else {}
    stand_in = next((copy for copy in copies if copy in read), None)
    if stand_in is None:
        return None
    pool.judge[pool.judge.index(member)] = stand_in
    del pool.copies[stand_in]
    for copy in copies:
        if copy != stand_in:
            pool.copies[copy] = stand_in
    pool.copies[member] = stand_in
    pool._rep.update({group: stand_in for group, rep in pool._rep.items() if rep == member})
    return stand_in, read[stand_in]


def _apply(
    judged: Judged, session: JudgeSession, pending: Sequence[tuple[str, list[str]]], views: Mapping[str, DocumentView]
) -> list[tuple[str, list[str]]]:
    """Record the grades of every settled call of ``session`` (its batch's custom ids, in ``pending`` order); return
    the calls that failed or were not answered, to send again."""
    answered = {call.custom_id: call for call in session.calls}
    first = _first_index(session, len(pending))
    retry: list[tuple[str, list[str]]] = []
    for n, (query_id, call_keys) in enumerate(pending):
        call = answered.get(f"{session.run_id}-{first + n}")
        grades = _grades(call, [views[k].document_id for k in call_keys]) if call is not None else None
        if grades is None:
            retry.append((query_id, call_keys))
            continue
        by_id = {views[k].document_id: k for k in call_keys}
        judged.grades.setdefault(query_id, {}).update({by_id[i]: g for i, g in grades.items()})
    return retry


def _first_index(session: JudgeSession, n: int) -> int:
    """The index of a batch's first custom id (``<run_id>-<k>``, counted from 1 over the session's calls)."""
    return session._sent - n + 1


def _query_seed(seed: int, query_id: str) -> int:
    return int(hashlib.sha256(f"{seed}:{query_id}".encode()).hexdigest()[:12], 16)


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    """Written whole or not at all (a temporary file renamed over ``path``): an interrupt never truncates grades."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.part")
    partial.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
    partial.replace(path)


# ---- the reference slice (§10.8 "Reference labeling") -------------------------------------------------------------

SLICE_DOCUMENTS = 18  # §10.8: about 18 documents a query (top 10 of the fused and reranked runs, plus pool tail)
SLICE_TOP = 10


def slice_documents(
    pool: pools.Pool,
    ranked: Mapping[str, Sequence[str]],
    graded: Mapping[str, int],
    *,
    seed: int,
    n: int = SLICE_DOCUMENTS,
) -> list[str]:
    """One reference query's documents: the top 10 of ``hybrid`` and of ``hybrid_rerank`` (a copy stands for its judged
    member), all of them even past ``n`` (§10.9's corrected Δ is computed on the same documents for both models), then
    the pool's other judged documents in a seeded order, to ``n``. Only documents Luna graded are
    taken, so every reference pair has Luna's grade to compare (denied and unreadable documents never are)."""
    chosen: list[str] = []
    for name in ("hybrid", "hybrid_rerank"):
        for key in ranked.get(name, [])[:SLICE_TOP]:
            member = pool.copies.get(key, key)
            if member in graded and member not in chosen:
                chosen.append(member)
    tail = sorted(key for key in pool.judge if key in graded and key not in chosen)
    random.Random(f"{seed}:{pool.query_id}:tail").shuffle(tail)  # noqa: S311 -- a seeded sample, not a secret
    return chosen + tail[: max(0, n - len(chosen))]  # the whole top-10 union: §10.9's Δ condenses to these
