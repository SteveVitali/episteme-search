"""§7.6's guard at EP-08 and EP-11 (M4a.3; REQ-C5-13, REQ-C5-14; I-11; ADR-063): the guarded client, over a fake
resolver, wired where §7.4 orders the guard (create, a new ``webhook_url``, ``channel`` poll → webhook, re-activation).
A refusal is 400 ``invalid-request`` on ``webhook_url`` with the code, names no address, and stores nothing."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.ids import derived_uuid7
from es.monitors.ssrf import SSRF_REFUSED
from tests.db.test_monitors_api import HOOK, mon, param, seed_docs
from tests.fakes.receiver import FakeResolver
from tests.support.database import Database
from tests.support.monitors import PUBLIC_ADDRESS, MonitorWorld, insert_monitor, monitor_world, public_guard
from tests.support.shell import quotas_with
from tests.unit.test_ssrf import STATIC

PRIVATE = "private.example"  # resolves to an address `allowed` refuses
REBOUND = "rebound.example"  # public at create, private when re-activated


@pytest.fixture
def resolver() -> FakeResolver:
    return FakeResolver({PRIVATE: ["8.8.8.8", "10.1.2.3"], "v6only.example": ["2606:4700:4700::1111"]},
                        default=[PUBLIC_ADDRESS])  # fmt: skip


@pytest.fixture
def w(db: Database, tmp_path: Path, resolver: FakeResolver) -> MonitorWorld:
    """The world with the guarded client, and a ``rate_minute`` that EP-11's walk of the whole table fits in."""
    seed_docs(db, 1)
    quotas = quotas_with(tmp_path, rate_minute=6000, rate_burst=200)
    return monitor_world(db, guard=public_guard(resolver), quotas=quotas)


def resolved(resolver: FakeResolver) -> list[str]:
    return [c.inputs["host"] for c in resolver.calls]


def refused(response: Any, code: str) -> None:
    """400 on ``webhook_url`` with ``code``, and no address of the request or the answer in the body."""
    assert param(response) == ("webhook_url", code)
    for address in ("10.1.2.3", "127.0.0.1", "169.254.169.254", "0x7f000001", "2130706433", "::1", PUBLIC_ADDRESS):
        assert address not in response.text


@pytest.mark.parametrize(("url", "code"), STATIC)
def test_ep08_refuses_each_static_rule_before_any_lookup(
    w: MonitorWorld, resolver: FakeResolver, url: str, code: str
) -> None:
    refused(w.create(webhook_url=url), code)
    assert resolved(resolver) == [] and w.sql("SELECT count(*) FROM monitors")[0][0] == 0


@pytest.mark.parametrize("host", [PRIVATE, "v6only.example", "unknown.example"])
def test_ep08_refuses_a_resolution_with_ssrf_refused(w: MonitorWorld, resolver: FakeResolver, host: str) -> None:
    resolver.default = None  # a name outside the table does not resolve
    response = w.create(webhook_url=f"https://{host}/h")
    refused(response, SSRF_REFUSED)
    assert host not in response.text and "2606:4700" not in response.text
    assert resolved(resolver) == [host] and w.sql("SELECT count(*) FROM monitors")[0][0] == 0


def test_ep08_stores_a_url_that_passes_after_one_lookup(w: MonitorWorld, resolver: FakeResolver) -> None:
    created = w.create(webhook_url=HOOK)
    assert created.status_code == 201 and resolved(resolver) == ["hooks.example"]
    assert w.sql("SELECT webhook_url FROM monitors WHERE monitor_id = %s", [mon(created)])[0][0] == HOOK


def test_ep11_runs_the_guard_at_each_point_of_section_7_4(w: MonitorWorld) -> None:
    hook = mon(w.create(webhook_url=HOOK))
    path = f"/v1/monitors/mon_{hook}"
    for url, code in STATIC:  # a new webhook_url on an active monitor
        refused(w.call("PATCH", path, json={"webhook_url": url}), code)
    refused(w.call("PATCH", path, json={"webhook_url": f"https://{PRIVATE}/h"}), SSRF_REFUSED)
    assert w.sql("SELECT webhook_url FROM monitors WHERE monitor_id = %s", [hook])[0][0] == HOOK
    poll = mon(w.create())  # channel poll → webhook
    refused(w.call("PATCH", f"/v1/monitors/mon_{poll}", json={"channel": "webhook", "webhook_url": "https://[::1]/h"}),
            "ip_literal")  # fmt: skip
    refused(w.call("PATCH", f"/v1/monitors/mon_{poll}", json={"channel": "webhook", "webhook_url": f"https://{PRIVATE}/"}),
            SSRF_REFUSED)  # fmt: skip
    assert w.sql("SELECT channel FROM monitors WHERE monitor_id = %s", [poll])[0][0] == "poll"
    moved = w.call("PATCH", path, json={"webhook_url": "https://hooks.example/b"})
    assert moved.status_code == 200 and moved.json()["data"]["webhook_url"] == "https://hooks.example/b"


def test_a_reactivation_whose_stored_url_now_resolves_privately_is_refused_and_sends_no_ping(
    w: MonitorWorld, resolver: FakeResolver
) -> None:
    """The stored URL is guarded again at re-activation (§7.4): a name re-pointed at a private address is refused
    before the caps and the ping."""
    failing: UUID = derived_uuid7(1_765_000_000_000, "mon:rebound")
    with psycopg.connect(w.db.dsn, autocommit=True) as conn:
        insert_monitor(conn, failing, w.account, status="suspended", reason="webhook_failing",
                       url=f"https://{REBOUND}/h")  # fmt: skip
    resolver.table[REBOUND] = ["169.254.169.254"]
    refused(w.call("PATCH", f"/v1/monitors/mon_{failing}", json={"status": "active"}), SSRF_REFUSED)
    assert w.ping.sent == [] and resolved(resolver) == [REBOUND]
    assert w.sql("SELECT status FROM monitors WHERE monitor_id = %s", [failing])[0][0] == "suspended"
    resolver.table[REBOUND] = [PUBLIC_ADDRESS]
    assert w.call("PATCH", f"/v1/monitors/mon_{failing}", json={"status": "active"}).status_code == 200
    assert [p.webhook_url for p in w.ping.sent] == [f"https://{REBOUND}/h"]
