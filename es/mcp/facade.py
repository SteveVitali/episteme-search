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

``ask_news`` (§7.12) runs EP-06's JSON form under the turn's own deadline (``ask_deadline_s``). With a client
``progressToken`` it reports the turn's stages as ``notifications/progress`` (``AskProgress``): ``retrieving``,
``generating`` (again every 10 s while Claude writes) and ``checking citations``, fixed strings with a rising count.
Without one the SDK's SSE keep-alive alone holds the stream open. A closed response stream cancels the call: the
turn stops its Claude stream and settles as Part 06 §6.9 says (``es.llm.ask.answer``).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import anyio
import jsonschema
import mcp_types as types
from mcp.shared.exceptions import MCPError

from es.api.problems import InvalidParam, ProblemError, invalid_request, render_problem
from es.api.registry import EndpointEntry
from es.api.sse import EventStream
from es.api.versioning import current_version
from es.mcp.catalog import Catalog, CatalogTool
from es.mcp.errors import problem_text, refusal_text
from es.mcp.render import ai_label, notice_lines, render
from es.shell.admission import SETTLED, STARTED, AdmissionContext, Step
from es.shell.auth import AUTH, AuthOutcome
from es.shell.quota_header import QUOTA_AT_OPEN, episteme_quota
from es.shell.request_log import UNITS_KEY

if TYPE_CHECKING:
    from es.api.app import ApiState

__all__ = [
    "CARRIED",
    "DOCUMENT_TEMPLATE",
    "GENERATING_EVERY_S",
    "PARTIAL_REASON",
    "AskProgress",
    "Facade",
    "ProgressSend",
    "argument_failures",
    "refusal_error",
    "twin_context",
]

log = logging.getLogger("es.mcp")

ASK_TOOL = "ask_news"  # the one tool whose turn may be refused (Part 06 §6.6)
PARTIAL_REASON = "low_confidence_partial"  # the one refusal reason a tool result carries as a success (§7.10)
# §7.10 "Resources": the one template, read through EP-02.
DOCUMENT_TEMPLATE = "episteme://v1/documents/{document_id}"
_DOCUMENT_URI = DOCUMENT_TEMPLATE.removesuffix("{document_id}")
_DOCUMENT_ENDPOINT = 2
_CLIENT_ERRORS = frozenset({400, 403, 404})  # a problem with these statuses is -32602 on resources/read, else -32603
GENERATING_EVERY_S = 10.0  # §7.12: `generating` is repeated every 10 s
_PROGRESS_DRAIN_S = 1.0  # what is left to send when the turn has ended, so the result follows its last stage

# `notifications/progress` for the call's token: (progress, message). The SDK's sender, or a test's.
ProgressSend = Callable[[float, str], Awaitable[None]]


class AskProgress:
    """The stages of one ``ask_news`` turn as ``notifications/progress`` (§7.12): sent in order by one task, each with
    the next count, ``generating`` again every ``every_s`` until the next stage. ``stage`` is the engine's hook
    (``es.llm.ask.Progress``) and never waits; a send that fails (the stream closed) is dropped."""

    def __init__(self, send: ProgressSend, every_s: float | None = None) -> None:
        self._send, self._every_s = send, every_s if every_s is not None else GENERATING_EVERY_S
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._count = 0
        self._task = asyncio.create_task(self._run(), name="mcp-ask-progress")

    def stage(self, name: str) -> None:
        self._queue.put_nowait(name)

    async def _run(self) -> None:
        from es.llm.ask import GENERATING  # noqa: PLC0415 -- the Claude side loads only with a turn

        current: str | None = None
        while True:
            try:
                async with asyncio.timeout(self._every_s if current == GENERATING else None):
                    name = await self._queue.get()
            except TimeoutError:
                name = GENERATING
            if name is None:
                return
            current = name
            self._count += 1
            try:
                await self._send(float(self._count), name)
            except Exception:
                log.debug("ask_news progress %r not sent", name)

    async def aclose(self, *, drain: bool) -> None:
        """Stop; with ``drain``, after what was reported is sent (bounded), so the result comes after it."""
        self._queue.put_nowait(None)
        if drain:
            done, _ = await asyncio.wait({self._task}, timeout=_PROGRESS_DRAIN_S)
            if done:
                return
        self._task.cancel()


# What the twin context keeps of the HTTP request's (``es.api.app.ApiMiddleware._context`` sets them; steps 4 to 6 add
# the key). Nothing a step resolves for one call (the meter, the rate reading, the outcome) crosses.
# The request line's units holder (UNITS_KEY) is shared, so a tool call's usage reaches the HTTP request's line.
CARRIED = (
    "versions",
    "clock",
    "openapi",
    "raw_path",
    "services",
    "metering",
    "client_ip",
    "scheme",
    STARTED,
    UNITS_KEY,
)


