"""§7.6's rules without a socket (M4a.3; REQ-C5-13, REQ-C5-14; ADR-063): the static table, the address table, and
the one resolution that ``check`` (EP-08, EP-11) and ``send`` share."""

from __future__ import annotations

import asyncio
import socket
import threading
from collections.abc import Sequence
from ipaddress import ip_address
from typing import Any

import pytest

from es.config.brand import BRAND
from es.monitors.guarded import GuardedClient, Timeouts
from es.monitors.ssrf import (
    MAX_URL_CHARS,
    REASONS,
    SSRF_REFUSED,
    Address,
    SystemResolver,
    Target,
    allowed,
    parse_target,
    pin,
    static_check,
)
from tests.fakes.receiver import FakeResolver

DOMAIN = BRAND.registrable_domain


def fullwidth(text: str) -> str:
    """``text`` in fullwidth forms (U+FF01 to U+FF5E), dots kept: IDNA maps them back to ASCII."""
    return "".join(c if c == "." else chr(ord(c) + 0xFEE0) for c in text)


LONG = "https://hooks.example/" + "a" * (MAX_URL_CHARS - len("https://hooks.example/") + 1)

# REQ-C5-13's acceptance column, then the rest of §7.6's table and the order in which its rules apply.
STATIC = [
    (LONG, "length"),
    ("https://user:pw@hooks.example/h", "userinfo"),
    ("https://@hooks.example/h", "userinfo"),
    ("https://hooks.example:22/h", "port"),
    ("https://2130706433/h", "ip_literal"),  # decimal
    ("https://0x7f000001/h", "ip_literal"),  # hex
    ("https://0x7f.0x0.0x0.0x1/h", "ip_literal"),
    ("https://0177.0.0.1/h", "ip_literal"),  # octal
    ("https://127.0.0.1/h", "ip_literal"),
    ("https://169.254.169.254/latest/meta-data/", "ip_literal"),
    ("https://[::1]/h", "ip_literal"),  # IPv6
    ("https://[::ffff:169.254.169.254]:8443/h", "ip_literal"),
    (f"https://{fullwidth('127.0.0.1')}/h", "ip_literal"),  # fullwidth digits are ASCII digits as A-labels
    ("https://localhost/h", "host_not_allowed"),
    ("https://LocalHost./h", "host_not_allowed"),  # a trailing dot
    (f"https://{fullwidth('localhost')}/h", "host_not_allowed"),
    ("https://metadata.google.internal/computeMetadata/v1/", "host_not_allowed"),
    ("https://printer.local/h", "host_not_allowed"),
    ("https://a.localhost/h", "host_not_allowed"),
    ("https://router.home.arpa/h", "host_not_allowed"),
    (f"https://{DOMAIN}/h", "host_not_allowed"),
    (f"https://search.{DOMAIN}./h", "host_not_allowed"),
    (f"https://Search.{DOMAIN.upper()}:8443/h", "host_not_allowed"),
    ("http://hooks.example/h", "scheme"),
    ("HTTP://hooks.example/h", "scheme"),
    ("https:hooks.example/h", "scheme"),
    ("//hooks.example/h", "scheme"),
    ("ftp://hooks.example/h", "scheme"),
    ("https://hooks.example:443/h#frag", "host_syntax"),
    ("https://hooks/h", "host_syntax"),
    ("https://a..example/h", "host_syntax"),
    ("https://a_b.example/h", "host_syntax"),
    ("https://-a.example/h", "host_syntax"),
    ("https://hooks.example/a b", "host_syntax"),
    ("https://hooks.example\\x/h", "host_syntax"),
    ("https:///h", "host_syntax"),
    ("https://hooks.example:1023/h", "port"),
    ("https://hooks.example:65536/h", "port"),
    ("https://hooks.example:0x50/h", "port"),
    ("https://hooks.example:80/h", "port"),
    # first failure wins, in the table's order
    ("http://hooks.example/" + "a" * MAX_URL_CHARS, "length"),
    ("http://user@127.0.0.1:22/", "scheme"),
    ("https://user@127.0.0.1:22/", "userinfo"),
    ("https://127.0.0.1:22/", "port"),
    ("https://[::1]:22/", "port"),
    ("https://localhost.0x1/h", "ip_literal"),
    ("https://localhost/h#f", "host_not_allowed"),
    ("https://a_b.internal/h", "host_not_allowed"),  # a name with no A-label form is still checked by name first
    ("https://hooks.example../h", "host_syntax"),
]
PASSING = [
    ("https://hooks.example/h", Target("hooks.example", 443, "/h")),
    ("HTTPS://Hooks.Example:8443?q=1", Target("hooks.example", 8443, "/?q=1")),
    ("https://hooks.example./h", Target("hooks.example", 443, "/h")),  # a trailing dot is dropped, not refused
    ("https://hooks.example:443", Target("hooks.example", 443, "/")),
    ("https://hooks.example:1024/a/b?c=d&e", Target("hooks.example", 1024, "/a/b?c=d&e")),
    ("https://hooks.example:65535/h", Target("hooks.example", 65535, "/h")),
    ("https://bücher.example/h", Target("xn--bcher-kva.example", 443, "/h")),
    ("https://faß.example/h", Target("xn--fa-hia.example", 443, "/h")),  # IDNA 2008: not 2003's "fass.example"
    ("https://hooks\u3002example/h", Target("hooks.example", 443, "/h")),  # UTS #46 maps the ideographic full stop
    (f"https://{DOMAIN}.example/h", Target(f"{DOMAIN}.example", 443, "/h")),
    ("https://hooks.example/" + "a" * (MAX_URL_CHARS - 22), Target("hooks.example", 443, "/" + "a" * 2026)),
]


