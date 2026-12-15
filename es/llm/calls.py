"""One Claude call under its deadlines, with its one retry (spec Part 06 §6.7; REQ-C4-12; I-3, I-13).

``open_call`` is how both routes call Claude for text. It returns once ``message_start`` was seen, so whatever fails
before it returns has produced nothing and may be tried again, and nothing after it is.

- **Deadlines.** An attempt has ``start_s`` from sending to ``message_start``. The whole call, its retry included, ends
  at ``until``: a stream still open then raises ``ClaudeCallError("deadline")``, as one that broke does, and the turn
  decides what its output so far is worth (§6.6). A complete reply whose connection stays open ends after ``_END_S``.
  With less than ``start_s`` left no call is made, so nothing is reserved for a reply that could not begin.
- **The retry.** One, after a 429, a 529, another 5xx, or a failure without a status: no connection, a broken one, an
  error answer whose body broke, no ``message_start`` in time. It starts after ``backoff_s`` and only if
  ``least_left_s`` of the call is then left.
- **Never retried:** another 4xx, and the vendor's two spend refusals, which ``call_claude`` raises as problems.
- **Money.** Each attempt is a whole ``call_claude``, with its own reservation and its own ``spend_calls`` row. The
  account's unit is the turn's, so only the first takes it. When the second reservation fails there is no retry, and
  the first failure stands.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, replace
from typing import Any, Self

import psycopg

from es.api.problems import ProblemError
from es.llm.builder import FittedRequest
from es.llm.client import BudgetContext, Claude, ClaudeCallError, ClaudeStream
from es.llm.limits import CallLimits
from es.llm.spend import BudgetRefusedError

__all__ = ["Call", "open_call"]

log = logging.getLogger(__name__)

_END_S = 1.0  # how long a complete reply may keep its connection open; read to its end, the connection is used again


@dataclass
class Call:
    """An open stream past its ``message_start``: iterate it for the SDK's events inside ``async with``."""

    stream: ClaudeStream
    until: float

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.stream.aclose()

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> Any:
        left = _left(self.until)
        try:
            async with asyncio.timeout(min(left, _END_S) if self.stream.complete else left):
                return await anext(self.stream)
        except TimeoutError:
            await self.stream.aclose("deadline")
            if self.stream.complete:
                raise StopAsyncIteration from None
            raise ClaudeCallError("deadline", started=True) from None


def _left(until: float) -> float:
    return max(0.0, until - time.monotonic())


def _retryable(failure: ClaudeCallError) -> bool:
    return not failure.started and (failure.status is None or failure.status == 429 or failure.status >= 500)


async def _attempt(
    claude: Claude, fitted: FittedRequest, ctx: BudgetContext, limits: CallLimits, until: float
) -> ClaudeStream:
    left = _left(until)
    timed = replace(ctx, deadline_s=left, start_s=min(limits.start_s, left))
    stream = await claude.call_claude(
        route=fitted.request.route, prompt_rights=fitted.prompt_rights, request=fitted, budget_ctx=timed
    )
    try:
        async with asyncio.timeout(_left(stream.sent_at + timed.start_s)):
            while not stream.started:
                if await anext(stream, None) is None:  # it ended, and said nothing
                    raise ClaudeCallError("stream_broken")
    except TimeoutError:
        await stream.aclose("start_timeout")
        raise ClaudeCallError("start_timeout") from None
    except BaseException:
        await stream.aclose()
        raise
    return stream


async def open_call(
    claude: Claude, fitted: FittedRequest, ctx: BudgetContext, limits: CallLimits, until: float
) -> Call:
    """``ctx``'s two deadlines are set here. Raises ``ClaudeCallError`` for the last failure, and what ``call_claude``
    raises."""
    if _left(until) < limits.start_s:
        raise ClaudeCallError("no_time_left")
    try:
        return Call(await _attempt(claude, fitted, ctx, limits, until), until)
    except ClaudeCallError as exc:
        first = exc
    wait = random.uniform(*limits.backoff_s)  # noqa: S311 -- jitter, not a secret
    if not _retryable(first) or _left(until) - wait < limits.least_left_s:
        raise first
    log.warning("claude call of request %s failed before output (%s); one retry", ctx.request_id, first.code)
    await asyncio.sleep(wait)
    try:
        return Call(await _attempt(claude, fitted, replace(ctx, unit=None), limits, until), until)
    except (ProblemError, psycopg.Error) as exc:
        if isinstance(exc, psycopg.Error) or isinstance(exc.__cause__, BudgetRefusedError):  # nothing was reserved
            log.warning("claude call of request %s: no reservation for the retry", ctx.request_id)
            raise first from None
        raise
