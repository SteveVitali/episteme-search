"""The canary suite's coverage rule (spec §11.5.2; REQ-E1-08; M1.3 owns it, ADR-015).

"A registry entry, MCP tool, webhook event, console route or log sink without a case fails the suite." ``surfaces()``
enumerates what exists now, from the product itself:

- ``endpoint:EP-nn``: every entry of ``es.api.registry.REGISTRY``;
- ``mcp:<tool>``: every tool of ``es.api.registry.MCP_TOOLS`` (M4a.5);
- ``webhook:<event>``: every event of ``es.monitors.WEBHOOK_EVENTS`` (the WH-1 event types; the ticket that adds the
  first event declares the tuple there, M4a);
- ``route:<METHOD> <path>``: every route of the production application outside ``/v1`` (console, sign-in, legal and
  health routes, M4b);
- ``log:<module>``: every module of ``es/`` that sets up a log handler (``configure_logging``, ``basicConfig``,
  ``dictConfig``, a ``StreamHandler`` or ``FileHandler``, uvicorn's ``LOGGING_CONFIG``), the shared builder
  ``es/shell/redaction.py`` excepted.

``CASES`` maps each surface to the test that exercises it with the canaries planted, as a pytest node id. A later
ticket that adds a surface adds its case here in the same change; ``coverage_violations`` fails on a surface without a
case, on a case whose test does not exist, and on a case for a surface that no longer exists.
"""

from __future__ import annotations

import ast
import importlib
from collections.abc import Iterable, Mapping
from pathlib import Path

from tests.support.pins import REPO_ROOT

__all__ = ["CASES", "coverage", "coverage_violations", "log_sinks", "surfaces"]

_MATRIX = "tests/canary/test_canaries.py::test_document_canaries_reach_only_their_allowed_stores"
_MONITORS = "tests/canary/test_canaries.py::test_monitor_canaries_reach_only_their_allowed_stores"  # M4a.1
_MATCHES = "tests/canary/test_canaries.py::test_monitor_matches_carry_no_canary"  # M4a.2
_WEBHOOKS = "tests/canary/test_canaries.py::test_webhook_deliveries_and_the_ping_carry_no_canary"  # M4a.4
_MCP = "tests/canary/test_canaries.py::test_mcp_tools_carry_no_canary"  # M4a.5
_CONSOLE = "tests/canary/test_canaries.py::test_console_sign_in_carries_no_canary"  # M4b.1
_ACCOUNT = "tests/canary/test_canaries.py::test_the_signed_in_console_carries_no_canary"  # M4b.2
_PUBLIC = "tests/canary/test_canaries.py::test_the_public_pages_and_the_terms_page_carry_no_canary"  # M4b.3
_LEGAL = "tests/canary/test_canaries.py::test_the_legal_pages_and_the_leak_paths_carry_no_canary"  # M4b.4
_HEALTH = "tests/unit/test_healthz.py::test_no_body_holds_a_secret_and_the_route_is_outside_v1_and_openapi"  # M4c.3a
_PROBE = "tests/unit/test_probe_stream.py::test_no_frame_refusal_or_log_line_carries_the_key_or_a_secret"  # M4c.4b
_REQUEST_LINE = "tests/unit/test_request_log.py::test_the_production_handler_redacts_a_key_sent_as_query_text"
_ADMIN = "tests/canary/test_canaries.py::test_es_admin_writes_no_canary"
_EXTRACT = "tests/canary/test_canaries.py::test_the_extract_service_and_its_child_log_no_canary"
_API_PROCESS = (
    "tests/unit/test_redaction.py::test_a_canary_key_and_an_oauth_code_are_absent_from_the_applications_log_output"
)

