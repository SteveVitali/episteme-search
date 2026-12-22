"""The admission order of Part 08 §8.6 as ordered, named hook points (REQ-C6-22's chain; M1.1a owns the shape).

Every `/v1` request runs the thirteen steps in order; a refusal (a ``ProblemError``) stops the chain, so nothing later
in it is charged. Each step holds a list of hooks a ticket installs:

| # | Step | Installed by |
|---|---|---|
| 1 | L1a host firewall | outside the application (M4c.4a); never run here |
| 2 | size, method, media type; credential in the URL | M1.1a (transport checks); M1.2b (credential, plain HTTP) |
| 3 | L1b and L2 per-IP; then a detected leak's revocation | M1.2b |
| 4 to 7 | Bearer, key and account, suspension, scope | M1.2a |
| 8 | validation | M1.1a (version negotiation, strict input) |
| 9 | ``api_rate`` | M1.2b |
| 10, 11 | idempotency; daily quota | M3.1, M3.2 |
| 12 | handler | the endpoint's registry entry |
| 13 | settlement | M3.1 |

Steps 4 to 7, 9 to 11 and 13 concern authenticated requests and are skipped for a public entry (EP-16, EP-17). A
database error in steps 5, 9, 10 or 11 answers 503 ``service-unavailable`` and the handler does not run. Step 13
fails open: an error is logged as ``usage-write-failed`` and the response is still sent.

Steps 2 and 3 run in the middleware, before routing; a refusal at step 2 is held while step 3 runs, so the per-IP
layers count every request and a refused one still meets them first, and a leak detected at step 2 is revoked only
once step 3 has admitted the request (Part 08 §8.4, O1). Steps 4 to 11 run in the route.

Step 13 runs after the handler and also after any refusal that came once step 2 had matched the entry, so M3.1 can
refund what earlier steps charged. Its hooks read ``ctx.extras["status"]`` and must tolerate a context without an
account or key: a refusal at step 2, 3 or 4 resolves neither. It runs once per request (``settle`` marks the context
``settled``); a handler that streams defers it to the stream's close (``DEFER_SETTLEMENT``; the route then leaves
``ctx.extras[SETTLE_AT_CLOSE]``, which the stream awaits with its final status; M3.1's ``es.shell.metering``).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

import psycopg

from es.api.envelope import Notices
from es.api.problems import ProblemError
from es.api.versioning import ApiVersion

__all__ = [
    "DB_UNAVAILABLE_RETRY_AFTER_S",
    "DEFER_SETTLEMENT",
    "SETTLED",
    "SETTLE_AT_CLOSE",
    "STARTED",
    "USAGE_WRITE_FAILED",
    "AdmissionChain",
    "AdmissionContext",
    "Hook",
    "Step",
    "usage_write_failed",
]

log = logging.getLogger("es.api")

# The Retry-After of a 503 from a database step: a short, fixed back-off (ADR-011).
DB_UNAVAILABLE_RETRY_AFTER_S = 1

# ctx.extras keys of step 13: the request's start (``time.monotonic``, for ``latency_ms``), whether it has settled,
# a handler's deferral to its stream's close, and the closer the route leaves for that stream.
STARTED = "started"
SETTLED = "settled"
DEFER_SETTLEMENT = "defer_settlement"
SETTLE_AT_CLOSE = "settle_at_close"
USAGE_WRITE_FAILED = "usage-write-failed"  # §8.6's event name; §8.12 alerts on any


def usage_write_failed(exc: BaseException) -> None:
    """§8.6 "Settlement error": log ``usage-write-failed`` with its alert (§8.12), never the error's text (it may hold
    a parameter); the response is still sent."""
    log.error("ALERT %s", USAGE_WRITE_FAILED, extra={"error_class": type(exc).__name__})


class Step(IntEnum):
    """§8.6's steps, by number."""

    HOST_FIREWALL = 1
    TRANSPORT = 2
    PER_IP = 3
    BEARER = 4
    KEY = 5
    SUSPENDED = 6
    SCOPE = 7
    VALIDATION = 8
    API_RATE = 9
    IDEMPOTENCY = 10
    DAILY_QUOTA = 11
    HANDLER = 12
    SETTLEMENT = 13


