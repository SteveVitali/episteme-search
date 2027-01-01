"""The ``ops.alert`` line, the once-an-hour rule and the bridge every part's ``ALERT`` line goes through (Part 09 §9.11
"The ops check", policy A2; REQ-D1-27, REQ-C6-32; ADR-075). Also two found-later and handoff clauses: REQ-F1-08's
``client-ip-lost`` alert (owned by M1.2a) and D-M4b.4-5's leaked-key alerts (§8.12)."""

from __future__ import annotations

import io
import json
import logging
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from es_infra.alerts import LOG_FILTERS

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


_TERM = re.compile(r'(NOT )?jsonPayload\.(\w+)=(?:"([^"]*)"|\(("[^"]*"(?: OR "[^"]*")*)\))')


def filter_matches(log_filter: str, body: dict[str, object]) -> bool:
    """Cloud Logging's query, in the forms the program writes (``f="v"``, ``f=("a" OR "b")``, ``AND``, ``NOT``), read
    here on its own rather than through the module's grouping (M4c.7y)."""
    for term in log_filter.split(" AND "):
        match = _TERM.fullmatch(term)
        assert match, f"a form this reader does not know: {term!r}"
        negated, name, one, many = match.groups()
        values = [one] if one is not None else re.findall(r'"([^"]*)"', many)
        if (body.get(name) in values) == bool(negated):
            return False
    return True


def matching_policies(line: str, filters: dict[str, str] | None = None) -> list[str]:
    """The log-match policies whose filter matches a line the Ops Agent parses (``parse_json``)."""
    body = json.loads(line)
    assert isinstance(body, dict)
    filters = filters or {key: log_filter for key, (_, log_filter) in LOG_FILTERS.items()}
    return [key for key, log_filter in filters.items() if filter_matches(log_filter, body)]


def a2_matches(line: str) -> bool:
    """The line reaches the channel: exactly one log-match policy, A2 or A7 to A10, matches it (the name is A2's from
    when it was the only one; M4c.7y)."""
    return len(matching_policies(line)) == 1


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


def test_a_restarted_bridge_keeps_its_throttle_in_its_state_file(tmp_path: Path) -> None:
    """M4c.7y: the worker's bridge loads its throttle from its state file, so a crash loop writes at most one line per
    check an hour (ADR-096). Before M4c.7y every new bridge started empty and wrote again."""
    state = tmp_path / "ops-alert" / "worker.json"
    clock = FakeClock(NOW)

    def restart() -> tuple[io.StringIO, logging.Logger]:
        stream = io.StringIO()
        logger = logging.getLogger(f"tests.ops_alert.restart.{id(stream)}")
        logger.addHandler(AlertBridge("worker", stream, clock, state=state))
        logger.propagate = False
        return stream, logger

    stream, logger = restart()
    logger.error("ALERT jobs-failed: 3 job(s) failed or dead in an hour")
    assert len(lines(stream)) == 1 and state.exists()
    assert set(json.loads(state.read_text())) == {"jobs-failed"}  # ids and times only, never a detail (I-1)
    assert "failed or dead" not in state.read_text()
    clock.advance(timedelta(minutes=10))
    stream, logger = restart()
    logger.error("ALERT jobs-failed: 3 job(s) failed or dead in an hour")
    assert lines(stream) == []
    clock.advance(timedelta(minutes=51))
    stream, logger = restart()
    logger.error("ALERT jobs-failed: 3 job(s) failed or dead in an hour")
    assert [line["check"] for line in lines(stream)] == ["jobs-failed"]
    assert not list(state.parent.glob("*.partial"))  # written aside, then replaced


def test_an_unreadable_state_file_or_a_failing_save_still_lets_the_line_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "worker.json"
    state.write_text("{not json")
    stream = io.StringIO()
    bridge = AlertBridge("worker", stream, FakeClock(NOW), state=state)
    bridge.handleError = lambda record: pytest.fail("emit raised")  # type: ignore[method-assign]
    bridge.emit(logging.makeLogRecord({"msg": "ALERT hot-set: over", "levelno": logging.ERROR}))
    assert [line["check"] for line in lines(stream)] == ["hot-set"]

    def refused(*args: object, **kwargs: object) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(os, "replace", refused)  # the save's last step
    bridge.emit(logging.makeLogRecord({"msg": "ALERT data-disk: 71%", "levelno": logging.ERROR}))
    assert [line["check"] for line in lines(stream)] == ["hot-set", "data-disk"]
    assert "data-disk" not in state.read_text()  # the save failed, and was ignored


