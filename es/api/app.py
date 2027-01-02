"""The `/v1` application (Part 01 §1.2 to §1.7, Part 08 §8.6): only registry entries are mounted; every request runs the
admission chain; every response carries a minted request id and the version it was served under; every non-2xx
response is a problem document.

Step 2 runs in ``ApiMiddleware`` before routing, because it decides 404 and 405: first the leak detection of M1.2b
(plain HTTP, a credential in the URL; ``es.shell.leaks``), then ``transport_checks``: URL length (4 KiB, 400), path
(404), method (405 with ``Allow``), body size (16 KiB, 413) and media type (``application/json``, UTF-8, 415). Step 3
runs next in the middleware, whether step 2 admitted the request or refused it (the refusal is held): L1b and L2
(``es.shell.limits.PerIpLayer``), then a detected leak's revocation. Outside ``/v1`` the middleware runs the plain-HTTP
rule and the per-IP layer the same way (a per-IP refusal there is a plain page). The per-IP layer's ``finish`` runs
once every response is known. Steps 4 to 11 and settlement run in the route (``_endpoint``); steps 4 to 7 are
authentication, suspension and scopes (``es.shell.auth``, M1.2a); step 8 (``validate``) negotiates the version and
parses the request strictly; step 9 is ``api_rate`` (``es.shell.limits.ApiRate``, on the production pool). Every
request, inside ``/v1`` or not, has its client address resolved once by ``es.shell.client_ip`` into
``ctx.extras["client_ip"]`` (``None`` for a non-global peer, which logs ``client-ip-lost`` in production). A response
is validated against its schema, its envelope rules and the installed response checks before it is sent; a failure
withholds it as 500 ``contract-violation`` (never trimmed and sent).

EP-18 (``POST /v1/mcp``) is a Starlette route to ``es.mcp.transport.McpTransport``, not an operation: after steps 2
and 3 here, it runs steps 4 to 6 itself and the SDK answers in JSON-RPC; each tool call runs steps 7 to 13 on a
context of its own through ``es.mcp.facade`` (``render_body`` and ``as_problem`` are the engine's halves it shares).
Its session manager runs inside the application's lifespan (ADR-065).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

import psycopg
from fastapi import FastAPI
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from es.api.envelope import envelope_violations
from es.api.openapi import build_document, document_violations
from es.api.problems import PROBLEM_MEDIA_TYPE, PROBLEMS, ProblemError, invalid_request, not_found, render_problem
from es.api.projection import display_check
from es.api.registry import (
    MCP_TOOLS,
    OUTSIDE_OPENAPI,
    REGISTRY,
    EndpointEntry,
    check_registry,
    registry_violations,
    tools_in,
)
from es.api.services import SERVICES, ApiServices, production_services
from es.api.sse import DONE, SSE_HEADERS, EventStream, EventStreamResponse, StreamHooks
from es.api.strict import parse_request
from es.api.versioning import VERSIONS, ApiVersion, check_policy, current_version, negotiate
from es.clock import SYSTEM_CLOCK, Clock
from es.config.brand import BRAND, Brand
from es.config.edge import EdgeSettings, load_edge
from es.config.secrets import SecretFiles, database_conninfo
from es.config.settings import Settings
from es.console.headers import page_headers
from es.console.legal import load_values as load_legal_values
from es.console.legal import require_values as require_legal_values
from es.console.pages import error_page
from es.console.routes import console_routes, is_console_path
from es.console.signin import Console
from es.console.site import Site
from es.console.status import CURRENT as STATUS_LINE
from es.console.status import StatusLine
from es.db.window import require_window
from es.monitors.cursor import CURSOR_KEY_FILE, load_cursor_key
from es.monitors.guarded import GuardedClient
from es.monitors.ping import SignedPing
from es.monitors.ports import MonitorPorts
from es.monitors.secrets import MASTER_FILE, load_master, rederiver
from es.obs.metrics import log_metrics_every
from es.ops.health import HEALTH_PATH, HealthCheck
from es.ops.probe_stream import PROBE_KEY_FILE, probe_route
from es.shell.admission import (
    DB_UNAVAILABLE_RETRY_AFTER_S,
    DEFER_SETTLEMENT,
    SETTLE_AT_CLOSE,
    SETTLED,
    STARTED,
    AdmissionChain,
    AdmissionContext,
    Hook,
    Step,
)
from es.shell.auth import install_authentication
from es.shell.client_ip import resolve_client
from es.shell.idempotency import IDEMPOTENCY, REPLAYED_HEADER, Claim, IdempotencyStore, Replayed, StoredResponse
from es.shell.keys import KeyStore, PgKeyStore
from es.shell.leaks import LeakGuard, PgRevoker, Revoker
from es.shell.limits import ApiRate, PerIpLayer, PerIpRefusal
from es.shell.metering import METERING, Outcome, QuotaMeter, defer_to_stream_close, meter_state
from es.shell.notices import AccountNotices, PolicyCache
from es.shell.quota_header import HEADER as QUOTA_HEADER
from es.shell.quota_header import episteme_quota, snapshot_at_stream_open
from es.shell.request_log import UNITS_KEY, RequestLog, Units
from es.shell.secret_scanning import secret_scanning_route
from es.vendors.github import github_client

__all__ = [
    "API_POOL_MAX",
    "API_POOL_MIN",
    "MAX_BODY_BYTES",
    "MAX_URL_BYTES",
    "START_CHECK_TIMEOUT_S",
    "ApiState",
    "ResponseCheck",
    "as_problem",
    "check_window_at_open",
    "create_app",
    "install_log_context",
    "mint_request_id",
    "production_app",
    "render_body",
    "request_id_var",
]

log = logging.getLogger("es.api")

MAX_BODY_BYTES = 16 * 1024  # §1.3.1
MAX_URL_BYTES = 4 * 1024  # §1.3.1
API_POOL_MAX = 8  # Part 03 §3.1: 8 pooled connections at most in each of the 2 API workers
# Kept open while idle: a hybrid search's dense leg takes a second connection only when one is free at once (Part 05
# §5.1.3), so with one the legs of every search on a quiet worker would run in series (ADR-018 §2).
API_POOL_MIN = 2
START_CHECK_TIMEOUT_S = 10.0  # the window check at pool open waits this long for a connection


async def check_window_at_open(pool: AsyncConnectionPool[Any]) -> None:
    """REQ-F2-17 in each worker: a NULL ``search_window()`` refuses the start (``WindowUnsetError``). A database not
    answering is not a refusal: the worker starts and answers 503 until it does, as before the check, so a worker
    respawned during an outage does not fail its start in a loop (``python -m es.api`` checked once before forking)."""
    try:
        async with pool.connection(timeout=START_CHECK_TIMEOUT_S) as conn:
            await require_window(conn)
    except psycopg.Error as exc:  # a PoolTimeout is an OperationalError
        log.warning("window check at start skipped: database unavailable (%s)", type(exc).__name__)


request_id_var: ContextVar[str | None] = ContextVar("es_request_id", default=None)


def mint_request_id() -> str:
    """§1.4.3: 32 lowercase hex characters, 128 random bits, never derived from anything the client sent."""
    return secrets.token_hex(16)


def install_log_context() -> None:
    """Every log record carries ``request_id``: the id of the request being served, or ``None`` outside one."""
    previous = logging.getLogRecordFactory()
    if getattr(previous, "es_request_id", False):
        return

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.request_id = request_id_var.get()
        return record

    factory.es_request_id = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


# A response check (the contract-violation hook): the entry and the rendered body in, its violations out. Every
# application runs the display check of Part 02 §2.1 (``es.api.projection.display_check``: the blurb switch and the
# derived summary members of §1.9.2).
ResponseCheck = Callable[[EndpointEntry, dict[str, Any]], list[str]]


@dataclass
class ApiState:
    clock: Clock
    versions: Sequence[ApiVersion]
    registry: Sequence[EndpointEntry]
    chain: AdmissionChain
    response_checks: list[ResponseCheck] = field(default_factory=list)
    matchers: list[tuple[re.Pattern[str], EndpointEntry]] = field(default_factory=list)
    openapi: Callable[[], dict[str, Any]] | None = None  # the application's document (EP-17 serves it)
    mode: str = "production"  # Settings.mode: client-ip-lost fires in production only
    edge: EdgeSettings | None = None
    ip_key: bytes | None = None  # the HMAC key of per-IP subjects (M1.2b's layers read it here)
    keys: KeyStore | None = None  # step 5's store (None: the fail-closed stand-in of an OpenAPI-only application)
    per_ip: PerIpLayer | None = None  # step 3: L1b and L2, in process (set by create_app)
    leaks: LeakGuard = field(default_factory=LeakGuard)  # step 2's detection and step 3's revocation
    services: ApiServices | None = None  # the database-backed endpoints' (EP-01, EP-07; es.api.services)
    brand: Brand = BRAND  # config/brand.toml: the problem-type base and the deprecation link
    metering: QuotaMeter | None = None  # steps 11 and 13 (M3.1; es.shell.metering)
    idempotency: IdempotencyStore | None = None  # step 10 (M3.2; es.shell.idempotency)
    console: Console | None = None  # the console's process inputs (M4b.1; es.console.signin)
    site: Site | None = None  # the built docs, `/` and the changelog (M4b.3; es.console.site)
    status: StatusLine | None = None  # the console pages' status line (M4b.3; es.console.status)
    health: HealthCheck | None = None  # /healthz's reads (M4c.3a; es.ops.health); without it: 503 "starting"
    request_log: RequestLog = field(default_factory=RequestLog)  # §9.11's one line per request (M4c.3a)


def _matcher(path: str) -> re.Pattern[str]:
    return re.compile("^" + re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>[^/]+)", re.escape(path)) + "$")


_JSON = re.compile(r"^application/json\s*(;\s*charset\s*=\s*\"?utf-8\"?\s*)?$", re.IGNORECASE)


class _ClientGone(Exception):
    """The client disconnected before its body arrived: the request is abandoned, nothing is answered."""


def _is_v1(path: str) -> bool:
    return path == "/v1" or path.startswith("/v1/")


async def _read_body(ctx: AdmissionContext, receive: Receive) -> bytes:
    declared = ctx.headers.get("content-length")
    if declared is not None and declared.strip().isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ProblemError("payload-too-large", "The request body is larger than 16 KiB.")
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise _ClientGone
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise ProblemError("payload-too-large", "The request body is larger than 16 KiB.")
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


class _NoKeyStore:
    """The key store of an application built without one: every lookup fails, so nothing authenticates."""

    async def lookup(self, secret_hash: bytes) -> None:
        raise RuntimeError("this application has no key store")


def transport_checks(state: ApiState) -> Callable[[AdmissionContext], Any]:
    """Step 2's application checks, in order: URL length, path, method, body size, media type."""

    async def check(ctx: AdmissionContext) -> None:
        url_bytes = len(ctx.extras["raw_path"]) + (len(ctx.raw_query) + 1 if ctx.raw_query else 0)
        if url_bytes > MAX_URL_BYTES:
            raise invalid_request("The URL is longer than 4 KiB.")
        matches = [(m, entry) for pattern, entry in state.matchers if (m := pattern.match(ctx.path))]
        if not matches:
            raise not_found()
        allowed = sorted({entry.method for _, entry in matches})
        chosen = next(((m, e) for m, e in matches if e.method == ctx.method), None)
        if chosen is None:
            raise ProblemError(
                "method-not-allowed", "The path does not support this method.", headers={"Allow": ", ".join(allowed)}
            )
        ctx.entry, ctx.path_params = chosen[1], chosen[0].groupdict()
        ctx.body = await _read_body(ctx, ctx.extras["receive"])
        if ctx.body:
            if _JSON.fullmatch(ctx.headers.get("content-type", "").strip()) is None:
                raise ProblemError("unsupported-media-type", "The request body must be application/json.")
            try:
                ctx.body.decode("utf-8")
            except UnicodeDecodeError:
                raise ProblemError("unsupported-media-type", "The request body must be UTF-8.") from None

    return check


