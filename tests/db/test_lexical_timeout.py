"""The lexical leg's statement timeout in a ``hybrid`` search (M4c.7d deliverable 3; Q-119, ADR-098; Part 05 §5.11.3
as amended; Part 01 §1.6.3): served ``semantic`` from the dense leg of the same snapshot, in the parallel and the
serial form; a ``lexical`` request, a dense-leg timeout and any other error still give 503. The cancel is a short
``SET LOCAL statement_timeout`` and a sleep inside the leg, which the rollback to the savepoint undoes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import psycopg
import pytest

from es.obs.metrics import METRICS
from es.search.pipeline import LEXICAL_TIMEOUT_METRIC, SERIAL_METRIC, Connections, SearchRequest
from es.search.query_embedding import RetrievalUnavailableError
from tests.db.test_search_pipeline import codes, news, pipeline
from tests.support.database import Database
from tests.support.pipeline import record_opt_out, run

type Conn = psycopg.Connection[Any]
type AsyncConn = psycopg.AsyncConnection[Any]

CANCEL = ("SET LOCAL statement_timeout = '50ms'", "SELECT pg_sleep(2)")  # 57014, as the role's 5 s does on es-vm


@pytest.fixture
def now(conn: Conn) -> datetime:
    return conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index,no-any-return]


@pytest.fixture(autouse=True)
def _opt_out(db: Database) -> None:
    run(record_opt_out(db.dsn))


class Cancelled:
    """A leg whose statement the statement timeout cancels (``error``: another database error instead)."""

    def __init__(self, inner: Any, *, error: str | None = None) -> None:
        self.inner, self.error = inner, error

    async def retrieve(self, conn: AsyncConn, *args: Any, **kwargs: Any) -> Any:
        if self.error is not None:
            await conn.execute(self.error)
        for statement in CANCEL:
            await conn.execute(statement)
        return await self.inner.retrieve(conn, *args, **kwargs)


class Serial:
    """No second connection is ever free: the legs run in series on the first (O2)."""

    def __init__(self, inner: Connections) -> None:
        self.inner = inner

    def connection(self) -> Any:
        return self.inner.connection()

    @asynccontextmanager
    async def spare(self) -> AsyncIterator[AsyncConn | None]:
        yield None


def _search(db: Database, request: SearchRequest, *, lexical: bool = False, dense: bool = False,
            error: str | None = None, **kwargs: Any) -> Any:  # fmt: skip
    async def body() -> Any:
        async with pipeline(db, **kwargs) as p:
            p.lexical = Cancelled(p.lexical, error=error) if lexical else p.lexical
            p.dense = Cancelled(p.dense) if dense else p.dense
            return await p.search(request)

    return run(body())


@pytest.mark.parametrize("form", ["parallel", "serial"])
def test_a_cancelled_lexical_leg_serves_the_dense_leg_as_a_semantic_search_at_that_watermark(
    conn: Conn, db: Database, now: datetime, form: str
) -> None:
    news(conn, 30, now=now)
    wrap = Serial if form == "serial" else None
    before = METRICS.snapshot()
    hybrid = _search(db, SearchRequest("harbor ferry"), lexical=True, wrap=wrap)
    after = METRICS.snapshot()
    semantic = _search(db, SearchRequest("harbor ferry", mode="semantic"), wrap=wrap)
    assert hybrid.served == "semantic" and hybrid.lexical is None and hybrid.dense is not None
    assert hybrid.ids == semantic.ids and hybrid.watermark == semantic.watermark and hybrid.ids
    assert hybrid.reranked == semantic.reranked
    assert codes(hybrid) == {"retrieval-degraded": {"served": "semantic"}}
    (notice,) = [n for n in hybrid.notices if n.code == "retrieval-degraded"]
    assert notice.message == "The lexical leg was unavailable, so semantic results were served."
    assert after[LEXICAL_TIMEOUT_METRIC] == before[LEXICAL_TIMEOUT_METRIC] + 1
    assert after[SERIAL_METRIC] == before[SERIAL_METRIC] + (1 if form == "serial" else 0)


@pytest.mark.parametrize(
    "case",
    [
        (SearchRequest("harbor ferry", mode="lexical"), True, False, None),  # a lexical request: no savepoint
        (SearchRequest("harbor ferry"), False, True, None),  # the dense leg's timeout
        (SearchRequest("harbor ferry"), True, False, "SELECT 1 / 0"),  # another error in the lexical leg
    ],
    ids=["lexical-request", "dense-timeout", "other-error"],
)
@pytest.mark.parametrize("form", ["parallel", "serial"])
def test_every_other_failure_still_gives_503(
    conn: Conn, db: Database, now: datetime, case: tuple[SearchRequest, bool, bool, str | None], form: str
) -> None:
    request_, lexical, dense, error = case
    news(conn, 30, now=now)
    before = METRICS.snapshot()[LEXICAL_TIMEOUT_METRIC]
    with pytest.raises(RetrievalUnavailableError):
        _search(db, request_, lexical=lexical, dense=dense, error=error, wrap=Serial if form == "serial" else None)
    assert METRICS.snapshot()[LEXICAL_TIMEOUT_METRIC] == before


def test_a_search_that_finishes_is_untouched_by_the_savepoint(conn: Conn, db: Database, now: datetime) -> None:
    news(conn, 30, now=now)
    result = _search(db, SearchRequest("harbor ferry"))
    assert result.served == "hybrid" and result.lexical is not None and result.dense is not None
    assert "retrieval-degraded" not in codes(result)
