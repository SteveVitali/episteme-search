"""The early measurement's load and benchmark on Postgres (M1.11 AC-1, AC-2; REQ-C2-29; spec Part 05 §5.12.2).

A small corpus (two chunks, two staging processes) is loaded into a migrated test database under the one-writer guard
(``tests/conftest.py``), so the loader's search rows must equal ``sync_search_rows``'s mirror at every commit. The
benchmark then runs end to end on it, with FakeVoyage in replay mode, and the report is built from its output.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import psycopg
import pytest
from es_eval import bench
from es_eval.synthetic import CHUNK, FUNCTION_WORDS, Corpus, corpus_hash, load, vocabulary
from psycopg.conninfo import make_conninfo

from es.ingest.texts import TSVECTOR_SQL, DocumentText, lexical_parts
from es.search import pipeline
from es.search.lexical import SqlLexicalRetriever, level_sql
from tests.support.database import Database
from tests.support.search import scalar

CORPUS = Corpus(documents=CHUNK + 1_200, seed=3)
# the instant the ages count back from: now, since the search window is the database clock's (90 days), so a fixed
# date would empty the window as the calendar moves on (the corpus hash does not depend on it)
ANCHOR = datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def loaded(db: Database) -> Any:
    return load(db.dsn, CORPUS, ANCHOR, log=lambda _: None)


def test_the_load_stores_the_corpus_as_the_publishing_code_would(db: Database, loaded: Any) -> None:
    assert loaded.corpus_hash == corpus_hash(CORPUS)  # two processes, one hash
    with db.connect() as conn:
        counts = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE listable AND code IS NOT NULL AND space_id = 1) FROM search_docs"
        ).fetchone()
        assert counts == (CORPUS.documents, CORPUS.documents)
        live = conn.execute("SELECT count(*), count(DISTINCT ingest_seq) FROM documents WHERE status = 'live'")
        assert live.fetchone() == (CORPUS.documents, CORPUS.documents)
        assert int(str(scalar(conn, "SELECT count(*) FROM lexeme_df"))) > 1_000
        assert conn.execute("SELECT to_regclass('synth_docs')").fetchone() == (None,)
        docs, vectors = CORPUS.chunk(1)
        for i in (0, 7, 1_199):
            doc = docs[i]
            text = DocumentText(doc.title, doc.description, doc.body, False)
            head, full = lexical_parts(text, head=True), lexical_parts(text, head=False)
            row = conn.execute(
                f"SELECT t.tsv_head = {TSVECTOR_SQL}, t.tsv = {TSVECTOR_SQL}, d.published_at, e.emb::text "  # noqa: S608
                "FROM search_text t JOIN documents d USING (document_id) JOIN doc_embeddings e USING (document_id) "
                "WHERE t.document_id = %s",
                [*head.params(), *full.params(), doc.document_id],
            ).fetchone()
            assert row is not None and row[0] and row[1]
            assert row[2] == ANCHOR - timedelta(seconds=doc.age_s)
            stored = np.array([float(x) for x in str(row[3]).strip("[]").split(",")], dtype=np.float16)
            assert np.array_equal(stored, vectors[i])
    with pytest.raises(RuntimeError, match="already holds documents"):
        load(db.dsn, CORPUS, ANCHOR, log=lambda _: None)


def test_the_english_configuration_keeps_every_pseudo_word_and_drops_every_function_word(db: Database) -> None:
    with db.connect() as conn:
        words = vocabulary()
        kept = conn.execute(
            "SELECT count(*) FROM unnest(%s::text[]) w "
            "WHERE to_tsvector('english', w)::text = quote_literal(w) || ':1'",
            [words],
        ).fetchone()
        assert kept == (len(words),)
        dropped = conn.execute("SELECT to_tsvector('english', %s)::text", [" ".join(FUNCTION_WORDS)]).fetchone()
        assert dropped == ("",)


def test_the_benchmark_runs_end_to_end_and_fills_the_report(db: Database, loaded: Any) -> None:
    """AC-2: every row of §5.12.2's "Measured" list, both passes, the match counts, the fallback counted."""
    measured = asyncio.run(
        bench.measure(db.dsn_as("es_api"), db.dsn, CORPUS, per_class=3, cold=3, evict="true", log=lambda _: None)
    )
    names = {(r["name"], r["pass"]) for r in measured["rows"]}
    for name in (
        "lexical leg, all classes",
        "lexical leg, 1-keyword",
        "lexical leg, 2-keyword",
        "lexical leg, 3-keyword",
        "dense leg, C = 200",
        "dense leg, C = 400",
        "dense leg, C = 1000",
        "both legs in parallel",
        "both legs in series",
        "hybrid steps 2-9, second connection free",
        "hybrid steps 2-9, no free connection",
    ):
        assert {(name, 1), (name, 2)} <= names
    rows = {r["name"]: r for r in measured["rows"] if r["pass"] == 2}
    assert rows["hybrid steps 2-9, no free connection"]["serial_count"] == 9  # every request took the fallback
    assert rows["both legs in parallel"]["n"] == 9  # every class, the one-keyword queries too
    assert rows["hybrid steps 2-9, second connection free"]["serial_count"] == 0
    assert all(r["p95_ms"] >= r["p50_ms"] > 0 for r in rows.values())
    assert measured["cold"]["evicted"] is True and measured["cold"]["n"] == 3  # the eviction command ran, then _ready
    assert {k: len(v) for k, v in measured["matched"].items()} == {"1": 3, "2": 3, "3": 3}
    assert all(m > 0 for values in measured["matched"].values() for m in values)  # every query matches something
    assert "search_docs" in measured["prewarmed"] and "search_text_tsv" in measured["prewarmed"]
    report = bench.build_report("2026-12-07", {"class": "test"}, {"documents": CORPUS.documents}, measured)
    assert report["passes_gate"] is False and set(report["match_counts"]) == {"1", "2", "3"}
    assert "passes no gate" in bench.render_markdown(
        report | {"corpus": {"documents": CORPUS.documents, "seed": 3, "corpus_hash": loaded.corpus_hash}}
    )


