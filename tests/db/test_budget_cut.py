"""The cut of ``variable_month`` on Postgres, as the worker (Part 10 §10.5 "The cut", Q-66; Part 09 §9.2; REQ-F3-06;
I-13): a fake control file at 0.9, 1.0 and 1.2; the value from ``[budgets]``, never a literal; nothing committed or
reserved is clawed back; a second run changes nothing; another month's file changes nothing.

Instants are synthetic and passed through a ``FakeClock``; the rows' periods come from them (§11.3 "Database time").
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from es.clock import FakeClock
from es.config.quotas import Quotas, Values, load_quotas
from es.ops import budget_cut
from es.ops.budget_cut import CutResult, apply_cut, cut_micro_usd
from es.ops.control_file import ControlReading
from es.search.budget import BudgetConfig, Stage, read_budget
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.pipeline import as_worker, run

QUOTAS = load_quotas()
CONFIG = BudgetConfig.from_quotas(QUOTAS)
MID = datetime(2027, 3, 14, 9, 30, tzinfo=UTC)  # synthetic
MARCH = MID.date().replace(day=1)
CUT = cut_micro_usd(QUOTAS)


def reading(ratio: float, month: str = "2027-03") -> ControlReading:
    return ControlReading(month, ratio, MID - timedelta(minutes=7))


async def variable(conn: psycopg.AsyncConnection[Any], month: Any = MARCH) -> tuple[int, int, int]:
    row = await (
        await conn.execute(
            "SELECT cap_micro_usd, committed_micro_usd, reserved_micro_usd FROM spend_budgets "
            "WHERE budget = 'variable_month' AND period_start = %s",
            [month],
        )
    ).fetchone()
    assert row is not None
    return int(row[0]), int(row[1]), int(row[2])


async def hold(conn: psycopg.AsyncConnection[Any], committed: int, reserved: int) -> None:
    await conn.execute(
        "UPDATE spend_budgets SET committed_micro_usd = %s, reserved_micro_usd = %s "
        "WHERE budget = 'variable_month' AND period_start = %s",
        [committed, reserved, MARCH],
    )


def test_the_cut_is_the_formula_of_budgets_and_22_93_at_64() -> None:
    b = QUOTAS.budgets
    assert round((b["cap"] - b["other_fixed"] - b["capper_stop_ratio"] * b["gcp_budget"]) * 1_000_000) == CUT
    assert (b["gcp_budget"], CUT) == (64, 22_930_000)  # §10.5's $22.93 at the shipped $64


@pytest.mark.parametrize(("ratio", "cut"), [(0.9, False), (0.999, False), (1.0, True), (1.2, True), (3.0, True)])
def test_from_1_0_the_row_is_cut_and_below_it_nothing_changes(db: Database, ratio: float, cut: bool) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await read_budget(conn, CONFIG, MID)
            result = await apply_cut(conn, reading(ratio), FakeClock(MID))
            assert await variable(conn) == ((CUT if cut else CONFIG.variable_month), 0, 0)
        expected = CutResult(True, CONFIG.variable_month, CUT) if cut else CutResult(False)
        assert result == expected

    run(body())


def test_the_value_is_read_from_configuration(db: Database) -> None:
    """Another budget gives another cut: $100 - $0.27 - 1.2 x $70 = $15.73."""
    other = Quotas(Values("budgets", {**QUOTAS.budgets, "gcp_budget": 70}), QUOTAS.service, QUOTAS.plans)
    assert cut_micro_usd(other) == 15_730_000

    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            result = await apply_cut(conn, reading(1.2), FakeClock(MID), other)
            assert await variable(conn) == (15_730_000, 0, 0)
        assert result.changed

    run(body())


@pytest.mark.parametrize(
    ("committed", "reserved", "cap"),
    [
        (25_000_000, 0, 25_000_000),  # committed above the cut: kept, not clawed back
        (20_000_000, 4_000_000, 24_000_000),  # committed + reserved above it
        (10_000_000, 12_930_000, CUT),  # exactly the cut
        (10_000_000, 12_930_001, CUT + 1),  # one micro-dollar above
        (5_000_000, 1_000_000, CUT),  # well below: the cut itself
    ],
)
def test_nothing_committed_or_reserved_is_clawed_back(db: Database, committed: int, reserved: int, cap: int) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await read_budget(conn, CONFIG, MID)
            await hold(conn, committed, reserved)
            await apply_cut(conn, reading(1.05), FakeClock(MID))
            assert await variable(conn) == (cap, committed, reserved)

    run(body())


WAITING = (
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'es_worker' "
    "AND wait_event_type = 'Lock'"
)


def test_a_reservation_in_flight_is_waited_for_and_kept(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """The cut locks the row before it reads it: a reservation still open when the cut starts is held when it
    writes, so ``greatest(…, committed + reserved)`` sees it (no claw-back under concurrency). The month's rows exist
    already; ``ensure_rows`` is replaced because its insert also waits on the held row, which would hide the lock."""

    async def exists(*_: object) -> None:
        return None

    monkeypatch.setattr(budget_cut, "ensure_rows", exists)

    async def body() -> None:
        async with (
            await connect(as_worker(db.dsn)) as conn,
            await connect(as_worker(db.dsn)) as holder,
            await connect(db.dsn) as watch,
        ):
            await read_budget(conn, CONFIG, MID)
            async with holder.transaction():
                await hold(holder, 20_000_000, 6_000_000)  # uncommitted: the row is locked
                cut = asyncio.create_task(apply_cut(conn, reading(1.2), FakeClock(MID)))
                deadline = time.monotonic() + 15
                while await (await watch.execute(WAITING)).fetchone() == (0,):
                    assert time.monotonic() < deadline, "the cut never waited on the held row"
                    await asyncio.sleep(0.02)
            result = await cut
            assert await variable(conn) == (26_000_000, 20_000_000, 6_000_000)
        assert result == CutResult(True, CONFIG.variable_month, 26_000_000)

    run(body())


def test_a_second_run_changes_nothing_and_a_later_one_never_goes_below_what_is_held(db: Database) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await read_budget(conn, CONFIG, MID)
            await hold(conn, 20_000_000, 6_000_000)
            first = await apply_cut(conn, reading(1.1), FakeClock(MID))
            second = await apply_cut(conn, reading(1.1), FakeClock(MID + timedelta(minutes=1)))
            assert (first.after, second.changed) == (26_000_000, False)
            await hold(conn, 21_000_000, 0)  # the reservations settled for less
            third = await apply_cut(conn, reading(1.1), FakeClock(MID + timedelta(minutes=2)))
            assert await variable(conn) == (CUT, 21_000_000, 0)
            assert (third.before, third.after) == (26_000_000, CUT)
            await hold(conn, 23_000_000, 0)  # a Voyage commit past the cap (check, then commit)
            fourth = await apply_cut(conn, reading(1.1), FakeClock(MID + timedelta(minutes=3)))
            assert not fourth.changed and await variable(conn) == (CUT, 23_000_000, 0)  # never raised

    run(body())


def test_configuration_never_raises_the_cut_again_that_month_and_the_next_month_starts_whole(db: Database) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await apply_cut(conn, reading(1.3), FakeClock(MID))
            budget = await read_budget(conn, CONFIG, MID + timedelta(days=3))
            assert budget.rows["variable_month"].cap == CUT
            april = datetime(2027, 4, 1, 0, 5, tzinfo=UTC)
            await read_budget(conn, CONFIG, april)
            assert (await variable(conn, april.date()))[0] == CONFIG.variable_month
            # March's file in April's first minutes is another month's: April's row is untouched.
            assert not (await apply_cut(conn, reading(1.3), FakeClock(april))).applies
            assert (await variable(conn, april.date()))[0] == CONFIG.variable_month

    run(body())


@pytest.mark.parametrize("month", ["2027-02", "2027-04"])
def test_another_months_file_changes_nothing(db: Database, month: str) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await read_budget(conn, CONFIG, MID)
            assert await apply_cut(conn, reading(1.5, month), FakeClock(MID)) == CutResult(False)
            assert await apply_cut(conn, None, FakeClock(MID)) == CutResult(False)  # no file yet
            assert (await variable(conn))[0] == CONFIG.variable_month

    run(body())


def test_a_missing_row_is_created_with_the_configured_cap_then_cut(db: Database) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            result = await apply_cut(conn, reading(1.0), FakeClock(MID))
            assert await variable(conn) == (CUT, 0, 0)
        assert (result.before, result.after) == (CONFIG.variable_month, CUT)

    run(body())


def test_a_cut_row_refuses_as_the_month_row_would(db: Database) -> None:
    """§10.5: a refusal on the cut row acts as one on the month row; for Voyage, §5.11's order (rerank first)."""

    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await read_budget(conn, CONFIG, MID)
            await hold(conn, CUT - 30_000, 0)  # $0.03 left under the cut; $8.07 under the configured cap
            before = await read_budget(conn, CONFIG, MID)
            await apply_cut(conn, reading(1.0), FakeClock(MID))
            after = await read_budget(conn, CONFIG, MID)
        assert before.allows(Stage.RERANK, counted=False)
        assert not after.allows(Stage.RERANK, counted=False)  # below the $0.08 embedding reserve
        assert after.allows(Stage.QUERY_EMBEDDING, counted=False)  # $0.03 is above the $0.002 floor

    run(body())
