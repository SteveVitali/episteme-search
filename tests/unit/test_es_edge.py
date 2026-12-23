"""``es-edge`` on a recording host and the fake clock (spec Part 09 §9.4, §9.6, §9.7; REQ-F1-19, REQ-F1-17, REQ-F1-06's
reload; REQ-C6-31's host commands; ADR-076).

One test per command; ``block``'s refusals and its 30-day cap; a reload that re-adds the blocks, the shared ranges and
the mode; ``shut`` and ``resume`` rewriting the ``gate`` chain; and the ceiling on a fake ``web_tx`` counter: 30 GiB
names the ten top sources once a month, 60 GiB shuts, the month's roll-over reopens a ceiling shut but not a manual
one, a lower counter is a reset, and the state survives a restart. What runs on the VM is M4c.10's.
"""

from __future__ import annotations

import fcntl
import json
import stat
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from es_host import edge as edge_module
from es_host.edge import CEILING, GIB, SHAPER, TABLE, Edge, EdgeError, State, check_script, main, top_sources
from es_host.edge_status import parse_edge_status

from es.clock import FakeClock
from tests.support.pins import REPO_ROOT

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
NFT = REPO_ROOT / "ops/vm/nftables"
GATE_SHUT = f"flush chain {TABLE} gate\nadd rule {TABLE} gate counter name d_block drop\n"
GATE_OPEN = f"flush chain {TABLE} gate\n"
VM_ADDRESSES = ["10.128.0.2", "34.118.200.7"]  # internal and an invented external address


def conntrack_line(client: str, reply_bytes: int, dport: int = 443) -> str:
    return (f"ipv4     2 tcp      6 431999 ESTABLISHED src={client} dst=10.128.0.2 sport=50000 dport={dport} "
            f"packets=10 bytes=1200 src=172.30.0.2 dst={client} sport=443 dport=50000 packets=12 "
            f"bytes={reply_bytes} [ASSURED] mark=1 use=1")  # fmt: skip


@dataclass
class FakeHost:
    web_tx: int = 0
    drops: dict[str, int] = field(default_factory=lambda: {"d_block": 0, "d_syn": 3, "d_conn": 2, "d_total": 1})
    conntrack: str = ""
    addresses: list[str] = field(default_factory=lambda: list(VM_ADDRESSES))
    scripts: list[str] = field(default_factory=list)
    tcs: list[tuple[tuple[str, ...], bool]] = field(default_factory=list)
    logs: list[dict[str, Any]] = field(default_factory=list)

    def nft(self, script: str) -> None:
        self.scripts.append(script)

    def nft_json(self, *args: str) -> Any:
        assert args == ("list", "counters", "table", "inet", "es_edge")
        counters = [{"counter": {"family": "inet", "table": "es_edge", "name": "web_tx", "packets": 7,
                                 "bytes": self.web_tx}}]  # fmt: skip
        counters += [{"counter": {"family": "inet", "table": "es_edge", "name": n, "packets": v, "bytes": 99 * v}}
                     for n, v in self.drops.items()]  # fmt: skip
        return {"nftables": [{"metainfo": {"version": "1.1.3"}}, *counters]}

    def tc(self, *args: str, check: bool = True) -> None:
        self.tcs.append((args, check))

    def read(self, path: Path) -> str:
        if path == edge_module.CONNTRACK:
            return self.conntrack
        return {edge_module.CONNTRACK_COUNT: "1200\n", edge_module.CONNTRACK_MAX: "131072\n"}[path]

    def vm_addresses(self) -> list[str]:
        return self.addresses

    def log(self, event: dict[str, Any]) -> None:
        self.logs.append(event)

    def events(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.logs if e["event"] == f"edge.{name}"]