def test_the_parallel_row_runs_the_legs_at_once_on_two_connections(db: Database, loaded: Any) -> None:
    """Each fake leg takes 100 ms: in parallel the pair takes about 100 ms, and the dense leg runs on the second
    connection under the first one's imported snapshot; in series the times add."""
    seen: dict[str, Any] = {}

    async def leg(name: str, conn: Any) -> None:
        seen[name] = conn
        seen[name + "_snapshot"] = (await (await conn.execute("SELECT pg_current_snapshot()::text")).fetchone())[0]
        await asyncio.sleep(0.1)

    async def run() -> tuple[bench.Timed, bench.Timed]:
        async with await bench._conn(db.dsn_as("es_api")) as conn, await bench._conn(db.dsn_as("es_api")) as second:
            legs = bench._Legs(conn, second)
            legs.lexical.retrieve = lambda c, *_: leg("lexical", c)  # type: ignore[method-assign,assignment]
            legs.dense[200].retrieve = lambda c, *_, **__: leg("dense", c)  # type: ignore[method-assign,assignment]
            q = CORPUS.queries(2, 1)[0]
            together = await legs.both(q, parallel=True)
            assert seen["lexical"] is conn and seen["dense"] is second
            assert seen["lexical_snapshot"] == seen["dense_snapshot"]
            apart = await legs.both(q, parallel=False)
            return together, apart

    together, apart = asyncio.run(run())
    assert together.outcome == apart.outcome == "ok"
    assert 100 <= together.ms < 180 and apart.ms >= 200


def test_the_parallel_row_runs_the_products_leg_runner(db: Database, loaded: Any, monkeypatch: Any) -> None:
    """M1.11a AC-3: the row measures what a request does, through ``es.search.pipeline.parallel_legs`` (its import,
    its early end of the second transaction, its wait in a statement), never an import-gather-commit of its own."""
    calls: list[str] = []
    real = pipeline.parallel_legs

    async def spy(first: Any, second: Any, snapshot_id: str, lexical: Any, dense: Any) -> Any:
        calls.append(snapshot_id)
        return await real(first, second, snapshot_id, lexical, dense)

    monkeypatch.setattr(bench, "parallel_legs", spy)

    async def run() -> bench.Timed:
        async with await bench._conn(db.dsn_as("es_api")) as conn, await bench._conn(db.dsn_as("es_api")) as second:
            timed = await bench._Legs(conn, second).both(CORPUS.queries(1, 1)[0], parallel=True)
            assert second.info.transaction_status == conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
            return timed

    assert asyncio.run(run()).outcome == "ok" and len(calls) == 1


class Faults:
    """Chosen requests fail as a real run's could (M1.11a AC-1): a statement timeout raised by the server in the lexical
    leg (a ``QueryCanceled`` directly in the leg rows; the pipeline rows serve it ``semantic`` since Q-119, ADR-098),
    a connection the server ends (``pg_terminate_backend`` of the leg's own session), and, in the pipeline rows, a
    query the recorded fake cannot embed, which the pipeline serves ``lexical`` instead of ``hybrid``."""

    def __init__(self, timeout: str, ended: str) -> None:
        self.timeout, self.ended = timeout, ended
        self.real = SqlLexicalRetriever.retrieve

    async def retrieve(self, retriever: Any, conn: Any, q: str, filters: Any) -> Any:
        if q == self.timeout:
            await conn.execute("SET LOCAL statement_timeout = 50")
            await conn.execute("SELECT pg_sleep(1)")
        if q == self.ended:
            await conn.execute("SELECT pg_terminate_backend(pg_backend_pid())")
        return await self.real(retriever, conn, q, filters)


