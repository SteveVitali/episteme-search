"""The egress test of REQ-C3-13 (spec §11.1 "Clauses that close later": "the egress test" → M0.5; Part 03 §3.1
"Outbound HTTP: httpx, through the pinned clients of Part 09 §9.7"; I-14, I-16).

Read statically over ``es/``: the only code that builds an HTTP client or transport, or opens an outbound socket, is
the host-pinned primitive ``es/vendors/pinned.py``; every pin in the product is declared at a known site; and the pins
declared today reach Common Crawl's data host, Voyage, Anthropic, GitHub (M4b.1) and Cloud Storage (M4c.5a) only. A
later client adds its pin site and hosts to the client inventory (``tests/unit/test_client_inventory.py``), from
§9.7's table, and its host to the last test here.

The one exception is the webhook client (M4a.3; Part 07 §7.6, I-16): its hosts are the caller's, so it has no pin.
``es/monitors/guarded.py`` builds an ``httpx.AsyncHTTPTransport``, and nothing else here, for the one address its SSRF
guard admitted; the client inventory holds it to that call's settings.
"""

from __future__ import annotations

import ast
from pathlib import Path

from es.llm.client import CLAUDE
from es.llm.client import HOST as CLAUDE_HOST
from es.sources.ccnews.client import CCNEWS_HOST, CcNewsClient
from es.vendors.github import GITHUB
from es.vendors.google import GOOGLE, STORAGE_HOST
from es.vendors.pinned import Origin
from es.vendors.voyage import HOST as VOYAGE_HOST
from es.vendors.voyage import VOYAGE
from tests.unit.test_client_inventory import CLIENTS

GITHUB_HOSTS = {"github.com", "api.github.com"}  # M4b.1: the authorize page, the token exchange and /user

ROOT = Path(__file__).resolve().parents[2]
PRIMITIVE = "es/vendors/pinned.py"
GUARDED = "es/monitors/guarded.py"  # the SSRF-guarded webhook client (M4a.3; §7.6)
GUARDED_CALLS = frozenset({"httpx.AsyncHTTPTransport"})

# Names whose use builds an outbound client or connection; only the primitive may use them.
_HTTP_CALLS = ("Client", "AsyncClient", "HTTPTransport", "AsyncHTTPTransport", "get", "post", "put", "head", "delete",
               "patch", "options", "request", "stream")  # fmt: skip
OUTBOUND = frozenset(
    {
        *(f"{library}.{name}" for library in ("httpx", "httpx2") for name in _HTTP_CALLS),  # httpx2: M3.3
        "socket.create_connection",
        "asyncio.open_connection",
        "asyncio.open_unix_connection",
        "socket.socket",
        "urllib.request.urlopen",
    }
)
# Modules no product code imports at all: other HTTP stacks bypass the pin.
FORBIDDEN_MODULES = frozenset({"requests", "aiohttp", "urllib3", "http.client", "urllib.request", "pycurl", "httpcore"})

# Each pin site of the product and the hosts §9.7 gives it: the client inventory's rows, and the pattern's module.
PIN_SITES: dict[str, set[str]] = {
    # Evaluation's entry sends over the product client's pin (``CLAUDE``) and declares none.
    **{site: hosts for site, (_name, hosts) in CLIENTS.items() if site != "es/llm/evaluation.py"},
    "es/vendors/client.py": set(),  # M1.5's vendor-client pattern: carries a vendor's pin (VendorSpec), declares none
}