@dataclass
class Rig:
    host: FakeHost
    clock: FakeClock
    root: Path

    def edge(self) -> Edge:  # a fresh process, as each command and each tick is
        return Edge(self.host, self.clock, **self.paths())

    def paths(self) -> dict[str, Any]:
        return {"state_path": self.root / "state.json", "status_path": self.root / "status.json",
                "edge_toml": REPO_ROOT / "config/edge.toml",
                "nft_files": (NFT / "es-edge.nft", NFT / "es-docker-user.nft")}  # fmt: skip

    def status(self) -> dict[str, Any]:
        return json.loads((self.root / "status.json").read_text())  # type: ignore[no-any-return]

    def tick(self, web_tx: int, minutes: float = 0.25) -> None:
        self.clock.advance(timedelta(minutes=minutes))
        self.host.web_tx = web_tx
        self.edge().tick()


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = Rig(FakeHost(), FakeClock(NOW), tmp_path)
    r.edge().reload()
    r.host.scripts.clear()
    r.host.logs.clear()
    return r


# ---- reload ----------------------------------------------------------------------------------------------------


def test_reload_loads_the_table_the_metadata_rule_and_the_state_in_one_batch_then_the_shaper(tmp_path: Path) -> None:
    """One ``nft -f`` batch: the table never stands loaded with empty sets and an open gate, and a failed batch
    changes nothing."""
    host, clock = FakeHost(), FakeClock(NOW)
    rig = Rig(host, clock, tmp_path)
    rig.edge().reload()
    assert host.scripts[0] == (
        (NFT / "es-edge.nft").read_text()
        + (NFT / "es-docker-user.nft").read_text()
        + f"add element {TABLE} shared4 {{ 160.79.104.0/21, 153.61.208.0/20 }}\n"
        + GATE_OPEN
    )
    assert host.tcs[0] == (("qdisc", "del", "dev", "ens4", "root"), False)  # an error here is ignored (O1)
    assert [args for args, check in host.tcs[1:] if check] == list(SHAPER)
    status = parse_edge_status((tmp_path / "status.json").read_text())
    assert (status.mode, status.month, status.month_bytes, status.ceiling_bytes) == ("open", "2026-12", 0, CEILING)
    assert host.events("reload")


def test_a_missing_firewall_file_fails_the_reload(tmp_path: Path) -> None:
    """``es-edge.service`` then fails, and ``es-stack.service`` (Requires=) does not start."""
    rig = Rig(FakeHost(), FakeClock(NOW), tmp_path)
    paths = rig.paths() | {"nft_files": (tmp_path / "absent.nft",)}
    with pytest.raises(FileNotFoundError):
        Edge(rig.host, rig.clock, **paths).reload()


def test_a_reload_re_adds_the_blocks_with_their_remaining_time_and_the_mode(rig: Rig) -> None:
    rig.edge().block("198.51.100.0/24", "probe flood", "24h")
    rig.edge().block("203.0.113.0/28", "scanner", "1h")
    rig.edge().shut("incident")
    rig.clock.advance(timedelta(hours=2))  # the second block has expired
    rig.host.scripts.clear()
    rig.edge().reload()
    restore = rig.host.scripts[0]
    assert f"add element {TABLE} block4 {{ 198.51.100.0/24 timeout {22 * 3600}s }}\n" in restore
    assert "203.0.113.0/28" not in restore
    assert restore.endswith(GATE_SHUT)
    assert [b.cidr for b in parse_edge_status(json.dumps(rig.status())).blocks] == ["198.51.100.0/24"]


# ---- block and unblock -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cidr",
    [
        "not-an-address", "198.51.100.0/33", "198.51.100.7/24",  # garbage; host bits set
        "10.1.0.0/16", "192.168.1.1", "172.20.0.0/16", "100.64.1.0/24",  # private and shared space
        "127.0.0.1", "169.254.169.254", "169.254.0.0/16",  # loopback, link-local (the metadata server)
        "35.235.241.0/24", "35.235.240.0/20",  # IAP's range (SSH): never cut
        "34.118.200.7", "34.118.200.0/24",  # the VM's own external address, alone or inside a range
        "0.0.0.0/0", "34.0.0.0/8",  # overlaps a refused range
        "2001:db8::/32", "224.0.0.1",  # IPv6 (the VM serves IPv4 only); multicast
    ],
)  # fmt: skip
def test_block_refuses_garbage_private_loopback_link_local_iap_and_the_vm_itself(rig: Rig, cidr: str) -> None:
    with pytest.raises(EdgeError):
        rig.edge().block(cidr, "test")
    assert rig.host.scripts == [] and rig.edge().state.blocks == []


