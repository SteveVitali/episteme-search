"""The edge alerts end to end (spec Part 09 §9.11's edge rows, §9.7; REQ-F1-22, REQ-C6-32's edge alerts; D-M4c.3b-3):
from ``es-edge``'s own state through the host half of the ops check (M4c.3b) to an ``ops.alert`` line that policy A2
matches. One fixture per alert; A6 (``time_until_ssl_cert_expires`` < 10 days) is ``tests/unit/test_infra_alerts.py``'s
Pulumi mock test, and the certificate row below reads the proxy's store at the path the Compose file mounts.

``es-edge`` runs on the recording host of ``tests/unit/test_es_edge.py`` and writes the real status file; the ops check
reads that file (``Fake.edge_status``) with the other rows healthy.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from es_host import ops_check
from es_host.edge import GIB
from es_host.ops_check import HostCheck, VmSources

from es.clock import FakeClock
from tests.unit.test_es_edge import FakeHost, Rig, conntrack_line
from tests.unit.test_host_ops_check import NOW, Fake
from tests.unit.test_ops_alert import a2_matches


class Chain:
    """``es-edge`` and the ops check on one clock: ``tick`` is the 15-second timer, ``check`` the 60-second one."""

    def __init__(self, root: Path) -> None:
        self.rig = Rig(FakeHost(), FakeClock(NOW), root)
        self.rig.edge().reload()
        self.fake = Fake(self.rig.clock)
        self.fake.edge_status = (root / "status.json").read_bytes  # type: ignore[method-assign]
        self.state: dict[str, Any] = {}
        self.lines: list[dict[str, Any]] = []
        self.control = root / "control.json"

    def check(self) -> set[str]:
        run = HostCheck(self.fake, self.rig.clock, json.loads(json.dumps(self.state)), self.control)
        printed: list[str] = []
        found = run.run(printed.append)
        self.state = run.state
        assert all(a2_matches(line) for line in printed)  # each line reaches the channel through A2
        self.lines += [json.loads(line) for line in printed]
        return {b.check for b in found}

    def run_for(self, minutes: int, web_tx: int | None = None) -> None:
        for _ in range(minutes * 4):
            self.rig.tick(self.rig.host.web_tx if web_tx is None else web_tx)

    def written(self, check: str) -> list[dict[str, Any]]:
        return [line for line in self.lines if line["check"] == check]


@pytest.fixture
def chain(tmp_path: Path) -> Chain:
    return Chain(tmp_path)


def test_a_quiet_edge_raises_nothing(chain: Chain) -> None:
    chain.run_for(5, web_tx=2 * GIB)
    assert chain.check() == set() and chain.lines == []


def test_egress_half_once_a_month_naming_the_top_sources(chain: Chain) -> None:
    chain.rig.host.conntrack = "\n".join(conntrack_line(f"198.51.100.{i}", i * 10**6) for i in range(1, 15))
    chain.run_for(1, web_tx=30 * GIB)
    assert chain.check() == {"egress-half"}
    (line,) = chain.written("egress-half")
    assert line["half"] == "host" and line["gib"] == 30.0
    assert [line[f"src{i}"] for i in range(1, 11)] == [f"198.51.100.{i}" for i in range(14, 4, -1)]
    for _ in range(3):  # hours later, still past 30 GiB: no second line this month
        chain.rig.clock.advance(timedelta(hours=1))
        chain.run_for(1, web_tx=40 * GIB)
        chain.check()
    assert len(chain.written("egress-half")) == 1


def test_egress_shut_when_the_ceiling_shuts_the_port(chain: Chain) -> None:
    chain.run_for(1, web_tx=60 * GIB)
    assert chain.rig.status()["mode"] == "shut"
    assert chain.check() == {"egress-shut"}
    assert chain.written("egress-shut")[0]["ceiling_gib"] == 60.0


def test_edge_flood_from_the_drop_counters_and_from_conntrack(chain: Chain) -> None:
    chain.run_for(1)
    assert chain.check() == set()
    chain.rig.host.drops["d_syn"] += 9_000
    chain.rig.host.drops["d_conn"] += 1_001
    chain.run_for(2)
    assert chain.check() == {"edge-flood"} and chain.written("edge-flood")[0]["drops_5m"] == 10_001
    chain.rig.clock.advance(timedelta(minutes=10))
    chain.run_for(1)
    assert chain.check() == set()
    chain.rig.host.read = lambda path: "110000\n" if path.name == "nf_conntrack_count" else "131072\n"  # type: ignore[method-assign]
    chain.run_for(1)
    assert chain.check() == {"edge-flood"}  # 83.9% of the table


def test_edge_mode_after_a_day_shut_then_daily(chain: Chain) -> None:
    chain.rig.edge().shut("SYN flood")
    chain.run_for(1)
    assert chain.check() == set()
    chain.rig.clock.advance(timedelta(hours=24))
    chain.run_for(1)
    assert chain.check() == {"edge-mode"}
    chain.rig.clock.advance(timedelta(hours=2))
    chain.run_for(1)
    chain.check()
    assert len(chain.written("edge-mode")) == 1  # then daily
    chain.rig.edge().resume("over")
    chain.run_for(1)
    assert chain.check() == set()


def test_a_host_block_never_outlives_30_days_so_block_old_stays_quiet(chain: Chain) -> None:
    """``block-old`` watches for an entry older than 30 days. ``es-edge`` caps a block at 30 days, so its own entries
    expire first; the GCP rule's half is D-M4c.3b-1's."""
    chain.rig.edge().block("198.51.100.0/24", "flood", "60d")
    chain.rig.clock.advance(timedelta(days=30) - timedelta(minutes=5))
    chain.run_for(1)
    assert chain.check() == set() and chain.rig.status()["blocks"]
    chain.rig.clock.advance(timedelta(minutes=5))
    chain.run_for(1)
    assert chain.check() == set() and chain.rig.status()["blocks"] == []


def test_a_stopped_tick_is_edge_unreadable(chain: Chain) -> None:
    chain.run_for(1)
    chain.rig.clock.advance(timedelta(minutes=3))  # es-edge.timer did not run (es-edge.service failed)
    assert chain.check() == {"edge-unreadable"}


def test_cert_days_left_reads_the_certificate_where_the_proxy_keeps_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-M4c.3b-3: compose.prod.yaml mounts ``/var/lib/es/caddy`` at the proxy's ``/data``; Caddy keeps its
    certificates under ``/data/caddy/certificates/<issuer>/<host>/<host>.crt`` (the official image's XDG_DATA_HOME),
    which ``tests/images/test_edge_compose.py`` reads in a running proxy. A 5-day certificate there is read as such."""
    assert Path("/var/lib/es/caddy/caddy/certificates") == ops_check.CERT_STORE
    host = "search.example.test"
    store = tmp_path / "caddy" / "certificates"
    issuer = store / "acme-v02.api.letsencrypt.org-directory" / host
    issuer.mkdir(parents=True)
    subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "5", "-subj",
                    f"/CN={host}", "-keyout", str(issuer / f"{host}.key"), "-out", str(issuer / f"{host}.crt")],
                   capture_output=True, check=True)  # fmt: skip
    monkeypatch.setattr(ops_check, "CERT_STORE", store)
    host_env = tmp_path / "host.env"  # the VM's: the store is read in the folder of the CA ES_ACME_DIR names (ADR-087)
    host_env.write_text("ES_ACME_DIR=https://acme-v02.api.letsencrypt.org/directory\n")
    monkeypatch.setattr(ops_check, "HOST_ENV", host_env)
    sources = object.__new__(VmSources)  # only the store reader; no metadata call
    sources.public_host = host
    end = sources.cert_not_after()
    issued = datetime.fromtimestamp((issuer / f"{host}.crt").stat().st_mtime, UTC)  # openssl reads the wall clock
    assert end is not None and timedelta(days=4) < end - issued < timedelta(days=6)
    fake = Fake(FakeClock(NOW))
    fake.cert_not_after = lambda: NOW + (end - issued)  # type: ignore[method-assign]
    printed: list[str] = []
    HostCheck(fake, FakeClock(NOW), {}, tmp_path / "control.json").run(printed.append)
    assert [json.loads(line)["check"] for line in printed] == ["cert-days-left"]
