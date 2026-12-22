"""Claude's arithmetic without a database (M3.3 AC7, AC8; REQ-A3-14, REQ-C4-17; spec Part 06 §6.9, §6.10)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from es.config.llm import load_llm
from es.config.prices import load_prices
from es.llm import spend
from es.llm.system_prompt import system_prompt

PRICE = load_prices().claude(load_llm().model)
S = system_prompt(1).tokens  # §6.9's check values are stated at prompt version 1's S (929)


def reserve(n: int, max_tokens: int) -> int:
    return spend.reserve_amount(PRICE, system_tokens=S, input_tokens=n, max_tokens=max_tokens)


def test_the_standard_worst_cases() -> None:
    assert (reserve(9_000, 3_000), reserve(4_029, 1_500)) == (96_929, 47_045)


@pytest.mark.parametrize(
    ("tokens", "cache_read", "output", "amount"),
    [(10_352, 929, 982, 61_234), (6_413, 929, 879, 43_418), (12_088, 929, 10, 48_738), (888, 929, 185, 7_438)],
)
def test_the_four_check_values(tokens: int, cache_read: int, output: int, amount: int) -> None:
    usage = spend.Usage(tokens, output, cache_read=cache_read)
    assert spend.completed(PRICE, usage).amount == amount


def test_each_column_has_its_price_and_a_fraction_rounds_up() -> None:
    assert spend.settle_amount(PRICE, spend.Usage(1), output_tokens=0) == 4
    assert spend.settle_amount(PRICE, spend.Usage(0, cache_write_5m=1), output_tokens=0) == 5
    assert spend.settle_amount(PRICE, spend.Usage(0, cache_write_1h=1), output_tokens=0) == 8
    assert spend.settle_amount(PRICE, spend.Usage(0), output_tokens=1) == 20
    assert [spend.settle_amount(PRICE, spend.Usage(0, cache_read=n), output_tokens=0) for n in (1, 5, 6)] == [1, 1, 2]


@given(
    n=st.integers(S, 9_000), max_tokens=st.integers(1, 3_000), data=st.data(),
    cached=st.sampled_from(["read", "written", "neither"]),
)  # fmt: skip
def test_settled_is_never_above_reserved(n: int, max_tokens: int, data: st.DataObject, cached: str) -> None:
    """Whatever the cache did with the prefix, for any input up to the count and output up to ``max_tokens``."""
    rest = data.draw(st.integers(0, n - S))
    output = data.draw(st.integers(0, max_tokens))
    usage = spend.Usage(
        rest + (S if cached == "neither" else 0), output,
        cache_read=S if cached == "read" else 0, cache_write_5m=S if cached == "written" else 0,
    )  # fmt: skip
    whole = spend.completed(PRICE, usage).amount
    broken = spend.partial(PRICE, usage, max_tokens, "closed").amount
    assert whole is not None and broken is not None
    assert whole <= broken <= reserve(n, max_tokens)


def test_the_reset_of_a_refusal() -> None:
    """§6.10: the next 00:00Z for ``llm_day`` alone, else the first of the next month (also from the 31st, and over a
    year's end)."""
    at = datetime(2026, 12, 31, 23, 59, 30, 500_000, tzinfo=UTC)
    month = datetime(2027, 1, 1, tzinfo=UTC)
    early = datetime(2027, 2, 3, 12, tzinfo=UTC)
    for rows, when, reset in (
        ({"llm_day"}, early, datetime(2027, 2, 4, tzinfo=UTC)),
        ({"llm_day", "llm_month"}, early, datetime(2027, 3, 1, tzinfo=UTC)),
        ({"variable_month"}, early, datetime(2027, 3, 1, tzinfo=UTC)),
        ({spend.VENDOR_BLOCK_KEY}, at, month),
    ):
        problem = spend.budget_exhausted(rows, when)
        assert (problem.spec.slug, problem.status) == ("llm-budget-exhausted", 503)
        assert problem.extensions["quota_reset"] == reset
        assert timedelta(seconds=problem.extensions["retry_after"]) >= reset - when
        assert problem.headers["Retry-After"] == str(problem.extensions["retry_after"])
    assert spend.budget_exhausted({"llm_month"}, at).extensions["retry_after"] == 30
