"""The guarded client (spec Part 07 §7.6; Part 09 §9.7's webhook row; REQ-C5-13, REQ-C5-14; I-16; ADR-063): the one
client that sends webhooks and pings, in the API and the worker, and the only one that may reach a host outside the
pinned list. It is also the URL guard of EP-08 and EP-11 (``check``).

- ``check(url)``: the static rules, then the one resolution. None, or the reason code (``ssrf_refused`` for a
  resolution refusal); never an address.
- ``send(url, body, headers)``: the static rules and the resolution again, then one ``POST`` to the first IPv4 address
  itself, with SNI, certificate verification (the system CA bundle) and ``Host`` on the hostname. The URL the
  transport is given names the address, so nothing resolves the name a second time. Each send builds its own
  ``httpx`` transport (``trust_env`` off, HTTP/1.1, no keep-alive, no retry) and closes it, so no connection outlives
  a send; a transport never follows a redirect and adds no header of its own beyond ``Host`` and ``Content-Length``.
  At most 64 KiB of the answer is read. The result keeps §7.5's code, the status and ``Retry-After``, never a body or
  an address.
- ``LoopbackSeam`` is the test seam: the policy admits loopback addresses only and the trust store is the test CA, so a
  test reaches the loopback receiver. No production call site passes one (``tests/unit/test_guarded_client.py``), and
  the client refuses one outside ``ES_MODE=test``.
- ``ES_MODE=drill`` (Part 09 §9.10): ``check`` and ``send`` refuse (``RealClientRefusedError``), so a drill sends no
  webhook and resolves no receiver.
"""

from __future__ import annotations

import asyncio
import os
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Final

import httpx

from es.monitors.ssrf import SSRF_REFUSED, Address, Policy, Resolver, SystemResolver, Target, allowed, parse_target, pin
from es.vendors.factory import RealClientRefusedError

__all__ = ["DELIVERY_HEADERS", "MAX_RESPONSE_BYTES", "GuardedClient", "LoopbackSeam", "SendResult", "Timeouts"]

# Part 01 §1.12.5: the only headers a send carries besides Host and Content-Length. Lower case, as httpx keeps them.
DELIVERY_HEADERS: Final = frozenset(
    {"content-type", "user-agent", "episteme-event", "episteme-delivery-id", "episteme-signature"}
)
MAX_RESPONSE_BYTES: Final = 64 * 1024  # §7.3 "Delivery timeouts": a response body read ≤ 64 KiB
TIMEOUT, CONNECT, TLS, REDIRECT = "timeout", "connect", "tls", "redirect"  # §7.5's fixed failure codes


@dataclass(frozen=True, slots=True)
class Timeouts:
    """§7.3 "Delivery timeouts" (connect 5 s, 10 s in all, the ping's limit too) and §7.6's 2 s lookup, which counts
    within the total."""

    connect_s: float = 5.0
    total_s: float = 10.0
    resolve_s: float = 2.0


@dataclass(frozen=True, slots=True)
class SendResult:
    """One attempt's outcome: ``code`` is None on a 2xx, else §7.5's failure code (``timeout``, ``connect``, ``tls``,
    ``redirect``, ``http_<status>``, ``ssrf_refused``). ``read_bytes``: how much of the body was read, then dropped."""

    code: str | None
    status: int | None = None
    retry_after: str | None = None
    read_bytes: int = 0

    @property
    def ok(self) -> bool:
        return self.code is None


@dataclass(frozen=True, slots=True)
class LoopbackSeam:
    """The test seam (ADR-063): only loopback addresses pass, and ``trust`` (the test CA) replaces the system bundle."""

    trust: ssl.SSLContext


def _loopback_only(ip: Address) -> bool:
    return ip.is_loopback


def _status_code(status: int) -> str | None:
    if 200 <= status < 300:
        return None
    return REDIRECT if 300 <= status < 400 else f"http_{status}"


def _tls_failure(exc: BaseException) -> bool:
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, ssl.SSLError):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