CASES: Mapping[str, str] = {
    # Every registry entry, called with every canary class planted (the matrix asserts it called each one).
    "endpoint:EP-01": _MATRIX,
    "endpoint:EP-02": _MATRIX,
    "endpoint:EP-03": _MATRIX,
    "endpoint:EP-04": _MATRIX,
    "endpoint:EP-05": _MATRIX,
    "endpoint:EP-06": _MATRIX,
    "endpoint:EP-07": _MATRIX,
    "endpoint:EP-08": _MONITORS,
    "endpoint:EP-09": _MONITORS,
    "endpoint:EP-10": _MONITORS,
    "endpoint:EP-11": _MONITORS,
    "endpoint:EP-12": _MONITORS,
    "endpoint:EP-13": _MATCHES,
    "endpoint:EP-14": _MONITORS,
    "endpoint:EP-15": _MATRIX,
    "endpoint:EP-16": _MATRIX,
    "endpoint:EP-17": _MATRIX,
    # EP-18 and every MCP tool (M4a.5): each tool called over MCP with the canaries planted.
    "endpoint:EP-18": _MCP,
    "mcp:search_news": _MCP,
    "mcp:get_document": _MCP,
    "mcp:find_similar_documents": _MCP,
    "mcp:summarize_document": _MCP,
    "mcp:ask_news": _MCP,
    "mcp:list_sources": _MCP,
    "mcp:get_usage": _MCP,
    "mcp:list_monitors": _MCP,
    "mcp:list_monitor_matches": _MCP,
    # The webhook events (M4a.4): a delivery and a ping to the loopback receiver, with the canaries planted.
    "webhook:monitor.matches": _WEBHOOKS,
    "webhook:monitor.ping": _WEBHOOKS,
    # The console's routes (M4b.1): sign-in, the callback, sign-up and the stylesheet, each driven with the canaries
    # (GitHub's two are GET only: HEAD would run their side effects).
    "route:GET /signin": _CONSOLE,
    "route:HEAD /signin": _CONSOLE,
    "route:GET /auth/github/start": _CONSOLE,
    "route:GET /auth/github/callback": _CONSOLE,
    "route:POST /signup/accept": _CONSOLE,
    "route:GET /static/console.css": _CONSOLE,
    "route:HEAD /static/console.css": _CONSOLE,
    # The signed-in console (M4b.2): every page read (GET and HEAD) and every form posted, by one person, with a key
    # that is the KEY canary.
    "route:GET /account": _ACCOUNT,
    "route:HEAD /account": _ACCOUNT,
    "route:GET /account/keys": _ACCOUNT,
    "route:HEAD /account/keys": _ACCOUNT,
    "route:POST /account/keys": _ACCOUNT,
    "route:POST /account/keys/{key_id}/rotate": _ACCOUNT,
    "route:POST /account/keys/{key_id}/revoke": _ACCOUNT,
    "route:GET /account/usage": _ACCOUNT,
    "route:HEAD /account/usage": _ACCOUNT,
    "route:GET /account/export": _ACCOUNT,
    "route:HEAD /account/export": _ACCOUNT,
    "route:GET /account/delete": _ACCOUNT,
    "route:HEAD /account/delete": _ACCOUNT,
    "route:POST /account/delete": _ACCOUNT,
    "route:POST /signout": _ACCOUNT,
    "route:POST /account/sessions/revoke-all": _ACCOUNT,
    # The public pages (M4b.3): the docs, the changelog and its feed and /coverage, read (GET and HEAD) with the
    # blurb switch off; and the acceptance page, read and posted by a person a published Terms version is offered to.
    "route:GET /": _PUBLIC,
    "route:HEAD /": _PUBLIC,
    "route:GET /docs": _PUBLIC,
    "route:HEAD /docs": _PUBLIC,
    "route:GET /docs/{page}": _PUBLIC,
    "route:HEAD /docs/{page}": _PUBLIC,
    "route:GET /changelog": _PUBLIC,
    "route:HEAD /changelog": _PUBLIC,
    "route:GET /changelog.atom": _PUBLIC,
    "route:HEAD /changelog.atom": _PUBLIC,
    "route:GET /coverage": _PUBLIC,
    "route:HEAD /coverage": _PUBLIC,
    "route:GET /account/terms": _PUBLIC,
    "route:HEAD /account/terms": _PUBLIC,
    "route:POST /account/terms": _PUBLIC,
    # The legal pages, the leak report form and the secret-scanning endpoint (M4b.4).
    **{
        f"route:{m} {p}": _LEGAL
        for p in ("/legal", "/legal/transparency", "/legal/{doc}", "/legal/{doc}/{version}", "/keys/report-leak")
        for m in ("GET", "HEAD")
    },
    "route:POST /keys/report-leak": _LEGAL,
    **{
        f"route:{m} /internal/github/secret-scanning": _LEGAL
        for m in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
    },  # every method: off is 404 for each
    # Log sinks: the records the worker writes are captured in process by the matrix (the pipeline and the worker's
    # job code); the extract service and its sandboxed child run for real over the canary records, faults included,
    # in their own case; the api process's own handlers (configure_logging and uvicorn's error log) are run as
    # deployed by M1.2b's live test with a canary key; es-admin's handler by its own case.
    "log:es/api/__init__.py": _API_PROCESS,
    "log:es/api/__main__.py": _API_PROCESS,
    "log:es/worker/__main__.py": _MATRIX,
    "log:es/extract/service.py": _EXTRACT,
    "log:es/extract/child.py": _EXTRACT,
    "log:es/ops/admin.py": _ADMIN,
    # /healthz and the request line's own handler (M4c.3a): the body carries no secret; the line goes out redacted.
    **{f"route:{m} /healthz": _HEALTH for m in ("GET", "HEAD")},
    "log:es/shell/request_log.py": _REQUEST_LINE,
    # The probe stream (M4c.4b): fixed frames under probe_key, the unknown path's 404 otherwise; no key echoed.
    **{
        f"route:{m} /internal/probe/stream": _PROBE
        for m in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
    },
}