@pytest.mark.parametrize(("url", "code"), STATIC)
def test_the_static_table(url: str, code: str) -> None:
    """REQ-C5-13: each row with its reason code; the first failure wins."""
    assert code in REASONS
    assert parse_target(url) == code
    assert static_check(url) == code


@pytest.mark.parametrize(("url", "target"), PASSING)
def test_urls_that_pass_and_what_the_client_connects_from(url: str, target: Target) -> None:
    assert parse_target(url) == target and static_check(url) is None
    assert target.host_header == (target.host if target.port == 443 else f"{target.host}:{target.port}")


# §7.6's address table, row by row (REQ-C5-14).
ADDRESSES = [
    ("8.8.8.8", True),
    ("2606:4700:4700::1111", True),
    ("127.0.0.1", False),
    ("10.0.0.1", False),
    ("0.0.0.0", False),  # noqa: S104 -- an address under test, not a bind
    ("169.254.169.254", False),
    ("100.64.0.1", False),
    ("198.18.0.1", False),
    ("192.0.2.1", False),
    ("240.0.0.1", False),
    ("224.0.0.1", False),
    ("::ffff:8.8.8.8", False),
    ("::ffff:127.0.0.1", False),
    ("::127.0.0.1", False),
    ("64:ff9b::7f00:1", False),
    ("64:ff9b:1::1", False),
    ("2002:7f00:1::1", False),
    ("2001::1", False),
    ("ff02::1", False),
    ("fe80::1", False),
    ("fc00::1", False),
    ("fd20:ce::254", False),
    ("::1", False),
]


@pytest.mark.parametrize(("address", "expected"), ADDRESSES)
def test_the_address_table(address: str, expected: bool) -> None:
    assert allowed(ip_address(address)) is expected


@pytest.mark.parametrize("address", ["224.0.0.1", "ff02::1", "::ffff:8.8.8.8", "::127.0.0.1", "64:ff9b::7f00:1"])
def test_is_global_alone_is_not_enough(address: str) -> None:
    """§7.6's note: these are ``is_global``, so the multicast, mapped and NAT64 clauses are what refuse them."""
    assert ip_address(address).is_global and not allowed(ip_address(address))


