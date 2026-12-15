"""Claude's money: reserve the worst case, settle from ``usage``, sweep what was left open (spec Part 06 §6.9, §6.10
"Vendor limit"; Part 03 §3.9.2; REQ-A3-14, REQ-B2-38, REQ-C1-15, REQ-C4-16, REQ-C4-17, REQ-D1-04; I-13).

All amounts are integer micro-USD, rounded up. Every function that moves money first locks its ``spend_budgets`` rows in
name order, as every spend writer does (``es.search.budget`` for Voyage), so none can deadlock with another.

- ``reserve`` adds the worst case to ``llm_day``, ``llm_month`` and ``variable_month`` and inserts the ``spend_calls``
  row, or changes nothing: a cap overrun and the vendor block refuse with ``BudgetRefusedError``. A missing row and a
  changed month cap are first paced by ``es.search.budget.pace``, the function the 00:00Z job runs (§6.10).
- ``resets_at`` is §6.10's one rule of when a refusal ends; the refusal and the feature state (``es.llm.suspension``)
  both use it.
- ``settle`` moves a reservation to committed spend once, whatever calls it again, on the rows and periods of the day
  the call was reserved. The four outcomes of §6.9's table are ``completed``, ``released``, ``orphaned`` and
  ``partial``.
- ``spend_sweep`` (every minute) settles a reservation that nothing settled at its full amount.
- ``set_vendor_block`` is the only setter of ``instance_state.llm_vendor_block``. A block holds until the first of the
  next month (``block_in_force``), and ``clear_past_block`` deletes it then, in the ``budget_pacing`` job.

This module imports no SDK, and neither does anything else the worker loads. ``spend_calls`` holds ids, counts and
codes: no prompt, query or article text and no provider text.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from es.api.problems import ProblemError
from es.config.llm import Route
from es.config.prices import ClaudePrice
from es.llm.rights import DocumentRight
from es.search.budget import LLM, BudgetConfig, needs_pacing, pace, periods

__all__ = [
    "BUDGETS",
    "SWEEP_AFTER_S",
    "VENDOR_BLOCK_KEY",
    "BudgetRefusedError",
    "Settlement",
    "SpendCall",
    "Usage",
    "any_paid",
    "block_in_force",
    "budget_exhausted",
    "clear_past_block",
    "completed",
    "exhausted_until",
    "orphaned",
    "partial",
    "read_vendor_block",
    "released",
    "reserve",
    "reserve_amount",
    "resets_at",
    "set_vendor_block",
    "settle",
    "settle_amount",
    "spend_sweep",
    "sweep",
]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]

BUDGETS: Final = LLM.budgets  # llm_day, llm_month, variable_month: the one lock order of §3.9.2
VENDOR_BLOCK_KEY: Final = "llm_vendor_block"
SWEEP_AFTER_S: Final[dict[str, int]] = {"ask": 150, "summary": 90}  # §6.9: the route's deadline + 60 s


# ---- amounts ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Usage:
    """One call's reported tokens. ``input_tokens`` excludes cached tokens; ``output_tokens`` includes thinking."""

    input_tokens: int
    output_tokens: int | None = None  # None: the stream ended before its final count
    thinking_tokens: int | None = None
    cache_read: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0


def reserve_amount(price: ClaudePrice, *, system_tokens: int, input_tokens: int, max_tokens: int) -> int:
    """§6.9: the system prompt as a 5-minute cache write, the rest of the input at the input price, full output."""
    rest = max(0, input_tokens - system_tokens)
    return math.ceil(price.cache_write_5m * system_tokens + price.input * rest + price.output * max_tokens)


def settle_amount(price: ClaudePrice, usage: Usage, *, output_tokens: int) -> int:
    return math.ceil(
        price.input * usage.input_tokens
        + price.cache_write_5m * usage.cache_write_5m
        + price.cache_write_1h * usage.cache_write_1h
        + price.cache_read * usage.cache_read
        + price.output * output_tokens
    )


# ---- reserve ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SpendCall:
    """What a reservation records about its call."""

    call_id: UUID
    route: Route
    model: str
    effort: str
    prompt_version: int
    rights: tuple[DocumentRight, ...]
    request_id: UUID | None
    turn_id: UUID | None
    account_id: UUID | None
    key_id: UUID | None


class BudgetRefusedError(Exception):
    """The reservation was refused: ``rows`` are the budgets that could not admit it, ``VENDOR_BLOCK_KEY`` among them
    while the vendor block is in force; ``at`` is the database clock."""

    def __init__(self, rows: Collection[str], at: datetime) -> None:
        super().__init__(f"refused by {', '.join(sorted(rows))}")
        self.rows = frozenset(rows)
        self.at = at


