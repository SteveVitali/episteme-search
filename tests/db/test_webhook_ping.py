"""The signed re-activation ping through EP-11 over a test database and the loopback receiver (M4a.4; REQ-C5-12,
REQ-B1-32; spec Part 07 §7.4 the ping bullet, Part 01 §1.12.5 ``monitor.ping``; I-16).

The registry as ``production_app`` wires it, with production's ``SignedPing`` and §7.6's guarded client as both the
URL guard and the ping's sender, through the loopback seam (ADR-063). Synthetic text only (I-6)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.ids import IdPrefix, format_id, parse_id
from es.ingest.embed import seed_space_sync
from es.monitors.cursor import MatchCursor
from es.monitors.guarded import GuardedClient, LoopbackSeam
from es.monitors.ping import SignedPing
from es.monitors.secrets import secret_for
from tests.fakes.receiver import METADATA_REDIRECT, Answer, FakeResolver, RebindingResolver, Receiver, verify
from tests.support.database import Database
from tests.support.deliveries import HOST, hook, loopback_client, sweep_and_outbox
from tests.support.monitors import TEST_CURSOR_KEY, TEST_MASTER, MonitorWorld, monitor_world
from tests.support.shell import db_now
from tests.support.sweep import Doc, publish_now, source

BODY = "Residents spoke with officials about the schedule for an hour on Monday."

_DELIVERIES = """INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq, state,
  attempts, next_attempt_at) VALUES (uuidv7(), %s, %s, %s, %s::delivery_state, 1, NULL)"""


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    with Receiver([HOST]) as running:
        yield running


def world(db: Database, client: GuardedClient) -> MonitorWorld:
    return monitor_world(db, guard=client, ping=SignedPing(TEST_MASTER, TEST_CURSOR_KEY, client))


def failing_monitor(w: MonitorWorld, url: str, *, matched: int = 0) -> UUID:
    """A webhook monitor created through EP-08 on ``harbor ferry``, given ``matched`` matches by the real sweep (their
    rows left in the outbox), then suspended ``webhook_failing`` after six failures."""
    created = w.create(webhook_url=url)
    assert created.status_code == 201, created.text
    monitor = parse_id(created.json()["data"]["monitor_id"], IdPrefix.MONITOR)
    if matched:
        with psycopg.connect(w.db.dsn, autocommit=True) as conn:
            seed_space_sync(conn)
            now = db_now(w.db)
            docs = [Doc(f"Harbor ferry notice {i}", now - timedelta(minutes=i + 1), BODY) for i in range(matched)]
            publish_now(conn, source(conn), docs)
        sweep_and_outbox(w.db)
    w.sql("UPDATE monitors SET status = 'suspended', status_reason = 'webhook_failing', consecutive_failures = 6, "
          "failing_since = now() - interval '73 hours', last_failure_reason = 'http_500' WHERE monitor_id = %s",
          [monitor])  # fmt: skip
    return monitor


def reactivate(w: MonitorWorld, monitor: UUID) -> Any:
    return w.call("PATCH", f"/v1/monitors/mon_{monitor}", json={"status": "active"})


def failure_state(w: MonitorWorld, monitor: UUID) -> tuple[Any, ...]:
    return w.sql("SELECT status::text, consecutive_failures, failing_since, last_failure_reason FROM monitors "
                 "WHERE monitor_id = %s", [monitor])[0]  # fmt: skip


def rows(w: MonitorWorld) -> int:
    return int(w.sql("SELECT count(*) FROM webhook_deliveries")[0][0])


def reason(response: Any) -> tuple[str, str]:
    assert response.status_code == 400, response.text
    [found] = response.json()["invalid_params"]
    return found["name"], found["reason"]


def test_a_failed_ping_is_400_and_changes_nothing_and_a_2xx_reactivates(db: Database, receiver: Receiver) -> None:
    w = world(db, loopback_client(receiver))
    monitor = failing_monitor(w, hook(receiver), matched=3)
    w.sql("UPDATE monitors SET outbox_through = 0 WHERE monitor_id = %s", [monitor])  # as if the outbox were behind
    for first, last, state in ((1, 7, "succeeded"), (8, 12, "succeeded"), (13, 20, "dropped")):
        w.sql(_DELIVERIES, [monitor, first, last, state])
    before, held = failure_state(w, monitor), rows(w)
    receiver.script(Answer(500))
    assert reason(reactivate(w, monitor)) == ("webhook_url", "http_500")
    assert failure_state(w, monitor) == before and rows(w) == held  # no outbox row, no failure-state change
    [got] = receiver.received()
    body = got.json
    assert list(body) == ["type", "delivery_id", "monitor_id", "created_at", "resume_after"]
    assert body["type"] == "monitor.ping" and got.header("episteme-event") == "monitor.ping"
    assert body["monitor_id"] == format_id(IdPrefix.MONITOR, monitor)
    assert got.header("episteme-delivery-id") == body["delivery_id"]
    cursor = MatchCursor.decode(TEST_CURSOR_KEY, body["resume_after"], monitor_id=monitor, now=int(time.time()))
    assert cursor.match_seq == 12  # the newest succeeded delivery's last match: never the dropped one
    signature = got.header("episteme-signature")
    t = int(signature.split(",")[0].removeprefix("t="))
    assert abs(t - time.time()) < 60 and signature.count("v1=") == 1
    assert verify(signature, got.body, [secret_for(TEST_MASTER, monitor, 1)], now=t)
    done = reactivate(w, monitor)
    assert done.status_code == 200, done.text
    data = done.json()["data"]
    assert data["status"] == "active" and data["delivery"]["consecutive_failures"] == 0
    second = receiver.received()[-1].json
    assert second["delivery_id"] != body["delivery_id"]  # fresh at each ping
    status, failures, since, last = failure_state(w, monitor)
    assert (status, failures, since, last) == ("active", 0, None, None) and rows(w) == held
    newest = w.sql("SELECT max(match_seq) FROM monitor_matches WHERE monitor_id = %s", [monitor])[0][0]
    through = w.sql("SELECT outbox_through FROM monitors WHERE monitor_id = %s", [monitor])[0][0]
    assert newest is not None and through == newest  # matches while it was failing are not sent (§7.4)


def test_the_ping_is_signed_by_the_current_secret_alone_and_without_a_success_resume_after_is_null(
    db: Database, receiver: Receiver
) -> None:
    w = world(db, loopback_client(receiver))
    monitor = failing_monitor(w, hook(receiver))
    w.sql(
        "UPDATE monitors SET secret_version = 2, prev_secret_valid_until = now() + interval '20 hours' "
        "WHERE monitor_id = %s",
        [monitor],
    )  # fmt: skip  (inside a rotation's overlap)
    assert reactivate(w, monitor).status_code == 200
    got = receiver.received()[-1]
    assert got.json["resume_after"] is None
    signature = got.header("episteme-signature")
    t = int(signature.split(",")[0].removeprefix("t="))
    assert signature.count("v1=") == 1
    assert verify(signature, got.body, [secret_for(TEST_MASTER, monitor, 2)], now=t)
    assert not verify(signature, got.body, [secret_for(TEST_MASTER, monitor, 1)], now=t)


def test_a_redirect_is_not_followed(db: Database, receiver: Receiver) -> None:
    w = world(db, loopback_client(receiver))
    monitor = failing_monitor(w, hook(receiver))
    receiver.script(Answer(302, {"Location": METADATA_REDIRECT}))
    assert reason(reactivate(w, monitor)) == ("webhook_url", "redirect")
    assert receiver.connections == 1 and failure_state(w, monitor)[0] == "suspended"


def test_the_ping_runs_the_guard_again_at_send(db: Database, receiver: Receiver) -> None:
    """The name answered loopback (the seam's allowed address) when EP-11's guard checked it, and 8.8.8.8 at send:
    the ping is refused ``ssrf_refused`` and nothing is sent."""
    rebinding = RebindingResolver(HOST, ["127.0.0.1"], ["127.0.0.1"], ["8.8.8.8"])
    client = GuardedClient(rebinding, seam=LoopbackSeam(receiver.trust()))
    w = world(db, client)
    monitor = failing_monitor(w, hook(receiver))  # one lookup at creation
    assert reason(reactivate(w, monitor)) == ("webhook_url", "ssrf_refused")
    assert receiver.connections == 0 and failure_state(w, monitor)[0] == "suspended"
    assert [c.inputs["host"] for c in rebinding.calls_to("resolve")] == [HOST] * 3


def test_creation_refuses_what_the_guard_refuses(db: Database, receiver: Receiver) -> None:
    """REQ-A3-19 at EP-08 with production's policy: a name resolving to a private address is refused at creation."""
    w = monitor_world(db, guard=GuardedClient(FakeResolver({HOST: ["10.0.0.1"]})))
    refused = w.create(webhook_url=hook(receiver))
    assert reason(refused) == ("webhook_url", "ssrf_refused") and receiver.connections == 0
