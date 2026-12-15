"""The quota steps of a generation, in the order of spec Part 06 §6.10 (REQ-C4-19, REQ-B1-28; ADR-047).

EP-05 and EP-06 choose their quotas inside their handlers (Part 08 §8.6). An Ask calls ``admit_ask`` once it holds its
``ask_concurrent`` lease (M3.6) and before its stream opens: one ``search_daily`` unit, the ``ask_daily`` precheck, then
the feature state. Whatever refuses there is non-2xx, so step 13 gives back what an earlier step took. The returned unit
is not taken yet: ``call_claude`` takes it after retrieval and the abstain test, just before the reservation, and gives
it back when the reservation fails (``BudgetContext.unit``). Quotas are the account's, whichever key asks, with
limits by ``accounts.plan``. A summary's order is §6.8's, where the unit comes before the cache row's claim:
``generation_unit`` with ``summary_daily``.
"""

from __future__ import annotations

from es.api.registry import Quota
from es.clock import SYSTEM_CLOCK, Clock
from es.llm.suspension import LlmSuspension, refuse_if_suspended
from es.shell.admission import AdmissionContext
from es.shell.metering import METERING, AccountUnit, QuotaMeter

__all__ = ["admit_ask", "generation_unit"]


def generation_unit(ctx: AdmissionContext, quota: Quota) -> AccountUnit:
    """One unit of ``quota`` for this request, not taken yet."""
    metering = ctx.extras.get(METERING)
    if not isinstance(metering, QuotaMeter):
        raise RuntimeError("a generation needs an application built with metering")
    return AccountUnit(metering, ctx, quota)


async def admit_ask(ctx: AdmissionContext, suspension: LlmSuspension, clock: Clock = SYSTEM_CLOCK) -> AccountUnit:
    """§6.10's checks before an Ask stream opens; returns the turn's ``ask_daily`` unit for ``call_claude``."""
    unit = generation_unit(ctx, Quota.ASK_DAILY)
    await unit.metering.charge(ctx, Quota.SEARCH_DAILY)
    await unit.metering.precheck(ctx, Quota.ASK_DAILY)
    await refuse_if_suspended(suspension, "ask", clock)
    return unit
