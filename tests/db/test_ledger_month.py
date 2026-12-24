"""``python -m es.ops.ledger_month``: one UTC month of the spend ledger for RB-7's reconciliation and cost review
(M4c.6 deliverable 4; REQ-C4-29, REQ-D2-11; ADR-080 decision 3). Read as ``es_api``; a settled call is the month's by
its ``created_at`` in UTC, the month ``es.llm.spend`` charged it to; calls of the months either side and unsettled calls
are not; the month's budget rows follow."""

from __future__ import annotations

import argparse
import asyncio
import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest

from es.ops.ledger_month import LedgerLine, LedgerMonth, last_closed_month, parse_month, read_month, render
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.shell import owner

MONTH = date(2027, 1, 1)


def _call(
    db: Database, provider: str, feature: str, settled: int | None, at: datetime | None, *, made: datetime | None = None
) -> None:
    row: dict[str, Any] = {
        "call_id": uuid.uuid4(), "reserved_micro_usd": 50_000, "provider": provider, "feature": feature,
        "state": "settled" if settled is not None else "reserved", "budgets": ["llm_month"], "model": "m",
        "settled_micro_usd": settled, "settled_at": at, "created_at": made or at or datetime(2027, 1, 10, tzinfo=UTC),
    }  # fmt: skip
    names = ", ".join(row)
    owner(db, f"INSERT INTO spend_calls ({names}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))  # noqa: S608


def _read(db: Database, month: date) -> LedgerMonth:
    async def body() -> LedgerMonth:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await read_month(conn, month)

    return asyncio.run(body())


def test_the_month_counts_the_calls_settled_in_it_and_nothing_either_side(db: Database) -> None:
    _call(db, "anthropic", "ask", 120_000, datetime(2027, 1, 1, 0, 0, tzinfo=UTC))  # the first instant: in
    _call(db, "anthropic", "ask", 30_000, datetime(2027, 1, 31, 23, 59, 59, tzinfo=UTC))
    _call(db, "anthropic", "summary", 5_000, datetime(2027, 1, 15, tzinfo=UTC))
    _call(db, "voyage", "embed_query", 1_000, datetime(2027, 1, 20, tzinfo=UTC))
    _call(db, "anthropic", "ask", 999_000, datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC))  # the month before
    _call(db, "anthropic", "ask", 999_000, datetime(2027, 2, 1, tzinfo=UTC))  # the month after
    _call(db, "anthropic", "ask", None, None)  # reserved, never settled
    _call(
        db,
        "anthropic",
        "summary",
        2_000,
        datetime(2027, 2, 1, 0, 0, 30, tzinfo=UTC),
        made=datetime(2027, 1, 31, 23, 59, 50, tzinfo=UTC),
    )  # made in January, settled in February: January's
    _call(db, "anthropic", "summary", 888_000, datetime(2027, 1, 1, 0, 0, 30, tzinfo=UTC),
          made=datetime(2026, 12, 31, 23, 59, 50, tzinfo=UTC))  # made in December: not January's  # fmt: skip
    owner(db, "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, committed_micro_usd) VALUES "
              "('llm_month', '2027-01-01', 20000000, 155000), ('voyage_month', '2027-01-01', 11000000, 1000), "
              "('llm_day', '2027-01-15', 1000000, 5000), ('llm_month', '2027-02-01', 20000000, 999000)")  # fmt: skip
    ledger = _read(db, MONTH)
    assert ledger.lines == (
        LedgerLine("anthropic", "ask", 2, 150_000), LedgerLine("anthropic", "summary", 2, 7_000),
        LedgerLine("voyage", "embed_query", 1, 1_000),
    )  # fmt: skip
    assert (ledger.total("anthropic"), ledger.total("voyage")) == (157_000, 1_000)
    assert ledger.budgets == (("llm_month", 20_000_000, 155_000), ("voyage_month", 11_000_000, 1_000))
    text = render(ledger)
    assert "ledger 2027-01: anthropic ask calls=2 settled_usd=0.15\n" in text
    assert "ledger 2027-01: anthropic total settled_usd=0.16\n" in text  # 0.157 to the cent
    assert "ledger 2027-01: llm_month cap_usd=20.00 committed_usd=0.16\n" in text  # 0.155, half-even


def test_an_empty_month_prints_zero_totals(db: Database) -> None:
    text = render(_read(db, MONTH))
    assert text == "ledger 2027-01: anthropic total settled_usd=0.00\nledger 2027-01: voyage total settled_usd=0.00\n"


def test_the_month_argument_and_the_default() -> None:
    assert parse_month("2027-01") == MONTH
    for bad in ("2027-13", "2027-1", "27-01", "2027-01-01"):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_month(bad)
    assert last_closed_month(date(2027, 1, 1)) == date(2026, 12, 1)
    assert last_closed_month(date(2027, 3, 31)) == date(2027, 2, 1)
