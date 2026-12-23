"""Daily quotas, refunds, settlement and the usage ledger: admission steps 11 and 13 (spec Part 08 §8.6; Part 03
§3.9.1; Part 01 §1.13.1, §1.13.4; REQ-A3-15, REQ-B1-34, REQ-B1-37, REQ-C1-16, REQ-C6-19 to REQ-C6-21, REQ-D2-04;
I-9, I-10, I-12; ADR-044).

**Step 11** (``QuotaMeter.daily_quota``) charges the daily quota of the entry's metering variant: the one variant, or
the one ``EndpointEntry.variant_of`` names from the parsed request (EP-01 and EP-04: a first page or a later one). An
entry that chooses its quota inside its handler (EP-05, EP-06: §8.6) names none, and its handler calls
``QuotaMeter.charge`` in the order Part 06 states. Limits come from ``config/quotas.toml`` by ``accounts.plan``. A
charge is §3.9.1's guarded upsert in autocommit; the request's first charge runs it inside one statement that also reads
the database clock, so ``called_at`` and ``window_start`` (00:00Z of that UTC day) come from one reading, kept for the
request (O1). A limit of 0 is refused before the insert. A refusal is 429 ``quota-exceeded`` with ``retry_after``,
``quota`` and ``quota_reset`` (§1.7). Every key of an account charges the account's one counter.

**Step 13** (``QuotaMeter.settle``) runs once per request, after the handler (before a JSON body is sent) or after any
refusal past step 2, and selects an ``Outcome``: ``keep`` (a 2xx: one ``usage_events`` row), ``refund`` (any non-2xx:
every daily unit given back on the day it was charged, no row), and the outcomes a later ticket selects on the
request's ``MeterState``: ``paid_conflict`` (EP-05's 409 after its own paid call: the ``summary_daily`` unit stays and
a row with status 409 and that quota is written), ``unmetered`` and ``replay`` (an ``unmetered`` row, 0 units, no
quota). ``defer_to_stream_close`` defers settlement to an SSE stream's close (§8.6: a disconnect still
settles; a stream ending in ``error`` settles as that problem's status, so it refunds). The row is §8.6's one
statement, with the key's throttled ``last_used_at``. EP-16 and EP-17 skip the step (the chain does). A failure is
logged as ``usage-write-failed`` with its alert and never fails the response.

**``rerank_daily``** is soft: ``RerankAllowance`` takes a unit just before the rerank call and gives it back only when
the call left no settled ``spend_calls`` row (Part 05 §5.11.1); the non-2xx refund never touches it, so the counter
and the rebuild agree.

**One unit inside a handler** (``AccountUnit``, REQ-A3-14): a route that calls Claude takes its unit before the spend
reservation and gives it back when the reservation is refused. ``refund`` drops the charge from the request, so step 13
neither refunds it again nor names it in the usage event. Ask's order of checks is ``es.shell.generation``'s.

**The rebuild** (``rebuild``) is §3.9.1's query; ``quota_check`` (03:30 UTC) compares the closed day's counters with it
and alerts on any negative drift or a total positive drift above ``config/metering.toml``'s bound, rewriting nothing;
``rebuild_today`` is the restore gate's (Part 03 §3.11). The ledger and the counters hold no query text and no IP.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID

import psycopg

from es.api.problems import ProblemError
from es.api.registry import METERING_VARIANT, EndpointClass, EndpointEntry, Metering, Quota
from es.api.versioning import current_version
from es.config.metering import MeteringSettings, load_metering
from es.config.quotas import Quotas, Values, load_quotas
from es.shell.admission import DEFER_SETTLEMENT, SETTLED, STARTED, AdmissionContext, usage_write_failed
from es.shell.auth import outcome as auth_outcome
from es.shell.request_log import units_of

if TYPE_CHECKING:
    from es.search.rerank import SkipReason
    from es.worker.worker import JobContext

__all__ = [
    "CHARGE_SQL",
    "DRIFT_EVENT",
    "METER",
    "METERING",
    "REBUILD_SQL",
    "REFUND_SQL",
    "SETTLE_SQL",
    "AccountUnit",
    "Charge",
    "Drift",
    "DriftReport",
    "MeterState",
    "Outcome",
    "QuotaMeter",
    "RerankAllowance",
    "check_day",
    "meter_state",
    "quota_check",
    "rebuild",
    "rebuild_today",
    "rerank_allowance",
    "variant_for",
]

log = logging.getLogger("es.api")
worker_log = logging.getLogger("es.worker")

METER = "meter"  # the ctx.extras key of the request's MeterState
METERING = "metering"  # the ctx.extras key of the application's QuotaMeter (handlers and the rerank allowance read it)
RERANK_DAILY = "rerank_daily"
DRIFT_EVENT = "quota_drift"

type AsyncConn = psycopg.AsyncConnection[Any]
type Connect = Callable[[], AbstractAsyncContextManager[AsyncConn]]

# §3.9.1's guarded upsert, verbatim but for the placeholders' spelling; no row back: refused.
CHARGE_SQL = """INSERT INTO quota_counters (account_id, quota, window_start, used)
VALUES (%(account)s, %(quota)s, %(day)s, 1)
ON CONFLICT (account_id, quota, window_start) DO UPDATE SET used = quota_counters.used + 1
WHERE quota_counters.used < %(limit)s RETURNING used"""
# The request's first charge: the same upsert, with the one database-clock reading that chooses window_start (O1).
CHARGE_WITH_CLOCK_SQL = """WITH c AS (SELECT now() AS called_at, date_trunc('day', now(), 'UTC') AS day),
u AS (INSERT INTO quota_counters (account_id, quota, window_start, used)
      SELECT %(account)s, %(quota)s, c.day, 1 FROM c
      ON CONFLICT (account_id, quota, window_start) DO UPDATE SET used = quota_counters.used + 1
      WHERE quota_counters.used < %(limit)s RETURNING used)
