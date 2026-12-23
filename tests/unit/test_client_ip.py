"""The client-IP helper (spec Part 08 §8.5, Part 09 §9.6; 16_F1 D5 and F5; REQ-C6-16, REQ-F1-08; M1.2a AC-8).

The F5 cases run through uvicorn's own ``ProxyHeadersMiddleware`` configured exactly as ``python -m es.api`` configures
it (``uvicorn_options``), in front of the application, so what is asserted is what the deployed process does.

Addresses: the documentation ranges (192.0.2.0/24, 2001:db8::/32) are not global, so the global cases use addresses
from ordinary public ranges; they name no one and are never contacted.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from es.api.__main__ import uvicorn_options
from es.config.edge import EdgeConfigError, load_edge
from es.shell.client_ip import CLIENT_IP_LOST, ClientAddress, client_ip, resolve_client
from tests.lint.harness import RULES
from tests.support.api import fixture_app
from tests.support.pins import REPO_ROOT

V4 = "81.2.69.160"
V4_OTHER = "81.2.69.161"
V6 = "2a02:6b8::11:1"
V6_SAME_64 = "2a02:6b8::ffff:ffff:ffff:1"
V6_OTHER_64 = "2a02:6b8:0:1::1"
PROXY = load_edge().client_ip.forwarded_allow_ips[0]
IP_KEY = b"k" * 32


def _scope(host: str | None, path: str = "/v1/versions") -> dict[str, Any]:
    return {"type": "http", "path": path, "client": (host, 50000) if host is not None else None}


def test_ipv4_is_keyed_on_the_full_address() -> None:
    a, b = client_ip(_scope(V4)), client_ip(_scope(V4_OTHER))
    assert a is not None and b is not None
    assert a.group == V4 and b.group == V4_OTHER
    assert a.subject(IP_KEY) != b.subject(IP_KEY)


def test_ipv6_is_keyed_on_its_64() -> None:
    a, same, other = (client_ip(_scope(h)) for h in (V6, V6_SAME_64, V6_OTHER_64))
    assert a is not None and same is not None and other is not None
    assert a.group == same.group == "2a02:6b8::/64"
    assert a.subject(IP_KEY) == same.subject(IP_KEY)  # one /64, one per-IP state
    assert other.group == "2a02:6b8:0:1::/64" and other.subject(IP_KEY) != a.subject(IP_KEY)


def test_an_ipv4_mapped_peer_is_ipv4() -> None:
    found = client_ip(_scope(f"::ffff:{V4}"))
    assert found is not None and found.group == V4


def test_the_subject_is_the_keyed_hash_of_section_8_5() -> None:
    found = client_ip(_scope(V4))
    assert found is not None
    expected = hmac.new(IP_KEY, f"ip:{V4}".encode(), hashlib.sha256).digest()[:16]
    assert found.subject(IP_KEY) == expected and len(expected) == 16
    assert V4.encode() not in found.subject(IP_KEY)
    assert found.subject(b"other key" * 4) != expected  # keyed: without ip_key the subject says nothing
    with pytest.raises(ValueError, match="empty"):
        found.subject(b"")


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "10.1.2.3", "172.30.0.2", "192.168.1.1", "169.254.169.254", "100.64.0.1", "192.0.2.10", "::1",
     "fe80::1%eth0", "fd00::1", "2001:db8::1", "::ffff:10.0.0.1", "testclient", "", None],
)  # fmt: skip
def test_a_non_global_address_is_not_a_client(host: str | None) -> None:
    assert client_ip(_scope(host)) is None


def test_a_non_global_caller_fires_client_ip_lost_in_production_only(caplog: pytest.LogCaptureFixture) -> None:
    quiet = load_edge().client_ip.quiet_paths
    with caplog.at_level(logging.WARNING, logger="es.shell.client_ip"):
        assert resolve_client(_scope("10.0.0.5"), mode="production", quiet_paths=quiet) is None
        assert resolve_client(_scope("10.0.0.5", "/healthz"), mode="production", quiet_paths=quiet) is None
        assert resolve_client(_scope("10.0.0.5"), mode="test", quiet_paths=quiet) is None
        assert resolve_client(_scope(V4), mode="production", quiet_paths=quiet) == ClientAddress(
            ipaddress.ip_address(V4)
        )
    events = [r for r in caplog.records if r.getMessage() == f"ALERT {CLIENT_IP_LOST}"]
    assert len(events) == 1  # not for the health check, not in test mode, not for a global client
    assert "10.0.0.5" not in caplog.text  # the event names no address


# ---- 16_F1 F5, through uvicorn's middleware as `python -m es.api` configures it --------------------------------------


def _seen(peer: str, headers: dict[str, str]) -> tuple[ClientAddress | None, str]:
    """(the client the application resolved, the scheme it saw) for one request from ``peer``, through uvicorn's
    ProxyHeadersMiddleware with the start command's trust setting."""
    options = uvicorn_options()
    assert options["proxy_headers"] is True
    app = fixture_app(mode="production")
    seen: dict[str, Any] = {}

    async def capture(scope: Any, receive: Any, send: Any) -> None:
        await app(scope, receive, send)
        if scope["type"] == "http":
            seen["scheme"] = scope["scheme"]
            seen["client"] = scope["state"]["es_ctx"].extras["client_ip"]

    proxy = ProxyHeadersMiddleware(capture, trusted_hosts=options["forwarded_allow_ips"])  # type: ignore[arg-type]
    with TestClient(proxy, client=(peer, 40000), base_url="http://edge.test") as test_client:  # type: ignore[arg-type]
        status = test_client.get("/v1/versions", headers=headers).status_code
    # §9.6 (M1.2b): a global client whose scheme is not https is refused 403; the proxy's X-Forwarded-Proto makes it so.
    assert status == (403 if seen["client"] is not None and seen["scheme"] != "https" else 200)
    return seen["client"], seen["scheme"]


