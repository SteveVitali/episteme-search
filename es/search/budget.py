"""The budget rows of both vendors, and the Voyage budget (spec Part 05 §5.11, Part 10 §10.4, §10.5, Part 03 §3.9.2,
Part 06 §6.10; REQ-C2-16, REQ-D2-02, REQ-D2-03, REQ-C4-20; I-13; ADR-017, ADR-047).

A vendor's ``Line`` is its paced day row and its month row (``VOYAGE``, ``LLM``); ``variable_month`` covers both.
Amounts are integer micro-USD; ``period_start`` is the UTC day for a day row and the first of the UTC month for the
others. Claude reserves on its line (``es.llm.spend``); Voyage checks, then commits, and never reserves (§3.9.2).

- **Rows.** A missing row of the current period is created by the 00:00Z ``budget_pacing`` job or by the first reader
  that needs it, with the same formula (``ensure_rows``). The month caps are ``[budgets]`` of ``config/quotas.toml``,
  read through M0.2's loader; a cap that differs from the stored row's is a cap change, applied at once by the reader
  that sees it (``pace``, ``read_rows``).
- **Pacing (§6.10, §10.4).** ``day.cap = floor(pacing_factor x (month.cap - committed - reserved) / days_left)``,
  days_left counting today (Voyage's reserved amount is always 0). On a change during the day the day's own committed
  and reserved amounts are added back before the division, so the month terms are those of the start of the day.
- **Room (§5.11.1).** ``room = min(cap - committed - reserved)`` over the three rows, read once per request (§5.1.3
  step 2). The yield order: rerank is refused while room is below the embedding reserve (``[budgets]
  embedding_reserve``), query embedding while it is below $0.002, document embedding while it is below the next
  batch's estimated cost after free tokens, with ``voyage_day`` left out while a backfill is open (§4.14).
- **Settlement (§5.11.2, §3.9.2).** After a call, one transaction locks the call's rows in name order
  (``ORDER BY budget, period_start FOR UPDATE``, as every spend writer does), inserts the ``spend_calls`` row
  (``settled``, or ``orphaned`` at the estimated tokens after a timeout) and adds the cost to the rows it names, once:
  the insert is keyed by ``call_id``, so a retried write changes nothing twice. Only document batches draw down
  ``instance_state.voyage_free_tokens_remaining`` (a missing key reads 0); the cost is tokens x the price in
  ``config/prices.toml``, rounded up to a micro-dollar.
- **A lost write closes the line (§5.11.2).** ``SpendLedger`` keeps a row whose write failed, retries it every 10 s
  and alerts; while it holds one, room is 0 in this process and every stage is refused.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
import math
import secrets
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Any, Final
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from es.clock import Clock
from es.config.prices import Prices, load_prices
from es.config.quotas import Quotas, load_quotas
from es.ids import derived_uuid7
from es.obs.metrics import METRICS

__all__ = [
    "BUDGETS",
    "FREE_TOKENS_KEY",
    "LLM",
    "QUERY_EMBEDDING_FLOOR",
    "VOYAGE",
    "BudgetConfig",
    "BudgetRow",
    "Line",
    "SpendLedger",
    "Stage",
    "VoyageBudget",
    "VoyageCall",
    "configured_cap",
    "day_cap",
    "days_left",
    "ensure_rows",
    "needs_pacing",
    "new_call_id",
    "pace",
    "periods",
    "read_budget",
    "read_free_tokens",
    "read_rows",
    "settle",
]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]
type Connect = Callable[[], AbstractAsyncContextManager[AsyncConn]]


@dataclass(frozen=True, slots=True)
class Line:
    """A vendor's two budgets. ``variable_month``, which every line shares, is the third row of each."""

    day: str
    month: str

    @property
    def month_rows(self) -> tuple[str, ...]:
        return tuple(sorted(("variable_month", self.month)))

    @property
    def budgets(self) -> tuple[str, ...]:
        """The line's rows in name order: the one lock order of §3.9.2."""
        return tuple(sorted((self.day, *self.month_rows)))


