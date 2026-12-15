"""The state of the LLM features (spec Part 06 §6.10 "Feature state"; Part 01 §1.13.2; REQ-C4-21, REQ-B1-28; ADR-045 §6,
ADR-047).

A feature is ``suspended`` while a reservation of its standard worst case (§6.9) would be refused: the headroom of
``llm_day``, ``llm_month`` or ``variable_month`` is below it, or the vendor block is in force. Ask's worst case is the
larger, so Ask suspends before summaries. ``BudgetSuspension`` reads the rows a reservation reads, so the state ends by
itself when the period turns. EP-15 renders it (the console M4b.2 and MCP M4a too), ``refuse_if_suspended`` is §6.10's
step before an Ask stream opens, and ``call_claude`` asks it before it counts tokens.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

import psycopg

from es.clock import SYSTEM_CLOCK, Clock
from es.config.llm import ROUTES, LlmSettings, Route, load_llm
from es.config.prices import Prices, load_prices
from es.llm import spend
from es.llm.builder import route_input_cap
from es.llm.system_prompt import system_prompt
from es.search.budget import LLM, BudgetConfig, read_rows

__all__ = [
    "AlwaysAvailable",
    "BudgetSuspension",
    "Feature",
    "LlmSuspension",
    "Suspension",
    "refuse_if_suspended",
    "standard_worst_case",
]

type Feature = Route
type Connect = Callable[[], AbstractAsyncContextManager[psycopg.AsyncConnection[Any]]]


@dataclass(frozen=True)
class Suspension:
    """One feature's state: ``suspended`` with ``resumes_at``, the next reset of the budget that suspends it."""

    status: Literal["available", "suspended"]
    resumes_at: datetime | None = None


class LlmSuspension(Protocol):
    async def state(self, feature: Feature) -> Suspension: ...


class AlwaysAvailable:
    """No LLM feature is suspended: the default of an application built without a Claude client."""

    async def state(self, feature: Feature) -> Suspension:
        return Suspension("available")


def standard_worst_case(route: Route, settings: LlmSettings, prices: Prices) -> int:
    """§6.9's table, derived from configuration: the reservation of a request at its route's input cap."""
    prompt = system_prompt()
    return spend.reserve_amount(
        prices.claude(settings.model), system_tokens=prompt.tokens, input_tokens=route_input_cap(route, prompt),
        max_tokens=settings.routes[route].max_tokens,
    )  # fmt: skip


class BudgetSuspension:
    """§6.10's test on the current budget rows and the vendor block."""

    def __init__(
        self, connect: Connect, config: BudgetConfig | None = None, *, prices: Prices | None = None,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:  # fmt: skip
        self._connect = connect
        self._config = config or BudgetConfig.from_quotas()
        self._clock = clock
        settings, table = load_llm(), prices or load_prices()
        self._worst = {route: standard_worst_case(route, settings, table) for route in ROUTES}

    async def state(self, feature: Feature) -> Suspension:
        at = self._clock.now()
        async with self._connect() as conn:
            rows = await read_rows(conn, self._config, at, LLM)
            block = await spend.read_vendor_block(conn)
        short = {name for name, row in rows.items() if row.left < self._worst[feature]}
        if spend.block_in_force(block, at):
            short.add(spend.VENDOR_BLOCK_KEY)
        return Suspension("suspended", spend.resets_at(short, at)) if short else Suspension("available")


async def refuse_if_suspended(suspension: LlmSuspension, feature: Feature, clock: Clock = SYSTEM_CLOCK) -> None:
    """503 ``llm-budget-exhausted`` while ``feature`` is suspended, with the reset its state shows."""
    found = await suspension.state(feature)
    if found.resumes_at is not None:
        raise spend.exhausted_until(found.resumes_at, clock.now())
