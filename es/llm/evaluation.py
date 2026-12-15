"""Evaluation's entry to Claude (spec Part 10 §10.10 "Runs", §10.12 "Recordings", §10.15; Part 06 §6.1, §6.9;
REQ-C4-01; I-3, I-13; ADR-054). Only ``eval/`` may import this module: the lint row ``evaluation-entry`` refuses it
anywhere else.

``EvaluationClaude`` is the product's client with another key and other budgets, so the product's own code runs on it
in process. Every request passes ``call_claude``'s checks of rights, route and size and is reserved in the evaluation
database before it is sent. What differs is what happens once it may be sent:

- **A known reply is replayed.** ``replies`` maps a request (``request_key``) to the reply it got. Such a request is not
  sent or paid for again: its text comes back as a stream of pieces of ``PIECE`` characters.
- **Streamed** (``batch=False``): the call is the product's, and its whole reply is kept in ``replies``.
- **By Batch** (``batch=True``): the request is held and its turn ends with ``held_for_batch``. ``submit`` reserves and
  sends everything held as one Batch, ``collect`` settles each call and keeps its reply, and the same turn run again
  then finds it. Prices are halved, for the reservation too.

``paid`` lists what each settled call cost, for the evaluation ledger. A Batch that is sent is described by a
``Submitted``, which its caller stores before waiting: with it another process can collect the same Batch. Replies hold
Claude's text, so whoever stores them does so outside git. ``discard`` deletes a Batch at the vendor."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, MutableMapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import batched
from types import SimpleNamespace
from typing import Any, Final, cast
from uuid import UUID

from es.config.prices import ClaudePrice, Prices, load_prices
from es.config.settings import Settings
from es.llm import spend
from es.llm.builder import ClaudeRequest, FittedRequest
from es.llm.client import (
    CLAUDE,
    AccountUnit,
    BudgetContext,
    Claude,
    ClaudeCallError,
    ClaudeStream,
    Connect,
    _spend_refusal,
    sdk_over,
)
from es.llm.rights import DocumentRight
from es.search.budget import BudgetConfig
from es.vendors.factory import require_real_client
from es.vendors.pinned import pinned_async_client_v2

__all__ = [
    "HELD",
    "PIECE",
    "AllowanceError",
    "BatchLostError",
    "EvaluationClaude",
    "Paid",
    "Reply",
    "SentCall",
    "Submitted",
    "batch_prices",
    "evaluation_budgets",
    "evaluation_claude",
    "pieces",
    "request_key",
]

HELD: Final = "held_for_batch"
PIECE: Final = 40  # characters of a replayed delta
_WHOLE_MONTH: Final = Fraction(31)  # no daily share: a run spends in a day what the stop rule admitted


class AllowanceError(RuntimeError):
    """A call that would take the run past the cost it was admitted at."""


class BatchLostError(RuntimeError):
    """The vendor did not say whether it took a Batch. Its calls are settled at their full reservation."""


@dataclass(frozen=True, slots=True)
class Reply:
    """One complete reply, as §10.12 records it: the text blocks, the stop reason and the usage."""

    call_id: UUID
    model: str
    blocks: tuple[str, ...]
    stop_reason: str | None
    refusal_category: str | None
    usage: spend.Usage

    @property
    def text(self) -> str:
        return "".join(self.blocks)


@dataclass(frozen=True, slots=True)
class SentCall:
    """A reserved call: which request it is and what it reserved, in micro-USD."""

    key: str
    route: str
    model: str
    prompt_version: int
    reserved: int


@dataclass(frozen=True, slots=True)
class Submitted:
    """A Batch at the vendor and its calls, by call id."""

    batch_id: str
    calls: Mapping[UUID, SentCall]


@dataclass(frozen=True, slots=True)
class Paid:
    """What one call cost. ``usage`` is None where the vendor reported none and the full reservation was settled."""

    call_id: UUID
    call: SentCall
    micro_usd: int
    usage: spend.Usage | None
    batch: bool


def request_key(request: ClaudeRequest) -> str:
    """The identity of a request: everything that is sent."""
    return hashlib.sha256(json.dumps(request.message_params(), sort_keys=True).encode()).hexdigest()


def batch_prices(prices: Prices) -> Prices:
    """Half of each Claude price (§10.14)."""
    halved = {
        model: replace(
            price, input=price.input / 2, output=price.output / 2, cache_read=price.cache_read / 2,
            cache_write_5m=price.cache_write_5m / 2, cache_write_1h=price.cache_write_1h / 2,
        )
        if isinstance(price, ClaudePrice) else price
        for model, price in prices.models.items()
    }  # fmt: skip
    return replace(prices, models=halved)


def evaluation_budgets(cap_micro_usd: int) -> BudgetConfig:
    """The evaluation database's budgets: a month of evaluation's own cap, without a daily share of it."""
    return replace(BudgetConfig.from_quotas(), llm_month=cap_micro_usd, pacing_factor=_WHOLE_MONTH)


def pieces(text: str) -> Iterator[str]:
    """``text`` as the fixed-size deltas of a replay."""
    return ("".join(piece) for piece in batched(text, PIECE, strict=False))


class _Replay:
    """A known reply as the SDK's event stream."""

    def __init__(self, reply: Reply) -> None:
        self.response = SimpleNamespace(headers={})
        self._events = self._of(reply)

    @staticmethod
    def _of(reply: Reply) -> Iterator[Any]:
        used = reply.usage
        usage = SimpleNamespace(
            input_tokens=used.input_tokens, output_tokens=used.output_tokens, cache_read_input_tokens=used.cache_read,
            cache_creation_input_tokens=used.cache_write_5m + used.cache_write_1h,
            cache_creation=SimpleNamespace(
                ephemeral_1h_input_tokens=used.cache_write_1h, ephemeral_5m_input_tokens=used.cache_write_5m
            ),
            output_tokens_details=SimpleNamespace(thinking_tokens=used.thinking_tokens),
        )  # fmt: skip
        yield SimpleNamespace(type="message_start", message=SimpleNamespace(model=reply.model, usage=usage))
        for index, block in enumerate(reply.blocks):
            for piece in pieces(block):
                delta = SimpleNamespace(type="text_delta", text=piece)
                yield SimpleNamespace(type="content_block_delta", index=index, delta=delta)
        why = SimpleNamespace(category=reply.refusal_category) if reply.refusal_category else None
        ended = SimpleNamespace(stop_reason=reply.stop_reason, stop_details=why)
        yield SimpleNamespace(type="message_delta", delta=ended, usage=usage)
        yield SimpleNamespace(type="message_stop")

    async def __anext__(self) -> Any:
        try:
            return next(self._events)
        except StopIteration:
            raise StopAsyncIteration from None

    async def close(self) -> None: ...


