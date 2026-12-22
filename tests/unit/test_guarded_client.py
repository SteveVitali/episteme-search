"""§7.6's guarded client against the loopback receiver (M4a.3; REQ-C5-13, REQ-C5-14; I-5, I-16; ADR-063): the pinned
connect with SNI and certificate checks on the hostname, rebinding, proxies, redirects, the 64 KiB read, no reuse, the
header set, §7.5's codes, and the one address policy of production."""

from __future__ import annotations

import ast
import asyncio
import socket
import ssl
import time
from collections.abc import Iterator
from typing import Any

import pytest
import trustme

from es.monitors.guarded import DELIVERY_HEADERS, MAX_RESPONSE_BYTES, GuardedClient, LoopbackSeam, SendResult, Timeouts
from es.monitors.ports import MonitorPorts
from es.monitors.ssrf import SSRF_REFUSED, allowed
from tests.fakes.receiver import METADATA_REDIRECT, Answer, FakeResolver, RebindingResolver, Receiver
from tests.lint.harness import iter_python_files
from tests.support.netguard import SocketBlockedError
from tests.support.pins import REPO_ROOT
from tests.unit.test_ssrf import STATIC

HOST = "hooks.test"
HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "receiver-under-test/1",
    "Episteme-Event": "monitor.ping",
    "Episteme-Delivery-Id": "dlv_01a23269-bc40-7628-a4e3-01fa89ac8e87",
    "Episteme-Signature": "t=1796142120,v1=00",
}


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    with Receiver([HOST]) as running:
        yield running


def loopback(receiver: Receiver, resolver: FakeResolver | None = None, **timeouts: float) -> GuardedClient:
    """The client through the test seam: ``HOST`` resolves to 127.0.0.1, and the receiver's CA is trusted."""
    resolver = resolver or FakeResolver({HOST: ["127.0.0.1"]})
    return GuardedClient(resolver, timeouts=Timeouts(**timeouts), seam=LoopbackSeam(receiver.trust()))


def send(client: GuardedClient, url: str, headers: dict[str, str] = HEADERS) -> SendResult:
    return asyncio.run(client.send(url, b'{"type":"monitor.ping"}', headers))


def hook(receiver: Receiver, path: str = "/hook") -> str:
    return f"https://{HOST}:{receiver.port}{path}"


def delivered(receiver: Receiver) -> list[dict[str, Any]]:
    return [dict(c.inputs) for c in receiver.calls_to("deliver")]


def test_the_pinned_connect_checks_sni_and_the_certificate_on_the_hostname(receiver: Receiver) -> None:
    resolver = FakeResolver({HOST: ["127.0.0.1"]})
    result = send(loopback(receiver, resolver), hook(receiver, "/hook?x=1"))
    assert result == SendResult(None, 200, None, 0) and result.ok
    [got] = delivered(receiver)
    assert got["path"] == "/hook?x=1" and dict(got["headers"])["Host"] == f"{HOST}:{receiver.port}"
    assert receiver.sni == [HOST] and receiver.connections == 1
    assert [c.inputs for c in resolver.calls] == [{"host": HOST, "port": receiver.port}]


def test_a_certificate_for_another_name_or_from_an_unknown_ca_is_tls() -> None:
    with Receiver(["other.test"]) as other:
        assert send(loopback(other), hook(other)) == SendResult("tls")
        assert delivered(other) == [] and other.sni == [HOST]  # SNI named the hostname; the name did not match
    stranger = ssl.create_default_context()
    trustme.CA().configure_trust(stranger)
    with Receiver([HOST]) as running:
        client = GuardedClient(FakeResolver({HOST: ["127.0.0.1"]}), seam=LoopbackSeam(stranger))
        assert send(client, hook(running)) == SendResult("tls") and delivered(running) == []


def test_exactly_the_named_headers_are_sent_and_no_other_name_is_accepted(receiver: Receiver) -> None:
    assert send(loopback(receiver), hook(receiver)).ok
    [got] = delivered(receiver)
    assert {name.lower() for name, _ in got["headers"]} == DELIVERY_HEADERS | {"host", "content-length"}
    assert got["body"] == b'{"type":"monitor.ping"}'
    resolver = FakeResolver({HOST: ["127.0.0.1"]})
    for name in ("Cookie", "Metadata-Flavor", "Host", "Authorization", "X-Forwarded-For"):
        with pytest.raises(ValueError, match="not a delivery header"):
            send(loopback(receiver, resolver), hook(receiver), {**HEADERS, name: "1"})
    assert resolver.calls == [] and receiver.connections == 1