def test_a_breach_that_lasts_repeats_at_0_1_3_7_15_31_55_h_then_daily() -> None:
    throttle = Throttle({"edge-mode": timedelta(days=1)})
    written = [m for m in range(0, 104 * 60) if throttle.due("jobs-failed", NOW + timedelta(minutes=m))]
    assert [m / 60 for m in written] == [0, 1, 3, 7, 15, 31, 55, 79, 103]
    daily = [h for h in range(0, 97) if throttle.due("edge-mode", NOW + timedelta(hours=h))]
    assert daily == [0, 24, 48, 72, 96]  # edge-mode's own interval holds
    # A gap of 2 h and one minute without a call starts the breach over; 2 h exactly does not.
    gap = Throttle()
    assert [gap.due("hot-set", NOW + timedelta(minutes=m)) for m in (0, 60, 180)] == [True, True, True]
    assert not gap.due("hot-set", NOW + timedelta(hours=5))  # 3 + 2 h: still one breach, the next line at 7 h
    assert gap.due("hot-set", NOW + timedelta(hours=7, minutes=1))  # 2 h 1 min after the last call: a new breach
    assert not gap.due("hot-set", NOW + timedelta(hours=8))
    assert gap.due("hot-set", NOW + timedelta(hours=8, minutes=1))  # the new breach's second line, an hour on
    future = Throttle.load({"hot-set": {"last": "2027-06-01T00:00:00+00:00", "since": "2026-12-23T11:00:00+00:00",
                                        "seen": "2026-12-23T11:59:00+00:00"}})  # fmt: skip
    assert future.due("hot-set", NOW)  # a time later than now counts as due


def test_the_state_form_old_and_new_and_a_rollback_s_loader() -> None:
    old = Throttle.load({"hot-set": (NOW - timedelta(minutes=30)).isoformat()})  # the form before M4c.7y
    assert not old.due("hot-set", NOW) and old.due("hot-set", NOW + timedelta(minutes=30))
    throttle = Throttle()
    throttle.due("hot-set", NOW)
    throttle.due("hot-set", NOW + timedelta(hours=1))
    saved = json.loads(json.dumps(throttle.dump()))
    assert saved == {"hot-set": {"last": "2026-12-23T13:00:00+00:00", "since": "2026-12-23T12:00:00+00:00",
                                 "seen": "2026-12-23T13:00:00+00:00"}}  # fmt: skip
    again = Throttle.load(saved)
    assert not again.due("hot-set", NOW + timedelta(hours=2, minutes=59)) and again.due(
        "hot-set", NOW + timedelta(hours=3)
    )
    for value in saved.values():  # a release from before M4c.7y parses each entry so: every one is dropped
        with pytest.raises(ValueError, match="Invalid isoformat"):
            datetime.fromisoformat(str(value))


def test_the_bridge_saves_a_checks_seen_once_it_moved_a_minute(tmp_path: Path) -> None:
    """A breach that lasts keeps its ``seen`` current on disk, so a restart does not read a live breach as over (a gap
    of more than 2 h starts a new one); a call less than a minute after the last save writes nothing."""
    state = tmp_path / "worker.json"
    clock = FakeClock(NOW)
    bridge = AlertBridge("worker", io.StringIO(), clock, state=state)

    def seen() -> str:
        return str(json.loads(state.read_text())["jobs-failed"]["seen"])

    record = logging.makeLogRecord({"msg": "ALERT jobs-failed: 2", "levelno": logging.ERROR})
    bridge.emit(record)  # due: saved
    clock.advance(timedelta(seconds=30))
    bridge.emit(record)
    assert seen() == NOW.isoformat()  # moved 30 s: not saved
    clock.advance(timedelta(seconds=30))
    bridge.emit(record)
    assert seen() == (NOW + timedelta(minutes=1)).isoformat()  # moved a minute: saved
