"""The host half of the ops check on fixtures and the fake clock (Part 09 §9.11's table, its "host" rows; §9.2 the
control file's fetch; REQ-D1-27, REQ-C1-29 (the 70% data-disk alert), REQ-C6-32 (the edge rows); ADR-075).

One breach and one non-breach case per row, the once-an-hour rule across runs (the state file), ``edge-mode``'s
daily repeat, a source that cannot be read, and the edge-status interface M4c.4a's ``es-edge`` writes."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from es_host import ops_check
from es_host.edge_status import EdgeStatusError, parse_edge_status
from es_host.ops_check import GIB, HostCheck, certificate_end, fivexx_rate, issuer_folder

from es.clock import FakeClock
from tests.unit.test_ops_alert import a2_matches

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def control(at: datetime, ratio: float = 0.4) -> bytes:
    return json.dumps({"month": at.strftime("%Y-%m"), "ratio": ratio, "written_at": at.isoformat()}).encode()


def edge(at: datetime, **over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "written_at": at.isoformat(), "mode": "open", "mode_since": (at - timedelta(days=3)).isoformat(),
        "month": at.strftime("%Y-%m"), "month_bytes": 3 * GIB, "counters": {"d_syn": 10, "d_conn": 5, "d_total": 1},
        "conntrack": {"count": 1000, "max": 262144}, "blocks": [], "top_sources": [], "shut_by": None,
        "ceiling_bytes": 60 * GIB,
    }  # fmt: skip
    if over.get("mode") == "shut":
        body["shut_by"] = "manual"
    body.update(over)
    return body


@dataclass
class Fake:
    """A healthy VM; each test breaks one thing."""

    clock: FakeClock
    used: dict[str, float] = field(default_factory=lambda: {"/srv": 0.40, "/": 0.30})
    taken: list[timedelta] = field(default_factory=lambda: [timedelta(hours=1), timedelta(days=5)])
    detached: list[timedelta] = field(default_factory=list)
    userstate: timedelta | None = timedelta(minutes=50)
    control: bytes | Exception | None = None
    lines: list[str] = field(default_factory=list)
    health: dict[str, Any] | None = field(default_factory=lambda: {"status": "ok", "worker_heartbeat_age_s": 30})
    cert_days: float | None = 60
    status: dict[str, Any] | None = None

    def disk_used(self, path: str) -> float:
        return self.used[path]

    def snapshots(self) -> list[datetime]:
        return [self.clock.now() - age for age in self.taken]

    def detached_disks(self) -> list[datetime]:
        return [self.clock.now() - age for age in self.detached]

    def newest_userstate(self) -> datetime | None:
        return None if self.userstate is None else self.clock.now() - self.userstate

    def fetch_control(self) -> bytes:
        if isinstance(self.control, Exception):
            raise self.control
        return self.control if self.control is not None else control(self.clock.now())

    def request_lines(self, minutes: int) -> list[str]:
        assert minutes == 10
        return self.lines

    def healthz(self) -> dict[str, Any] | None:
        return self.health

    def cert_not_after(self) -> datetime | None:
        return None if self.cert_days is None else self.clock.now() + timedelta(days=self.cert_days)

    def edge_status(self) -> bytes:
        if self.status is None:
            return json.dumps(edge(self.clock.now())).encode()
        return json.dumps(self.status).encode()


class Host:
    def __init__(self, tmp_path: Path) -> None:
        self.clock = FakeClock(NOW)
        self.fake = Fake(self.clock)
        self.control = tmp_path / "control" / "gcp-budget.json"
        self.state: dict[str, Any] = {}
        self.printed: list[str] = []
        self.readings: dict[str, Any] = {}

    def run(self) -> set[str]:
        check = HostCheck(self.fake, self.clock, json.loads(json.dumps(self.state)), self.control)  # a fresh process
        found = check.run(self.printed.append)
        self.state, self.readings = check.state, check.readings
        return {b.check for b in found}


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def test_a_healthy_vm_breaches_nothing_and_writes_its_readings(host: Host) -> None:
    assert host.run() == set() and host.printed == []
    assert host.control.read_bytes() == control(NOW)  # the fetch wrote the file the containers mount
    assert host.readings["data_disk_used"] == 0.40 and host.readings["egress_month_bytes"] == 3 * GIB
    assert {"cert_days_left", "gcp_ratio", "worker_heartbeat_age_s", "floods_30d", "cpu_load_15m"} <= set(host.readings)


@pytest.mark.parametrize(
    ("path", "used", "check"),
    [("/srv", 0.70, "data-disk"), ("/srv", 0.6999, None), ("/", 0.80, "boot-disk"), ("/", 0.79, None)],
)
def test_the_data_disk_alerts_at_70_percent_and_the_boot_disk_at_80(
    host: Host, path: str, used: float, check: str | None
) -> None:
    """REQ-C1-29: the 70% data-disk alert."""
    host.fake.used[path] = used
    assert host.run() == ({check} if check else set())
    if check:
        assert a2_matches(host.printed[0]) and json.loads(host.printed[0])["half"] == "host"


def test_snapshot_rows(host: Host) -> None:
    host.fake.taken = [timedelta(hours=6, minutes=1)]
    assert host.run() == {"snapshot-age"}
    host.fake.taken = [timedelta(hours=5, minutes=59), timedelta(days=13, minutes=1)]
    assert host.run() == {"snapshot-old"}
    host.fake.taken = []
    assert host.run() == {"snapshot-age"}  # no snapshot at all
    host.fake.taken, host.fake.detached = [timedelta(hours=1)], [timedelta(days=12, hours=23)]
    assert host.run() == set()
    host.fake.detached = [timedelta(days=13, minutes=1)]
    assert host.run() == {"disk-detached"}


def test_the_user_state_copy_alerts_after_two_hours(host: Host) -> None:
    host.fake.userstate = timedelta(hours=2)
    assert host.run() == set()
    host.fake.userstate = timedelta(hours=2, minutes=1)
    assert host.run() == {"userstate-age"}
    host.fake.userstate = None
    assert host.run() == {"userstate-age"}


def test_the_control_file_is_fetched_every_5_minutes_and_alerts_missing_old_or_failing_for_an_hour(host: Host) -> None:
    host.fake.control = OSError("unreachable")
    assert host.run() == {"control-file"}  # missing: never fetched
    host.fake.control = control(NOW - timedelta(hours=22))
    host.clock.advance(timedelta(minutes=1))
    assert host.run() == set()  # a missing file is fetched at once; this one was written 22 h ago
    host.fake.control = control(NOW - timedelta(hours=21), ratio=0.5)
    host.clock.advance(timedelta(minutes=4))
    host.run()
    assert json.loads(host.control.read_bytes())["ratio"] == 0.4  # present: the next fetch is due at 5 minutes
    host.control.unlink()  # a reboot empties /run; the state file still holds the last try
    host.clock.advance(timedelta(minutes=1))
    assert host.run() == set() and json.loads(host.control.read_bytes())["ratio"] == 0.5  # no false page
    host.fake.control = control(NOW - timedelta(hours=22))
    host.clock.advance(timedelta(minutes=5))
    assert host.run() == set() and json.loads(host.control.read_bytes())["ratio"] == 0.4
    host.fake.control = OSError("unreachable")
    host.clock.advance(timedelta(minutes=5))
    assert host.run() == set()  # the fetch fails, for less than an hour; the last good file stays
    for _ in range(11):
        host.clock.advance(timedelta(minutes=5))
        assert host.run() == set(), host.clock.now()
    host.clock.advance(timedelta(minutes=5))
    assert host.run() == {"control-file"}  # an hour of failed fetches, the file 23 h 10 min old
    assert json.loads(host.printed[-1])["fetch_failing"] is True
    # The breach's third line: it began at the first run (76 min between its calls keeps one breach), so the wait
    # after its second line is that line's age in the breach plus an hour, 136 min (M4c.7y's doubling, ADR-096).
    host.clock.advance(timedelta(minutes=136))
    host.run()
    assert "hours" in json.loads(host.printed[-1])  # 25 h 26 min after it was written: old
    host.fake.control = b'{"month": "garbage"}'
    host.clock.advance(timedelta(minutes=5))
    assert host.run() == {"control-file"}  # a malformed object is a failed fetch and never replaces the file
    assert json.loads(host.control.read_bytes())["ratio"] == 0.4


def line(status: int, route: str = "/v1/search", **extra: Any) -> str:
    return json.dumps({"status": status, "route": route, **extra})


def test_the_5xx_rate_weights_sampled_lines_and_needs_20_requests() -> None:
    assert fivexx_rate([line(200, sample_rate=0.1), line(500), line(200, "/healthz"), "not json"]) == (11.0, 1.0)


@pytest.mark.parametrize(
    ("lines", "breached"),
    [
        ([line(200)] * 48 + [line(503)] * 2, True),  # 4%
        ([line(200)] * 98 + [line(500)] * 2, False),  # exactly 2%
        ([line(200)] * 97 + [line(500)] * 3, True),
        ([line(200)] * 10 + [line(500)] * 9, False),  # 19 requests
        ([line(200, sample_rate=0.1)] * 2 + [line(500)], True),  # 21 weighted requests, 1 error: 4.8%
        ([line(500, "/healthz")] * 30, False),  # outside /v1
    ],
)
def test_the_v1_5xx_row(host: Host, lines: list[str], breached: bool) -> None:
    host.fake.lines = lines
    assert ("v1-5xx" in host.run()) == breached


def test_gate_closed_after_5_minutes_and_a_stale_worker_after_3(host: Host) -> None:
    host.fake.health = None
    assert host.run() == set()
    host.clock.advance(timedelta(minutes=5))
    assert host.run() == set()
    host.clock.advance(timedelta(seconds=1))
    assert host.run() == {"gate-closed"}
    host.fake.health = {"status": "ok", "worker_heartbeat_age_s": 180}
    assert host.run() == set()  # open again: the clock restarts
    host.fake.health = {"status": "ok", "worker_heartbeat_age_s": 181}
    assert host.run() == {"worker-heartbeat"}


def test_the_certificate_alerts_under_10_days(host: Host) -> None:
    host.fake.cert_days = 10
    assert host.run() == set()
    host.fake.cert_days = 9.9
    assert host.run() == {"cert-days-left"}
    host.fake.cert_days = None
    assert host.run() == {"cert-days-left"}


@pytest.mark.parametrize(("gib", "check"), [(29.9, None), (30, "egress-half"), (59.9, "egress-half")])
def test_egress_half(host: Host, gib: float, check: str | None) -> None:
    host.fake.status = edge(NOW, month_bytes=int(gib * GIB))
    assert host.run() == ({check} if check else set())


def test_egress_half_once_a_month_with_its_sources_and_shut_while_the_ceiling_holds(host: Host) -> None:
    """§9.7 (ADR-076): the half alert comes once a month and names the sources; the shut alert reads the mode es-edge
    set at its ceiling (60 GiB, or a raised one), not a fixed 60."""
    top = [{"address": f"203.0.113.{i}", "reply_bytes": 10**9 - i} for i in range(1, 13)]
    host.fake.status = edge(NOW, month_bytes=31 * GIB, top_sources=top)
    assert host.run() == {"egress-half"}
    line = json.loads(host.printed[-1])
    assert [line[f"src{i}"] for i in range(1, 11)] == [f"203.0.113.{i}" for i in range(1, 11)] and "src11" not in line
    host.clock.advance(timedelta(hours=2))
    host.fake.status = edge(host.clock.now(), month_bytes=40 * GIB, top_sources=top)
    assert host.run() == set()  # this month's half was raised
    host.fake.status = edge(host.clock.now(), month_bytes=65 * GIB, ceiling_bytes=80 * GIB)
    assert host.run() == set()  # open under a raised ceiling: no shut alert at 65 GiB
    shut = {"mode": "shut", "mode_since": host.clock.now().isoformat()}
    host.fake.status = edge(host.clock.now(), month_bytes=80 * GIB, ceiling_bytes=80 * GIB, shut_by="ceiling", **shut)
    assert host.run() == {"egress-shut"} and json.loads(host.printed[-1])["ceiling_gib"] == 80
    host.fake.status = edge(host.clock.now(), month_bytes=20 * GIB, **shut)  # a manual shut is edge-mode's
    assert host.run() == set()


def test_egress_reads_only_the_current_months_counter(host: Host) -> None:
    host.fake.status = edge(NOW, month_bytes=61 * GIB, month="2026-11")  # es-edge has not turned the month yet
    assert host.run() == set()


def test_a_flood_is_a_rise_over_10000_drops_in_5_minutes_or_conntrack_over_80_percent(host: Host) -> None:
    def counters(total: int) -> dict[str, int]:
        return {"d_syn": total - 2, "d_conn": 1, "d_total": 1}

    host.fake.status = edge(NOW, counters=counters(1000))
    assert host.run() == set()
    host.clock.advance(timedelta(minutes=2))
    host.fake.status = edge(host.clock.now(), counters=counters(11000))
    assert host.run() == set()  # a rise of exactly 10,000
    host.clock.advance(timedelta(minutes=2))
    host.fake.status = edge(host.clock.now(), counters=counters(11001))
    assert host.run() == {"edge-flood"}
    assert host.readings["floods_30d"] == 1
    host.clock.advance(timedelta(minutes=6))
    host.fake.status = edge(host.clock.now(), counters=counters(11500))
    assert host.run() == set()  # the 5-minute window moved on
    host.fake.status = edge(host.clock.now(), counters=counters(5), conntrack={"count": 209716, "max": 262144})
    assert host.run() == {"edge-flood"}  # a reload reset the counters: no negative rise; conntrack at 80.0%+
    assert host.readings["floods_30d"] == 1  # within the hour: one episode


def test_edge_mode_shut_for_a_day_then_daily_and_old_blocks(host: Host) -> None:
    host.fake.status = edge(NOW, mode="shut", mode_since=(NOW - timedelta(hours=23)).isoformat())
    assert host.run() == set()
    host.clock.advance(timedelta(hours=1, minutes=1))
    host.fake.status = edge(host.clock.now(), mode="shut", mode_since=(NOW - timedelta(hours=23)).isoformat())
    assert host.run() == {"edge-mode"} and len(host.printed) == 1
    for hours in (1, 22):
        host.clock.advance(timedelta(hours=hours))
        host.fake.status = edge(host.clock.now(), mode="shut", mode_since=(NOW - timedelta(hours=23)).isoformat())
        assert host.run() == {"edge-mode"}
    assert len(host.printed) == 1  # breached every run, written once a day
    host.clock.advance(timedelta(hours=1))
    host.fake.status = edge(host.clock.now(), mode="shut", mode_since=(NOW - timedelta(hours=23)).isoformat())
    host.run()
    assert len(host.printed) == 2
    block = {"cidr": "198.51.100.0/24", "since": (host.clock.now() - timedelta(days=30, minutes=1)).isoformat(),
             "until": host.clock.now().isoformat()}  # fmt: skip
    host.fake.status = edge(host.clock.now(), blocks=[block])
    assert host.run() == {"block-old"}
    block["since"] = (host.clock.now() - timedelta(days=29)).isoformat()
    host.fake.status = edge(host.clock.now(), blocks=[block])
    assert host.run() == set()


def test_a_breach_writes_once_an_hour_across_runs(host: Host) -> None:
    host.fake.used["/srv"] = 0.75
    for _ in range(60):
        assert host.run() == {"data-disk"}
        host.clock.advance(timedelta(minutes=1))
    assert len(host.printed) == 1  # 60 runs in the hour, one line
    assert host.run() == {"data-disk"} and len(host.printed) == 2


def test_an_unreadable_source_is_a_breach_never_a_silent_pass(host: Host) -> None:
    host.fake.status = edge(NOW - timedelta(minutes=3))  # es-edge stopped writing
    assert host.run() == {"edge-unreadable"}
    host.fake.status = {"mode": "open"}
    assert host.run() == {"edge-unreadable"}
    host.fake.status = None

    def broken(path: str) -> float:
        raise OSError(path)

    host.fake.disk_used = broken  # type: ignore[method-assign]
    assert host.run() == {"disks-unreadable"}
    assert json.loads(host.printed[-1])["error"] is True


def test_the_edge_status_interface() -> None:
    status = parse_edge_status(json.dumps(edge(NOW, counters={"d_syn": 3, "d_conn": 4, "d_total": 5})))
    assert (status.mode, status.drops, status.month_bytes, status.conntrack_max) == ("open", 12, 3 * GIB, 262144)
    for broken in ({**edge(NOW), "mode": "half"}, {**edge(NOW), "month_bytes": -1}, {**edge(NOW), "written_at": "x"},
                   {k: v for k, v in edge(NOW).items() if k != "blocks"}, [1, 2]):  # fmt: skip
        with pytest.raises(EdgeStatusError):
            parse_edge_status(json.dumps(broken))


# ---- cert-days-left reads the active issuer's certificate only (D-M4c.10-5; ADR-087) -------------------------------

PRODUCTION_DIR = "https://acme-v02.api.letsencrypt.org/directory"
STAGING_DIR = "https://acme-staging-v02.api.letsencrypt.org/directory"
HOST = "search.example.test"


def test_the_issuer_folder_is_caddys_name_for_both_live_directories() -> None:
    """certmagic v0.25.6 (Caddy 2.11.9's): ``Safe(issuerKey(CA))``; the two names of M4c.10's ``cert-store.txt``."""
    assert issuer_folder(PRODUCTION_DIR) == "acme-v02.api.letsencrypt.org-directory"
    assert issuer_folder(STAGING_DIR) == "acme-staging-v02.api.letsencrypt.org-directory"
    assert issuer_folder("https://ca.example.test:8443/acme/Dir/") == "ca.example.test-8443-acme-dir"  # port, case
    assert issuer_folder("https://user@ca.example.test") == "ca.example.test"  # no path, no user information


def _store(tmp_path: Path, ends: dict[str, datetime]) -> tuple[Path, dict[Path, datetime]]:
    store = tmp_path / "certificates"
    by_file = {}
    for directory, end in ends.items():
        cert = store / issuer_folder(directory) / HOST / f"{HOST}.crt"
        cert.parent.mkdir(parents=True)
        cert.write_text("-----BEGIN CERTIFICATE-----\n")
        by_file[cert] = end
    return store, by_file


@pytest.mark.parametrize(
    ("env", "present", "expected"),
    [
        pytest.param(f"ES_ACME_DIR={PRODUCTION_DIR}\n", ("production", "staging"), "production",
                     id="production expected: the stale staging certificate is ignored"),
        pytest.param(f"ES_ACME_DIR={STAGING_DIR}\n", ("production", "staging"), "staging", id="the reverse"),
        pytest.param(f"ES_ACME_DIR={PRODUCTION_DIR}\n", ("staging",), None,
                     id="production expected with only a staging certificate: missing"),
        pytest.param("ES_ACME_DIR=\n", ("production", "staging"), "staging", id="empty means staging"),
        pytest.param(None, ("production", "staging"), "staging", id="unset means staging"),
    ],
)  # fmt: skip
def test_the_certificate_end_is_the_active_issuers_never_another_issuers(
    tmp_path: Path, env: str | None, present: tuple[str, ...], expected: str | None
) -> None:
    ends = {"production": NOW + timedelta(days=88), "staging": NOW + timedelta(days=62)}  # staging ends sooner
    store, by_file = _store(tmp_path, {PRODUCTION_DIR if n == "production" else STAGING_DIR: ends[n] for n in present})
    host_env = tmp_path / "host.env"
    if env is not None:
        host_env.write_text(env)
    read: list[Path] = []

    def end_of(cert: Path) -> datetime:
        read.append(cert)
        return by_file[cert]

    assert certificate_end(store, HOST, end_of, host_env) == (None if expected is None else ends[expected])
    assert len(read) == (0 if expected is None else 1)  # one file, the active issuer's; no other is opened


def test_the_vms_source_reads_the_active_issuers_file_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``VmSources.cert_not_after`` is ``certificate_end`` on ``CERT_STORE``, ``HOST_ENV`` and openssl's notAfter."""
    store, by_file = _store(tmp_path, {PRODUCTION_DIR: NOW + timedelta(days=88), STAGING_DIR: NOW + timedelta(days=62)})
    host_env = tmp_path / "host.env"
    host_env.write_text(f"ES_ACME_DIR={PRODUCTION_DIR}\n")
    monkeypatch.setattr(ops_check, "CERT_STORE", store)
    monkeypatch.setattr(ops_check, "HOST_ENV", host_env)
    monkeypatch.setattr(ops_check, "_openssl_end", by_file.__getitem__)
    sources = object.__new__(ops_check.VmSources)
    sources.public_host = HOST
    assert sources.cert_not_after() == NOW + timedelta(days=88)