_AUTHENTICATED_ONLY = frozenset({Step.BEARER, Step.KEY, Step.SUSPENDED, Step.SCOPE, Step.API_RATE,
                                 Step.IDEMPOTENCY, Step.DAILY_QUOTA, Step.SETTLEMENT})  # fmt: skip
_DATABASE_STEPS = frozenset({Step.KEY, Step.API_RATE, Step.IDEMPOTENCY, Step.DAILY_QUOTA})
_BEFORE_HANDLER = tuple(s for s in Step if Step.TRANSPORT <= s < Step.HANDLER)


@dataclass
class AdmissionContext:
    """What the steps know about one request. Later steps add what they resolve to ``extras`` (an account, a key)."""

    request_id: str
    method: str
    path: str
    raw_query: bytes
    headers: dict[str, str]
    entry: Any | None = None  # es.api.registry.EndpointEntry, once the path matched
    path_params: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    api_version: ApiVersion | None = None
    version_headers: dict[str, str] = field(default_factory=dict)
    parsed: Any | None = None  # the validated request_model instance (step 8)
    notices: Notices = field(default_factory=Notices)
    response_headers: dict[str, str] = field(default_factory=dict)  # a handler's own (``Location`` on a 201)
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def public(self) -> bool:
        return self.entry is not None and bool(self.entry.public)


Hook = Callable[[AdmissionContext], Awaitable[None]]


class AdmissionChain:
    """The ordered hook points. ``install`` appends a hook to a step; ``run`` runs a range of steps in order."""

    def __init__(self) -> None:
        self._hooks: dict[Step, list[Hook]] = {step: [] for step in Step}

    def install(self, step: Step, hook: Hook, *, first: bool = False) -> None:
        """Append ``hook`` to ``step``, or put it before the step's other hooks (``first``). M1.2b installs its
        credential-in-URL and plain-HTTP detection ``first`` in step 2, so a leaked key is revoked even on a request
        the routing checks would refuse (404, 405, 413, a URL over 4 KiB)."""
        if step in (Step.HOST_FIREWALL, Step.HANDLER):
            raise ValueError(f"step {step.value} ({step.name}) takes no application hook")
        if first:
            self._hooks[step].insert(0, hook)
        else:
            self._hooks[step].append(hook)

    def hooks(self, step: Step) -> tuple[Hook, ...]:
        return tuple(self._hooks[step])

    async def _run_step(self, step: Step, ctx: AdmissionContext) -> None:
        if ctx.public and step in _AUTHENTICATED_ONLY:
            return
        for hook in self._hooks[step]:
            try:
                await hook(ctx)
            except psycopg.Error:
                if step not in _DATABASE_STEPS:
                    raise
                log.warning("admission step %d: database unavailable", step.value)
                raise ProblemError(
                    "service-unavailable",
                    "The service is briefly unavailable.",
                    retry_after=DB_UNAVAILABLE_RETRY_AFTER_S,
                ) from None

    async def run_transport(self, ctx: AdmissionContext) -> None:
        """Step 2, which runs before the request reaches a route (it decides 404 and 405)."""
        await self._run_step(Step.TRANSPORT, ctx)

    async def run_per_ip(self, ctx: AdmissionContext) -> None:
        """Step 3, after step 2 whether it admitted or refused the request."""
        await self._run_step(Step.PER_IP, ctx)

    async def run_after_transport(self, ctx: AdmissionContext) -> None:
        """Steps 4 to 11, in order, before the handler."""
        for step in _BEFORE_HANDLER:
            if step > Step.PER_IP:
                await self._run_step(step, ctx)

    async def run_steps(self, ctx: AdmissionContext, first: Step, last: Step) -> None:
        """Steps ``first`` to ``last``, in order (the MCP transport runs 4 to 6 on the HTTP request and the façade 7 to
        11 on each tool call: ``es.mcp``, ADR-065)."""
        if not Step.TRANSPORT <= first <= last < Step.HANDLER:
            raise ValueError("a step range lies within steps 2 to 11")
        for step in _BEFORE_HANDLER:
            if first <= step <= last:
                await self._run_step(step, ctx)

    async def settle(self, ctx: AdmissionContext, status: int) -> None:
        """Step 13, once per request; never fails the response."""
        if ctx.extras.get(SETTLED):
            return
        ctx.extras[SETTLED] = True
        ctx.extras["status"] = status
        try:
            await self._run_step(Step.SETTLEMENT, ctx)
        except Exception as exc:
            usage_write_failed(exc)
