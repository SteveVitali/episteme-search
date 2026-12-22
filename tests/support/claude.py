"""What the Claude tests share (M3.3): the client on FakeClaude over a test database, seeded budgets, synthetic
documents.

``seed_budgets`` writes the caps a test needs and ``budget_config`` is the configuration that names the same month caps:
a stored month cap that differs from its configuration is a cap change, applied at once (M3.4). Synthetic text only
(I-6)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from es.config.llm import load_llm
from es.llm.builder import ClaudeRequest, DocumentBlock, FittedRequest, build, fit
from es.llm.client import BudgetContext, Claude
from es.search.budget import BudgetConfig
from tests.db.jobs import connect
from tests.fakes.claude import FakeClaude
from tests.support.search import DsnConnections, as_api

__all__ = [
    "SETTINGS",
    "ask",
    "away_from_midnight",
    "block",
    "budget_config",
    "budget_rows",
    "context",
    "fitted",
    "open_claude",
    "seed_budgets",
    "send",
    "spend_rows",
    "summary_request",
]

SETTINGS = load_llm()
PLENTY = 100_000_000


def block(n: int, body: str = "The harbor ferry resumes on Monday.", **changes: Any) -> DocumentBlock:
    made = DocumentBlock(
        UUID(int=n), "allow", "Example Gazette", date(2026, 2, n % 28 + 1), f"Headline {n}", None, body
    )
    return replace(made, **changes)


def summary_request(n: int = 1, *, prompt_version: int = 1) -> ClaudeRequest:
    """At prompt version 1 by default: §6.9's check values (N = 4,029, the reservation 47,045) are stated at its S."""
    return build("summary", SETTINGS, [block(n)], prompt_version=prompt_version)


def fitted(request: ClaudeRequest | None = None, input_tokens: int = 4_029) -> FittedRequest:
    """A request as ``fit`` returns it, with its N given."""
    return FittedRequest(request or summary_request(), input_tokens)


def context(**changes: Any) -> BudgetContext:
    return replace(BudgetContext(UUID(int=901), UUID(int=902), UUID(int=903), 30.0, UUID(int=904)), **changes)


def budget_config(caps: Mapping[str, int] | None = None) -> BudgetConfig:
    """The shipped budgets with the month caps that ``seed_budgets(caps)`` stores."""
    months = {"llm_month": PLENTY, "variable_month": PLENTY, **(caps or {})}
    return replace(BudgetConfig.from_quotas(), llm_month=months["llm_month"], variable_month=months["variable_month"])


def open_claude(dsn: str, fake: FakeClaude, caps: Mapping[str, int] | None = None) -> Claude:
    """The product's ``Claude`` on ``fake``, its spend written as ``es_api``, on the budgets ``seed_budgets(caps)``
    stores."""
    return Claude(DsnConnections(as_api(dsn)).connection, fake.sdk, budgets=budget_config(caps))


async def send(claude: Claude, request: FittedRequest | None = None, **changes: Any) -> list[Any]:
    """One whole call: opened, read to its end, settled; returns its events."""
    chosen = request or fitted()
    stream = await claude.call_claude(
        route=chosen.request.route, prompt_rights=chosen.prompt_rights, request=chosen, budget_ctx=context(**changes)
    )
    async with stream:
        return [event async for event in stream]


async def ask(claude: Claude, documents: list[DocumentBlock], question: str) -> tuple[FittedRequest, list[Any]]:
    """The whole Ask path of this ticket: build, fit, call."""
    request, _kept = await fit(
        documents, lambda docs: build("ask", SETTINGS, docs, question=question), claude.counter(context())
    )
    return request, await send(claude, request)


async def away_from_midnight() -> None:
    """Wait out the last 30 s of the UTC day: a test that straddled 00:00Z would seed one day's budget and reserve on
    the next (I-12: the clock is never moved)."""
    now = datetime.now(UTC)
    left = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - now).total_seconds()
    if left < 30:
        await asyncio.sleep(left + 1)


async def seed_budgets(dsn: str, caps: Mapping[str, int] | None = None) -> None:
    """The three rows of the current UTC periods, on the database clock."""
    await away_from_midnight()
    chosen = {"llm_day": PLENTY, "llm_month": PLENTY, "variable_month": PLENTY, **(caps or {})}
    async with await connect(dsn) as conn:
        for budget, cap in chosen.items():
            period = "day" if budget == "llm_day" else "month"
            await conn.execute(
                "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd) "
                "VALUES (%s, date_trunc(%s, now() AT TIME ZONE 'UTC')::date, %s)",
                [budget, period, cap],
            )


async def budget_rows(dsn: str) -> dict[str, tuple[int, int]]:
    """``{budget: (reserved, committed)}`` over every period."""
    async with await connect(dsn) as conn:
        cur = await conn.execute(
            "SELECT budget, sum(reserved_micro_usd)::bigint, sum(committed_micro_usd)::bigint "
            "FROM spend_budgets GROUP BY budget"
        )
        return {r[0]: (int(r[1]), int(r[2])) for r in await cur.fetchall()}


async def spend_rows(dsn: str) -> list[dict[str, Any]]:
    async with await connect(dsn) as conn:
        cur = await conn.execute("SELECT * FROM spend_calls ORDER BY created_at, call_id")
        names = [c.name for c in cur.description or []]
        return [dict(zip(names, row, strict=True)) for row in await cur.fetchall()]
