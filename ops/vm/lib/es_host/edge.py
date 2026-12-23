"""``es-edge``: the host's incident controls, egress ceiling and edge status (spec Part 09 §9.4, §9.6, §9.7, §8.12;
REQ-F1-06, REQ-F1-17, REQ-F1-19, REQ-C6-31's host commands; ADR-076).

Commands (``ops/vm/bin/es-edge``; each change takes ``--reason`` and is logged with it):

==========================================  =========================================================================
``status``                                  mode, month bytes and ceiling, counters, conntrack, blocks, top sources
``block <cidr> [--for 24h]``, ``unblock``   ``block4`` with expiry (at most 30 days); cuts open connections
``shut``, ``resume [--ceiling <GiB>]``      drop 80 and 443 unanswered (the ``gate`` chain); reopen
``reload``                                  ``es-edge.service`` at boot (and RB-10 after a host-file change): load
                                            ``es-edge.nft`` and the DOCKER-USER rule, the shaper, then re-add the
                                            shared ranges, the blocks and the mode from the state
``tick``                                    ``es-edge.timer`` every 15 s: the ceiling of §9.7 and the status file
==========================================  =========================================================================

State is ``STATE`` (written atomically: a temporary file, fsync, rename), so the month's bytes, the mode and the blocks
survive a reload and a reboot. ``tick`` writes ``EDGE_STATUS`` in ``es_host.edge_status``'s shape (ADR-075 decision 5,
extended by ADR-076 with ``shut_by``, ``ceiling_bytes`` and ``top_sources``), which the ops check's host half reads.
Nothing blocks an address by itself (Q-81): only the operator's ``block`` does. Standard library, ``es.clock`` and
``es.config.edge``.
"""

from __future__ import annotations

import fcntl
import ipaddress
import json
import math
import os
import re
import subprocess
import tempfile
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from es.clock import Clock
from es.config.edge import EDGE_FILE, load_edge
from es_host.edge_status import EDGE_STATUS

__all__ = [
    "CEILING",
    "HALF",
    "MAX_BLOCK",
    "REFUSED",
    "STATE",
    "Edge",
    "EdgeError",
    "State",
    "SystemHost",
    "check_script",
    "parse_duration",
    "top_sources",
]

STATE = Path("/var/lib/es/edge/state.json")
NFT_FILE = Path("/etc/nftables.d/es-edge.nft")
DOCKER_USER_FILE = Path("/etc/nftables.d/es-docker-user.nft")
CONNTRACK = Path("/proc/net/nf_conntrack")
CONNTRACK_COUNT = Path("/proc/sys/net/netfilter/nf_conntrack_count")
CONNTRACK_MAX = Path("/proc/sys/net/netfilter/nf_conntrack_max")
WAN = "ens4"  # §9.4's `define wan`; M4c.10 confirms the name on the VM
TABLE = "inet es_edge"
GIB = 1 << 30
HALF = 30 * GIB  # egress-half (§9.7)
CEILING = 60 * GIB  # the month's ceiling, reset at each new UTC month (Q-67)
MAX_BLOCK = timedelta(days=30)  # §9.6: a block lasts at most 30 days
DEFAULT_BLOCK = timedelta(hours=24)
TOP = 10  # egress-half names the ten sources with the most reply bytes (O2)
# What `block` refuses (§9.6): ranges that are never a client on the Internet, IAP's (SSH), and the VM's own addresses
# (read at reload from the metadata server; the probe calls from the VM, O1). A range that overlaps one is refused.
REFUSED = tuple(
    ipaddress.IPv4Network(n)
    for n in (
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
        "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/4", "240.0.0.0/4",
        "35.235.240.0/20",  # IAP's TCP forwarding (es-allow-iap-22, §9.4)
    )
)  # fmt: skip
SHAPER = (  # §9.7: replies on 443 and 80 (mark 1, chain `post`) into a 20 Mbit/s HTB class; the default is unshaped
    ("qdisc", "add", "dev", WAN, "root", "handle", "1:", "htb", "default", "10"),
    ("class", "add", "dev", WAN, "parent", "1:", "classid", "1:10", "htb", "rate", "10gbit"),
    ("class", "add", "dev", WAN, "parent", "1:", "classid", "1:20", "htb", "rate", "20mbit", "ceil", "20mbit"),
    ("qdisc", "add", "dev", WAN, "parent", "1:20", "handle", "20:", "fq_codel"),
    ("filter", "add", "dev", WAN, "parent", "1:", "protocol", "ip", "prio", "1", "handle", "1", "fw", "flowid", "1:20"),
)
_METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/"
_DURATION = re.compile(r"(\d+)([mhd])")


