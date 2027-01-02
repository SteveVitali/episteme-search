"""The one door to Claude (spec Part 06 §6.1, §6.9, §6.10 "Vendor limit"; Part 09 §9.7; REQ-C4-01, REQ-A3-10, REQ-A3-14,
REQ-C4-02, REQ-D1-04; I-3, I-13, I-16).

``Claude.call_claude`` makes every Messages and every ``count_tokens`` call of the product. It checks ``prompt_rights``
first; then, for a Messages call, it takes the account's unit if the caller gave one, reserves the worst case, opens the
stream once (the SDK's retries are off) and returns a ``ClaudeStream`` that settles the reservation however it ends. It
waits at most ``BudgetContext.start_s`` for the response to begin. The rest of §6.7, the wait for ``message_start``, the
call's deadline and the one retry, is ``es.llm.calls``', over this stream; nothing here reads text.

- **The client.** ``claude_sdk`` builds one SDK client per process on the vendor-client pattern (``es.vendors.client``):
  the real-client rule, the ``es-anthropic`` secret file, and a client pinned to ``api.anthropic.com``. The SDK would
  otherwise take a base URL from the environment and log request bodies at DEBUG, so the base URL is explicit, its
  tracing is off and the three loggers it writes to are held at WARNING: prompts are never logged (§6.11).
- **Errors.** A ``ClaudeCallError`` carries a code, a status and the provider's ``retry-after``, never provider text.
  The vendor's two spend refusals become ``llm-budget-exhausted`` and set ``llm_vendor_block``, after one call.
- **No call while suspended.** The reservation refuses a Messages call; ``count_tokens`` reserves nothing, so it asks
  the feature state (``es.llm.suspension``) first. Nothing reaches the vendor while the budget is spent or blocked.
- **The key check** (``check_key``; Part 09 §9.11 ``anthropic-key-refused``, Q-120, ADR-098): the builder's fixed
  ``count_tokens`` request, which the vendor documents as free, through the same call site as §6.2's count, with a
  10 s deadline. 401 and 403 are ``refused``; every other outcome is ``unknown``; only the status code is read. The
  api's ``es.llm.key_check`` runs it once an hour in one process."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol, Self, overload
from uuid import UUID

import httpx2
from anthropic import APIConnectionError, APIStatusError, AsyncAnthropic

from es.api.problems import ProblemError
from es.clock import SYSTEM_CLOCK, Clock
from es.config.llm import Route
from es.config.prices import ClaudePrice, Prices, load_prices
from es.config.settings import Settings
from es.llm import spend
from es.llm.builder import ClaudeRequest, CountRequest, FittedRequest, TokenCounter, input_cap
from es.llm.rights import NO_DOCUMENT_CONTENT, DocumentRight, PromptRights, attributed
from es.llm.suspension import BudgetSuspension, LlmSuspension, refuse_if_suspended
from es.search.budget import BudgetConfig, new_call_id
from es.shell.closing import Closing, result_of
from es.vendors.client import VendorSpec, vendor_key
from es.vendors.pinned import HostNotPinnedError, HostPin, pinned_async_client_v2

__all__ = [
    "CLAUDE",
    "COUNT_TIMEOUT_S",
    "HOST",
    "KEY_CHECK_TIMEOUT_S",
    "AccountUnit",
    "BudgetContext",
    "Claude",
    "ClaudeCallError",
    "ClaudeStream",
    "KeyCheckResult",
    "claude_sdk",
    "sdk_over",
]

log = logging.getLogger(__name__)

type Connect = Callable[[], AbstractAsyncContextManager[spend.AsyncConn]]

HOST: Final = "api.anthropic.com"
CLAUDE: Final = VendorSpec("claude", HostPin.https("claude", [HOST]), "es-anthropic")
COUNT_TIMEOUT_S = 2.0  # §6.2 step 4
KEY_CHECK_TIMEOUT_S = 10.0  # the key check's deadline (ADR-098)
KEY_REFUSED = frozenset({401, 403})  # authentication_error, permission_error: the key is refused
_CONNECT_TIMEOUT_S = 10.0
_SDK_LOGGERS = ("anthropic", "httpx2", "httpcore2")
_USAGE_LIMIT = re.compile(r"\busage limits?\b", re.I)  # §9.2: the 400 has no error code, only its message names it
_SPEND_LIMIT_CODE = "enforced_spend_limit_reached"
_NOT_SENT = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout)


def sdk_over(http: httpx2.AsyncClient, key: str) -> AsyncAnthropic:
    """The SDK on ``http``, with the settings of §6.1 and §6.11. Tests pass FakeClaude's client."""
    for name in _SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    return AsyncAnthropic(
        api_key=key, base_url=f"https://{HOST}", http_client=http, max_retries=0, open_telemetry=False
    )


