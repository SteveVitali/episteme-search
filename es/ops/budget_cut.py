"""The cut of ``variable_month`` while the GCP control file reads 1.0 or more (Part 10 §10.5 "The cut", Q-66; Part 09
§9.2 "Effects on the VM"; REQ-F3-06; I-13).

    cut = cap - other_fixed - capper_stop_ratio x gcp_budget            ([budgets] values, USD)
    variable_month.cap = least(cap, greatest(cut, committed + reserved))  (the row's own cap and amounts)

in the ledger's micro-USD, every term from ``[budgets]`` of ``config/quotas.toml`` ($22.93 at a $64 budget). It
applies to the current UTC month's row only, and only while the file is that month's and reads 1.0 or more. It never
raises a cap and never goes below what the row has committed or reserved, so nothing already spent or reserved is
clawed back. It is idempotent: a second run over the same row changes nothing; a run after reservations settle lowers
the cap again toward the cut, never below what is then held. Configuration never raises it again that month
(``es.search.budget.configured_cap``), and the next month's row starts at the configured cap. A refusal on the row
acts as a refusal on the month row (§10.5): every spend writer already reads it.

The worker half of the ops check calls ``apply_cut`` with the file's reading on every run (M4c.3b's GCP-ratio row). It
locks the one row, so it waits on, and never deadlocks with, a reservation or settlement that holds it (§3.9.2's
name order: those take ``variable_month`` last or first and hold nothing the cut waits for).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

import psycopg

from es.clock import Clock
from es.config.quotas import Quotas, load_quotas
from es.ops.control_file import ControlReading
from es.search.budget import BudgetConfig, ensure_rows, periods

__all__ = ["CutResult", "apply_cut", "cut_micro_usd"]

log = logging.getLogger("es.ops")

_LOCK = """
SELECT cap_micro_usd, committed_micro_usd, reserved_micro_usd FROM spend_budgets
 WHERE budget = 'variable_month' AND period_start = %s FOR UPDATE
"""
_SET = "UPDATE spend_budgets SET cap_micro_usd = %s WHERE budget = 'variable_month' AND period_start = %s"


def _usd(value: int | float) -> Fraction:
    return Fraction(Decimal(str(value)))


def cut_micro_usd(quotas: Quotas | None = None) -> int:
    """``cap - other_fixed - capper_stop_ratio x gcp_budget`` of ``[budgets]``, in micro-USD."""
    b = (quotas or load_quotas()).budgets
    exact = (_usd(b["cap"]) - _usd(b["other_fixed"]) - _usd(b["capper_stop_ratio"]) * _usd(b["gcp_budget"])) * 10**6
    if exact.denominator != 1:
        raise ValueError("the cut is not a whole number of micro-dollars")
    return int(exact)


@dataclass(frozen=True, slots=True)
class CutResult:
    """``applies``: the reading called for the cut. ``before`` and ``after``: the row's cap, micro-USD, when it did."""

    applies: bool
    before: int | None = None
    after: int | None = None

    @property
    def changed(self) -> bool:
        return self.before != self.after


async def apply_cut(
    conn: psycopg.AsyncConnection[Any], reading: ControlReading | None, clock: Clock, quotas: Quotas | None = None
) -> CutResult:
    """Cut the current month's ``variable_month`` when ``reading`` is in force; otherwise change nothing."""
    now = clock.now()
    if reading is None or not reading.over_budget(now):
        return CutResult(applies=False)
    quotas = quotas or load_quotas()
    await ensure_rows(conn, BudgetConfig.from_quotas(quotas), now)  # the month's rows, if no reader has made them yet
    cut = cut_micro_usd(quotas)
    _, month = periods(now)
    async with conn.transaction():
        row = await (await conn.execute(_LOCK, [month])).fetchone()
        assert row is not None  # noqa: S101 -- ensure_rows inserted it, and no writer deletes a budget row
        cap, committed, reserved = (int(v) for v in row)
        target = min(cap, max(cut, committed + reserved))
        if target != cap:
            await conn.execute(_SET, [target, month])
    if target != cap:
        log.warning(
            "variable_month of %s cut from %d to %d micro-USD (GCP ratio %.4f)", month, cap, target, reading.ratio
        )
    return CutResult(applies=True, before=cap, after=target)