def validate(state: ApiState) -> Callable[[AdmissionContext], Any]:
    """Step 8: the dated version (§1.4.4), then strict input (§1.5.3)."""

    async def check(ctx: AdmissionContext) -> None:
        resolution = negotiate(
            ctx.headers.get("episteme-api-version"), state.versions, state.clock.today(), state.brand
        )
        ctx.api_version, ctx.version_headers = resolution.version, resolution.headers
        try:
            query = parse_qsl(ctx.raw_query.decode("ascii"), keep_blank_values=True, errors="strict")
        except UnicodeError:
            raise invalid_request("The query string is not valid UTF-8.") from None
        if ctx.entry is None:  # step 2 matched the path before this step runs
            raise RuntimeError("validation before routing")
        ctx.parsed = parse_request(ctx.entry.request_model, path_params=ctx.path_params, query=query, body=ctx.body)

    return check


def _json(body: Any) -> bytes:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _render(state: ApiState, entry: EndpointEntry, payload: BaseModel) -> bytes:
    """The response body, or ``contract-violation`` if it fails its schema, envelope rules or a response check."""
    if entry.response_model is None:
        raise RuntimeError(f"{entry.ep_id} answers without a body")
    return _checked(
        state, entry, entry.response_model, payload,
        lambda body: envelope_violations(entry.envelope, entry.carries_documents, body),
    )  # fmt: skip