def test_a_redirect_to_the_metadata_address_is_returned_and_never_followed(receiver: Receiver) -> None:
    receiver.script(Answer(302, {"Location": METADATA_REDIRECT}))
    result = send(loopback(receiver), hook(receiver))
    assert (result.code, result.status) == ("redirect", 302)
    assert len(delivered(receiver)) == 1 and receiver.connections == 1  # a follow would reach the socket guard


def test_a_response_over_64_kib_is_cut(receiver: Receiver) -> None:
    receiver.script(Answer(200, endless=True), Answer(201, body=b"x" * 10))
    started = time.monotonic()
    endless = send(loopback(receiver), hook(receiver))
    assert endless.ok and endless.read_bytes == MAX_RESPONSE_BYTES and time.monotonic() - started < 5
    assert send(loopback(receiver), hook(receiver)) == SendResult(None, 201, None, 10)


def test_no_connection_is_reused(receiver: Receiver) -> None:
    client = loopback(receiver)
    assert send(client, hook(receiver)).ok and send(client, hook(receiver)).ok
    assert len(delivered(receiver)) == 2 and receiver.connections == 2


def test_proxy_variables_have_no_effect(receiver: Receiver, monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as proxy:
        proxy.bind(("127.0.0.1", 0))
        proxy.listen()
        proxy.setblocking(False)
        address = f"http://127.0.0.1:{proxy.getsockname()[1]}"
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, address)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        assert send(loopback(receiver), hook(receiver)).ok
        with pytest.raises(BlockingIOError):
            proxy.accept()  # nothing ever connected to the proxy
    assert len(delivered(receiver)) == 1


