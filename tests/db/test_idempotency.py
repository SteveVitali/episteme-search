"""Admission step 10 and the idempotency store against Postgres (M3.2 AC4, AC5, AC6, AC9; REQ-A3-16, REQ-B1-36,
REQ-F2-09; discharged: REQ-C1-27's idempotency workload, REQ-B2-20's replay of a removed document, REQ-B2-31's TTL test
of the store (D-M1.7a-1); spec Part 01 §1.8, Part 03 §3.9.5, §3.6.1, Part 08 §8.6, Part 02 §2.8, §2.12).

The routes that use step 10 arrive later (EP-06: M3.5, M3.6; EP-05: M3.7; EP-08, EP-14: M4a), so step 10 is driven
here through fixture-only entries shaped as EP-06 and EP-08 (``tests/support/idempotency.py``) over the admission chain
as ``production_app`` builds it. Tests never move the database clock (I-12): a lapsed claim is a row aged as the owner,
and the purge runs ``expire_short`` on a fake clock.
"""

from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

import psycopg
import pytest
from starlette.testclient import TestClient

from es.api.problems import ProblemError
from es.clock import FakeClock
from es.search.frozen import expire_short
from es.shell.admission import AdmissionContext
from es.shell.auth import AUTH, AuthOutcome
from es.shell.idempotency import IDEMPOTENCY, Claim, IdempotencyStore, expire
from es.shell.keys import PgKeyStore, secret_sha256
from tests.db.search_rows import Doc, outlet, remove
from tests.db.test_metering import counters, events, rebuilt, today
from tests.db.test_search_pipeline import put
from tests.db.test_usage_quota_headers import quota
from tests.support.api import assert_problem, client
from tests.support.database import Database
from tests.support.idempotency import (
    ASK,
    MONITORS,
    Killed,
    Scripted,
    effects,
    idem_app,
    make_effects_table,
    records,
)
from tests.support.pipeline import as_worker, job, record_opt_out, run
from tests.support.search import DsnConnections, as_api
from tests.support.shell import db_now, make_keys, owner
from tests.support.warcgen import canary

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."
QUERY = canary("QUERY", "idempotency-workload")
SECRET = canary("SECRET", "idempotency-webhook-secret")


def post(app: Any, key: str, path: str, body: dict[str, Any], idem: str | None = "k-1", **headers: str) -> Any:
    sent = dict(headers)
    if idem is not None:
        sent["Idempotency-Key"] = idem
    return client(app, key=key).post(path, json=body, headers=sent)


def killed(app: Any, key: str, path: str, body: dict[str, Any], idem: str) -> None:
    """A request whose process dies in its handler (``Killed`` reaches the server, uncaught)."""
    raw = TestClient(app, raise_server_exceptions=True, headers={"Authorization": f"Bearer {key}"})
    with pytest.raises(Killed):
        raw.post(path, json=body, headers={"Idempotency-Key": idem})


@pytest.fixture
def account(db: Database) -> tuple[UUID, str]:
    found, [key] = make_keys(db, 3201)
    make_effects_table(db)
    return found, key


# ---- AC5 (REQ-A3-16, REQ-B1-36): retries through timeouts, a kill, one effect, one charge -------------------------


