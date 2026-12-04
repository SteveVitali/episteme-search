"""Lint row of M1.5: one host-binding primitive (a row of the one harness, ``tests/lint/harness.py``; manifest ruling
(a); spec Part 09 §9.7; I-16).

- ``host-binding``: under ``es/``, only ``es/vendors/pinned.py`` (M0.5's primitive) builds an HTTP client or transport
  (``httpx.Client``, ``httpx.AsyncClient``, ``httpx.HTTPTransport``, ``httpx.AsyncHTTPTransport``), subclasses an
  ``httpx`` transport, or sends through ``httpx``'s module-level functions (``httpx.get``, ``httpx.post``,
  ``httpx.request``, ``httpx.stream`` …); and no module imports a second HTTP stack (``requests``, ``aiohttp``,
  ``urllib3``, ``http.client``, ``urllib.request``). Every vendor client is therefore built on the pin, through
  ``es/vendors/client.py``'s pattern. The one secret-file reader is the ``secret-reader`` row (M1.2a).
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.lint.harness import Violation, _parse, _rel, iter_python_files

__all__ = ["PINNED_MODULE", "check_host_binding"]

PINNED_MODULE = "es/vendors/pinned.py"
_BUILDERS = frozenset({"Client", "AsyncClient", "HTTPTransport", "AsyncHTTPTransport"})
_SENDERS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "request", "stream"})
_TRANSPORT_BASES = frozenset({"BaseTransport", "AsyncBaseTransport", "HTTPTransport", "AsyncHTTPTransport"})
_SECOND_STACKS = ("requests", "aiohttp", "urllib3", "http.client", "urllib.request")


def _httpx_attr(node: ast.expr) -> str | None:
    """``X`` of ``httpx.X``."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "httpx":
        return node.attr
    return None


def _imports_second_stack(name: str) -> bool:
    return any(name == stack or name.startswith(stack + ".") for stack in _SECOND_STACKS)


def _message(node: ast.AST) -> str | None:
    """Why ``node`` binds or sends past the pin, or None."""
    if isinstance(node, ast.Call):
        attr = _httpx_attr(node.func)
        if attr in _BUILDERS:
            return f"builds httpx.{attr}; only {PINNED_MODULE} binds a client to its hosts"
        if attr in _SENDERS:
            return f"sends through httpx.{attr}, past the host pin"
    elif isinstance(node, ast.ClassDef) and any(_httpx_attr(base) in _TRANSPORT_BASES for base in node.bases):
        return f"subclasses an httpx transport; only {PINNED_MODULE} does"
    elif (
        isinstance(node, ast.ImportFrom)
        and node.module == "httpx"
        and {a.name for a in node.names} & (_BUILDERS | _SENDERS | _TRANSPORT_BASES)
    ):
        return f"imports httpx's client, transport or senders; only {PINNED_MODULE} does"
    if isinstance(node, ast.Import | ast.ImportFrom):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
        if any(_imports_second_stack(m) for m in modules):
            return "imports a second HTTP stack; every client is built on the host pin"
    return None


def check_host_binding(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in iter_python_files(root, "es"):
        rel = _rel(root, path)
        tree, _error = _parse(root, path)
        if rel == PINNED_MODULE or tree is None:
            continue
        for node in ast.walk(tree):
            message = _message(node)
            if message:
                found.append(Violation(rel, getattr(node, "lineno", 0), "host-binding", message))
    return found
