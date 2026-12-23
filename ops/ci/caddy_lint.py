#!/usr/bin/env python3
"""The lint over ``caddy adapt`` output (spec Part 09 §9.5; REQ-F1-02, REQ-D1-14, REQ-C1-30; REQ-C6-15's proxy clause).

    python3 ops/ci/caddy_lint.py ADAPT.json --issuer acme|internal [--acme-dir URL] [--root PATH]

exit 1 with one line per finding. It checks every setting of §9.3 (the issuer), §9.5 (limits, deadlines, streaming,
logs, compression, the proxy's own answers) and §9.6 (forwarding headers): what Caddy will run, not the Caddyfile's
text. ``write`` is compared with ``config/edge.toml``'s ``proxy_write_s`` (the application's copy of it, which the
deadline relation reads at start, REQ-F1-13), and the host and the problem type with ``config/brand.toml``.

The images job adapts ``ops/Caddyfile`` on the pinned image for both issuers and runs this on the output; the unit
test runs it on the committed output (``tests/fixtures/caddy/``) and on a seeded deviation of each setting. Standard
library and the two configuration loaders (``es.config.brand``, ``es.config.edge``: one reader per file).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # the repository root, for the command line
from es.config.brand import BRAND_FILE, load_brand
from es.config.edge import EDGE_FILE, load_edge

__all__ = ["ACME_HOSTS", "COOKIE_PATHS", "lint"]

S = 1_000_000_000  # Caddy's durations are nanoseconds
KIB = 1024
# Let's Encrypt only, no fallback issuer (§9.3): its production and staging directories.
ACME_HOSTS = frozenset({"acme-v02.api.letsencrypt.org", "acme-staging-v02.api.letsencrypt.org"})
COOKIE_PATHS = ["/account*", "/auth*", "/keys*", "/signin*", "/signup*"]  # never compressed (BREACH, §9.5)
COMPRESSED_TYPES = ["application/json*", "application/problem+json*", "text/html*", "text/css*"]
METHODS = ["GET", "HEAD", "POST", "PATCH", "DELETE", "OPTIONS"]
DROPPED_HEADERS = ["Forwarded", "X-Real-IP", "True-Client-IP", "X-Client-IP", "CF-*"]  # §9.6; XFF Caddy rewrites
SERVER = {  # §9.5's table and the global options
    "listen": [":443"],
    "protocols": ["h1", "h2"],
    "strict_sni_host": True,
    "max_header_bytes": 16 * KIB,
    "read_header_timeout": 10 * S,
    "read_timeout": 15 * S,
    "read_idle_timeout": 5 * S,
    "write_idle_timeout": 20 * S,
    "idle_timeout": 60 * S,
    "automatic_https": {"disable_redirects": True},
}
SERVER_KEYS = {*SERVER, "write_timeout", "routes", "errors"}  # anything else (logs, trusted_proxies, ...) is a finding
PROXY = {
    "upstreams": [{"dial": "api:8000"}],
    "load_balancing": {"try_duration": 30 * S},
    "health_checks": {"active": {"interval": 2 * S, "uri": "/healthz"}},
    "request_buffers": 64 * KIB,
    "transport": {
        "protocol": "http",
        "dial_timeout": 3 * S,
        "keep_alive": {"idle_timeout": 30 * S},
        "max_conns_per_host": 100,
    },
}
LOG = {
    "writer": {"output": "stderr"},
    "encoder": {
        "format": "filter",
        "wrap": {"format": "json"},
        "fields": {"request>uri": {"filter": "delete"}, "request>headers": {"filter": "delete"}},
    },
    "exclude": ["http.handlers.reverse_proxy.health_checker.active"],
}


def _walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _handlers(node: Any, name: str) -> list[dict[str, Any]]:
    return [h for h in _walk(node) if h.get("handler") == name]


def _routes_with(node: Any, name: str) -> list[dict[str, Any]]:
    """The routes whose own ``handle`` list holds a ``name`` handler."""
    return [r for r in _walk(node) if any(h.get("handler") == name for h in r.get("handle", []) if isinstance(h, dict))]


def _expect(found: list[str], where: str, got: object, want: object) -> None:
    if got != want:
        found.append(f"{where}: {json.dumps(got, sort_keys=True)} is not {json.dumps(want, sort_keys=True)}")


def _brand(root: Path) -> tuple[str, str]:
    brand = load_brand(root / "config" / BRAND_FILE.name)
    return urllib.parse.urlsplit(brand.public_base_url).hostname or "", brand.problem_type_base


def lint(config: dict[str, Any], issuer: str, root: Path, acme_dir: str | None = None) -> list[str]:
    """Every finding of ``config`` (the adapt output) against §9.3, §9.5 and §9.6; empty when it holds."""
    found: list[str] = []
    host, problems = _brand(root)
    write_s = load_edge(root / "config" / EDGE_FILE.name).deadlines.proxy_write_s

    _expect(found, "admin.config", config.get("admin", {}).get("config"), {"persist": False})
    _expect(found, "apps", sorted(config.get("apps", {})), ["http", "tls"])
    logs = config.get("logging", {}).get("logs", {})
    _expect(found, "logging.logs", sorted(logs), ["default"])
    _expect(found, "logging.logs.default", logs.get("default"), LOG)  # no URI, query or header in a line (REQ-F1-14)
    server = _lint_server(found, config, write_s)
    _lint_site(found, server, host)
    _lint_errors(found, server, host, problems)
    _lint_tls(found, config, host, issuer, acme_dir)
    return found


def _lint_server(found: list[str], config: dict[str, Any], write_s: int) -> dict[str, Any]:
    http = config.get("apps", {}).get("http", {})
    _expect(found, "http.grace_period", http.get("grace_period"), 10 * S)
    servers = http.get("servers", {})
    _expect(found, "http.servers", len(servers), 1)
    server = next(iter(servers.values()), {})
    for key, want in SERVER.items():
        _expect(found, f"server.{key}", server.get(key), want)
    _expect(found, f"server.write_timeout ({EDGE_FILE.name} proxy_write_s)", server.get("write_timeout"), write_s * S)
    for key in sorted(set(server) - SERVER_KEYS):
        found.append(f"server.{key}: not a setting of §9.5 (access logs, trusted proxies and the like are off)")

    return server


def _lint_site(found: list[str], server: dict[str, Any], host: str) -> None:
    routes = server.get("routes", [])
    _expect(found, "routes", len(routes), 1)
    site = routes[0] if routes else {}
    _expect(found, "site.match", site.get("match"), [{"host": [host]}])
    _expect(found, "site.terminal", site.get("terminal"), True)
    hsts = [h["response"]["set"] for h in _handlers(site, "headers") if "response" in h]
    _expect(found, "Strict-Transport-Security", hsts, [{"Strict-Transport-Security": ["max-age=15552000"]}])
    _expect(found, "request_body", [h.get("max_size") for h in _handlers(site, "request_body")], [64 * KIB])
    dropped = [name for h in _handlers(site, "headers") for name in h.get("request", {}).get("delete", [])]
    _expect(found, "dropped forwarding headers (§9.6)", dropped, DROPPED_HEADERS)
    if any(h.get("request", {}).get(k) for h in _handlers(site, "headers") for k in ("set", "add", "replace")):
        found.append("headers: a request header is written; only Caddy writes X-Forwarded-* (§9.6)")

    encoders = _routes_with(site, "encode")
    _expect(found, "encode routes", len(encoders), 1)
    for route in encoders:
        _expect(found, "encode.match (cookie pages never compressed)", route.get("match"),
                [{"not": [{"path": COOKIE_PATHS}]}])  # fmt: skip
        handler = next(h for h in route["handle"] if h.get("handler") == "encode")
        _expect(found, "encode.encodings", sorted(handler.get("encodings", {})), ["gzip", "zstd"])
        _expect(found, "encode.prefer", handler.get("prefer"), ["zstd", "gzip"])
        _expect(found, "encode.match (types; SSE never)", handler.get("match"),
                {"headers": {"Content-Type": COMPRESSED_TYPES}})  # fmt: skip

    refusals = [r for r in _routes_with(site, "static_response") if r.get("match")]
    _expect(found, "405 route", [(r.get("match"), [h.get("status_code") for h in r["handle"]]) for r in refusals],
            [([{"not": [{"method": METHODS}]}], [405])])  # fmt: skip

    proxies = _handlers(site, "reverse_proxy")
    _expect(found, "reverse_proxy handlers", len(proxies), 1)
    for proxy in proxies:
        for key in sorted(set(proxy) | set(PROXY)):
            if key != "handler":
                _expect(found, f"reverse_proxy.{key}", proxy.get(key), PROXY.get(key))  # flush_interval never set


def _lint_errors(found: list[str], server: dict[str, Any], host: str, problems: str) -> None:
    errors = server.get("errors", {}).get("routes", [])
    _expect(found, "errors.routes", len(errors), 1)
    error = errors[0] if errors else {}
    _expect(found, "errors.match", error.get("match"), [{"host": [host]}])
    matched = [r for r in _walk(error) if r.get("match") and "expression" in r["match"][0]]
    _expect(found, "errors.expression", [r["match"] for r in matched],
            [[{"expression": "{http.error.status_code} in [502, 503, 504]"}]])  # fmt: skip
    answer = [h for h in _walk(error) if h.get("handler") in ("headers", "static_response")]
    body = {"type": problems + "service-unavailable", "title": "Service unavailable", "status": 503}
    _expect(found, "errors.answer", answer, [
        {"handler": "headers", "response": {"set": {"Content-Type": ["application/problem+json"]}}},
        {"handler": "headers", "response": {"set": {"Retry-After": ["30"]}}},
        {"handler": "static_response", "status_code": 503, "body": json.dumps(body, separators=(",", ":"))},
    ])  # fmt: skip


def _lint_tls(found: list[str], config: dict[str, Any], host: str, issuer: str, acme_dir: str | None) -> None:
    policies = config.get("apps", {}).get("tls", {}).get("automation", {}).get("policies", [])
    _expect(found, "tls.policies.subjects", [p.get("subjects") for p in policies], [[host]])
    issuers = [i for p in policies for i in p.get("issuers", [])]
    if issuer == "internal":
        _expect(found, "tls.issuers (tests: tls internal)", issuers, [{"module": "internal"}])
    else:
        ca = issuers[0].get("ca", "") if issuers else ""
        _expect(found, "tls.issuers (Let's Encrypt over TLS-ALPN-01 only)", issuers,
                [{"module": "acme", "ca": ca, "challenges": {"http": {"disabled": True}}}])  # fmt: skip
        parts = urllib.parse.urlsplit(ca)
        if parts.scheme != "https" or parts.hostname not in ACME_HOSTS or parts.path != "/directory":
            found.append(f"tls.issuers.ca: {ca!r} is not a Let's Encrypt directory")
        if acme_dir is not None:
            _expect(found, "tls.issuers.ca (ES_ACME_DIR)", ca, acme_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("adapt", type=Path)
    parser.add_argument("--issuer", choices=("acme", "internal"), required=True)
    parser.add_argument("--acme-dir")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    found = lint(json.loads(args.adapt.read_text(encoding="utf-8")), args.issuer, args.root, args.acme_dir)
    for line in found:
        print(f"caddy-lint: {line}")
    print(f"caddy-lint: {args.adapt} ({args.issuer}): {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
