"""``es-capper``'s rule over sample budget messages on a fake clock and fake GCP (Part 09 §9.2; REQ-D1-03; REQ-D2-06's
stop at $76.80; Part 11 §11.4.5 "Clock; GCP": sample budget messages).

The messages are ``tests/support/budget_messages.py``'s, in Google's format; the budget and the stop ratio are read
from ``[budgets]``.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from es_capper.core import CONTROL_OBJECT, ENV, CapperError, Gcp, Outcome, Target, handle, parse, render

from es.clock import FakeClock
from tests.support.budget_messages import BUDGET, MARCH, NOW, STOP, TARGET, message


class FakeGcp:
    """Records every call; an instance that the first stop leaves ``STOPPING``."""

    def __init__(self, status: str = "RUNNING", fail: str = "", error: Exception | None = None) -> None:
        self.status, self.fail, self.error = status, fail, error
        self.calls: list[tuple[str, ...]] = []
        self.objects: dict[tuple[str, str], bytes] = {}

    def write_object(self, bucket: str, name: str, body: bytes) -> None:
        self.calls.append(("write", bucket, name))
        if self.fail == "write":
            raise self.error or OSError("upload failed")
        self.objects[bucket, name] = body

    def instance_status(self, target: Target) -> str:
        self.calls.append(("get", target.project, target.zone, target.instance))
        return self.status

    def stop_instance(self, target: Target) -> None:
        self.calls.append(("stop", target.project, target.zone, target.instance))
        if self.fail == "stop":
            raise self.error or OSError("stop failed")
        self.status = "STOPPING"

    def control(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.objects[TARGET.bucket, CONTROL_OBJECT])
        return loaded


class Log:
    def __init__(self) -> None:
        self.lines: list[tuple[str, str, dict[str, object]]] = []

    def __call__(self, event: str, severity: str = "INFO", **fields: object) -> None:
        self.lines.append((event, severity, fields))

    def events(self) -> list[str]:
        return [event for event, _, _ in self.lines]


def run(msg: dict[str, Any], gcp: FakeGcp, at: datetime = NOW, log: Log | None = None) -> Outcome:
    return handle(msg, gcp, FakeClock(at), TARGET, log or Log())


# Every threshold of the budget (0.5, 0.8, 1.0 actual) and the stop (1.2), below, at and over, as dollar amounts.
_CENT = Decimal("0.01")
CASES = [(r, BUDGET * Decimal(r) + d) for r in ("0.5", "0.8", "1.0", "1.2") for d in (-_CENT, Decimal(0), _CENT)]


@pytest.mark.parametrize(("threshold", "cost"), CASES)
def test_each_threshold_below_at_and_over_rewrites_the_file_and_stops_only_from_the_stop_ratio(
    threshold: str, cost: Decimal
) -> None:
    crossed = [t for t in (0.5, 0.8, 1.0) if cost >= BUDGET * Decimal(str(t))]
    extra: dict[str, Any] = {"alertThresholdExceeded": max(crossed)} if crossed else {}  # absent until crossed
    gcp, log = FakeGcp(), Log()
    outcome = run(message(cost, **extra), gcp, log=log)
    stops = cost / BUDGET >= STOP
    assert gcp.control() == {"month": "2027-03", "ratio": float(cost / BUDGET), "written_at": "2027-03-14T09:30:00Z"}
    assert outcome is (Outcome.STOPPED if stops else Outcome.WRITTEN)
    assert [c[0] for c in gcp.calls] == (["write", "get", "stop"] if stops else ["write"])
    assert log.events().count("capper.stopped") == (1 if stops else 0)


def test_a_forecast_threshold_alone_writes_the_actual_ratio_and_stops_nothing() -> None:
    gcp = FakeGcp()
    msg = message(BUDGET * Decimal("0.6"), alertThresholdExceeded=0.5, forecastThresholdExceeded=1.0)
    assert run(msg, gcp) is Outcome.WRITTEN
    assert gcp.control()["ratio"] == 0.6
    assert [c[0] for c in gcp.calls] == ["write"]


def test_req_d2_06_the_stop_is_at_76_80_of_64() -> None:
    assert Decimal("76.80") == BUDGET * STOP
    stopped, below = FakeGcp(), FakeGcp()
    assert run(message(Decimal("76.80")), stopped) is Outcome.STOPPED
    assert ("stop", "es-mock-project", "us-central1-a", "es-vm") in stopped.calls
    assert run(message(Decimal("76.79")), below) is Outcome.WRITTEN
    assert not [c for c in below.calls if c[0] in {"get", "stop"}]


def test_at_the_stop_ratio_the_vm_is_stopped_once_and_left_alone_once_stopped() -> None:
    gcp, log = FakeGcp(), Log()
    msg = message(BUDGET * Decimal("1.3"))
    assert run(msg, gcp, log=log) is Outcome.STOPPED
    assert run(msg, gcp, NOW + timedelta(hours=3), log) is Outcome.NOT_RUNNING  # STOPPING: not touched again
    already = FakeGcp(status="TERMINATED")
    assert run(msg, already, log=log) is Outcome.NOT_RUNNING
    assert [c[0] for c in gcp.calls].count("stop") == 1
    assert [c[0] for c in already.calls] == ["write", "get"]
    stopped = [(sev, f) for e, sev, f in log.lines if e == "capper.stopped"]
    assert stopped == [("ALERT", {"instance": "es-vm", "month": "2027-03", "ratio": 1.3})]


def test_a_duplicate_changes_nothing_but_written_at_and_every_message_rewrites() -> None:
    gcp = FakeGcp()
    msg = message(BUDGET * Decimal("0.85"), alertThresholdExceeded=0.8)
    run(msg, gcp)
    first = gcp.control()
    run(msg, gcp, NOW + timedelta(hours=5))
    second = gcp.control()
    assert first.keys() == second.keys() and all(first[k] == second[k] for k in first if k != "written_at")
    assert (first["written_at"], second["written_at"]) == ("2027-03-14T09:30:00Z", "2027-03-14T14:30:00Z")
    run(message(BUDGET * Decimal("0.3")), gcp, NOW + timedelta(hours=6))  # a lower figure, e.g. out of order
    assert gcp.control()["ratio"] == 0.3
    assert [c[0] for c in gcp.calls] == ["write", "write", "write"]


@pytest.mark.parametrize(
    ("start", "at"),
    [
        ("2027-02-01T08:00:00Z", NOW),  # last month's figure, delivered late or retried
        ("2027-04-01T07:00:00Z", NOW),  # a month ahead
        ("2027-02-01T08:00:00Z", datetime(2027, 3, 1, 3, tzinfo=UTC)),  # February's interval in March's first UTC hours
    ],
)
def test_a_notification_of_another_utc_month_is_ignored(start: str, at: datetime) -> None:
    gcp, log = FakeGcp(), Log()
    assert run(message(BUDGET * 2, start=start), gcp, at, log) is Outcome.IGNORED
    assert gcp.calls == []
    assert log.lines[0][0] == "capper.ignored" and log.lines[0][2]["reason"] == "another month"


def test_the_month_is_the_utc_month_of_the_interval_start() -> None:
    gcp = FakeGcp()
    late = datetime(2027, 3, 31, 23, 59, tzinfo=UTC)
    assert run(message(BUDGET * Decimal("1.25"), start=MARCH), gcp, late) is Outcome.STOPPED
    assert parse(message(1, start="2027-07-01T07:00:00Z")).month == "2027-07"  # seven hours into the UTC month
    assert parse(message(1, start="2027-07-01T00:00:00-07:00")).month == "2027-07"


@pytest.mark.parametrize(
    "msg",
    [
        {},
        {"message": {}},
        {"message": {"data": "not base64!"}},
        {"message": {"data": base64.b64encode(b"[1, 2]").decode()}},
        {"message": {"data": base64.b64encode(b'{"costAmount": 1, "budgetAmount": 64}').decode()}},
        message(1, start="2027-03-01T08:00:00"),  # no offset
        message(1, budget=Decimal(0)),
        {"message": {"data": base64.b64encode(json.dumps({"costAmount": "1", "budgetAmount": 64,
                                                          "costIntervalStart": MARCH}).encode()).decode()}},
    ],
)  # fmt: skip
def test_a_message_that_is_not_a_budget_notification_is_dropped_with_a_log(msg: dict[str, Any]) -> None:
    gcp, log = FakeGcp(), Log()
    assert run(msg, gcp, log=log) is Outcome.IGNORED
    assert gcp.calls == []
    assert log.lines[0][:2] == ("capper.ignored", "WARNING")


def test_a_failed_write_still_stops_and_raises_for_a_retry() -> None:
    gcp, log = FakeGcp(fail="write"), Log()
    with pytest.raises(CapperError, match="write"):
        run(message(BUDGET * Decimal("1.2")), gcp, log=log)
    assert [c[0] for c in gcp.calls] == ["write", "get", "stop"]
    assert [e for e in log.events() if e != "capper.written"] == ["capper.failed", "capper.stopped"]


def test_a_failed_stop_raises_after_the_write() -> None:
    gcp, log = FakeGcp(fail="stop"), Log()
    with pytest.raises(CapperError, match="stop"):
        run(message(BUDGET * Decimal("1.5")), gcp, log=log)
    assert gcp.control()["ratio"] == 1.5
    assert "capper.stopped" not in log.events()
    assert ("capper.failed", "ERROR") in [(e, s) for e, s, _ in log.lines]


class Forbidden(OSError):
    code = 403  # the status an HTTPError carries


def test_a_failure_logs_its_class_and_http_status_not_its_text_and_is_the_errors_cause() -> None:
    error = Forbidden("Bearer synthetic-token in an echoed request")
    gcp, log = FakeGcp(fail="stop", error=error), Log()
    with pytest.raises(CapperError) as raised:
        run(message(BUDGET * 2), gcp, log=log)
    assert raised.value.__cause__ is error
    failed = [fields for event, _, fields in log.lines if event == "capper.failed"]
    assert failed == [{"step": "stop", "instance": "es-vm", "reason": "Forbidden", "http_status": 403}]
    assert "synthetic-token" not in repr(log.lines)  # the line; the raised error chains the cause for its traceback


def test_the_rule_never_touches_billing_or_starts_or_deletes_anything() -> None:
    """The fake has exactly the three calls; the rule asks for nothing else, at any ratio."""
    for ratio in ("0", "0.5", "1.0", "1.2", "5"):
        gcp = FakeGcp(status="TERMINATED")
        run(message(BUDGET * Decimal(ratio)), gcp)
        assert {c[0] for c in gcp.calls} <= {"write", "get", "stop"}
    # The interface the rule is typed against offers these three operations and no other (mypy refuses a fourth).
    operations = {name for name in vars(Gcp) if not name.startswith("_")}
    assert operations == {"write_object", "instance_status", "stop_instance"}


def test_the_target_comes_from_the_functions_environment() -> None:
    env = dict(zip(ENV, ("p", "z", "es-drill", "b", "1.2"), strict=True))
    assert Target.from_env(env) == Target("p", "z", "es-drill", "b", Decimal("1.2"))
    for name in ENV:
        with pytest.raises(CapperError, match=name):
            Target.from_env({**env, name: ""})
    for bad in ("x", "0", "-1", "NaN"):
        with pytest.raises(CapperError, match="ES_CAPPER_STOP_RATIO"):
            Target.from_env({**env, "ES_CAPPER_STOP_RATIO": bad})


def test_render_writes_the_three_fields_of_section_9_2() -> None:
    note = parse(message(Decimal("70.4")))
    assert json.loads(render(note, NOW)) == {"month": "2027-03", "ratio": 1.1, "written_at": "2027-03-14T09:30:00Z"}
