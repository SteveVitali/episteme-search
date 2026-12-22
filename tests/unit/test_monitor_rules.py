"""The monitor rules without a database (M4a.1): §7.5's secret test vector and signing set, §7.4's EP-11 plan with its
400s, §7.3's day counters and notice, and §7.1's leg state (REQ-B1-30, REQ-C5-04, REQ-C5-07, REQ-C5-08)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from es.api.envelope import Notices
from es.api.problems import ProblemError
from es.monitors.caps import DayCounters, cap_notice
from es.monitors.lifecycle import STATES, Row, patch_assignments, plan_patch
from es.monitors.rules import Leg, leg_state
from es.monitors.secrets import SECRET_CHARS, secret_for, secret_prefix, signature_v1, signing_secrets

MONITOR = UUID("01a23267-e780-7a59-a3ff-0238e38acf3f")
MASTER = bytes(32)
BODY = (
    b'{"type":"monitor.ping","delivery_id":"dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87",'
    b'"monitor_id":"mon_01a23267-e780-7a59-a3ff-0238e38acf3f","created_at":"2026-12-01T16:22:00Z",'
    b'"resume_after":null}'
)
T = 1796142120
V1 = "whs_qev50AUqFPvb9yZPZn90wvwS-NCIk2ye6_EKsp06J14"
V2 = "whs_yj88R5IGh5CeF44OmZxujStM3Tum2LOl6rP1wZ8Rkdo"


def test_the_secret_and_signature_test_vector_byte_for_byte() -> None:
    """§7.5's vector: master 32 zero bytes, the monitor, versions 1 and 2, the 192-byte ping at t."""
    assert len(BODY) == 192
    assert secret_for(MASTER, MONITOR, 1) == V1 and secret_for(MASTER, MONITOR, 2) == V2
    assert len(V1) == SECRET_CHARS and secret_prefix(V1) == "whs_qev5"
    assert signature_v1(V1, T, BODY) == "4f19ad0a5b136ae170491274db6e9dba1f919a2449d1bb521e311fdd12f516b3"
    assert signature_v1(V2, T, BODY) == "91064a00bf18668eeee8ec1e19524c0d631134244519dde8f423ddabcaf25fa8"


def test_the_signing_set_holds_the_new_secret_first_for_24_hours_then_one() -> None:
    rotated = datetime(2026, 12, 1, tzinfo=UTC)
    until = rotated + timedelta(hours=24)
    assert signing_secrets(MASTER, MONITOR, 2, until, rotated) == [V2, V1]
    assert signing_secrets(MASTER, MONITOR, 2, until, until - timedelta(seconds=1)) == [V2, V1]
    assert signing_secrets(MASTER, MONITOR, 2, until, until) == [V2]
    # a second rotation inside the overlap: only the last two sign
    v3 = secret_for(MASTER, MONITOR, 3)
    assert signing_secrets(MASTER, MONITOR, 3, until + timedelta(hours=1), rotated) == [v3, V2]
    assert signing_secrets(MASTER, MONITOR, None, None, rotated) == []
    assert signing_secrets(MASTER, MONITOR, 1, until, rotated) == [V1]  # no version 0


def row(status: str = "active", reason: str | None = None, channel: str = "webhook") -> Row:
    return Row(MONITOR, status, reason, channel, "https://a.example/h" if channel == "webhook" else None, 1)


def refusal(r: Row, present: dict[str, Any]) -> tuple[str, str]:
    with pytest.raises(ProblemError) as caught:
        plan_patch(r, present)
    [param] = caught.value.extensions["invalid_params"]
    return param["name"], param["reason"]


def test_the_status_table_is_section_7_4s() -> None:
    assert [(s.status, s.reason, s.evaluated, s.delivered) for s in STATES] == [
        ("active", None, True, True),
        ("paused", None, False, False),
        ("suspended", "webhook_failing", True, False),
        ("suspended", "secret_reset_required", False, False),
        ("suspended", "account_suspended", False, False),
    ]


