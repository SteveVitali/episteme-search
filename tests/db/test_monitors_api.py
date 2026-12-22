"""EP-08 to EP-12 and EP-14 over a test database (M4a.1 AC1, AC2, AC5, AC10, AC11, AC12; REQ-B1-30, REQ-C5-05,
REQ-C5-08, REQ-C5-16, REQ-B1-33, REQ-B1-36, REQ-A3-16, REQ-B2-31).

The production registry as ``production_app`` wires it (``tests.support.monitors.monitor_world``), with FakeVoyage, a
scripted URL guard and a scripted ping port.
"""

from __future__ import annotations

import itertools
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient

from es.config.quotas import QUOTAS_FILE, load_quotas
from es.ids import IdPrefix, derived_uuid7, parse_id
from es.ingest.embed import seed_space_sync
from es.monitors.ports import PingResult
from es.monitors.secrets import secret_for, signing_secrets
from es.shell.idempotency import Claim
from tests.canary.test_canaries import _tables_holding
from tests.db.search_rows import Doc, outlet
from tests.db.test_search_pipeline import put
from tests.support.database import Database
from tests.support.idempotency import Killed
from tests.support.monitors import TEST_MASTER, MonitorWorld, insert_monitor, monitor_world
from tests.support.pipeline import record_opt_out, run
from tests.support.shell import db_now, make_keys, quotas_with

HOOK = "https://hooks.example/a"
_OUTLETS = itertools.count()


def clock(w: MonitorWorld) -> int:
    return int(w.sql("SELECT seq FROM ingest_clock")[0][0])


def seed_docs(db: Database, n: int, *, words: str = "harbor ferry", ago: timedelta = timedelta(hours=1)) -> list[UUID]:
    now = db_now(db)
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        seed_space_sync(conn)
        source = outlet(conn, f"monitor-{next(_OUTLETS)}.example")
        docs = [Doc(f"The {words} story {i}", now - ago, f"A report on the {words} number {i}.") for i in range(n)]
        return put(conn, source, docs)


def mon(response: Any) -> UUID:
    return parse_id(response.json()["data"]["monitor_id"], IdPrefix.MONITOR)