def test_measure_records_every_failure_as_an_outcome_and_replaces_an_ended_connection(
    db: Database, loaded: Any, monkeypatch: Any
) -> None:
    """Every row completes; each request is classified by its cause and counted with its share; the percentiles are
    given over the ok requests and over all; the ended connection is replaced, so the requests after it are ok; the
    report's JSON and Markdown carry the counts and the recommendations name the rows."""
    one = CORPUS.queries(1, 4)
    faults = Faults(timeout=one[0].text, ended=one[1].text)

    async def faulty(retriever: Any, *args: Any) -> Any:
        return await faults.retrieve(retriever, *args)

    monkeypatch.setattr(SqlLexicalRetriever, "retrieve", faulty)
    unembedded = CORPUS.queries(3, 4)[2].text
    real_replay = bench._replay

    def replay(queries: Any) -> Any:  # the recorded fake lacks one query: the pipeline serves it lexical
        return real_replay([q for q in queries if q.text != unembedded])

    monkeypatch.setattr(bench, "_replay", replay)
    measured = asyncio.run(
        bench.measure(db.dsn_as("es_api"), db.dsn, CORPUS, per_class=4, cold=2, evict=None, log=lambda _: None)
    )
    rows = {(r["name"], r["pass"]): r for r in measured["rows"]}
    for pass_no in (1, 2):
        lexical = rows[("lexical leg, 1-keyword", pass_no)]
        assert lexical["outcomes"] == {"ok": 2, "timeout": 1, "unavailable": 1, "refused": 0}
        assert lexical["causes"] == {"AdminShutdown": 1, "QueryCanceled": 1}
        assert lexical["shares"]["timeout"] == 0.25 and lexical["p95_ms"] is not None
        assert lexical["p95_all_ms"] >= lexical["p95_ms"]
        assert rows[("lexical leg, 2-keyword", pass_no)]["outcomes"]["ok"] == 4  # after the ended connection
        parallel = rows[("both legs in parallel", pass_no)]
        assert parallel["outcomes"] == {"ok": 10, "timeout": 1, "unavailable": 1, "refused": 0}
        for spare in ("second connection free", "no free connection"):
            hybrid = rows[(f"hybrid steps 2-9, {spare}", pass_no)]
            assert hybrid["outcomes"] == {
                "ok": 9,
                "timeout": 0,
                "unavailable": 1,
                "refused": 2,
            }  # Q-119: served semantic
            assert hybrid["causes"] == {"AdminShutdown": 1, "NotServed": 2}
    assert measured["replaced_connections"] >= 2  # the leg rows' first connection, at least once a pass
    assert {k: len(v) for k, v in measured["matched"].items()} == {"1": 2, "2": 4, "3": 4}
    assert len(measured["plans"]) >= 2 and all(p["outcome"] in bench.OUTCOMES for p in measured["plans"])
    report = bench.build_report("2026-12-08", {"class": "test"}, {"documents": CORPUS.documents}, measured)
    named = {(r["row"], r["pass"]) for r in report["recommendations"]["non_ok"]}
    assert ("lexical leg, 1-keyword", 1) in named and ("hybrid steps 2-9, no free connection", 2) in named
    markdown = bench.render_markdown(
        report | {"corpus": {"documents": CORPUS.documents, "seed": 3, "corpus_hash": loaded.corpus_hash}}
    )
    assert "| lexical leg, 1-keyword | 1 | 4 | 2 / 1 / 1 / 0 |" in markdown


def test_a_plan_that_outlives_the_statement_timeout_still_records_its_shape(
    db: Database, loaded: Any, monkeypatch: Any
) -> None:
    """The VM's capture runs as ``es_api``, whose statement timeout cancels an ``EXPLAIN ANALYZE`` of a level that
    runs past it; the plan chosen is then read with a plain ``EXPLAIN``, which does not execute it."""
    real = level_sql

    def slow(*args: Any, **kwargs: Any) -> str:  # 2 s when executed, nothing when only planned
        return real(*args, **kwargs).replace("WHERE tsv @@", "WHERE (SELECT true FROM pg_sleep(2)) AND tsv @@", 1)

    monkeypatch.setattr(bench, "level_sql", slow)
    dsn = make_conninfo(db.dsn_as("es_api"), options="-c statement_timeout=1000")
    [plan] = asyncio.run(bench._plans(dsn, [CORPUS.queries(1, 1)[0].text]))
    assert plan["outcome"] == "timeout" and plan["cause"] == "QueryCanceled"
    assert "Bitmap Index Scan:search_text_tsv" in plan["scans"]