def test_block_needs_a_reason_and_the_vm_s_addresses(rig: Rig, tmp_path: Path) -> None:
    for reason in (None, "", "   "):
        with pytest.raises(EdgeError, match="--reason"):
            rig.edge().block("198.51.100.0/24", reason)
    blind = Rig(FakeHost(addresses=[]), FakeClock(NOW), tmp_path / "blind")
    blind.host.vm_addresses = lambda: (_ for _ in ()).throw(OSError("metadata down"))  # type: ignore[method-assign]
    blind.edge().reload()
    with pytest.raises(EdgeError, match="own addresses"):
        blind.edge().block("198.51.100.0/24", "x")


def test_block_adds_the_range_with_its_expiry_logged_with_its_reason(rig: Rig) -> None:
    entry = rig.edge().block("198.51.100.0/24", "flood from one network", "24h")
    assert rig.host.scripts == [f"add element {TABLE} block4 {{ 198.51.100.0/24 timeout 86400s }}\n"]
    assert entry["until"] == (NOW + timedelta(hours=24)).isoformat()
    (logged,) = rig.host.events("block")
    assert (logged["cidr"], logged["reason"], logged["capped"]) == ("198.51.100.0/24", "flood from one network", False)
    (block,) = parse_edge_status(json.dumps(rig.status())).blocks
    assert (block.cidr, block.since, block.until) == ("198.51.100.0/24", NOW, NOW + timedelta(hours=24))
    state = State.load((rig.root / "state.json").read_text())
    assert state.blocks[0]["reason"] == "flood from one network"


@pytest.mark.parametrize(("asked", "seconds"), [("60d", 30 * 86400), ("31d", 30 * 86400), ("30d", 30 * 86400),
                                                ("90m", 5400), (None, 86400)])  # fmt: skip
def test_a_block_lasts_at_most_30_days(rig: Rig, asked: str | None, seconds: int) -> None:
    entry = rig.edge().block("198.51.100.0/24", "x", asked)
    assert rig.host.scripts[-1].endswith(f"timeout {seconds}s }}\n")
    assert datetime.fromisoformat(entry["until"]) - NOW == timedelta(seconds=seconds)
    assert rig.host.events("block")[-1]["capped"] is (seconds == 30 * 86400 and asked not in ("30d",))


@pytest.mark.parametrize("asked", ["0h", "24", "1w", "-1d", "1.5h", ""])
def test_a_duration_that_is_not_minutes_hours_or_days_is_refused(rig: Rig, asked: str) -> None:
    with pytest.raises(EdgeError, match="--for"):
        rig.edge().block("198.51.100.0/24", "x", asked or " ")


def test_a_renewed_block_replaces_its_element_and_an_overlapping_one_is_refused(rig: Rig) -> None:
    rig.edge().block("198.51.100.0/24", "x", "1h")
    rig.edge().block("198.51.100.0/24", "longer", "48h")
    assert rig.host.scripts[-1] == (f"delete element {TABLE} block4 {{ 198.51.100.0/24 }}\n"
                                    f"add element {TABLE} block4 {{ 198.51.100.0/24 timeout 172800s }}\n")  # fmt: skip
    with pytest.raises(EdgeError, match="overlaps the block"):
        rig.edge().block("198.51.100.128/25", "x")
    assert len(rig.edge().state.blocks) == 1