_SINK_CALLS = frozenset({"configure_logging", "basicConfig", "dictConfig", "StreamHandler", "FileHandler"})
_SINK_NAMES = frozenset({"LOGGING_CONFIG"})
_BUILDER = "es/shell/redaction.py"


def log_sinks(root: Path = REPO_ROOT) -> list[str]:
    """The modules under ``es/`` that set up a log handler."""
    found = []
    for path in sorted((root / "es").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == _BUILDER:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None
            called = isinstance(node, ast.Call) and _callee(node) in _SINK_CALLS
            if called or name in _SINK_NAMES:
                found.append(rel)
                break
    return found


def _callee(call: ast.Call) -> str | None:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None


def surfaces() -> list[str]:
    """Every surface that exists now (see the module docstring)."""
    from es.api.app import create_app
    from es.api.registry import MCP_TOOLS, REGISTRY

    found = [f"endpoint:{entry.ep_id}" for entry in REGISTRY]
    found += [f"mcp:{tool}" for tool in sorted(MCP_TOOLS)]
    found += [f"webhook:{event}" for event in getattr(importlib.import_module("es.monitors"), "WEBHOOK_EVENTS", ())]
    for route in create_app().routes:
        path = getattr(route, "path", "")
        if path and path != "/v1" and not path.startswith("/v1/"):
            found += [f"route:{method} {path}" for method in sorted(getattr(route, "methods", None) or {"ANY"})]
    return found + [f"log:{sink}" for sink in log_sinks()]


def _case_exists(node_id: str) -> bool:
    module_path, _, function = node_id.partition("::")
    if not (REPO_ROOT / module_path).is_file():
        return False
    module = importlib.import_module(module_path.removesuffix(".py").replace("/", "."))
    return callable(getattr(module, function, None))


def coverage_violations(found: Iterable[str], cases: Mapping[str, str] = CASES) -> list[str]:
    """Every surface without a case, every case whose test is missing, every case for a surface that is gone."""
    present = list(found)
    out = [f"{surface}: no canary case (§11.5.2)" for surface in present if surface not in cases]
    out += [f"{surface}: its case {case} does not exist" for surface, case in cases.items() if not _case_exists(case)]
    out += [f"{surface}: a case for a surface that does not exist" for surface in cases if surface not in present]
    return out


def coverage() -> dict[str, object]:
    """The machine-readable coverage the exit report quotes: every surface with its case, the target whose run holds
    the case's result (``make canary`` runs ``tests/canary/``; a case elsewhere runs in ``make pytest``), and what is
    uncovered."""
    found = surfaces()
    return {
        "surfaces": {surface: CASES.get(surface) for surface in found},
        "runs_in": {
            surface: "make canary" if case.startswith("tests/canary/") else "make pytest"
            for surface in found
            if (case := CASES.get(surface)) is not None
        },
        "violations": coverage_violations(found),
    }
