"""Helpers for the platform-shell tests against Postgres (M1.2b): the application as ``production_app`` builds it —
``PgKeyStore``, the leak revoker and step 9's ``ApiRate`` on one autocommit pool as ``es_api``, opened in its lifespan —
over the fixture registry, reached from a global address over ``https`` (or ``http``, for §9.6's rule); keys and
accounts made through the product's own functions; and the ``es_api`` statement counter (``pg_stat_statements``).

``IP_KEY`` is a synthetic HMAC key (not a secret). Addresses are from ordinary public ranges and name no one.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from fastapi import FastAPI
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool
from starlette.testclient import TestClient

from es.api.app import create_app
from es.clock import Clock, FakeClock
from es.config.quotas import QUOTAS_FILE, Quotas, load_quotas
from es.ops import admin
from es.shell.admission import AdmissionChain
from es.shell.keys import mint_key
from es.shell.leaks import PgRevoker
from es.shell.limits import ApiRate
from tests.support.api import fixture_entries
from tests.support.database import Database

IP_KEY = b"fixture-ip-key-not-a-secret-0000"
V4 = "81.2.69.160"
V4_OTHER = "81.2.69.161"
PRIVATE = "10.1.2.3"
DOC_URL = "/v1/documents/doc_01900000-0000-7000-8000-000000000000"

type AsyncConn = psycopg.AsyncConnection[Any]


def api_dsn(db: Database) -> str:
    return make_conninfo(db.dsn, user="es_api")


async def connect(dsn: str) -> AsyncConn:
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True)


def db_now(db: Database) -> datetime:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        row = conn.execute("SELECT now()").fetchone()
    assert row is not None
    return row[0].astimezone(UTC)  # type: ignore[no-any-return]


def quotas_with(tmp_path: Path, **plan_free: int) -> Quotas:
    """``config/quotas.toml`` with some ``[plan.free]`` values changed, read through the one loader."""
    text = QUOTAS_FILE.read_text()
    for key, value in plan_free.items():
        lines = text.split("\n")
        start = lines.index(next(line for line in lines if line.startswith("[plan.free]")))
        index = next(i for i in range(start, len(lines)) if lines[i].split("=")[0].strip() == key)
        lines[index] = f"{key} = {value}"
        text = "\n".join(lines)
    path = tmp_path / "quotas.toml"
    path.write_text(text)
    return load_quotas(path)


def pg_app(
    db: Database,
    *,
    clock: Clock | None = None,
    quotas: Quotas | None = None,
    chain: AdmissionChain | None = None,
    api_rate: bool = True,
    revoker: bool = True,
) -> FastAPI:
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        api_dsn(db), min_size=1, max_size=2, open=False, kwargs={"autocommit": True}
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await pool.open(wait=True)
        try:
            yield
        finally:
            await pool.close()

    from es.shell.keys import PgKeyStore

    return create_app(
        clock=clock or FakeClock(db_now(db)), registry=fixture_entries(), keys=PgKeyStore(pool), ip_key=IP_KEY,
        revoker=PgRevoker(pool) if revoker else None, api_rate=ApiRate(pool, IP_KEY, quotas) if api_rate else None,
        chain=chain, lifespan=lifespan,
    )  # fmt: skip


def http_client(app: FastAPI, address: str = V4, *, scheme: str = "https") -> TestClient:
    return TestClient(app, client=(address, 40000), base_url=f"{scheme}://testserver", raise_server_exceptions=False)


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def new_account(conn: AsyncConn, github_id: int) -> UUID:
    return await admin.account_create(conn, github_id=github_id, login=f"fixture-{github_id}", plan="free")


def make_keys(db: Database, github_id: int, count: int = 1) -> tuple[UUID, list[str]]:
    """A new account with ``count`` keys (at most 3: ``keys_active``), minted as the product mints them."""

    async def body() -> tuple[UUID, list[str]]:
        async with await connect(api_dsn(db)) as conn:
            account = await new_account(conn, github_id)
            keys = [(await mint_key(conn, account_id=account, name=f"k{n}", ip_key=IP_KEY)).key for n in range(count)]
        return account, keys

    return asyncio.run(body())


def owner(db: Database, sql: str, params: Any = None) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


def api_statement_calls(db: Database) -> int:
    """Statements ``es_api`` has run in this database (``pg_stat_statements``)."""
    rows = owner(
        db,
        "SELECT coalesce(sum(calls), 0) FROM pg_stat_statements s JOIN pg_database d ON d.oid = s.dbid "
        "JOIN pg_roles r ON r.oid = s.userid WHERE d.datname = %s AND r.rolname = 'es_api'",
        [db.name],
    )
    return int(rows[0][0])