SELECT c.called_at, c.day, (SELECT used FROM u) FROM c"""
USED_SQL = """SELECT used FROM quota_counters
WHERE account_id = %(account)s AND quota = %(quota)s AND window_start = %(day)s"""
CLOCK_SQL = "SELECT now(), date_trunc('day', now(), 'UTC')"
# §3.9.1's refund, verbatim but for the placeholders' spelling: it names the window_start that was charged.
REFUND_SQL = """UPDATE quota_counters SET used = used - 1
WHERE account_id = %(account)s AND quota = %(quota)s AND window_start = %(day)s AND used > 0"""
# §8.6's settlement, one statement and one round trip. called_at is the reading that chose window_start; a request
# that charged nothing (an unmetered call) takes the statement's own now().
SETTLE_SQL = """WITH u AS (
  INSERT INTO usage_events (called_at, call_id, account_id, key_id, units, latency_ms, api_version, endpoint_class,
                            endpoint_id, status, surface, quota)
  VALUES (coalesce(%(called_at)s::timestamptz, now()), %(call_id)s, %(account)s, %(key)s, %(units)s, %(latency)s,
          %(version)s, %(class)s, %(endpoint)s, %(status)s, %(surface)s, %(quota)s) RETURNING key_id)
UPDATE api_keys SET last_used_at = now()
WHERE key_id = (SELECT key_id FROM u)
  AND (last_used_at IS NULL OR last_used_at < now() - interval '60 seconds')"""
# §3.9.1's rebuild of one day, verbatim but for the placeholder; it joins accounts, so a deleted account is no drift.
REBUILD_SQL = """SELECT u.account_id, u.quota, count(*) AS used FROM (
  SELECT account_id, quota FROM usage_events
   WHERE called_at >= %(day)s AND called_at < %(day)s + interval '1 day' AND quota IS NOT NULL
  UNION ALL
  SELECT account_id, 'search_daily'::quota_class FROM usage_events
   WHERE called_at >= %(day)s AND called_at < %(day)s + interval '1 day' AND quota = 'ask_daily'
  UNION ALL
  SELECT account_id, 'rerank_daily'::quota_class FROM spend_calls
   WHERE created_at >= %(day)s AND created_at < %(day)s + interval '1 day'
     AND feature = 'rerank' AND state = 'settled' AND account_id IS NOT NULL
) u JOIN accounts USING (account_id) GROUP BY u.account_id, u.quota"""


class Outcome(StrEnum):
    """The settlement-outcome vocabulary (§8.6's case table). M3.2, M3.5, M3.6 and M3.7 select from it; none
    re-implements a refund or an event."""

    KEEP = "keep"  # a served 2xx: keep the units, write the event (the default for a 2xx)
    REFUND = "refund"  # a non-2xx: give back every daily unit, write no event (the default otherwise)
    PAID_CONFLICT = "paid_conflict"  # EP-05's 409 after its own paid call: keep summary_daily, event status 409
    UNMETERED = "unmetered"  # an unmetered authenticated call (EP-15): class unmetered, 0 units, no quota
    REPLAY = "replay"  # an idempotent replay: an unmetered event under the endpoint's own id, no daily charge


@dataclass(frozen=True)
class Charge:
    quota: str
    window_start: datetime


@dataclass
class MeterState:
    """One request's metering: who is charged, the one clock reading, the units taken and the outcome selected."""

    account_id: UUID
    key_id: UUID
    plan: Values
    called_at: datetime | None = None  # the database-clock reading of the request's first charge
    window_start: datetime | None = None  # 00:00Z of that reading's UTC day
    charges: list[Charge] = field(default_factory=list)  # daily units taken, in order (rerank_daily is apart)
    rerank: Charge | None = None
    outcome: Outcome | None = None
    surface: str = "rest"
    # §8.7: each daily quota's ``used`` after the request's admission (its limit on a refusal: 0 left), in charge
    # order, and whether ``rerank_daily`` bit; ``Episteme-Quota`` reads them (``es.shell.quota_header``).
    used: dict[str, int] = field(default_factory=dict)
    rerank_bit: bool = False

    def select(self, outcome: Outcome) -> None:
        """A later ticket's choice of §8.6's rows (paid 409, unmetered, replay); settlement applies it."""
        self.outcome = outcome


def variant_for(entry: EndpointEntry, parsed: Any) -> Metering | None:
    """The metering variant step 11 charges: the entry's one variant, or the one ``variant_of`` names from the parsed
    request. None: the handler chooses its quota (EP-05, EP-06; §8.6)."""
    if len(entry.metering) == 1:
        return entry.metering[0]
    if entry.variant_of is None:
        return None
    name = entry.variant_of(parsed)
    found = next((m for m in entry.metering if m.variant == name), None)
    if found is None:
        raise RuntimeError(f"{entry.ep_id}: variant_of named {name!r}, which is not one of its metering variants")
    return found


def _served_variant(entry: EndpointEntry, ctx: AdmissionContext) -> Metering:
    """The variant that served the request: the handler's (``METERING_VARIANT``), else the entry's only one."""
    name = ctx.extras.get(METERING_VARIANT)
    if name is None and len(entry.metering) == 1:
        return entry.metering[0]
    found = next((m for m in entry.metering if m.variant == name), None)
    if found is None:
        raise RuntimeError(f"{entry.ep_id} served no named metering variant")
    return found


def meter_state(ctx: AdmissionContext) -> MeterState | None:
    """The request's metering state, None before step 5 has resolved a key (a refusal at step 2, 3, 4 or 5)."""
    found = ctx.extras.get(METER)
    if isinstance(found, MeterState):
        return found
    metering = ctx.extras.get(METERING)
    key = auth_outcome(ctx).key
    if not isinstance(metering, QuotaMeter) or key is None:
        return None
    state = ctx.extras[METER] = MeterState(key.account_id, key.key_id, metering.quotas.plan(key.plan))
    return state


def _refused(quota: str, state: MeterState) -> ProblemError:
    if state.called_at is None or state.window_start is None:
        raise RuntimeError("a quota refusal without the request's clock reading")
    reset = state.window_start + timedelta(days=1)
    retry_after = max(1, math.ceil((reset - state.called_at).total_seconds()))
    return ProblemError(
        "quota-exceeded", f"The daily {quota} quota for this account is used up.",
        retry_after=retry_after, extensions={"quota": quota, "quota_reset": reset},
    )  # fmt: skip


def _call_id(request_id: str) -> UUID:
    """``call_id`` = ``Episteme-Request-Id`` (§8.6): its 32 hex characters as a uuid, the ledger's dedup id."""
    return UUID(hex=request_id)


class QuotaMeter:
    """Steps 11 and 13 on ``connect`` (the API's pool: ``pool.connection``; autocommit connections, as step 9's)."""

    def __init__(self, connect: Connect, quotas: Quotas | None = None) -> None:
        self.connect = connect
        self.quotas = quotas or load_quotas()

    async def _upsert(self, state: MeterState, quota: str, limit: int) -> int | None:
        """One guarded upsert in autocommit; the request's first reads the clock in the same statement."""
        async with self.connect() as conn:
            if not conn.autocommit:  # §3.9.1: each statement autocommits; no transaction spans steps 9 to 13
                raise RuntimeError("a quota charge needs an autocommit connection")
            if state.window_start is None:
                params = {"account": state.account_id, "quota": quota, "limit": limit}
                row = await (await conn.execute(CHARGE_WITH_CLOCK_SQL, params)).fetchone()
                if row is None:
                    raise RuntimeError("the clock reading returned no row")
                state.called_at, state.window_start = row[0], row[1]
                return None if row[2] is None else int(row[2])
            params = {"account": state.account_id, "quota": quota, "day": state.window_start, "limit": limit}
            found = await (await conn.execute(CHARGE_SQL, params)).fetchone()
            return None if found is None else int(found[0])

    async def _read_clock(self, state: MeterState) -> None:
        if state.window_start is not None:
            return
        async with self.connect() as conn:
            row = await (await conn.execute(CLOCK_SQL)).fetchone()
        if row is None:
            raise RuntimeError("the clock reading returned no row")
        state.called_at, state.window_start = row[0], row[1]

    async def charge(self, ctx: AdmissionContext, quota: Quota | str) -> None:
        """Take one unit of a daily quota for the request, or refuse with 429 ``quota-exceeded``. Step 11 calls it;
        so do the handlers that choose their quota inside step 12 (EP-05, EP-06), with the same refund."""
        name = Quota(quota).value
        state = meter_state(ctx)
        if state is None:
            raise RuntimeError("a quota charge before step 5 resolved the key")
        limit = state.plan.integer(name)
        if limit <= 0:  # §3.9.1: a limit of 0 is refused before the insert
            await self._read_clock(state)
            state.used[name] = max(0, limit)
            raise _refused(name, state)
        used = await self._upsert(state, name, limit)
        state.used[name] = limit if used is None else used
        if used is None:
            raise _refused(name, state)
        assert state.window_start is not None  # noqa: S101 -- set by the upsert's clock reading
        state.charges.append(Charge(name, state.window_start))

    async def precheck(self, ctx: AdmissionContext, quota: Quota | str) -> None:
        """Part 06 §6.10's precheck, ``used < limit``: refuse as ``charge`` would, and take nothing. The quota counts as
        touched, so ``Episteme-Quota`` names it with the units left (§8.7)."""
        name = Quota(quota).value
        state = meter_state(ctx)
        if state is None:
            raise RuntimeError("a quota precheck before step 5 resolved the key")
        await self._read_clock(state)
        async with self.connect() as conn:
            params = {"account": state.account_id, "quota": name, "day": state.window_start}
            row = await (await conn.execute(USED_SQL, params)).fetchone()
        used, limit = 0 if row is None else int(row[0]), max(0, state.plan.integer(name))
        state.used[name] = min(used, limit)
        if used >= limit:
            raise _refused(name, state)

    async def daily_quota(self, ctx: AdmissionContext) -> None:
        """Step 11: the variant's daily quota (an unmetered variant charges nothing)."""
        if ctx.entry is None:
            raise RuntimeError("step 11 ran before routing")
        variant = variant_for(ctx.entry, ctx.parsed)
        if variant is None:
            return
        ctx.extras[METERING_VARIANT] = variant.variant
        if variant.quota is not None:
            await self.charge(ctx, variant.quota)

    async def _refund(self, state: MeterState, charge: Charge) -> bool:
        try:
            async with self.connect() as conn:
                params = {"account": state.account_id, "quota": charge.quota, "day": charge.window_start}
                await conn.execute(REFUND_SQL, params)
        except Exception as exc:  # §8.6: settlement never fails the response
            usage_write_failed(exc)
            return False
        return True

    async def settle(self, ctx: AdmissionContext) -> None:
        """Step 13: §8.6's case table for the request's outcome. Never raises for a write failure (it is logged)."""
        state = meter_state(ctx)
        if state is None or ctx.entry is None:  # refused before a key was resolved: nothing was charged
            return
        status = int(ctx.extras["status"])
        chosen = _outcome(state.outcome, status)
        if state.outcome is Outcome.REFUND and chosen is Outcome.KEEP:  # §8.6: a 2xx is served, so it counts
            log.warning("metering: %s selected refund on a %d; kept (refuse non-2xx)", ctx.entry.ep_id, status)
        kept = [c for c in state.charges if _keeps(chosen, c)]
        for charge in state.charges:
            if charge not in kept:
                await self._refund(state, charge)
        if chosen is Outcome.REFUND:
            return
        try:
            await self._write_event(ctx, state, chosen, status, kept)
        except Exception as exc:
            usage_write_failed(exc)

    async def _write_event(
        self, ctx: AdmissionContext, state: MeterState, chosen: Outcome, status: int, kept: list[Charge]
    ) -> None:
        entry = ctx.entry
        assert entry is not None  # noqa: S101 -- settle checked it
        if chosen in (Outcome.UNMETERED, Outcome.REPLAY):
            endpoint_class, units, quota = EndpointClass.UNMETERED.value, 0, None
        else:
            variant = _served_variant(entry, ctx)
            endpoint_class, units = variant.endpoint_class.value, variant.units
            # §8.6: quota holds one class, the served variant's (an Ask that called Claude: ask_daily; one that did
            # not: search_daily), provided the request kept that charge.
            served = variant.quota.value if variant.quota is not None else None
            quota = served if any(c.quota == served for c in kept) else (kept[-1].quota if kept else None)
        version = ctx.api_version or current_version(ctx.extras["versions"])
        started = ctx.extras.get(STARTED)
        latency = 0 if started is None else max(0, round((time.monotonic() - started) * 1000))
        params = {
            "called_at": state.called_at, "call_id": _call_id(ctx.request_id), "account": state.account_id,
            "key": state.key_id, "units": units, "latency": latency, "version": date.fromisoformat(version.version),
            "class": endpoint_class, "endpoint": entry.endpoint_id, "status": status, "surface": state.surface,
            "quota": quota,
        }  # fmt: skip
        async with self.connect() as conn:
            await conn.execute(SETTLE_SQL, params)
        units_of(ctx).value += units  # the request line's `units` (Part 09 §9.11; es.shell.request_log)

    def allowance(self, ctx: AdmissionContext) -> RerankAllowance | None:
        state = meter_state(ctx)
        return None if state is None else RerankAllowance(self, state)


def _outcome(selected: Outcome | None, status: int) -> Outcome:
    """§8.6: a non-2xx refunds and writes no event; its one exception is the paid 409. A 2xx keeps unless a later ticket
    selected otherwise."""
    if not 200 <= status < 300:
        return Outcome.PAID_CONFLICT if selected is Outcome.PAID_CONFLICT and status == 409 else Outcome.REFUND
    if selected in (None, Outcome.PAID_CONFLICT, Outcome.REFUND):
        return Outcome.KEEP
    return selected


def _keeps(chosen: Outcome, charge: Charge) -> bool:
    if chosen is Outcome.KEEP:
        return True
    return chosen is Outcome.PAID_CONFLICT and charge.quota == Quota.SUMMARY_DAILY.value


@dataclass
class AccountUnit:
    """One unit of ``quota`` for this request (``es.llm.client.AccountUnit``'s shape). ``take`` refuses with 429
    ``quota-exceeded`` as step 11 does; while the unit is held, another ``take`` takes no second one (a summary's route
    takes it before ``call_claude`` does, §6.8)."""

    metering: QuotaMeter
    ctx: AdmissionContext
    quota: Quota | str
    taken: Charge | None = None

    async def take(self) -> None:
        if self.taken is not None:
            return
        state = meter_state(self.ctx)
        await self.metering.charge(self.ctx, self.quota)
        assert state is not None  # noqa: S101 -- charge raised otherwise
        self.taken = state.charges[-1]

    async def refund(self) -> None:
        """Give the unit back, once. The charge leaves the request before the write, so a step 13 that runs meanwhile
        does not refund it too; it returns when the write fails, and step 13 tries again. After step 13 the charge is
        settled, and this does nothing."""
        state, charge, self.taken = meter_state(self.ctx), self.taken, None
        if state is not None and charge is not None and not self.ctx.extras.get(SETTLED):
            state.charges.remove(charge)
            if not await self.metering._refund(state, charge):
                state.charges.append(charge)


@dataclass
class RerankAllowance:
    """The request's ``rerank_daily`` (Part 05 §5.11.1): ``take`` just before the call, ``give_back`` when the call left
    no settled row. Soft: beyond the allowance the page is served in fused order (reason ``quota``), never a 429."""

    metering: QuotaMeter
    state: MeterState

    async def take(self) -> SkipReason | None:
        """None: the unit is taken, call. ``quota``: the allowance is used up. ``unavailable``: the counter could not
        be read (the rerank is skipped, never the search)."""
        limit = self.state.plan.integer(RERANK_DAILY)
        if limit <= 0:
            self.state.rerank_bit = True
            return "quota"
        try:
            used = await self.metering._upsert(self.state, RERANK_DAILY, limit)
        except psycopg.Error as exc:
            log.warning("rerank_daily not read (%s): rerank skipped", type(exc).__name__)
            return "unavailable"
        if used is None:
            self.state.rerank_bit = True  # it bit: Episteme-Quota names it (§1.13.3, S-14)
            return "quota"
        assert self.state.window_start is not None  # noqa: S101 -- set by the upsert
        self.state.rerank = Charge(RERANK_DAILY, self.state.window_start)
        return None

    async def give_back(self) -> None:
        if self.state.rerank is not None and await self.metering._refund(self.state, self.state.rerank):
            self.state.rerank = None


def rerank_allowance(ctx: AdmissionContext) -> RerankAllowance | None:
    """The request's allowance, or None in an application built without metering (no unit is taken)."""
    metering = ctx.extras.get(METERING)
    return metering.allowance(ctx) if isinstance(metering, QuotaMeter) else None


def defer_to_stream_close(ctx: AdmissionContext) -> None:
    """An SSE handler's choice (§8.6 "settle at stream close"): the route does not settle after the handler; the stream
    awaits ``ctx.extras[SETTLE_AT_CLOSE](status)`` when it closes, a disconnect included, and a stream ending in an
    ``error`` event passes that problem's status, so the units are refunded (O1)."""
    ctx.extras[DEFER_SETTLEMENT] = True


# ---- the rebuild, the nightly check and the restore gate's rebuild ----------------------------------------------


async def rebuild(conn: AsyncConn, day: datetime) -> dict[tuple[UUID, str], int]:
    """§3.9.1's rebuild of the UTC day starting at ``day``: (account, quota) → units."""
    rows = await (await conn.execute(REBUILD_SQL, {"day": day})).fetchall()
    return {(r[0], str(r[1])): int(r[2]) for r in rows}


_PUT_COUNTER = """INSERT INTO quota_counters (account_id, quota, window_start, used)
VALUES (%(account)s, %(quota)s, %(day)s, %(used)s)"""
_DAY_COUNTERS = """SELECT q.account_id, q.quota, q.used FROM quota_counters q JOIN accounts USING (account_id)
WHERE q.window_start = %(day)s"""


async def rebuild_today(conn: AsyncConn) -> int:
    """The restore gate's step (Part 03 §3.11 row 5): today's counters (the UTC day of the database clock) replaced by
    the rebuild, in the caller's transaction; returns the rows written. Only the gate calls it, before the services
    start, so no admission races it."""
    row = await (await conn.execute("SELECT date_trunc('day', now(), 'UTC')")).fetchone()
    assert row is not None  # noqa: S101 -- a SELECT without FROM returns its row
    day = row[0]
    rebuilt = await rebuild(conn, day)
    await conn.execute("DELETE FROM quota_counters WHERE window_start = %(day)s", {"day": day})
    async with conn.cursor() as cur:
        await cur.executemany(
            _PUT_COUNTER, [{"account": a, "quota": q, "day": day, "used": n} for (a, q), n in rebuilt.items()]
        )
    return len(rebuilt)


@dataclass(frozen=True)
class Drift:
    account_id: UUID
    quota: str
    counter: int
    rebuilt: int

    @property
    def drift(self) -> int:
        return self.counter - self.rebuilt


@dataclass(frozen=True)
class DriftReport:
    day: datetime
    rows: tuple[Drift, ...]
    bound: int

    @property
    def negative(self) -> tuple[Drift, ...]:
        return tuple(r for r in self.rows if r.drift < 0)

    @property
    def positive_total(self) -> int:
        return sum(r.drift for r in self.rows if r.drift > 0)

    @property
    def alert(self) -> bool:
        """§8.6: any negative drift, or a day's total positive drift above the bound."""
        return bool(self.negative) or self.positive_total > self.bound


async def check_day(
    conn: AsyncConn, day: datetime | None = None, settings: MeteringSettings | None = None
) -> DriftReport:
    """§8.6's nightly check of ``day`` (default: the closed day, by the database clock): the day's counters in a full
    outer join with ``rebuild`` on account and quota. It reads; it never rewrites a counter."""
    if day is None:
        row = await (await conn.execute("SELECT date_trunc('day', now(), 'UTC') - interval '1 day'")).fetchone()
        assert row is not None  # noqa: S101 -- a SELECT without FROM returns its row
        day = row[0]
    rebuilt = await rebuild(conn, day)
    rows = await (await conn.execute(_DAY_COUNTERS, {"day": day})).fetchall()
    counters = {(r[0], str(r[1])): int(r[2]) for r in rows}
    drift = [
        Drift(account, quota, counters.get((account, quota), 0), rebuilt.get((account, quota), 0))
        for account, quota in sorted(counters.keys() | rebuilt.keys())
    ]
    bound = (settings or load_metering()).positive_drift_alert
    return DriftReport(day, tuple(d for d in drift if d.drift != 0), bound)


async def quota_check(job: JobContext) -> None:
    """``quota_check`` (03:30 UTC, Part 03 §3.8.1): the closed day's report, logged, with ``ALERT quota_drift`` beyond
    §8.6's bounds. The job succeeds either way: the check reports, it does not repair."""
    async with job.step() as step:
        report = await check_day(step.conn)
        await step.finish()
    worker_log.info(
        "quota_check %s: %d rows drift, %d negative, positive total %d",
        report.day.date().isoformat(), len(report.rows), len(report.negative), report.positive_total,
    )  # fmt: skip
    if report.alert:
        worker_log.error(
            "ALERT %s: %s: %d negative rows, positive drift %d (bound %d)",
            DRIFT_EVENT, report.day.date().isoformat(), len(report.negative), report.positive_total, report.bound,
        )  # fmt: skip