VOYAGE: Final = Line("voyage_day", "voyage_month")
LLM: Final = Line("llm_day", "llm_month")
BUDGETS = VOYAGE.budgets
QUERY_EMBEDDING_FLOOR = 2_000  # µUSD: $0.002, one full document batch (100,000 tokens at $0.02 per million; O1)
FREE_TOKENS_KEY = "voyage_free_tokens_remaining"
RETRY_INTERVAL_S = 10.0

LOST_WRITE_METRIC = "voyage_spend_write_lost"
REFUSED_METRIC = "voyage_budget_refused"
METRICS.declare(LOST_WRITE_METRIC, "Voyage spend rows whose write failed; the line is closed until it succeeds")
METRICS.declare(REFUSED_METRIC, "Voyage stages refused by the budget (Part 05 §5.11.1)")


class Stage(StrEnum):
    """§5.11.1's yield order: the first to yield is the first listed."""

    RERANK = "rerank"
    QUERY_EMBEDDING = "embed_query"
    DOCUMENT_EMBEDDING = "embed_documents"


def _micro(usd: int | float) -> int:
    exact = Fraction(Decimal(str(usd))) * 1_000_000
    if exact.denominator != 1 or exact < 0:
        raise ValueError(f"{usd} USD is not a whole number of micro-dollars")
    return int(exact)


@dataclass(frozen=True, slots=True)
class BudgetConfig:
    """The ``[budgets]`` values this module reads, in micro-USD."""

    llm_month: int
    voyage_month: int
    variable_month: int
    embedding_reserve: int
    pacing_factor: Fraction

    @classmethod
    def from_quotas(cls, quotas: Quotas | None = None) -> BudgetConfig:
        budgets = (quotas or load_quotas()).budgets
        return cls(
            llm_month=_micro(budgets["llm_month"]),
            voyage_month=_micro(budgets["voyage_month"]),
            variable_month=_micro(budgets["variable_month"]),
            embedding_reserve=_micro(budgets["embedding_reserve"]),
            pacing_factor=Fraction(Decimal(str(budgets["pacing_factor"]))),
        )

    def month_cap(self, budget: str) -> int:
        caps = {"llm_month": self.llm_month, "voyage_month": self.voyage_month, "variable_month": self.variable_month}
        return caps[budget]


# ---- periods and the pacing formula -------------------------------------------------------------------------


def periods(at: datetime) -> tuple[date, date]:
    """The UTC day and the first of the UTC month of ``at``."""
    utc = at.astimezone(UTC)
    return utc.date(), utc.date().replace(day=1)


def days_left(at: datetime) -> int:
    """Days left in the UTC month of ``at``, today counted."""
    day = at.astimezone(UTC).date()
    return calendar.monthrange(day.year, day.month)[1] - day.day + 1


def day_cap(month_cap: int, month_used: int, left: int, factor: Fraction) -> int:
    """§6.10, §10.4: ``floor(factor x (cap - committed - reserved) / days_left)``, never below 0; ``month_used`` is what
    the month had committed and reserved at the start of the day."""
    return max(0, math.floor(factor * (month_cap - month_used) / left))


# ---- rows ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BudgetRow:
    budget: str
    period_start: date
    cap: int
    committed: int
    reserved: int

    @property
    def used(self) -> int:
        return self.committed + self.reserved

    @property
    def left(self) -> int:
        return self.cap - self.used


_ENSURE_MONTH = """
INSERT INTO spend_budgets (budget, period_start, cap_micro_usd) VALUES (%s, %s, %s)
ON CONFLICT (budget, period_start) DO NOTHING
"""
_ENSURE_DAY = """
INSERT INTO spend_budgets (budget, period_start, cap_micro_usd)
SELECT %(day_row)s, %(day)s,
       greatest(0, floor(%(factor)s::numeric * (cap_micro_usd - committed_micro_usd - reserved_micro_usd) / %(left)s))
  FROM spend_budgets WHERE budget = %(month_row)s AND period_start = %(month)s
ON CONFLICT (budget, period_start) DO NOTHING
"""
_READ = """
SELECT budget, period_start, cap_micro_usd, committed_micro_usd, reserved_micro_usd FROM spend_budgets
 WHERE (budget, period_start) IN (('variable_month', %(month)s), (%(day_row)s, %(day)s), (%(month_row)s, %(month)s))
 ORDER BY budget, period_start
"""
_LOCK = _READ.rstrip() + " FOR UPDATE"