def twin_context(outer: AdmissionContext, tool: CatalogTool | EndpointEntry) -> AdmissionContext:
    """A context for ``tool``'s twin (or an endpoint's, for a resource read): the HTTP request's id, path (a problem's
    ``instance``), headers less those MCP does not honour (``Idempotency-Key``, ``Episteme-Api-Version``: the server's
    version is the current one), JSON accepted (``ask_news`` is the JSON form of EP-06), and a copy of the key's
    outcome."""
    entry = tool.twin if isinstance(tool, CatalogTool) else tool
    dropped = ("idempotency-key", "episteme-api-version", "accept", "content-type", "content-length")
    headers = {k: v for k, v in outer.headers.items() if k not in dropped}
    headers["accept"] = "application/json"
    twin = AdmissionContext(outer.request_id, entry.method, outer.path, b"", headers, entry=entry)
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
        self, outer: AdmissionContext, name: str, arguments: Mapping[str, Any] | None,
        progress: ProgressSend | None = None,
    ) -> types.CallToolResult:  # fmt: skip
        """One call. ``progress`` sends ``notifications/progress`` to a client that asked for them: only
        ``ask_news`` reports (§7.12)."""
        tool = self.catalog.get(name)
        if tool is None:
            raise MCPError(code=types.INVALID_PARAMS, message=f"Unknown tool: {name}")
        twin = twin_context(outer, tool)
        reporter = AskProgress(progress) if progress is not None and tool.name == ASK_TOOL else None
        if reporter is not None:
            from es.api.routes.ask import ASK_PROGRESS  # noqa: PLC0415 -- the route imports the registry, which imports us

            twin.extras[ASK_PROGRESS] = reporter.stage
        try:
            result = await self._call(twin, tool, dict(arguments or {}))
            if reporter is not None:
                await reporter.aclose(drain=True)
        except Exception as exc:  # a /v1 problem, or a failure the engine renders as one
            from es.api.app import as_problem  # noqa: PLC0415 -- es.api.app imports this module

            problem = _renamed(as_problem(twin, exc), tool)
            with anyio.CancelScope(shield=True):  # a close now must not skip the settlement (bounded: the drain's 1 s)
                if reporter is not None:
                    await reporter.aclose(drain=True)
                await self._settle(twin, problem.status)
            result = self._error(twin, problem)
        except BaseException:  # cancelled: the stream closed (a client cancel, a deadline, the server stopping)
            with anyio.CancelScope(shield=True):
                if reporter is not None:
                    await reporter.aclose(drain=False)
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

    async def read_resource(self, outer: AdmissionContext, uri: str) -> types.ReadResourceResult:
        """``resources/read`` of the document template: EP-02 through the shared engine (scope, steps 8 to 11, the
        handler, the response check, step 13), so endpoint 2, ``read_daily`` and ``surface = mcp``. A problem is a
        JSON-RPC error with the problem in ``data``: ``-32602`` for a 400, 403 or 404, ``-32603`` otherwise (O1)."""
        entry = next((e for e in self.state.registry if e.endpoint_id == _DOCUMENT_ENDPOINT), None)
        if entry is None:
            raise MCPError(code=types.INVALID_PARAMS, message=f"Unknown resource: {uri}")
        twin = twin_context(outer, entry)
        try:
            document_id = uri.removeprefix(_DOCUMENT_URI)
            if not uri.startswith(_DOCUMENT_URI) or not document_id or "/" in document_id:
                raise invalid_request(
                    "This server reads one resource template.", [InvalidParam(name="uri", reason="unknown resource")]
                )
            await self.state.chain.run_steps(twin, Step.SCOPE, Step.SCOPE)
            twin.path_params = {"document_id": document_id}
            self._mark_surface(twin)
            await self.state.chain.run_steps(twin, Step.VALIDATION, Step.DAILY_QUOTA)
            self._mark_surface(twin)
            payload = await entry.handler(twin)
            if isinstance(payload, EventStream):  # EP-02 answers with a body, never a stream
                raise TypeError("EP-02 answered with a stream")
            from es.api.app import render_body  # noqa: PLC0415 -- es.api.app imports this module

            text = render_body(self.state, entry, payload).decode("utf-8")
            await self._settle(twin, entry.success_status)
        except Exception as exc:
            from es.api.app import as_problem  # noqa: PLC0415 -- es.api.app imports this module

            problem = as_problem(twin, exc)
            await self._settle(twin, problem.status)
            body = self._problem_body(twin, problem)
            code = types.INVALID_PARAMS if problem.status in _CLIENT_ERRORS else types.INTERNAL_ERROR
            raise MCPError(code=code, message=problem_text(body), data=body) from None
        except BaseException:  # cancelled: the stream closed
            with anyio.CancelScope(shield=True):
                await self._settle(twin, 503)
            raise
        return types.ReadResourceResult(
            contents=[types.TextResourceContents(uri=uri, mime_type="application/json", text=text)]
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

    def _problem_body(self, twin: AdmissionContext, problem: ProblemError) -> dict[str, Any]:
        version = (twin.api_version or current_version(self.state.versions)).version
        return render_problem(
            problem, instance=twin.path, request_id=twin.request_id, api_version=version, brand=self.state.brand
        )

    def _error(self, twin: AdmissionContext, problem: ProblemError) -> types.CallToolResult:
        body = self._problem_body(twin, problem)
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
    partial answer is a result). None for any other body. ADR-065's form, then the turn's AI label (whether a model
    was called, and which: REQ-C4-32's MCP leg) and its notices (§7.11)."""
    data = body.get("data")
    refusal = data.get("refusal") if isinstance(data, Mapping) else None
    if not isinstance(data, Mapping) or not isinstance(refusal, Mapping) or refusal.get("reason") == PARTIAL_REASON:
        return None
    lines = [refusal_text(str(refusal.get("reason")), refusal.get("redirect")), ai_label(data), *notice_lines(body)]
    return "\n".join(lines)