async def _read_capped(response: httpx.Response) -> int:
    """Read and drop the body up to ``MAX_RESPONSE_BYTES``, then stop: the connection closes unread. The transport
    takes the socket in blocks of up to 64 KiB, so the block that crosses the cap may take the rest of itself off the
    socket too; nothing past the cap is kept or counted, and nothing more is read."""
    read = 0
    async for chunk in response.aiter_raw():
        read = min(read + len(chunk), MAX_RESPONSE_BYTES)
        if read == MAX_RESPONSE_BYTES:
            break
    return read


class GuardedClient:
    """§7.6's client. ``resolver`` defaults to the system's; ``timeouts`` to §7.3's; ``seam`` is for tests only."""

    def __init__(
        self, resolver: Resolver | None = None, *, timeouts: Timeouts | None = None, seam: LoopbackSeam | None = None
    ) -> None:
        if seam is not None and os.environ.get("ES_MODE", "").strip() != "test":
            raise RuntimeError("the loopback seam exists for tests only (ES_MODE=test)")
        self._resolver = resolver or SystemResolver()
        self._timeouts = timeouts or Timeouts()
        self._seam = seam
        self._drill = os.environ.get("ES_MODE", "").strip() == "drill"  # Part 09 §9.10: no webhook in a drill
        self._policy: Policy = allowed if seam is None else _loopback_only

    @cached_property
    def _tls(self) -> ssl.SSLContext:
        return self._seam.trust if self._seam is not None else ssl.create_default_context()

    def _refuse_in_drill(self) -> None:
        if self._drill:
            raise RealClientRefusedError("webhook: no outbound call in ES_MODE=drill (Part 09 §9.10)")

    async def check(self, url: str) -> str | None:
        """EP-08 and EP-11 (§7.4's guard): None when ``url`` may be stored, else its reason code."""
        self._refuse_in_drill()
        target = parse_target(url)
        if isinstance(target, str):
            return target
        address = await pin(target, self._resolver, self._policy, self._timeouts.resolve_s)
        return None if address is not None else SSRF_REFUSED

    async def send(self, url: str, body: bytes, headers: Mapping[str, str]) -> SendResult:
        """One ``POST`` of ``body`` to ``url`` with exactly ``headers`` (names from §1.12.5's set; anything else is a
        ``ValueError`` before anything is sent)."""
        self._refuse_in_drill()
        extra = sorted({name.lower() for name in headers} - DELIVERY_HEADERS)
        if extra:
            raise ValueError(f"not a delivery header: {', '.join(extra)}")
        deadline = asyncio.get_running_loop().time() + self._timeouts.total_s
        target = parse_target(url)
        if isinstance(target, str):
            return SendResult(SSRF_REFUSED)
        try:
            async with asyncio.timeout_at(deadline):
                address = await pin(target, self._resolver, self._policy, self._timeouts.resolve_s)
        except TimeoutError:
            return SendResult(TIMEOUT)
        if address is None:
            return SendResult(SSRF_REFUSED)
        return await self._post(target, str(address), body, headers, deadline)

    async def _post(
        self, target: Target, address: str, body: bytes, headers: Mapping[str, str], deadline: float
    ) -> SendResult:
        timeouts = httpx.Timeout(self._timeouts.total_s, connect=self._timeouts.connect_s)
        request = httpx.Request(
            "POST", httpx.URL(f"https://{address}:{target.port}{target.target}"),
            headers={"Host": target.host_header, **headers}, content=body,
            extensions={"sni_hostname": target.host, "timeout": timeouts.as_dict()},
        )  # fmt: skip
        transport = httpx.AsyncHTTPTransport(
            verify=self._tls, trust_env=False, http1=True, http2=False, retries=0,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
        )  # fmt: skip
        async with transport:
            try:
                async with asyncio.timeout_at(deadline):
                    response = await transport.handle_async_request(request)
            except TimeoutError, httpx.TimeoutException:
                return SendResult(TIMEOUT)
            except httpx.TransportError as exc:
                return SendResult(TLS if _tls_failure(exc) else CONNECT)
            read = 0
            try:  # the answer is the status: a body that is slow or cut off changes nothing (§1.12.5)
                async with asyncio.timeout_at(deadline):
                    read = await _read_capped(response)
            except TimeoutError, httpx.TransportError:
                pass
            finally:
                await response.aclose()
        status = response.status_code
        return SendResult(_status_code(status), status, response.headers.get("retry-after"), read)
