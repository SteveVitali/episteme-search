"""Webhook deliveries over a test database and the loopback receiver (M4a.4; REQ-C5-09, REQ-C5-10, REQ-C5-11,
REQ-C5-12, REQ-B1-32, REQ-A3-19, the late clauses REQ-B1-19 and REQ-B2-02; spec Part 07 §7.4, §7.5, §7.6, Part 01
§1.12.5; I-2, I-9, I-12, I-16).

Documents are published on the real ingest clock and matched by the real sweep; the outbox runs as its after-sweep
step; the slots run as the worker runs them, as ``es_worker``, through §7.6's guarded client on the loopback receiver.
Rows are aged, never the database clock (§11.3). Synthetic text only (I-6)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.ids import IdPrefix, format_id
from es.ingest.embed import seed_space_sync
from es.monitors.cursor import MatchCursor
from es.monitors.deliveries import SLOTS, DeliveryRunner
from es.monitors.guarded import GuardedClient, SendResult
from es.monitors.secrets import secret_for
from es.obs.metrics import METRICS
from tests.db.search_rows import remove
from tests.fakes.receiver import METADATA_REDIRECT, Answer, RebindingResolver, Received, Receiver, verify
from tests.support.database import Database
from tests.support.deliveries import (
    HOST,
    age_failing,
    deliveries,
    due_now,
    hook,
    loopback_client,
    monitor_row,
    runner,
    sweep_and_outbox,
    webhook_monitor,
)
from tests.support.monitors import TEST_CURSOR_KEY, TEST_MASTER
from tests.support.pipeline import as_worker, run, until
from tests.support.shell import db_now, make_keys
from tests.support.sweep import Doc, matches, plant_monitor, publish_now, source

BODY = "Residents spoke with officials about the schedule for an hour on Monday."


@pytest.fixture
def conn(db: Database) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(db.dsn, autocommit=True) as c:
        seed_space_sync(c)
        yield c


@pytest.fixture
def account(db: Database, conn: psycopg.Connection[Any]) -> UUID:
    return make_keys(db, 5201)[0]


@pytest.fixture
def now(db: Database, conn: psycopg.Connection[Any]) -> datetime:
    return db_now(db)


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    with Receiver([HOST, "rebind.test"]) as running:
        yield running


def publish(conn: Any, now: datetime, word: str, n: int) -> list[UUID]:
    """``n`` documents titled with ``word``, oldest first (``ingest_seq`` in that order)."""
    docs = [Doc(f"Harbor {word} notice {i}", now - timedelta(minutes=n - i), BODY) for i in range(n)]
    return publish_now(conn, source(conn), docs)


def seqs(conn: Any, monitor: UUID) -> list[int]:
    return [int(r[1]) for r in matches(conn, monitor)]


def doc_ids(received: Received) -> list[str]:
    return [m["document"]["document_id"] for m in received.json["matches"]]


def counter(name: str) -> int:
    return int(METRICS.snapshot().get(f"monitor_deliveries_{name}_total", 0))


def one(r: DeliveryRunner) -> str | None:
    return run(r.deliver_one())  # type: ignore[no-any-return]


# ---- the outbox (REQ-C5-09) --------------------------------------------------------------------------------------


def test_the_outbox_cuts_rows_of_at_most_25_consecutive_matches(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    hook_url = hook(receiver)
    active = webhook_monitor(conn, account, "kittiwake", hook_url)
    paused = webhook_monitor(conn, account, "kittiwake", hook_url, status="paused")
    failing = webhook_monitor(conn, account, "kittiwake", hook_url, status="suspended", status_reason="webhook_failing")
    poll = plant_monitor(conn, account, "kittiwake", retrieval="lexical")
    publish(conn, now, "kittiwake", 60)
    sweep_and_outbox(db)
    all_seqs = seqs(conn, active)
    rows = deliveries(conn, active)
    assert [(r[1], r[2]) for r in rows] == [(all_seqs[0], all_seqs[24]), (all_seqs[25], all_seqs[49]),
                                            (all_seqs[50], all_seqs[59])]  # fmt: skip
    assert {r[3] for r in rows} == {"pending"} and {r[4] for r in rows} == {0}
    assert monitor_row(conn, active)["outbox_through"] == all_seqs[-1]
    assert len(seqs(conn, failing)) == 60  # evaluated, so matched; but not delivered
    for other in (paused, failing, poll):
        assert deliveries(conn, other) == [] and monitor_row(conn, other)["outbox_through"] == 0
    publish(conn, now, "kittiwake", 3)
    sweep_and_outbox(db)  # only the new matches; nothing twice
    rows = deliveries(conn, active)
    assert len(rows) == 4 and rows[-1][1:3] == tuple(seqs(conn, active)[60:63][i] for i in (0, 2))


# ---- one attempt: payload, headers, signature (REQ-C5-09, REQ-C5-10, REQ-B1-32) ----------------------------------


def test_a_delivery_carries_the_payload_the_header_set_and_the_signature(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    monitor = webhook_monitor(conn, account, "guillemot", hook(receiver), name="Guillemot desk")
    docs = publish(conn, now, "guillemot", 3)
    sweep_and_outbox(db)
    [(delivery, first, last, *_)] = deliveries(conn, monitor)
    before = counter("succeeded")
    assert one(runner(db, loopback_client(receiver))) == "succeeded"
    [got] = receiver.received()
    assert sorted(got.headers) == sorted(["host", "content-length", "content-type", "user-agent", "episteme-event",
                                          "episteme-delivery-id", "episteme-signature"])  # fmt: skip
    assert got.header("episteme-event") == "monitor.matches"
    assert got.header("episteme-delivery-id") == format_id(IdPrefix.DELIVERY, delivery)
    assert got.header("host") == f"{HOST}:{receiver.port}" and got.path == "/hook"
    body = got.json
    assert list(body) == ["type", "delivery_id", "monitor_id", "created_at", "matches", "resume_after", "notices"]
    assert body["type"] == "monitor.matches" and body["delivery_id"] == format_id(IdPrefix.DELIVERY, delivery)
    assert body["monitor_id"] == format_id(IdPrefix.MONITOR, monitor) and body["notices"] == []
    assert doc_ids(got) == [format_id(IdPrefix.DOCUMENT, d) for d in docs]  # match_seq order
    assert [m["match_basis"] for m in body["matches"]] == ["lexical"] * 3
    cursor = MatchCursor.decode(TEST_CURSOR_KEY, body["resume_after"], monitor_id=monitor, now=int(time.time()))
    assert cursor.match_seq == last and first < last
    assert "guillemot desk" not in got.body.decode().lower() and '"q"' not in got.body.decode()  # never q or name
    t = int(got.header("episteme-signature").split(",")[0].removeprefix("t="))
    assert abs(t - int(time.time())) < 60
    assert verify(got.header("episteme-signature"), got.body, [secret_for(TEST_MASTER, monitor, 1)], now=t)
    assert got.header("episteme-signature").count("v1=") == 1
    row = deliveries(conn, monitor)[0]
    assert row[3:6] == ("succeeded", 1, 200)
    state = monitor_row(conn, monitor)
    assert state["last_success_at"] is not None and state["consecutive_failures"] == 0
    assert counter("succeeded") == before + 1


def test_notices_carry_the_cap_and_a_degraded_leg(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    webhook_monitor(conn, account, "fulmar", hook(receiver), retrieval="hybrid", day_matches_dropped=4,
                              day_match_date=now.date())  # fmt: skip
    publish(conn, now, "fulmar", 1)
    sweep_and_outbox(db)  # no θ, no query vector: the semantic leg is off
    assert one(runner(db, loopback_client(receiver))) == "succeeded"
    notices = {n["code"]: n for n in receiver.received()[0].json["notices"]}
    assert notices["monitor-match-cap-reached"]["details"] == {"day": now.date().isoformat(), "dropped": 4}
    assert notices["retrieval-degraded"]["details"] == {"served": "lexical"}


def test_inside_the_overlap_a_delivery_is_signed_by_both_secrets_the_new_one_first(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    monitor = webhook_monitor(conn, account, "shag", hook(receiver), secret_version=2)
    conn.execute("UPDATE monitors SET prev_secret_valid_until = now() + interval '24 hours' WHERE monitor_id = %s",
                 [monitor])  # fmt: skip
    publish(conn, now, "shag", 1)
    sweep_and_outbox(db)
    assert one(runner(db, loopback_client(receiver))) == "succeeded"
    got = receiver.received()[-1]
    header = got.header("episteme-signature")
    t, new, old = header.split(",")
    v2, v1 = secret_for(TEST_MASTER, monitor, 2), secret_for(TEST_MASTER, monitor, 1)
    stamp = int(t.removeprefix("t="))
    assert verify(f"{t},{new}", got.body, [v2], now=stamp) and verify(f"{t},{old}", got.body, [v1], now=stamp)
    conn.execute("UPDATE monitors SET prev_secret_valid_until = now() - interval '1 second' WHERE monitor_id = %s",
                 [monitor])  # fmt: skip
    publish(conn, now, "shag", 1)
    sweep_and_outbox(db)
    assert one(runner(db, loopback_client(receiver))) == "succeeded"
    after = receiver.received()[-1].header("episteme-signature")
    assert after.count("v1=") == 1 and not verify(after, receiver.received()[-1].body, [v1], now=stamp)


# ---- the payload at each attempt (REQ-C5-09, REQ-B1-19) ------------------------------------------------------------


def test_a_removal_between_attempts_drops_that_match_and_an_emptied_payload_cancels(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    """REQ-B1-19's pending-webhook case: a removed document is absent from a delivery not yet sent."""
    monitor = webhook_monitor(conn, account, "puffin", hook(receiver))
    first, gone, third = publish(conn, now, "puffin", 3)
    lone = webhook_monitor(conn, account, "petrel", hook(receiver))
    [only] = publish(conn, now, "petrel", 1)
    sweep_and_outbox(db)
    receiver.script(Answer(500), Answer(500))
    r = runner(db, loopback_client(receiver))
    assert sorted(str(one(r)) for _ in range(2)) == ["failed http_500", "failed http_500"]
    remove(conn, [gone, only])
    due_now(conn, monitor)
    due_now(conn, lone)
    cancelled = counter("cancelled")
    outcomes = sorted(str(one(r)) for _ in range(2))
    assert outcomes == ["cancelled", "succeeded"]
    sent = receiver.received()
    assert len(sent) == 3  # two failed attempts, then one delivery: the emptied row sent nothing
    assert doc_ids(sent[-1]) == [format_id(IdPrefix.DOCUMENT, d) for d in (first, third)]
    last = deliveries(conn, monitor)[0][2]
    cursor = MatchCursor.decode(TEST_CURSOR_KEY, sent[-1].json["resume_after"], monitor_id=monitor,
                                now=int(time.time()))  # fmt: skip
    assert cursor.match_seq == last  # still the row's last match
    assert deliveries(conn, lone)[0][3] == "cancelled" and counter("cancelled") == cancelled + 1