def render_body(state: ApiState, entry: EndpointEntry, payload: BaseModel) -> bytes:
    """``_render`` for the MCP façade: a tool's ``structuredContent`` is the body REST would send."""
    return _render(state, entry, payload)


def _render_event(state: ApiState, entry: EndpointEntry, event: str, payload: BaseModel) -> bytes:
    """The data of one event of a stream, checked as a response body is; ``done`` is the response body."""
    return _render(state, entry, payload) if event == DONE else _checked(state, entry, entry.events[event], payload)


def _checked(
    state: ApiState, entry: EndpointEntry, model: type[BaseModel], payload: BaseModel,
    rules: Callable[[dict[str, Any]], list[str]] = lambda _: [],
) -> bytes:  # fmt: skip
    try:
        sent = payload.model_dump(mode="json")
        body = model.model_validate(sent).model_dump(mode="json")
        # Withheld, never trimmed (§1.7): a member the model would drop or a value it would coerce is a violation.
        violations = [] if body == sent else ["schema: the response model would trim or coerce the response"]
        violations += rules(body)
        for response_check in state.response_checks:
            violations.extend(response_check(entry, body))
    except ValidationError as exc:
        violations = [f"schema: {e['type']} at {'.'.join(str(p) for p in e['loc'])}" for e in exc.errors()]
    if violations:
        log.error("contract-violation on %s: %s", entry.ep_id, "; ".join(violations))
        raise ProblemError("contract-violation", "The response failed its own checks and was withheld.")
    return _json(body)


def _as_problem(ctx: AdmissionContext, exc: Exception) -> ProblemError:
    """§1.7's problem for a failure that reached the application's edge; only its class is logged."""
    if isinstance(exc, ProblemError):
        return exc
    where = ctx.entry.ep_id if ctx.entry else "-"
    if isinstance(exc, psycopg.OperationalError):  # the database is unavailable (a pool timeout included)
        log.error("database unavailable on %s: %s", where, type(exc).__name__)
        return ProblemError(
            "service-unavailable", "The service is briefly unavailable.", retry_after=DB_UNAVAILABLE_RETRY_AFTER_S
        )
    log.error("internal error on %s: %s", where, type(exc).__name__)
    return ProblemError("internal", "An unexpected error occurred.")


def as_problem(ctx: AdmissionContext, exc: Exception) -> ProblemError:
    """``_as_problem`` for the MCP façade: a tool error carries the problem REST would answer."""
    return _as_problem(ctx, exc)


def _problem_document(state: ApiState, ctx: AdmissionContext, problem: ProblemError) -> bytes:
    version = (ctx.api_version or current_version(state.versions)).version
    return _json(render_problem(
        problem, instance=ctx.path, request_id=ctx.request_id, api_version=version, brand=state.brand
    ))  # fmt: skip


def _streamed(state: ApiState, entry: EndpointEntry, ctx: AdmissionContext, stream: EventStream) -> Response:
    """A streamed answer (``es.api.sse``). ``Episteme-Quota`` is the one at its open (§1.13.3), and it settles and
    completes its claim when it closes (§8.6, §1.8)."""
    snapshot_at_stream_open(ctx)
    claim = ctx.extras.get(IDEMPOTENCY)

    def problem(exc: Exception) -> tuple[ProblemError, bytes]:
        found = _as_problem(ctx, exc)
        return found, _problem_document(state, ctx, found)

    hooks = StreamHooks(
        lambda event, payload: _render_event(state, entry, event, payload), problem, ctx.extras[SETTLE_AT_CLOSE]
    )
    record = claim.stream() if isinstance(claim, Claim) else None
    return EventStreamResponse(stream, hooks, record, ctx.response_headers)


