"""The façade of Part 07 §7.10: one ``tools/call`` is one ``/v1`` call through the shared engine (REQ-A3-22,
REQ-B1-38, REQ-C5-24).

Per call: look the tool up (unknown: ``-32602``, ``MCPError(INVALID_PARAMS)``); check the scope (step 7); validate the
arguments against ``inputSchema`` with ``jsonschema`` (Draft 2020-12); map the names; run steps 8 to 11 (Part 08 §8.6)
and the endpoint's handler; check the response against its schema and verbatim classes (``es.api.app.render_body``);
settle (step 13); render (``es.mcp.render``). Everything runs on the *twin context*: a context of its own for the
endpoint behind the tool, holding the HTTP request's id, client, clock and authenticated key, and metered with
``surface = mcp``. So the ledger row is the REST row with ``surface`` changed (same ``endpoint_id``, class, units and
quota; REQ-C6-22's MCP twin), and the rate step counts the call once against ``rate_minute``, shared with REST.

A failure after the lookup is a tool error, never a JSON-RPC error: ``isError: true``, ``structuredContent`` the
problem document (§1.7) and the text of ``es.mcp.errors``. An Ask whose turn is refused (Part 06 §6.6) is an error too,
unless its reason is ``low_confidence_partial``; its ``structuredContent`` is the turn. A call cancelled by a closed
stream settles as the 503 nobody reads (§8.6), as a REST request cut short does.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import anyio
import jsonschema
import mcp_types as types
from mcp.shared.exceptions import MCPError

from es.api.problems import InvalidParam, ProblemError, invalid_request, render_problem
from es.api.sse import EventStream
from es.api.versioning import current_version
from es.mcp.catalog import Catalog, CatalogTool
from es.mcp.errors import problem_text, refusal_text
from es.mcp.render import render
from es.shell.admission import SETTLED, STARTED, AdmissionContext, Step
from es.shell.auth import AUTH, AuthOutcome
from es.shell.quota_header import QUOTA_AT_OPEN, episteme_quota

if TYPE_CHECKING:
    from es.api.app import ApiState

__all__ = ["CARRIED", "PARTIAL_REASON", "Facade", "argument_failures", "refusal_error", "twin_context"]

log = logging.getLogger("es.mcp")

ASK_TOOL = "ask_news"  # the one tool whose turn may be refused (Part 06 §6.6)
PARTIAL_REASON = "low_confidence_partial"  # the one refusal reason a tool result carries as a success (§7.10)

# What the twin context keeps of the HTTP request's (``es.api.app.ApiMiddleware._context`` sets them; steps 4 to 6 add
# the key). Nothing a step resolves for one call (the meter, the rate reading, the outcome) crosses.
CARRIED = ("versions", "clock", "openapi", "raw_path", "services", "metering", "client_ip", "scheme", STARTED)


def twin_context(outer: AdmissionContext, tool: CatalogTool) -> AdmissionContext:
    """A context for ``tool``'s twin: the HTTP request's id, path (a problem's ``instance``), headers less those MCP
    does not honour (``Idempotency-Key``, ``Episteme-Api-Version``: the server's version is the current one), JSON
    accepted (``ask_news`` is the JSON form of EP-06), and a copy of the key's outcome."""
    dropped = ("idempotency-key", "episteme-api-version", "accept", "content-type", "content-length")
    headers = {k: v for k, v in outer.headers.items() if k not in dropped}
    headers["accept"] = "application/json"
    twin = AdmissionContext(outer.request_id, tool.twin.method, outer.path, b"", headers, entry=tool.twin)
    twin.extras.update({k: outer.extras[k] for k in CARRIED if k in outer.extras})
    found = outer.extras.get(AUTH)
    if isinstance(found, AuthOutcome):
        twin.extras[AUTH] = replace(found)
    return twin


_KEYWORD_REASONS: dict[str, Callable[[jsonschema.ValidationError], str]] = {
    "type": lambda e: f"must be {_type_words(e.validator_value)}",
    "maxLength": lambda e: f"at most {e.validator_value} characters",
    "minLength": lambda e: f"at least {e.validator_value} characters",
    "maximum": lambda e: f"at most {e.validator_value}",
    "minimum": lambda e: f"at least {e.validator_value}",
    "maxItems": lambda e: f"at most {e.validator_value} items",
    "minItems": lambda e: f"at least {e.validator_value} items",
    "pattern": lambda _e: "does not match the expected form",
    "format": lambda e: f"must be a {e.validator_value}",
    "enum": lambda e: "one of " + ", ".join(str(v) for v in e.validator_value),
    "const": lambda e: f"must be {e.validator_value}",
    "uniqueItems": lambda _e: "items must be unique",
}


def _type_words(value: Any) -> str:
    names = value if isinstance(value, list) else [value]
    return " or ".join(f"an {n}" if n[0] in "aeiou" else f"a {n}" for n in names)


def _schema_failures(error: jsonschema.ValidationError, schema: Mapping[str, Any]) -> list[InvalidParam]:
    """``invalid_params`` for one schema error: server templates and argument names, never a value."""
    if error.validator == "additionalProperties":
        allowed = set(schema.get("properties", {}))
        return [InvalidParam(name=str(n), reason="unknown parameter") for n in error.instance if n not in allowed]
    if error.validator == "required":
        return [InvalidParam(name=str(n), reason="required") for n in error.validator_value if n not in error.instance]
    if error.validator == "oneOf":
        names = " or ".join(b["required"][0] for b in schema.get("oneOf", []))
        return [InvalidParam(name=names.replace(" or ", "|"), reason=f"exactly one of {names}")]
    name = ".".join(str(p) for p in error.absolute_path) or "arguments"
    if name == "arguments" and error.validator == "type":
        return [InvalidParam(name=name, reason="must be an object")]
    reason = _KEYWORD_REASONS.get(str(error.validator))
    return [InvalidParam(name=name, reason=reason(error) if reason else "is not valid")]


def argument_failures(schema: Mapping[str, Any], arguments: Any) -> list[InvalidParam]:
    """Each way ``arguments`` fails ``schema`` (Draft 2020-12, formats checked), in a stable order."""
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)
    found: list[InvalidParam] = []
    for error in sorted(validator.iter_errors(arguments), key=lambda e: (list(e.absolute_path), str(e.validator))):
        for failure in _schema_failures(error, schema):
            if failure not in found:
                found.append(failure)
    return found


class Facade:
    """``tools/call`` for one application (its state, chain and catalog)."""

    def __init__(self, state: ApiState, catalog: Catalog) -> None:
        self.state = state
        self.catalog = catalog

    async def call(
        self, outer: AdmissionContext, name: str, arguments: Mapping[str, Any] | None
    ) -> types.CallToolResult:
        tool = self.catalog.get(name)
        if tool is None:
            raise MCPError(code=types.INVALID_PARAMS, message=f"Unknown tool: {name}")
        twin = twin_context(outer, tool)
        try:
            result = await self._call(twin, tool, dict(arguments or {}))
        except Exception as exc:  # a /v1 problem, or a failure the engine renders as one
            from es.api.app import as_problem  # noqa: PLC0415 -- es.api.app imports this module

            problem = _renamed(as_problem(twin, exc), tool)
            await self._settle(twin, problem.status)
            result = self._error(twin, problem)
        except BaseException:  # cancelled: the stream closed (a client cancel, a deadline, the server stopping)
            with anyio.CancelScope(shield=True):
                await self._settle(twin, 503)
            raise
        quota = episteme_quota(twin)  # §1.13.3: the call reached step 9 (a JSON answer has not started yet)
        if quota is not None:
            outer.extras[QUOTA_AT_OPEN] = quota
        return result

    async def _call(self, twin: AdmissionContext, tool: CatalogTool, arguments: dict[str, Any]) -> types.CallToolResult:
        chain = self.state.chain
        await chain.run_steps(twin, Step.SCOPE, Step.SCOPE)
        failures = argument_failures(tool.tool.input_schema, arguments)
        if failures:
            raise invalid_request("The arguments do not match the tool's input schema.", failures)
        call = tool.call_for(arguments)
        twin.method, twin.entry = call.entry.method, call.entry
        twin.path_params, twin.raw_query, twin.body = call.path_params, call.raw_query, call.body
        if call.body:
            twin.headers["content-type"] = "application/json"
        self._mark_surface(twin)
        await chain.run_steps(twin, Step.VALIDATION, Step.DAILY_QUOTA)
        self._mark_surface(twin)
        payload = await call.entry.handler(twin)
        if isinstance(payload, EventStream):
            raise RuntimeError(f"{call.entry.ep_id} streamed a tool call")
        from es.api.app import render_body  # noqa: PLC0415 -- es.api.app imports this module

        body = json.loads(render_body(self.state, call.entry, payload))
        refused = refusal_error(body) if tool.name == ASK_TOOL else None
        text = refused if refused is not None else render(tool.name, body)
        await self._settle(twin, call.entry.success_status)  # rendered first: a renderer's failure is a refusal
        return types.CallToolResult(
            content=[types.TextContent(text=text)], structured_content=body, is_error=refused is not None
        )

    @staticmethod
    def _mark_surface(twin: AdmissionContext) -> None:
        from es.shell.metering import meter_state  # noqa: PLC0415

        state = meter_state(twin)
        if state is not None:
            state.surface = "mcp"

    async def _settle(self, twin: AdmissionContext, status: int) -> None:
        if twin.entry is not None and not twin.extras.get(SETTLED):
            self._mark_surface(twin)
            await self.state.chain.settle(twin, status)

    def _error(self, twin: AdmissionContext, problem: ProblemError) -> types.CallToolResult:
        version = (twin.api_version or current_version(self.state.versions)).version
        body = render_problem(
            problem, instance=twin.path, request_id=twin.request_id, api_version=version, brand=self.state.brand
        )
        return types.CallToolResult(
            content=[types.TextContent(text=problem_text(body))], structured_content=body, is_error=True
        )


def _renamed(problem: ProblemError, tool: CatalogTool) -> ProblemError:
    """A refusal after the schema check (step 8's strict parse, a handler's cursor check) names the REST members
    (``q``, ``first``, ``after``); the caller sent the tool's (``query``, ``limit``, ``cursor``)."""
    listed = problem.extensions.get("invalid_params")
    if problem.spec.slug != "invalid-request" or not listed:
        return problem
    renamed = []
    for param in listed:
        member, dot, rest = str(param["name"]).partition(".")  # an item keeps its path: sources.0
        renamed.append(InvalidParam(name=tool.tool_name_of(member) + dot + rest, reason=param["reason"]))
    return invalid_request(problem.detail, renamed, status=problem.status)


def refusal_error(body: Mapping[str, Any]) -> str | None:
    """The text of an Ask turn that is a tool error: one refused for any reason but ``low_confidence_partial`` (a
    partial answer is a result). None for any other body."""
    data = body.get("data")
    refusal = data.get("refusal") if isinstance(data, Mapping) else None
    if not isinstance(refusal, Mapping) or refusal.get("reason") == PARTIAL_REASON:
        return None
    return refusal_text(str(refusal.get("reason")), refusal.get("redirect"))
