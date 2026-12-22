"""Monitor fixtures for API tests (M4a.1): the test webhook master, the fixture monitor ``db_app`` seeds, and a
world of the production registry with scripted URL-guard and ping ports (or, M4a.3, §7.6's guarded client over a fake
resolver: ``public_guard``)."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field, replace
from typing import Any, cast
from uuid import UUID

import psycopg

from es.api.app import create_app
from es.clock import FakeClock
from es.config.quotas import Quotas
from es.monitors.guarded import GuardedClient
from es.monitors.ports import MonitorPorts, PingPort, PingRequest, PingResult, UrlGuard
from es.monitors.secrets import rederiver
from es.shell.idempotency import IdempotencyStore
from es.shell.keys import PgKeyStore
from es.shell.leaks import PgRevoker
from es.shell.limits import ApiRate
from es.shell.metering import QuotaMeter
from tests.fakes.receiver import FakeResolver
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.search import DsnConnections, as_api, search_services
from tests.support.shell import IP_KEY, db_now, make_keys, owner

__all__ = [
    "FIXTURE_HOOK",
    "TEST_CURSOR_KEY",
    "TEST_MASTER",
    "MonitorWorld",
    "ScriptedGuard",
    "ScriptedPing",
    "insert_monitor",
    "monitor_world",
    "public_guard",
    "seed_fixture_monitor",
]

PUBLIC_ADDRESS = "8.8.8.8"  # §7.6's own example of an allowed address; the fakes never connect to it
TEST_MASTER = bytes(32)  # the webhook master of API tests (§7.5's test vector uses it)
TEST_CURSOR_KEY = b"c" * 32  # cursor_key of API tests (M4a.2, §7.7)
FIXTURE_HOOK = "https://hooks.example/fixture"

_INSERT = """INSERT INTO monitors (monitor_id, account_id, name, channel, webhook_url, secret_version, secret_prefix,
  status, status_reason, watch_from, q, query_tsq, retrieval)
VALUES (%(id)s, %(account)s, %(name)s, %(channel)s, %(url)s, %(version)s, %(prefix)s, %(status)s, %(reason)s,
  (SELECT seq FROM ingest_clock), %(q)s, websearch_to_tsquery('english', %(q)s), %(retrieval)s)
ON CONFLICT (monitor_id) DO UPDATE SET status = excluded.status, status_reason = excluded.status_reason,
  channel = excluded.channel, webhook_url = excluded.webhook_url, secret_version = excluded.secret_version,
  secret_prefix = excluded.secret_prefix, prev_secret_valid_until = NULL, name = excluded.name"""


def insert_monitor(conn: psycopg.Connection[Any], monitor_id: UUID, account: UUID, **values: Any) -> UUID:
    """A ``monitors`` row (an active webhook monitor on ``harbor ferry`` unless ``values`` say otherwise)."""
    webhook = values.get("channel", "webhook") == "webhook"
    row = {"id": monitor_id, "account": account, "name": "Fixture monitor", "channel": "webhook",
           "url": FIXTURE_HOOK if webhook else None, "version": 1 if webhook else None,
           "prefix": "whs_fixt" if webhook else None, "status": "active", "reason": None, "q": "harbor ferry",
           "retrieval": "hybrid", **values}  # fmt: skip
    conn.execute(_INSERT, row)
    return monitor_id


def seed_fixture_monitor(dsn: str, account: UUID, monitor_id: UUID) -> None:
    """The account holds exactly the fixture monitor (``mon_<monitor_id>``, an active webhook), so each application
    starts below every monitor limit."""
    with psycopg.connect(dsn) as conn:
        conn.execute("DELETE FROM monitors WHERE account_id = %s AND monitor_id <> %s", [account, monitor_id])
        insert_monitor(conn, monitor_id, account)


def public_guard(resolver: FakeResolver | None = None) -> GuardedClient:
    """§7.6's guarded client as production builds it, over a resolver that answers every name with a public address
    unless ``resolver`` says otherwise. It only checks: nothing here sends."""
    return GuardedClient(resolver or FakeResolver(default=[PUBLIC_ADDRESS]))


@dataclass
class ScriptedGuard:
    """A URL guard that refuses the URLs in ``refuse`` with their code, and can hold a call open (``gate``)."""

    refuse: dict[str, str] = field(default_factory=dict)
    gate: threading.Event | None = None
    entered: threading.Event = field(default_factory=threading.Event)
    checked: list[str] = field(default_factory=list)

    async def check(self, url: str) -> str | None:
        self.checked.append(url)
        self.entered.set()
        while self.gate is not None and not self.gate.is_set():
            await asyncio.sleep(0.01)
        return self.refuse.get(url)


@dataclass
class ScriptedPing:
    result: PingResult = field(default_factory=lambda: PingResult(ok=True))
    sent: list[PingRequest] = field(default_factory=list)

    async def ping(self, request: PingRequest) -> PingResult:
        self.sent.append(request)
        return self.result


@dataclass
class MonitorWorld:
    db: Database
    app: Any
    account: UUID
    key: str
    embed: FakeVoyage
    guard: Any  # a ScriptedGuard, or the guarded client
    ping: Any  # a ScriptedPing, or production's SignedPing (M4a.4)

    def call(self, method: str, path: str, *, key: str | None = None, **kwargs: Any) -> Any:
        from tests.support.api import client

        return client(self.app, key=key or self.key).request(method, path, **kwargs)

    def create(self, name: str = "Harbor watch", q: str = "harbor ferry", **body: Any) -> Any:
        channel = "webhook" if "webhook_url" in body else "poll"
        return self.call("POST", "/v1/monitors", json={"name": name, "query": {"q": q}, "channel": channel, **body})

    def sql(self, statement: str, params: Any = None) -> list[tuple[Any, ...]]:
        return owner(self.db, statement, params)


def monitor_world(db: Database, *, github_id: int = 4401, quotas: Quotas | None = None, master: bytes = TEST_MASTER,
                  embed: FakeVoyage | None = None, guard: UrlGuard | None = None,
                  ping: PingPort | None = None) -> MonitorWorld:  # fmt: skip
    """The production registry over ``db`` as ``production_app`` wires it (keys, step 9, step 10 with the secret's
    re-derivation, steps 11 and 13), the search services on FakeVoyage, and a scripted guard and ping port unless
    ``guard`` and ``ping`` are given."""
    account, [key] = make_keys(db, github_id)
    conns = DsnConnections(as_api(db.dsn))
    pool = cast(Any, conns)
    fake, guard, ping = embed or FakeVoyage(), guard or ScriptedGuard(), ping or ScriptedPing()
    services = replace(search_services(db.dsn, embed=fake), monitors=MonitorPorts(master, guard, ping, TEST_CURSOR_KEY))
    app = create_app(
        clock=FakeClock(db_now(db)), keys=PgKeyStore(pool), ip_key=IP_KEY, revoker=PgRevoker(pool),
        api_rate=ApiRate(pool, IP_KEY, quotas), metering=QuotaMeter(conns.connection, quotas),
        idempotency=IdempotencyStore(conns.connection, rederiver(master)), services=services,
    )  # fmt: skip
    return MonitorWorld(db, app, account, key, fake, guard, ping)
