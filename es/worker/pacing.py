"""The ``budget_pacing`` job (spec Part 03 §3.8.1: 00:00 UTC daily; Part 06 §6.10, Part 10 §10.4; REQ-C4-20, REQ-D2-03).

It creates the day's and, on the first, the month's rows for Claude and for Voyage, applies a changed month cap, and
clears a vendor block of an earlier month. A reader that finds a row missing or a cap changed before the job has run
does the same for its own line (``es.search.budget.pace``), so a late job delays nothing.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

import psycopg

from es.clock import SYSTEM_CLOCK
from es.llm.spend import clear_past_block
from es.search.budget import LLM, VOYAGE, BudgetConfig, pace

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = ["budget_pacing", "pace_all"]

log = logging.getLogger("es.worker")


async def pace_all(conn: psycopg.AsyncConnection[Any], config: BudgetConfig, at: datetime) -> None:
    for line in (LLM, VOYAGE):
        await pace(conn, config, at, line)
    if await clear_past_block(conn, at):
        log.warning("llm_vendor_block of an earlier month cleared")


async def budget_pacing(ctx: JobContext) -> None:
    """The handler. The rows are not the job's effects, so no fence is needed: each write is an idempotent insert or a
    cap that the configuration names."""
    async with ctx.pool.connection() as conn:
        await pace_all(conn, BudgetConfig.from_quotas(), SYSTEM_CLOCK.now())