def _where(line: Line, at: datetime) -> dict[str, Any]:
    day, month = periods(at)
    return {"day_row": line.day, "day": day, "month_row": line.month, "month": month}


async def ensure_rows(conn: AsyncConn, config: BudgetConfig, at: datetime, line: Line = VOYAGE) -> None:
    """Insert the missing rows of ``at``'s periods (§6.10: "or by the first reservation that needs it, with the same
    formula"), in one short transaction of inserts only: an existing row is left as it is and not locked."""
    where = _where(line, at)
    async with conn.transaction():
        for budget in line.month_rows:
            await conn.execute(_ENSURE_MONTH, [budget, where["month"], config.month_cap(budget)])
        factor = Decimal(config.pacing_factor.numerator) / Decimal(config.pacing_factor.denominator)
        await conn.execute(_ENSURE_DAY, {**where, "factor": factor, "left": days_left(at)})


_SET_CAP = "UPDATE spend_budgets SET cap_micro_usd = %s WHERE budget = %s AND period_start = %s"


def _rows(fetched: Sequence[tuple[Any, ...]]) -> dict[str, BudgetRow]:
    return {str(r[0]): BudgetRow(str(r[0]), r[1], int(r[2]), int(r[3]), int(r[4])) for r in fetched}


def configured_cap(budget: str, stored: int, config: BudgetConfig) -> int:
    """The cap a month row takes from ``config/quotas.toml``. ``variable_month`` is only ever lowered by it: Part 10
    §10.5's capper cuts it for the rest of the month and "configuration never raises it again that month" (REQ-D2-12,
    REQ-F3-06), and this reader cannot tell a cut from an old configuration."""
    if budget == "variable_month":
        return min(stored, config.month_cap(budget))
    return config.month_cap(budget)


async def pace(conn: AsyncConn, config: BudgetConfig, at: datetime, line: Line = VOYAGE) -> dict[str, BudgetRow]:
    """``budget_pacing`` for one line (§6.10, §10.4, §3.8.1): create the period's rows, then apply a changed month cap:
    the month row takes the configured cap and the day row is recomputed with the day's own committed and reserved
    amounts added back. Returns the rows."""
    await ensure_rows(conn, config, at, line)
    where = _where(line, at)
    async with conn.transaction():
        rows = _rows(await (await conn.execute(_LOCK, where)).fetchall())
        changed = False
        for budget in line.month_rows:
            row = rows[budget]
            target = configured_cap(budget, row.cap, config)
            if row.cap != target:
                await conn.execute(_SET_CAP, [target, budget, row.period_start])
                changed = changed or budget == line.month
        if changed:
            day_row = rows[line.day]
            start_of_day = rows[line.month].used - day_row.used
            cap = day_cap(config.month_cap(line.month), start_of_day, days_left(at), config.pacing_factor)
            await conn.execute(_SET_CAP, [cap, line.day, day_row.period_start])
        return _rows(await (await conn.execute(_READ, where)).fetchall())


def needs_pacing(caps: Mapping[str, int], config: BudgetConfig, line: Line) -> bool:
    """Whether ``caps`` (the stored cap of each row found) lacks a row of ``line`` or holds a month cap that the
    configuration has changed."""
    return any(b not in caps for b in line.budgets) or any(
        caps[b] != configured_cap(b, caps[b], config) for b in line.month_rows
    )


async def read_rows(conn: AsyncConn, config: BudgetConfig, at: datetime, line: Line) -> dict[str, BudgetRow]:
    """``line``'s three rows of ``at``'s periods, creating a missing one and applying a changed cap first (each in its
    own short transaction, which a reader needs once a day or after a configuration change)."""
    rows = _rows(await (await conn.execute(_READ, _where(line, at))).fetchall())
    if needs_pacing({name: row.cap for name, row in rows.items()}, config, line):
        rows = await pace(conn, config, at, line)
    return rows