def problem(response: Any, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    return response.json()  # type: ignore[no-any-return]


def param(response: Any) -> tuple[str, str]:
    [found] = problem(response, 400)["invalid_params"]
    return found["name"], found["reason"]


@pytest.fixture
def w(db: Database) -> MonitorWorld:
    seed_docs(db, 1)
    return monitor_world(db)


def test_create_read_list_and_the_derived_fields(w: MonitorWorld) -> None:
    poll = w.create()
    assert poll.status_code == 201 and poll.headers["location"] == f"/v1/monitors/mon_{mon(poll)}"
    data = poll.json()["data"]
    assert data["webhook_secret"] is None and data["delivery"] is None and data["channel"] == "poll"
    assert data["status"] == "active" and data["evaluated_through"] == clock(w) and data["last_evaluated_at"] is None
    notices = {n["code"]: n.get("details") for n in poll.json()["notices"]}
    assert notices == {"monitor-preview": {"matched_last_24h": 1}, "retrieval-degraded": {"served": "lexical"}}
    hook = w.create("Hook", webhook_url=HOOK)
    secret = secret_for(TEST_MASTER, mon(hook), 1)
    assert hook.json()["data"]["webhook_secret"] == secret
    assert hook.json()["data"]["webhook_secret_prefix"] == secret[:8]
    assert hook.json()["data"]["delivery"] == {"last_success_at": None, "consecutive_failures": 0,
                                               "last_failure_reason": None}  # fmt: skip
    read = w.call("GET", f"/v1/monitors/mon_{mon(hook)}").json()["data"]
    assert "webhook_secret" not in read and read["webhook_url"] == HOOK
    # evaluated: max(watch_from, the sweep's cursor); its time once later than created_at
    w.sql("UPDATE instance_state SET value = to_jsonb(%s::bigint) WHERE key = 'monitor_eval_through'", [clock(w) + 5])
    w.sql("UPDATE instance_state SET value = to_jsonb(now() + interval '1 minute') WHERE key = 'monitor_eval_at'")
    read = w.call("GET", f"/v1/monitors/mon_{mon(hook)}").json()["data"]
    assert read["evaluated_through"] == clock(w) + 5 and read["last_evaluated_at"] is not None
    first = w.call("GET", "/v1/monitors", params={"first": 1}).json()
    assert [e["node"]["name"] for e in first["edges"]] == ["Harbor watch"] and first["page_info"]["has_next_page"]
    after = first["page_info"]["end_cursor"]
    rest = w.call("GET", "/v1/monitors", params={"first": 1, "after": after}).json()
    assert [e["node"]["name"] for e in rest["edges"]] == ["Hook"] and not rest["page_info"]["has_next_page"]
    assert w.call("GET", "/v1/monitors", params={"after": after[:-4]}).status_code == 400  # a broken cursor


def test_another_accounts_monitor_is_not_found(w: MonitorWorld) -> None:
    hook = f"/v1/monitors/mon_{mon(w.create(webhook_url=HOOK))}"
    _, [other] = make_keys(w.db, 4402)
    for method, path, body in (("GET", hook, None), ("PATCH", hook, {"name": "x"}), ("DELETE", hook, None),
                               ("POST", f"{hook}/rotate-secret", None)):  # fmt: skip
        assert w.call(method, path, key=other, json=body).status_code == 404, method
    run(record_opt_out(w.db.dsn))  # Voyage may be called
    calls = len(w.embed.calls_to("embed"))
    assert w.call("PATCH", hook, key=other, json={"query": {"q": "harbor"}}).status_code == 404
    assert len(w.embed.calls_to("embed")) == calls  # the 404 before any Voyage call
    assert w.call("PATCH", hook, json={"query": {"q": "harbor"}}).status_code == 200
    assert len(w.embed.calls_to("embed")) == calls + 1
    assert w.call("DELETE", hook).status_code == 204 and w.call("DELETE", hook).status_code == 404


def test_the_dry_run_refuses_a_query_too_broad_and_stores_nothing(w: MonitorWorld) -> None:
    seed_docs(w.db, 200, words="harbor ferry")  # 201 with the fixture's one
    seed_docs(w.db, 5, words="harbor ferry", ago=timedelta(hours=30))  # outside the 24 hours
    seed_docs(w.db, 4, words="harbor ferry", ago=timedelta(hours=-3))  # future-dated (§4.7): not in them either
    name, reason = param(w.create())
    assert name == "query.q" and reason == "too broad: 201 matches in the last 24 hours; the limit is 200 a day"
    assert w.sql("SELECT count(*) FROM monitors")[0][0] == 0
    narrow = w.create(q="number 7")
    assert {n["code"]: n.get("details") for n in narrow.json()["notices"]}["monitor-preview"]["matched_last_24h"] >= 1


def test_the_dry_run_counts_a_syndication_group_once(w: MonitorWorld) -> None:
    ids = seed_docs(w.db, 3, words="tidal barrier")
    with psycopg.connect(w.db.dsn) as conn, conn.transaction():  # two copies in one group, search rows synced
        conn.execute("INSERT INTO syndication_groups (group_id, canonical_document_id, member_count) "
                     "VALUES (%s, %s, 2)", [ids[0], ids[0]])  # fmt: skip
        conn.execute("UPDATE documents SET syndication_group_id = %s WHERE document_id = ANY (%s)", [ids[0], ids[:2]])
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [ids[:2]])

    def matched(collapse: bool) -> int:
        body = {"name": "n", "query": {"q": "tidal barrier", "collapse_syndicated": collapse}, "channel": "poll"}
        made = w.call("POST", "/v1/monitors", json=body)
        return int({n["code"]: n.get("details") for n in made.json()["notices"]}["monitor-preview"]["matched_last_24h"])

    assert (matched(True), matched(False)) == (2, 3)