def _endpoint(state: ApiState, entry: EndpointEntry) -> Callable[[Request], Any]:
    async def endpoint(request: Request) -> Response:
        ctx: AdmissionContext = request.scope["state"]["es_ctx"]
        try:
            await state.chain.run_after_transport(ctx)
        except Replayed as replay:  # step 10 found a completed record: nothing else runs (§1.8)
            return await _replay(state, ctx, replay.stored)
        claim = ctx.extras.get(IDEMPOTENCY)
        if isinstance(claim, Claim):  # a creating route renders inside its transaction (Claim.complete_in)
            claim.render = lambda payload: (entry.success_status, _render(state, entry, payload))
        payload = await entry.handler(ctx)
        if isinstance(payload, EventStream):
            defer_to_stream_close(ctx)
        if ctx.extras.get(DEFER_SETTLEMENT):  # a stream settles at its close, a disconnect included (§8.6)

            async def settle_at_close(status: int) -> None:
                await state.chain.settle(ctx, status)

            ctx.extras[SETTLE_AT_CLOSE] = settle_at_close
        if isinstance(payload, EventStream):
            return _streamed(state, entry, ctx, payload)
        if isinstance(claim, Claim) and claim.rendered is not None:
            content = claim.rendered
        else:
            content = b"" if entry.response_model is None else _render(state, entry, payload)
        if isinstance(claim, Claim):
            media = "application/json" if content else None
            await claim.finish(entry.success_status, media, content, ctx.response_headers.get("Location"))
        if not ctx.extras.get(DEFER_SETTLEMENT):  # JSON: settle after the handler, before the body is sent (§8.6)
            await state.chain.settle(ctx, entry.success_status)
        return Response(
            content, status_code=entry.success_status, headers=ctx.response_headers,
            media_type="application/json" if content else None,
        )  # fmt: skip

    endpoint.__name__ = entry.operation_id
    return endpoint


async def _replay(state: ApiState, ctx: AdmissionContext, stored: StoredResponse) -> Response:
    """§1.8's replay: the stored status, Content-Type, Location and body (or SSE events, in order), with
    ``Idempotent-Replayed: true``; the middleware adds the new request id and the current ``rate_minute``. It settles as
    §8.6's replay (an ``unmetered`` event for a 2xx; no daily charge). A stored problem's ``request_id`` is re-stamped
    with this response's id, which §1.4.3 makes the same 128 bits (ADR-045 §5)."""
    metered = meter_state(ctx)
    if metered is not None:
        metered.select(Outcome.REPLAY)
    await state.chain.settle(ctx, stored.status)
    headers = {REPLAYED_HEADER: "true"}
    if stored.location is not None:
        headers["Location"] = stored.location
    if stored.events is not None:
        frames = stored.events

        async def events() -> AsyncIterator[bytes]:
            for frame in frames:
                yield frame.encode()

        return StreamingResponse(events(), stored.status, {**headers, **SSE_HEADERS})
    body = stored.body or b""
    if stored.content_type == PROBLEM_MEDIA_TYPE and body:
        problem = json.loads(body)
        problem["request_id"] = ctx.request_id
        body = json.dumps(problem, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(body, stored.status, headers, media_type=stored.content_type)


def _health_route(state: ApiState) -> Route:
    """``GET /healthz`` (Part 09 §9.9; ``es.ops.health``): 200 with §9.9's body, or the 503 problem naming the state."""

    async def healthz(request: Request) -> Response:
        ctx: AdmissionContext = request.scope["state"]["es_ctx"]
        check = state.health or HealthCheck(None, None)
        reading = await check.read()
        if reading.ok:
            address = ctx.extras.get("client_ip")
            body = check.body(reading, str(address.address) if address is not None else None)
            return Response(_json(body), 200, media_type="application/json")
        problem = ProblemError("service-unavailable", reading.state, retry_after=DB_UNAVAILABLE_RETRY_AFTER_S)
        return Response(_problem_document(state, ctx, problem), 503, problem.headers, PROBLEM_MEDIA_TYPE)

    return Route(HEALTH_PATH, healthz, methods=["GET"])


def _problem_for_http_exception(request: Request, exc: Exception) -> Response:
    """A routing refusal outside ``/v1`` (404, 405) as a problem: §1.7 covers every application response; on a console
    path, the console's HTML error page (M4b.1)."""
    assert isinstance(exc, HTTPException)  # noqa: S101 -- registered for HTTPException only
    if is_console_path(request.url.path):  # a console path answers HTML, errors included (Part 08 §8.9)
        titles = {404: "Page not found", 405: "Method not allowed"}
        title = titles.get(exc.status_code, "Request refused")
        return error_page(exc.status_code, title, "This request cannot be served.", headers=dict(exc.headers or {}))
    ctx: AdmissionContext = request.scope["state"]["es_ctx"]
    slug = {404: "not-found", 405: "method-not-allowed"}.get(exc.status_code) or next(
        (s for s, p in PROBLEMS.items() if p.status == exc.status_code), "internal"
    )
    problem = ProblemError(slug, PROBLEMS[slug].title + ".", headers=dict(exc.headers or {}))
    version = current_version(ctx.extras["versions"]).version
    brand = request.app.state.es.brand
    body = render_problem(problem, instance=ctx.path, request_id=ctx.request_id, api_version=version, brand=brand)
    content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(content, problem.status, headers=problem.headers, media_type=PROBLEM_MEDIA_TYPE)


async def _plain_refusal(refusal: PerIpRefusal, send: Send) -> None:
    """A per-IP 429 outside ``/v1``: a plain page with ``Retry-After`` (§8.5)."""
    content = b"Too many requests from this address; retry later.\n"
    headers = [
        (b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(content)).encode()),
        (b"retry-after", str(refusal.retry_after).encode()),
    ]  # fmt: skip
    await send({"type": "http.response.start", "status": 429, "headers": headers})
    await send({"type": "http.response.body", "body": content})