# ---- the request's reading ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VoyageBudget:
    """One reading of the three rows (§5.11.1: read once per request) and the stages it allows."""

    rows: Mapping[str, BudgetRow]
    config: BudgetConfig
    line_closed: bool = False

    def room(self, *, exempt_day: bool = False) -> int:
        """``min(cap - committed - reserved)``; ``voyage_day`` left out when ``exempt_day`` (an open backfill's
        document batches); 0 while the line is closed."""
        if self.line_closed:
            return 0
        return min(row.left for name, row in self.rows.items() if not (exempt_day and name == "voyage_day"))

    def allows(
        self, stage: Stage, *, estimated_cost: int = 0, backfill_open: bool = False, counted: bool = True
    ) -> bool:
        """§5.11.1's order. A closed line refuses every stage, a fully free document batch included. ``counted=False``
        asks the same question without counting a refusal: ``embed_stall`` asks it every 15 minutes before it enqueues,
        and no stage was refused (ADR-048)."""
        if self.line_closed:
            allowed = False
        elif stage is Stage.RERANK:
            allowed = self.room() >= self.config.embedding_reserve
        elif stage is Stage.QUERY_EMBEDDING:
            allowed = self.room() >= QUERY_EMBEDDING_FLOOR
        else:
            allowed = self.room(exempt_day=backfill_open) >= estimated_cost
        if counted and not allowed:
            METRICS.add(REFUSED_METRIC)
        return allowed


async def read_budget(
    conn: AsyncConn, config: BudgetConfig, at: datetime, *, line_closed: bool = False
) -> VoyageBudget:
    """The Voyage line's rows (``read_rows``) and the stages they allow."""
    return VoyageBudget(await read_rows(conn, config, at, VOYAGE), config, line_closed)


async def read_free_tokens(conn: AsyncConn) -> int:
    row = await (await conn.execute("SELECT value FROM instance_state WHERE key = %s", [FREE_TOKENS_KEY])).fetchone()
    return _free(row)


def _free(row: tuple[Any, ...] | None) -> int:
    """A missing key, or a value that is not a whole number, reads as 0, so a cost is never under-counted (§4.12)."""
    value = None if row is None else row[0]
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


# ---- settlement ---------------------------------------------------------------------------------------------


def new_call_id(clock: Clock) -> UUID:
    """A ``spend_calls.call_id`` minted before the write (so a retried write keeps its key): a UUIDv7 on ``clock``'s
    millisecond with 74 random bits."""
    return derived_uuid7(int(clock.now().timestamp() * 1000), "spend:" + secrets.token_hex(16))


@dataclass(frozen=True, slots=True)
class VoyageCall:
    """One Voyage call to record (§5.11.2). ``tokens`` is the reported ``usage.total_tokens``, or the estimate of a
    call that timed out after sending (``orphaned``). No text."""

    call_id: UUID
    feature: Stage
    model: str
    tokens: int
    at: datetime  # when the call was made: its budget periods
    orphaned: bool = False
    backfill: bool = False  # a document batch while a backfill is open: voyage_day is left out (§4.14)
    account_id: UUID | None = None
    key_id: UUID | None = None
    request_id: UUID | None = None
    document_ids: tuple[UUID, ...] = ()

    @property
    def budgets(self) -> tuple[str, ...]:
        if self.backfill and self.feature is Stage.DOCUMENT_EMBEDDING:
            return VOYAGE.month_rows
        return BUDGETS


_INSERT_CALL = """
INSERT INTO spend_calls (call_id, created_at, settled_at, provider, feature, state, reserved_micro_usd,
                         settled_micro_usd, budgets, model, account_id, key_id, request_id, input_tokens, document_ids)
VALUES (%(call)s, %(at)s, %(at)s, 'voyage', %(feature)s, %(state)s, 0, %(cost)s, %(budgets)s, %(model)s,
        %(account)s, %(key)s, %(request)s, %(tokens)s, %(docs)s)
ON CONFLICT (call_id) DO NOTHING RETURNING call_id
"""
_COMMIT = """
UPDATE spend_budgets SET committed_micro_usd = committed_micro_usd + %(cost)s
 WHERE (budget = 'voyage_day' AND period_start = %(day)s AND 'voyage_day' = ANY (%(budgets)s))
    OR (budget IN ('voyage_month', 'variable_month') AND period_start = %(month)s AND budget = ANY (%(budgets)s))
"""