SPOOFS = {
    "CF-Connecting-IP": "11.0.0.1",
    "X-Real-IP": "11.0.0.2",
    "Forwarded": "for=11.0.0.3;proto=https",
    "True-Client-IP": "11.0.0.4",
    "X-Client-IP": "11.0.0.5",
}


def test_trusted_proxy_the_forwarded_for_value_is_the_client_and_the_scheme_follows_the_proto() -> None:
    found, scheme = _seen(PROXY, {"X-Forwarded-For": V4, "X-Forwarded-Proto": "https"})
    assert found is not None and found.group == V4 and scheme == "https"


def test_trusted_proxy_the_rightmost_untrusted_value_is_the_client() -> None:
    """Caddy overwrites X-Forwarded-For with the TCP peer (trusted_proxies unset); were a client value ever appended,
    uvicorn would still take the rightmost address it does not trust, never the client's leftmost claim."""
    found, _ = _seen(PROXY, {"X-Forwarded-For": f"11.9.9.9, {V4}"})
    assert found is not None and found.group == V4


def test_untrusted_peer_is_the_client_and_its_forwarding_headers_change_nothing() -> None:
    found, scheme = _seen(V4_OTHER, {"X-Forwarded-For": V4, "X-Forwarded-Proto": "https", **SPOOFS})
    assert found is not None and found.group == V4_OTHER and scheme == "http"


def test_trusted_proxy_other_forwarding_headers_change_nothing() -> None:
    found, _ = _seen(PROXY, {"X-Forwarded-For": V4, **SPOOFS})
    assert found is not None and found.group == V4
    lost, _ = _seen(PROXY, SPOOFS)  # no X-Forwarded-For: the peer (the proxy, non-global) stays the client
    assert lost is None


def test_a_wrong_trust_setting_shows_as_client_ip_lost(caplog: pytest.LogCaptureFixture) -> None:
    """F5's implication: an untrusted proxy makes every caller the proxy's private address; D5 detects it."""
    with caplog.at_level(logging.WARNING, logger="es.shell.client_ip"):
        found, _ = _seen("172.30.0.9", {"X-Forwarded-For": V4})
    assert found is None
    assert any(r.getMessage() == f"ALERT {CLIENT_IP_LOST}" for r in caplog.records)


