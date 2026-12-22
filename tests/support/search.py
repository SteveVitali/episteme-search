"""The search services for API tests (M1.6b): EP-01 and EP-07 over a test database, with FakeVoyage.

``DsnConnections`` opens a fresh autocommit connection for every ``connection()`` and ``spare()`` (always free), so it
works on whichever event loop the test client runs the request (a pool belongs to one loop). ``search_services``
builds ``ApiServices`` on it as ``es_api``: M1.6a's pipeline with a FakeVoyage for the query embedding and one for
rerank (projection mode, deterministic), the real spend writer, the frozen-set lifetime from ``config/quotas.toml``,
and the given clock.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import psycopg
from psycopg.conninfo import make_conninfo

from es.api.services import ApiServices
from es.clock import SYSTEM_CLOCK, Clock
from es.config.search import SearchSettings, load_search_settings
from es.search.budget import SpendLedger
from es.search.frozen import set_lifetime
from es.search.pipeline import SearchPipeline
from es.search.query_embedding import QueryEmbedder
from es.search.rerank import Reranker
from tests.fakes.voyage import FakeVoyage

__all__ = ["DsnConnections", "as_api", "rows_of", "scalar", "search_services"]

type AsyncConn = psycopg.AsyncConnection[Any]


def as_api(dsn: str) -> str:
    """``dsn`` as ``es_api``, the role the API process connects as (migration 0002)."""
    return make_conninfo(dsn, user="es_api")


def scalar(conn: psycopg.Connection[Any], sql: str, params: Any = None) -> Any:
    """The first column of the first row of ``sql`` (None when there is no row)."""
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def rows_of(conn: psycopg.Connection[Any], sql: str, params: Any = None) -> list[tuple[Any, ...]]:
    return [tuple(r) for r in conn.execute(sql, params).fetchall()]


class DsnConnections:
    """``es.search.pipeline.Connections`` over fresh connections; ``opened`` counts them."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.opened = 0

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConn]:
        self.opened += 1
        async with await psycopg.AsyncConnection.connect(self.dsn, autocommit=True) as conn:
            yield conn

    @asynccontextmanager
    async def spare(self) -> AsyncIterator[AsyncConn | None]:
        async with self.connection() as conn:
            yield conn


def search_services(
    dsn: str,
    *,
    clock: Clock = SYSTEM_CLOCK,
    embed: FakeVoyage | None = None,
    rerank: FakeVoyage | None = None,
    settings: SearchSettings | None = None,
    spend: bool = True,
) -> ApiServices:
    """``ApiServices`` over the database ``dsn`` (connected as ``es_api``)."""
    connections = DsnConnections(as_api(dsn))
    embed_fake, rerank_fake = embed or FakeVoyage(), rerank or FakeVoyage()
    ledger = SpendLedger() if spend else None
    if settings is None:  # the shipped settings with rerank on: the path these tests exercise (ADR-058)
        shipped = load_search_settings()
        settings = replace(shipped, rerank=replace(shipped.rerank, rerank_enabled=True))
    kwargs: dict[str, Any] = {"settings": settings}
    rerank_kwargs: dict[str, Any] = {"settings": settings.rerank}
    pipeline = SearchPipeline(
        connections,
        QueryEmbedder(lambda: embed_fake, clock=clock),
        Reranker(lambda: rerank_fake, clock=clock, **rerank_kwargs),
        line_closed=(lambda: ledger.closed) if ledger is not None else (lambda: False),
        clock=clock,
        **kwargs,
    )
    return ApiServices(connections, pipeline, ledger, set_lifetime(), clock)