def test_ep11_plans_follow_the_event_table() -> None:
    assert plan_patch(row(), {"status": "paused"}).pause
    assert plan_patch(row("paused"), {"status": "active"}).resume
    assert plan_patch(row("paused"), {"status": "active"}).activates
    assert plan_patch(row(), {"status": "active"}) == plan_patch(row(), {})  # the current state is a no-op
    failing = row("suspended", "webhook_failing")
    assert plan_patch(failing, {"status": "active"}).reactivate
    assert plan_patch(failing, {"status": "active"}).guard_url == "https://a.example/h"  # the stored URL is guarded
    by_url = plan_patch(failing, {"webhook_url": "https://b.example/h"})
    assert by_url.reactivate and by_url.new_url == by_url.guard_url == "https://b.example/h"
    new_url = plan_patch(row("paused"), {"webhook_url": "https://b.example/h"})
    assert new_url.new_url == "https://b.example/h" and not new_url.reactivate
    assert "failing_since" in patch_assignments(new_url)  # failure state cleared, the secret unchanged
    assert "secret_version" not in patch_assignments(new_url)
    to_webhook = plan_patch(row(channel="poll"), {"channel": "webhook", "webhook_url": "https://c.example/h"})
    assert to_webhook.to_webhook and to_webhook.guard_url == "https://c.example/h"
    assert {"secret_version", "outbox_through"} <= set(patch_assignments(to_webhook))
    to_poll = plan_patch(row("paused"), {"channel": "poll"})
    assert to_poll.to_poll and patch_assignments(to_poll)["webhook_url"] == "NULL"
    pause = patch_assignments(plan_patch(row(), {"status": "paused"}))
    assert "greatest" in pause["watch_from"] and "last_evaluated_at" in pause  # the frozen fields


@pytest.mark.parametrize(
    ("r", "present", "expected"),
    [
        (row("suspended", "webhook_failing"), {"status": "paused"}, ("status", "a suspended monitor cannot be paused")),
        (row("suspended", "secret_reset_required"), {"status": "active"}, ("status", "EP-14")),
        (row("suspended", "secret_reset_required"), {"webhook_url": "https://b.example/h"}, ("webhook_url", "EP-14")),
        (row("suspended", "account_suspended"), {"status": "active"}, ("status", "unsuspended")),
        (row("suspended", "webhook_failing"), {"channel": "poll"}, ("channel", "active or paused")),
        (row("suspended", "secret_reset_required", "poll"), {"channel": "webhook", "webhook_url": "https://x.example/h"},
         ("channel", "active or paused")),
        (row(channel="poll"), {"channel": "webhook"}, ("webhook_url", "required when channel is webhook")),
        (row(), {"channel": "poll", "webhook_url": "https://b.example/h"}, ("webhook_url", "no webhook_url")),
        (row(channel="poll"), {"webhook_url": "https://b.example/h"}, ("webhook_url", "no webhook_url")),
        (row(), {"webhook_url": None}, ("webhook_url", "required while channel is webhook")),
    ],
)  # fmt: skip
def test_ep11_refusals_name_their_member(r: Row, present: dict[str, Any], expected: tuple[str, str]) -> None:
    name, reason = refusal(r, present)
    assert name == expected[0] and expected[1] in reason


def test_day_counters_reset_on_a_new_utc_day_and_the_notice_reads_them() -> None:
    today, yesterday = date(2026, 12, 22), date(2026, 12, 21)
    old = DayCounters(yesterday, 200, 7)
    assert old.used_today(today) == 0
    assert old.after(today, 3, 0) == DayCounters(today, 3, 0)  # a new day resets both counts and moves the date
    assert old.after(yesterday, 0, 2) == DayCounters(yesterday, 200, 9)  # a drop is counted
    notices = Notices()
    cap_notice(DayCounters(today, 200, 9), notices)
    [notice] = notices.as_list()
    assert notice.code == "monitor-match-cap-reached" and notice.details == {"day": "2026-12-22", "dropped": 9}
    quiet = Notices()
    cap_notice(DayCounters(today, 200, 0), quiet)
    assert quiet.as_list() == []


def test_the_leg_state() -> None:
    assert leg_state(None, True) is Leg.OFF and leg_state(None, False) is Leg.OFF
    assert leg_state(0.5, False) is Leg.PENDING and leg_state(0.5, True) is Leg.ON