class EdgeError(Exception):
    """A refused command; the message is the operator's answer."""


class Host(Protocol):
    """What ``Edge`` needs of the VM: ``SystemHost`` there, a recording fake in the tests."""

    def nft(self, script: str) -> None: ...  # one atomic batch (`nft -f -`); raises on failure
    def nft_json(self, *args: str) -> Any: ...  # `nft --json <args>`
    def tc(self, *args: str, check: bool = True) -> None: ...
    def read(self, path: Path) -> str: ...
    def vm_addresses(self) -> list[str]: ...  # the VM's internal and external IPv4 addresses
    def log(self, event: dict[str, Any]) -> None: ...  # one line to the journal (and the operator's terminal)


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


@dataclass
class State:
    mode: str = "open"  # open | shut
    mode_since: str = ""
    shut_by: str | None = None  # manual | ceiling, while shut
    month: str = ""  # YYYY-MM (UTC) that month_bytes counts
    month_bytes: int = 0
    last: int = 0  # web_tx at the previous tick
    ceiling_bytes: int = CEILING
    half_month: str = ""  # the month whose egress-half was logged (once a month)
    top: list[list[Any]] = field(default_factory=list)  # the last tick's ten top sources, [address, reply bytes]
    blocks: list[dict[str, str]] = field(default_factory=list)  # cidr, since, until, reason
    vm_addresses: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, raw: str) -> State:
        body = json.loads(raw)
        return cls(**{k: v for k, v in body.items() if k in cls.__dataclass_fields__})


def parse_duration(text: str) -> timedelta:
    """``24h``, ``7d``, ``90m``: a positive whole number of minutes, hours or days."""
    match = _DURATION.fullmatch(text.strip())
    if not match or int(match.group(1)) == 0:
        raise EdgeError(f"--for {text!r}: give a positive duration such as 30m, 24h or 7d")
    return timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[match.group(2)]: int(match.group(1))})


def _network(text: str) -> ipaddress.IPv4Network:
    try:
        net = ipaddress.ip_network(text.strip(), strict=True)
    except ValueError:
        raise EdgeError(f"{text!r} is not a CIDR range or address (host bits must be zero)") from None
    if not isinstance(net, ipaddress.IPv4Network):
        raise EdgeError(f"{text!r}: the VM serves IPv4 only (§9.3: no AAAA record)")
    return net


def top_sources(conntrack: str, n: int = TOP, own: Iterable[str] = ()) -> tuple[list[tuple[str, int]],
                                                                                list[tuple[str, int]]]:  # fmt: skip
    """(by reply bytes, by connections), each the ``n`` largest, from ``/proc/net/nf_conntrack``'s lines: TCP entries
    whose original destination port is 443 or 80, keyed by their original source (the client). Only a source that
    ``block`` could take is counted: the VM's own outbound calls on 443 (the worker's downloads, the vendors' APIs)
    come from container, private or own addresses (``REFUSED`` and ``own``), and are not the edge's replies."""
    skip = (*REFUSED, *(ipaddress.IPv4Network(a) for a in own))
    replies: dict[str, int] = {}
    connections: dict[str, int] = {}
    for line in conntrack.splitlines():
        fields = line.split()
        if "tcp" not in fields:
            continue
        pairs = [f.split("=", 1) for f in fields if "=" in f]
        srcs = [v for k, v in pairs if k == "src"]
        dports = [v for k, v in pairs if k == "dport"]
        sizes = [v for k, v in pairs if k == "bytes"]
        if not srcs or not dports or dports[0] not in ("443", "80"):
            continue
        client = srcs[0]
        try:
            address = ipaddress.IPv4Address(client)
        except ValueError:
            continue
        if any(address in net for net in skip):
            continue
        connections[client] = connections.get(client, 0) + 1
        if len(sizes) >= 2 and sizes[1].isdigit():
            replies[client] = replies.get(client, 0) + int(sizes[1])

    def biggest(counts: dict[str, int]) -> list[tuple[str, int]]:
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]

    return biggest(replies), biggest(connections)


