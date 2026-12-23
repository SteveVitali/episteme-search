#!/usr/bin/env python3
"""The outside scan of the VM's public address (spec Part 09 §9.4; REQ-F1-05, REQ-D1-06; M4c.10 runs it, from a
machine outside Google Cloud, against the static address).

    python3 ops/outside_scan.py ADDRESS [--timeout 5]

exit 0 when every port answers as §9.4 says, 1 on any deviation, one line per check:

=========  ==============  =========================================================================================
tcp 443    ``open``        ``es-allow-web``; the proxy listens
tcp 80     ``refused``     ``es-allow-web`` admits it and nothing listens, so the kernel resets it (Q-68)
tcp 22     ``unanswered``  only IAP's range may reach SSH (``es-allow-iap-22``); the implied deny drops the rest
udp 443    ``unanswered``  never opened (no HTTP/3, Q-61): no reply and no ICMP
=========  ==============  =========================================================================================

Standard library only; the scan sends one SYN per TCP port and one datagram, nothing else.
"""

from __future__ import annotations

import argparse
import socket
import sys
from collections.abc import Callable, Mapping

__all__ = ["CHECKS", "EXPECTED", "probe_tcp", "probe_udp", "report", "scan"]

CHECKS = {"tcp 443": ("tcp", 443), "tcp 80": ("tcp", 80), "tcp 22": ("tcp", 22), "udp 443": ("udp", 443)}
EXPECTED = {"tcp 443": "open", "tcp 80": "refused", "tcp 22": "unanswered", "udp 443": "unanswered"}
QUIC_PROBE = b"\xc0\x00\x00\x00\x01" + b"\x00" * 1195  # the shape of a QUIC Initial (1,200 bytes), version 1


def probe_tcp(host: str, port: int, timeout: float) -> str:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return "open"
    except ConnectionRefusedError:
        return "refused"
    except TimeoutError:
        return "unanswered"
    except OSError as error:
        return f"unreachable ({error.strerror or type(error).__name__})"


def probe_udp(host: str, port: int, timeout: float) -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        try:
            sock.connect((host, port))
            sock.send(QUIC_PROBE)
            sock.recv(2048)
            return "answered"
        except ConnectionRefusedError:  # an ICMP port-unreachable came back: the port is not filtered
            return "refused"
        except TimeoutError:
            return "unanswered"
        except OSError as error:
            return f"unreachable ({error.strerror or type(error).__name__})"


def scan(
    targets: Mapping[str, tuple[str, int]],
    timeout: float = 5.0,
    probes: Mapping[str, Callable[[str, int, float], str]] | None = None,
) -> dict[str, str]:
    """Each check's answer; ``targets`` maps a check of ``CHECKS`` to the (address, port) it probes."""
    use = {"tcp": probe_tcp, "udp": probe_udp, **(probes or {})}
    return {name: use[CHECKS[name][0]](host, port, timeout) for name, (host, port) in targets.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("address", help="the VM's static address (es-ip)")
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds per check (default 5)")
    args = parser.parse_args(argv)
    lines, ok = report(scan({name: (args.address, port) for name, (_, port) in CHECKS.items()}, args.timeout))
    print("\n".join(lines))
    return 0 if ok else 1


def report(found: Mapping[str, str]) -> tuple[list[str], bool]:
    """One line per check and the verdict: every check of ``CHECKS`` present and answering as ``EXPECTED``."""
    lines = []
    for name, answer in found.items():
        verdict = "as expected" if answer == EXPECTED[name] else f"expected {EXPECTED[name]}"
        lines.append(f"outside-scan: {name}: {answer} ({verdict})")
    good = sum(found.get(name) == want for name, want in EXPECTED.items())
    lines.append(f"outside-scan: {good} of {len(EXPECTED)} as §9.4 says")
    return lines, good == len(EXPECTED)


if __name__ == "__main__":
    sys.exit(main())
