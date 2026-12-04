"""The one loader of ``config/edge.toml``: the application's edge settings (spec Part 08 §8.5, Part 09 §9.6).

M1.2a owns the file and its ``[client_ip]`` table: ``forwarded_allow_ips``, the proxy addresses uvicorn trusts for
``X-Forwarded-For`` (the app start command passes them as ``--forwarded-allow-ips``), and ``quiet_paths``, where a
non-global caller is expected and ``client-ip-lost`` stays silent. M1.2b adds ``[l1b]`` (``ip_rate``,
``ip_inflight``, ``shared_egress_cidrs``; Part 09 §9.6) and ``[l2]`` (the six throttles of Part 08 §8.5, the map bound
and the failed-auth exemption window); M3.6 adds ``proxy_write_s``, through this loader. Unknown tables and keys are
refused, so a typo fails loudly.
"""

from __future__ import annotations

import ipaddress
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

__all__ = [
    "EDGE_FILE",
    "L2_THROTTLES",
    "ClientIpSettings",
    "EdgeConfigError",
    "EdgeSettings",
    "L1bSettings",
    "L2Settings",
    "ThrottleSettings",
    "load_edge",
]

EDGE_FILE = Path(__file__).resolve().parents[2] / "config" / "edge.toml"
_TABLES = frozenset({"client_ip", "l1b", "l2"})
_CLIENT_IP_KEYS = frozenset({"forwarded_allow_ips", "quiet_paths"})
_L1B_KEYS = frozenset({"ip_rate", "ip_rate_window_s", "ip_inflight", "shared_egress_cidrs", "shared_egress_factor"})
# §8.5's L2 throttles, in its table's order; only failed_auth has a block after it is spent.
L2_THROTTLES = ("failed_auth", "unauthenticated", "anonymous_pages", "auth", "public_forms", "client_errors")
_L2_KEYS = frozenset({"max_entries", "exemption_s", *L2_THROTTLES})


class EdgeConfigError(ValueError):
    """The file holds an unknown table or key, or a value of the wrong form."""


@dataclass(frozen=True)
class ClientIpSettings:
    forwarded_allow_ips: tuple[str, ...]
    quiet_paths: frozenset[str]


@dataclass(frozen=True)
class L1bSettings:
    ip_rate: int  # requests per window, per address
    ip_rate_window_s: int
    ip_inflight: int  # requests in flight, per address, per process
    shared_egress_cidrs: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]
    shared_egress_factor: int


@dataclass(frozen=True)
class ThrottleSettings:
    limit: int  # the bucket's capacity, refilled over window_s
    window_s: int
    block_s: int = 0  # failed_auth only: the 429 period once the bucket is spent


@dataclass(frozen=True)
class L2Settings:
    throttles: Mapping[str, ThrottleSettings]  # by name, every one of L2_THROTTLES
    max_entries: int
    exemption_s: int


@dataclass(frozen=True)
class EdgeSettings:
    client_ip: ClientIpSettings
    l1b: L1bSettings
    l2: L2Settings


def _strings(table: str, key: str, value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise EdgeConfigError(f"[{table}] {key} is a list of non-empty strings")
    return list(value)


def _positive(table: str, raw: Mapping[str, object], key: str) -> int:
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise EdgeConfigError(f"[{table}] {key} is a positive integer")
    return value


def _l1b(raw: object) -> L1bSettings:
    if not isinstance(raw, dict) or set(raw) != _L1B_KEYS:
        raise EdgeConfigError(f"[l1b] holds exactly {sorted(_L1B_KEYS)}")
    networks = []
    for cidr in _strings("l1b", "shared_egress_cidrs", raw["shared_egress_cidrs"]):
        try:
            networks.append(ipaddress.ip_network(cidr))
        except ValueError:
            raise EdgeConfigError(f"[l1b] shared_egress_cidrs: {cidr!r} is not a network") from None
    return L1bSettings(
        _positive("l1b", raw, "ip_rate"), _positive("l1b", raw, "ip_rate_window_s"),
        _positive("l1b", raw, "ip_inflight"), tuple(networks), _positive("l1b", raw, "shared_egress_factor"),
    )  # fmt: skip


def _l2(raw: object) -> L2Settings:
    if not isinstance(raw, dict) or set(raw) != _L2_KEYS:
        raise EdgeConfigError(f"[l2] holds exactly {sorted(_L2_KEYS)}")
    throttles: dict[str, ThrottleSettings] = {}
    for name in L2_THROTTLES:
        table = raw[name]
        keys = {"limit", "window_s", "block_s"} if name == "failed_auth" else {"limit", "window_s"}
        if not isinstance(table, dict) or set(table) != keys:
            raise EdgeConfigError(f"[l2.{name}] holds exactly {sorted(keys)}")
        throttles[name] = ThrottleSettings(
            limit=_positive(f"l2.{name}", table, "limit"),
            window_s=_positive(f"l2.{name}", table, "window_s"),
            block_s=_positive(f"l2.{name}", table, "block_s") if "block_s" in keys else 0,
        )
    return L2Settings(
        MappingProxyType(throttles), _positive("l2", raw, "max_entries"), _positive("l2", raw, "exemption_s")
    )


def load_edge(path: Path = EDGE_FILE) -> EdgeSettings:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    if set(data) - _TABLES:
        raise EdgeConfigError(f"{path.name}: unknown table(s) {sorted(set(data) - _TABLES)}")
    raw = data.get("client_ip")
    if not isinstance(raw, dict) or set(raw) != _CLIENT_IP_KEYS:
        raise EdgeConfigError(f"{path.name}: [client_ip] holds exactly {sorted(_CLIENT_IP_KEYS)}")
    allow = _strings("client_ip", "forwarded_allow_ips", raw["forwarded_allow_ips"])
    for address in allow:
        try:
            ipaddress.ip_address(address)
        except ValueError:
            raise EdgeConfigError(f"[client_ip] forwarded_allow_ips: {address!r} is not one IP address") from None
    if not allow:
        raise EdgeConfigError("[client_ip] forwarded_allow_ips names the proxy's address")
    quiet = _strings("client_ip", "quiet_paths", raw["quiet_paths"])
    if any(not p.startswith("/") or p.startswith("/v1") for p in quiet):
        raise EdgeConfigError("[client_ip] quiet_paths are absolute paths outside /v1")
    missing = _TABLES - set(data)
    if missing:
        raise EdgeConfigError(f"{path.name}: missing table(s) {sorted(missing)}")
    return EdgeSettings(ClientIpSettings(tuple(allow), frozenset(quiet)), _l1b(data["l1b"]), _l2(data["l2"]))
