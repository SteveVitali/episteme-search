"""The ``ops.alert`` line, the once-an-hour rule and the bridge every part's ``ALERT`` line goes through (Part 09 §9.11
"The ops check", policy A2; REQ-D1-27, REQ-C6-32; ADR-075). Also two found-later and handoff clauses: REQ-F1-08's
``client-ip-lost`` alert (owned by M1.2a) and D-M4b.4-5's leaked-key alerts (§8.12)."""

from __future__ import annotations

import io
import json
import logging
import re
from datetime import UTC, datetime, timedelta

import pytest
from es_infra.alerts import A2_EVENTS, A2_FILTER

from es.clock import FakeClock
from es.ingest.freshness import STALL_EVENT
from es.ingest.write import UNSUPPRESSED_EVENT
from es.obs import ops_alert
from es.obs.ops_alert import EVENT, AlertBridge, Throttle, WindowCount, alert_line, check_of
from es.shell import limits, metering, secret_scanning
from es.shell.admission import USAGE_WRITE_FAILED
from es.shell.client_ip import CLIENT_IP_LOST, resolve_client
from es.worker import removal, retention
from tests.support.pins import REPO_ROOT

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def a2_matches(line: str) -> bool:
    """Policy A2's filter, ``jsonPayload.event=(…)``, over a line the Ops Agent parses (``parse_json``)."""
    assert "jsonPayload.event=(" + " OR ".join(f'"{e}"' for e in A2_EVENTS) + ")" == A2_FILTER
    body = json.loads(line)
    return isinstance(body, dict) and body.get("event") in A2_EVENTS


def bridged(clock: FakeClock, half: str = "api") -> tuple[AlertBridge, io.StringIO, logging.Logger]:
    stream = io.StringIO()
    bridge = AlertBridge(half, stream, clock)
    logger = logging.getLogger(f"tests.ops_alert.{id(stream)}")
    logger.addHandler(bridge)
    logger.propagate = False
    return bridge, stream, logger


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_the_line_is_one_json_object_a2_matches_and_refuses_free_text() -> None:
    line = alert_line("hot-set", "worker", {"bytes": 4_100_000_000, "threshold": 4_000_000_000})
    assert a2_matches(line)
    assert json.loads(line) == {"severity": "ERROR", "event": EVENT, "check": "hot-set", "half": "worker",
                                "bytes": 4_100_000_000, "threshold": 4_000_000_000}  # fmt: skip
    with pytest.raises(ValueError, match="not an id"):
        alert_line("x", "host", {"detail": "a sentence with spaces"})  # I-1: no text in the line
    with pytest.raises(ValueError, match="check id"):
        alert_line("Bad Check", "host")


def test_check_ids_come_from_the_alert_messages_first_word() -> None:
    assert check_of("ALERT ccnews_stalled: no new CC-NEWS path for 7.0 h") == "ccnews_stalled"
    assert check_of("ALERT idempotency-write-failed") == "idempotency-write-failed"
    assert check_of("ALERT") is None and check_of("ALERT ") is None
    assert check_of("an ALERT inside") is None and check_of("alert lower-case") is None


def test_a_check_writes_at_most_once_an_hour_and_edge_mode_once_a_day() -> None:
    throttle = Throttle({"edge-mode": timedelta(days=1)})
    assert throttle.due("hot-set", NOW)
    assert not throttle.due("hot-set", NOW + timedelta(minutes=59))
    assert throttle.due("data-disk", NOW + timedelta(minutes=59))  # per check
    assert throttle.due("hot-set", NOW + timedelta(hours=1))
    assert throttle.due("edge-mode", NOW) and not throttle.due("edge-mode", NOW + timedelta(hours=23))
    assert throttle.due("edge-mode", NOW + timedelta(days=1))
    again = Throttle.load(json.loads(json.dumps(throttle.dump())))  # the host keeps it in its state file
    assert not again.due("hot-set", NOW + timedelta(hours=1, minutes=30))
    assert Throttle.load({"hot-set": "not a time"}).due("hot-set", NOW)  # unreadable: an extra line, never a lost one


def test_the_bridge_writes_the_line_for_each_alert_once_an_hour_and_ignores_other_records() -> None:
    clock = FakeClock(NOW)
    _, stream, logger = bridged(clock)
    logger.error("ALERT usage-write-failed", extra={"alert": {"count": 2, "note": "text is dropped"}})
    logger.error("ALERT usage-write-failed")
    logger.warning("an ordinary warning")
    logger.info("ALERT at info is below the bridge")  # the bridge listens at WARNING and above
    assert lines(stream) == [{"severity": "ERROR", "event": EVENT, "check": "usage-write-failed", "half": "api",
                              "count": 2}]  # fmt: skip
    clock.advance(timedelta(hours=1))
    logger.error("ALERT usage-write-failed")
    assert len(lines(stream)) == 2 and all(a2_matches(line) for line in stream.getvalue().splitlines())


