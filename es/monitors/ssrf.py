"""The SSRF guard's rules (spec Part 07 §7.6; REQ-C5-13, REQ-C5-14; I-16; ADR-063): the static URL rules, ``allowed``
and the one resolution. ``es.monitors.guarded`` is the client that applies them before it connects.

- **Static rules** (``parse_target``, ``static_check``) run in §7.6's table order and the first failure wins, each with
  its reason code. The URL is parsed here once, by hand, and the client connects from that parse (the host as IDNA
  A-labels without a trailing dot, the port, the path and query), so what is checked is what is used.
- **Resolution** (``pin``): A and AAAA in one lookup, at most 2 s. The answer is refused when it holds no IPv4 address
  or any address fails ``allowed``; otherwise the first IPv4 address is the one the client connects to. A failed or
  slow lookup is a refusal too. The reason code of any resolution refusal is ``ssrf_refused``.
"""

from __future__ import annotations

import asyncio
import re
import socket
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from typing import Final, Protocol

import httpx
import idna

from es.config.brand import BRAND

__all__ = [
    "MAX_URL_CHARS",
    "REASONS",
    "REFUSED_V6",
    "RESOLVER_THREADS",
    "RESOLVE_TIMEOUT_S",
    "SSRF_REFUSED",
    "Address",
    "Policy",
    "Resolver",
    "SystemResolver",
    "Target",
    "allowed",
    "parse_target",
    "pin",
    "static_check",
]

type Address = IPv4Address | IPv6Address
type Policy = Callable[[Address], bool]

MAX_URL_CHARS: Final = 2048
RESOLVE_TIMEOUT_S: Final = 2.0
RESOLVER_THREADS: Final = 8
SSRF_REFUSED: Final = "ssrf_refused"
REASONS: Final = ("length", "scheme", "userinfo", "port", "ip_literal", "host_not_allowed", "host_syntax")

REFUSED_V6 = [ip_network(n) for n in ("::/96", "64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")]

_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_REFUSED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", f".{BRAND.registrable_domain}")
_REFUSED_NAMES = frozenset({"localhost", BRAND.registrable_domain})


def allowed(ip: Address) -> bool:
    """§7.6's address rule, as the spec gives it (``is_global`` alone admits multicast, mapped and NAT64 forms)."""
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    if isinstance(ip, IPv6Address):  # the spec's `ip.version == 6`, in a form the type checker reads
        return ip.ipv4_mapped is None and not any(ip in net for net in REFUSED_V6)
    return True


@dataclass(frozen=True, slots=True)
class Target:
    """A URL that passed the static rules: its host as IDNA A-labels without a trailing dot, its port, and the request
    target (path and query; ``/`` when the URL has none)."""

    host: str
    port: int
    target: str

    @property
    def host_header(self) -> str:
        return self.host if self.port == 443 else f"{self.host}:{self.port}"


def _port(text: str) -> int | None:
    """The port of an authority's ``:<port>`` part (443 when absent), or None when §7.6 refuses it."""
    if not text:
        return 443
    if not (text.isascii() and text.isdigit()):
        return None
    port = int(text)
    return port if port == 443 or 1024 <= port <= 65535 else None


def _last_label_numeric(host: str) -> bool:
    """§7.6's IP-literal test: a last label that is all digits or starts with ``0x``."""
    last = host.removesuffix(".").rpartition(".")[2]
    return (last.isascii() and last.isdigit()) or last.startswith("0x")


def _a_labels(host: str) -> str | None:
    """``host`` as IDNA A-labels (IDNA 2008 with UTS #46 mapping, non-transitional, so ``ß`` stays itself and
    full-width forms fold), lowercased, without one trailing dot; None when it has no such form."""
    try:
        encoded = idna.encode(host, uts46=True).decode("ascii").lower()
    except UnicodeError:  # idna.IDNAError is a UnicodeError
        return None
    return encoded.removesuffix(".")