def test_unblock_deletes_the_element_and_refuses_what_is_not_blocked(rig: Rig) -> None:
    rig.edge().block("198.51.100.0/24", "x")
    with pytest.raises(EdgeError, match="--reason"):
        rig.edge().unblock("198.51.100.0/24", None)
    rig.edge().unblock("198.51.100.0/24", "false alarm")
    assert rig.host.scripts[-1] == f"delete element {TABLE} block4 {{ 198.51.100.0/24 }}\n"
    assert rig.host.events("unblock")[0]["reason"] == "false alarm" and rig.status()["blocks"] == []
    with pytest.raises(EdgeError, match="not blocked"):
        rig.edge().unblock("198.51.100.0/24", "again")


def test_an_expired_block_leaves_the_state_and_the_status(rig: Rig) -> None:
    rig.edge().block("198.51.100.0/24", "x", "30m")
    rig.tick(0, minutes=31)
    assert rig.status()["blocks"] == [] and rig.edge().state.blocks == []


# ---- shut and resume -------------------------------------------------------------------------------------------


def test_shut_and_resume_rewrite_the_gate_chain_logged_with_their_reasons(rig: Rig) -> None:
    rig.clock.advance(timedelta(minutes=5))
    rig.edge().shut("SYN flood")
    assert rig.host.scripts == [GATE_SHUT]
    status = parse_edge_status(json.dumps(rig.status()))
    assert (status.mode, status.shut_by, status.mode_since) == ("shut", "manual", rig.clock.now())
    rig.clock.advance(timedelta(minutes=5))
    rig.edge().resume("over")
    assert rig.host.scripts[-1] == GATE_OPEN
    status = parse_edge_status(json.dumps(rig.status()))
    assert (status.mode, status.shut_by, status.mode_since) == ("open", None, rig.clock.now())
    assert [(e["event"], e["reason"]) for e in rig.host.logs] == [("edge.shut", "SYN flood"), ("edge.resume", "over")]
    for command in (rig.edge().shut, rig.edge().resume):
        with pytest.raises(EdgeError, match="--reason"):
            command(None)


# ---- the ceiling (§9.7) ----------------------------------------------------------------------------------------


def test_the_ceiling_half_once_a_month_with_ten_sources_then_shut_at_60_gib(rig: Rig) -> None:
    rig.host.conntrack = "\n".join(
        [conntrack_line(f"203.0.113.{i}", 1000 * i) for i in range(1, 13)]
        + [conntrack_line("198.51.100.9", 10**9, dport=22)]  # SSH is not a web reply
        + ["ipv4     2 udp      17 29 src=198.51.100.8 dst=10.128.0.2 sport=53 dport=443 bytes=1 bytes=99999999"]
    )
    rig.tick(29 * GIB)
    assert rig.host.events("egress-half") == [] and rig.status()["top_sources"] == []
    rig.tick(30 * GIB)
    (half,) = rig.host.events("egress-half")
    assert half["sources"] == [f"203.0.113.{i}" for i in range(12, 2, -1)]  # the ten with the most reply bytes
    assert [s["address"] for s in rig.status()["top_sources"]][:2] == ["203.0.113.12", "203.0.113.11"]
    rig.tick(45 * GIB)
    assert len(rig.host.events("egress-half")) == 1  # once a month
    rig.tick(60 * GIB - 1)
    assert rig.status()["mode"] == "open"
    rig.tick(60 * GIB)
    status = parse_edge_status(json.dumps(rig.status()))
    assert (status.mode, status.shut_by, status.month_bytes) == ("shut", "ceiling", 60 * GIB)
    assert rig.host.scripts[-1] == GATE_SHUT and rig.host.events("shut")[0]["by"] == "ceiling"


def test_only_resume_with_a_ceiling_above_the_month_reopens_a_ceiling_shut(rig: Rig) -> None:
    rig.tick(61 * GIB)
    assert rig.status()["shut_by"] == "ceiling"
    with pytest.raises(EdgeError, match="at the ceiling"):
        rig.edge().resume("try")
    with pytest.raises(EdgeError, match="not above"):
        rig.edge().resume("try", ceiling_gib=61)
    rig.edge().resume("known traffic", ceiling_gib=80)
    status = parse_edge_status(json.dumps(rig.status()))
    assert (status.mode, status.ceiling_bytes) == ("open", 80 * GIB)
    rig.tick(79 * GIB)
    assert rig.status()["mode"] == "open"
    rig.tick(80 * GIB)
    assert rig.status()["shut_by"] == "ceiling"


