"""Lint rows of M1.2a (rows of the one harness, ``tests/lint/harness.py``):

- ``forwarding-headers`` (Part 08 §8.5, Part 09 §9.6; REQ-F1-08): no product code but ``es/shell/client_ip.py`` names
  a forwarding header (``X-Forwarded-For``, ``Forwarded``, ``X-Real-IP``, ``CF-Connecting-IP`` and kin) or reads the
  ASGI client address (``scope["client"]``, ``request.client``).
- ``secret-env`` (Part 09 §9.8; I-8; M1.2a AC-9): no product code reads a secret-shaped name (``KEY``, ``TOKEN``,
  ``SECRET``, ``PASSWORD``, ``CREDENTIAL``) from the environment (``os.environ``, ``os.getenv``, ``os.environb``).
  Evaluation (``eval/``) is outside the product and reads its own keys from the operator's environment (I-8).
- ``secret-reader`` (manifest Shared decisions, M1.2a; ruling (e)): only ``es/config/secrets.py`` names the
  container's secret directory, so no second reader appears.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.lint.harness import Violation, _parse, _rel, _string_literals, iter_python_files

__all__ = ["check_forwarding_headers", "check_secret_env", "check_secret_reader"]

CLIENT_IP_MODULE = "es/shell/client_ip.py"
# Names a Starlette connection goes by (Request, WebSocket, HTTPConnection); their ``.client`` is the ASGI client.
ASGI_CONNECTIONS = frozenset({"request", "websocket", "connection", "conn", "req", "ws"})
SECRETS_MODULE = "es/config/secrets.py"
FORWARDING_HEADERS = frozenset(
    {
        "forwarded", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-forwarded-port",
        "x-real-ip", "true-client-ip", "x-client-ip", "cf-connecting-ip", "x-cluster-client-ip", "fastly-client-ip",
    }
)  # fmt: skip
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL", re.IGNORECASE)
_ENV_READS = frozenset({"os.environ", "os.environb", "os.getenv", "os.getenvb", "environ", "getenv"})


def _product(root: Path) -> list[tuple[str, ast.Module | None, Violation | None]]:
    out = []
    for path in iter_python_files(root, "es"):
        tree, error = _parse(root, path)
        out.append((_rel(root, path), tree, error))
    return out


def _literal_strings(tree: ast.Module) -> list[tuple[int, str]]:
    """String and bytes constants, docstrings excepted."""
    found = list(_string_literals(tree))
    found += [(n.lineno, n.value.decode("latin-1")) for n in ast.walk(tree) if isinstance(n, ast.Constant)
              and isinstance(n.value, bytes)]  # fmt: skip
    return found


def check_forwarding_headers(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for rel, tree, error in _product(root):
        if error:
            found.append(error)
            continue
        if rel == CLIENT_IP_MODULE or tree is None:
            continue
        for line, value in _literal_strings(tree):
            if value.strip().lower() in FORWARDING_HEADERS:
                message = f"names the header {value!r}; only {CLIENT_IP_MODULE} finds the client"
                found.append(Violation(rel, line, "forwarding-headers", message))
        for node in ast.walk(tree):
            client_key = (
                isinstance(node, ast.Subscript)
                and isinstance(node.slice, ast.Constant)
                and node.slice.value == "client"
            )
            client_get = (  # scope.get("client"), request.scope.get("client")
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and bool(node.args)
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "client"
            )
            client_attr = (  # request.client, websocket.client[0], host, port = request.client, x.client.host
                isinstance(node, ast.Attribute)
                and node.attr == "client"
                and (
                    (isinstance(node.value, ast.Name) and node.value.id in ASGI_CONNECTIONS)
                    or (isinstance(node.value, ast.Attribute) and node.value.attr in ASGI_CONNECTIONS)
                )
            ) or (
                isinstance(node, ast.Attribute)
                and node.attr == "host"
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "client"
            )
            if client_key or client_get or client_attr:
                message = f"reads the ASGI client address; use {CLIENT_IP_MODULE}"
                found.append(Violation(rel, getattr(node, "lineno", 0), "forwarding-headers", message))
    return found


def _dotted(node: ast.expr) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _env_name(node: ast.AST) -> str | None:
    """The literal name an environment read asks for, if ``node`` is one."""
    if isinstance(node, ast.Subscript) and _dotted(node.value) in _ENV_READS:
        key = node.slice
    elif isinstance(node, ast.Call) and node.args:
        func = _dotted(node.func)
        if func in _ENV_READS or (
            func.endswith((".get", ".pop", ".setdefault")) and func.rsplit(".", 1)[0] in _ENV_READS
        ):
            key = node.args[0]
        else:
            return None
    else:
        return None
    if isinstance(key, ast.Constant) and isinstance(key.value, str | bytes):
        return key.value.decode("latin-1") if isinstance(key.value, bytes) else key.value
    return None


def check_secret_env(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for rel, tree, error in _product(root):
        if error:
            found.append(error)
            continue
        assert tree is not None
        for node in ast.walk(tree):
            name = _env_name(node)
            if name is not None and _SECRET_NAME.search(name):
                message = f"reads {name!r} from the environment; secrets are files ({SECRETS_MODULE})"
                found.append(Violation(rel, getattr(node, "lineno", 0), "secret-env", message))
    return found


def check_secret_reader(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for rel, tree, error in _product(root):
        if error:
            found.append(error)
            continue
        if rel == SECRETS_MODULE or tree is None:
            continue
        for line, value in _literal_strings(tree):
            if "/run/secrets" in value or "/run/es/secrets" in value:
                message = f"names the secret directory; only {SECRETS_MODULE} reads it"
                found.append(Violation(rel, line, "secret-reader", message))
    return found