def parse_target(url: str) -> Target | str:  # noqa: PLR0911 -- one return per rule, in §7.6's order
    """§7.6's static rules over ``url``: its ``Target``, or the reason code of the first rule it fails."""
    if len(url) > MAX_URL_CHARS:
        return "length"
    scheme = _SCHEME.match(url)
    if scheme is None or scheme.group(1).lower() != "https" or not url[scheme.end() :].startswith("//"):
        return "scheme"
    rest = url[scheme.end() + 2 :]
    end = min((i for i in (rest.find(c) for c in "/?#") if i >= 0), default=len(rest))
    authority, tail = rest[:end], rest[end:]
    if "@" in authority:
        return "userinfo"
    if authority.startswith("["):  # an IPv6 literal, whatever follows it
        close = authority.find("]")
        port_text = authority[close + 1 :].removeprefix(":") if close >= 0 else ""
        return "port" if _port(port_text) is None else "ip_literal"
    raw, _, port_text = authority.partition(":")
    port = _port(port_text)
    if port is None:
        return "port"
    raw = raw.lower()
    host = _a_labels(raw)
    if _last_label_numeric(raw) or (host is not None and _last_label_numeric(host)):
        return "ip_literal"
    named = host if host is not None else (raw.removesuffix(".") if raw.isascii() else None)
    if named is not None and (named in _REFUSED_NAMES or named.endswith(_REFUSED_SUFFIXES)):
        return "host_not_allowed"
    labels = host.split(".") if host else []
    if (
        host is None
        or len(host) > 253
        or len(labels) < 2
        or not all(_LABEL.fullmatch(label) for label in labels)
        or "#" in tail
        or any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url)
    ):
        return "host_syntax"
    found = Target(host, port, tail if tail.startswith("/") else "/" + tail)
    try:  # the rest of the URL parses as the client will build it (O1)
        httpx.URL(f"https://{found.host_header}{found.target}")
    except httpx.InvalidURL:
        return "host_syntax"
    return found


def static_check(url: str) -> str | None:
    """The static rules alone (§7.6, "before every attempt"): None, or the code of the first rule ``url`` fails."""
    target = parse_target(url)
    return target if isinstance(target, str) else None


class Resolver(Protocol):
    async def resolve(self, host: str, port: int) -> Sequence[Address]:
        """Every A and AAAA address of ``host``, in the order they came; raises ``OSError`` when the lookup fails."""
        ...


class SystemResolver:
    """The production resolver: one ``getaddrinfo`` for TCP, which asks for A and AAAA together, on threads of its own.

    ``pin``'s timeout ends the wait, not a lookup already running in a thread, so a slow name keeps one of these threads
    until the system resolver gives up, never a thread of the event loop's shared pool (which the database driver uses
    too). When every thread is busy the lookup fails at once, which ``pin`` reads as a refusal."""

    def __init__(self, threads: int = RESOLVER_THREADS) -> None:
        self._slots = threading.BoundedSemaphore(threads)
        self._threads = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="es-ssrf-resolve")

    async def resolve(self, host: str, port: int) -> Sequence[Address]:
        if not self._slots.acquire(blocking=False):
            raise OSError("every resolver thread is busy")
        try:
            lookup = self._threads.submit(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
        except RuntimeError as exc:  # the pool was shut down
            self._slots.release()
            raise OSError("the resolver is closed") from exc
        lookup.add_done_callback(lambda _: self._slots.release())  # once: when it finishes or is cancelled unstarted
        infos = await asyncio.wrap_future(lookup)
        return [ip_address(info[4][0]) for info in infos if info[0] in (socket.AF_INET, socket.AF_INET6)]


async def pin(
    target: Target, resolver: Resolver, policy: Policy = allowed, timeout_s: float = RESOLVE_TIMEOUT_S
) -> IPv4Address | None:
    """§7.6 step 1: one resolution of ``target.host``. The first IPv4 address, or None (``ssrf_refused``) when the
    lookup fails or takes longer than ``timeout_s``, gives no IPv4 address, or gives any address ``policy`` refuses."""
    try:
        async with asyncio.timeout(timeout_s):
            addresses = await resolver.resolve(target.host, target.port)
    except TimeoutError, OSError, UnicodeError:
        return None
    if not addresses or not all(policy(a) for a in addresses):
        return None
    return next((a for a in addresses if isinstance(a, IPv4Address)), None)
