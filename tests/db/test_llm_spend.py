"""Reserve, settle and sweep on Postgres (M3.3 AC7; REQ-A3-14, REQ-C1-15, REQ-C4-16; spec Part 06 §6.9, Part 03 §3.9.2).

Spend runs as ``es_api`` and the sweep as ``es_worker``, as deployed. The database clock is never moved (I-12): a call
of another day, or one past its deadline, is a row whose ``created_at`` the owner rewrote."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.api.problems import ProblemError
from es.config.prices import load_prices
from es.llm import spend
from es.llm.rights import DocumentRight
from es.llm.spend import BudgetRefusedError, SpendCall, orphaned, released, reserve, settle, sweep
from es.search.budget import BudgetConfig, Stage, VoyageCall, pace
from es.search.budget import settle as settle_voyage
from es.worker.kinds import REGISTRY
from tests.db.jobs import connect
from tests.support.claude import PLENTY, away_from_midnight, budget_config, budget_rows, seed_budgets, spend_rows
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, run
from tests.support.search import as_api
from tests.support.shell import owner

AMOUNT = 47_045  # a summary's standard worst case


def call(n: int, route: Any = "summary") -> SpendCall:
    rights = (DocumentRight(UUID(int=7), "allow"),)
    return SpendCall(UUID(int=n), route, "claude-opus-5-5", "low", 1, rights, None, None, None, None)


async def reserve_on(
    dsn: str, n: int, amount: int = AMOUNT, route: Any = "summary", caps: dict[str, int] | None = None
) -> None:
    async with await connect(as_api(dsn)) as conn:
        await reserve(conn, call(n, route), amount, budget_config(caps))


async def settle_on(dsn: str, n: int, settlement: spend.Settlement) -> bool:
    async with await connect(as_api(dsn)) as conn:
        return await settle(conn, UUID(int=n), settlement)


# ---- the reservation ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tight", spend.BUDGETS)
def test_concurrent_reservations_never_exceed_a_cap(db: Database, tight: str) -> None:
    """Twelve at once where four fit, whichever row is the tight one: four are admitted, and the refusals name it."""
    caps = {tight: 4 * AMOUNT + AMOUNT - 1}

    async def body() -> None:
        await seed_budgets(db.dsn, caps)
        results = await asyncio.gather(
            *(reserve_on(db.dsn, n, caps=caps) for n in range(1, 13)), return_exceptions=True
        )
        refused = [r for r in results if isinstance(r, BudgetRefusedError)]
        assert [r for r in results if r is not None and r not in refused] == []
        assert len(refused) == 8 and {r.rows for r in refused} == {frozenset({tight})}
        assert await budget_rows(db.dsn) == dict.fromkeys(spend.BUDGETS, (4 * AMOUNT, 0))
        assert len(await spend_rows(db.dsn)) == 4

    run(body())


def test_a_reservation_that_exactly_reaches_the_cap_is_admitted(db: Database) -> None:
    async def body() -> None:
        await seed_budgets(db.dsn, {"llm_day": AMOUNT})
        await reserve_on(db.dsn, 1)
        with pytest.raises(BudgetRefusedError):
            await reserve_on(db.dsn, 2, 1)

    run(body())


def test_committed_spend_counts_against_the_cap(db: Database) -> None:
    async def body() -> None:
        caps = {"llm_month": AMOUNT + 10}
        await seed_budgets(db.dsn, caps)
        await reserve_on(db.dsn, 1, caps=caps)
        assert await settle_on(db.dsn, 1, orphaned("test"))
        with pytest.raises(BudgetRefusedError):
            await reserve_on(db.dsn, 2, 11, caps=caps)
        await reserve_on(db.dsn, 3, 10, caps=caps)

    run(body())


def test_a_partial_row_failure_rolls_everything_back(db: Database) -> None:
    """An UPDATE that skips one row (06_C1 F11's failure, forced by a trigger) leaves no reserve and no call."""

    async def body() -> None:
        await seed_budgets(db.dsn)
        owner(
            db,
            "CREATE FUNCTION skip_row() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NULL; END';"
            "CREATE TRIGGER skip BEFORE UPDATE ON spend_budgets FOR EACH ROW WHEN (old.budget = 'llm_month') "
            "EXECUTE FUNCTION skip_row()",
        )
        with pytest.raises(RuntimeError, match="part of its budget rows"):
            await reserve_on(db.dsn, 1)
        assert await budget_rows(db.dsn) == dict.fromkeys(spend.BUDGETS, (0, 0))
        assert await spend_rows(db.dsn) == []

    run(body())


def test_a_settlement_that_moves_part_of_its_rows_rolls_back(db: Database) -> None:
    async def body() -> None:
        await seed_budgets(db.dsn)
        await reserve_on(db.dsn, 1)
        owner(db, "DELETE FROM spend_budgets WHERE budget = 'llm_month'")
        with pytest.raises(RuntimeError, match="part of its budget rows"):
            await settle_on(db.dsn, 1, orphaned("test"))
        assert (await spend_rows(db.dsn))[0]["state"] == "reserved"
        assert await budget_rows(db.dsn) == {"llm_day": (AMOUNT, 0), "variable_month": (AMOUNT, 0)}

    run(body())


@pytest.mark.parametrize("missing", spend.BUDGETS)
def test_a_short_count_reserves_nothing_and_is_not_called_a_spent_budget(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, missing: str
) -> None:
    """Rows that pacing cannot supply (here it does nothing): none is reserved on two rows, and the answer is a short
    503 ``service-unavailable``, not a refusal until next month."""

    async def nothing(*_: Any) -> None:
        return None

    async def body() -> None:
        await seed_budgets(db.dsn)
        owner(db, "DELETE FROM spend_budgets WHERE budget = %s", [missing])
        monkeypatch.setattr(spend, "pace", nothing)
        with pytest.raises(ProblemError) as refused:
            await reserve_on(db.dsn, 1)
        assert (refused.value.spec.slug, refused.value.extensions["retry_after"]) == ("service-unavailable", 5)
        assert await budget_rows(db.dsn) == {b: (0, 0) for b in spend.BUDGETS if b != missing}
        assert await spend_rows(db.dsn) == []

    run(body())
    assert [r for r in caplog.records if "ALERT llm-budget-rows-missing" in r.getMessage()]


def test_a_period_that_turns_after_the_first_pacing_is_paced_again(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first pacing made yesterday's rows, so today's are still missing; the second makes them."""
    paced: list[datetime] = []

    async def late(conn: Any, config: BudgetConfig, at: datetime, line: Any) -> Any:
        paced.append(at)
        return await pace(conn, config, at - timedelta(days=40) if len(paced) == 1 else at, line)

    monkeypatch.setattr(spend, "pace", late)
    run(away_from_midnight())
    run(reserve_on(db.dsn, 1))
    assert len(paced) == 2 and [r["state"] for r in run(spend_rows(db.dsn))] == ["reserved"]


@pytest.mark.parametrize(("ours", "theirs"), [(20_000_000, 15_000_000), (15_000_000, 20_000_000)])
def test_processes_on_two_configurations_refuse_only_what_the_lower_cap_cannot_hold(
    db: Database, monkeypatch: pytest.MonkeyPatch, ours: int, theirs: int
) -> None:
    """During a deploy another process puts its cap back after each of our pacings. A reservation is admitted while both
    caps hold it; at the lower cap it is refused, and the refusal names ``llm_month``."""

    async def contested(conn: Any, config: BudgetConfig, at: datetime, line: Any) -> Any:
        await pace(conn, config, at, line)
        return await pace(conn, budget_config({"llm_month": theirs}), at, line)

    async def body() -> None:
        await seed_budgets(db.dsn, {"llm_month": theirs})
        monkeypatch.setattr(spend, "pace", contested)
        await reserve_on(db.dsn, 1, caps={"llm_month": ours})
        owner(db, "UPDATE spend_budgets SET committed_micro_usd = 15000000 - reserved_micro_usd - %s "
                  "WHERE budget = 'llm_month'", [AMOUNT - 1])  # fmt: skip
        owner(db, "DELETE FROM spend_budgets WHERE budget = 'llm_day'")
        with pytest.raises(BudgetRefusedError) as refused:
            await reserve_on(db.dsn, 2, caps={"llm_month": ours})
        assert "llm_month" in refused.value.rows
        await reserve_on(db.dsn, 3, 1_000, caps={"llm_month": ours})

    run(body())


def test_a_reservation_refuses_a_connection_inside_a_transaction(db: Database) -> None:
    async def body() -> None:
        async with await psycopg.AsyncConnection.connect(as_api(db.dsn)) as conn:
            with pytest.raises(RuntimeError, match="autocommit"):
                await reserve(conn, call(1), AMOUNT, budget_config())

    run(body())


# ---- the settlement -------------------------------------------------------------------------------------------


def test_reservations_and_settlements_never_deadlock(db: Database) -> None:
    """Claude reservations and settlements and Voyage settlements on shared rows (``variable_month``), 8 workers at
    once: no deadlock, and the rows end as the calls say."""
    config, prices = budget_config(), load_prices()
    now = datetime.now(UTC)

    async def worker(w: int) -> None:
        async with await connect(as_api(db.dsn)) as conn:
            for i in range(12):
                n = 1_000 * w + i + 1
                await reserve(conn, call(n), 1_000, config)
                await settle_voyage(
                    conn, VoyageCall(UUID(int=10**6 + n), Stage.RERANK, "rerank-3-lite", 50_000, now), config, prices
                )
                outcome = released("test") if i % 3 == 0 else orphaned("test")
                assert await settle(conn, UUID(int=n), outcome)

    async def body() -> None:
        await seed_budgets(db.dsn)
        await asyncio.gather(*(worker(w) for w in range(8)))
        rows = await budget_rows(db.dsn)
        claude, voyage = 8 * 8 * 1_000, 8 * 12 * 1_000
        assert {b: rows[b] for b in spend.BUDGETS} == {
            "llm_day": (0, claude), "llm_month": (0, claude), "variable_month": (0, claude + voyage),
        }  # fmt: skip

    run(body())


def test_a_settlement_applies_once(db: Database) -> None:
    async def body() -> None:
        await seed_budgets(db.dsn)
        await reserve_on(db.dsn, 1)
        results = await asyncio.gather(*(settle_on(db.dsn, 1, orphaned("test")) for _ in range(6)))
        assert sorted(results) == [False] * 5 + [True]
        assert await budget_rows(db.dsn) == dict.fromkeys(spend.BUDGETS, (0, AMOUNT))
        assert not await settle_on(db.dsn, 1, released("late"))
        assert (await spend_rows(db.dsn))[0]["error"] == "test"

    run(body())


@pytest.mark.parametrize("zone", ["America/Los_Angeles", "Pacific/Auckland"])
def test_a_call_reserved_one_second_before_midnight_settles_on_its_own_day(db: Database, zone: str) -> None:
    """A call reserved at 23:59:59Z on the last day of a month, settled now in a session of another time zone: that
    day's and that month's rows move, and the current ones do not."""
    last = datetime(2026, 1, 31, 23, 59, 59, tzinfo=UTC)

    async def body() -> None:
        await seed_budgets(db.dsn)
        await reserve_on(db.dsn, 1)
        owner(db, "UPDATE spend_calls SET created_at = %s", [last])
        owner(db, "UPDATE spend_budgets SET reserved_micro_usd = 0")
        owner(
            db,
            "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, reserved_micro_usd) VALUES "
            "('llm_day', '2026-01-31', %(cap)s, %(held)s), ('llm_month', '2026-01-01', %(cap)s, %(held)s), "
            "('variable_month', '2026-01-01', %(cap)s, %(held)s), ('llm_day', '2026-02-01', %(cap)s, 0)",
            {"cap": PLENTY, "held": AMOUNT},
        )
        async with await connect(as_api(db.dsn)) as conn:
            await conn.execute("SELECT set_config('TimeZone', %s, false)", [zone])
            assert await settle(conn, UUID(int=1), spend.Settlement("settled", 40_000))

    run(body())
    moved = owner(
        db,
        "SELECT budget, period_start, reserved_micro_usd, committed_micro_usd FROM spend_budgets "
        "WHERE committed_micro_usd <> 0 OR reserved_micro_usd <> 0 ORDER BY 1",
    )
    assert moved == [
        ("llm_day", date(2026, 1, 31), 0, 40_000),
        ("llm_month", date(2026, 1, 1), 0, 40_000),
        ("variable_month", date(2026, 1, 1), 0, 40_000),
    ]


@pytest.mark.parametrize("zone", ["America/Los_Angeles", "Pacific/Auckland"])
def test_the_reservation_takes_the_utc_periods_in_any_session_zone(db: Database, zone: str) -> None:
    async def body() -> None:
        await seed_budgets(db.dsn)
        async with await connect(as_api(db.dsn)) as conn:
            await conn.execute("SELECT set_config('TimeZone', %s, false)", [zone])
            await reserve(conn, call(1), AMOUNT, budget_config())
        assert await budget_rows(db.dsn) == dict.fromkeys(spend.BUDGETS, (AMOUNT, 0))

    run(body())


def test_usage_above_the_reservation_is_recorded_as_billed_and_alerts(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    async def body() -> None:
        await seed_budgets(db.dsn)
        await reserve_on(db.dsn, 1, 100)
        assert await settle_on(db.dsn, 1, spend.Settlement("settled", 101))
        assert await budget_rows(db.dsn) == dict.fromkeys(spend.BUDGETS, (0, 101))

    run(body())
    assert [r.getMessage() for r in caplog.records if "ALERT llm-settled-above-reservation" in r.getMessage()]


# ---- the sweep ------------------------------------------------------------------------------------------------


def test_the_sweep_settles_what_a_killed_process_left_open(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    """150 s for an Ask and 90 s for a summary: younger calls stay; older ones are ``orphaned`` at the full reservation;
    one whose budget rows are gone is reported and does not stop the rest; a late settlement changes nothing."""
    caplog.set_level(logging.INFO)
    ages = {1: ("ask", 140), 2: ("ask", 160), 3: ("summary", 80), 4: ("summary", 100), 5: ("summary", 9 * 86_400)}

    async def body() -> None:
        await seed_budgets(db.dsn)
        for n, (route, seconds) in ages.items():
            await reserve_on(db.dsn, n, route=route)
            owner(
                db, "UPDATE spend_calls SET created_at = now() - make_interval(secs => %s) WHERE call_id = %s",
                [seconds, UUID(int=n)],
            )  # fmt: skip
        async with job(as_worker(db.dsn), "spend_sweep", "spend_sweep") as ctx:
            await spend.spend_sweep(ctx)

    run(body())
    states = {r[0].int: r[1:] for r in owner(
        db, "SELECT call_id, state::text, settled_micro_usd, error FROM spend_calls")}  # fmt: skip
    swept, left = ("orphaned", AMOUNT, "sweep"), ("reserved", None, None)
    assert states == {1: left, 2: swept, 3: left, 4: swept, 5: left}
    assert len([r for r in caplog.records if "ALERT llm-sweep-failed" in r.getMessage()]) == 1

    async def again() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            assert await sweep(conn) == 0
        assert not await settle_on(db.dsn, 2, released("late"))

    run(again())


def test_the_sweep_runs_every_minute_in_the_maintenance_slot() -> None:
    kind = REGISTRY.get("spend_sweep")
    assert kind is not None and kind.schedule is not None
    assert (kind.slot, kind.schedule.every, kind.handler) == ("maintenance", timedelta(seconds=60), spend.spend_sweep)