def claude_sdk(settings: Settings) -> AsyncAnthropic:
    """The production client, or a refusal (no real client in ``test`` or ``drill``, nor without its secret file)."""
    key = vendor_key(CLAUDE, settings).decode("ascii")
    return sdk_over(pinned_async_client_v2(CLAUDE.pin, follow_redirects=False), key)


class AccountUnit(Protocol):
    """One unit of the account's daily quota (REQ-A3-14): ``es.shell.metering.AccountUnit``."""

    async def take(self) -> None: ...
    async def refund(self) -> None: ...


@dataclass(frozen=True, slots=True)
class BudgetContext:
    """Who pays for the call and how long it may take (§6.1): ``deadline_s`` in all, ``start_s`` until its response
    begins. ``unit`` is taken before the reservation and given back when the reservation fails; a turn's second call
    passes None, because a unit is a turn's."""

    request_id: UUID | None
    account_id: UUID | None
    key_id: UUID | None
    deadline_s: float
    turn_id: UUID | None = None
    unit: AccountUnit | None = None
    start_s: float = 10.0


@dataclass(frozen=True, slots=True)
class KeyCheckResult:
    """``check_key``'s answer: ``refused`` (401 or 403, ``status`` the code), ``ok``, ``unknown`` (a timeout, a
    transport failure or any other status, quiet) or ``suspended`` (no call was made)."""

    state: Literal["ok", "refused", "unknown", "suspended"]
    status: int | None = None


@dataclass(frozen=True, slots=True)
class _Counted:
    """What the one ``count_tokens`` call site saw: the count, the status the vendor answered, or the failure's
    class name. Never provider text."""

    tokens: int | None = None
    status: int | None = None
    failure: str | None = None


