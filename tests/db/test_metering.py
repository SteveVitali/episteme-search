"""Admission steps 11 and 13 against Postgres (M3.1 AC2 to AC10; REQ-A3-15, REQ-B1-34, REQ-B1-37, REQ-C1-16,
REQ-C6-19 to REQ-C6-21, REQ-D2-04; REQ-C6-22's ledger clause; spec Part 08 §8.6, Part 03 §3.9.1, Part 01 §1.13).

Every request runs the whole admission chain as production builds it (``PgKeyStore``, the leak revoker, ``api_rate``
and ``QuotaMeter``, each on fresh ``es_api`` autocommit connections), with keys minted by the product's own function
and a synthetic corpus embedded by FakeVoyage. Tests never move the database clock (I-12): a counter at its limit, a
charge on yesterday and a closed day's ledger are rows written ("aged") as the owner. The later surfaces' clauses
(Ask: M3.5; a paid summary 409: M3.7; replay: M3.2; SSE: M3.6) are proved here at the settlement seam on
fixture-only entries shaped as those endpoints (AC10).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import psycopg
import pytest
from pydantic import BaseModel, ConfigDict, Field

from es.api.app import create_app
from es.api.envelope import EnvelopeKind, SingleEnvelope
from es.api.problems import ProblemError
from es.api.registry import REGISTRY, EndpointClass, EndpointEntry, Metering, Quota, Scope, openapi_members
from es.api.routes import search as search_route
from es.api.strict import EndpointRequest, StrictModel, TypedId
from es.api.wire import NEVER
from es.clock import FakeClock
from es.config.quotas import Quotas
from es.ids import IdPrefix
from es.llm.client import Claude
from es.monitors.ports import MonitorPorts
from es.shell.admission import SETTLE_AT_CLOSE, AdmissionChain, AdmissionContext, Step
from es.shell.keys import PgKeyStore
from es.shell.leaks import PgRevoker
from es.shell.limits import ApiRate
from es.shell.metering import (
    METER,
    METERING,
    AccountUnit,
    Charge,
    MeterState,
    Outcome,
    QuotaMeter,
    check_day,
    defer_to_stream_close,
    meter_state,
    quota_check,
    rebuild,
    rebuild_today,
)
from es.shell.request_log import REQUEST_LOGGER
from es.worker.kinds import REGISTRY as KINDS
from es.worker.retention import RetentionReport, make_retention_handler
from tests.db.search_rows import Doc, outlet
from tests.db.test_search_pipeline import put
from tests.fakes.claude import FakeClaude
from tests.fakes.voyage import FakeVoyage
from tests.support.api import NOW, assert_problem, client, rest_registered
from tests.support.claude import open_claude, seed_budgets, spend_rows
from tests.support.claude import send as send_claude
from tests.support.database import Database
from tests.support.monitors import TEST_CURSOR_KEY, TEST_MASTER, public_guard
from tests.support.pins import REPO_ROOT
from tests.support.pipeline import as_worker, job, record_opt_out, run
from tests.support.search import DsnConnections, as_api, search_services
from tests.support.shell import IP_KEY, db_now, make_keys, owner, quotas_with
from tests.support.warcgen import canary

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."
QUERY_CANARY = canary("QUERY", "metering-ledger")  # a fixture QUERY canary, sent as query text (I-9)


# ---- the world ------------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _away_from_midnight() -> None:
    """The tests compare counters (the database's UTC day) with the rebuild and the fixture clock (frozen at the
    fixture's reading): a test that straddled 00:00Z would compare two days. One that starts within 30 s of midnight
    waits until it has passed (I-12: the clock is never moved)."""
    now = datetime.now(UTC)
    left = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - now).total_seconds()
    if left < 30:
        time.sleep(left + 1)


def metered_app(
    db: Database,
    *,
    registry: tuple[EndpointEntry, ...] = REGISTRY,
    quotas: Quotas | None = None,
    chain: AdmissionChain | None = None,
    rerank: FakeVoyage | None = None,
    connections: DsnConnections | None = None,
    claude: Claude | None = None,
) -> tuple[Any, QuotaMeter]:
    """The application as ``production_app`` builds it, over fresh ``es_api`` connections (any event loop)."""
    conns = connections or DsnConnections(as_api(db.dsn))
    pool = cast(Any, conns)  # the stores need only ``connection()``
    meter = QuotaMeter(conns.connection, quotas)
    now = db_now(db)  # the rerank stamps ``spend_calls.created_at`` from this clock; the rebuild reads that day
    app = create_app(
        clock=FakeClock(now), registry=registry, keys=PgKeyStore(pool), ip_key=IP_KEY, revoker=PgRevoker(pool),
        api_rate=ApiRate(pool, IP_KEY, quotas), chain=chain, metering=meter, mcp_hosts=("testserver",),
        services=replace(search_services(db.dsn, clock=FakeClock(now), rerank=rerank or FakeVoyage()), claude=claude,
                         monitors=MonitorPorts(TEST_MASTER, public_guard(), cursor_key=TEST_CURSOR_KEY)),
    )  # fmt: skip
    return app, meter


@dataclass
class World:
    db: Database
    app: Any
    account: UUID
    keys: list[str]
    docs: dict[str, UUID]
    rerank: FakeVoyage
    other_account: UUID = field(default_factory=lambda: UUID(int=0))
    other_key: str = ""

    def get(self, path: str, key: str | None = None, **params: Any) -> Any:
        return client(self.app, key=key or self.keys[0]).get(path, params=params)

    def search(self, key: str | None = None, **params: Any) -> Any:
        params.setdefault("q", "harbor ferry schedule")
        return self.get("/v1/search", key, **params)


def doc_url(document_id: UUID, suffix: str = "") -> str:
    return f"/v1/documents/doc_{document_id}{suffix}"


@pytest.fixture
def world(db: Database) -> World:
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        now = db_now(db)
        alpha, beta = outlet(conn, "alpha.example"), outlet(conn, "beta.example")
        docs: dict[str, UUID] = {}
        for i in range(14):
            [docs[f"a{i}"]] = put(
                conn, alpha, [Doc(f"Harbor ferry schedule report {i}", now - timedelta(hours=i + 1), BODY)]
            )
        [docs["b0"]] = put(
            conn, beta, [Doc("Harbor ferry schedule harbor ferry exact", now - timedelta(hours=3), BODY)]
        )
    account, keys = make_keys(db, 3101, count=2)
    other_account, [other_key] = make_keys(db, 3102)
    rerank = FakeVoyage()
    app, _ = metered_app(db, rerank=rerank)
    return World(db, app, account, keys, docs, rerank, other_account, other_key)


# ---- reads of the stores ------------------------------------------------------------------------------------------


def today(db: Database) -> datetime:
    return owner(db, "SELECT date_trunc('day', now(), 'UTC')")[0][0]  # type: ignore[no-any-return]


def counters(db: Database, day: datetime | None = None) -> dict[tuple[UUID, str], int]:
    """One day's ``quota_counters`` (today by default), zero rows left out."""
    rows = owner(db, "SELECT account_id, quota::text, used FROM quota_counters WHERE window_start = %s AND used > 0",
                 [day or today(db)])  # fmt: skip
    return {(r[0], r[1]): r[2] for r in rows}


def events(db: Database) -> list[dict[str, Any]]:
    rows = owner(
        db,
        "SELECT call_id, account_id, key_id, units, api_version, endpoint_class::text, endpoint_id, "
        "status, surface::text, quota::text, called_at, latency_ms FROM usage_events ORDER BY called_at",
    )
    names = ("call_id", "account_id", "key_id", "units", "api_version", "endpoint_class", "endpoint_id", "status",
             "surface", "quota", "called_at", "latency_ms")  # fmt: skip
    return [dict(zip(names, r, strict=True)) for r in rows]


def rebuilt(db: Database, day: datetime | None = None) -> dict[tuple[UUID, str], int]:
    async def body() -> dict[tuple[UUID, str], int]:
        async with await psycopg.AsyncConnection.connect(as_api(db.dsn), autocommit=True) as conn:
            return await rebuild(conn, day or today(db))

    return asyncio.run(body())


def snapshot(db: Database) -> tuple[dict[tuple[UUID, str], int], int]:
    return counters(db), len(events(db))


def age_counter(db: Database, account: UUID, quota: str, used: int, day: datetime | None = None) -> None:
    owner(db, "INSERT INTO quota_counters (account_id, quota, window_start, used) VALUES (%s, %s, %s, %s) "
              "ON CONFLICT (account_id, quota, window_start) DO UPDATE SET used = EXCLUDED.used",
          [account, quota, day or today(db), used])  # fmt: skip


def key_id_of(db: Database, key: str) -> UUID:
    return owner(db, "SELECT key_id FROM api_keys WHERE display_prefix = %s", [key[:12]])[0][0]  # type: ignore[no-any-return]


# ---- AC3 (REQ-B1-34): per class, a restart, two keys of one account -------------------------------------------------


def test_a_first_page_charges_search_daily_and_a_later_page_read_daily(world: World) -> None:
    """§1.13.1: first pages of EP-01 and EP-04 take ``search_daily``; later pages, EP-02, EP-03 and EP-07
    ``read_daily``. One counter per account and quota for the day; each served call writes its event."""
    a = world.account
    page1 = world.search(first=5)
    assert page1.status_code == 200
    assert counters(world.db) == {(a, "search_daily"): 1, (a, "rerank_daily"): 1}
    assert world.search(first=5, after=page1.json()["page_info"]["end_cursor"]).status_code == 200
    assert world.get(doc_url(world.docs["a0"])).status_code == 200
    assert world.get("/v1/documents", ids=f"doc_{world.docs['a1']}").status_code == 200
    assert world.get("/v1/sources").status_code == 200
    sim = world.get(doc_url(world.docs["a0"], "/similar"), first=3)
    assert sim.status_code == 200
    assert (
        world.get(
            doc_url(world.docs["a0"], "/similar"), first=3, after=sim.json()["page_info"]["end_cursor"]
        ).status_code
        == 200
    )
    assert counters(world.db) == {(a, "search_daily"): 2, (a, "read_daily"): 5, (a, "rerank_daily"): 1}
    assert [e["quota"] for e in events(world.db)] == [
        "search_daily", "read_daily", "read_daily", "read_daily", "read_daily", "search_daily", "read_daily"
    ]  # fmt: skip


@pytest.mark.parametrize(("quota", "path"), [("search_daily", "/v1/search"), ("read_daily", "/v1/sources")])
def test_each_daily_class_refuses_at_its_limit_with_its_problem(world: World, quota: str, path: str) -> None:
    """At the limit (500 searches, 5,000 reads: §10.5) the next call is 429 ``quota-exceeded`` with ``quota``,
    ``quota_reset`` (the next 00:00Z) and ``retry_after`` equal to ``Retry-After``; the counter does not move and no
    event is written. The counter is aged to one below the limit, then the last unit is taken."""
    limit = 500 if quota == "search_daily" else 5000
    age_counter(world.db, world.account, quota, limit - 1)
    params = {"q": "harbor ferry", "retrieval": "lexical"} if quota == "search_daily" else {}
    assert world.get(path, **params).status_code == 200
    before = snapshot(world.db)
    refused = world.get(path, **params)
    body = assert_problem(refused, "quota-exceeded")
    reset = today(world.db) + timedelta(days=1)
    assert body["quota"] == quota and body["quota_reset"] == reset.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert body["retry_after"] == int(refused.headers["retry-after"]) and 0 < body["retry_after"] <= 86_400
    assert snapshot(world.db) == before and counters(world.db)[(world.account, quota)] == limit
    other = world.get(path, key=world.other_key, **params)  # another account has its own counter
    assert other.status_code == 200


def test_counters_survive_a_restart_and_two_keys_share_their_accounts_counter(world: World) -> None:
    """Counters are durable in Postgres (a new application reads them, REQ-B1-34), and extra keys do not multiply
    quotas: both keys of one account charge one counter, and the 429 meets the second key too."""
    first, second = world.keys
    assert world.search(first, retrieval="lexical").status_code == 200
    restarted, _ = metered_app(world.db)
    assert (
        client(restarted, key=second).get("/v1/search", params={"q": "harbor", "retrieval": "lexical"}).status_code
        == 200
    )
    assert counters(world.db)[(world.account, "search_daily")] == 2
    assert {e["key_id"] for e in events(world.db)} == {key_id_of(world.db, first), key_id_of(world.db, second)}
    age_counter(world.db, world.account, "search_daily", 500)
    for key in (first, second):
        assert_problem(client(restarted, key=key).get("/v1/search", params={"q": "harbor"}), "quota-exceeded")


def test_limits_follow_the_accounts_plan(world: World) -> None:
    """Plan selection (deliverable 1): ``accounts.plan`` picks the limits through the one loader; ``bench`` reads
    20,000 searches a day where ``free`` reads 500."""
    owner(world.db, "UPDATE accounts SET plan = 'bench' WHERE account_id = %s", [world.account])
    age_counter(world.db, world.account, "search_daily", 500)
    assert world.search(retrieval="lexical").status_code == 200
    age_counter(world.db, world.account, "search_daily", 20_000)
    assert_problem(world.search(retrieval="lexical"), "quota-exceeded")


def test_a_limit_of_zero_is_refused_before_the_insert(db: Database, tmp_path: Any) -> None:
    """§3.9.1: a limit of 0 is refused without writing a counter row; ``quota_reset`` still comes from the database
    clock."""
    _, [key] = make_keys(db, 3103)
    app, _ = metered_app(db, quotas=quotas_with(tmp_path, read_daily=0))
    body = assert_problem(client(app, key=key).get("/v1/sources"), "quota-exceeded")
    assert body["quota"] == "read_daily"
    assert owner(db, "SELECT count(*) FROM quota_counters")[0][0] == 0 and events(db) == []


# ---- AC2 (REQ-C6-19): nothing is charged after a refusing step; refunds -------------------------------------------


def _refusing_requests(
    world: World, chain_app: Any, ip_app: Any, rate_app: Any
) -> dict[int, tuple[Callable[[], Any], str]]:
    key = world.keys[0]
    wrong = key[:-1] + ("A" if key[-1] != "A" else "B")  # the right shape, a secret no key has
    lexical = {"q": "harbor", "retrieval": "lexical"}

    def plain(app: Any, *, key: str | None = key, address: str | None = None) -> Any:
        return client(app, key=key, address=address, scheme="https")

    return {
        2: (lambda: plain(world.app).post("/v1/search", params=lexical), "method-not-allowed"),
        3: (lambda: plain(ip_app, address="81.2.69.170").get("/v1/search", params=lexical), "rate-limited"),
        4: (lambda: plain(world.app, key=None).get("/v1/search", params=lexical), "unauthenticated"),
        5: (lambda: plain(world.app, key=wrong).get("/v1/search", params=lexical), "invalid-credential"),
        6: (lambda: plain(world.app, key=world.other_key).get("/v1/search", params=lexical), "account-suspended"),
        7: (lambda: plain(world.app, key=world.keys[1]).get("/v1/search", params=lexical), "insufficient-scope"),
        8: (lambda: plain(world.app).get("/v1/search", params={"q": ""}), "invalid-request"),
        9: (lambda: plain(rate_app).get("/v1/search", params=lexical), "rate-limited"),
        10: (lambda: plain(chain_app).get("/v1/search", params=lexical), "idempotency-in-flight"),
        11: (lambda: plain(world.app).get("/v1/search", params=lexical), "quota-exceeded"),
    }


def test_a_refusal_at_each_step_from_2_to_11_charges_nothing(world: World, tmp_path: Any) -> None:
    """REQ-C6-19: per-step refusals with zero counter and ledger deltas. Steps 6, 7, 9 and 11 are set up by rows (a
    suspended account, a key without the scope, an exhausted ``api_rate`` bucket, a full counter); step 10, which is
    M3.2's, is a refusing hook installed on a chain; step 3 is a per-IP layer at its limit."""
    owner(world.db, "UPDATE accounts SET status = 'suspended' WHERE account_id = %s", [world.other_account])
    owner(world.db, "UPDATE api_keys SET scopes = ARRAY['read:usage'] WHERE display_prefix = %s", [world.keys[1][:12]])
    chain = AdmissionChain()

    async def in_flight(ctx: AdmissionContext) -> None:
        raise ProblemError("idempotency-in-flight", "Another request with this key is in progress.", retry_after=1)

    chain.install(Step.IDEMPOTENCY, in_flight)
    chain_app, _ = metered_app(world.db, chain=chain)
    ip_app, _ = metered_app(world.db)
    ip_app.state.es.per_ip.l1b_admits = lambda *_: False  # the L1b bucket is spent for this address
    ip_app.state.es.per_ip.admit = lambda ctx: type("R", (), {"retry_after": 1, "status": 429})()
    rate_app, _ = metered_app(world.db, quotas=quotas_with(tmp_path, rate_minute=1, rate_burst=1))
    requests = _refusing_requests(world, chain_app, ip_app, rate_app)
    for step, (send, slug) in requests.items():
        if step == 9:  # the account's one-token bucket is spent by a served call
            assert (
                client(rate_app, key=world.keys[0])
                .get("/v1/search", params={"q": "harbor", "retrieval": "lexical"})
                .status_code
                == 200
            )
        if step == 10:
            owner(world.db, "DELETE FROM rate_limits")  # the account's GCRA row, which step 9 spent
        if step == 11:
            age_counter(world.db, world.account, "search_daily", 500)
        before = snapshot(world.db)
        response = send()
        assert response.status_code in (405, 401, 403, 400, 409, 429), (step, response.status_code)
        if step != 3:
            assert_problem(response, slug)
        assert snapshot(world.db) == before, step


def test_a_handler_500_and_a_503_refund_and_write_no_event(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A non-2xx refunds every daily unit taken and writes no event: a 503 in step 10 of the search (freezing fails)
    gives ``search_daily`` back; a settled rerank keeps its ``rerank_daily`` unit (§8.6's exception) and the rebuild,
    which counts settled ``spend_calls`` rows, agrees."""

    async def broken_freeze(*_: Any, **__: Any) -> Any:
        raise psycopg.OperationalError("freeze failed")

    monkeypatch.setattr(search_route, "freeze", broken_freeze)
    response = world.search()
    assert_problem(response, "service-unavailable")
    assert len(world.rerank.calls_to("rerank")) == 1  # the rerank was made, billed and metered
    a = world.account
    assert counters(world.db) == {(a, "rerank_daily"): 1} == rebuilt(world.db)
    assert events(world.db) == []

    async def boom(ctx: AdmissionContext) -> Any:
        raise RuntimeError("handler failed")

    broken = tuple(e if e.endpoint_id != 7 else _with(e, handler=boom) for e in REGISTRY)
    app, _ = metered_app(world.db, registry=broken)
    assert_problem(client(app, key=world.keys[0]).get("/v1/sources"), "internal")
    assert counters(world.db).get((a, "read_daily")) is None and events(world.db) == []


def _with(entry: EndpointEntry, **changes: Any) -> EndpointEntry:
    return replace(entry, **changes)


def test_a_refund_names_the_day_it_charged(world: World) -> None:
    """§8.6 (O1): the refund names the ``window_start`` that was charged, so a request that crosses midnight refunds
    the right day. The charge is aged onto yesterday; the refund after "midnight" takes it from yesterday, never from
    today."""
    yesterday = today(world.db) - timedelta(days=1)
    age_counter(world.db, world.account, "read_daily", 4, yesterday)
    age_counter(world.db, world.account, "read_daily", 7)
    app, meter = metered_app(world.db)
    ctx = AdmissionContext("0" * 32, "GET", "/v1/sources", b"", {})
    key_id = key_id_of(world.db, world.keys[0])
    ctx.entry = next(e for e in REGISTRY if e.endpoint_id == 7)
    ctx.extras.update(status=500, versions=app.state.es.versions)
    ctx.extras[METER] = MeterState(world.account, key_id, meter.quotas.plan(), window_start=yesterday)
    ctx.extras[METER].charges.append(Charge("read_daily", yesterday))
    asyncio.run(meter.settle(ctx))
    assert counters(world.db, yesterday)[(world.account, "read_daily")] == 3
    assert counters(world.db)[(world.account, "read_daily")] == 7 and events(world.db) == []


# ---- AC4 and AC5 (REQ-B1-37, REQ-C1-16, REQ-A3-15): the rebuild, a 4xx, query text, the ledger ---------------------


def test_counters_rebuilt_after_a_mixed_workload_equal_the_live_ones(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """First and later pages of EP-01 and EP-04, EP-02, EP-03, EP-07, reranked searches and a search that fails after
    its rerank settled, over two accounts: the rebuild of §3.9.1 equals today's counters. A 4xx without a paid call
    leaves usage unchanged, and no usage row holds the query text."""
    w, k2 = world, world.other_key
    page1 = w.search(q=f"harbor ferry {QUERY_CANARY}", first=4)
    sim = w.get(doc_url(w.docs["a5"], "/similar"), first=2)
    served = [
        page1,
        w.search(q=f"harbor ferry {QUERY_CANARY}", first=4, after=page1.json()["page_info"]["end_cursor"]),
        w.search(k2, q="ferry schedule report"),
        w.get(doc_url(w.docs["a2"])),
        w.get(doc_url(w.docs["b0"]), k2),
        w.get("/v1/documents", ids=",".join(f"doc_{w.docs[n]}" for n in ("a3", "a4"))),
        w.get("/v1/sources", k2),
        sim,
        w.get(doc_url(w.docs["a5"], "/similar"), first=2, after=sim.json()["page_info"]["end_cursor"]),
    ]
    assert [r.status_code for r in served] == [200] * 9, [r.text[:200] for r in served if r.status_code != 200]
    before = snapshot(w.db)
    for bad in (w.search(q=""), w.get(doc_url(UUID(int=7))), w.search(after="not-a-cursor")):
        assert 400 <= bad.status_code < 500
    assert snapshot(w.db) == before  # a 4xx without a paid call leaves usage unchanged

    async def broken_freeze(*_: Any, **__: Any) -> Any:
        raise psycopg.OperationalError("freeze failed")

    monkeypatch.setattr(search_route, "freeze", broken_freeze)
    assert w.search(q=f"ferry {QUERY_CANARY}").status_code == 503
    monkeypatch.undo()
    live = counters(w.db)
    assert live[(w.account, "rerank_daily")] == 2 and live[(w.other_account, "rerank_daily")] == 1
    assert live == rebuilt(w.db)
    assert len(events(w.db)) == 9
    blob = " ".join(str(r) for t in ("usage_events", "usage_daily", "quota_counters")
                    for r in owner(w.db, f"SELECT t::text FROM {t} t"))  # noqa: S608 -- fixed table names  # fmt: skip
    assert QUERY_CANARY not in blob and "harbor" not in blob


def test_the_ledger_is_append_only_keyed_by_the_request_id_and_carries_no_request_content(world: World) -> None:
    """REQ-A3-15: ``call_id`` is the response's ``Episteme-Request-Id`` (a deterministic dedup id: a second write of
    the same id is refused by the key, so a retried write never counts twice); no column can hold request content;
    and no module but the retention job deletes or updates an event."""
    response = world.get("/v1/sources")
    [event] = events(world.db)
    assert event["call_id"] == UUID(hex=response.headers["episteme-request-id"])
    assert event["api_version"].isoformat() == response.headers["episteme-api-version"]
    assert event["surface"] == "rest" and event["status"] == 200 and event["latency_ms"] >= 0
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner(world.db, "INSERT INTO usage_events SELECT * FROM usage_events")
    columns = owner(world.db, "SELECT column_name, data_type FROM information_schema.columns "
                              "WHERE table_name IN ('usage_events', 'usage_daily', 'quota_counters')")  # fmt: skip
    assert not [c for c, t in columns if t in ("text", "character varying", "jsonb", "bytea", "inet")]
    writers = [
        str(p.relative_to(REPO_ROOT)) for p in (REPO_ROOT / "es").rglob("*.py")
        if re.search(r"(UPDATE|DELETE FROM)\s+usage_events", p.read_text(encoding="utf-8"))
    ]  # fmt: skip
    assert writers == ["es/worker/retention.py"]


# ---- AC6 (REQ-C6-20): one statement, fail open, last_used_at throttled ---------------------------------------------


def test_a_settlement_failure_leaves_the_response_unchanged_and_alerts(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Fault injection: the ledger refuses the write (its INSERT privilege withdrawn); the response is the one the
    working ledger sends, and ``ALERT usage-write-failed`` is logged, with no error text."""
    good = world.get("/v1/sources")
    owner(world.db, "REVOKE INSERT ON usage_events FROM es_api")
    try:
        with caplog.at_level(logging.ERROR, logger="es.api"):
            faulted = world.get("/v1/sources")
    finally:
        owner(world.db, "GRANT INSERT ON usage_events TO es_api")
    assert faulted.status_code == 200 and faulted.json()["edges"] == good.json()["edges"]
    alerts = [r for r in caplog.records if r.getMessage() == "ALERT usage-write-failed"]
    assert alerts and all("permission" not in r.getMessage() for r in alerts)
    assert len(events(world.db)) == 1  # the faulted call's event was lost (the drift §8.6 bounds), not invented


def test_a_hundred_calls_in_a_minute_update_last_used_at_once(world: World, tmp_path: Any) -> None:
    """§8.6: settlement updates the key's ``last_used_at`` only when it is older than 60 seconds; a trigger counts the
    updates of the key's row (at most twice within a minute; here the calls take well under one)."""
    owner(world.db, """
        CREATE TABLE key_touch (key_id uuid, at timestamptz);
        CREATE FUNCTION count_touch() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS
          $$BEGIN INSERT INTO key_touch VALUES (NEW.key_id, clock_timestamp()); RETURN NEW; END$$;
        CREATE TRIGGER count_touch AFTER UPDATE OF last_used_at ON api_keys FOR EACH ROW EXECUTE FUNCTION count_touch();
    """)  # fmt: skip
    started = owner(world.db, "SELECT clock_timestamp()")[0][0]
    roomy = quotas_with(tmp_path, rate_minute=60_000, rate_burst=1_000)  # api_rate out of the way
    c = client(metered_app(world.db, quotas=roomy)[0], key=world.keys[0])
    for _ in range(100):
        assert c.get("/v1/sources").status_code == 200
    elapsed = owner(world.db, "SELECT clock_timestamp()")[0][0] - started
    touches = owner(world.db, "SELECT count(*) FROM key_touch")[0][0]
    assert len(events(world.db)) == 100
    assert touches <= 2 and (touches == 1 or elapsed >= timedelta(seconds=60))


# ---- AC7 (REQ-C6-21): the nightly check; the restore gate's rebuild -------------------------------------------------


def _closed_day_ledger(db: Database, accounts: dict[UUID, tuple[int, int]], quota: str = "search_daily") -> datetime:
    """Yesterday's ledger and counters, aged: account → (events, counter)."""
    day = today(db) - timedelta(days=1)
    for account, (n, counter) in accounts.items():
        owner(db, "INSERT INTO usage_events (called_at, call_id, account_id, key_id, units, latency_ms, "
                  "api_version, endpoint_class, endpoint_id, status, surface, quota) SELECT %s + "
                  "make_interval(mins => g), uuidv7(), %s, uuidv7(), 2, 5, '2026-11-20', 'live_read', 1, 200, 'rest', "
                  "%s FROM generate_series(1, %s) g", [day, account, quota, n])  # fmt: skip
        age_counter(db, account, quota, counter, day)
    return day


def _check(db: Database, day: datetime | None = None) -> Any:
    async def body() -> Any:
        async with await psycopg.AsyncConnection.connect(as_api(db.dsn), autocommit=True) as conn:
            return await check_day(conn, day)

    return asyncio.run(body())


def test_the_drift_fixture_is_reported_and_alerts_without_rewriting_the_closed_day(world: World) -> None:
    """§8.6: drift = counter - rebuilt. A negative row alerts; positive drift alerts only above the bound (20); the
    check rewrites nothing. A deleted account's events are no drift (the rebuild joins ``accounts``)."""
    a, b = world.account, world.other_account
    day = _closed_day_ledger(world.db, {a: (5, 3), b: (5, 30)})  # a: -2; b: +25
    before = counters(world.db, day)
    report = _check(world.db)
    assert report.day == day
    assert {(r.account_id, r.drift) for r in report.rows} == {(a, -2), (b, 25)}
    assert report.negative and report.positive_total == 25 and report.alert
    assert counters(world.db, day) == before  # the check reports; it does not rewrite the closed day
    owner(world.db, "UPDATE quota_counters SET used = 5 WHERE account_id = %s", [a])
    owner(world.db, "UPDATE quota_counters SET used = 25 WHERE account_id = %s", [b])
    quiet = _check(world.db)
    assert not quiet.negative and quiet.positive_total == 20 and not quiet.alert  # in-flight crashes: within bound
    owner(world.db, "UPDATE quota_counters SET used = 26 WHERE account_id = %s", [b])
    loud = _check(world.db)
    assert not loud.negative and loud.positive_total == 21 and loud.alert  # positive drift alone, above the bound
    owner(world.db, "UPDATE quota_counters SET used = 25 WHERE account_id = %s", [b])
    ghost = UUID(int=99)  # an account deleted after its calls: events without an accounts row
    owner(world.db, "INSERT INTO usage_events SELECT called_at, uuidv7(), %s, key_id, units, latency_ms, "
                    "api_version, endpoint_class, endpoint_id, status, surface, quota FROM usage_events LIMIT 3",
          [ghost])  # fmt: skip
    assert {r.account_id for r in _check(world.db).rows} == {b}


def test_quota_check_runs_at_0330_and_logs_the_alert(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """The ``quota_check`` job (Part 03 §3.8.1: 03:30 UTC daily) checks the closed day and logs ``ALERT quota_drift``
    beyond the bounds; the job itself succeeds (the check reports)."""
    kind = KINDS.get("quota_check")
    assert kind is not None and kind.slot == "maintenance"
    assert kind.schedule is not None and kind.schedule.every == timedelta(days=1)
    assert kind.schedule.offset == timedelta(hours=3, minutes=30)
    _closed_day_ledger(world.db, {world.account: (2, 1)})

    async def body() -> None:
        async with job(as_worker(world.db.dsn), "quota_check", f"quota_check:{datetime.now(UTC).isoformat()}") as ctx:
            await quota_check(ctx)

    with caplog.at_level(logging.INFO, logger="es.worker"):
        asyncio.run(body())
    assert any(r.getMessage().startswith("ALERT quota_drift") for r in caplog.records)


def test_the_restore_gate_rebuilds_todays_counters(world: World) -> None:
    """Part 03 §3.11 row 5: after a restore, today's counters are rebuilt by the same query (REQ-C1-18 owns the gate's
    test, M4c.5b); a counter the backup lost or kept stale takes the ledger's value."""
    assert world.get("/v1/sources").status_code == 200
    assert world.search(retrieval="lexical").status_code == 200
    live = counters(world.db)
    owner(world.db, "UPDATE quota_counters SET used = 40")  # the restored copy is stale
    age_counter(world.db, UUID(int=5), "read_daily", 9)  # and holds a row the ledger does not

    async def body() -> int:
        async with await psycopg.AsyncConnection.connect(as_api(world.db.dsn)) as conn, conn.transaction():
            return await rebuild_today(conn)

    assert asyncio.run(body()) == len(live)
    assert counters(world.db) == live


# ---- AC8 (REQ-D2-04): rerank_daily ---------------------------------------------------------------------------------


def test_the_251st_first_page_is_served_in_fused_order_with_rerank_skipped(world: World) -> None:
    """Beyond 250 reranked first pages an account's page makes no rerank call, carries ``rerank-skipped`` reason
    ``quota`` and answers 200, never 429; ``search_daily`` is still charged."""
    age_counter(world.db, world.account, "rerank_daily", 250)
    calls = len(world.rerank.calls_to("rerank"))
    response = world.search()
    assert response.status_code == 200
    notice = next(n for n in response.json()["notices"] if n["code"] == "rerank-skipped")
    assert notice["details"] == {"reason": "quota"}
    assert len(world.rerank.calls_to("rerank")) == calls
    assert counters(world.db)[(world.account, "rerank_daily")] == 250
    assert counters(world.db)[(world.account, "search_daily")] == 1
    other = world.search(world.other_key)  # another account still reranks
    assert not [n for n in other.json()["notices"] if n["code"] == "rerank-skipped"]


@pytest.mark.parametrize(("fault", "kept"), [("5xx", 0), ("timeout", 0), ("malformed", 1)])
def test_a_failed_rerank_gives_its_unit_back_unless_it_settled(world: World, fault: str, kept: int) -> None:
    """§5.11.1: the unit is given back when the call left no settled row (an error; a timeout recorded ``orphaned``)
    and kept when it was billed (a malformed 2xx is settled, §5.6.3). The rebuild agrees either way."""
    world.rerank.fail_next(fault)
    response = world.search()
    assert response.status_code == 200
    notice = next(n for n in response.json()["notices"] if n["code"] == "rerank-skipped")
    assert notice["details"] == {"reason": "unavailable"}
    assert counters(world.db).get((world.account, "rerank_daily"), 0) == kept
    assert counters(world.db) == rebuilt(world.db)


def test_lexical_and_an_application_without_metering_take_no_rerank_unit(world: World) -> None:
    """A lexical search never reranks, so it takes no unit; an application built without metering charges nothing."""
    assert world.search(retrieval="lexical").status_code == 200
    assert (world.account, "rerank_daily") not in counters(world.db)
    bare = create_app(
        clock=FakeClock(NOW), keys=PgKeyStore(cast(Any, DsnConnections(as_api(world.db.dsn)))),
        services=search_services(world.db.dsn, clock=FakeClock(NOW)),
    )  # fmt: skip
    before = snapshot(world.db)
    assert client(bare, key=world.keys[0]).get("/v1/search", params={"q": "harbor"}).status_code == 200
    assert snapshot(world.db) == before


# ---- AC9 (REQ-C6-22's ledger clause): routes, OpenAPI and the ledger read one registry ------------------------------


def test_every_event_names_the_registry_entry_route_and_operation_that_served_it(world: World) -> None:
    """Three ways: each metered entry's event carries the entry's ``endpoint_id`` and its served variant's class and
    units; the route that served it is the entry's operation; the OpenAPI operation's ``x-episteme-*`` members name the
    same class and quota (§1.2.3, §8.6)."""
    world = replace(world, app=metered_app(world.db, claude=open_claude(world.db.dsn, FakeClaude()))[0])
    document = world.app.openapi()
    calls: list[tuple[EndpointEntry, str, Any]] = []
    monitors: dict[str, str] = {}
    for entry in rest_registered():  # EP-18's events: tests/db/test_mcp_facade.py (M4a.5)
        if entry.public:
            continue
        owner(world.db, "DELETE FROM rate_limits")  # every entry with the whole burst
        path = entry.path.replace("{document_id}", f"doc_{world.docs['a0']}")
        by_endpoint: dict[int, dict[str, Any]] = {
            1: {"q": "harbor ferry", "first": 3}, 3: {"ids": f"doc_{world.docs['a1']}"}, 4: {"first": 3}
        }  # fmt: skip
        params = by_endpoint.get(entry.endpoint_id, {})
        if entry.endpoint_id == 6:  # a turn that calls Claude, then one with nothing to read
            for variant, sources in zip(entry.metering, ([], ["nowhere.example"]), strict=True):
                body = {"question": "harbor ferry schedule", **({"sources": sources} if sources else {})}
                asked = client(world.app, key=world.keys[0]).post(path, json=body)
                assert asked.status_code == 200, asked.text
                calls.append((entry, variant.variant, asked))
            continue
        if entry.endpoint_id == 5:  # a generation, then the cached summary
            for variant in entry.metering:
                made = client(world.app, key=world.keys[0]).post(path)
                assert made.status_code == 200, made.text
                calls.append((entry, variant.variant, made))
            continue
        if entry.endpoint_id in MONITOR_IDS:  # M4a.1: a create, the reads, a change, a delete, a rotation
            calls += _monitor_calls(world, entry, monitors)
            continue
        first = world.get(path, **params)
        assert first.status_code == 200, entry.ep_id
        calls.append((entry, entry.metering[0].variant, first))
        if len(entry.metering) > 1:
            later = world.get(path, **params, after=first.json()["page_info"]["end_cursor"])
            calls.append((entry, entry.metering[1].variant, later))
    by_call = {e["call_id"]: e for e in events(world.db)}
    for entry, variant_name, response in calls:
        event = by_call[UUID(hex=response.headers["episteme-request-id"])]
        variant = next(m for m in entry.metering if m.variant == variant_name)
        assert (event["endpoint_id"], event["endpoint_class"], event["units"]) == (
            entry.endpoint_id, variant.endpoint_class.value, variant.units)  # fmt: skip
        assert event["quota"] == (variant.quota.value if variant.quota else None)
        operation = document["paths"][entry.path][entry.method.lower()]
        assert operation["operationId"] == entry.operation_id
        members = openapi_members(entry)
        for member in ("x-episteme-endpoint-class", "x-episteme-quota"):
            declared = operation[member] if isinstance(operation[member], str) else operation[member][variant_name]
            assert declared == (members[member] if isinstance(members[member], str) else members[member][variant_name])
        assert operation["x-episteme-endpoint-class"] in (event["endpoint_class"], {
            m.variant: m.endpoint_class.value for m in entry.metering})  # fmt: skip
    assert len(by_call) == len(calls)


MONITOR_IDS = frozenset({8, 9, 10, 11, 12, 13, 14})


def _monitor_calls(world: World, entry: EndpointEntry, made: dict[str, str]) -> list[tuple[EndpointEntry, str, Any]]:
    """One metered call of a monitor entry, in the registry's order (EP-12 deletes a monitor it creates first)."""
    c = client(world.app, key=world.keys[0])
    body = {"name": "m", "query": {"q": "harbor ferry"}, "channel": "webhook", "webhook_url": "https://hooks.example/m"}
    one = f"/v1/monitors/{made.get('hook', '')}"
    if entry.endpoint_id in (8, 12):
        created = c.post("/v1/monitors", json=body)
        assert created.status_code == 201, created.text
        made.setdefault("hook", created.json()["data"]["monitor_id"])
        if entry.endpoint_id == 8:
            return [(entry, "default", created)]
        create = next(e for e in REGISTRY if e.endpoint_id == 8)
        gone = c.delete(f"/v1/monitors/{created.json()['data']['monitor_id']}")
        assert gone.status_code == 204
        return [(create, "default", created), (entry, "default", gone)]
    response = {9: lambda: c.get("/v1/monitors"), 10: lambda: c.get(one),
                11: lambda: c.patch(one, json={"name": "m2"}), 13: lambda: c.get(f"{one}/matches"),
                14: lambda: c.post(f"{one}/rotate-secret")}[
        entry.endpoint_id]()  # fmt: skip
    assert response.status_code == 200, (entry.ep_id, response.text)
    return [(entry, "default", response)]


# ---- AC10: the later surfaces' rows of §8.6, at the settlement seam ------------------------------------------------


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(json_schema_extra=NEVER)


class _DocPath(StrictModel):
    document_id: TypedId(IdPrefix.DOCUMENT)  # type: ignore[valid-type]


class _SummaryRequest(EndpointRequest):
    path: _DocPath


class _AskRequest(EndpointRequest):
    pass


Script = Callable[[AdmissionContext, QuotaMeter], Awaitable[str]]


def _scripted(script: dict[str, Script]) -> Callable[[AdmissionContext], Awaitable[SingleEnvelope[_Out]]]:
    async def handler(ctx: AdmissionContext) -> SingleEnvelope[_Out]:
        meter = ctx.extras[METERING]
        outcome = await script["run"](ctx, meter)
        return SingleEnvelope[_Out](data=_Out(outcome=outcome), read_model_watermark=1, notices=[])

    return handler


def scripted_registry(script: dict[str, Script]) -> tuple[EndpointEntry, ...]:
    """Fixture-only entries shaped as EP-05 and EP-06 (their quota chosen in step 12, §8.6), beside the registry's
    EP-07 and EP-16. They never enter ``REGISTRY``."""
    summary = EndpointEntry(
        5, "POST", "/v1/documents/{document_id}/summary", 200, Scope.SUMMARIZE_DOCUMENTS,
        (Metering("generated", Quota.SUMMARY_DAILY, EndpointClass.SYNTHESIS),
         Metering("cache_hit", Quota.READ_DAILY, EndpointClass.LIVE_READ)), None, True,
        _SummaryRequest, SingleEnvelope[_Out], _scripted(script), EnvelopeKind.SINGLE,
    )  # fmt: skip
    ask = EndpointEntry(
        6, "POST", "/v1/ask", 200, Scope.ASK_QUERY,
        (Metering("called", Quota.ASK_DAILY, EndpointClass.SYNTHESIS),
         Metering("no_call", Quota.SEARCH_DAILY, EndpointClass.SYNTHESIS)), None, True,
        _AskRequest, SingleEnvelope[_Out], _scripted(script), EnvelopeKind.SINGLE,
    )  # fmt: skip
    keep = tuple(e for e in REGISTRY if e.endpoint_id in (7, 16))
    return (summary, ask, *keep)


@pytest.fixture
def seam(world: World) -> tuple[Any, dict[str, Script]]:
    script: dict[str, Script] = {}
    app, _ = metered_app(world.db, registry=scripted_registry(script))
    return app, script


def _post(world: World, app: Any, path: str) -> Any:
    return client(app, key=world.keys[0]).post(path)


SUMMARY = "/v1/documents/doc_01900000-0000-7000-8000-00000000d001/summary"


def test_a_paid_summary_409_keeps_its_unit_and_a_cached_negative_refunds(world: World, seam: Any) -> None:
    """§8.6's exception (M3.7 closes it on EP-05): a 409 after the request's own paid call keeps ``summary_daily`` and
    writes an event with status 409 and that quota, which the rebuild counts; a cached negative (409 with no paid
    call) is refunded with no event."""
    app, script = seam

    async def paid(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        ctx.extras["metering_variant"] = "generated"
        await meter.charge(ctx, Quota.SUMMARY_DAILY)
        state = meter_state(ctx)
        assert state is not None
        state.select(Outcome.PAID_CONFLICT)
        raise ProblemError("summary-not-available", "Not summarizable.", extensions={"reason": "not_summarizable"})

    async def cached_negative(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        raise ProblemError("summary-not-available", "Not summarizable.", extensions={"reason": "not_summarizable"})

    script["run"] = paid
    assert_problem(_post(world, app, SUMMARY), "summary-not-available")
    [event] = events(world.db)
    assert (event["status"], event["quota"], event["endpoint_id"], event["units"]) == (409, "summary_daily", 5, 100)
    assert counters(world.db) == {(world.account, "summary_daily"): 1} == rebuilt(world.db)
    script["run"] = cached_negative
    assert_problem(_post(world, app, SUMMARY), "summary-not-available")
    assert len(events(world.db)) == 1 and counters(world.db) == {(world.account, "summary_daily"): 1}


def test_an_ask_with_and_without_a_call_and_a_refused_one(world: World, seam: Any) -> None:
    """§1.13.4's rebuild rows (M3.5 closes them on EP-06): an Ask that called Claude takes ``search_daily`` then
    ``ask_daily`` and its event holds ``ask_daily``; one answered without a call holds ``search_daily``; a refused
    Ask (``ask_daily`` exhausted before the call) leaves ``ask_daily`` unchanged and refunds its ``search_daily``.
    The rebuild (an ``ask_daily`` event counts one search too) equals the counters."""
    app, script = seam

    def ask(called: bool) -> Script:
        async def run_(ctx: AdmissionContext, meter: QuotaMeter) -> str:
            await meter.charge(ctx, Quota.SEARCH_DAILY)
            ctx.extras["metering_variant"] = "called" if called else "no_call"
            if called:
                await meter.charge(ctx, Quota.ASK_DAILY)
            return "answered"

        return run_

    script["run"] = ask(True)
    assert _post(world, app, "/v1/ask").status_code == 200
    script["run"] = ask(False)
    assert _post(world, app, "/v1/ask").status_code == 200
    assert [e["quota"] for e in events(world.db)] == ["ask_daily", "search_daily"]
    a = world.account
    assert counters(world.db) == {(a, "search_daily"): 2, (a, "ask_daily"): 1} == rebuilt(world.db)
    age_counter(world.db, a, "ask_daily", 3)  # Ask 3 a day (Q-55): the next call is refused before Claude
    script["run"] = ask(True)
    body = assert_problem(_post(world, app, "/v1/ask"), "quota-exceeded")
    assert body["quota"] == "ask_daily"
    assert counters(world.db) == {(a, "search_daily"): 2, (a, "ask_daily"): 3} and len(events(world.db)) == 2


def test_a_replay_and_an_unmetered_call_write_unmetered_events(world: World, seam: Any) -> None:
    """§8.6: an idempotent replay (M3.2) writes an ``unmetered`` event under the endpoint's own id, 0 units, no quota,
    and charges nothing; an unmetered authenticated call (EP-15's class) writes the same shape."""
    app, script = seam

    async def replay(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        state = meter_state(ctx)
        assert state is not None
        state.select(Outcome.REPLAY)
        return "replayed"

    async def unmetered(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        state = meter_state(ctx)
        assert state is not None
        state.select(Outcome.UNMETERED)
        return "unmetered"

    for run_, endpoint in ((replay, 6), (unmetered, 5)):
        script["run"] = run_
        assert _post(world, app, "/v1/ask" if endpoint == 6 else SUMMARY).status_code == 200
    assert [(e["endpoint_id"], e["endpoint_class"], e["units"], e["quota"]) for e in events(world.db)] == [
        (6, "unmetered", 0, None), (5, "unmetered", 0, None)
    ]  # fmt: skip
    assert counters(world.db) == {} == rebuilt(world.db)
    assert client(app, key=None).get("/v1/versions").status_code == 200  # EP-16: no event
    assert len(events(world.db)) == 2


def test_a_stream_settles_at_its_close_and_an_error_event_refunds(world: World, seam: Any) -> None:
    """§8.6 (M3.6 builds the stream): a handler that streams defers settlement; the stream's closer settles once,
    with the stream's final status: a stream closed normally (a client disconnect included) counts, one ending in an
    ``error`` event is settled as that problem's status and refunded."""
    app, script = seam
    closers: list[Callable[[int], Awaitable[None]]] = []
    contexts: list[AdmissionContext] = []

    async def stream(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        await meter.charge(ctx, Quota.SEARCH_DAILY)
        ctx.extras["metering_variant"] = "no_call"
        defer_to_stream_close(ctx)
        contexts.append(ctx)
        return "streaming"

    script["run"] = stream
    assert _post(world, app, "/v1/ask").status_code == 200
    assert _post(world, app, "/v1/ask").status_code == 200
    closers.extend(c.extras[SETTLE_AT_CLOSE] for c in contexts)
    assert events(world.db) == [] and counters(world.db) == {(world.account, "search_daily"): 2}
    asyncio.run(closers[0](200))  # closed (or the client went away): it counts
    asyncio.run(closers[1](503))  # ended in an `error` event: settled as its status
    asyncio.run(closers[0](200))  # a second close settles nothing more
    assert [e["status"] for e in events(world.db)] == [200]
    assert counters(world.db) == {(world.account, "search_daily"): 1} == rebuilt(world.db)


def test_a_claude_calls_unit_is_taken_before_its_reservation_and_given_back_when_that_fails(
    world: World, seam: Any
) -> None:
    """REQ-A3-14 (M3.3 AC7): ``call_claude`` takes the account's unit first. With the unit used up nothing is reserved;
    a refused reservation gives the unit back at once, and only once (step 13 settles the 503 and refunds no more);
    a served call keeps it. The 503 reaches the wire with its reset."""
    app, script = seam
    unit_key, fake = (world.account, "summary_daily"), FakeClaude()
    seen: list[int | None] = []

    async def summarize(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        ctx.extras["metering_variant"] = "generated"
        unit = AccountUnit(meter, ctx, Quota.SUMMARY_DAILY)
        try:
            await send_claude(open_claude(world.db.dsn, fake), unit=unit)
        finally:
            seen.append(counters(world.db).get(unit_key))
        return "generated"

    script["run"] = summarize
    asyncio.run(seed_budgets(world.db.dsn, {"llm_day": 47_045 + 10_000}))  # one summary's worst case, not two
    age_counter(world.db, world.account, "summary_daily", 10)
    assert assert_problem(_post(world, app, SUMMARY), "quota-exceeded")["quota"] == "summary_daily"
    assert (fake.calls, asyncio.run(spend_rows(world.db.dsn))) == ([], [])
    age_counter(world.db, world.account, "summary_daily", 4)
    assert _post(world, app, SUMMARY).status_code == 200
    owner(world.db, "UPDATE spend_budgets SET cap_micro_usd = 47044 WHERE budget = 'llm_day'")
    refused = _post(world, app, SUMMARY)
    body = assert_problem(refused, "llm-budget-exhausted")
    assert datetime.fromisoformat(body["quota_reset"]) == today(world.db) + timedelta(days=1)
    assert refused.headers["retry-after"] == str(body["retry_after"])
    assert seen == [10, 5, 5] and counters(world.db) == {unit_key: 5}
    assert len(fake.calls) == 1 and [e["status"] for e in events(world.db)] == [200]


# ---- retention (Part 03 §3.6.1, Part 08 §8.6): the fold, then 35 days and 13 months --------------------------------


def _retention(db: Database) -> RetentionReport:
    reports: list[RetentionReport] = []
    handler = make_retention_handler(on_report=reports.append)

    async def body() -> None:
        async with job(as_worker(db.dsn), "retention", f"retention:{datetime.now(UTC).isoformat()}") as ctx:
            await handler(ctx)

    asyncio.run(body())
    return reports[0]


def _event(db: Database, account: UUID, key: UUID, at: str, *, endpoint_class: str, units: int) -> None:
    owner(db, "INSERT INTO usage_events (called_at, call_id, account_id, key_id, units, latency_ms, api_version, "
              "endpoint_class, endpoint_id, status, surface, quota) VALUES (now() - %s::interval, uuidv7(), %s, %s, "
              "%s, 5, '2026-11-20', %s, 1, 200, 'rest', 'read_daily')",
          [at, account, key, units, endpoint_class])  # fmt: skip


def test_retention_folds_closed_days_into_usage_daily_then_cuts_at_35_days_and_13_months(world: World) -> None:
    """Closed days still in the ledger are folded into ``usage_daily`` (calls and units per day, key and class; the
    fold replaces, so a second run writes the same totals); today is not folded. Events and counters older than 35
    days go; ``usage_daily`` keeps 13 months."""
    a, key = world.account, key_id_of(world.db, world.keys[0])
    for at, cls, units in (
        ("2 days", "live_read", 2),
        ("2 days 1 hour", "live_read", 2),
        ("2 days", "list_page", 10),
        ("34 days", "live_read", 2),
        ("35 days 1 minute", "live_read", 2),
        ("0 seconds", "list_page", 10),  # today, whatever the hour
    ):
        _event(world.db, a, key, at, endpoint_class=cls, units=units)
    age_counter(world.db, a, "read_daily", 3, today(world.db) - timedelta(days=36))
    age_counter(world.db, a, "read_daily", 4, today(world.db) - timedelta(days=34))
    owner(world.db, "INSERT INTO usage_daily (day, account_id, key_id, calls, units, endpoint_class) VALUES "
                    "(((now() AT TIME ZONE 'UTC') - interval '13 months 1 day')::date, %s, %s, 1, 2, 'live_read'), "
                    "(((now() AT TIME ZONE 'UTC') - interval '12 months')::date, %s, %s, 1, 2, 'live_read')",
          [a, key, a, key])  # fmt: skip
    first = _retention(world.db)
    assert first.deleted["usage_events"] == 1 and first.deleted["quota_counters"] == 1
    assert first.deleted["usage_daily"] == 1
    daily = (
        "SELECT day, endpoint_class::text, calls, units FROM usage_daily WHERE day > current_date - 40 ORDER BY 1, 2"
    )
    folded = owner(world.db, daily)
    two_days = owner(world.db, "SELECT ((now() - interval '2 days') AT TIME ZONE 'UTC')::date")[0][0]
    assert {r for r in folded if r[0] == two_days} in (
        {(two_days, "live_read", 2, 4), (two_days, "list_page", 1, 10)},
        {(two_days, "live_read", 1, 2), (two_days, "list_page", 1, 10)},  # "2 days 1 hour" fell on the day before
    )
    assert sum(r[2] for r in folded) == 4  # three closed-day events of 2 days and one at 34 days; today is not folded
    _retention(world.db)
    assert owner(world.db, daily) == folded  # the fold replaces: a second run writes the same totals
    assert len(events(world.db)) == 5
    assert owner(world.db, "SELECT count(*) FROM usage_daily")[0][0] == len(folded) + 1


def test_one_clock_reading_chooses_the_day_and_stamps_the_event(world: World, seam: Any) -> None:
    """O1 (§8.6): the request's first charge reads the database clock once; later charges use that ``window_start``
    and the event's ``called_at`` is that reading. The day is moved back on the live request (as if midnight passed
    between two charges): the second charge still lands on the request's day, and the event's quota is the served
    variant's, whatever order the charges ran in."""
    app, script = seam
    readings: list[datetime] = []
    yesterday = today(world.db) - timedelta(days=1)

    async def across_midnight(ctx: AdmissionContext, meter: QuotaMeter) -> str:
        await meter.charge(ctx, Quota.ASK_DAILY)
        state = meter_state(ctx)
        assert state is not None and state.called_at is not None
        readings.append(state.called_at)
        state.window_start = yesterday  # the request's day, as a request admitted before midnight holds it
        await meter.charge(ctx, Quota.SEARCH_DAILY)
        ctx.extras["metering_variant"] = "called"
        return "answered"

    script["run"] = across_midnight
    assert _post(world, app, "/v1/ask").status_code == 200
    a = world.account
    assert counters(world.db) == {(a, "ask_daily"): 1}
    assert counters(world.db, yesterday) == {(a, "search_daily"): 1}  # no second clock reading moved it
    [event] = events(world.db)
    assert event["called_at"] == readings[0] and event["quota"] == "ask_daily"


def test_the_request_line_logs_the_units_the_usage_event_recorded(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """§9.11's request line (M4c.3a): a metered search's ``units`` are its ``usage_events`` row's."""
    with caplog.at_level(logging.INFO, logger=REQUEST_LOGGER):
        assert world.search(first=5).status_code == 200
    (line,) = [json.loads(r.getMessage()) for r in caplog.records if r.name == REQUEST_LOGGER]
    ((units,),) = owner(world.db, "SELECT units FROM usage_events")
    assert line["units"] == units and units > 0