def test_the_month_s_roll_over_resets_and_reopens_a_ceiling_shut_but_not_a_manual_one(rig: Rig) -> None:
    rig.clock.travel_to(datetime(2026, 12, 31, 23, 59, 30, tzinfo=UTC))
    rig.tick(60 * GIB)
    rig.edge().resume("raise", ceiling_gib=70)
    rig.tick(70 * GIB, minutes=0)
    assert rig.status()["shut_by"] == "ceiling"
    rig.tick(70 * GIB + 5 * 2**20)  # 15 s later: January
    status = parse_edge_status(json.dumps(rig.status()))
    assert (status.month, status.month_bytes, status.mode, status.ceiling_bytes) == ("2027-01", 5 * 2**20, "open",
                                                                                     CEILING)  # fmt: skip
    assert rig.host.scripts[-1] == GATE_OPEN and rig.host.events("resume")[-1]["by"] == "month"
    rig.edge().shut("manual")
    rig.clock.travel_to(datetime(2027, 1, 31, 23, 59, 45, tzinfo=UTC))
    rig.tick(70 * GIB + 6 * 2**20, minutes=0)
    rig.tick(70 * GIB + 7 * 2**20)  # February
    status = parse_edge_status(json.dumps(rig.status()))
    assert (status.month, status.mode, status.shut_by) == ("2027-02", "shut", "manual")


def test_a_lower_counter_is_a_reset_and_the_state_survives_a_restart(rig: Rig) -> None:
    rig.tick(10 * GIB)
    rig.tick(1 * GIB)  # the table was reloaded, or the VM rebooted: the counter restarted
    assert rig.status()["month_bytes"] == 11 * GIB
    raw = (rig.root / "state.json").read_text()
    assert State.load(raw).month_bytes == 11 * GIB and stat.S_IMODE((rig.root / "state.json").stat().st_mode) == 0o600
    assert not list(rig.root.glob(".*.new"))  # written by rename, nothing left half-written
    rig.edge().reload()  # a reboot: the counters start at zero with the table
    rig.tick(2 * GIB)
    assert rig.status()["month_bytes"] == 13 * GIB


def test_the_status_file_is_the_interface_the_ops_check_reads(rig: Rig) -> None:
    rig.edge().block("198.51.100.0/24", "x")
    rig.tick(3 * GIB)
    status = parse_edge_status((rig.root / "status.json").read_text())
    assert status.written_at == rig.clock.now() and status.drops == 3 + 2 + 1
    assert (status.conntrack_count, status.conntrack_max) == (1200, 131072)
    assert stat.S_IMODE((rig.root / "status.json").stat().st_mode) == 0o644


def test_top_sources_count_connections_and_reply_bytes_per_client() -> None:
    text = "\n".join([conntrack_line("203.0.113.1", 500), conntrack_line("203.0.113.1", 700),
                      conntrack_line("203.0.113.2", 5000), conntrack_line("203.0.113.3", 1, dport=80)])  # fmt: skip
    by_bytes, by_connections = top_sources(text)
    assert by_bytes == [("203.0.113.2", 5000), ("203.0.113.1", 1200), ("203.0.113.3", 1)]
    assert by_connections[0] == ("203.0.113.1", 2)


def test_top_sources_leave_out_the_vm_s_own_outbound_calls() -> None:
    """The worker's downloads and the vendors' APIs are on 443 too, from a container, the VM's internal address or
    its external one: never a source ``block`` could take, so never in egress-half's list."""
    outbound = [conntrack_line("172.30.0.3", 10**12), conntrack_line("172.18.0.4", 10**12),
                conntrack_line("10.128.0.2", 10**12), conntrack_line("34.118.200.7", 10**12)]  # fmt: skip
    text = "\n".join([*outbound, conntrack_line("203.0.113.9", 10)])
    by_bytes, by_connections = top_sources(text, own=VM_ADDRESSES)
    assert by_bytes == [("203.0.113.9", 10)] and by_connections == [("203.0.113.9", 1)]


