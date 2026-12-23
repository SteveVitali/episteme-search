"""The one client-IP helper (spec Part 08 §8.5 "Client IP", Part 09 §9.6; 16_F1 D5; REQ-C6-16, REQ-F1-08).

Caddy discards every incoming ``X-Forwarded-*`` and writes the TCP peer it saw; uvicorn runs with
``--proxy-headers --forwarded-allow-ips <the proxy's address>`` (``config/edge.toml``), so ``scope["client"]`` is that
peer when the request came through the proxy and the direct peer otherwise. ``client_ip`` reads it and nothing else:
no code here or anywhere reads a forwarding header (a lint row, ``forwarding-headers``, fails any other reader, and any
other read of the ASGI client).

- IPv4 is keyed on the full address, IPv6 on its /64 (``ClientAddress.group``); an IPv4-mapped IPv6 peer is IPv4.
- A non-global address is not a client: ``client_ip`` returns ``None``, per-IP layers (M1.2b) skip the request and
  per-account limits still apply. In production the request logs the event ``client-ip-lost`` unless its path is a
  quiet path (health checks; §9.6 item 3), because a wrong trust setting would make every caller one address.
- In Postgres an address exists only inside a ``rate_limits`` subject, as ``HMAC-SHA-256(ip_key, "ip:" ‖ group)``
  truncated to 16 bytes (``ClientAddress.subject``); the address itself is never stored. It is logged only as the
  request line's ``client_ip`` (Part 09 §9.11, kept 30 days) and echoed to its own caller by ``/healthz`` (§9.9).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["CLIENT_IP_LOST", "IPV6_GROUP_PREFIX", "SUBJECT_BYTES", "ClientAddress", "client_ip", "resolve_client"]

log = logging.getLogger("es.shell.client_ip")

CLIENT_IP_LOST = "client-ip-lost"  # logged as an ALERT line: the bridge writes its ops.alert line (es.obs.ops_alert)
IPV6_GROUP_PREFIX = 64
SUBJECT_BYTES = 16


@dataclass(frozen=True)
class ClientAddress:
    """A global client address."""

    address: ipaddress.IPv4Address | ipaddress.IPv6Address

    @property
    def group(self) -> str:
        """What per-IP state is keyed on: the IPv4 address, or the IPv6 /64 in its compressed network form."""
        if isinstance(self.address, ipaddress.IPv4Address):
            return str(self.address)
        return str(ipaddress.IPv6Network((self.address, IPV6_GROUP_PREFIX), strict=False))

    def subject(self, ip_key: bytes) -> bytes:
        """The ``rate_limits`` subject of §8.5's per-IP classes: ``HMAC-SHA-256(ip_key, "ip:" ‖ group)[:16]``."""
        if not ip_key:
            raise ValueError("ip_key is empty")
        return hmac.new(ip_key, b"ip:" + self.group.encode("ascii"), hashlib.sha256).digest()[:SUBJECT_BYTES]


def client_ip(scope: Mapping[str, Any]) -> ClientAddress | None:
    """The request's client address, or ``None`` when the peer is not a global address (or is not an address)."""
    client = scope.get("client")
    if not client:
        return None
    try:
        address = ipaddress.ip_address(str(client[0]).split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return ClientAddress(address) if address.is_global else None


def resolve_client(scope: Mapping[str, Any], *, mode: str, quiet_paths: Collection[str]) -> ClientAddress | None:
    """``client_ip``, logging ``client-ip-lost`` for a non-global caller in production outside the quiet paths."""
    found = client_ip(scope)
    if found is None and mode == "production" and scope.get("path") not in quiet_paths:
        log.error("ALERT %s", CLIENT_IP_LOST)  # the ops.alert line A2 pages on (Part 09 §9.11; M4c.3b)
    return found