def test_the_three_limits_and_ep15(w: MonitorWorld, tmp_path: Path) -> None:
    made = [w.create(f"m{i}") for i in range(3)]
    assert all(r.status_code == 201 for r in made)
    refused = problem(w.create("m4"), 403)
    assert (refused["type"].rsplit("/", 1)[-1], refused["limit"], refused["max"]) == ("resource-limit-reached",
                                                                                      "monitors_active", 3)  # fmt: skip
    usage = {q["quota"]: q for q in w.call("GET", "/v1/usage").json()["data"]["quotas"]}["monitors_active"]
    assert (usage["used"], usage["limit"], usage["remaining"]) == (3, refused["max"], 0)  # AC11: the count enforced
    paused = f"/v1/monitors/mon_{mon(made[0])}"
    assert w.call("PATCH", paused, json={"status": "paused"}).status_code == 200
    assert w.create("m5").status_code == 201
    assert problem(w.call("PATCH", paused, json={"status": "active"}), 403)["limit"] == "monitors_active"  # resume
    # every state counts toward monitors_per_account: the 21st is refused as that limit
    states = [("paused", None), ("suspended", "webhook_failing"), ("suspended", "secret_reset_required"),
              ("suspended", "account_suspended")]  # fmt: skip
    with psycopg.connect(w.db.dsn, autocommit=True) as conn:
        for i in range(16):
            status, reason = states[i % 4]
            insert_monitor(conn, UUID(int=i + 1), w.account, status=status, reason=reason)
    assert w.sql("SELECT count(*) FROM monitors WHERE account_id = %s", [w.account])[0][0] == 20
    assert problem(w.create("m21"), 403)["limit"] == "monitors_per_account"
    # monitors_global: a plain count over every account
    text = QUOTAS_FILE.read_text().replace("monitors_global = 5000", "monitors_global = 3")
    (tmp_path / "quotas.toml").write_text(text)
    other = monitor_world(w.db, github_id=4403, quotas=load_quotas(tmp_path / "quotas.toml"))
    assert problem(other.create(), 403)["limit"] == "monitors_global"


def test_the_configuration_snapshot() -> None:
    quotas = load_quotas()
    free = quotas.plan("free")
    assert [free.integer(k) for k in ("monitors_active", "monitors_per_account", "monitor_matches_daily")] == [
        3,
        20,
        200,
    ]
    assert quotas.service.integer("monitors_global") == 5000


def test_the_url_guard_and_a_failed_ping(w: MonitorWorld) -> None:
    w.guard.refuse["https://10.0.0.1/h"] = "ip_literal"
    assert param(w.create(webhook_url="https://10.0.0.1/h")) == ("webhook_url", "ip_literal")
    assert w.sql("SELECT count(*) FROM monitors")[0][0] == 0
    failing = derived_uuid7(1_765_000_000_000, "mon:failing")
    with psycopg.connect(w.db.dsn, autocommit=True) as conn:
        insert_monitor(conn, failing, w.account, status="suspended", reason="webhook_failing")
        conn.execute("UPDATE monitors SET consecutive_failures = 6, failing_since = now() WHERE monitor_id = %s",
                     [failing])  # fmt: skip
    path = f"/v1/monitors/mon_{failing}"
    w.ping.result = PingResult(ok=False, code="http_500")
    assert param(w.call("PATCH", path, json={"status": "active"})) == ("webhook_url", "http_500")
    assert w.sql("SELECT status FROM monitors WHERE monitor_id = %s", [failing])[0][0] == "suspended"
    w.ping.result = PingResult(ok=True)
    done = w.call("PATCH", path, json={"webhook_url": "https://hooks.example/new"}).json()["data"]
    assert done["status"] == "active" and done["delivery"]["consecutive_failures"] == 0
    assert (
        w.ping.sent[-1].webhook_url == "https://hooks.example/new"
        and w.guard.checked[-1] == w.ping.sent[-1].webhook_url
    )