def test_the_status_file_names_sources_only_from_30_gib_and_a_command_keeps_the_tick_s(rig: Rig) -> None:
    rig.host.conntrack = conntrack_line("203.0.113.5", 4000)
    rig.edge().status()  # the operator's view names sources at any count; the file does not
    assert rig.status()["top_sources"] == []
    rig.tick(31 * GIB)
    assert rig.status()["top_sources"] == [{"address": "203.0.113.5", "reply_bytes": 4000}]
    rig.edge().block("198.51.100.0/24", "flood")  # a command rewrites the file between ticks
    assert rig.status()["top_sources"] == [{"address": "203.0.113.5", "reply_bytes": 4000}]


# ---- the command line ------------------------------------------------------------------------------------------


def test_the_command_line(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    def run(*argv: str) -> int:
        return main(list(argv), rig.host, rig.clock, **rig.paths())

    assert run("block", "198.51.100.0/24", "--for", "2h", "--reason", "flood") == 0
    assert run("block", "10.0.0.0/8", "--reason", "x") == 1 and "never blocked" in capsys.readouterr().err
    with pytest.raises(SystemExit) as usage:
        run("shut")  # --reason is required
    assert usage.value.code == 2
    assert run("shut", "--reason", "drill") == 0 and run("resume", "--reason", "done") == 0
    assert run("unblock", "198.51.100.0/24", "--reason", "over") == 0
    capsys.readouterr()
    assert run("status") == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["mode"] == "open" and "top_by_connections" in shown
    assert run("tick") == 0 and run("reload") == 0
    assert run("resume", "--ceiling", "nan", "--reason", "x") == 1 and "GiB" in capsys.readouterr().err


def test_a_failing_host_command_exits_3_not_1(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    def failing(script: str) -> None:
        raise subprocess.CalledProcessError(1, ["nft", "-f", "-"])

    rig.host.nft = failing  # type: ignore[method-assign]
    assert main(["shut", "--reason", "drill"], rig.host, rig.clock, **rig.paths()) == 3
    assert "the host failed" in capsys.readouterr().err


def test_one_command_at_a_time_so_a_tick_cannot_undo_a_block(rig: Rig) -> None:
    """Each command holds the lock beside the state from reading it to writing it."""
    lock = (rig.root / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX)  # a tick in progress
    done = threading.Event()

    def block() -> None:
        main(["block", "198.51.100.0/24", "--reason", "flood"], rig.host, rig.clock, **rig.paths())
        done.set()

    worker = threading.Thread(target=block)
    worker.start()
    assert not done.wait(0.3)  # it waits for the tick
    rig.edge().tick()  # the tick finishes with the state it read
    lock.close()
    worker.join(5)
    assert done.is_set()
    assert [b["cidr"] for b in State.load((rig.root / "state.json").read_text()).blocks] == ["198.51.100.0/24"]


def test_the_check_script_holds_both_files_and_every_command_shape() -> None:
    """The images job pipes it to ``nft --check -f -`` (the table must exist for the element and rule commands)."""
    script = check_script()
    assert script.startswith((NFT / "es-edge.nft").read_text() + (NFT / "es-docker-user.nft").read_text())
    for shape in ("add element inet es_edge shared4", "add element inet es_edge block4", "timeout",
                  "delete element inet es_edge block4", GATE_SHUT.strip().splitlines()[1]):  # fmt: skip
        assert shape in script
    renewal = "delete element inet es_edge block4 { 203.0.113.7/32 }\nadd element inet es_edge block4 { 203.0.113.7/32"
    assert renewal in script  # what `block` sends to renew, in one batch