def test_every_alert_line_in_the_code_names_a_check_the_bridge_accepts() -> None:
    """§9.11 "Other parts' alerts": each ``ALERT`` message of es/ reaches A2 through the bridge. Literal first words
    are checked from the source; the ones formatted from a constant, through the constants."""
    literal = re.compile(r'"ALERT ([^"%][^"]*)"')
    found = {}
    for path in (REPO_ROOT / "es").rglob("*.py"):
        if path.name == "ops_alert.py":
            continue
        for match in literal.finditer(path.read_text()):
            found[match.group(1)] = path.name
    assert len(found) >= 15, found  # the scan sees the code
    for message, where in found.items():
        assert check_of(f"ALERT {message}") is not None, (where, message)
    formatted = [STALL_EVENT, UNSUPPRESSED_EVENT, USAGE_WRITE_FAILED, CLIENT_IP_LOST, removal.OVERDUE_EVENT,
                 removal.DRIFT_EVENT, retention.NO_WINDOW_EVENT, retention.OVERDUE_EVENT,
                 metering.DRIFT_EVENT]  # fmt: skip
    for constant in formatted:
        assert check_of(f"ALERT {constant}: detail") == constant


def test_req_f1_08_a_client_ip_lost_line_raises_the_alert_through_a2s_path() -> None:
    """REQ-F1-08 (found later; M1.2a's id, discharged here): a non-global peer in production logs ``client-ip-lost``
    as an ALERT line; the api's bridge writes the ``ops.alert`` line A2 matches."""
    stream = io.StringIO()
    bridge = AlertBridge("api", stream, FakeClock(NOW))
    source = logging.getLogger("es.shell.client_ip")
    source.addHandler(bridge)
    try:
        scope = {"type": "http", "path": "/v1/search", "client": ("10.0.0.5", 50000), "headers": []}
        assert resolve_client(scope, mode="production", quiet_paths=frozenset({"/healthz"})) is None
    finally:
        source.removeHandler(bridge)
    (line,) = stream.getvalue().splitlines()
    assert a2_matches(line) and json.loads(line)["check"] == CLIENT_IP_LOST
    assert "10.0.0.5" not in line  # the event names no address


def test_the_window_count_forgets_events_older_than_its_window() -> None:
    clock = FakeClock(NOW)
    count = WindowCount(timedelta(hours=1), clock)
    assert [count.add() for _ in range(3)] == [1, 2, 3]
    clock.advance(timedelta(minutes=59))
    assert count.add() == 4  # still within the hour
    clock.advance(timedelta(minutes=2))
    assert count.add() == 2  # the first three left with their minute
    for _ in range(120):  # two hours of a flood, 1,000 a minute: the buckets stay bounded by the window
        for _ in range(1000):
            total = count.add()
        clock.advance(timedelta(minutes=1))
    assert len(count) <= 61 and 60_000 <= total <= 61_000


def test_d_m4b_4_5_more_than_10_signature_failures_in_an_hour_alert(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """§8.12: secret-scanning signature failures, more than 10 in an hour (D-M4b.4-5)."""
    clock = FakeClock(NOW)
    monkeypatch.setattr(secret_scanning, "_FAILURES_HOUR", WindowCount(timedelta(hours=1), clock))
    with caplog.at_level(logging.WARNING, logger="es.shell.secret_scanning"):
        for _ in range(10):
            secret_scanning._refused("bad signature")
        assert not [r for r in caplog.records if check_of(r.getMessage())]
        secret_scanning._refused("bad signature")
    (alert,) = [r for r in caplog.records if check_of(r.getMessage())]
    assert check_of(alert.getMessage()) == "secret-scanning-signature-failures"
    assert alert.__dict__["alert"] == {"count": 11}


def test_d_m4b_4_5_more_than_1000_failed_auth_refusals_in_an_hour_alert(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """§8.12: L2 failed-auth refusals, more than 1,000 in an hour, counted where they are refused."""
    from tests.support.api import NOW as API_NOW
    from tests.support.api import fixture_key
    from tests.unit.test_limits import DOC, EDGE, _auth, _ctx

    clock = FakeClock(API_NOW)
    monkeypatch.setattr(limits, "_FAILED_AUTH_HOUR", WindowCount(timedelta(hours=1), clock))
    layer = limits.PerIpLayer(EDGE.l1b, EDGE.l2, clock)

    refusals = 0
    with caplog.at_level(logging.ERROR, logger="es.shell.limits"):
        # Per address: 30 bad keys reach their 401, then the failed-auth block refuses until ip_rate's 100 (§9.6).
        for host in range(1, 21):
            for n in range(100):
                ctx = _ctx(f"81.2.69.{host}", DOC, headers=_auth(fixture_key(host * 1000 + n)))
                refusal = layer.admit(ctx)
                layer.finish(ctx, 429 if refusal is not None else 401)
                refusals += refusal is not None and refusal.limit == "failed_auth"
                if refusals == limits.FAILED_AUTH_ALERT:
                    assert not caplog.records  # 1,000 in the hour: no alert yet
            if refusals > limits.FAILED_AUTH_ALERT:
                break
    assert refusals > limits.FAILED_AUTH_ALERT
    alert = caplog.records[0]
    assert check_of(alert.getMessage()) == "failed-auth-refusals" and alert.__dict__["alert"] == {"count": 1001}
    # every refusal past 1,000 logs; the bridge throttles the lines
    assert len(caplog.records) == refusals - limits.FAILED_AUTH_ALERT


def test_the_bridge_installs_once_on_the_root_logger() -> None:
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        root.handlers[:] = [h for h in before if not isinstance(h, AlertBridge)]  # another test's process setup
        first = ops_alert.install_alert_bridge("worker")
        assert ops_alert.install_alert_bridge("worker") is first and first.half == "worker"
    finally:
        root.handlers[:] = before