class ApiMiddleware:
    """Mints the request id for every response. On ``/v1`` it runs step 2, renders every refusal as a problem and
    sets the headers of §1.4.2; other paths (health, console, legal: Parts 08 and 09) pass through to their routes."""

    def __init__(self, app: ASGIApp, state: ApiState) -> None:
        self.app = app
        self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = mint_request_id()
        token = request_id_var.set(request_id)
        started = time.monotonic()
        ctx = self._context(request_id, scope, receive)
        ctx.extras[STARTED] = started
        sent: dict[str, Any] = {"status": None}
        scope.setdefault("state", {})["es_ctx"] = ctx
        if not _is_v1(ctx.path):
            try:
                await self._outside_v1(ctx, scope, receive, send, (sent, started))
            finally:
                request_id_var.reset(token)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                sent["status"] = message["status"]
                message["headers"] = self._headers(ctx, message["status"], message.get("headers", []))
            await send(message)

        services = self.state.services
        try:
            with services.closing.request() if services is not None else nullcontext():
                await self._v1(ctx, scope, receive, send_with_headers, sent)
        finally:
            self._finish_per_ip(ctx, sent["status"])
            self.state.request_log.write(ctx, sent["status"], started, ctx.entry.path if ctx.entry else "-")
            request_id_var.reset(token)

    async def _v1(
        self, ctx: AdmissionContext, scope: Scope, receive: Receive, send: Send, sent: dict[str, Any]
    ) -> None:
        try:
            await self._require_gate()
            await self._steps_2_and_3(ctx)
            body, replayed = ctx.body, False

            async def replay() -> Message:
                nonlocal replayed
                if replayed:
                    return await receive()
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}

            await self.app(scope, replay, send)
        except _ClientGone:
            log.info("client disconnected before its body arrived")
        except asyncio.CancelledError:
            await self._cut(ctx)
            raise
        except Exception as exc:
            await self._problem(ctx, _as_problem(ctx, exc), sent, send)

    def _context(self, request_id: str, scope: Scope, receive: Receive) -> AdmissionContext:
        headers: dict[str, str] = {}
        for name, value in scope["headers"]:
            key = name.decode("latin-1").lower()
            text = value.decode("latin-1")
            headers[key] = f"{headers[key]}, {text}" if key in headers else text
        ctx = AdmissionContext(request_id, scope["method"], scope["path"], scope.get("query_string", b""), headers)
        ctx.extras.update(
            receive=receive, versions=self.state.versions, clock=self.state.clock, openapi=self.state.openapi,
            raw_path=scope.get("raw_path") or scope["path"].encode("utf-8"),
        )  # fmt: skip
        if self.state.services is not None:
            ctx.extras[SERVICES] = self.state.services
        if self.state.metering is not None:
            ctx.extras[METERING] = self.state.metering
        quiet = self.state.edge.client_ip.quiet_paths if self.state.edge else frozenset()
        ctx.extras["client_ip"] = resolve_client(scope, mode=self.state.mode, quiet_paths=quiet)
        ctx.extras["scheme"] = scope.get("scheme", "http")  # https behind the proxy (X-Forwarded-Proto, trusted)
        ctx.extras[UNITS_KEY] = Units()  # the request line's units; an MCP twin context shares it
        return ctx

    async def _require_gate(self) -> None:
        """Part 03 §3.11.2 "Serving": 503 ``service-unavailable`` on every route until ``serving_gate`` is open
        (``/healthz`` reports it); an application without a health check (the tests') has no gate."""
        if self.state.health is not None and not await self.state.health.gate_open():
            raise ProblemError("service-unavailable", "gate closed", retry_after=DB_UNAVAILABLE_RETRY_AFTER_S)

    async def _steps_2_and_3(self, ctx: AdmissionContext) -> None:
        """Step 2, then step 3 whether step 2 admitted the request or not: a step-2 refusal is held until step 3 has
        run (a per-IP 429 replaces it; a detected leak is revoked, then refused), then raised (§8.4, §8.6)."""
        held: ProblemError | None = None
        try:
            await self.state.chain.run_transport(ctx)
        except ProblemError as problem:
            held = problem
        await self.state.chain.run_per_ip(ctx)
        if held is not None:
            raise held

    def _finish_per_ip(self, ctx: AdmissionContext, status: int | None) -> None:
        if self.state.per_ip is not None:
            self.state.per_ip.finish(ctx, status)

    async def _outside_v1(
        self, ctx: AdmissionContext, scope: Scope, receive: Receive, send: Send, timing: tuple[dict[str, Any], float]
    ) -> None:
        sent, started = timing

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                sent["status"] = message["status"]
                raw = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"episteme-request-id"]
                raw.append((b"episteme-request-id", ctx.request_id.encode()))
                if not any(k.lower() == b"cache-control" for k, _ in raw):
                    raw.append((b"cache-control", b"no-store"))
                message["headers"] = page_headers(ctx.path, raw)  # §8.2's page headers (M4b.2)
            await send(message)

        try:
            held: ProblemError | None = None
            try:
                await self.state.leaks.detect_plain_http(ctx)
            except ProblemError as problem:
                held = problem
            refusal = self.state.per_ip.admit(ctx) if self.state.per_ip is not None else None
            if refusal is not None:
                await _plain_refusal(refusal, send_with_id)
                return
            if held is not None:
                try:
                    await self.state.leaks.revoke(ctx)
                except ProblemError as problem:
                    held = problem
                await self._problem(ctx, held, sent, send_with_id)
                return
            if ctx.path != HEALTH_PATH:
                try:
                    await self._require_gate()
                except ProblemError as closed:
                    await self._problem(ctx, closed, sent, send_with_id)
                    return
            if self.state.status is not None and ctx.path != HEALTH_PATH:  # §8.8: every console page's status line
                STATUS_LINE.set(await self.state.status.text())
            await self.app(scope, receive, send_with_id)
        finally:
            self._finish_per_ip(ctx, sent["status"])
            route = scope.get("route")
            # The route template, never the client's path or query: a decoded path could forge a line or carry query
            # text or a key (I-8, I-9).
            self.state.request_log.write(ctx, sent["status"], started, getattr(route, "path", "-"))

    async def _cut(self, ctx: AdmissionContext) -> None:
        """The server stopped with the request open (§9.5); a client that leaves does not cancel one. It settles as the
        503 that nobody will read, and its claim is free. A stream does both at its own close."""
        if ctx.entry is None or ctx.extras.get(DEFER_SETTLEMENT):
            return
        if not PerIpLayer.refused(ctx):
            await self.state.chain.settle(ctx, 503)
        claim = ctx.extras.get(IDEMPOTENCY)
        if isinstance(claim, Claim):
            await claim.finish(503, None, None, None)

    async def _problem(self, ctx: AdmissionContext, problem: ProblemError, sent: dict[str, Any], send: Send) -> None:
        if sent["status"] is not None:  # the response already started: nothing more can be said
            log.error("a refusal after the response started: %s", problem.spec.slug)
            return
        if ctx.entry is not None and not ctx.extras.get(SETTLED) and not PerIpLayer.refused(ctx):
            await self.state.chain.settle(ctx, problem.status)
        content = _problem_document(self.state, ctx, problem)
        claim = ctx.extras.get(IDEMPOTENCY)
        if isinstance(claim, Claim):  # 400, 404 and 422 are stored; any other status releases the claim (§1.8)
            await claim.finish(problem.status, PROBLEM_MEDIA_TYPE, content, None)
        raw = [(b"content-type", PROBLEM_MEDIA_TYPE.encode()), (b"content-length", str(len(content)).encode())]
        raw += [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in problem.headers.items()]
        await send({"type": "http.response.start", "status": problem.status, "headers": raw})
        await send({"type": "http.response.body", "body": content})

    def _headers(self, ctx: AdmissionContext, status: int, raw: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
        ours = {b"episteme-request-id", b"episteme-api-version", b"cache-control", b"vary", b"episteme-quota"}
        kept = [(k, v) for k, v in raw if k.lower() not in ours and not k.lower().startswith(b"access-control-")]
        version = ctx.api_version or current_version(self.state.versions)
        success = 200 <= status < 300
        public = ctx.entry is not None and ctx.entry.public
        content_type = next((v for k, v in raw if k.lower() == b"content-type"), b"")
        if success and public:
            cache = "public, max-age=300"
        elif content_type.startswith(b"text/event-stream"):
            cache = "no-store, no-transform"
        else:
            cache = "no-store"
        added = {"Episteme-Request-Id": ctx.request_id, "Episteme-Api-Version": version.version, "Cache-Control": cache}
        if success and ctx.entry is not None:
            # A data response varies by key (§1.4.2); a cacheable public one by the version header it was served under.
            added["Vary"] = "Episteme-Api-Version" if public else "Authorization"
        if ctx.api_version is not None:
            added.update(ctx.version_headers)
        quota = episteme_quota(ctx)  # every response whose request reached step 9, 429s included (§1.13.3)
        if quota is not None:
            added[QUOTA_HEADER] = quota
        return kept + [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in added.items()]


def create_app(
    *,
    clock: Clock = SYSTEM_CLOCK,
    versions: Sequence[ApiVersion] = VERSIONS,
    registry: Sequence[EndpointEntry] = REGISTRY,
    mcp_tools: Mapping[str, tuple[int, ...]] | None = None,
    mcp_hosts: Sequence[str] = (),
    chain: AdmissionChain | None = None,
    keys: KeyStore | None = None,
    mode: str = "production",
    edge: EdgeSettings | None = None,
    ip_key: bytes | None = None,
    per_ip: PerIpLayer | None = None,
    revoker: Revoker | None = None,
    api_rate: Hook | None = None,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
    services: ApiServices | None = None,
    brand: Brand = BRAND,
    metering: QuotaMeter | None = None,
    idempotency: IdempotencyStore | None = None,
    console: Console | None = None,
    policy: PolicyCache | None = None,
    site: Site | None = None,
    status: StatusLine | None = None,
    health: HealthCheck | None = None,
    request_log: RequestLog | None = None,
    probe_key: bytes | None = None,
) -> FastAPI:
    """The application: one route per registry entry, the admission chain with steps 2 to 9 installed, and the
    registry check and the OpenAPI lint run once at start-up (an application that fails either does not start).
    ``keys`` is the key store of step 5. Without one (an application built only for its OpenAPI document) the steps
    are installed all the same and step 5 fails closed: a well-formed key gets 500 ``internal``, never a response.
    ``per_ip`` defaults to L1b and L2 from ``config/edge.toml`` on ``clock``. ``revoker`` revokes a leaked key and
    ``api_rate`` is step 9; both need the database, so ``production_app`` passes them on its pool. Without a revoker a
    leak is refused and no revocation is claimed; without ``api_rate`` step 9 has no hook (an application without a
    database, as the framework's tests build). ``services`` are the database-backed endpoints' (``es.api.services``,
    EP-01 and EP-07); without them those endpoints answer 503 ``service-unavailable``. ``brand`` is
    ``config/brand.toml``'s public names: the title, the OpenAPI document's server URL, the problem-type base and
    the deprecation link. ``metering`` is steps 11 and 13 (daily quotas, refunds, the usage ledger, ``rerank_daily``;
    ``es.shell.metering``); without it nothing is charged or recorded (an application without a database).
    ``idempotency`` is step 10 (``es.shell.idempotency``); without it ``Idempotency-Key`` is not honoured.
    ``console`` is what the console's routes need (``es.console.signin.Console``: the pool, the cookie, identity and
    IP keys, the GitHub client); the routes are mounted on every application, and without it they answer the 503
    error page. ``policy`` is the cached read of ``terms_version`` and ``console_banner`` that step 7's notice hook
    uses for ``terms-update`` and ``service-notice`` (``es.shell.notices``; M4b.3); without it only the key codes
    are sent. ``site`` is the built docs (``es.console.site.Site``; without it ``/``, ``/docs*`` and the changelog
    answer the 503 page) and ``status`` the status line every console page shows (``es.console.status``). ``health`` is
    ``/healthz``'s check (``es.ops.health``; M4c.3a); without it ``/healthz`` answers 503 ``starting``.
    ``request_log`` writes §9.11's request line (``es.shell.request_log``; default: on ``clock`` and the control file).
    ``probe_key`` guards the probe stream (``es.ops.probe_stream``; M4c.4b); without it every request there is 404.
    ``mcp_tools`` is the tool map checked (default: ``MCP_TOOLS``, or with no EP-18 the part of it ``registry`` names,
    ``tools_in``); with EP-18 in ``registry`` the MCP transport is mounted and its session manager runs inside
    ``lifespan``. ``mcp_hosts`` are ``Host`` values it accepts besides the public host (tests add theirs; §7.9)."""
    install_log_context()
    problems = registry_violations(registry)
    if problems:
        raise RuntimeError("the endpoint registry is inconsistent: " + "; ".join(problems))
    broken = check_policy(versions, clock.today())
    if broken:
        raise RuntimeError("the version table breaks §1.4.4's policy: " + "; ".join(broken))
    chain = chain or AdmissionChain()
    edge = edge or load_edge()
    state = ApiState(
        clock, versions, registry, chain, matchers=[(_matcher(e.path), e) for e in registry],
        mode=mode, edge=edge, ip_key=ip_key, keys=keys,
        per_ip=per_ip or PerIpLayer(edge.l1b, edge.l2, clock), leaks=LeakGuard(revoker),
        response_checks=[display_check], services=services, brand=brand, metering=metering, idempotency=idempotency,
        console=console, site=site, status=status, health=health, request_log=request_log or RequestLog(clock),
    )  # fmt: skip
    chain.install(Step.TRANSPORT, transport_checks(state))
    chain.install(Step.TRANSPORT, state.leaks.detect, first=True)
    assert state.per_ip is not None  # noqa: S101 -- set just above
    chain.install(Step.PER_IP, state.per_ip.step)
    chain.install(Step.PER_IP, state.leaks.revoke)
    install_authentication(chain, keys or _NoKeyStore(), clock)
    chain.install(Step.SCOPE, AccountNotices(clock, policy, brand).step)  # §8.8's four codes, after the scope check
    chain.install(Step.VALIDATION, validate(state))
    if api_rate is not None:
        chain.install(Step.API_RATE, api_rate)
    if idempotency is not None:
        chain.install(Step.IDEMPOTENCY, idempotency.step)
    if metering is not None:
        chain.install(Step.DAILY_QUOTA, metering.daily_quota)
        chain.install(Step.SETTLEMENT, metering.settle)
    transport = None
    if any(entry.endpoint_id == MCP_ENDPOINT for entry in registry):
        from es.mcp.transport import McpTransport  # noqa: PLC0415 -- es.mcp imports this module's engine halves

        transport = McpTransport(state, mcp_hosts)
        lifespan = _with_mcp(transport, lifespan)
    app = FastAPI(
        title=brand.api_title, version=current_version(versions).version,
        openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan,
    )  # fmt: skip
    for entry in registry:
        _mount(app, state, entry, transport)
    app.router.routes.extend(console_routes())  # outside the registry and the OpenAPI document (Part 08 §8.9)
    app.router.routes.append(secret_scanning_route())  # §8.4, behind secret_scanning_enabled (M4b.4)
    app.router.routes.append(_health_route(state))  # Part 09 §9.9, outside /v1 and the OpenAPI document (M4c.3a)
    app.router.routes.append(probe_route(probe_key))  # §9.9's probe stream, outside /v1 and OpenAPI too (M4c.4b)
    _install_openapi(app, registry, current_version(versions).version, brand)
    state.openapi = app.openapi
    app.state.es = state
    app.add_exception_handler(HTTPException, _problem_for_http_exception)
    app.add_middleware(ApiMiddleware, state=state)
    if mcp_tools is None:
        mcp_tools = MCP_TOOLS if transport is not None else tools_in(registry)
    problems = check_registry(app, registry, mcp_tools)
    if problems:
        raise RuntimeError("the endpoint registry is inconsistent: " + "; ".join(problems))
    problems = document_violations(app.openapi(), registry)
    if problems:
        raise RuntimeError("the OpenAPI document breaks its rules: " + "; ".join(problems))
    return app


MCP_ENDPOINT = 18


def _mount(app: FastAPI, state: ApiState, entry: EndpointEntry, transport: Any) -> None:
    """``entry``'s route: an operation through ``_endpoint``, or EP-18's ASGI route to the MCP transport."""
    if entry.endpoint_id in OUTSIDE_OPENAPI:
        if transport is not None:
            app.router.routes.append(Route(entry.path, endpoint=transport, methods=[entry.method]))
        return
    responses: dict[int | str, dict[str, Any]] = {}
    if entry.response_model is not None:
        responses[entry.success_status] = {"model": entry.response_model, "description": "Success"}
    app.add_api_route(
        entry.path, _endpoint(state, entry), methods=[entry.method], operation_id=entry.operation_id,
        status_code=entry.success_status, summary=entry.summary or None, responses=responses,
        response_model=None,
    )  # fmt: skip


def _with_mcp(
    transport: Any, given: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """The application's lifespan with the MCP session manager running inside it (§7.9)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with given(app) if given is not None else nullcontext(), transport.running():
            yield

    return lifespan


def _install_openapi(app: FastAPI, registry: Sequence[EndpointEntry], version: str, brand: Brand = BRAND) -> None:
    """``app.openapi()`` is the post-processed document (§1.4.6), built once from the application's routes and kept
    in ``app.openapi_schema`` (FastAPI's cache: clearing it rebuilds from the routes as they are then)."""

    def openapi() -> dict[str, Any]:
        if not app.openapi_schema:
            app.openapi_schema = build_document(app.routes, registry, version, brand)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


# The files the api refuses to start without (its other §9.8 files join later); the webhook master from M4a.1,
# cursor_key from M4a.2, cookie_key and identity_key from M4b.1. es-github-oauth is read at the first sign-in (the
# client is built lazily, behind the real-client rule), so the api starts before the OAuth app exists (HUMAN-H11).
COOKIE_KEY_FILE = "es-app-keys.cookie_key"
IDENTITY_KEY_FILE = "es-app-keys.identity_key"
API_SECRETS = ("es-app-keys.ip_key", MASTER_FILE, CURSOR_KEY_FILE, COOKIE_KEY_FILE, IDENTITY_KEY_FILE)


def start_inputs(settings: Settings | None = None, files: SecretFiles | None = None) -> tuple[Settings, SecretFiles]:
    """The api's settings and secret files, checked: raises ``SettingsError`` or ``SecretMissingError`` when one is
    missing outside ``ES_MODE=test``. ``python -m es.api`` calls it before uvicorn starts its workers (a worker
    failing its import would be restarted forever, never refusing the start), and ``production_app`` again."""
    settings = settings or Settings.from_env()
    files = files or SecretFiles.from_settings(settings)
    for name in API_SECRETS:
        files.require(name)
    if settings.mode == "production":
        require_legal_values(files)  # §8.10: no production start while a legal placeholder is unset (M4b.4)
    return settings, files


def _key_check(settings: Settings, pool: AsyncConnectionPool[Any], claude: Any) -> Any:
    """The api's Anthropic key check (``es.llm.key_check``; Q-120, ADR-098), or None where the real-client rule
    refuses the Claude client (``test``, ``drill``, no ``es-anthropic`` file) or the application has none."""
    from es.config.llm import load_llm  # noqa: PLC0415
    from es.llm.builder import key_check_request  # noqa: PLC0415
    from es.llm.key_check import KeyCheck, may_check  # noqa: PLC0415

    if claude is None or not may_check(settings):
        return None
    return KeyCheck(pool.connection, claude, key_check_request(load_llm()))


def production_app(settings: Settings | None = None, files: SecretFiles | None = None) -> FastAPI:
    """The ``api`` service's application: settings from the environment, ``ip_key`` through the secret-file reader
    (refused at start-up when absent outside ``ES_MODE=test``), and the key store, the leak revoker and step 9's
    ``api_rate`` on a pool of at most ``API_POOL_MAX`` autocommit connections as ``es_api``, opened and closed with the
    application, the search services, step 10 (``es.shell.idempotency.IdempotencyStore``) and steps 11 and 13
    (``es.shell.metering.QuotaMeter``) on the same pool, and the console (``es.console.signin.Console``: the pool,
    ``cookie_key``, ``identity_key``, ``ip_key`` and the GitHub client, built at its first use)."""
    settings, files = start_inputs(settings, files)
    ip_key = files.require("es-app-keys.ip_key")
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        database_conninfo(settings, files), min_size=API_POOL_MIN, max_size=API_POOL_MAX, open=False, name="es.api",
        kwargs={"autocommit": True, "application_name": "es-api"},
    )  # fmt: skip

    master, cursor_key = load_master(files), load_cursor_key(files)
    console = Console(
        pool.connection, files.require(COOKIE_KEY_FILE), files.require(IDENTITY_KEY_FILE), ip_key,
        github=lambda: github_client(settings), legal_values=load_legal_values(files),
    )  # fmt: skip
    guarded = GuardedClient()  # §7.6's one client: the URL guard of EP-08 and EP-11, and the ping (M4a.4)
    ping = SignedPing(master, cursor_key, guarded)
    services = production_services(pool, settings, MonitorPorts(master, guarded, ping, cursor_key))
    health = HealthCheck(pool.connection, settings.release)
    key_check = _key_check(settings, pool, services.claude)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await pool.open()
        try:
            await check_window_at_open(pool)  # REQ-F2-17: no start while window_days is missing
            health.ready = True
            tasks = [asyncio.create_task(log_metrics_every("api"), name="metrics-line")]  # §9.11: counters as a line
            if key_check is not None:  # §9.11's anthropic-key-refused, one process an hour (ADR-098)
                tasks.append(asyncio.create_task(key_check.run(), name="anthropic-key-check"))
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            await services.aclose()
            await console.aclose()
            await pool.close()

    return create_app(
        keys=PgKeyStore(pool), mode=settings.mode, ip_key=ip_key, revoker=PgRevoker(pool),
        api_rate=ApiRate(pool, ip_key), lifespan=lifespan, services=services, metering=QuotaMeter(pool.connection),
        idempotency=IdempotencyStore(pool.connection, rederiver(master)), console=console,
        policy=PolicyCache(pool.connection, SYSTEM_CLOCK), site=Site.load(),
        status=StatusLine(pool.connection, SYSTEM_CLOCK, services.llm_suspension), health=health,
        probe_key=files.optional(PROBE_KEY_FILE),  # absent (the local stack): the route answers 404 only
    )  # fmt: skip