def resets_at(rows: Collection[str], at: datetime) -> datetime:
    """§6.10's "Shut-off" table: the next 00:00Z when only ``llm_day`` refuses, else the first of the next month."""
    midnight = at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if set(rows) == {LLM.day}:
        return midnight + timedelta(days=1)
    return (midnight.replace(day=1) + timedelta(days=32)).replace(day=1)


def exhausted_until(reset: datetime, at: datetime) -> ProblemError:
    """503 ``llm-budget-exhausted``, read at ``at``, that ends at ``reset``."""
    return ProblemError(
        "llm-budget-exhausted", "The service's budget for model calls is used up until the reset.",
        retry_after=max(1, math.ceil((reset - at).total_seconds())), extensions={"quota_reset": reset},
    )  # fmt: skip


def budget_exhausted(rows: Collection[str], at: datetime) -> ProblemError:
    """The refusal of ``rows`` with §6.10's reset."""
    return exhausted_until(resets_at(rows, at), at)


# §3.9.2's period expressions, on the database clock in UTC.
_DAY = "(now() AT TIME ZONE 'UTC')::date"
_MONTH = "date_trunc('month', now() AT TIME ZONE 'UTC')::date"
_CURRENT = f"(('llm_day', {_DAY}), ('llm_month', {_MONTH}), ('variable_month', {_MONTH}))"
_LOCK = f"""
SELECT budget, cap_micro_usd, committed_micro_usd, reserved_micro_usd FROM spend_budgets
 WHERE (budget, period_start) IN {_CURRENT} ORDER BY budget, period_start FOR UPDATE
"""  # noqa: S608 -- constants only
_RESERVE = f"""
UPDATE spend_budgets SET reserved_micro_usd = reserved_micro_usd + %s WHERE (budget, period_start) IN {_CURRENT}
"""  # noqa: S608 -- constants only
_INSERT_CALL = """
INSERT INTO spend_calls (call_id, provider, feature, state, reserved_micro_usd, budgets, model, effort, prompt_version,
                         request_id, turn_id, account_id, key_id, document_ids, document_ai_input)
VALUES (%(call)s, 'anthropic', %(route)s, 'reserved', %(amount)s, %(budgets)s, %(model)s, %(effort)s, %(prompt)s,
        %(request)s, %(turn)s, %(account)s, %(key)s, %(docs)s, %(ai_input)s::ai_input_value[])
"""


async def _now(conn: AsyncConn) -> datetime:
    row = await (await conn.execute("SELECT now()")).fetchone()
    assert row is not None  # noqa: S101 -- a SELECT without FROM has a row
    at: datetime = row[0]
    return at


async def _try_reserve(
    conn: AsyncConn, call: SpendCall, amount: int, config: BudgetConfig, *, last: bool = False
) -> bool:
    """One all-or-nothing transaction; False, with nothing changed, when the rows must be paced first. The ``last``
    attempt takes a month cap that still differs as it is, at the lower of the stored and the configured value."""
    async with conn.transaction():
        rows = await (await conn.execute(_LOCK)).fetchall()
        caps = {r[0]: r[1] for r in rows}
        if needs_pacing(caps, config, LLM):
            if not last or len(rows) < len(BUDGETS):
                return False
            caps |= {b: min(caps[b], config.month_cap(b)) for b in LLM.month_rows}
        now = await _now(conn)
        over = [r[0] for r in rows if r[2] + r[3] + amount > caps[r[0]]]
        if block_in_force(await read_vendor_block(conn), now):
            over.append(VENDOR_BLOCK_KEY)
        if over:
            raise BudgetRefusedError(over, now)
        updated = await conn.execute(_RESERVE, [amount])
        if updated.rowcount != len(BUDGETS):
            raise RuntimeError("a reservation touched part of its budget rows")  # rolls the transaction back
        params = {
            "call": call.call_id, "route": call.route, "amount": amount, "budgets": list(BUDGETS), "model": call.model,
            "effort": call.effort, "prompt": call.prompt_version, "request": call.request_id, "turn": call.turn_id,
            "account": call.account_id, "key": call.key_id, "docs": [r.document_id for r in call.rights],
            "ai_input": [r.ai_input for r in call.rights],
        }  # fmt: skip
        await conn.execute(_INSERT_CALL, params)
    return True


