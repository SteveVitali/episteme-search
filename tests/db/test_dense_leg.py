"""The dense leg on Postgres (M1.5 AC-3, AC-5; REQ-A3-07, REQ-C2-08, REQ-A3-06; spec Part 05 §5.3.1, §5.3.5).

The corpus is synthetic: live documents from ``tests/db/search_rows.bulk`` with seeded random unit vectors stored as
§3.10's publication batch stores them (``doc_embeddings.emb`` and ``search_docs.code``), some without a vector, some in
a second space. The reference is a numpy brute force of §5.3.5 over the same float16 vectors: the exact Hamming top C
(ties by ``document_id``) under the filters, rescored by cosine (ties by ``document_id``), at most 200.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import numpy as np
import psycopg
import pytest
from hypothesis import HealthCheck, given, seed, settings
from hypothesis import strategies as st

from es.config.search import DenseSettings
from es.search.dense import DenseResult, SpaceRefusedError, SqlDenseRetriever, scan_sql
from es.search.lexical import LexicalFilters
from es.search.query_embedding import QueryVector
from es.vendors.voyage import DIMENSION
from tests.db.jobs import connect
from tests.db.search_rows import bulk, outlet
from tests.support.database import Database
from tests.support.pipeline import run

type Conn = psycopg.Connection[Any]

SPACE_2 = (
    "INSERT INTO embedding_spaces (space_id, provider, model, dimension, output_dtype, input_template_version, digest) "
    "VALUES (2, 'voyage', 'other-model', 1024, 'float', 'v2', '\\x02') ON CONFLICT DO NOTHING"
)


def unit(rng: np.random.Generator) -> np.ndarray:
    v = rng.standard_normal(DIMENSION)
    return (v / np.linalg.norm(v)).astype(np.float16)


def literal(v: np.ndarray) -> str:
    return "[" + ",".join(repr(float(x)) for x in v) + "]"


@dataclass
class Row:
    document_id: UUID
    outlet_id: UUID
    published_at: datetime
    ai_input: bool
    teaser_only: bool
    space_id: int | None
    vector: np.ndarray | None


@dataclass
class Corpus:
    rows: list[Row]
    outlets: list[UUID]
    now: datetime
    window_start: datetime


def build(conn: Conn, corpus_seed: int, per_outlet: int = 110) -> Corpus:
    """Three outlets of ``per_outlet`` live documents an hour apart; 5% without a vector, 5% in space 2, 15% not AI
    eligible (denied or teaser-only)."""
    rng, gen = random.Random(corpus_seed), np.random.default_rng(corpus_seed)  # noqa: S311 -- a seeded fixture
    now, window_start = conn.execute("SELECT now(), now() - (SELECT search_window())").fetchone()  # type: ignore[misc]
    conn.execute(SPACE_2)
    outlets = [outlet(conn, f"dense{corpus_seed}-{i}.example") for i in range(3)]
    for i, o in enumerate(outlets):
        bulk(conn, o, per_outlet, title=f"Dense {i}", newest=now - timedelta(minutes=i * 17), step_seconds=3600)
    rows: list[Row] = []
    for doc_id, outlet_id, published_at in conn.execute(
        "SELECT document_id, outlet_id, published_at FROM search_docs ORDER BY document_id"
    ).fetchall():
        roll = rng.random()
        space = None if roll < 0.05 else 2 if roll < 0.10 else 1
        ai, teaser = rng.random() > 0.1, rng.random() < 0.05
        vector = None if space is None else unit(gen)
        if not ai or teaser:  # set on the document; sync_search_rows mirrors it (0001), in the same transaction
            kind = ("teaser_only", "paywall") if teaser else ("fulltext", None)
            with conn.transaction():
                conn.execute(
                    "UPDATE documents SET ai_input = %s, content_class = %s, teaser_reason = %s WHERE document_id = %s",
                    ["allow" if ai else "deny", *kind, doc_id],
                )
                conn.execute("SELECT sync_search_rows(%s::uuid[])", [[doc_id]])
        if vector is not None:
            conn.execute(
                "INSERT INTO doc_embeddings (document_id, space_id, emb, input_tokens, source_sha256, source_simhash64)"
                " VALUES (%s, %s, %s::halfvec(1024), 10, '\\x00', 0)",
                [doc_id, space, literal(vector)],
            )
            conn.execute(
                "UPDATE search_docs SET space_id = %s, code = binary_quantize(%s::halfvec(1024))::bit(1024) "
                "WHERE document_id = %s",
                [space, literal(vector), doc_id],
            )
        rows.append(Row(doc_id, outlet_id, published_at, ai, teaser, space, vector))
    return Corpus(rows, outlets, now, window_start)


def reference(corpus: Corpus, q: np.ndarray, f: LexicalFilters, c: int) -> tuple[list[tuple[UUID, float]], int]:
    """§5.3.5 by brute force: Hamming top ``c`` under the filters, ties by id; cosine order, ties by id; at most 200.
    Returns the result and the number of candidates rescored."""
    qbits = q > 0

    def eligible(r: Row) -> bool:
        return (
            r.space_id == 1
            and r.published_at >= f.lo
            and (f.published_before is None or r.published_at < f.published_before)
            and (f.sources is None or r.outlet_id in f.sources)
            and r.outlet_id not in f.exclude_sources
            and (not f.ai_eligible or (r.ai_input and not r.teaser_only))
        )

    rows = [r for r in corpus.rows if eligible(r)]
    hamming = {r.document_id: int(np.count_nonzero((r.vector > 0) != qbits)) for r in rows}  # type: ignore[operator]
    candidates = sorted(rows, key=lambda r: (hamming[r.document_id], r.document_id))[:c]
    q32 = q.astype(np.float64)

    def cosine(r: Row) -> float:
        v = r.vector.astype(np.float64)  # type: ignore[union-attr]
        return float(v @ q32 / (np.linalg.norm(v) * np.linalg.norm(q32)))

    scored = sorted(((r.document_id, cosine(r)) for r in candidates), key=lambda t: (-t[1], t[0]))
    return scored[:200], len(candidates)


def retrieve(db: Database, q: np.ndarray, f: LexicalFilters, *, c: int = 200, space: int = 1, active: int | None = 1
             ) -> DenseResult:  # fmt: skip
    async def body() -> DenseResult:
        async with await connect(db.dsn) as conn:
            return await SqlDenseRetriever(DenseSettings(c)).retrieve(
                conn, QueryVector(space, q), f, active_space_id=active
            )

    result: DenseResult = run(body())
    return result


def assert_matches(result: DenseResult, reference_result: tuple[list[tuple[UUID, float]], int], c: int) -> None:
    expected, rescored = reference_result
    got = [(h.document_id, h.cosine) for h in result.hits]
    assert {d for d, _ in got} == {d for d, _ in expected}
    want = dict(expected)
    for doc, cos in got:
        assert cos == pytest.approx(want[doc], abs=2e-3)  # halfvec arithmetic against float64
    for (_, cos), (_, nxt) in itertools.pairwise(got):
        assert cos >= nxt - 1e-6  # ordered by the rescored cosine, never by Hamming
    if expected:  # equal up to cosine near-ties
        assert [d for d, cos in got if all(abs(cos - o) > 2e-3 for o2, o in got if o2 != d)] == [
            d for d, cos in expected if all(abs(cos - o) > 2e-3 for o2, o in expected if o2 != d)
        ]
    trace = result.trace
    assert trace is not None and trace.step == "dense.rescore" and trace.candidates == c
    assert trace.returned == tuple(d for d, _ in got) and trace.rescored == rescored


@pytest.mark.parametrize("corpus_seed", [11, 12])
def test_property_the_scan_matches_a_brute_force_reference(conn: Conn, db: Database, corpus_seed: int) -> None:
    """Random query vectors and filters (hypothesis, seeded) over 330 documents, C = 200: the leg returns exactly the
    reference's documents, every one rescored by cosine, none on Hamming alone (REQ-C2-08, REQ-A3-06)."""
    corpus = build(conn, corpus_seed)
    gen = np.random.default_rng(corpus_seed + 100)
    queries = [unit(gen) for _ in range(8)]
    near = next(r for r in corpus.rows if r.space_id == 1)
    assert near.vector is not None
    queries.append(near.vector)  # a stored document's own vector: it is first

    @seed(corpus_seed)
    @settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        qi=st.integers(0, len(queries) - 1),
        lo_hours=st.sampled_from([None, 30, 80]),
        hi_hours=st.sampled_from([None, 10, 50]),
        sources=st.one_of(st.none(), st.lists(st.sampled_from(corpus.outlets), max_size=2, unique=True)),
        exclude=st.lists(st.sampled_from(corpus.outlets), max_size=1, unique=True),
        ai_eligible=st.booleans(),
    )
    def check(  # noqa: PLR0917 -- hypothesis draws
        qi: int,
        lo_hours: int | None,
        hi_hours: int | None,
        sources: list[UUID] | None,
        exclude: list[UUID],
        ai_eligible: bool,
    ) -> None:
        f = LexicalFilters(
            corpus.window_start,
            None if lo_hours is None else corpus.now - timedelta(hours=lo_hours),
            None if hi_hours is None else corpus.now - timedelta(hours=hi_hours),
            None if sources is None else tuple(sources),
            tuple(exclude),
            ai_eligible,
        )
        expected = ([], 0) if f.matches_nothing else reference(corpus, queries[qi], f, 200)
        result = retrieve(db, queries[qi], f)
        assert_matches(result, expected, 200)
        if qi == len(queries) - 1 and near.document_id in {d for d, _ in expected[0]}:
            assert result.hits[0].document_id == near.document_id and result.hits[0].hamming == 0

    check()