def _modules() -> list[tuple[str, ast.Module]]:
    out = []
    for path in sorted((ROOT / "es").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        out.append((rel, ast.parse(path.read_text(encoding="utf-8"), rel)))
    return out


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (base := _dotted(node.value)) is not None:
        return f"{base}.{node.attr}"
    return None


def _imports(tree: ast.Module) -> dict[str, str]:
    """Local name → fully qualified name, for ``import x`` and ``from x import y``."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _uses(tree: ast.Module, *, calls_only: bool = False) -> set[str]:
    """Every qualified name the module refers to (or only calls, with ``calls_only``)."""
    names = _imports(tree)
    used: set[str] = set()
    for node in ast.walk(tree):
        target = node.func if isinstance(node, ast.Call) else None if calls_only else node
        if isinstance(target, ast.Name | ast.Attribute) and (dotted := _dotted(target)) is not None:
            head, _, rest = dotted.partition(".")
            qualified = names.get(head, head) + (f".{rest}" if rest else "")
            used.add(qualified)
    return used


def test_the_static_check_sees_a_construction() -> None:
    tree = ast.parse("import httpx as h\nfrom socket import create_connection\nh.Client()\ncreate_connection(1)\n")
    assert OUTBOUND & _uses(tree, calls_only=True) == {"httpx.Client", "socket.create_connection"}
    tree = ast.parse("from httpx2 import AsyncClient\nAsyncClient()\n")
    assert OUTBOUND & _uses(tree, calls_only=True) == {"httpx2.AsyncClient"}


# Local IPC, not egress: the worker and the ``extract`` service meet on a Unix socket in their shared volume (M0.6,
# ADR-007). These modules may build ``socket.socket`` only as ``AF_UNIX``, which the check below holds them to.
UNIX_SOCKET_MODULES = frozenset({"es/extract/client.py", "es/extract/service.py"})


def _unix_only(tree: ast.Module) -> bool:
    sockets = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _dotted(n.func) in {"socket.socket", "socket"}]
    return bool(sockets) and all(n.args and _dotted(n.args[0]) == "socket.AF_UNIX" and not n.keywords for n in sockets)


def test_the_extract_link_builds_unix_sockets_only() -> None:
    trees = dict(_modules())
    assert all(_unix_only(trees[rel]) for rel in UNIX_SOCKET_MODULES)
    assert not _unix_only(ast.parse("import socket\nsocket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"))


def test_only_the_pinned_primitive_builds_an_outbound_client() -> None:
    calls = {rel: OUTBOUND & _uses(tree, calls_only=True) for rel, tree in _modules() if rel != PRIMITIVE}
    for rel in UNIX_SOCKET_MODULES:  # AF_UNIX only (test_the_extract_link_builds_unix_sockets_only)
        calls[rel] = calls[rel] - {"socket.socket"}
    assert calls.pop(GUARDED) == GUARDED_CALLS  # the webhook client builds its transport and nothing else
    assert {rel: sorted(found) for rel, found in calls.items() if found} == {}


def test_no_product_module_imports_another_http_stack() -> None:
    offenders: dict[str, list[str]] = {}
    for rel, tree in _modules():
        for node in ast.walk(tree):
            modules = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module]
                if isinstance(node, ast.ImportFrom) and node.module
                else []
            )
            bad = [m for m in modules if m in FORBIDDEN_MODULES or m.split(".")[0] in FORBIDDEN_MODULES]
            if bad:
                offenders.setdefault(rel, []).extend(bad)
    assert offenders == {}


def test_every_pin_is_declared_at_a_known_site() -> None:
    sites = {rel for rel, tree in _modules() if rel != PRIMITIVE and {"es.vendors.pinned.HostPin.https",
             "es.vendors.pinned.HostPin.loopback", "es.vendors.pinned.HostPin"} & _uses(tree)}  # fmt: skip
    assert sites == set(PIN_SITES)


def test_the_product_reaches_common_crawl_voyage_anthropic_and_github_only_today() -> None:
    client = CcNewsClient.production("https://contact.invalid/")
    try:
        transport = client.http._transport
        pin = transport._pin  # type: ignore[attr-defined]
        assert pin.origins == frozenset({Origin("https", CCNEWS_HOST, 443)})
    finally:
        client.close()
    assert VOYAGE.pin.origins == frozenset({Origin("https", VOYAGE_HOST, 443)})
    assert CLAUDE.pin.origins == frozenset({Origin("https", CLAUDE_HOST, 443)})
    assert GITHUB.pin.origins == frozenset({Origin("https", host, 443) for host in GITHUB_HOSTS})  # M4b.1: sign-in
    assert GOOGLE.origins == frozenset({Origin("https", STORAGE_HOST, 443)})  # M4c.5a: the safety records
    assert set().union(*PIN_SITES.values()) == {CCNEWS_HOST, VOYAGE_HOST, CLAUDE_HOST, *GITHUB_HOSTS, STORAGE_HOST}
