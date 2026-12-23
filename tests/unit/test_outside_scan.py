"""The outside-scan script against a loopback fixture (spec Part 09 §9.4; REQ-F1-05's offline part, REQ-D1-06 through
it; the run against the VM is M4c.10's).

The fixture stands in for each port's answer with a real socket on 127.0.0.1: a listener (open), a closed port
(refused: the kernel resets), a UDP socket that never replies (unanswered) and a listener whose full backlog drops
SYNs (unanswered TCP: Linux drops a SYN to a full accept queue; macOS answers it, so that one case runs where the
kernel drops, as on CI's runner, and the classification is held on a stub elsewhere). Each seeded deviation, one port
answering otherwise, fails the report. The firewall rules themselves are M4c.1's IaC test
(``tests/unit/test_infra_firewall.py``), cited, not repeated.
"""

from __future__ import annotations

import socket
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from tests.support.loader import load_script

scan_module = load_script("ops/outside_scan.py")
scan, report, EXPECTED = scan_module.scan, scan_module.report, scan_module.EXPECTED
LOOP = "127.0.0.1"
TIMEOUT = 0.6


@dataclass
class Ports:
    open_tcp: int
    closed_tcp: int
    silent_udp: int
    echo_udp: int
    closed_udp: int
    blackhole_tcp: int | None  # None where the kernel answers a full backlog


def _free(kind: int) -> int:
    with socket.socket(socket.AF_INET, kind) as probe:
        probe.bind((LOOP, 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def ports() -> Iterator[Ports]:
    sockets: list[socket.socket] = []

    def keep(sock: socket.socket) -> socket.socket:
        sockets.append(sock)
        return sock

    listener = keep(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    listener.bind((LOOP, 0))
    listener.listen(8)
    silent = keep(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    silent.bind((LOOP, 0))
    echo = keep(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    echo.bind((LOOP, 0))
    echo.settimeout(5)

    def answer() -> None:
        try:
            data, peer = echo.recvfrom(4096)
            echo.sendto(data[:16], peer)
        except OSError:
            pass

    threading.Thread(target=answer, daemon=True).start()
    full = keep(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    full.bind((LOOP, 0))
    full.listen(0)
    for _ in range(4):  # fill the accept queue (Linux takes backlog + 1, then drops each SYN)
        filler = keep(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        filler.setblocking(False)
        filler.connect_ex(full.getsockname())
    blackhole: int | None = int(full.getsockname()[1])
    if scan_module.probe_tcp(LOOP, blackhole, TIMEOUT) != "unanswered":
        # Linux drops a SYN to a full accept queue, so there (CI's runners, the VM) the real case must hold; only a
        # kernel that answers it (macOS) falls back to the stub
        assert sys.platform != "linux", "a full backlog answered on Linux: probe_tcp misreads silence"
        blackhole = None
    try:
        yield Ports(int(listener.getsockname()[1]), _free(socket.SOCK_STREAM), int(silent.getsockname()[1]),
                    int(echo.getsockname()[1]), _free(socket.SOCK_DGRAM), blackhole)  # fmt: skip
    finally:
        for sock in sockets:
            sock.close()


def targets(p: Ports, **over: int) -> dict[str, tuple[str, int]]:
    ports = {"tcp 443": p.open_tcp, "tcp 80": p.closed_tcp, "tcp 22": p.blackhole_tcp, "udp 443": p.silent_udp}
    ports.update({k.replace("_", " "): v for k, v in over.items()})
    return {name: (LOOP, port) for name, port in ports.items() if port is not None}


def stub_unanswered(host: str, port: int, timeout: float) -> str:
    return "unanswered"


def test_the_loopback_fixture_reads_as_section_9_4s_answers(ports: Ports) -> None:
    found = scan(targets(ports), TIMEOUT)
    if ports.blackhole_tcp is None:  # this kernel answers a full backlog: the one case on a stub
        found["tcp 22"] = scan({"tcp 22": (LOOP, ports.closed_tcp)}, TIMEOUT, {"tcp": stub_unanswered})["tcp 22"]
    assert found == EXPECTED
    lines, ok = report(found)
    assert ok and lines[-1] == "outside-scan: 4 of 4 as §9.4 says"


@pytest.mark.parametrize(
    ("check", "attr", "answer"),
    [
        ("tcp 443", "closed_tcp", "refused"),  # the proxy is down or not published
        ("tcp 80", "open_tcp", "open"),  # something listens on 80 (no redirect, Q-68)
        ("tcp 22", "open_tcp", "open"),  # SSH reachable from anywhere
        ("tcp 22", "closed_tcp", "refused"),  # 22 answered with a reset: the deny rule is missing
        ("udp 443", "echo_udp", "answered"),  # HTTP/3 or anything on udp 443
        ("udp 443", "closed_udp", "refused"),  # an ICMP unreachable: udp 443 not dropped by the firewall
    ],
)
def test_each_seeded_deviation_fails_the_report(ports: Ports, check: str, attr: str, answer: str) -> None:
    found = scan({check: (LOOP, getattr(ports, attr))}, TIMEOUT)
    assert found == {check: answer}
    expected = dict(EXPECTED)
    expected.update(found)
    lines, ok = report(expected)
    assert not ok and any(line.startswith(f"outside-scan: {check}: {answer} (expected") for line in lines)


def test_a_missing_check_is_a_deviation() -> None:
    partial = {k: v for k, v in EXPECTED.items() if k != "udp 443"}
    assert report(partial)[1] is False


def test_the_command_line_scans_the_four_ports_of_one_address(monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    seen: list[tuple[str, int]] = []

    def fake(host: str, port: int, timeout: float) -> str:
        seen.append((host, port))
        return {443: "open", 80: "refused", 22: "unanswered"}[port]

    monkeypatch.setattr(scan_module, "probe_tcp", fake)
    monkeypatch.setattr(scan_module, "probe_udp", lambda h, p, t: "unanswered")
    assert scan_module.main(["192.0.2.10", "--timeout", "1"]) == 0
    assert seen == [("192.0.2.10", 443), ("192.0.2.10", 80), ("192.0.2.10", 22)]
    assert "4 of 4" in capsys.readouterr().out