def _counters(listing: Any) -> dict[str, int]:
    """``nft --json list counters table inet es_edge``: name → bytes (web_tx) or packets (the drop counters)."""
    found: dict[str, int] = {}
    for item in listing.get("nftables", []) if isinstance(listing, dict) else []:
        counter = item.get("counter") if isinstance(item, dict) else None
        if isinstance(counter, dict) and isinstance(counter.get("name"), str):
            unit = "bytes" if counter["name"] == "web_tx" else "packets"
            found[counter["name"]] = int(counter.get(unit, 0))
    return found


class Edge:
    def __init__(self, host: Host, clock: Clock, *, state_path: Path = STATE, status_path: Path = EDGE_STATUS,
                 edge_toml: Path = EDGE_FILE,
                 nft_files: tuple[Path, ...] = (NFT_FILE, DOCKER_USER_FILE)) -> None:  # fmt: skip
        self.host = host
        self.clock = clock
        self.state_path = state_path
        self.status_path = status_path
        self.edge_toml = edge_toml
        self.nft_files = nft_files
        self.state = State.load(state_path.read_text(encoding="utf-8")) if state_path.exists() else State()
        now = self.clock.now()
        if not self.state.mode_since:
            self.state.mode_since = _iso(now)
        if not self.state.month:
            self.state.month = now.strftime("%Y-%m")

    # ---- persistence -------------------------------------------------------------------------------------------

    def _write(self, path: Path, body: dict[str, Any], mode: int) -> None:
        """A temporary file of its own in the same directory, fsync, rename, then fsync the directory: a crash leaves
        the old file or the new one, never a part."""
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".new")
        temporary = Path(name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(body, out, sort_keys=True, indent=1)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            temporary.chmod(mode)
            temporary.replace(path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def save(self) -> None:
        self._write(self.state_path, asdict(self.state), 0o600)

    def _log(self, event: str, reason: str | None = None, **fields: Any) -> None:
        line: dict[str, Any] = {"event": f"edge.{event}", "at": _iso(self.clock.now()), **fields}
        if reason is not None:
            line["reason"] = reason
        self.host.log(line)

    @staticmethod
    def _reason(reason: str | None) -> str:
        if not reason or not reason.strip():
            raise EdgeError("--reason is required: every change is logged with its reason")
        return reason.strip()

    # ---- nftables ----------------------------------------------------------------------------------------------

    def _gate(self) -> str:
        rule = "" if self.state.mode == "open" else f"add rule {TABLE} gate counter name d_block drop\n"
        return f"flush chain {TABLE} gate\n{rule}"

    def _live_blocks(self, now: datetime) -> list[dict[str, str]]:
        return [b for b in self.state.blocks if _at(b["until"]) > now]

    def _block_elements(self, now: datetime) -> str:
        parts = [f"{b['cidr']} timeout {max(1, int((_at(b['until']) - now).total_seconds()))}s"
                 for b in self._live_blocks(now)]  # fmt: skip
        return f"add element {TABLE} block4 {{ {', '.join(parts)} }}\n" if parts else ""

    def _shared(self) -> list[str]:
        """``[l1b] shared_egress_cidrs`` of the release's ``config/edge.toml``, through its one loader (the install puts
        the file where ``es.config.edge`` looks), IPv4 only: the table has no IPv6 (§9.4)."""
        cidrs = load_edge(self.edge_toml).l1b.shared_egress_cidrs
        return [str(c) for c in cidrs if c.version == 4]

    def restore_script(self, now: datetime) -> str:
        """After the table in the same batch: the shared ranges, the blocks still in force with what remains of their
        time, and the mode (loading the table empties the sets and the gate, §9.4)."""
        shared = self._shared()
        script = f"add element {TABLE} shared4 {{ {', '.join(shared)} }}\n" if shared else ""
        return script + self._block_elements(now) + self._gate()

    # ---- commands ----------------------------------------------------------------------------------------------

    def reload(self) -> None:
        """One ``nft -f`` batch, so the table never stands loaded without its blocks and mode, and a batch that fails
        changes nothing (nft applies a batch whole or not at all). Then the shaper. A missing file, a bad
        ``edge.toml`` or a failed batch fails the unit, and ``es-stack.service`` (``Requires=``) does not start."""
        now = self.clock.now()
        try:
            self.state.vm_addresses = sorted(set(self.host.vm_addresses()))
        except Exception:
            self._log("vm-addresses-unread")  # keep the last known ones; `block` refuses while none are known
        self.state.blocks = self._live_blocks(now)
        files = "".join(path.read_text(encoding="utf-8") for path in self.nft_files)
        self.host.nft(files + self.restore_script(now))
        self.host.tc("qdisc", "del", "dev", WAN, "root", check=False)  # replacing a loaded HTB root fails (O1)
        for command in SHAPER:
            self.host.tc(*command)
        self.state.last = 0  # the counters restart from zero with the table (§9.7: a lower web_tx is a reset)
        self.save()
        self._log("reload", mode=self.state.mode, blocks=len(self.state.blocks))
        self.tick()

    def block(self, cidr: str, reason: str | None, duration: str | None = None) -> dict[str, str]:
        why = self._reason(reason)
        net = _network(cidr)
        if not self.state.vm_addresses:
            raise EdgeError("the VM's own addresses are unknown (run es-edge reload); refusing to block blind")
        for refused in (*REFUSED, *(ipaddress.IPv4Network(a) for a in self.state.vm_addresses)):
            if net.overlaps(refused):
                raise EdgeError(f"{net} overlaps {refused}: private, loopback, link-local, IAP and the VM's own "
                                "addresses are never blocked (§9.6)")  # fmt: skip
        wanted = parse_duration(duration) if duration else DEFAULT_BLOCK
        lasting = min(wanted, MAX_BLOCK)
        now = self.clock.now()
        live = self._live_blocks(now)
        same = any(b["cidr"] == str(net) for b in live)  # a renewal: its element is replaced with the new timeout
        for other in live:
            if other["cidr"] != str(net) and net.overlaps(ipaddress.IPv4Network(other["cidr"])):
                raise EdgeError(f"{net} overlaps the block {other['cidr']}: unblock it first")
        entry = {"cidr": str(net), "since": _iso(now), "until": _iso(now + lasting), "reason": why}
        seconds = int(lasting.total_seconds())
        replace = f"delete element {TABLE} block4 {{ {net} }}\n" if same else ""
        self.host.nft(replace + f"add element {TABLE} block4 {{ {net} timeout {seconds}s }}\n")
        self.state.blocks = [b for b in live if b["cidr"] != str(net)] + [entry]
        self.save()
        self._log("block", why, cidr=str(net), until=entry["until"], capped=wanted > MAX_BLOCK)
        self._status(now)
        return entry

    def unblock(self, cidr: str, reason: str | None) -> None:
        why = self._reason(reason)
        net = _network(cidr)
        now = self.clock.now()
        live = self._live_blocks(now)
        if not any(b["cidr"] == str(net) for b in live):
            raise EdgeError(f"{net} is not blocked (es-edge status lists the blocks)")
        self.state.blocks = [b for b in live if b["cidr"] != str(net)]
        self.host.nft(f"delete element {TABLE} block4 {{ {net} }}\n")
        self.save()
        self._log("unblock", why, cidr=str(net))
        self._status(now)

    def shut(self, reason: str | None) -> None:
        why = self._reason(reason)
        now = self.clock.now()
        if self.state.mode != "shut":
            self.state.mode, self.state.mode_since = "shut", _iso(now)
        self.state.shut_by = "manual"  # reopened only by resume, never by the month's end (even over a ceiling shut)
        self.host.nft(self._gate())
        self.save()
        self._log("shut", why, by=self.state.shut_by)
        self._status(now)

    def resume(self, reason: str | None, ceiling_gib: float | None = None) -> None:
        why = self._reason(reason)
        now = self.clock.now()
        self._count(now)
        if ceiling_gib is not None:
            if not math.isfinite(ceiling_gib) or ceiling_gib <= 0:
                raise EdgeError(f"--ceiling {ceiling_gib}: give a number of GiB")
            ceiling = int(ceiling_gib * GIB)
            if ceiling <= self.state.month_bytes:
                raise EdgeError(f"--ceiling {ceiling_gib} GiB is not above this month's "
                                f"{self.state.month_bytes / GIB:.2f} GiB")  # fmt: skip
            self.state.ceiling_bytes = ceiling
        elif self.state.month_bytes >= self.state.ceiling_bytes:
            raise EdgeError(f"this month's {self.state.month_bytes / GIB:.2f} GiB is at the ceiling of "
                            f"{self.state.ceiling_bytes / GIB:.2f} GiB: resume --ceiling <GiB> above it")  # fmt: skip
        if self.state.mode == "shut":
            self.state.mode, self.state.mode_since = "open", _iso(now)
        self.state.shut_by = None
        self.host.nft(self._gate())
        self.save()
        self._log("resume", why, ceiling_gib=round(self.state.ceiling_bytes / GIB, 2))
        self._status(now)

    # ---- the ceiling (§9.7, every 15 s) ------------------------------------------------------------------------

    def _count(self, now: datetime) -> dict[str, int]:
        counters = _counters(self.host.nft_json("list", "counters", "table", *TABLE.split()))
        web_tx = counters.get("web_tx", 0)
        delta = web_tx - self.state.last if web_tx >= self.state.last else web_tx  # a reload or a reboot reset it
        month = now.strftime("%Y-%m")
        if month != self.state.month:  # a new UTC month: a fresh count and the default ceiling (Q-67)
            self.state.month, self.state.month_bytes, self.state.ceiling_bytes = month, 0, CEILING
        self.state.month_bytes += delta
        self.state.last = web_tx
        return counters

    def tick(self) -> None:
        now = self.clock.now()
        month = self.state.month
        counters = self._count(now)
        if self.state.month != month and self.state.mode == "shut" and self.state.shut_by == "ceiling":
            self.state.mode, self.state.mode_since, self.state.shut_by = "open", _iso(now), None
            self.host.nft(self._gate())  # the month's end reopens a ceiling shut, never a manual one
            self._log("resume", "a new month", by="month")
        top: list[tuple[str, int]] = []
        if self.state.month_bytes >= HALF:
            top = top_sources(self._conntrack(), own=self.state.vm_addresses)[0]
        self.state.top = [[address, size] for address, size in top]
        if self.state.month_bytes >= HALF and self.state.half_month != self.state.month:
            self.state.half_month = self.state.month
            self._log("egress-half", gib=round(self.state.month_bytes / GIB, 2),
                      sources=[address for address, _ in top])  # fmt: skip
        if self.state.month_bytes >= self.state.ceiling_bytes and self.state.mode != "shut":
            self.state.mode, self.state.mode_since, self.state.shut_by = "shut", _iso(now), "ceiling"
            self.host.nft(self._gate())
            self._log("shut", "the month's ceiling", by="ceiling",
                      gib=round(self.state.month_bytes / GIB, 2))  # fmt: skip
        self.state.blocks = self._live_blocks(now)
        self.save()
        self._status(now, counters)

    def _conntrack(self) -> str:
        try:
            return self.host.read(CONNTRACK)
        except OSError:
            return ""  # no proc listing on this kernel: no sources named (M4c.10 reads the VM's)

    def _status(self, now: datetime, counters: dict[str, int] | None = None) -> dict[str, Any]:
        """The status file (ADR-075 decision 5, ADR-076). ``top_sources`` is the last tick's, and empty below 30 GiB:
        the file names no client address until §9.7's alert needs them."""
        if counters is None:
            counters = _counters(self.host.nft_json("list", "counters", "table", *TABLE.split()))

        def number(path: Path) -> int:
            try:
                return int(self.host.read(path).strip())
            except (OSError, ValueError):
                return 0

        body = {
            "written_at": _iso(now),
            "mode": self.state.mode,
            "mode_since": self.state.mode_since,
            "shut_by": self.state.shut_by,
            "month": self.state.month,
            "month_bytes": self.state.month_bytes,
            "ceiling_bytes": self.state.ceiling_bytes,
            "counters": {name: counters.get(name, 0) for name in ("d_block", "d_syn", "d_conn", "d_total")},
            "conntrack": {"count": number(CONNTRACK_COUNT), "max": number(CONNTRACK_MAX)},
            "blocks": [{k: b[k] for k in ("cidr", "since", "until")} for b in self._live_blocks(now)],
            "top_sources": [{"address": a, "reply_bytes": n} for a, n in self.state.top]
            if self.state.month_bytes >= HALF
            else [],
        }
        self._write(self.status_path, body, 0o644)
        return body

    def status(self) -> dict[str, Any]:
        """For the operator: the status file's content, the blocks' reasons and both top-ten lists."""
        now = self.clock.now()
        by_bytes, by_connections = top_sources(self._conntrack(), own=self.state.vm_addresses)
        body = self._status(now)
        body["blocks"] = self._live_blocks(now)
        body["top_by_bytes"] = [{"address": a, "reply_bytes": n} for a, n in by_bytes]  # the terminal only
        body["top_by_connections"] = [{"address": a, "connections": n} for a, n in by_connections]
        return body


def check_script() -> str:
    """The table and a sample of every command ``Edge`` sends, one batch for ``nft --check -f -`` (the images job)."""
    sample = [
        f"add element {TABLE} shared4 {{ 160.79.104.0/21, 153.61.208.0/20 }}",
        f"add element {TABLE} block4 {{ 198.51.100.0/24 timeout 86400s, 203.0.113.7/32 timeout 2591999s }}",
        f"delete element {TABLE} block4 {{ 198.51.100.0/24 }}",
        f"delete element {TABLE} block4 {{ 203.0.113.7/32 }}",  # a renewal: delete and add in one batch
        f"add element {TABLE} block4 {{ 203.0.113.7/32 timeout 86400s }}",
        f"flush chain {TABLE} gate",
        f"add rule {TABLE} gate counter name d_block drop",
        f"flush chain {TABLE} gate",
    ]
    files = [Path(__file__).resolve().parents[2] / "nftables" / name for name in ("es-edge.nft", "es-docker-user.nft")]
    return "".join(f.read_text(encoding="utf-8") for f in files) + "\n".join(sample) + "\n"


class SystemHost:  # pragma: no cover - the VM's commands; M4c.10 runs them there
    """``nft``, ``tc`` and the metadata server, as root on ``es-vm``; log lines to the journal."""

    def __init__(self, journal: Callable[[str], None] | None = None) -> None:
        self.journal = journal

    def nft(self, script: str) -> None:
        if script.strip():
            subprocess.run(["/usr/sbin/nft", "-f", "-"], input=script, text=True, check=True, timeout=60)

    def nft_json(self, *args: str) -> Any:
        done = subprocess.run(["/usr/sbin/nft", "--json", *args], capture_output=True, text=True, check=True,  # noqa: S603
                              timeout=60)  # fmt: skip
        return json.loads(done.stdout)

    def tc(self, *args: str, check: bool = True) -> None:
        subprocess.run(["/usr/sbin/tc", *args], capture_output=True, check=check, timeout=60)  # noqa: S603

    def read(self, path: Path) -> str:
        return path.read_text(encoding="utf-8")

    def vm_addresses(self) -> list[str]:
        found = []
        for leaf in ("ip", "access-configs/0/external-ip"):
            request = urllib.request.Request(_METADATA + leaf, headers={"Metadata-Flavor": "Google"})  # noqa: S310
            with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - the metadata server only
                found.append(response.read().decode().strip())
        return [str(ipaddress.IPv4Address(a)) for a in found if a]

    def log(self, event: dict[str, Any]) -> None:
        line = json.dumps(event, sort_keys=True, separators=(",", ":"))
        print(line, flush=True)
        if self.journal is not None:
            self.journal(line)


def _journal(line: str) -> None:  # pragma: no cover - the VM's journal, for a command run from a login shell
    import logging.handlers  # noqa: PLC0415

    handler = logging.handlers.SysLogHandler(address="/dev/log")
    handler.ident = "es-edge: "
    handler.emit(logging.LogRecord("es-edge", logging.INFO, __file__, 0, line, None, None))
    handler.close()


def main(argv: list[str] | None = None, host: Host | None = None, clock: Clock | None = None, **paths: Path) -> int:
    """The command line of ``es-edge`` (§9.6). Exit 0 done, 1 refused (the reason on standard error), 2 usage, 3 the
    host failed (``nft``, ``tc`` or a file). One command at a time: each holds ``lock`` beside the state from reading
    it to writing it, so a tick never writes back a state that a ``block`` or ``shut`` has just changed."""
    import argparse  # noqa: PLC0415
    import sys  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="es-edge", description="The edge's incident controls (Part 09 §9.6).")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="mode, month bytes, counters, blocks and top sources (JSON)")
    block = commands.add_parser("block", help="block a range on 443 and 80 (at most 30 days)")
    block.add_argument("cidr")
    block.add_argument("--for", dest="duration", default=None, help="30m, 24h, 7d (default 24h; capped at 30d)")
    unblock = commands.add_parser("unblock", help="lift a block")
    unblock.add_argument("cidr")
    commands.add_parser("shut", help="drop 80 and 443 unanswered")
    resume = commands.add_parser("resume", help="reopen 80 and 443")
    resume.add_argument("--ceiling", type=float, default=None, help="this month's new ceiling in GiB")
    commands.add_parser("reload", help="load the firewall and the shaper, then restore the state (es-edge.service)")
    commands.add_parser("tick", help="the ceiling and the status file (es-edge.timer)")
    for sub in (block, unblock, resume, commands.choices["shut"]):
        sub.add_argument("--reason", required=True, help="logged with the change")
    args = parser.parse_args(argv)
    if host is None:  # pragma: no cover - the VM
        from es.clock import SYSTEM_CLOCK  # noqa: PLC0415  # the wall clock only in the VM's entry

        host = SystemHost(None if os.environ.get("JOURNAL_STREAM") else _journal)
        clock = SYSTEM_CLOCK
    if clock is None:
        parser.error("a host without a clock")
    state_dir = paths.get("state_path", STATE).parent
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "lock", "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # released when the file closes, or the process ends
        try:
            return _run(args, Edge(host, clock, **paths))  # type: ignore[arg-type]
        except EdgeError as refused:
            print(f"es-edge: {refused}", file=sys.stderr)
            return 1
        except (OSError, subprocess.SubprocessError) as failed:
            print(f"es-edge: the host failed: {failed}", file=sys.stderr)
            return 3


def _run(args: Any, edge: Edge) -> int:
    match args.command:
        case "status":
            print(json.dumps(edge.status(), indent=1, sort_keys=True))
        case "block":
            edge.block(args.cidr, args.reason, args.duration)
        case "unblock":
            edge.unblock(args.cidr, args.reason)
        case "shut":
            edge.shut(args.reason)
        case "resume":
            edge.resume(args.reason, args.ceiling)
        case "reload":
            edge.reload()
        case "tick":
            edge.tick()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
