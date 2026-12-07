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
import pytest
from es_eval import bench
from es_eval.synthetic import CHUNK, FUNCTION_WORDS, Corpus, corpus_hash, load, vocabulary

from es.ingest.texts import TSVECTOR_SQL, DocumentText, lexical_parts
from tests.support.database import Database
from tests.support.search import scalar

CORPUS = Corpus(documents=CHUNK + 1_200, seed=3)
ANCHOR = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)  # synthetic: the instant the ages count back from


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

    async def run() -> tuple[float, float]:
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
    assert 100 <= together < 180 and apart >= 200