def test_the_candidate_count_cuts_by_hamming_and_the_result_by_cosine(conn: Conn, db: Database) -> None:
    """C = 200 of about 300 eligible: only the Hamming top 200 are rescored; C = 400 rescores them all."""
    corpus = build(conn, 21)
    q = unit(np.random.default_rng(5))
    f = LexicalFilters(corpus.window_start)
    eligible = sum(1 for r in corpus.rows if r.space_id == 1)
    assert eligible > 200
    small, large = retrieve(db, q, f, c=200), retrieve(db, q, f, c=400)
    assert_matches(small, reference(corpus, q, f, 200), 200)
    assert_matches(large, reference(corpus, q, f, 400), 400)
    assert small.trace is not None and large.trace is not None
    assert small.trace.rescored == 200 and large.trace.rescored == eligible  # every candidate is rescored
    assert len(small.hits) == len(large.hits) == 200  # the result is cut at 200 rows
    assert {h.document_id for h in small.hits} != {h.document_id for h in large.hits}


def test_documents_without_a_vector_or_of_another_space_are_not_in_the_leg(conn: Conn, db: Database) -> None:
    corpus = build(conn, 31, per_outlet=40)
    q = unit(np.random.default_rng(6))
    got = {h.document_id for h in retrieve(db, q, LexicalFilters(corpus.window_start)).hits}
    outside = {r.document_id for r in corpus.rows if r.space_id != 1}
    assert outside and not got & outside
    assert got == {r.document_id for r in corpus.rows if r.space_id == 1}