def test_retries_through_a_timeout_yield_one_call_one_charge_and_a_faithful_replay(
    db: Database, account: tuple[UUID, str]
) -> None:
    """A client whose response is lost retries: while the first request still runs, the retry is 409
    ``idempotency-in-flight`` with ``Retry-After: 1`` and the same key with another body is 422; once it completed, the
    retry is the stored status and body with ``Idempotent-Replayed: true`` and a new request id. One vendor call, one
    ``ask_daily`` unit (the refusals at step 10 come before step 11), one kept event plus the replay's ``unmetered``
    event, and the rebuild equals the counters."""
    acct, key = account
    script = Scripted(gate=threading.Event())
    app = idem_app(db, script)
    lost: list[Any] = []
    first = threading.Thread(target=lambda: lost.append(post(app, key, ASK, {"question": "harbor ferry"})))
    first.start()
    try:
        assert script.entered.wait(10)
        busy = post(app, key, ASK, {"question": "harbor ferry"})
        body = assert_problem(busy, "idempotency-in-flight")
        assert busy.headers["retry-after"] == "1" and body["retry_after"] == 1
        reused = post(app, key, ASK, {"question": "another question"})
        assert_problem(reused, "idempotency-key-reuse")
        assert script.vendor_calls == 0  # neither retry ran the handler
    finally:  # a failed check must not leave the first request held open (the test would hang)
        script.gate.set()  # type: ignore[union-attr]
        first.join(10)
    [original] = lost
    assert original.status_code == 200 and "idempotent-replayed" not in original.headers
    replay = post(app, key, ASK, {"question": "harbor ferry"})
    assert replay.status_code == 200 and replay.headers["idempotent-replayed"] == "true"
    assert replay.content == original.content and replay.headers["content-type"] == original.headers["content-type"]
    assert replay.headers["episteme-request-id"] != original.headers["episteme-request-id"]
    assert script.vendor_calls == 1
    assert counters(db) == {(acct, "search_daily"): 1, (acct, "ask_daily"): 1} == rebuilt(db)
    assert [(e["endpoint_id"], e["endpoint_class"], e["units"], e["quota"]) for e in events(db)] == [
        (6, "synthesis", 100, "ask_daily"), (6, "unmetered", 0, None)
    ]  # fmt: skip
    # Step 10's refusals and the replay carry the current rate_minute only (no daily quota was charged); the original
    # carries its two daily quotas (RFC 9651 parsed, REQ-B1-35).
    assert [list(quota(r)) for r in (busy, reused, replay)] == [["rate_minute"]] * 3
    assert list(quota(original)) == ["rate_minute", "search_daily", "ask_daily"]
    # A different key is another scope: it runs.
    assert post(app, key, ASK, {"question": "harbor ferry"}, idem="k-2").headers.get("idempotent-replayed") is None
    assert script.vendor_calls == 2


def test_a_kill_between_the_effect_and_the_completion_leaves_neither_and_the_retry_creates_once(
    db: Database, account: tuple[UUID, str]
) -> None:
    """The creating style (EP-08, EP-14): the completion is the last statement of the creating transaction. A kill
    after the effect's statement and before the completion rolls back both; the claim, never released, holds the key
    (409) for its 2 minutes; past them the retry claims, creates and completes: one resource. Its replay creates
    nothing. The killed attempt's daily unit is §8.6's crash drift (charged, never settled), which ``quota_check``
    expects; the ledger holds one charge."""
    acct, key = account
    script = Scripted(kill=True)
    app = idem_app(db, script)
    killed(app, key, MONITORS, {"name": "harbor"}, "m-1")
    assert effects(db) == 0
    [claim] = records(db)
    assert claim["status_code"] is None and claim["expires_at"] - claim["created_at"] == timedelta(minutes=2)
    script.kill = False
    assert_problem(post(app, key, MONITORS, {"name": "harbor"}, idem="m-1"), "idempotency-in-flight")
    owner(
        db,
        "UPDATE idempotency_records SET created_at = created_at - interval '3 minutes', "
        "expires_at = expires_at - interval '3 minutes'",
    )  # fmt: skip  -- the claim's 2 minutes have passed
    created = post(app, key, MONITORS, {"name": "harbor"}, idem="m-1")
    assert created.status_code == 201 and effects(db) == 1
    [done] = records(db)
    assert done["status_code"] == 201 and done["expires_at"] - done["created_at"] == timedelta(hours=24)
    replay = post(app, key, MONITORS, {"name": "harbor"}, idem="m-1")
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true"
    assert replay.content == created.content and effects(db) == 1 and script.created == 2
    assert [(e["status"], e["quota"]) for e in events(db)] == [(201, "read_daily"), (201, None)]
    assert counters(db)[(acct, "read_daily")] == 2 and rebuilt(db)[(acct, "read_daily")] == 1  # drift 1: the crash