def test_a_reactivation_over_the_active_cap_sends_no_ping(w: MonitorWorld) -> None:
    """§7.4's order: the URL guard, both caps, then the ping."""
    failing = derived_uuid7(1_765_000_000_000, "mon:capped")
    with psycopg.connect(w.db.dsn, autocommit=True) as conn:
        insert_monitor(conn, failing, w.account, status="suspended", reason="webhook_failing")
        for i in range(3):
            insert_monitor(conn, derived_uuid7(1_765_000_000_000, f"mon:full{i}"), w.account)
    refused = problem(w.call("PATCH", f"/v1/monitors/mon_{failing}", json={"status": "active"}), 403)
    assert refused["limit"] == "monitors_active" and w.ping.sent == []


def test_rotation_overlap_and_a_second_rotation(w: MonitorWorld) -> None:
    hook = mon(w.create(webhook_url=HOOK))
    path = f"/v1/monitors/mon_{hook}/rotate-secret"
    first = w.call("POST", path).json()["data"]
    assert first["webhook_secret"] == secret_for(TEST_MASTER, hook, 2) and first["previous_secret_valid_until"]
    second = w.call("POST", path).json()["data"]
    row = w.sql("SELECT secret_version, prev_secret_valid_until, now() FROM monitors WHERE monitor_id = %s", [hook])[0]
    assert row[0] == 3 and row[1] - row[2] > timedelta(hours=23)
    assert signing_secrets(TEST_MASTER, hook, row[0], row[1], row[2]) == [second["webhook_secret"],
                                                                         first["webhook_secret"]]  # fmt: skip
    assert signing_secrets(TEST_MASTER, hook, row[0], row[1], row[1]) == [second["webhook_secret"]]
    poll = mon(w.create("p"))
    assert problem(w.call("POST", f"/v1/monitors/mon_{poll}/rotate-secret"), 400)["invalid_params"] == []
    w.sql("UPDATE monitors SET status = 'suspended', status_reason = 'secret_reset_required' WHERE monitor_id = %s",
          [hook])  # fmt: skip
    assert param(w.call("PATCH", f"/v1/monitors/mon_{hook}", json={"status": "active"}))[1].endswith("(EP-14)")
    reset = w.call("POST", path).json()["data"]
    assert reset["previous_secret_valid_until"] is None
    read = w.call("GET", f"/v1/monitors/mon_{hook}").json()["data"]
    assert read["status"] == "active" and read["evaluated_through"] == clock(w)


def test_channel_changes(w: MonitorWorld) -> None:
    poll = mon(w.create())
    path = f"/v1/monitors/mon_{poll}"
    renamed = w.call("PATCH", path, json={"name": "Renamed"}).json()["data"]
    assert renamed["name"] == "Renamed" and "webhook_secret" not in renamed
    to_hook = w.call("PATCH", path, json={"channel": "webhook", "webhook_url": HOOK}).json()["data"]
    assert to_hook["webhook_secret"] == secret_for(TEST_MASTER, poll, 1) and w.guard.checked[-1] == HOOK
    w.sql("INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq) "
          "VALUES (uuidv7(), %s, 1, 1)", [poll])  # fmt: skip
    to_poll = w.call("PATCH", path, json={"channel": "poll"}).json()["data"]
    assert to_poll["webhook_url"] is None and to_poll["webhook_secret_prefix"] is None and to_poll["delivery"] is None
    assert w.sql("SELECT state::text FROM webhook_deliveries WHERE monitor_id = %s", [poll]) == [("cancelled",)]
    again = w.call("PATCH", path, json={"channel": "webhook", "webhook_url": HOOK}).json()["data"]
    assert again["webhook_secret"] == secret_for(TEST_MASTER, poll, 2)  # a new version, a new secret
    assert param(w.call("PATCH", path, json={"status": "suspended"}))[0] == "status"  # not client-settable