def test_a_rebinding_name_cannot_make_the_client_connect_to_a_refused_address(
    receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Public when EP-08 checks it, loopback when a delivery is sent: refused at send, nothing sent. And inside one send
    the name is resolved once; the connection is made to that address, with no second lookup by the HTTP stack."""
    production = GuardedClient(RebindingResolver(HOST, ["8.8.8.8"], ["127.0.0.1"]))
    assert asyncio.run(production.check(hook(receiver))) is None
    assert send(production, hook(receiver)) == SendResult(SSRF_REFUSED) and receiver.connections == 0

    names: list[object] = []
    original = socket.getaddrinfo

    def recording(host: Any, *args: Any, **kwargs: Any) -> Any:
        names.append(host)
        return original(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", recording)
    resolver = RebindingResolver(HOST, ["127.0.0.1"], ["169.254.169.254"])
    client = loopback(receiver, resolver)
    assert send(client, hook(receiver)).ok and len(resolver.calls) == 1 and names == []  # no lookup but the guard's
    assert send(client, hook(receiver)) == SendResult(SSRF_REFUSED) and receiver.connections == 1


@pytest.mark.parametrize("url", [u for u, _ in STATIC])
def test_send_runs_the_static_rules_first_and_sends_nothing(url: str) -> None:
    """The check M4a.4 makes before every attempt: each row of the static table is ``ssrf_refused`` at send."""
    resolver = FakeResolver(default=["127.0.0.1"])
    assert send(GuardedClient(resolver), url) == SendResult(SSRF_REFUSED) and resolver.calls == []


def test_statuses_and_failures_map_to_the_codes_of_section_7_5(receiver: Receiver) -> None:
    receiver.script(Answer(204), Answer(410), Answer(500), Answer(429, {"Retry-After": "120"}), Answer(301))
    results = [send(loopback(receiver), hook(receiver)) for _ in range(5)]
    assert [(r.code, r.status) for r in results] == [
        (None, 204), ("http_410", 410), ("http_500", 500), ("http_429", 429), ("redirect", 301)
    ]  # fmt: skip
    assert results[3].retry_after == "120"
    receiver.script(Answer(200, hold_s=2))
    started = time.monotonic()
    assert send(loopback(receiver, total_s=0.3), hook(receiver)) == SendResult("timeout")
    assert time.monotonic() - started < 1.5
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    assert send(loopback(receiver), f"https://{HOST}:{port}/hook") == SendResult("connect")


def test_a_connect_that_never_completes_its_handshake_is_a_timeout_at_the_connect_limit() -> None:
    """§7.3's 5 s connect limit, here 0.2 s: a listener that takes the connection but never answers the ClientHello."""
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        port = silent.getsockname()[1]
        client = GuardedClient(
            FakeResolver({HOST: ["127.0.0.1"]}),
            timeouts=Timeouts(connect_s=0.2, total_s=10.0),
            seam=LoopbackSeam(ssl.create_default_context()),
        )
        started = time.monotonic()
        assert send(client, f"https://{HOST}:{port}/hook") == SendResult("timeout")
    assert time.monotonic() - started < 2


def test_the_connection_goes_to_the_first_ipv4_address_of_the_answer(receiver: Receiver) -> None:
    """§7.6 step 2: the first IPv4 address, whatever comes before it (an IPv6 address) or after it."""
    resolver = FakeResolver({HOST: ["::1", "127.0.0.1", "127.0.0.2"]})
    assert send(loopback(receiver, resolver), hook(receiver)).ok and receiver.connections == 1
    resolver = FakeResolver({HOST: ["127.0.0.2", "127.0.0.1"]})  # the receiver listens on 127.0.0.1 alone
    result = send(loopback(receiver, resolver, connect_s=0.5), hook(receiver))
    assert result.code in {"connect", "timeout"} and len(delivered(receiver)) == 1


def test_the_seam_is_refused_outside_test_mode(receiver: Receiver, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ES_MODE", "production")
    with pytest.raises(RuntimeError, match="tests only"):
        loopback(receiver)


def test_the_socket_guard_stops_a_connect_to_a_public_address() -> None:
    """I-5: in tests the production client can reach no public address; the socket guard refuses the connect."""
    client = GuardedClient(FakeResolver({"hooks.example": ["8.8.8.8"]}))
    with pytest.raises(ExceptionGroup) as raised:  # anyio's connect runs in a task group
        send(client, "https://hooks.example/hook")
    assert raised.group_contains(SocketBlockedError, match=r"connect to \('8\.8\.8\.8', 443\) blocked")


def _calls(name: str) -> list[tuple[str, ast.Call]]:
    found = []
    for path in iter_python_files(REPO_ROOT, "es"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                func = node.func
                called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
                if called == name:
                    found.append((path.relative_to(REPO_ROOT).as_posix(), node))
    return found


def test_production_holds_one_address_policy_and_no_call_site_passes_the_seam() -> None:
    """The loopback seam (ADR-063) is a test's alone: no product module builds a ``LoopbackSeam`` or passes ``seam``,
    the api and the worker each wire one ``GuardedClient()`` with no argument (M4a.4: the worker's for the slots),
    and the ports' default is the client on ``allowed``."""
    assert _calls("LoopbackSeam") == []
    seams = [(path, node.lineno) for path, node in _calls("GuardedClient") if node.args or node.keywords]
    assert seams == []
    assert sorted(path for path, _ in _calls("GuardedClient")) == ["es/api/app.py", "es/worker/__main__.py"]
    default = MonitorPorts(b"m" * 32).url_guard
    assert isinstance(default, GuardedClient) and default._policy is allowed


def test_deliveries_and_the_ping_send_only_through_the_guarded_client() -> None:
    """I-16 (M4a.4): the slots and the ping import no HTTP library and hold §7.6's client; the api's ping shares the
    api's one guard, so EP-08, EP-11 and the ping run one policy."""
    for module in ("es/monitors/deliveries.py", "es/monitors/ping.py", "es/monitors/webhook.py"):
        tree = ast.parse((REPO_ROOT / module).read_text())
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not imported & {"httpx", "requests", "urllib3", "aiohttp", "http"}, module
    from es.monitors.deliveries import DeliveryRunner
    from es.monitors.ping import SignedPing

    assert DeliveryRunner.__dataclass_fields__["client"].type == "GuardedClient"
    assert SignedPing.__dataclass_fields__["client"].type == "GuardedClient"