def test_a_completion_after_the_claim_was_taken_over_rolls_the_creation_back(
    db: Database, account: tuple[UUID, str]
) -> None:
    """§3.9.5: the completion changes no row when the claim's ``created_at`` is no longer the row's (a holder past its
    2 minutes was taken over): ``ClaimLost`` rolls the creating transaction back and the request is 409, so the
    retry that took the key over is the only creation."""
    acct, key = account
    script = Scripted()
    original = script.create

    async def taken_over(ctx: Any) -> Any:
        owner(db, "UPDATE idempotency_records SET created_at = created_at - interval '1 second'")  # another holder
        return await original(ctx)

    script.create = taken_over  # type: ignore[method-assign]
    app = idem_app(db, script)  # the entries bind the handler here
    assert_problem(post(app, key, MONITORS, {"name": "harbor"}, idem="m-2"), "idempotency-in-flight")
    assert effects(db) == 0 and records(db)[0]["status_code"] is None
    assert counters(db).get((acct, "read_daily")) is None and events(db) == []  # a 409 refunds


# ---- AC4 (REQ-F2-09): the store's checks, stored and released outcomes, the 2-minute claim, the purge, a secret ----


def test_the_store_refuses_a_record_past_24_hours_and_a_status_without_its_response(db: Database) -> None:
    acct, _ = make_keys(db, 3202)
    insert = ("INSERT INTO idempotency_records (account_id, scope_hash, fingerprint, created_at, expires_at, "
              "status_code, response) VALUES (%s, %s, '\\x00', now(), now() + %s, %s, %s)")  # fmt: skip
    for n, (life, status, response) in enumerate([("25 hours", None, None), ("1 hour", 200, None),
                                                  ("1 hour", None, b"{}")]):  # fmt: skip
        with pytest.raises(psycopg.errors.CheckViolation):
            owner(db, insert, [acct, bytes([n]), timedelta(hours=25) if life == "25 hours" else timedelta(hours=1),
                               status, response])  # fmt: skip
    owner(db, insert, [acct, b"\x09", timedelta(hours=24), 200, b"{}"])  # 24 h exactly is the bound


def test_stored_outcomes_replay_and_released_ones_run_anew(db: Database, account: tuple[UUID, str]) -> None:
    """§1.8: 2xx, 400, 404 and 422 are stored (a stored problem replays, its ``request_id`` re-stamped with the new
    response's id, §1.4.3); any other status (a 429 at step 11, a 503, a 500) releases the claim, so the retry runs."""
    acct, key = account
    script = Scripted(fail=ProblemError("not-found", "No resource exists at this path."))
    app = idem_app(db, script)
    gone = post(app, key, ASK, {"question": "q1"}, idem="s-404")
    assert_problem(gone, "not-found")
    again = post(app, key, ASK, {"question": "q1"}, idem="s-404")
    body = assert_problem(again, "not-found")  # the client's check: request_id == this response's id
    assert again.headers["idempotent-replayed"] == "true" and body["request_id"] != gone.json()["request_id"]
    assert script.vendor_calls == 1
    for problem in (ProblemError("service-unavailable", "Briefly unavailable.", retry_after=1),
                    ProblemError("internal", "Unexpected.")):  # fmt: skip
        script.fail = problem
        assert post(app, key, ASK, {"question": "q2"}, idem=f"r-{problem.status}").status_code == problem.status
        assert post(app, key, ASK, {"question": "q2"}, idem=f"r-{problem.status}").status_code == problem.status
    assert script.vendor_calls == 5  # each released outcome ran again
    owner(
        db,
        "INSERT INTO quota_counters (account_id, quota, window_start, used) VALUES (%s, 'ask_daily', %s, 3) "
        "ON CONFLICT (account_id, quota, window_start) DO UPDATE SET used = 3",
        [acct, today(db)],
    )  # Ask 3: spent
    script.fail = None
    assert_problem(post(app, key, ASK, {"question": "q3"}, idem="r-429"), "quota-exceeded")
    assert not [r for r in records(db) if r["status_code"] is None]  # every claim was completed or released
    owner(db, "DELETE FROM quota_counters")
    assert post(app, key, ASK, {"question": "q3"}, idem="r-429").status_code == 200  # the 429 was released