def test_idempotent_create_and_rotation_through_a_held_request_and_a_kill(
    w: MonitorWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = {"Idempotency-Key": "create-1"}
    body = {"name": "Hook", "query": {"q": "harbor ferry"}, "channel": "webhook", "webhook_url": HOOK}
    w.guard.gate = threading.Event()
    held: list[Any] = []
    first = threading.Thread(target=lambda: held.append(w.call("POST", "/v1/monitors", json=body, headers=key)))
    first.start()
    assert w.guard.entered.wait(10)
    assert problem(w.call("POST", "/v1/monitors", json=body, headers=key), 409)["retry_after"] == 1  # a retry
    w.guard.gate.set()
    first.join(10)
    replay = w.call("POST", "/v1/monitors", json=body, headers=key)
    assert replay.headers["idempotent-replayed"] == "true" and replay.json() == held[0].json()
    assert replay.json()["data"]["webhook_secret"] == secret_for(TEST_MASTER, mon(replay), 1)  # re-derived
    # a kill between the monitor's insert and the record's completion: one transaction, so nothing is kept
    real = Claim.complete_in

    async def killed(self: Claim, conn: Any, payload: Any, **kw: Any) -> None:
        raise Killed

    monkeypatch.setattr(Claim, "complete_in", killed)
    raw = TestClient(w.app, raise_server_exceptions=True, headers={"Authorization": f"Bearer {w.key}"})
    rotate = f"/v1/monitors/mon_{mon(replay)}/rotate-secret"
    with pytest.raises(Killed):
        raw.post("/v1/monitors", json={**body, "name": "K"}, headers={"Idempotency-Key": "create-2"})
    with pytest.raises(Killed):
        raw.post(rotate, headers={"Idempotency-Key": "rotate-1"})
    monkeypatch.setattr(Claim, "complete_in", real)
    assert w.sql("SELECT count(*) FROM monitors WHERE name = 'K'")[0][0] == 0
    assert w.sql("SELECT secret_version FROM monitors WHERE monitor_id = %s", [mon(replay)])[0][0] == 1
    w.sql("UPDATE idempotency_records SET expires_at = now() - interval '1 second' WHERE status_code IS NULL")
    for _ in range(2):  # the retries after the claims lapse: one monitor, one rotation
        created = w.call("POST", "/v1/monitors", json={**body, "name": "K"}, headers={"Idempotency-Key": "create-2"})
        rotated = w.call("POST", rotate, headers={"Idempotency-Key": "rotate-1"})
    assert created.status_code == 201 and created.headers["idempotent-replayed"] == "true"
    assert rotated.json()["data"]["webhook_secret"] == secret_for(TEST_MASTER, mon(replay), 2)
    assert rotated.headers["idempotent-replayed"] == "true"
    assert w.sql("SELECT count(*) FROM monitors WHERE name = 'K'")[0][0] == 1
    assert w.sql("SELECT secret_version FROM monitors WHERE monitor_id = %s", [mon(replay)])[0][0] == 2
    stored = b"".join(bytes(r[0]) for r in w.sql("SELECT response FROM idempotency_records"))
    for version in (1, 2):
        assert secret_for(TEST_MASTER, mon(replay), version).encode() not in stored
        assert secret_for(TEST_MASTER, mon(created), version).encode() not in stored


def test_a_monitors_query_lives_only_as_long_as_the_monitor(w: MonitorWorld) -> None:
    """REQ-B2-31's monitor TTL: deleting the monitor, or its account, removes ``q`` and its derived columns."""
    path = f"/v1/monitors/mon_{mon(w.create(q='zqmonitorttl1'))}"
    assert w.sql("SELECT count(*) FROM monitors WHERE q = 'zqmonitorttl1'")[0][0] == 1
    assert w.call("DELETE", path).status_code == 204
    assert run(_tables_holding(w.db.dsn, "zqmonitorttl1")) == set()  # q, query_tsq and query_embedding went with it
    w.create(q="zqmonitorttl2")
    w.sql("DELETE FROM accounts WHERE account_id = %s", [w.account])
    assert run(_tables_holding(w.db.dsn, "zqmonitorttl2")) == set()


def test_quotas_with_still_reads_one_loader(tmp_path: Path) -> None:
    assert quotas_with(tmp_path, monitors_active=5).plan("free").integer("monitors_active") == 5
