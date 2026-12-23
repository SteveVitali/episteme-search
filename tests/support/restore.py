"""Restore drills on the Postgres layer (Part 03 §3.11.2, §3.11.3; M4c.5b).

- ``postgres(db)``: ``es_host.userstate.Postgres`` on the test server's own ``pg_dump``, ``pg_restore`` and ``psql``,
  run with ``docker exec`` in its container (found by its published port), as ``es-userstate-dump`` and
  ``es-restore`` run them in the ``db`` container on the VM;
- ``bucket(store)``: the host's view of the test's bucket directory, where the process store keeps ``safety/``;
- ``Copies.data(db)``: the data directory's copy (a snapshot) — a clone of the database under a new name, the
  database's other sessions ended first (a clone needs none); every clone is dropped at the test's end;
- ``gate(db, store)``: ``migrate``'s steps (§3.11.2) on a database, as the entry runs them;
- ``served(db)``: the production registry over a database as the deployed api serves it — its keys, the search
  services and the gate check of §3.11.2 "Serving" (``pg_app`` serves the fixture endpoints, with no gate check).
"""

from __future__ import annotations

import subprocess
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import psycopg
import pytest
from es_host import userstate
from fastapi import FastAPI
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import AsyncConnectionPool

from es.api.app import create_app
from es.clock import FakeClock
from es.ops.health import HealthCheck
from es.ops.migrate_and_gate import Inputs, prepare
from es.shell.keys import PgKeyStore
from es.shell.leaks import PgRevoker
from es.shell.limits import ApiRate
from es.shell.safety import DirectoryStore, SafetyStore
from tests.support.database import Database, PgServer
from tests.support.search import search_services
from tests.support.shell import IP_KEY, api_dsn, db_now

__all__ = ["Copies", "bucket", "copies", "gate", "gate_state", "pg_container", "postgres", "rows", "served"]


def pg_container(server: PgServer) -> str:
    port = conninfo_to_dict(server.dsn).get("port") or "5432"
    found = subprocess.run(["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"],
                           capture_output=True, text=True, check=False).stdout.split()  # fmt: skip
    if len(found) != 1:
        pytest.fail(f"the drills run the test server's own pg_dump: no single container publishes {port} ({found})")
    return found[0]


def postgres(db: Database) -> userstate.Postgres:
    return userstate.Postgres(("docker", "exec", "-i", pg_container(db.server)), db.name)


def bucket(store: DirectoryStore) -> userstate.DirectoryStore:
    return userstate.DirectoryStore(store.root)


@dataclass
class Copies:
    server: PgServer
    made: list[str] = field(default_factory=list)

    def data(self, db: Database) -> Database:
        """A copy of ``db``'s data directory, as a snapshot holds it."""
        name = f"{db.name}_c{len(self.made)}"
        with self.server.connect() as admin:
            admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                          "WHERE datname = %s AND pid <> pg_backend_pid()", [db.name])  # fmt: skip
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(db.name))
            )
        self.made.append(name)
        return Database(self.server, name)


@pytest.fixture
def copies(db: Database) -> Iterator[Copies]:
    made = Copies(db.server)
    yield made
    with db.server.connect() as admin:
        for name in made.made:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def gate(db: Database, store: SafetyStore) -> dict[str, str]:
    """``migrate`` on ``db``: every step's summary; a failing step raises."""
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        return dict(prepare(conn, Inputs(store=store)))


def gate_state(db: Database) -> Any:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        row = conn.execute("SELECT value FROM instance_state WHERE key = 'serving_gate'").fetchone()
    return None if row is None else row[0]


def rows(db: Database, *tables: str) -> dict[str, list[str]]:
    """Each table's rows as text, sorted: what a copy and its load must agree on."""
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        return {t: sorted(str(r[0]) for r in conn.execute(f"SELECT x::text FROM {t} x")) for t in tables}  # noqa: S608


def served(db: Database) -> FastAPI:
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        api_dsn(db), min_size=1, max_size=2, open=False, kwargs={"autocommit": True}
    )
    health = HealthCheck(pool.connection, None)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await pool.open(wait=True)
        health.ready = True
        try:
            yield
        finally:
            await pool.close()

    return create_app(clock=FakeClock(db_now(db)), keys=PgKeyStore(pool), ip_key=IP_KEY, revoker=PgRevoker(pool),
                      api_rate=ApiRate(pool, IP_KEY), services=search_services(db.dsn), health=health,
                      lifespan=lifespan)  # fmt: skip