async def reserve(conn: AsyncConn, call: SpendCall, amount: int, config: BudgetConfig) -> None:
    """Reserve ``amount`` for ``call`` against the three budgets, or raise ``BudgetRefusedError`` and change no amount.
    The second pacing covers a period that turned between the first and its reservation. While a deploy runs processes
    on two configurations, each puts its own cap back, so the last attempt does not insist on its own: a spent budget,
    and never that contest, is what refuses. Rows that pacing cannot supply are a 503 ``service-unavailable``."""
    if not conn.autocommit:  # an enclosing transaction would hold the budget locks through the model call
        raise RuntimeError("a reservation needs an autocommit connection")
    for _ in range(2):
        if await _try_reserve(conn, call, amount, config):
            return
        await pace(conn, config, await _now(conn), LLM)
    if not await _try_reserve(conn, call, amount, config, last=True):
        log.error("ALERT llm-budget-rows-missing call %s", call.call_id)
        raise ProblemError("service-unavailable", "The budget for model calls cannot be read now.", retry_after=5)


# ---- settle -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Settlement:
    """How one call ended. ``amount`` None settles the full reservation; ``error`` is this service's own code."""

    state: Literal["settled", "released", "orphaned"]
    amount: int | None
    usage: Usage | None = None
    stop_reason: str | None = None
    refusal_category: str | None = None
    provider_request_id: str | None = None
    error: str | None = None


def completed(
    price: ClaudePrice,
    usage: Usage,
    *,
    stop_reason: str | None = None,
    refusal_category: str | None = None,
    provider_request_id: str | None = None,
) -> Settlement:
    """A complete stream: the reported usage."""
    if usage.output_tokens is None:
        raise ValueError("a complete stream reports its output tokens")
    amount = settle_amount(price, usage, output_tokens=usage.output_tokens)
    return Settlement("settled", amount, usage, stop_reason, refusal_category, provider_request_id)


def released(error: str, *, provider_request_id: str | None = None) -> Settlement:
    """Not billed: an HTTP error response before ``message_start``, or a connection that never opened."""
    return Settlement("released", 0, provider_request_id=provider_request_id, error=error)


def orphaned(error: str, *, provider_request_id: str | None = None) -> Settlement:
    """Unknown whether it was billed: the full reservation."""
    return Settlement("orphaned", None, provider_request_id=provider_request_id, error=error)


def partial(
    price: ClaudePrice, at_start: Usage, max_tokens: int, error: str, *, provider_request_id: str | None = None
) -> Settlement:
    """Ended after ``message_start`` (broken stream, deadline, disconnect): the input it reported and full output."""
    amount = settle_amount(price, at_start, output_tokens=max_tokens)
    return Settlement("settled", amount, at_start, provider_request_id=provider_request_id, error=error)


# The rows a call reserved on: its ``budgets``, for the UTC periods of its ``created_at`` (§3.9.2).
_OF_CALL = """c.call_id = %(call)s AND b.budget = ANY (c.budgets)
   AND b.period_start = CASE WHEN right(b.budget, 4) = '_day' THEN (c.created_at AT TIME ZONE 'UTC')::date
                             ELSE date_trunc('month', c.created_at AT TIME ZONE 'UTC')::date END"""
_LOCK_OF_CALL = f"""
SELECT b.budget FROM spend_budgets b, spend_calls c WHERE {_OF_CALL} ORDER BY b.budget, b.period_start FOR UPDATE OF b
"""  # noqa: S608 -- constants only
_SETTLE_CALL = """
UPDATE spend_calls
   SET state = %(state)s, settled_at = now(), settled_micro_usd = coalesce(%(amount)s::bigint, reserved_micro_usd),
       input_tokens = %(input)s, output_tokens = %(output)s, thinking_tokens = %(thinking)s,
       cache_read_tokens = %(read)s, cache_write_tokens = %(write)s, stop_reason = %(stop)s,
       refusal_category = %(category)s, provider_request_id = %(provider_id)s, error = %(error)s
 WHERE call_id = %(call)s AND state = 'reserved'
RETURNING reserved_micro_usd, settled_micro_usd, cardinality(budgets)
"""
_MOVE = f"""
UPDATE spend_budgets b SET reserved_micro_usd = b.reserved_micro_usd - c.reserved_micro_usd,
                           committed_micro_usd = b.committed_micro_usd + c.settled_micro_usd
  FROM spend_calls c WHERE {_OF_CALL}
"""  # noqa: S608 -- constants only