def test_client_sent_forwarding_headers_change_nothing_without_a_proxy() -> None:
    """The application alone (no proxy middleware): the peer is the client whatever the headers say."""
    app = fixture_app(mode="production")
    seen: list[ClientAddress | None] = []

    async def capture(scope: Any, receive: Any, send: Any) -> None:
        await app(scope, receive, send)
        if scope["type"] == "http":
            seen.append(scope["state"]["es_ctx"].extras["client_ip"])

    with TestClient(capture, client=(V4, 1234), base_url="https://testserver") as test_client:
        headers = {"X-Forwarded-For": V4_OTHER, "X-Forwarded-Proto": "https", **SPOOFS}
        assert test_client.get("/v1/versions", headers=headers).status_code == 200
    assert seen == [ClientAddress(ipaddress.ip_address(V4))]


# ---- the start command, edge.toml and the lint ------------------------------------------------------------------


def test_the_start_command_trusts_only_the_proxys_address_from_edge_toml() -> None:
    options = uvicorn_options()
    assert options["forwarded_allow_ips"] == list(load_edge().client_ip.forwarded_allow_ips) == [PROXY]
    assert options["access_log"] is False and options["workers"] == 2 and options["loop"] == "uvloop"
    assert options["port"] == 8000
    assert (options["timeout_keep_alive"], options["timeout_graceful_shutdown"]) == (75, 10)  # §9.5 (M3.6)


def test_edge_toml_names_the_proxy_address_both_compose_files_pin() -> None:
    from tests.unit.test_compose import compose_config

    for name in ("compose.yaml", "compose.prod.yaml"):
        proxy = compose_config(name)["services"]["proxy"]["networks"]["edge"]["ipv4_address"]
        assert [proxy] == list(load_edge().client_ip.forwarded_allow_ips), name


@pytest.mark.parametrize(
    "text",
    [
        "[client_ip]\nforwarded_allow_ips = ['caddy']\nquiet_paths = []\n",
        "[client_ip]\nforwarded_allow_ips = []\nquiet_paths = []\n",
        "[client_ip]\nforwarded_allow_ips = ['172.30.0.2']\n",
        "[client_ip]\nforwarded_allow_ips = ['172.30.0.2']\nquiet_paths = ['/v1/versions']\n",
        "[client_ip]\nforwarded_allow_ips = ['172.30.0.2']\nquiet_paths = []\n[throttles]\n",
    ],
)
def test_edge_toml_refuses_what_it_does_not_know(tmp_path: Path, text: str) -> None:
    path = tmp_path / "edge.toml"
    path.write_text(text)
    with pytest.raises(EdgeConfigError):
        load_edge(path)


def test_no_other_code_reads_a_forwarding_header_or_the_client_address(tmp_path: Path) -> None:
    check = next(r for r in RULES if r.id == "forwarding-headers").check
    assert check(REPO_ROOT) == []
    planted = tmp_path / "es" / "api"
    planted.mkdir(parents=True)
    (planted / "sneaky.py").write_text(
        'def f(request, scope, headers):\n'
        '    a = headers.get("x-forwarded-for")\n'
        '    b = request.headers["X-Real-IP"]\n'
        '    c = scope["client"]\n'
        '    d = request.client.host\n'
        '    e = dict(scope["headers"]).get(b"cf-connecting-ip")\n'
        '    """X-Forwarded-For in a docstring is fine"""\n'
        '    g = scope.get("client")\n'
        '    h = request.client[0]\n'
        '    i, j = request.client\n'
        '    k = request.scope.get("client")\n'
        '    m = self.request.client\n'
        '    n = self.client.get(url)  # an HTTP client object is not the ASGI client\n'
    )  # fmt: skip
    assert sorted({v.line for v in check(tmp_path)}) == [2, 3, 4, 5, 6, 8, 9, 10, 11, 12]