def test_an_invalid_key_is_refused_and_a_post_without_one_is_not_recorded(
    db: Database, account: tuple[UUID, str]
) -> None:
    """§1.4.1: 1 to 255 visible ASCII characters; and the header is optional."""
    _, key = account
    app = idem_app(db, Scripted())
    for bad in ("x" * 256, "a b"):
        assert_problem(post(app, key, ASK, {"question": "q"}, idem=bad), "invalid-request")
    assert post(app, key, ASK, {"question": "q"}, idem=None).status_code == 200
    assert post(app, key, ASK, {"question": "q"}, idem="!" * 255).status_code == 200
    assert len(records(db)) == 1


def test_the_fingerprint_binds_body_accept_and_version(db: Database, account: tuple[UUID, str]) -> None:
    """The fingerprint is the canonical JSON of the body with the raw ``Accept`` and ``Episteme-Api-Version``: the same
    members in another order and spacing replay; another ``Accept`` is another request (422)."""
    _, key = account
    script = Scripted()
    app = idem_app(db, script)
    assert post(app, key, ASK, {"question": "q"}, idem="f-1").status_code == 200
    reordered = client(app, key=key).post(ASK, content=b'{ "question" : "q" }', headers={
        "Idempotency-Key": "f-1", "Content-Type": "application/json"})  # fmt: skip
    assert reordered.headers["idempotent-replayed"] == "true"
    assert_problem(post(app, key, ASK, {"question": "q"}, idem="f-1", Accept="text/event-stream"),
                   "idempotency-key-reuse")  # fmt: skip
    assert script.vendor_calls == 1


def test_a_webhook_secret_is_never_stored_and_a_replay_re_derives_it(db: Database, account: tuple[UUID, str]) -> None:
    """REQ-F2-09, I-8: a ``SECRET`` canary returned as ``webhook_secret`` reaches the response and nowhere in
    ``idempotency_records`` (its bytes scanned as text and as UTF-8); the record keeps the secret's version, and a
    replay re-derives it through the store's hook (M4a's derivation). A store without the hook fails closed (500) and
    creates nothing."""
    acct, key = account
    derived: list[int] = []

    async def rederive(body: dict[str, Any], version: int) -> str:
        derived.append(version)
        return SECRET  # HMAC(master, monitor_id, version) gives back the same secret

    script = Scripted(secret=SECRET, secret_version=3)
    app = idem_app(db, script, rederive=rederive)
    created = post(app, key, MONITORS, {"name": "harbor"}, idem="w-1")
    assert created.status_code == 201 and created.json()["data"]["webhook_secret"] == SECRET
    held = owner(db, "SELECT count(*) FROM idempotency_records t WHERE t::text LIKE %s OR position(%s IN response) > 0",
                 [f"%{SECRET}%", SECRET.encode()])  # fmt: skip
    assert held == [(0,)]
    [record] = records(db)
    assert record["response"]["secret_version"] == 3 and '"webhook_secret":null' in record["response"]["body"]
    replay = post(app, key, MONITORS, {"name": "harbor"}, idem="w-1")
    assert replay.headers["idempotent-replayed"] == "true" and replay.content == created.content and derived == [3]
    blind = idem_app(db, script)
    assert_problem(post(blind, key, MONITORS, {"name": "harbor"}, idem="w-1"), "internal")
    assert effects(db) == 1 and script.created == 1 and acct


