"""rho on the production corpus (``es_eval.rhoprod``; spec Part 05 §5.3.5, REQ-C2-09; Part 10 §10.9; M4c.7a, ADR-092):
R-1's statements, sent as psql's ``\\bind`` sends them (libpq's extended protocol, ``$n`` parameters as text) by
``es_api`` in a read-only transaction, return what the product's dense leg (``SqlDenseRetriever``) and the exact scan
(``searchruns.ExactDenseRetriever``, ``_EXACT``) return, query by query: the batch's one pass is ``_EXACT``, bounded or
not. Synthetic vectors (I-6)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import numpy as np
import psycopg
from es_eval import rhoprod, searchruns

from es.config.search import DenseSettings
from es.ids import url_key_hash
from es.search.dense import SqlDenseRetriever
from es.search.lexical import LexicalFilters
from es.search.query_embedding import QueryVector
from tests.db.jobs import connect
from tests.db.test_dense_leg import build, unit
from tests.support.database import Database
from tests.support.pipeline import run

type Conn = psycopg.Connection[Any]


def _send(conn: Conn, sql: str, params: list[str]) -> list[list[str]]:
    """One statement as psql's ``\\bind … \\g`` sends it: text parameters, ``$n`` placeholders, in BEGIN READ ONLY."""
    pg = conn.pgconn
    for step in (b"BEGIN READ ONLY",):
        pg.exec_(step)
    res = pg.exec_params(sql.encode(), [p.encode() for p in params])
    error = res.error_message.decode()
    pg.exec_(b"COMMIT")
    assert not error, error
    return [[(res.get_value(r, c) or b"").decode() for c in range(res.nfields)] for r in range(res.ntuples)]


def _keys(conn: Conn, ids: list[UUID]) -> list[str]:
    found = dict(conn.execute("SELECT document_id, url_key FROM documents WHERE document_id = ANY (%s)", [ids]))
    return [found[i] for i in ids]


def _window(conn: Conn, corpus: Any) -> tuple[datetime, datetime]:
    return corpus.window_start, corpus.now - timedelta(hours=3)


def test_r1_s_statements_return_the_product_leg_and_exact_query_by_query(db: Database, conn: Conn) -> None:
    corpus = build(conn, 21)
    lo, hi = _window(conn, corpus)
    gen = np.random.default_rng(21)
    queries = [unit(gen) for _ in range(4)]
    vectors = [rhoprod.halfvec_literal(q.tolist()) for q in queries]
    f = LexicalFilters(window_start=lo, published_before=hi)

    async def product(q: np.ndarray) -> tuple[list[UUID], list[UUID]]:
        async with await connect(db.dsn_as("es_api")) as aconn:
            shipped = await SqlDenseRetriever(DenseSettings(200)).retrieve(aconn, QueryVector(1, q), f,
                                                                           active_space_id=1)  # fmt: skip
            exact = await searchruns.ExactDenseRetriever().retrieve(aconn, QueryVector(1, q), f, active_space_id=1)
        return [h.document_id for h in shipped.hits], [h.document_id for h in exact.hits]

    with psycopg.connect(db.dsn_as("es_api"), autocommit=True) as api:
        shipped_rows = {qi: _send(api, rhoprod.shipped_statement(qi, lo, hi)[0],
                                  [v, "1", lo.isoformat(), hi.isoformat(), "200"])
                        for qi, v in enumerate(vectors)}  # fmt: skip
        bounds = [rhoprod.bound(shipped_rows[qi]) for qi in range(len(queries))]
        bounds[3] = None  # one query unbounded: the pass holds both kinds
        t = ["Infinity" if b is None else repr(b) for b in bounds]
        exact_rows = _send(api, rhoprod.exact_statement(lo, hi), [
            "{" + ",".join(str(qi) for qi in range(len(queries))) + "}",
            "{" + ",".join(f'"{v}"' for v in vectors) + "}", "{" + ",".join(t) + "}", "1", lo.isoformat(),
            hi.isoformat()])  # fmt: skip
    exact = rhoprod.lists_from_rows(exact_rows)
    assert all(b is not None for b in bounds[:3])  # the fixture holds more than 200 eligible documents
    for qi, q in enumerate(queries):
        want_shipped, want_exact = run(product(q))
        assert rhoprod.lists_from_rows(shipped_rows[qi])[qi] == _keys(conn, want_shipped)
        assert exact[qi] == _keys(conn, want_exact) and len(exact[qi]) == 200


def test_the_found_statement_sees_only_documents_either_leg_could_return(db: Database, conn: Conn) -> None:
    corpus = build(conn, 22)
    lo, hi = _window(conn, corpus)
    inside = next(r for r in corpus.rows if r.space_id == 1 and lo <= r.published_at < hi)
    no_vector = next(r for r in corpus.rows if r.space_id is None and lo <= r.published_at < hi)
    later = next(r for r in corpus.rows if r.space_id == 1 and r.published_at >= hi)
    keys = _keys(conn, [inside.document_id, no_vector.document_id, later.document_id])
    hashes = [url_key_hash(k).hex() for k in [*keys, "never.example/x"]]
    with psycopg.connect(db.dsn_as("es_api"), autocommit=True) as api:
        found = _send(api, rhoprod.found_statement(lo, hi), ["{" + ",".join(hashes) + "}", "1", lo.isoformat(),
                                                             hi.isoformat()])  # fmt: skip
    assert [r[0] for r in found] == [hashes[0]]
