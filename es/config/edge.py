"""The one loader of ``config/edge.toml``: the application's edge settings (spec Part 08 §8.5, Part 09 §9.6).

M1.2a owns the file and its ``[client_ip]`` table: ``forwarded_allow_ips``, the proxy addresses uvicorn trusts for
``X-Forwarded-For`` (the app start command passes them as ``--forwarded-allow-ips``), and ``quiet_paths``, where a
non-global caller is expected and ``client-ip-lost`` stays silent. M1.2b adds its throttle tables and M3.6
``proxy_write_s`` here, through this loader. Unknown tables and keys are refused, so a typo fails loudly.
"""

from __future__ import annotations

import ipaddress
import tomllib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["EDGE_FILE", "ClientIpSettings", "EdgeConfigError", "EdgeSettings", "load_edge"]

EDGE_FILE = Path(__file__).resolve().parents[2] / "config" / "edge.toml"
_TABLES = frozenset({"client_ip"})
_CLIENT_IP_KEYS = frozenset({"forwarded_allow_ips", "quiet_paths"})


class EdgeConfigError(ValueError):
    """The file holds an unknown table or key, or a value of the wrong form."""


@dataclass(frozen=True)
class ClientIpSettings:
    forwarded_allow_ips: tuple[str, ...]
    quiet_paths: frozenset[str]


@dataclass(frozen=True)
class EdgeSettings:
    client_ip: ClientIpSettings


def _strings(table: str, key: str, value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise EdgeConfigError(f"[{table}] {key} is a list of non-empty strings")
    return list(value)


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
    return EdgeSettings(ClientIpSettings(tuple(allow), frozenset(quiet)))