# ---- AC6: REQ-B2-20 (a removed document is not replayed), REQ-C1-27 (query text only in the store, 24 h) ----------


def test_a_stored_response_citing_a_removed_document_is_deleted_and_runs_anew(
    db: Database, account: tuple[UUID, str]
) -> None:
    """REQ-B2-20 (§2.8, discharged): before a replay the stored response's document ids are re-checked; one no longer
    listable deletes the record and the request runs as a first use (a new call, a new charge)."""
    acct, key = account
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        now = db_now(db)
        o = outlet(conn, "replay.example")
        docs = [Doc(f"Harbor ferry report {i}", now - timedelta(hours=i + 1), BODY) for i in range(2)]
        cited = [put(conn, o, [d])[0] for d in docs]
    script = Scripted(cite=cited)
    app = idem_app(db, script)
    first = post(app, key, ASK, {"question": "q"}, idem="d-1")
    assert first.status_code == 200 and f"doc_{cited[1]}" in first.text
    assert post(app, key, ASK, {"question": "q"}, idem="d-1").headers["idempotent-replayed"] == "true"
    with db.connect() as conn:
        remove(conn, [cited[1]])
    script.cite = cited[:1]
    anew = post(app, key, ASK, {"question": "q"}, idem="d-1")
    assert anew.status_code == 200 and "idempotent-replayed" not in anew.headers
    assert f"doc_{cited[1]}" not in anew.text and script.vendor_calls == 2
    assert counters(db)[(acct, "ask_daily")] == 2
    assert post(app, key, ASK, {"question": "q"}, idem="d-1").content == anew.content  # the new record replays