class ClaudeCallError(Exception):
    """The call ended without a complete message. ``started`` says whether ``message_start`` was seen: §6.7 retries only
    before it."""

    def __init__(
        self, code: str, *, status: int | None = None, retry_after: str | None = None, started: bool = False
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.started = started


def _spend_refusal(exc: APIStatusError) -> str | None:
    """The code of a refusal that §9.2 calls the vendor's spend limit, else None."""
    if exc.status_code == 429 and exc.error_code == _SPEND_LIMIT_CODE:
        return _SPEND_LIMIT_CODE
    if exc.status_code == 400 and _USAGE_LIMIT.search(exc.api_message or ""):
        return "usage_limit_reached"
    return None


def _raise_if_unpinned(exc: BaseException) -> None:
    """The SDK wraps whatever its transport raises; a refused host is a bug and surfaces as itself."""
    if isinstance(exc.__cause__, HostNotPinnedError):
        raise exc.__cause__


def _read_usage(raw: Any, before: spend.Usage | None = None) -> spend.Usage | None:
    """An event's usage over what the stream reported before. ``message_start`` splits cache writes by lifetime, and its
    output count is a placeholder, so it is not read; ``message_delta`` gives running totals without the split, so
    growth there is priced as the one lifetime requested."""
    if raw is None or (before is None and raw.input_tokens is None):
        return before
    base = before or spend.Usage(0)
    split = raw.cache_creation if before is None else None
    hour = split.ephemeral_1h_input_tokens if split is not None else base.cache_write_1h
    five = split.ephemeral_5m_input_tokens if split is not None else base.cache_write_5m
    details = raw.output_tokens_details
    return spend.Usage(
        input_tokens=base.input_tokens if raw.input_tokens is None else raw.input_tokens,
        output_tokens=None if before is None or raw.output_tokens is None else raw.output_tokens,
        thinking_tokens=base.thinking_tokens if details is None else details.thinking_tokens,
        cache_read=base.cache_read if raw.cache_read_input_tokens is None else raw.cache_read_input_tokens,
        cache_write_5m=max(five, (raw.cache_creation_input_tokens or 0) - hour),
        cache_write_1h=hour,
    )


class Claude:
    """The process's one Claude client and its spend writer. ``sdk`` is called once, at the first call that needs it."""

    def __init__(
        self, connect: Connect, sdk: Callable[[], AsyncAnthropic], *, prices: Prices | None = None,
        budgets: BudgetConfig | None = None, clock: Clock = SYSTEM_CLOCK,
    ) -> None:  # fmt: skip
        self._connect = connect
        self._build_sdk = sdk
        self._sdk: AsyncAnthropic | None = None
        self._prices = prices or load_prices()
        self._budgets = budgets or BudgetConfig.from_quotas()
        self._clock = clock
        # EP-15 and the routes read this state, so it is the one that this client's reservations follow.
        self.suspension: LlmSuspension = BudgetSuspension(connect, self._budgets, prices=self._prices, clock=clock)
        self._closing = Closing()  # a cancelled caller (a disconnect) does not stop a settlement halfway

    @overload
    async def call_claude(
        self, *, route: Route, prompt_rights: PromptRights, request: CountRequest, budget_ctx: BudgetContext
    ) -> int | None: ...
    @overload
    async def call_claude(
        self, *, route: Route, prompt_rights: PromptRights, request: FittedRequest, budget_ctx: BudgetContext
    ) -> ClaudeStream: ...
    async def call_claude(
        self,
        *,
        route: Route,
        prompt_rights: PromptRights,
        request: CountRequest | FittedRequest,
        budget_ctx: BudgetContext,
    ) -> int | ClaudeStream | None:
        """§6.1's entry point. A ``CountRequest`` returns the token count, or None where it failed or took over 2 s
        (§6.2 step 4); a ``FittedRequest`` the open stream, its worst case reserved."""
        inner = request.request
        rights = attributed(prompt_rights, [d.document_id for d in inner.documents])
        if inner.route != route:
            raise ProblemError("contract-violation", "The model call was withheld: it names another route.")
        if isinstance(request, CountRequest):
            await refuse_if_suspended(self.suspension, route, self._clock)
        if self._sdk is None:
            self._sdk = self._build_sdk()
        if isinstance(request, CountRequest):
            return await self._count(self._sdk, inner)
        return await self._open(self._sdk, request, rights, budget_ctx)

    def counter(self, budget_ctx: BudgetContext) -> TokenCounter:
        """``call_claude`` as ``es.llm.builder.fit`` takes it."""

        async def count(request: ClaudeRequest) -> int | None:
            return await self.call_claude(
                route=request.route,
                prompt_rights=request.documents,
                request=CountRequest(request),
                budget_ctx=budget_ctx,
            )

        return count

    async def check_key(self, request: CountRequest) -> KeyCheckResult:
        """The key check (ADR-098): ``request`` is ``es.llm.builder.key_check_request``'s. No call while the Ask feature
        is suspended or the vendor block holds. A spend refusal keeps §6.10's path (the block is set) and reads
        ``unknown``, as every status but 401 and 403 does."""
        inner = request.request
        attributed(NO_DOCUMENT_CONTENT, [d.document_id for d in inner.documents])  # no document, no article text
        try:
            await refuse_if_suspended(self.suspension, inner.route, self._clock)
        except ProblemError:
            return KeyCheckResult("suspended")
        if self._sdk is None:
            self._sdk = self._build_sdk()
        try:
            counted = await self._count_call(self._sdk, inner, KEY_CHECK_TIMEOUT_S)
        except ProblemError:  # llm-budget-exhausted: the vendor's spend refusal, its block now set
            return KeyCheckResult("unknown")
        if counted.status in KEY_REFUSED:
            return KeyCheckResult("refused", counted.status)
        return KeyCheckResult("ok" if counted.tokens is not None else "unknown", counted.status)

    async def _count(self, sdk: AsyncAnthropic, request: ClaudeRequest) -> int | None:
        counted = await self._count_call(sdk, request, COUNT_TIMEOUT_S)
        if counted.tokens is not None:
            if counted.tokens >= request.prompt.tokens:
                return counted.tokens
            log.warning("count_tokens answered less than the system prompt; the byte bound stands in")
        elif counted.status is not None:
            log.warning("count_tokens answered %d; the byte bound stands in", counted.status)
        else:
            log.warning("count_tokens failed (%s); the byte bound stands in", counted.failure)
        return None

    async def _count_call(self, sdk: AsyncAnthropic, request: ClaudeRequest, timeout_s: float) -> _Counted:
        """The product's one ``count_tokens`` call site (§6.2 step 4 and the key check). The vendor's spend refusals
        raise here, after the block is set (§6.10)."""
        try:
            async with asyncio.timeout(timeout_s):
                counted = await sdk.messages.count_tokens(**request.count_params())
            return _Counted(tokens=int(counted.input_tokens), status=200)
        except APIStatusError as exc:
            code = _spend_refusal(exc)
            if code is not None:  # no Messages call follows, so the vendor is asked once (§9.2)
                raise await self._closing.run(self._vendor_refused(code)) from None
            return _Counted(status=exc.status_code)
        except Exception as exc:  # a timeout, a transport failure, or an answer that is not a count
            _raise_if_unpinned(exc)
            return _Counted(failure=type(exc).__name__)

    def _worst_case(
        self, fitted: FittedRequest, rights: tuple[DocumentRight, ...], ctx: BudgetContext
    ) -> tuple[spend.SpendCall, int]:
        """The call ``fitted`` makes and what to reserve for it; refused when its size is not its request's."""
        request = fitted.request
        if not request.prompt.tokens <= fitted.input_tokens <= input_cap(request):
            raise ProblemError("contract-violation", "The model call was withheld: its size is not its request's.")
        price = self._prices.claude(request.model)
        amount = spend.reserve_amount(
            price, system_tokens=request.prompt.tokens, input_tokens=fitted.input_tokens, max_tokens=request.max_tokens
        )
        call = spend.SpendCall(
            new_call_id(self._clock), request.route, request.model, request.effort, request.prompt.version, rights,
            ctx.request_id, ctx.turn_id, ctx.account_id, ctx.key_id,
        )  # fmt: skip
        return call, amount

    async def _open(
        self, sdk: AsyncAnthropic, fitted: FittedRequest, rights: tuple[DocumentRight, ...], ctx: BudgetContext
    ) -> ClaudeStream:
        request = fitted.request
        call, amount = self._worst_case(fitted, rights, ctx)
        await self._reserve(call, amount, ctx.unit)
        sent_at = time.monotonic()
        try:
            async with asyncio.timeout(ctx.start_s):
                events = await sdk.messages.create(
                    **request.message_params(),
                    stream=True,
                    timeout=httpx2.Timeout(ctx.deadline_s, connect=min(ctx.deadline_s, _CONNECT_TIMEOUT_S)),
                )
        except TimeoutError:
            await self.finish(call.call_id, spend.orphaned("start_timeout"))
            raise ClaudeCallError("start_timeout") from None
        except APIStatusError as exc:
            code = _spend_refusal(exc)
            error = code or f"http_{exc.status_code}"
            settlement = spend.released(error, provider_request_id=exc.request_id)
            if code is not None:
                raise await self._closing.run(self._vendor_refused(code, call.call_id, settlement)) from None
            await self.finish(call.call_id, settlement)
            retry_after = exc.response.headers.get("retry-after")
            raise ClaudeCallError(error, status=exc.status_code, retry_after=retry_after) from None
        except APIConnectionError as exc:
            unsent = isinstance(exc.__cause__, (*_NOT_SENT, HostNotPinnedError))
            await self.finish(call.call_id, spend.released("not_sent") if unsent else spend.orphaned("transport"))
            _raise_if_unpinned(exc)
            raise ClaudeCallError("not_sent" if unsent else "transport") from None
        except httpx2.HTTPError:  # the SDK maps every transport failure but one: an error answer's body that broke
            await self.finish(call.call_id, spend.released("http_error"))
            raise ClaudeCallError("http_error") from None
        except BaseException:  # cancelled while waiting (a deadline, a disconnect), or an SDK fault
            await self.finish(call.call_id, spend.orphaned("interrupted"))
            raise
        return self._stream(call.call_id, request, events, sent_at)

    def _stream(self, call_id: UUID, request: ClaudeRequest, events: Any, sent_at: float) -> ClaudeStream:
        price = self._prices.claude(request.model)
        return ClaudeStream(self, call_id, request, price, events, sent_at=sent_at)

    async def _reserve(self, call: spend.SpendCall, amount: int, unit: AccountUnit | None) -> None:
        if unit is not None:
            await self.take(unit)
        try:
            async with self._connect() as conn:
                await spend.reserve(conn, call, amount, self._budgets)
        except BaseException as exc:
            refused = isinstance(exc, spend.BudgetRefusedError)
            await self._closing.run(self._undo(None if refused else call.call_id, unit))
            if isinstance(exc, spend.BudgetRefusedError):
                raise spend.budget_exhausted(exc.rows, exc.at) from exc  # the cause tells a retry nothing was sent
            raise

    async def take(self, unit: AccountUnit) -> None:
        """Take the account's unit, as the reservation does for a caller that has not yet (a summary's route takes it
        before the cache row, §6.8). A caller cancelled meanwhile cannot know whether the write went through, so it lets
        the write end and gives back what it took."""
        taking = self._closing.start(unit.take())
        try:
            await result_of(taking)
        except asyncio.CancelledError:
            await asyncio.wait({taking})
            if taking.exception() is None:
                await self._closing.run(unit.refund())
            raise

    async def _undo(self, call_id: UUID | None, unit: AccountUnit | None) -> None:
        """Nothing was sent: give the unit back and release the reservation, which a caller cancelled at its commit (or
        a connection lost there) may have left behind; where there is none this changes nothing."""
        if unit is not None:
            await unit.refund()
        if call_id is not None:
            await self._settle(call_id, spend.released("not_sent"))

    async def _vendor_refused(
        self, code: str, call_id: UUID | None = None, settlement: spend.Settlement | None = None
    ) -> ProblemError:
        """Settle the refused call, set the block and return the answer; a failed write alerts and does not change the
        answer."""
        if call_id is not None and settlement is not None:
            await self._settle(call_id, settlement)
        at = self._clock.now()
        try:
            async with self._connect() as conn:
                at = await spend.set_vendor_block(conn, code)
        except Exception as exc:
            log.error("ALERT llm-vendor-block-unwritten: (%s) %s", code, type(exc).__name__)
        return spend.budget_exhausted([spend.VENDOR_BLOCK_KEY], at)

    async def finish(self, call_id: UUID, settlement: spend.Settlement) -> None:
        """Settle, also for a caller cancelled meanwhile. Never raises for a failed write: the reservation stays open
        and the sweep settles it at its full amount (§6.9)."""
        await self._closing.run(self._settle(call_id, settlement))

    async def _settle(self, call_id: UUID, settlement: spend.Settlement) -> None:
        try:
            async with self._connect() as conn:
                await spend.settle(conn, call_id, settlement)
        except Exception as exc:
            log.error("ALERT llm-settlement-failed call %s: %s", call_id, type(exc).__name__)

    async def aclose(self) -> None:
        await self._closing.drain()
        if self._sdk is not None:
            await self._sdk.close()


class ClaudeStream:
    """One open Messages stream: iterate it for the SDK's events inside ``async with``; its reservation settles once.

    It settles from ``usage`` when ``message_stop`` was seen; at the reported input and full output when it ended after
    ``message_start``; at the full reservation when it ended before. Leaving the ``async with`` early (a deadline, a
    disconnect) is ``aclose("closed")``. A stream that breaks raises ``ClaudeCallError`` after settling."""

    def __init__(
        self, owner: Claude, call_id: UUID, request: ClaudeRequest, price: ClaudePrice, events: Any, *, sent_at: float
    ) -> None:
        self.call_id = call_id
        self.sent_at = sent_at  # ``time.monotonic`` when the request was sent
        self.usage: spend.Usage | None = None
        self.stop_reason: str | None = None
        self.refusal_category: str | None = None
        self.model: str | None = None  # the model that served the reply, as the response names it (§6.12)
        self.started = False
        self.complete = False
        self.provider_request_id: str | None = events.response.headers.get("request-id")
        self._owner = owner
        self._request = request
        self._price = price
        self._events = events
        self._at_start: spend.Usage | None = None
        self._closed = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> Any:
        if self._closed:
            raise StopAsyncIteration
        try:
            event = await anext(self._events)
        except StopAsyncIteration:
            await self.aclose("stream_broken")
            if not self.complete:
                raise ClaudeCallError("stream_broken", started=self.started) from None
            raise
        except Exception as exc:  # the SDK's error for an `error` event, or its transport's for a broken body
            code = "stream_error" if isinstance(exc, APIStatusError) else "stream_broken"
            await self.aclose(code)
            if self.complete:  # the message had ended; only the connection's close failed
                raise StopAsyncIteration from None
            raise ClaudeCallError(code, started=self.started) from None
        self._observe(event)
        return event

    def _observe(self, event: Any) -> None:
        if event.type == "message_start":
            self.started = True
            self.model = event.message.model
            self.usage = self._at_start = _read_usage(event.message.usage)
        elif event.type == "message_delta":
            self.usage = _read_usage(event.usage, self.usage)
            self.stop_reason = event.delta.stop_reason or self.stop_reason
            if event.delta.stop_details is not None:
                self.refusal_category = event.delta.stop_details.category
        elif event.type == "message_stop":
            self.complete = True

    def _settlement(self, error: str) -> spend.Settlement:
        request_id = self.provider_request_id
        if self.complete and self.usage is not None and self.usage.output_tokens is not None:
            return spend.completed(
                self._price, self.usage, stop_reason=self.stop_reason, refusal_category=self.refusal_category,
                provider_request_id=request_id,
            )  # fmt: skip
        if self._at_start is not None:
            return spend.partial(
                self._price, self._at_start, self._request.max_tokens, error, provider_request_id=request_id
            )
        return spend.orphaned(error, provider_request_id=request_id)

    async def aclose(self, error: str = "closed") -> None:
        """Close the stream and settle; ``error`` is the code recorded when the message is not complete."""
        if self._closed:
            return
        self._closed = True
        try:
            await self._events.close()
        except Exception as exc:
            log.warning("closing a Claude stream failed: %s", type(exc).__name__)
        finally:
            await self._owner.finish(self.call_id, self._settlement(error))
