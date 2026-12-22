"""Lint row of M1.5: one host-binding primitive (a row of the one harness, ``tests/lint/harness.py``; manifest ruling
(a); spec Part 09 §9.7; I-16).

- ``host-binding``: under ``es/``, only ``es/vendors/pinned.py`` (M0.5's primitive) builds an HTTP client or transport
  (``httpx.Client``, ``httpx.AsyncClient``, ``httpx.HTTPTransport``, ``httpx.AsyncHTTPTransport``), subclasses an
  ``httpx`` transport, or sends through ``httpx``'s module-level functions (``httpx.get``, ``httpx.post``,
  ``httpx.request``, ``httpx.stream`` …); and no module imports a second HTTP stack (``requests``, ``aiohttp``,
  ``urllib3``, ``http.client``, ``urllib.request``, or ``httpcore`` beneath httpx). ``httpx2``, the Anthropic SDK's
  HTTP library, is held the same way (M3.3), neither is imported under another name, and an SDK client
  (``AsyncAnthropic`` …) is given the pinned ``http_client`` and an explicit ``base_url``. Every vendor client is
  therefore built on the pin, through ``es/vendors/client.py``'s pattern. The one secret-file reader is the
  ``secret-reader`` row (M1.2a).
- The one exception is the webhook client (M4a.3; Part 07 §7.6, I-16): ``es/monitors/guarded.py`` builds an
  ``httpx.AsyncHTTPTransport``, which it points at the address its SSRF guard pinned, and nothing else of the list.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.lint.harness import Violation, _parse, _rel, iter_python_files, nodes

__all__ = ["GUARDED_MODULE", "PINNED_MODULE", "check_host_binding"]

PINNED_MODULE = "es/vendors/pinned.py"
GUARDED_MODULE = "es/monitors/guarded.py"  # the SSRF-guarded webhook client (M4a.3)
_BUILDERS = frozenset({"Client", "AsyncClient", "HTTPTransport", "AsyncHTTPTransport"})
_SENDERS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "request", "stream"})
_TRANSPORT_BASES = frozenset({"BaseTransport", "AsyncBaseTransport", "HTTPTransport", "AsyncHTTPTransport"})
_LIBRARIES = frozenset({"httpx", "httpx2"})
_SDK_CLIENTS = frozenset({"Anthropic", "AsyncAnthropic"})
_SDK_OWN_HTTP = frozenset({"DefaultHttpxClient", "DefaultAsyncHttpxClient", "DefaultAioHttpClient"})
_SECOND_STACKS = ("requests", "aiohttp", "urllib3", "http.client", "urllib.request", "httpcore")


def _httpx_attr(node: ast.expr) -> str | None:
    """``X`` of ``httpx.X`` or ``httpx2.X``."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in _LIBRARIES:
        return node.attr
    return None


def _imports_second_stack(name: str) -> bool:
    return any(name == stack or name.startswith(stack + ".") for stack in _SECOND_STACKS)


def _sdk_message(node: ast.AST) -> str | None:
    """Why ``node`` gives a vendor SDK an HTTP client of its own, or None."""
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
    if name in _SDK_OWN_HTTP:
        return f"builds the SDK's {name}, past the host pin"
    if name in _SDK_CLIENTS and not {"http_client", "base_url"} <= {k.arg for k in node.keywords}:
        return f"builds {name} without the pinned http_client and an explicit base_url"
    return None


def _import_message(node: ast.AST) -> str | None:
    """Why ``node`` imports a way past the pin, or None."""
    if not isinstance(node, ast.Import | ast.ImportFrom):
        return None
    names = {a.name for a in node.names}
    if isinstance(node, ast.ImportFrom):
        if node.module in _LIBRARIES and names & (_BUILDERS | _SENDERS | _TRANSPORT_BASES):
            return f"imports httpx's client, transport or senders; only {PINNED_MODULE} does"
    elif any(a.name in _LIBRARIES and a.asname for a in node.names):
        return "imports an HTTP library under another name, which hides what it builds"
    modules = names if isinstance(node, ast.Import) else {node.module or ""}
    if any(_imports_second_stack(m) for m in modules):
        return "imports a second HTTP stack; every client is built on the host pin"
    return None


def _binding_message(node: ast.AST, allowed: frozenset[str]) -> str | None:
    """Why ``node`` binds or sends past the pin, or None (``allowed``: the builder calls the module may make)."""
    if isinstance(node, ast.Call):
        attr = _httpx_attr(node.func)
        if attr in _BUILDERS and ast.unparse(node.func) not in allowed:
            return f"builds httpx.{attr}; only {PINNED_MODULE} binds a client to its hosts"
        if attr in _SENDERS:
            return f"sends through httpx.{attr}, past the host pin"
    elif isinstance(node, ast.ClassDef) and any(_httpx_attr(base) in _TRANSPORT_BASES for base in node.bases):
        return f"subclasses an httpx transport; only {PINNED_MODULE} does"
    return None


def check_host_binding(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in iter_python_files(root, "es"):
        rel = _rel(root, path)
        tree, _error = _parse(root, path)
        if rel == PINNED_MODULE or tree is None:
            continue
        allowed = frozenset({"httpx.AsyncHTTPTransport"}) if rel == GUARDED_MODULE else frozenset()
        for node in nodes(tree):
            message = _sdk_message(node) or _import_message(node) or _binding_message(node, allowed)
            if message:
                found.append(Violation(rel, getattr(node, "lineno", 0), "host-binding", message))
    return found
