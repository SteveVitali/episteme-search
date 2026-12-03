"""The host-pinned client primitive (spec Part 09 §9.7: "Each application client refuses any other host"; I-16).

This is the one place an outbound HTTP client is bound to its hosts. A ``HostPin`` names the origins (scheme, host,
port) a client may reach; ``pinned_client`` and ``pinned_async_client`` build an ``httpx`` client whose transport
checks every request against the pin before anything is sent, redirects included (each hop is a new request through
the same transport). The environment cannot widen the pin: ``trust_env`` is off, so no proxy variable, ``.netrc`` or
CA override applies, and a caller cannot pass its own transport or mounts.

The CC-NEWS reader (Part 04 §4.3, §4.4) is the first pinned client. Later clients (Voyage at M1.5, then Claude and
GitHub) are built on this primitive; the webhook client is not (it goes through Part 07 §7.6's SSRF guard instead).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import httpx

__all__ = [
    "HostNotPinnedError",
    "HostPin",
    "Origin",
    "is_loopback",
    "pinned_async_client",
    "pinned_client",
]

_DEFAULT_PORTS = {"https": 443, "http": 80}


class HostNotPinnedError(RuntimeError):
    """A request named an origin its client is not pinned to. Never an ``httpx`` error, so no retry swallows it."""


def is_loopback(host: str) -> bool:
    """A loopback IP literal or ``localhost``."""
    name = host.strip("[]").lower()
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class Origin:
    scheme: str
    host: str
    port: int

    def __str__(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"


def _origin(url: httpx.URL) -> Origin:
    scheme = url.scheme.lower()
    port = url.port if url.port is not None else _DEFAULT_PORTS.get(scheme, -1)
    return Origin(scheme, url.host.lower().rstrip("."), port)


@dataclass(frozen=True, slots=True)
class HostPin:
    """The origins one client may reach. Public hosts are ``https`` only; plain ``http`` is allowed only to a loopback
    origin (the test-mode fixture server)."""

    name: str
    origins: frozenset[Origin]

    @classmethod
    def https(cls, name: str, hosts: Iterable[str]) -> HostPin:
        origins = frozenset(Origin("https", h.lower().rstrip("."), 443) for h in hosts)
        if not origins:
            raise ValueError(f"pin {name!r}: no host")
        return cls(name, origins)

    @classmethod
    def loopback(cls, name: str, base_url: str) -> HostPin:
        """A pin to one loopback origin, for a fixture server in test mode. Refuses any other host."""
        origin = _origin(httpx.URL(base_url))
        if not is_loopback(origin.host) or origin.scheme not in _DEFAULT_PORTS:
            raise HostNotPinnedError(f"pin {name!r}: test mode reaches only a loopback origin, not {origin}")
        return cls(name, frozenset({origin}))

    def check(self, url: httpx.URL) -> None:
        origin = _origin(url)
        if origin not in self.origins:
            raise HostNotPinnedError(f"client {self.name!r} is pinned to {self.describe()}; refused {origin}")
        if origin.scheme != "https" and not is_loopback(origin.host):  # unreachable through the constructors
            raise HostNotPinnedError(f"client {self.name!r}: plain http only to loopback; refused {origin}")

    def describe(self) -> str:
        return ", ".join(sorted(str(o) for o in self.origins))


class _PinnedTransport(httpx.BaseTransport):
    def __init__(self, pin: HostPin, inner: httpx.BaseTransport) -> None:
        self._pin = pin
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self._pin.check(request.url)
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


class _AsyncPinnedTransport(httpx.AsyncBaseTransport):
    def __init__(self, pin: HostPin, inner: httpx.AsyncBaseTransport) -> None:
        self._pin = pin
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self._pin.check(request.url)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


_REFUSED_KWARGS = frozenset({"transport", "mounts", "proxy", "trust_env", "verify", "cert"})


def _kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    refused = sorted(_REFUSED_KWARGS & kwargs.keys())
    if refused:
        raise TypeError(f"a pinned client sets its own {', '.join(refused)}")
    return {**kwargs, "trust_env": False}


def pinned_client(pin: HostPin, *, inner: httpx.BaseTransport | None = None, **kwargs: Any) -> httpx.Client:
    """An ``httpx.Client`` that reaches only ``pin``'s origins. ``inner`` is the transport behind the check (tests pass
    an ``httpx.MockTransport``); it defaults to the standard one, with TLS verification on and no environment."""
    transport = _PinnedTransport(pin, inner or httpx.HTTPTransport(trust_env=False))
    return httpx.Client(transport=transport, **_kwargs(kwargs))


def pinned_async_client(
    pin: HostPin, *, inner: httpx.AsyncBaseTransport | None = None, **kwargs: Any
) -> httpx.AsyncClient:
    """The async form of ``pinned_client``."""
    transport = _AsyncPinnedTransport(pin, inner or httpx.AsyncHTTPTransport(trust_env=False))
    return httpx.AsyncClient(transport=transport, **_kwargs(kwargs))