async def settle(conn: AsyncConn, call: VoyageCall, config: BudgetConfig, prices: Prices) -> int | None:
    """Record ``call`` and commit its cost, once. Returns the cost in micro-USD, or None when ``call_id`` was already
    recorded (a retried write that had in fact committed)."""
    await ensure_rows(conn, config, call.at)
    day, month = periods(call.at)
    async with conn.transaction():
        await conn.execute(_LOCK, _where(VOYAGE, call.at))  # name order, before any other spend lock
        billable, free_after = call.tokens, None
        if call.feature is Stage.DOCUMENT_EMBEDDING:
            row = await (
                await conn.execute("SELECT value FROM instance_state WHERE key = %s FOR UPDATE", [FREE_TOKENS_KEY])
            ).fetchone()
            if row is not None:
                free = _free(row)
                billable = max(0, call.tokens - free)
                if free:  # a value that is not a whole number reads as 0 and is left as stored, never wiped
                    free_after = max(0, free - call.tokens)
        cost = prices.model(call.model).input_cost(billable)
        inserted = await (
            await conn.execute(
                _INSERT_CALL,
                {
                    "call": call.call_id,
                    "at": call.at,
                    "feature": call.feature.value,
                    "state": "orphaned" if call.orphaned else "settled",
                    "cost": cost,
                    "budgets": list(call.budgets),
                    "model": call.model,
                    "account": call.account_id,
                    "key": call.key_id,
                    "request": call.request_id,
                    "tokens": call.tokens,
                    "docs": list(call.document_ids),
                },
            )
        ).fetchone()
        if inserted is None:
            return None
        await conn.execute(_COMMIT, {"cost": cost, "day": day, "month": month, "budgets": list(call.budgets)})
        if free_after is not None:
            await conn.execute(
                "UPDATE instance_state SET value = %s, updated_at = now() WHERE key = %s",
                [Jsonb(free_after), FREE_TOKENS_KEY],
            )
    return cost


@dataclass
class SpendLedger:
    """The process's Voyage spend writer and its lost-write rule (§5.11.2).

    ``record`` writes a call's row; when the write fails the row is kept, an alert is logged and counted, and a retry
    runs every ``retry_interval`` seconds until every kept row is written, in order. While a row is kept the line is
    closed: ``closed`` is true and the budget reading of this process allows no stage."""

    config: BudgetConfig = field(default_factory=BudgetConfig.from_quotas)
    prices: Prices = field(default_factory=load_prices)
    retry_interval: float = RETRY_INTERVAL_S
    _pending: deque[VoyageCall] = field(default_factory=deque, repr=False)
    _retry: asyncio.Task[None] | None = field(default=None, repr=False)
    _flushing: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)  # one flush at a time, in order

    @property
    def closed(self) -> bool:
        return bool(self._pending)

    async def record(self, connect: Connect, calls: Sequence[VoyageCall]) -> bool:
        """Write ``calls`` after any kept rows; True when nothing is left kept."""
        self._pending.extend(calls)
        if await self.flush(connect):
            return True
        if self._retry is None or self._retry.done():
            self._retry = asyncio.get_running_loop().create_task(self._retry_loop(connect), name="voyage-spend-retry")
        return False

    async def flush(self, connect: Connect) -> bool:
        async with self._flushing:  # the request path and the retry task never settle or pop the same row
            return await self._flush(connect)

    async def _flush(self, connect: Connect) -> bool:
        while self._pending:
            call = self._pending[0]
            try:
                async with connect() as conn:
                    await settle(conn, call, self.config, self.prices)
            except (psycopg.Error, OSError) as exc:
                METRICS.add(LOST_WRITE_METRIC)
                log.error(
                    "ALERT voyage spend row %s (%s) not written: %s; the Voyage line is closed in this process",
                    call.call_id,
                    call.feature.value,
                    type(exc).__name__,
                )
                return False
            self._pending.popleft()
        return True

    async def _retry_loop(self, connect: Connect) -> None:
        while self._pending:
            await asyncio.sleep(self.retry_interval)
            if await self.flush(connect):
                log.warning("voyage spend rows written after a failure; the Voyage line is open again")

    async def aclose(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
            await asyncio.gather(self._retry, return_exceptions=True)
