"""The proxy's configuration: the lint over ``caddy adapt`` output and the Caddyfile's own rules (spec Part 09 §9.3,
§9.5, §9.6; REQ-F1-02, REQ-D1-14, REQ-C1-30, REQ-F1-04, REQ-F1-14; REQ-C6-15's proxy clause, found later and
discharged here).

The committed output (``tests/fixtures/caddy/``) is what the pinned image adapts ``ops/Caddyfile`` to, for each
issuer; ``tests/images/test_caddy_adapt.py`` regenerates it on the image and holds it equal. Each seeded deviation
below changes one setting and must fail the lint, so a lint that stopped reading that setting fails here.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import tomllib
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.support.loader import load_script
from tests.support.pins import REPO_ROOT

caddy_lint = load_script("ops/ci/caddy_lint.py")
lint = caddy_lint.lint
ACME_HOSTS = caddy_lint.ACME_HOSTS

FIXTURES = REPO_ROOT / "tests/fixtures/caddy"
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
CANARY_QUERY = "harborCANARYQUERY"
CANARY_KEY = "esk_CANARYKEY"


def adapted(issuer: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"adapt-{issuer}.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def server(config: dict[str, Any]) -> dict[str, Any]:
    return next(iter(config["apps"]["http"]["servers"].values()))


def site(config: dict[str, Any]) -> list[dict[str, Any]]:
    return server(config)["routes"][0]["handle"][0]["routes"]  # type: ignore[no-any-return]


def handler(config: dict[str, Any], name: str) -> dict[str, Any]:
    return next(h for r in site(config) for h in r["handle"] if h["handler"] == name)


def issuers(config: dict[str, Any]) -> list[dict[str, Any]]:
    return config["apps"]["tls"]["automation"]["policies"][0]["issuers"]  # type: ignore[no-any-return]


def errors(config: dict[str, Any]) -> list[dict[str, Any]]:
    return server(config)["errors"]["routes"][0]["handle"][0]["routes"][0]["handle"][0]["routes"][0]["handle"]  # type: ignore[no-any-return]


@pytest.mark.parametrize("issuer", ["acme", "internal"])
def test_the_committed_adapt_output_holds_every_setting(issuer: str) -> None:
    assert lint(adapted(issuer), issuer, REPO_ROOT, STAGING if issuer == "acme" else None) == []


def _set(path: str, value: object) -> Callable[[dict[str, Any]], None]:
    def change(config: dict[str, Any]) -> None:
        *head, last = path.split(".")
        node: Any = server(config)
        for key in head:
            node = node[key]
        node[last] = value

    return change


def _pop_header(name: str) -> Callable[[dict[str, Any]], None]:
    def change(config: dict[str, Any]) -> None:
        route = site(config)[0]
        route["handle"] = [h for h in route["handle"] if name not in h.get("request", {}).get("delete", [])]

    return change


SEEDED: dict[str, Callable[[dict[str, Any]], None]] = {
    "read_header": _set("read_header_timeout", 30_000_000_000),
    "read_body": _set("read_timeout", 60_000_000_000),
    "read_body_idle": _set("read_idle_timeout", 0),
    "write (vs proxy_write_s)": _set("write_timeout", 120_000_000_000),
    "write_idle": _set("write_idle_timeout", 60_000_000_000),
    "idle": _set("idle_timeout", 300_000_000_000),
    "max_header_size": _set("max_header_bytes", 1 << 20),
    "protocols (no HTTP/3)": _set("protocols", ["h1", "h2", "h3"]),
    "strict_sni_host": _set("strict_sni_host", False),
    "listen (only 443)": _set("listen", [":443", ":80"]),
    "port-80 redirect": _set("automatic_https", {}),
    "access log on": _set("logs", {"default_logger_name": "log0"}),
    "trusted_proxies": _set("trusted_proxies", {"source": "static", "ranges": ["0.0.0.0/0"]}),
    "client_ip_headers": _set("client_ip_headers", ["X-Forwarded-For"]),
    "Forwarded kept": _pop_header("Forwarded"),
    "X-Real-IP kept": _pop_header("X-Real-IP"),
    "CF-* kept": _pop_header("CF-*"),
    "a request header written": lambda c: site(c)[0]["handle"].append(
        {"handler": "headers", "request": {"set": {"X-Forwarded-For": ["1.2.3.4"]}}}
    ),
    "HSTS": lambda c: site(c)[0]["handle"][0]["response"]["set"].update({"Strict-Transport-Security": ["max-age=1"]}),
    "body size": lambda c: handler(c, "request_body").update(max_size=1 << 20),
    "cookie page compressed": lambda c: site(c)[1].update(match=[{"not": [{"path": ["/auth*", "/keys*"]}]}]),
    "SSE compressed": lambda c: handler(c, "encode")["match"]["headers"]["Content-Type"].append("text/event-stream*"),
    "encodings": lambda c: handler(c, "encode")["encodings"].update(br={}),
    "methods (TRACE allowed)": lambda c: site(c)[2]["match"][0]["not"][0]["method"].append("TRACE"),
    "upstream": lambda c: handler(c, "reverse_proxy").update(upstreams=[{"dial": "db:5432"}]),
    "lb_try_duration": lambda c: handler(c, "reverse_proxy")["load_balancing"].update(try_duration=0),
    "health check": lambda c: handler(c, "reverse_proxy").pop("health_checks"),
    "request_buffers": lambda c: handler(c, "reverse_proxy").pop("request_buffers"),
    "flush_interval -1 (REQ-C1-30)": lambda c: handler(c, "reverse_proxy").update(flush_interval=-1),
    "upstream keep-alive": lambda c: handler(c, "reverse_proxy")["transport"]["keep_alive"].update(idle_timeout=0),
    "upstream connections": lambda c: handler(c, "reverse_proxy")["transport"].update(max_conns_per_host=0),
    "dial timeout": lambda c: handler(c, "reverse_proxy")["transport"].update(dial_timeout=30_000_000_000),
    "503 Retry-After": lambda c: errors(c)[1]["response"]["set"].update({"Retry-After": ["5"]}),
    "503 body": lambda c: errors(c)[2].update(body='{"type":"about:blank"}'),
    "503 status": lambda c: errors(c)[2].update(status_code=502),
    "grace period": lambda c: c["apps"]["http"].update(grace_period=0),
    "persisted config": lambda c: c["admin"]["config"].update(persist=True),
    "log keeps the URI": lambda c: c["logging"]["logs"]["default"]["encoder"]["fields"].pop("request>uri"),
    "log keeps the query": lambda c: c["logging"]["logs"]["default"]["encoder"]["fields"]["request>uri"].update(
        filter="query"
    ),
    "log keeps the headers": lambda c: c["logging"]["logs"]["default"]["encoder"]["fields"].pop("request>headers"),
    "health-checker lines logged": lambda c: c["logging"]["logs"]["default"].pop("exclude"),
    "a second logger": lambda c: c["logging"]["logs"].update(access={"writer": {"output": "stdout"}}),
    "a plugin app": lambda c: c["apps"].update(layer4={}),
}

ACME_SEEDED: dict[str, Callable[[dict[str, Any]], None]] = {
    "HTTP-01 enabled": lambda c: issuers(c)[0].pop("challenges"),
    "a fallback issuer": lambda c: issuers(c).append({"module": "zerossl"}),
    "an account e-mail": lambda c: issuers(c)[0].update(email="ops@example.invalid"),
    "another CA": lambda c: issuers(c)[0].update(ca="https://acme.example.invalid/directory"),
    "tls internal in production": lambda c: issuers(c).__setitem__(0, {"module": "internal"}),
}


@pytest.mark.parametrize("name", SEEDED)
def test_each_seeded_deviation_fails_the_lint(name: str) -> None:
    for issuer in ("acme", "internal"):
        config = copy.deepcopy(adapted(issuer))
        SEEDED[name](config)
        assert lint(config, issuer, REPO_ROOT), (name, issuer)


@pytest.mark.parametrize("name", ACME_SEEDED)
def test_each_seeded_issuer_deviation_fails_the_lint(name: str) -> None:
    config = copy.deepcopy(adapted("acme"))
    ACME_SEEDED[name](config)
    assert lint(config, "acme", REPO_ROOT)


def test_the_internal_issuer_is_refused_where_acme_is_expected_and_back() -> None:
    assert lint(adapted("internal"), "acme", REPO_ROOT)
    assert lint(adapted("acme"), "internal", REPO_ROOT)
    assert lint(adapted("acme"), "acme", REPO_ROOT, "https://acme-v02.api.letsencrypt.org/directory")  # ES_ACME_DIR


def test_write_is_compared_with_the_application_s_proxy_write_s(tmp_path: Path) -> None:
    """``proxy_write_s`` (REQ-F1-13's relation) and Caddy's ``write`` are one value in two places."""
    for name in ("edge.toml", "brand.toml"):
        (tmp_path / "config").mkdir(exist_ok=True)
        shutil.copy(REPO_ROOT / "config" / name, tmp_path / "config" / name)
    edge = tmp_path / "config/edge.toml"
    edge.write_text(edge.read_text(encoding="utf-8").replace("proxy_write_s = 130", "proxy_write_s = 140"))
    found = lint(adapted("internal"), "internal", tmp_path)
    assert found and all("proxy_write_s" in line for line in found)


def test_the_host_and_the_problem_type_are_the_brand_s() -> None:
    brand = tomllib.loads((REPO_ROOT / "config/brand.toml").read_text(encoding="utf-8"))
    host = urllib.parse.urlsplit(brand["public_base_url"]).hostname
    text = (REPO_ROOT / "ops/Caddyfile").read_text(encoding="utf-8")
    assert re.findall(r"(?m)^([^\s(]\S*) \{$", text) == [host]  # the one site block
    assert f'"type":"{brand["problem_type_base"]}service-unavailable"' in text


def test_the_issuer_switch_has_no_default_and_the_prod_file_starts_on_staging() -> None:
    """REQ-F1-04: ``ES_ACME_DIR`` selects the directory; a missing ``ES_TLS_ISSUER`` fails the start (the import of
    ``tls_`` has no snippet), and the two snippets are the only ones."""
    text = (REPO_ROOT / "ops/Caddyfile").read_text(encoding="utf-8")
    assert "import tls_{$ES_TLS_ISSUER}" in text
    assert re.findall(r"(?m)^\((\w+)\) \{$", text) == ["tls_acme", "tls_internal"]
    assert "dir {$ES_ACME_DIR}" in text
    assert urllib.parse.urlsplit(STAGING).hostname in ACME_HOSTS


def test_the_proxy_log_carries_no_uri_query_or_header() -> None:
    """REQ-F1-14 and REQ-C6-15's proxy clause on the adapt output: access logs are off (no server ``logs``), and the
    one logger's filter deletes the request's URI (with its query) and its headers, so neither a query canary nor a
    key in a header can reach a line. ``tests/images/test_edge_compose.py`` reads real lines after forced 502s."""
    for issuer in ("acme", "internal"):
        config = adapted(issuer)
        assert "logs" not in server(config)
        fields = config["logging"]["logs"]["default"]["encoder"]["fields"]
        assert fields == {"request>uri": {"filter": "delete"}, "request>headers": {"filter": "delete"}}
        assert CANARY_QUERY not in json.dumps(config) and CANARY_KEY not in json.dumps(config)