def _holding(db: Database, word: str) -> set[str]:
    """Every table whose rows hold ``word``, as text or inside a bytea column (shown as hex in a row's text)."""
    tables = [r[0] for r in owner(db, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
    return {
        t for t in tables
        if owner(db, f'SELECT count(*) FROM "{t}" r WHERE r::text LIKE %s OR r::text LIKE %s',  # noqa: S608
                 [f"%{word}%", f"%{word.encode().hex()}%"])[0][0]
    }  # fmt: skip


def test_query_text_reaches_only_the_idempotency_store_and_leaves_it_at_24_hours(
    db: Database, account: tuple[UUID, str]
) -> None:
    """REQ-C1-27 (discharged) and REQ-B2-31's idempotency TTL (D-M1.7a-1): after a workload of Ask-shaped requests with
    and without keys, a ``QUERY`` canary appears in ``idempotency_records`` only (never in the usage tables), and
    ``expire_short`` keeps the record before ``created_at`` + 24 h and deletes it at that time."""
    _, key = account
    app = idem_app(db, Scripted())
    for n in range(2):  # Ask 3 a day (Q-55): two with a key, one without
        assert post(app, key, ASK, {"question": f"harbor {QUERY} {n}"}, idem=f"c-{n}").status_code == 200
    assert post(app, key, ASK, {"question": f"harbor {QUERY} plain"}, idem=None).status_code == 200
    assert _holding(db, QUERY) == {"idempotency_records"}
    born = max(r["created_at"] for r in records(db))

    async def sweep(at: Any, name: str) -> None:
        async with job(as_worker(db.dsn), "expire_short", name) as ctx:
            await expire_short(ctx, FakeClock(at))

    run(sweep(born + timedelta(hours=24) - timedelta(seconds=1), "before"))
    assert len(records(db)) == 2
    run(sweep(born + timedelta(hours=24), "at"))
    assert records(db) == [] and _holding(db, QUERY) == set()


def test_expire_deletes_a_claim_at_its_two_minutes_and_a_record_at_its_24_hours(
    db: Database, account: tuple[UUID, str]
) -> None:
    """§3.6.1: ``idempotency_records`` at ``expires_at``: a claim's (2 minutes) and a completed record's (24 h)."""
    _, key = account
    script = Scripted(kill=True)
    app = idem_app(db, script)
    killed(app, key, MONITORS, {"name": "x"}, "e-1")
    assert post(app, key, ASK, {"question": "q"}, idem="e-2").status_code == 200
    claim, done = records(db)

    async def purge(at: Any) -> int:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_worker"), autocommit=True) as conn:
            return await expire(conn, at)

    assert asyncio.run(purge(claim["expires_at"] - timedelta(microseconds=1))) == 0
    assert asyncio.run(purge(claim["expires_at"])) == 1
    assert asyncio.run(purge(done["created_at"] + timedelta(hours=24))) == 1 and records(db) == []


def test_a_streamed_ask_stores_its_events_in_order_and_replays_them(db: Database, account: tuple[UUID, str]) -> None:
    """Deliverable 6's stream hook (M3.6 calls it): a stream's frames are recorded in order and stored on ``done``; a
    retry with the same key and request (``Accept: text/event-stream``) replays the events in order, then closes,
    with ``Idempotent-Replayed: true``. A stream that ends in ``error`` (or is closed before ``done``) releases its
    claim, so the retry runs anew."""
    acct, key = account
    store = IdempotencyStore(DsnConnections(as_api(db.dsn)).connection)
    script = Scripted()
    app = idem_app(db, script)
    [ask] = [e for e in script.registry() if e.endpoint_id == 6]
    frames = ['event: meta\ndata: {"n":1}\n\n', 'event: delta\ndata: {"text":"An"}\n\n', "event: done\ndata: {}\n\n"]

    def claim(idem: str) -> Claim:
        return _claim(db, store, ask, (acct, key), idem, accept="text/event-stream")

    async def stream(found: Claim, ending: str) -> None:
        record = found.stream()
        for frame in frames:
            record.add(frame)
        await (record.done() if ending == "done" else record.release())

    asyncio.run(stream(claim("sse-1"), "done"))
    raw = TestClient(app, headers={"Authorization": f"Bearer {key}"})  # no JSON contract hook: SSE routes are M3.6's
    sse = {"Idempotency-Key": "sse-1", "Accept": "text/event-stream"}
    replay = raw.post(ASK, json={"question": "harbor"}, headers=sse)
    assert replay.status_code == 200 and replay.headers["idempotent-replayed"] == "true"
    assert replay.headers["content-type"].startswith("text/event-stream") and replay.text == "".join(frames)
    assert replay.headers["cache-control"] == "no-store, no-transform" and script.vendor_calls == 0
    asyncio.run(stream(claim("sse-2"), "error"))
    assert [r["status_code"] for r in records(db)] == [200]  # the errored stream's claim is gone
    asyncio.run(stream(claim("sse-2"), "done"))  # so a retry claims it anew


def _claim(
    db: Database, store: IdempotencyStore, entry: Any, owner_key: tuple[UUID, str], idem: str, *, accept: str = "*/*"
) -> Claim:
    """Step 10 alone for an Ask-shaped request with ``idem``: the claim it took."""
    ctx = AdmissionContext("0" * 32, "POST", ASK, b"", {"idempotency-key": idem, "accept": accept})
    ctx.entry, ctx.body = entry, b'{"question":"harbor"}'
    ctx.extras[AUTH] = AuthOutcome(credential=True, key=_key_record(db, *owner_key))
    asyncio.run(store.step(ctx))
    found = ctx.extras[IDEMPOTENCY]
    assert isinstance(found, Claim)
    return found


def _key_record(db: Database, account_id: UUID, key: str) -> Any:
    async def body() -> Any:
        async with await psycopg.AsyncConnection.connect(as_api(db.dsn), autocommit=True) as conn:
            return await PgKeyStore(cast(Any, _One(conn))).lookup(secret_sha256(key))

    record = asyncio.run(body())
    assert record is not None and record.account_id == account_id
    return record


class _One:
    """A pool of one open connection (``PgKeyStore`` needs only ``connection()``)."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    @asynccontextmanager
    async def connection(self) -> Any:
        yield self.conn


# ---- review follow-ups: the creating style renders inside its transaction; a lost claim's late writes; a vendor kill


def test_a_creation_whose_response_fails_its_checks_rolls_back_and_stores_nothing(
    db: Database, account: tuple[UUID, str]
) -> None:
    """The creating style renders its response through the route's own checks inside its transaction (ADR-045 §8): a
    ``contract-violation`` (500, withheld) rolls the resource back and releases the claim, so no withheld body is ever
    replayed and the retry runs anew. A webhook secret without its version is refused the same way (a replay could
    not re-derive it)."""
    _, key = account
    script = Scripted(violate=True)
    app = idem_app(db, script)
    assert_problem(post(app, key, MONITORS, {"name": "harbor"}, idem="v-1"), "contract-violation")
    assert effects(db) == 0 and records(db) == []
    script.violate, script.secret = False, SECRET  # no secret_version
    assert_problem(post(app, key, MONITORS, {"name": "harbor"}, idem="v-1"), "internal")
    assert effects(db) == 0 and records(db) == []
    script.secret_version = 1
    created = post(app, key, MONITORS, {"name": "harbor"}, idem="v-1")
    assert created.status_code == 201 and effects(db) == 1
    assert records(db)[0]["response"]["body"] == created.text.replace(f'"{SECRET}"', "null")  # the bytes sent


def test_a_taken_over_holders_late_release_or_completion_leaves_the_new_claim(
    db: Database, account: tuple[UUID, str]
) -> None:
    """§3.9.5: release and completion name the holder's ``created_at``. A holder past its 2 minutes whose key was taken
    over neither deletes the new claim (a late 5xx) nor completes it (a late 200, the vendor-call style)."""
    acct, key = account
    store = IdempotencyStore(DsnConnections(as_api(db.dsn)).connection)
    [ask] = [e for e in Scripted().registry() if e.endpoint_id == 6]
    old = _claim(db, store, ask, (acct, key), "t-1")
    owner(db, "UPDATE idempotency_records SET created_at = created_at - interval '3 minutes', "
              "expires_at = expires_at - interval '3 minutes'")  # fmt: skip
    new = _claim(db, store, ask, (acct, key), "t-1")
    assert new.created_at != old.created_at
    asyncio.run(old.finish(503, "application/problem+json", b"{}", None))
    old.done = False
    asyncio.run(old.finish(200, "application/json", b'{"data":{}}', None))
    [row] = owner(db, "SELECT created_at, status_code FROM idempotency_records")
    assert row == (new.created_at, None)


def test_a_vendor_style_kill_after_the_call_lets_the_retry_call_again_after_the_lapse(
    db: Database, account: tuple[UUID, str]
) -> None:
    """The vendor-call style completes after its call in its own transaction, so a kill between the two leaves an
    unfinished claim: the retry is 409 while it holds, and past its 2 minutes runs anew, which is a second call
    (§1.8: a lapsed claim is a new request). This is the bound §1.8 accepts, stated in ADR-045 §12."""
    _, key = account
    script = Scripted(kill_after_call=True)
    app = idem_app(db, script)
    killed(app, key, ASK, {"question": "harbor"}, "x-1")
    assert script.vendor_calls == 1 and records(db)[0]["status_code"] is None
    script.kill_after_call = False
    assert_problem(post(app, key, ASK, {"question": "harbor"}, idem="x-1"), "idempotency-in-flight")
    owner(db, "UPDATE idempotency_records SET created_at = created_at - interval '3 minutes', "
              "expires_at = expires_at - interval '3 minutes'")  # fmt: skip
    assert post(app, key, ASK, {"question": "harbor"}, idem="x-1").status_code == 200
    assert script.vendor_calls == 2 and records(db)[0]["status_code"] == 200