def _check(resolver: FakeResolver, url: str = "https://hooks.example/h", **timeouts: float) -> str | None:
    return asyncio.run(GuardedClient(resolver, timeouts=Timeouts(**timeouts)).check(url))


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (["8.8.8.8"], None),
        (["8.8.4.4", "2606:4700:4700::1111"], None),
        (["2606:4700:4700::1111"], SSRF_REFUSED),  # a name with no IPv4 address
        ([], SSRF_REFUSED),
        (["8.8.8.8", "10.0.0.1"], SSRF_REFUSED),  # any address failing `allowed`
        (["8.8.8.8", "::ffff:127.0.0.1"], SSRF_REFUSED),
        (["169.254.169.254"], SSRF_REFUSED),
        (["127.0.0.1"], SSRF_REFUSED),
        (["8.8.8.8", "64:ff9b::a9fe:a9fe"], SSRF_REFUSED),
    ],
)
def test_the_one_resolution(answer: list[str], code: str | None) -> None:
    resolver = FakeResolver({"hooks.example": answer})
    assert _check(resolver) == code
    assert [c.inputs for c in resolver.calls] == [{"host": "hooks.example", "port": 443}]


def test_a_static_refusal_resolves_nothing_and_a_failed_or_slow_lookup_is_refused() -> None:
    resolver = FakeResolver(default=["8.8.8.8"])
    assert _check(resolver, "https://hooks.example:22/h") == "port" and resolver.calls == []
    assert _check(FakeResolver()) == SSRF_REFUSED  # no such name

    class Slow(FakeResolver):
        async def resolve(self, host: str, port: int) -> Sequence[Address]:
            await asyncio.sleep(5)
            return await super().resolve(host, port)

    assert _check(Slow(default=["8.8.8.8"]), resolve_s=0.05) == SSRF_REFUSED


def test_pin_gives_the_first_ipv4_address() -> None:
    resolver = FakeResolver({"hooks.example": ["2606:4700:4700::1111", "8.8.4.4", "8.8.8.8"]})
    pinned = asyncio.run(pin(Target("hooks.example", 8443, "/"), resolver))
    assert pinned == ip_address("8.8.4.4") and resolver.calls[0].inputs["port"] == 8443


def test_the_system_resolver_asks_once_for_a_and_aaaa() -> None:
    """Over the loopback name the socket guard admits: every address of both families, as ``ip_address`` values, from
    one lookup on the resolver's own threads (not the event loop's shared pool)."""
    seen: list[tuple[tuple[object, ...], dict[str, object], str]] = []
    original = socket.getaddrinfo

    def recording(*args: Any, **kwargs: Any) -> Any:
        seen.append((args, kwargs, threading.current_thread().name))
        return original(*args, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket, "getaddrinfo", recording)
        found = asyncio.run(SystemResolver().resolve("localhost", 443))
    assert [(a, k) for a, k, _ in seen] == [(("localhost", 443), {"type": socket.SOCK_STREAM})]  # no family: both
    assert seen[0][2].startswith("es-ssrf-resolve")
    assert found and all(a.is_loopback for a in found)


def test_a_slow_lookup_holds_one_resolver_thread_and_a_full_pool_refuses_at_once() -> None:
    """``pin``'s 2 s ends the wait but not the thread. A lookup that outlives it keeps its thread until the system
    resolver answers; with every thread held, the next lookup fails at once (a refusal), and a freed thread serves
    again."""
    release = threading.Event()
    original = socket.getaddrinfo

    def slow(*args: Any, **kwargs: Any) -> Any:
        if args[0] == "slow.example":
            release.wait(10)
            raise socket.gaierror("no answer")
        return original(*args, **kwargs)

    async def scenario(resolver: SystemResolver) -> tuple[object, ...]:
        slow_pin = await pin(Target("slow.example", 443, "/"), resolver, timeout_s=0.05)
        started = asyncio.get_running_loop().time()
        with pytest.raises(OSError, match="busy"):
            await resolver.resolve("localhost", 443)
        busy_s = asyncio.get_running_loop().time() - started
        release.set()
        for _ in range(200):  # the held thread returns, and its slot with it
            try:
                return slow_pin, busy_s, await resolver.resolve("localhost", 443)
            except OSError:
                await asyncio.sleep(0.01)
        raise AssertionError("the resolver thread was never freed")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket, "getaddrinfo", slow)
        slow_pin, busy_s, after = asyncio.run(scenario(SystemResolver(threads=1)))
    assert slow_pin is None
    assert isinstance(busy_s, float) and busy_s < 0.5
    assert isinstance(after, list) and after and all(a.is_loopback for a in after)