class _Recorded(ClaudeStream):
    """A live stream whose whole reply is kept."""

    def keep(self, key: str, replies: MutableMapping[str, Reply]) -> None:
        self._key, self._replies, self._blocks = key, replies, dict[int, str]()

    def _observe(self, event: Any) -> None:
        super()._observe(event)
        if event.type == "content_block_delta" and event.delta.type == "text_delta":
            self._blocks[event.index] = self._blocks.get(event.index, "") + event.delta.text
        elif event.type == "message_stop" and self.model is not None and self.usage is not None:
            blocks = tuple(self._blocks[n] for n in sorted(self._blocks))
            self._replies[self._key] = Reply(
                self.call_id, self.model, blocks, self.stop_reason, self.refusal_category, self.usage
            )


@dataclass(frozen=True, slots=True)
class _Held:
    fitted: FittedRequest
    rights: tuple[DocumentRight, ...]
    ctx: BudgetContext


@dataclass
class _Ended:
    """How a Batch's calls ended, by call id."""

    settlements: dict[UUID, spend.Settlement] = field(default_factory=dict)
    replies: dict[UUID, Reply] = field(default_factory=dict)


class EvaluationClaude(Claude):
    """See the module. ``prices`` are list prices; a Batch client halves them. ``allowance`` is what this client may
    spend, in micro-USD, a call in flight at its reservation; None is no limit but the budgets'."""

    def __init__(
        self, connect: Connect, sdk: Callable[[], Any], *, budgets: BudgetConfig, batch: bool = False,
        replies: MutableMapping[str, Reply] | None = None, prices: Prices | None = None, allowance: int | None = None,
    ) -> None:  # fmt: skip
        listed = prices or load_prices()
        super().__init__(connect, sdk, prices=batch_prices(listed) if batch else listed, budgets=budgets)
        self.batch = batch
        self.replies: MutableMapping[str, Reply] = {} if replies is None else replies
        self.held: dict[str, _Held] = {}
        self.asked = 0  # how many times a turn was held, an equal request of another turn included
        self.left = allowance
        self.paid: list[Paid] = []
        self._sent: dict[UUID, SentCall] = {}

    # -- the product's seams

    async def _open(
        self, sdk: Any, fitted: FittedRequest, rights: tuple[DocumentRight, ...], ctx: BudgetContext
    ) -> ClaudeStream:
        request = fitted.request
        key = request_key(request)
        known = self.replies.get(key)
        if known is not None:
            price = self._prices.claude(request.model)
            return ClaudeStream(self, known.call_id, request, price, _Replay(known), sent_at=time.monotonic())
        if not self.batch:
            return await super()._open(sdk, fitted, rights, ctx)
        self._worst_case(fitted, rights, ctx)  # refused now, not when the Batch is sent
        self.held[key] = _Held(fitted, rights, ctx)
        self.asked += 1
        raise ClaudeCallError(HELD, status=400)  # a status that open_call does not try again

    def _stream(self, call_id: UUID, request: ClaudeRequest, events: Any, sent_at: float) -> ClaudeStream:
        stream = _Recorded(self, call_id, request, self._prices.claude(request.model), events, sent_at=sent_at)
        key = request_key(request)
        stream.keep(key, self.replies)
        self._sent[call_id] = replace(self._sent[call_id], key=key)
        return stream

    async def _reserve(self, call: spend.SpendCall, amount: int, unit: AccountUnit | None) -> None:
        if self.left is not None and amount > self.left:
            raise AllowanceError(f"a call of up to {amount} micro-USD, and {self.left} are left of the run's estimate")
        await super()._reserve(call, amount, unit)
        self._follow(call.call_id, SentCall("", call.route, call.model, call.prompt_version, amount))

    def _follow(self, call_id: UUID, call: SentCall) -> None:
        if self.left is not None and call_id not in self._sent:
            self.left -= call.reserved
        self._sent[call_id] = call

    async def _settle(self, call_id: UUID, settlement: spend.Settlement) -> None:
        call = self._sent.pop(call_id, None)
        if call is None:  # a replayed reply: its call was settled when it was paid
            return
        micro_usd = call.reserved if settlement.amount is None else settlement.amount
        if self.left is not None:
            self.left += call.reserved - micro_usd
        if micro_usd:
            self.paid.append(Paid(call_id, call, micro_usd, settlement.usage, self.batch))
        await super()._settle(call_id, settlement)

    # -- the Batch

    async def submit(self) -> Submitted | None:
        """Reserve and send everything held as one Batch; None when nothing is. When a reservation is refused nothing
        is sent, and what was reserved for the others is released."""
        held, self.held = self.held, {}
        if not held:
            return None
        requests, calls = [], dict[UUID, SentCall]()
        try:
            for key, item in held.items():
                call, amount = self._worst_case(item.fitted, item.rights, item.ctx)
                await self._reserve(call, amount, None)  # the account's unit belongs to a live turn
                calls[call.call_id] = self._sent[call.call_id] = replace(self._sent[call.call_id], key=key)
                requests.append({"custom_id": str(call.call_id), "params": item.fitted.request.message_params()})
        except BaseException:
            await self._finish_all(calls, spend.released("not_sent"))
            raise
        if self._sdk is None:
            self._sdk = self._build_sdk()
        try:
            batch = await self._sdk.messages.batches.create(requests=cast(Any, requests))
        except BaseException as exc:
            status = getattr(exc, "status_code", None)
            if not isinstance(status, int):  # no answer: the vendor may have taken it
                await self._finish_all(calls, spend.orphaned("transport"))
                if not isinstance(exc, Exception):
                    raise
                raise BatchLostError(f"{len(calls)} calls: the vendor did not confirm the Batch") from exc
            await self._finish_all(calls, spend.released(f"http_{status}"))
            if (code := _spend_refusal(cast(Any, exc))) is not None:
                raise await self._vendor_refused(code) from None
            raise ClaudeCallError(f"http_{status}", status=status) from None
        return Submitted(batch.id, calls)

    async def collect(
        self, sent: Submitted, *, poll_s: float = 60.0, wait: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> None:
        """Wait for ``sent`` to end, settle each of its calls and keep the replies. A failure while waiting settles
        nothing, so the same ``Submitted`` can be collected again. A call that errored, expired or was cancelled is not
        billed (§10.14 prices what succeeded); one the results do not name is settled in full."""
        if self._sdk is None:
            self._sdk = self._build_sdk()
        batches = self._sdk.messages.batches
        while (await batches.retrieve(sent.batch_id)).processing_status != "ended":
            await wait(poll_s)
        ended = _Ended()
        async for line in await batches.results(sent.batch_id):
            call = sent.calls.get(UUID(line.custom_id))
            if call is not None:
                self._read(UUID(line.custom_id), call, line.result, ended)
        for call_id, call in sent.calls.items():
            self._follow(call_id, call)
            await self.finish(call_id, ended.settlements.get(call_id, spend.orphaned("no_batch_result")))
            if call_id in ended.replies:
                self.replies[call.key] = ended.replies[call_id]

    def _read(self, call_id: UUID, call: SentCall, result: Any, ended: _Ended) -> None:
        if result.type != "succeeded":
            ended.settlements[call_id] = spend.released(f"batch_{result.type}")
            return
        message, raw = result.message, result.message.usage
        split, details = raw.cache_creation, raw.output_tokens_details
        hour = split.ephemeral_1h_input_tokens if split is not None else 0
        usage = spend.Usage(
            raw.input_tokens, raw.output_tokens, details.thinking_tokens if details is not None else None,
            raw.cache_read_input_tokens or 0, (raw.cache_creation_input_tokens or 0) - hour, hour,
        )  # fmt: skip
        category = message.stop_details.category if message.stop_details is not None else None
        ended.settlements[call_id] = spend.completed(
            self._prices.claude(call.model), usage, stop_reason=message.stop_reason, refusal_category=category
        )
        blocks = tuple(block.text for block in message.content if block.type == "text")
        ended.replies[call_id] = Reply(call_id, message.model, blocks, message.stop_reason, category, usage)

    async def discard(self, batch_id: str) -> None:
        """Delete an ended Batch at the vendor: its requests hold article text. Raises when it could not be."""
        if self._sdk is None:
            self._sdk = self._build_sdk()
        await self._sdk.messages.batches.delete(batch_id)

    async def _finish_all(self, calls: Mapping[UUID, SentCall], settlement: spend.Settlement) -> None:
        for call_id in calls:
            await self.finish(call_id, settlement)


def evaluation_claude(
    connect: Connect, key: str, *, cap_micro_usd: int, batch: bool = False,
    replies: MutableMapping[str, Reply] | None = None, environ: Mapping[str, str] | None = None,
    allowance: int | None = None,
) -> EvaluationClaude:  # fmt: skip
    """The real client on evaluation's own ``key`` (HUMAN-H6), pinned as the product's is; never in ``test`` or
    ``drill``. ``connect`` opens the evaluation database, which holds the reservations."""
    require_real_client(Settings(database_url=""), service="evaluation claude", secret_file=None, environ=environ)
    return EvaluationClaude(
        connect, lambda: sdk_over(pinned_async_client_v2(CLAUDE.pin, follow_redirects=False), key),
        budgets=evaluation_budgets(cap_micro_usd), batch=batch, replies=replies, allowance=allowance,
    )  # fmt: skip