async def settle(conn: AsyncConn, call_id: UUID, settlement: Settlement) -> bool:
    """Apply ``settlement`` to an open reservation, once; False when the call was already settled."""
    usage = settlement.usage
    params = {
        "call": call_id, "state": settlement.state, "amount": settlement.amount,
        "input": usage and usage.input_tokens, "output": usage and usage.output_tokens,
        "thinking": usage and usage.thinking_tokens, "read": usage and usage.cache_read,
        "write": usage and usage.cache_write_5m + usage.cache_write_1h, "stop": settlement.stop_reason,
        "category": settlement.refusal_category, "provider_id": settlement.provider_request_id,
        "error": settlement.error,
    }  # fmt: skip
    async with conn.transaction():
        await conn.execute(_LOCK_OF_CALL, {"call": call_id})
        row = await (await conn.execute(_SETTLE_CALL, params)).fetchone()
        if row is None:
            return False
        reserved, settled, budgets = row
        if (await conn.execute(_MOVE, {"call": call_id})).rowcount != budgets:
            raise RuntimeError("a settlement touched part of its budget rows")  # rolls the transaction back
    if settled > reserved:  # usage beyond what count_tokens said: the ledger keeps the true cost (ADR-046 §7)
        log.error("ALERT llm-settled-above-reservation call %s: %d over %d", call_id, settled, reserved)
    return True


_PAID = """
SELECT EXISTS (SELECT 1 FROM spend_calls WHERE call_id = ANY (%s) AND (state = 'reserved' OR settled_micro_usd > 0))
"""


async def any_paid(conn: AsyncConn, call_ids: Sequence[UUID]) -> bool:
    """Whether one of the calls cost something (Part 06 §6.8 "What counts"). One that is not settled yet will: the sweep
    settles it at its full amount."""
    row = await (await conn.execute(_PAID, [list(call_ids)])).fetchone()
    return row is not None and bool(row[0])


# ---- the sweep and the vendor block ---------------------------------------------------------------------------

_OPEN = """
SELECT call_id FROM spend_calls
 WHERE state = 'reserved' AND provider = 'anthropic'
   AND created_at < now() - make_interval(secs => CASE feature WHEN 'ask' THEN %(ask)s ELSE %(summary)s END)
 ORDER BY created_at
"""


async def sweep(conn: AsyncConn) -> int:
    """Settle every reservation past its route's deadline + 60 s at its full amount, each in its own transaction, so one
    bad row does not stop the rest; returns how many were settled."""
    rows = await (await conn.execute(_OPEN, SWEEP_AFTER_S)).fetchall()
    settled = 0
    for (call_id,) in rows:
        try:
            settled += await settle(conn, call_id, orphaned("sweep"))
        except (psycopg.DatabaseError, RuntimeError) as exc:
            log.error("ALERT llm-sweep-failed call %s: %s", call_id, type(exc).__name__)
    if settled:
        log.warning("llm spend sweep: %d open reservations settled at their full amount", settled)
    return settled


async def spend_sweep(ctx: Any) -> None:
    """The ``spend_sweep`` handler (§3.8.1). Each settlement applies once, so the job needs no fence."""
    async with ctx.pool.connection() as conn:
        await sweep(conn)


_BLOCK = """
INSERT INTO instance_state (key, value, updated_at) VALUES (%s, to_jsonb(now()), now())
ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at RETURNING now()
"""


async def set_vendor_block(conn: AsyncConn, code: str) -> datetime:
    """Record that the vendor refused for spend (§6.10) and alert; returns the time set. A later refusal moves the time,
    so a block left from last month cannot hide one set in this month."""
    row = await (await conn.execute(_BLOCK, [VENDOR_BLOCK_KEY])).fetchone()
    assert row is not None  # noqa: S101 -- an upsert without a WHERE returns its row
    log.error("ALERT llm-vendor-block set: %s", code)
    at: datetime = row[0]
    return at


async def read_vendor_block(conn: AsyncConn) -> Any:
    """The stored value: the time the block was set, or None."""
    row = await (await conn.execute("SELECT value FROM instance_state WHERE key = %s", [VENDOR_BLOCK_KEY])).fetchone()
    return None if row is None else row[0]


def block_in_force(value: Any, at: datetime) -> bool:
    """§6.10: a block holds until the first of the month after it was set, whether or not the job has run. A value that
    is not a time holds until the operator clears it."""
    if value is None:
        return False
    try:
        set_at = datetime.fromisoformat(value)
        return set_at >= datetime.combine(periods(at)[1], datetime.min.time(), UTC)
    except TypeError, ValueError:
        return True


async def clear_past_block(conn: AsyncConn, at: datetime) -> bool:
    """Delete a block of an earlier month; True when one was. One set again meanwhile has another value and stays."""
    value = await read_vendor_block(conn)
    if value is None or block_in_force(value, at):
        return False
    deleted = await conn.execute(
        "DELETE FROM instance_state WHERE key = %s AND value = %s", [VENDOR_BLOCK_KEY, Jsonb(value)]
    )
    return deleted.rowcount == 1