# ---- order and leases (REQ-C5-09) ----------------------------------------------------------------------------------


def test_one_delivery_in_flight_per_monitor_and_the_oldest_first(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    a = webhook_monitor(conn, account, "gannet", hook(receiver))
    b = webhook_monitor(conn, account, "gannet", hook(receiver))
    publish(conn, now, "gannet", 60)
    sweep_and_outbox(db)
    r = runner(db, loopback_client(receiver))
    claims = [run(r.claim()) for _ in range(3)]
    assert claims[2] is None  # two monitors, two claims: never a second row of a monitor while one is open
    assert {c.monitor_id for c in claims[:2] if c} == {a, b}
    for c in claims[:2]:
        assert c is not None and c.first_match_seq == deliveries(conn, c.monitor_id)[0][1]  # the oldest first


def test_ordering_holds_under_four_slots(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    monitors = [webhook_monitor(conn, account, "skua", hook(receiver, f"/m{i}")) for i in range(3)]
    publish(conn, now, "skua", 75)  # 3 rows of 25 a monitor: 9 rows, 4 slots
    sweep_and_outbox(db)
    receiver.script(*[Answer(hold_s=0.15)] * 9)
    r = runner(db, loopback_client(receiver), poll=timedelta(milliseconds=20))

    async def drive() -> None:
        task = asyncio.create_task(r.run())
        try:
            await until(lambda: len(receiver.received()) == 9, within=30)
            await until(lambda: all(d[3] == "succeeded" for m in monitors for d in deliveries(conn, m)), within=30)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    run(drive())
    assert receiver.most_in_flight >= 2  # the slots ran in parallel, across monitors
    for i, monitor in enumerate(monitors):
        got = [x for x in receiver.received() if x.path == f"/m{i}"]
        firsts = [x.json["matches"][0]["document"]["document_id"] for x in got]
        expected = [deliveries(conn, monitor)[k][1] for k in range(3)]
        order = {format_id(IdPrefix.DOCUMENT, row[0]): int(row[1]) for row in matches(conn, monitor)}
        assert [order[f] for f in firsts] == expected  # each monitor's rows in order
        assert [m for x in got for m in doc_ids(x)] == sorted(order, key=order.__getitem__)  # every match, in order


def test_a_reaped_lease_returns_to_pending_and_its_late_outcome_is_discarded(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    monitor = webhook_monitor(conn, account, "eider", hook(receiver))
    publish(conn, now, "eider", 2)
    sweep_and_outbox(db)
    receiver.script(Answer(500, hold_s=1.0))
    r = runner(db, loopback_client(receiver))

    async def reaped_mid_flight() -> tuple[str, str]:
        claim = await r.claim()
        assert claim is not None
        attempt = asyncio.create_task(r.attempt(claim))
        await until(lambda: receiver.in_flight == 1, within=10)
        conn.execute(
            "UPDATE webhook_deliveries SET next_attempt_at = now() - interval '1 second' WHERE monitor_id = %s",
            [monitor],
        )  # fmt: skip  (age the lease)
        assert await r.reap() == 1
        row = deliveries(conn, monitor)[0]
        assert row[3:5] == ("pending", 1) and row[6] is None
        again = await r.claim()  # claimed again while the first attempt is still in flight
        assert again is not None and again.attempts == 2
        late = await attempt  # the 500 arrives now: the row is delivering again, but not for this attempt
        assert deliveries(conn, monitor)[0][3:7] == ("delivering", 2, None, None)
        return late, await r.attempt(again)

    assert run(reaped_mid_flight()) == ("discarded", "succeeded")
    state = monitor_row(conn, monitor)
    assert (state["failing_since"], state["consecutive_failures"]) == (None, 0)  # not a receiver failure
    assert deliveries(conn, monitor)[0][3:6] == ("succeeded", 2, 200)


def test_a_reaped_sixth_lease_is_dropped(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    monitor = webhook_monitor(conn, account, "smew", hook(receiver))
    publish(conn, now, "smew", 1)
    sweep_and_outbox(db)
    conn.execute("UPDATE webhook_deliveries SET attempts = 5 WHERE monitor_id = %s", [monitor])
    r = runner(db, loopback_client(receiver))
    claim = run(r.claim())
    assert claim is not None and claim.attempts == 6
    conn.execute("UPDATE webhook_deliveries SET next_attempt_at = now() - interval '1 second' WHERE monitor_id = %s",
                 [monitor])  # fmt: skip
    dropped = counter("dropped")
    assert run(r.reap()) == 1
    assert deliveries(conn, monitor)[0][3] == "dropped" and counter("dropped") == dropped + 1
    assert run(r.attempt(claim)) == "discarded" and receiver.received() == []


# ---- retries (REQ-C5-11, REQ-B1-32) --------------------------------------------------------------------------------


def lag(conn: Any, monitor: UUID) -> timedelta:
    """From the attempt's claim to its next attempt: the delay plus the attempt's own few milliseconds."""
    row = conn.execute("SELECT next_attempt_at - last_attempt_at FROM webhook_deliveries WHERE monitor_id = %s",
                       [monitor]).fetchone()  # fmt: skip
    return row[0]  # type: ignore[no-any-return]


def test_the_ladder_the_codes_retry_after_a_redirect_and_dropped(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    monitor = webhook_monitor(conn, account, "scoter", hook(receiver))
    publish(conn, now, "scoter", 1)
    sweep_and_outbox(db)
    receiver.script(
        Answer(500),
        Answer(429, {"Retry-After": "7200"}),
        Answer(302, {"Location": METADATA_REDIRECT}),
        Answer(503, {"Retry-After": "Tue, 01 Dec 2099 00:00:00 GMT"}),
        Answer(404),
        Answer(500),
    )
    r = runner(db, loopback_client(receiver))
    before = {name: counter(name) for name in ("failed_http_5xx", "failed_redirect", "failed_http_4xx", "dropped")}
    assert one(r) == "failed http_500"
    assert timedelta(seconds=47) <= lag(conn, monitor) <= timedelta(seconds=73)  # 1 min ±20%
    state = monitor_row(conn, monitor)
    assert state["failing_since"] is not None and state["consecutive_failures"] == 1
    assert state["last_failure_reason"] == "http_500"
    due_now(conn, monitor)
    assert one(r) == "failed http_429"
    assert timedelta(seconds=7200) <= lag(conn, monitor) <= timedelta(seconds=7205)  # max(10 min ±20%, 7,200 s)
    due_now(conn, monitor)
    connections = receiver.connections
    assert one(r) == "failed redirect"
    assert receiver.connections == connections + 1  # the 302 was not followed (and its target is never reached)
    assert deliveries(conn, monitor)[0][5:7] == (302, "redirect")
    due_now(conn, monitor)
    assert one(r) == "failed http_503"
    assert timedelta(hours=24) <= lag(conn, monitor) <= timedelta(hours=24, seconds=5)  # a date decades away: 24 h cap
    due_now(conn, monitor)
    assert one(r) == "failed http_404"
    due_now(conn, monitor)
    assert one(r) == "failed http_500, dropped"
    row = deliveries(conn, monitor)[0]
    assert row[3:7] == ("dropped", 6, 500, "http_500")
    assert conn.execute("SELECT next_attempt_at FROM webhook_deliveries WHERE monitor_id = %s",
                        [monitor]).fetchone() == (None,)  # fmt: skip
    state = monitor_row(conn, monitor)
    assert state["consecutive_failures"] == 6 and state["status"] == "active"  # 6 failures but not 72 h
    assert counter("failed_http_5xx") == before["failed_http_5xx"] + 3
    assert counter("failed_redirect") == before["failed_redirect"] + 1
    assert counter("failed_http_4xx") == before["failed_http_4xx"] + 2
    assert counter("dropped") == before["dropped"] + 1
    assert one(r) is None  # dropped is final


def test_a_success_clears_the_failure_state(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    monitor = webhook_monitor(conn, account, "goosander", hook(receiver))
    age_failing(conn, monitor, timedelta(hours=5), 3)
    publish(conn, now, "goosander", 1)
    sweep_and_outbox(db)
    assert one(runner(db, loopback_client(receiver))) == "succeeded"
    state = monitor_row(conn, monitor)
    assert (state["failing_since"], state["consecutive_failures"], state["last_failure_reason"]) == (None, 0, None)
    assert state["last_success_at"] is not None


# ---- suspension (REQ-C5-12) ----------------------------------------------------------------------------------------


def test_suspension_at_72_hours_with_six_failures_and_at_once_on_a_410(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    due = webhook_monitor(conn, account, "merganser", hook(receiver, "/due"))
    young = webhook_monitor(conn, account, "merganser", hook(receiver, "/young"))
    few = webhook_monitor(conn, account, "merganser", hook(receiver, "/few"))
    gone = webhook_monitor(conn, account, "merganser", hook(receiver, "/gone"))
    age_failing(conn, due, timedelta(hours=72, minutes=1), 5)
    age_failing(conn, young, timedelta(hours=71, minutes=59), 5)
    age_failing(conn, few, timedelta(hours=90), 4)
    publish(conn, now, "merganser", 30)  # two rows a monitor
    sweep_and_outbox(db)
    for ago, monitor in enumerate((gone, few, young, due), start=1):  # one outbox, one now(): order the claims
        conn.execute("UPDATE webhook_deliveries SET next_attempt_at = now() - %s WHERE monitor_id = %s",
                     [timedelta(seconds=ago), monitor])  # fmt: skip
    receiver.script(*[Answer(500)] * 3, Answer(410))
    r = runner(db, loopback_client(receiver))
    before = {name: counter(name) for name in ("failed_http_5xx", "failed_http_410", "cancelled")}
    by_path: dict[str, str | None] = {}
    for path in ("/due", "/young", "/few", "/gone"):
        claim = run(r.claim())
        assert claim is not None
        by_path[claim.monitor_id.hex] = run(r.attempt(claim))
        assert receiver.received()[-1].path == path
    assert by_path[due.hex] == "failed http_500, monitor suspended"
    assert by_path[young.hex] == "failed http_500" and by_path[few.hex] == "failed http_500"
    assert by_path[gone.hex] == "failed http_410, monitor suspended"
    for monitor in (due, gone):
        state = monitor_row(conn, monitor)
        assert (state["status"], state["status_reason"]) == ("suspended", "webhook_failing")
        assert [d[3] for d in deliveries(conn, monitor)] == ["cancelled", "cancelled"]  # pending ones cancelled
    for monitor, failures in ((young, 6), (few, 5)):
        state = monitor_row(conn, monitor)
        assert state["status"] == "active" and state["consecutive_failures"] == failures
        assert [d[3] for d in deliveries(conn, monitor)] == ["pending", "pending"]
    assert counter("failed_http_5xx") == before["failed_http_5xx"] + 3
    assert counter("failed_http_410") == before["failed_http_410"] + 1
    assert counter("cancelled") == before["cancelled"] + 4  # each suspended monitor's two rows


def test_an_answer_from_a_replaced_url_leaves_the_failure_state_alone(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    """§7.4: a new ``webhook_url`` clears the failure state and leaves open deliveries. A 410 from the old URL,
    arriving after the change, is recorded on its row but neither fails nor suspends the monitor."""
    monitor = webhook_monitor(conn, account, "garganey", hook(receiver, "/old"))
    publish(conn, now, "garganey", 1)
    sweep_and_outbox(db)
    receiver.script(Answer(410, hold_s=1.0))
    r = runner(db, loopback_client(receiver))

    async def replaced_mid_flight() -> str:
        claim = await r.claim()
        assert claim is not None
        attempt = asyncio.create_task(r.attempt(claim))
        await until(lambda: receiver.in_flight == 1, within=10)
        conn.execute("UPDATE monitors SET webhook_url = %s WHERE monitor_id = %s", [hook(receiver, "/new"), monitor])
        return await attempt

    assert run(replaced_mid_flight()) == "failed http_410, the URL changed"
    state = monitor_row(conn, monitor)
    assert (state["status"], state["failing_since"], state["consecutive_failures"]) == ("active", None, 0)
    assert deliveries(conn, monitor)[0][3:7] == ("pending", 1, 410, "http_410")
    due_now(conn, monitor)
    assert one(r) == "succeeded" and receiver.received()[-1].path == "/new"  # the next attempt goes to the new URL


def test_a_deleted_monitor_s_late_outcome_touches_nothing_and_a_paused_one_is_not_claimed(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    """§7.4's last rows: a monitor deleted during an attempt (its rows go with it), and a paused monitor's rows held
    until it is active again."""
    deleted = webhook_monitor(conn, account, "pochard", hook(receiver, "/deleted"))
    paused = webhook_monitor(conn, account, "pochard", hook(receiver, "/paused"))
    publish(conn, now, "pochard", 1)
    sweep_and_outbox(db)
    conn.execute("UPDATE monitors SET status = 'paused' WHERE monitor_id = %s", [paused])
    receiver.script(Answer(500, hold_s=1.0))
    r = runner(db, loopback_client(receiver))

    async def deleted_mid_flight() -> str:
        claim = await r.claim()
        assert claim is not None and claim.monitor_id == deleted
        attempt = asyncio.create_task(r.attempt(claim))
        await until(lambda: receiver.in_flight == 1, within=10)
        conn.execute("DELETE FROM monitors WHERE monitor_id = %s", [deleted])
        return await attempt

    assert run(deleted_mid_flight()) == "discarded"
    assert deliveries(conn, deleted) == []
    assert one(r) is None and [d[3] for d in deliveries(conn, paused)] == ["pending"]  # held while paused
    conn.execute("UPDATE monitors SET status = 'active' WHERE monitor_id = %s", [paused])
    assert one(r) == "succeeded" and receiver.received()[-1].path == "/paused"


def test_cancellations_by_the_transitions_count_in_the_metric(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    """§7.8's ``cancelled``: rows cancelled by M4a.1's transitions (here the master-leak transition) count, as the
    slots' own do."""
    from es.monitors import lifecycle
    from tests.db.jobs import connect

    monitor = webhook_monitor(conn, account, "shoveler", hook(receiver))
    publish(conn, now, "shoveler", 30)
    sweep_and_outbox(db)
    cancelled = counter("cancelled")

    async def reset() -> int:
        async with await connect(db.dsn) as c, c.transaction():
            return await lifecycle.master_replaced(c)

    assert run(reset()) >= 1
    assert [d[3] for d in deliveries(conn, monitor)] == ["cancelled", "cancelled"]
    assert counter("cancelled") == cancelled + 2


# ---- the guard at every attempt (REQ-B1-32, REQ-A3-19) -------------------------------------------------------------

BAD_ADDRESSES = {
    "loop.test": ["127.0.0.1"],  # loopback
    "lan.test": ["10.0.0.1"],  # RFC 1918
    "link.test": ["169.254.1.1"],  # link-local
    "meta.test": ["169.254.169.254"],  # metadata
    "mapped.test": ["8.8.8.8", "::ffff:127.0.0.1"],  # IPv4-mapped IPv6 beside a public address: any one refuses
}
STATIC = ["https://2130706433:{port}/h", "https://0x7f000001:{port}/h", "https://loop.test.:{port}/h"]


def test_the_guard_runs_before_every_attempt_and_a_refusal_sends_nothing(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    """Production's policy (no seam): each URL, stored as if it had passed at creation, is refused at send with
    ``ssrf_refused`` and nothing reaches the receiver on 127.0.0.1. The rebinding name was public at its check."""
    resolver = RebindingResolver("rebind.test", ["8.8.8.8"], ["127.0.0.1"])
    resolver.table.update(BAD_ADDRESSES)
    client = GuardedClient(resolver)
    rebind = f"https://rebind.test:{receiver.port}/h"
    assert run(client.check(rebind)) is None  # public when it was checked
    urls = [f"https://{h}:{receiver.port}/h" for h in BAD_ADDRESSES] + [s.format(port=receiver.port) for s in STATIC]
    monitors = [webhook_monitor(conn, account, "brant", url) for url in [*urls, rebind]]
    publish(conn, now, "brant", 1)
    sweep_and_outbox(db)
    refused = counter("failed_ssrf_refused")
    r = runner(db, client)
    outcomes = [one(r) for _ in monitors]
    assert outcomes == ["failed ssrf_refused"] * len(monitors)
    assert receiver.connections == 0 and receiver.received() == []
    for monitor in monitors:
        assert deliveries(conn, monitor)[0][3:7] == ("pending", 1, None, "ssrf_refused")
        assert monitor_row(conn, monitor)["last_failure_reason"] == "ssrf_refused"
    assert counter("failed_ssrf_refused") == refused + len(monitors)


# ---- the master leak (REQ-C5-10) -----------------------------------------------------------------------------------


def test_a_leak_drill_gives_secret_reset_required_for_every_webhook_monitor(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    from es.config.secrets import SecretFiles
    from es.ops import admin
    from tests.support.search import as_api

    url = hook(receiver)
    active = webhook_monitor(conn, account, "teal", url, secret_version=3)
    conn.execute("UPDATE monitors SET prev_secret_valid_until = now() + interval '1 hour' WHERE monitor_id = %s",
                 [active])  # fmt: skip
    paused = webhook_monitor(conn, account, "teal", url)
    failing = webhook_monitor(conn, account, "teal", url, status="suspended", status_reason="webhook_failing")
    poll = plant_monitor(conn, account, "teal", retrieval="lexical")
    publish(conn, now, "teal", 30)
    sweep_and_outbox(db)
    conn.execute("UPDATE monitors SET status = 'paused' WHERE monitor_id = %s", [paused])  # its rows are held
    r = runner(db, loopback_client(receiver))
    in_flight = run(r.claim())
    assert in_flight is not None and in_flight.monitor_id == active
    args = admin._parser().parse_args(["webhook", "master-replaced", "--reason", "drill"])
    message = run(admin._run(args, as_api(db.dsn), SecretFiles("test")))
    assert message.startswith("webhook master replaced: 3 webhook monitors")
    for monitor in (active, paused, failing):
        state = monitor_row(conn, monitor)
        assert (state["status"], state["status_reason"]) == ("suspended", "secret_reset_required"), monitor
        assert state["prev_secret_valid_until"] is None
        assert {d[3] for d in deliveries(conn, monitor)} <= {"cancelled"}
    assert {d[3] for d in deliveries(conn, active)} == {"cancelled"} and len(deliveries(conn, paused)) == 2
    assert monitor_row(conn, poll)["status"] == "active"
    audit = conn.execute("SELECT actor, object_kind, new_value FROM audit_log "
                         "WHERE action = 'webhook_master_replaced'").fetchall()  # fmt: skip
    assert audit == [("es-admin", "monitors", {"status_reason": "secret_reset_required", "monitors": 3,
                                              "reason": "drill"})]  # fmt: skip
    assert run(r.attempt(in_flight)) == "discarded" and receiver.received() == []  # its outcome touches no row
    assert one(r) is None  # nothing is claimable: no monitor is active
    with pytest.raises(admin.AdminError, match="no secret files"):
        run(admin._run(args, as_api(db.dsn), None))


def _sent_bodies(receiver: Receiver) -> str:
    return " ".join(x.body.decode() + json.dumps(x.headers) for x in receiver.received())


def test_an_unexpected_failure_in_one_attempt_leaves_the_lease_to_the_reaper(
    db: Database, *, conn: Any, account: UUID, now: datetime, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor = webhook_monitor(conn, account, "wigeon", hook(receiver))
    publish(conn, now, "wigeon", 1)
    sweep_and_outbox(db)
    client = loopback_client(receiver)

    async def broken(url: str, body: bytes, headers: Any) -> SendResult:
        raise RuntimeError("a bug")

    monkeypatch.setattr(client, "send", broken)
    r = runner(db, client)
    claim = run(r.claim())
    assert claim is not None
    run(r._attempt_safely(claim))  # logged, not raised
    assert deliveries(conn, monitor)[0][3] == "delivering"
    conn.execute("UPDATE webhook_deliveries SET next_attempt_at = now() - interval '1 second' WHERE monitor_id = %s",
                 [monitor])  # fmt: skip
    assert run(r.reap()) == 1 and deliveries(conn, monitor)[0][3] == "pending"
    assert _sent_bodies(receiver) == ""


def test_the_worker_runs_the_slots_as_a_resident_loop(
    db: Database, conn: Any, account: UUID, now: datetime, receiver: Receiver
) -> None:
    """``Worker(deliveries=…)`` (M4a.4; §3.8): the slots run beside the job loops over the worker's own pool and stop
    with it; a due row is delivered without any job."""
    from es.worker.kinds import SLOTS as WORKER_SLOTS
    from es.worker.worker import Worker
    from tests.fakes.queue_kinds import FAST, registry

    assert WORKER_SLOTS["deliveries"].size == SLOTS  # §3.8.1's four places, one number
    monitor = webhook_monitor(conn, account, "dunlin", hook(receiver))
    publish(conn, now, "dunlin", 2)
    sweep_and_outbox(db)
    client = loopback_client(receiver)

    def slots(pool: Any) -> DeliveryRunner:
        return DeliveryRunner(pool.connection, TEST_MASTER, TEST_CURSOR_KEY, client, poll=timedelta(milliseconds=50))

    async def serve() -> None:
        worker = Worker(as_worker(db.dsn), registry(), FAST, deliveries=slots)
        task = asyncio.create_task(worker.run())
        try:
            await until(lambda: deliveries(conn, monitor)[0][3] == "succeeded", within=20)
        finally:
            worker.stop()
            await asyncio.wait_for(task, 10)

    run(serve())
    assert len(receiver.received()) == 1