def test_a_query_vector_of_another_space_is_refused(conn: Conn, db: Database) -> None:
    """REQ-A3-07 (§5.3.1): the encoder's space must be the active one read in the snapshot."""
    corpus = build(conn, 41, per_outlet=5)
    q, f = unit(np.random.default_rng(7)), LexicalFilters(corpus.window_start)
    with pytest.raises(SpaceRefusedError):
        retrieve(db, q, f, space=2, active=1)
    with pytest.raises(SpaceRefusedError):
        retrieve(db, q, f, space=1, active=None)


def test_a_present_but_unresolved_source_filter_matches_nothing_without_a_scan(conn: Conn, db: Database) -> None:
    corpus = build(conn, 51, per_outlet=5)
    result = retrieve(db, unit(np.random.default_rng(8)), LexicalFilters(corpus.window_start, sources=()))
    assert result.hits == () and result.trace is not None and result.trace.rescored == 0


def test_only_the_predicates_in_use_are_sent() -> None:
    base = LexicalFilters(datetime(2027, 1, 1).astimezone())
    assert "%(hi)s" not in scan_sql(base) and "%(src)s" not in scan_sql(base) and "ai_input" not in scan_sql(base)
    full = LexicalFilters(base.window_start, None, base.window_start, (UUID(int=1),), (UUID(int=2),), True)
    sql = scan_sql(full)
    assert all(p in sql for p in ("%(hi)s", "%(src)s", "%(ex)s", "AND ai_input AND NOT teaser_only"))
    inner = sql.split("LIMIT %(c)s")[0]
    assert "%(hi)s" in inner and "ai_input" in inner  # every filter before the candidate LIMIT
