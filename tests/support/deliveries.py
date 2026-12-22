"""Delivery fixtures (M4a.4): webhook monitors planted on the loopback receiver's URL, the sweep followed by the
outbox step as the worker runs it, and a ``DeliveryRunner`` over ``es_worker`` connections whose guarded client
reaches the loopback receiver through the test seam (ADR-063). Synthetic text only (I-6); no network but loopback
(I-5)."""

from __future__ import annotations

import itertools
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg

from es.monitors.deliveries import DeliveryRunner, outbox
from es.monitors.guarded import GuardedClient, LoopbackSeam
from es.monitors.secrets import secret_for, secret_prefix
from es.monitors.sweep import make_monitors_eval
from tests.fakes.receiver import FakeResolver, Receiver
from tests.support.database import Database
from tests.support.monitors import TEST_CURSOR_KEY, TEST_MASTER
from tests.support.pipeline import as_worker, job, run
from tests.support.search import DsnConnections
from tests.support.sweep import plant_monitor

__all__ = [
    "HOST",
    "age_failing",
    "deliveries",
    "due_now",
    "hook",
    "loopback_client",
    "monitor_row",
    "runner",
    "sweep_and_outbox",
    "webhook_monitor",
]

type Conn = psycopg.Connection[Any]

HOST = "hooks.test"
_RUNS = itertools.count(1)


def hook(receiver: Receiver, path: str = "/hook", host: str = HOST) -> str:
    return f"https://{host}:{receiver.port}{path}"


def loopback_client(receiver: Receiver, resolver: FakeResolver | None = None) -> GuardedClient:
    """§7.6's client through the test seam: ``HOST`` resolves to 127.0.0.1 and the receiver's CA is trusted."""
    return GuardedClient(resolver or FakeResolver({HOST: ["127.0.0.1"]}), seam=LoopbackSeam(receiver.trust()))


def runner(db: Database, client: GuardedClient, **values: Any) -> DeliveryRunner:
    """The delivery slots as the worker builds them, over fresh ``es_worker`` connections."""
    return DeliveryRunner(DsnConnections(as_worker(db.dsn)).connection, TEST_MASTER, TEST_CURSOR_KEY, client, **values)


def webhook_monitor(conn: Conn, account: UUID, q: str, url: str, **values: Any) -> UUID:
    """An active lexical webhook monitor of ``account`` on ``q`` sending to ``url``, at secret version 1 unless
    ``values`` say otherwise (any column)."""
    version = values.pop("secret_version", 1)
    monitor = plant_monitor(conn, account, q, retrieval=values.pop("retrieval", "lexical"))
    conn.execute(
        "UPDATE monitors SET channel = 'webhook', webhook_url = %s, secret_version = %s, secret_prefix = %s "
        "WHERE monitor_id = %s",
        [url, version, secret_prefix(secret_for(TEST_MASTER, monitor, version)), monitor],
    )
    if values:
        sets = ", ".join(f"{column} = %s" for column in values)
        conn.execute(f"UPDATE monitors SET {sets} WHERE monitor_id = %s", [*values.values(), monitor])  # noqa: S608
    return monitor


def sweep_and_outbox(db: Database) -> None:
    """One ``monitors_eval`` job with the outbox as its after-sweep step, as the registry wires it."""

    async def body() -> None:
        async with job(as_worker(db.dsn), "monitors_eval", f"monitors_eval:deliveries-{next(_RUNS)}") as ctx:
            await make_monitors_eval(after_sweep=outbox)(ctx)

    run(body())


def deliveries(conn: Conn, monitor: UUID) -> list[tuple[Any, ...]]:
    """(delivery_id, first_match_seq, last_match_seq, state, attempts, last_status, last_error) by first match."""
    return list(conn.execute(
        "SELECT delivery_id, first_match_seq, last_match_seq, state::text, attempts, last_status, last_error "
        "FROM webhook_deliveries WHERE monitor_id = %s ORDER BY first_match_seq", [monitor],
    ).fetchall())  # fmt: skip


def due_now(conn: Conn, monitor: UUID) -> None:
    """Age the monitor's pending rows so they are due (§11.3: tests age rows, never the database clock)."""
    conn.execute(
        "UPDATE webhook_deliveries SET next_attempt_at = now() WHERE monitor_id = %s AND state = 'pending'", [monitor]
    )


def age_failing(conn: Conn, monitor: UUID, since: timedelta, failures: int) -> None:
    """A monitor that has been failing for ``since`` with ``failures`` failed attempts so far."""
    conn.execute(
        "UPDATE monitors SET failing_since = now() - %s, consecutive_failures = %s, last_failure_reason = 'http_500' "
        "WHERE monitor_id = %s",
        [since, failures, monitor],
    )


def monitor_row(conn: Conn, monitor: UUID) -> dict[str, Any]:
    cur = conn.execute(
        "SELECT status::text, status_reason, failing_since, consecutive_failures, last_failure_reason, last_success_at,"
        " outbox_through, prev_secret_valid_until, secret_version FROM monitors WHERE monitor_id = %s",
        [monitor],
    )
    names = [d.name for d in cur.description or []]
    row = cur.fetchone()
    assert row is not None
    return dict(zip(names, row, strict=True))
