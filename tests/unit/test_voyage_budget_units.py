"""The Voyage budget's arithmetic, the yield order and the embed stage's limits, without a database (M1.5 AC-6, AC-7,
AC-2; REQ-C2-16, REQ-D2-03, REQ-C3-15; spec Part 05 §5.11.1, Part 10 §10.4, Part 04 §4.12)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from fractions import Fraction

import pytest

from es.config.quotas import load_quotas
from es.ingest.embed import MAX_REQUEST_DOCUMENTS, MAX_REQUEST_TOKENS, Pacer, split_requests
from es.search.budget import (
    BUDGETS,
    QUERY_EMBEDDING_FLOOR,
    BudgetConfig,
    BudgetRow,
    Stage,
    VoyageBudget,
    day_cap,
    days_left,
    periods,
)

CONFIG = BudgetConfig.from_quotas()


def budget(left: int, *, day_left: int | None = None, closed: bool = False) -> VoyageBudget:
    """Three rows whose ``cap - committed`` is ``left`` (``voyage_day``: ``day_left`` when given)."""

    def spent(name: str) -> int:
        return 10**9 - (day_left if name == "voyage_day" and day_left is not None else left)

    rows = {name: BudgetRow(name, date(2026, 1, 1), 10**9, spent(name), 0) for name in BUDGETS}
    return VoyageBudget(rows, CONFIG, closed)


def test_the_budget_values_come_from_quotas_toml_in_micro_usd() -> None:
    budgets = load_quotas().budgets
    assert CONFIG.voyage_month == budgets["voyage_month"] * 1_000_000 == 11_000_000
    assert CONFIG.variable_month == 31_000_000
    assert CONFIG.embedding_reserve == 80_000  # $0.08 (§10.4)
    assert CONFIG.pacing_factor == Fraction(3, 2)


def test_periods_and_days_left_are_utc_and_count_today() -> None:
    assert periods(datetime(2027, 2, 28, 23, 59, tzinfo=UTC)) == (date(2027, 2, 28), date(2027, 2, 1))
    assert days_left(datetime(2027, 2, 1, tzinfo=UTC)) == 28
    assert days_left(datetime(2027, 2, 28, 23, 59, tzinfo=UTC)) == 1
    assert days_left(datetime(2028, 2, 1, tzinfo=UTC)) == 29  # leap year


def test_the_day_cap_is_paced_by_the_formula_and_never_negative() -> None:
    """§10.4: floor(1.5 x (month cap - committed) / days_left)."""
    assert day_cap(11_000_000, 0, 30, Fraction(3, 2)) == 550_000
    assert day_cap(11_000_000, 1_000_000, 31, Fraction(3, 2)) == 483_870  # floor(15e6/31)
    assert day_cap(11_000_000, 12_000_000, 5, Fraction(3, 2)) == 0


def test_room_is_the_least_left_over_the_three_rows_and_the_backfill_leaves_out_the_day() -> None:
    b = budget(500_000, day_left=1_000)
    assert b.room() == 1_000
    assert b.room(exempt_day=True) == 500_000


@pytest.mark.parametrize(
    ("left", "rerank", "query", "documents"),
    [
        (80_000, True, True, True),  # at the reserve: everything runs
        (79_999, False, True, True),  # rerank stops first
        (QUERY_EMBEDDING_FLOOR, False, True, True),
        (QUERY_EMBEDDING_FLOOR - 1, False, False, True),  # then query embedding; the queue keeps running
        (999, False, False, False),  # then the queue, below its batch's estimate (1,000)
    ],
)
def test_the_yield_order_walks_rerank_then_query_then_documents(
    left: int, rerank: bool, query: bool, documents: bool
) -> None:
    b = budget(left)
    assert b.allows(Stage.RERANK) is rerank
    assert b.allows(Stage.QUERY_EMBEDDING) is query
    assert b.allows(Stage.DOCUMENT_EMBEDDING, estimated_cost=1_000) is documents


def test_an_open_backfill_lets_documents_past_an_exhausted_day_but_not_queries() -> None:
    b = budget(5_000_000, day_left=0)
    assert not b.allows(Stage.DOCUMENT_EMBEDDING, estimated_cost=1_000)
    assert b.allows(Stage.DOCUMENT_EMBEDDING, estimated_cost=1_000, backfill_open=True)
    assert not b.allows(Stage.QUERY_EMBEDDING, backfill_open=True)  # the exemption is the document queue's only


def test_a_closed_line_refuses_every_stage_even_a_free_batch() -> None:
    """§5.11.2: until the lost row is written, room is 0 in the process and the queue stops too."""
    b = budget(10_000_000, closed=True)
    assert b.room() == 0
    assert not any(b.allows(s, estimated_cost=0) for s in Stage)


# ---- §4.12's request size and pacing ----------------------------------------------------------------------------


def test_requests_hold_at_most_128_documents_and_100000_estimated_tokens() -> None:
    small = ["x" * 50] * 300  # 10 estimated tokens each
    assert [len(r) for r in split_requests(list(range(300)), small)] == [128, 128, 44]
    big = ["y" * 2_500] * 450  # 500 estimated tokens each: 200 a request by tokens
    requests = split_requests(list(range(450)), big)
    assert [len(r) for r in requests] == [128, 128, 128, 66]
    heavy = ["z" * 600_000, "z" * 5]  # one over the limit (120,000 estimated tokens) stands alone
    assert split_requests([0, 1], heavy) == [[0], [1]]
    assert MAX_REQUEST_DOCUMENTS == 128 and MAX_REQUEST_TOKENS == 100_000


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_the_pacer_holds_200_requests_and_4m_tokens_a_minute() -> None:
    t = FakeTime()
    pacer = Pacer(monotonic=t.monotonic, sleep=t.sleep)

    async def body() -> None:
        for _ in range(200):
            await pacer.acquire(10)
        assert t.slept == []
        await pacer.acquire(10)  # the 201st waits for the first to leave the window
        assert t.now == pytest.approx(60.0)
        t.now += 120
        await pacer.acquire(3_000_000)
        await pacer.acquire(1_000_000)
        assert t.now == pytest.approx(180.0)
        await pacer.acquire(1)  # 4M tokens already in the last minute
        assert t.now == pytest.approx(240.0)

    asyncio.run(body())
