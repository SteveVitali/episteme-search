"""The Voyage budget on Postgres (M1.5 AC-6, AC-7, AC-11; REQ-C2-16, REQ-D2-03; spec Part 05 §5.11, Part 10 §10.4,
Part 03 §3.9.2, Part 06 §6.10).

Clock fixtures: the instants are synthetic and passed to the budget functions (the rows' periods come from them), so a
month boundary is crossed without moving the database clock (§11.3 "Database time").
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from es.config.prices import load_prices
from es.config.quotas import QUOTAS_FILE, load_quotas
from es.search.budget import (
    QUERY_EMBEDDING_FLOOR,
    BudgetConfig,
    SpendLedger,
    Stage,
    VoyageCall,
    day_cap,
    pace,
    read_budget,
    settle,
)
from es.search.query_embedding import Degraded, QueryEmbedder, prepare
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.pipeline import as_worker, record_opt_out, run

CONFIG = BudgetConfig.from_quotas()
PRICES = load_prices()
DAY1 = datetime(2027, 3, 1, 0, 0, 5, tzinfo=UTC)  # synthetic instants (a 31-day month)
MID = datetime(2027, 3, 10, 12, tzinfo=UTC)
_N = iter(range(1, 10**6))


def call(feature: Stage, tokens: int, at: datetime, **kwargs: Any) -> VoyageCall:
    model = "rerank-3-lite" if feature is Stage.RERANK else "voyage-4-lite"
    return VoyageCall(UUID(int=next(_N)), feature, model, tokens, at, **kwargs)


async def rows(conn: psycopg.AsyncConnection[Any], at: datetime) -> dict[str, tuple[int, int]]:
    """``{budget: (cap, committed)}`` for ``at``'s periods."""
    day, month = at.date(), at.date().replace(day=1)
    cur = await conn.execute(
        "SELECT budget, cap_micro_usd, committed_micro_usd FROM spend_budgets "
        "WHERE (budget = 'voyage_day' AND period_start = %s) OR (budget <> 'voyage_day' AND period_start = %s)",
        [day, month],
    )
    return {r[0]: (int(r[1]), int(r[2])) for r in await cur.fetchall()}


def test_the_first_reader_creates_the_periods_rows_with_the_paced_day_cap(db: Database) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            budget = await read_budget(conn, CONFIG, DAY1)
            stored = await rows(conn, DAY1)
        assert stored == {
            "voyage_month": (11_000_000, 0),
            "variable_month": (31_000_000, 0),
            "voyage_day": (day_cap(11_000_000, 0, 31, CONFIG.pacing_factor), 0),  # floor(1.5 x 11e6 / 31)
        }
        assert stored["voyage_day"][0] == 532_258
        assert budget.room() == 532_258

    run(body())


def test_a_month_boundary_resets_both_rows_and_the_day_is_paced_from_the_new_month(db: Database) -> None:
    """AC-7 (REQ-D2-03): spend at the end of February stays in February's rows; March starts at 0."""
    feb_last = datetime(2027, 2, 28, 23, 59, 59, tzinfo=UTC)

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await settle(conn, call(Stage.RERANK, 1_000_000, feb_last), CONFIG, PRICES)  # 20,000 µUSD
            feb = await rows(conn, feb_last)
            budget = await read_budget(conn, CONFIG, DAY1)
            march = await rows(conn, DAY1)
        assert feb["voyage_month"][1] == feb["voyage_day"][1] == feb["variable_month"][1] == 20_000
        assert {name: committed for name, (_, committed) in march.items()} == dict.fromkeys(march, 0)
        assert march["voyage_day"][0] == day_cap(11_000_000, 0, 31, CONFIG.pacing_factor)
        assert budget.room() == march["voyage_day"][0]

    run(body())


def test_the_day_row_is_paced_from_the_months_committed_spend(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await settle(conn, call(Stage.RERANK, 50_000_000, MID - timedelta(days=1)), CONFIG, PRICES)  # $1.00
            await read_budget(conn, CONFIG, MID)
            stored = await rows(conn, MID)
        assert stored["voyage_day"][0] == day_cap(11_000_000, 1_000_000, 22, CONFIG.pacing_factor) == 681_818

    run(body())


def test_a_cap_change_during_the_day_adds_back_the_days_committed_amount(db: Database, tmp_path: Path) -> None:
    """AC-7 and AC-11: a changed ``voyage_month`` in quotas.toml reaches the rows at the next read and moves ``room``;
    the day is re-paced with today's committed amount added back (§10.4)."""
    text = QUOTAS_FILE.read_text().replace("voyage_month = 11", "voyage_month = 15")
    changed_file = tmp_path / "quotas.toml"
    changed_file.write_text(text)
    changed = BudgetConfig.from_quotas(load_quotas(changed_file))
    assert changed.voyage_month == 15_000_000

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await settle(conn, call(Stage.RERANK, 50_000_000, MID - timedelta(days=1)), CONFIG, PRICES)  # yesterday $1
            before = await read_budget(conn, CONFIG, MID)
            await settle(conn, call(Stage.RERANK, 10_000_000, MID), CONFIG, PRICES)  # today $0.20
            after = await read_budget(conn, changed, MID)
            stored = await rows(conn, MID)
        assert stored["voyage_month"] == (15_000_000, 1_200_000)
        # the month's terms are those of the start of the day: 1,200,000 - today's 200,000
        assert stored["voyage_day"][0] == day_cap(15_000_000, 1_000_000, 22, CONFIG.pacing_factor) == 954_545
        assert before.room() == 681_818 and after.room() == 954_545 - 200_000

    run(body())


def test_an_open_backfill_leaves_the_days_committed_amount_unchanged(db: Database) -> None:
    """AC-7: a document batch of an open backfill commits to voyage_month and variable_month only."""

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await settle(conn, call(Stage.DOCUMENT_EMBEDDING, 5_000_000, MID, backfill=True), CONFIG, PRICES)
            await settle(conn, call(Stage.DOCUMENT_EMBEDDING, 1_000_000, MID), CONFIG, PRICES)
            stored = await rows(conn, MID)
            budgets = await (await conn.execute("SELECT budgets FROM spend_calls ORDER BY input_tokens")).fetchall()
        assert stored["voyage_day"][1] == 20_000  # the live batch only
        assert stored["voyage_month"][1] == stored["variable_month"][1] == 120_000
        assert budgets == [(["variable_month", "voyage_day", "voyage_month"],), (["variable_month", "voyage_month"],)]

    run(body())


def test_the_budget_boundary_walk_through_the_three_stages(db: Database) -> None:
    """AC-6 (REQ-C2-16): as spend fills the day, rerank stops first (below the reserve), then query embedding (below
    $0.002), then the document queue (below its batch's estimate); the embedding reserve keeps the queue running."""

    async def stages(conn: psycopg.AsyncConnection[Any]) -> tuple[bool, bool, bool]:
        b = await read_budget(conn, CONFIG, MID)
        return (
            b.allows(Stage.RERANK),
            b.allows(Stage.QUERY_EMBEDDING),
            b.allows(Stage.DOCUMENT_EMBEDDING, estimated_cost=1_000),
        )

    async def spend_to(conn: psycopg.AsyncConnection[Any], left: int) -> None:
        b = await read_budget(conn, CONFIG, MID)
        tokens = (b.room() - left) * 50  # 0.02 µUSD a token
        await settle(conn, call(Stage.RERANK, tokens, MID), CONFIG, PRICES)
        assert (await read_budget(conn, CONFIG, MID)).room() == left

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            assert await stages(conn) == (True, True, True)
            await spend_to(conn, CONFIG.embedding_reserve)
            assert await stages(conn) == (True, True, True)
            await spend_to(conn, CONFIG.embedding_reserve - 1)
            assert await stages(conn) == (False, True, True)  # rerank first; the reserve holds for the queue
            await spend_to(conn, QUERY_EMBEDDING_FLOOR - 1)
            assert await stages(conn) == (False, False, True)
            await spend_to(conn, 999)
            assert await stages(conn) == (False, False, False)

    run(body())


def test_a_call_is_recorded_once_and_its_cost_rounded_up(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            c = call(Stage.QUERY_EMBEDDING, 51, MID, account_id=UUID(int=7), key_id=UUID(int=8))
            assert await settle(conn, c, CONFIG, PRICES) == 2  # ceil(51 x 0.02)
            assert await settle(conn, c, CONFIG, PRICES) is None  # a retried write applies once
            stored = await rows(conn, MID)
            row = await (
                await conn.execute(
                    "SELECT provider::text, feature::text, state::text, reserved_micro_usd, settled_micro_usd, "
                    "input_tokens, model, account_id, key_id, document_ids, settled_at = created_at FROM spend_calls"
                )
            ).fetchall()
        assert stored["voyage_day"][1] == stored["voyage_month"][1] == stored["variable_month"][1] == 2
        assert row == [
            ("voyage", "embed_query", "settled", 0, 2, 51, "voyage-4-lite", UUID(int=7), UUID(int=8), [], True)
        ]

    run(body())


def test_only_document_batches_draw_down_the_free_tokens(db: Database) -> None:
    """§4.12: cost accrues only past the free allowance; queries and reranks are charged from the first token."""

    async def free(conn: psycopg.AsyncConnection[Any]) -> int:
        row = await (
            await conn.execute("SELECT value FROM instance_state WHERE key = 'voyage_free_tokens_remaining'")
        ).fetchone()
        return int(row[0]) if row else -1

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            assert await settle(conn, call(Stage.DOCUMENT_EMBEDDING, 100, MID), CONFIG, PRICES) == 2  # missing: 0
            await conn.execute(
                "INSERT INTO instance_state (key, value) VALUES ('voyage_free_tokens_remaining', '1000')"
            )
            assert await settle(conn, call(Stage.DOCUMENT_EMBEDDING, 600, MID), CONFIG, PRICES) == 0
            assert await free(conn) == 400
            assert await settle(conn, call(Stage.QUERY_EMBEDDING, 100, MID), CONFIG, PRICES) == 2
            assert await free(conn) == 400
            assert await settle(conn, call(Stage.DOCUMENT_EMBEDDING, 650, MID), CONFIG, PRICES) == 5  # 250 billable
            assert await free(conn) == 0

    run(body())


def test_an_orphaned_call_is_recorded_and_charged_at_its_estimate(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await settle(conn, call(Stage.QUERY_EMBEDDING, 500, MID, orphaned=True), CONFIG, PRICES)
            got = await (await conn.execute("SELECT state::text, settled_micro_usd FROM spend_calls")).fetchall()
        assert got == [("orphaned", 10)]

    run(body())


@asynccontextmanager
async def broken() -> AsyncIterator[psycopg.AsyncConnection[Any]]:
    raise psycopg.OperationalError("the ledger database is unreachable")
    yield  # pragma: no cover


def test_a_lost_ledger_write_closes_the_line_until_the_retry_writes_it(db: Database) -> None:
    """AC-6 (§5.11.2): the next search makes no Voyage call and carries its notice; the kept row is written by the
    retry and the line opens again."""
    fake = FakeVoyage()

    async def body() -> None:
        await record_opt_out(db.dsn)
        dsn = as_worker(db.dsn)
        healthy = [False]

        @asynccontextmanager
        async def flaky() -> AsyncIterator[psycopg.AsyncConnection[Any]]:
            if not healthy[0]:
                async with broken() as conn:
                    yield conn
            async with await connect(dsn) as conn:
                yield conn

        ledger = SpendLedger(CONFIG, PRICES, retry_interval=0.05)
        embedder = QueryEmbedder(lambda: fake)
        async with await connect(dsn) as conn:
            first = await embedder.embed("harbor ferry", await prepare(conn, CONFIG, line_closed=ledger.closed))
        assert first.vector is not None
        assert not await ledger.record(flaky, first.calls)
        assert ledger.closed
        async with await connect(dsn) as conn:
            second = await embedder.embed("river ferry", await prepare(conn, CONFIG, line_closed=ledger.closed))
        assert second.degraded == Degraded("budget") and len(fake.calls_to("embed")) == 1
        healthy[0] = True
        for _ in range(100):
            if not ledger.closed:
                break
            await asyncio.sleep(0.02)
        assert not ledger.closed
        async with await connect(dsn) as conn:
            n = await (await conn.execute("SELECT count(*), sum(input_tokens) FROM spend_calls")).fetchone()
            third = await embedder.embed("river ferry", await prepare(conn, CONFIG, line_closed=ledger.closed))
        assert n == (1, fake.token_counts[0])
        assert third.vector is not None and len(fake.calls_to("embed")) == 2
        await ledger.aclose()

    run(body())


def test_two_flushes_at_once_write_every_kept_row_once(db: Database) -> None:
    """The request path and the retry task flush the same queue: each row is written once and none is dropped."""

    async def body() -> None:
        dsn = as_worker(db.dsn)

        @asynccontextmanager
        async def ok() -> AsyncIterator[psycopg.AsyncConnection[Any]]:
            async with await connect(dsn) as conn:
                yield conn

        ledger = SpendLedger(CONFIG, PRICES, retry_interval=3600)
        assert not await ledger.record(broken, [call(Stage.QUERY_EMBEDDING, 10, MID)])
        later = [call(Stage.QUERY_EMBEDDING, 10 + i, MID) for i in range(1, 6)]
        ledger._pending.extend(later)
        results = await asyncio.gather(*(ledger.flush(ok) for _ in range(4)))
        assert all(results) and not ledger.closed
        async with await connect(db.dsn) as conn:
            got = await (await conn.execute("SELECT count(*), sum(input_tokens) FROM spend_calls")).fetchone()
        assert got == (6, 10 + sum(c.tokens for c in later))
        await ledger.aclose()

    run(body())


def test_a_cut_variable_month_is_never_raised_by_configuration(db: Database) -> None:
    """§10.5 (REQ-D2-12, REQ-F3-06): the capper's cut holds for the month; a read re-applies only a lower cap."""

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await read_budget(conn, CONFIG, MID)
            await conn.execute(
                "UPDATE spend_budgets SET cap_micro_usd = 22930000 "
                "WHERE budget = 'variable_month' AND period_start = %s",
                [MID.date().replace(day=1)],
            )
            budget = await read_budget(conn, CONFIG, MID)
            await pace(conn, CONFIG, MID)
            assert (await rows(conn, MID))["variable_month"][0] == 22_930_000
        assert budget.rows["variable_month"].cap == 22_930_000

    run(body())


def test_a_free_token_value_that_is_not_a_whole_number_is_left_as_stored(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(
                "INSERT INTO instance_state (key, value) VALUES ('voyage_free_tokens_remaining', '\"200000000\"')"
            )
            cost = await settle(conn, call(Stage.DOCUMENT_EMBEDDING, 1000, MID), CONFIG, PRICES)
            value = await (
                await conn.execute("SELECT value FROM instance_state WHERE key = 'voyage_free_tokens_remaining'")
            ).fetchone()
        assert cost == 20 and value == ("200000000",)  # charged in full (errs high); the operator's value untouched

    run(body())


def test_ledger_sums_equal_the_fakes_tokens(db: Database) -> None:
    """AC-6: every query embedding the fake answered is one settled row with its reported tokens."""
    fake = FakeVoyage()
    queries = ["harbor ferry", "river ferry", "harbor  ferry", "school board vote", "storm warning"]

    async def body() -> None:
        await record_opt_out(db.dsn)
        dsn = as_worker(db.dsn)
        ledger = SpendLedger(CONFIG, PRICES)
        embedder = QueryEmbedder(lambda: fake)
        for q in queries:
            async with await connect(dsn) as conn:
                out = await embedder.embed(q, await prepare(conn, CONFIG))
            assert await ledger.record(lambda: _conn(dsn), out.calls)
        async with await connect(dsn) as conn:
            got = await (await conn.execute("SELECT count(*), sum(input_tokens) FROM spend_calls")).fetchone()
        assert got == (len(fake.calls_to("embed")), sum(fake.token_counts)) == (4, sum(fake.token_counts))

    run(body())


@asynccontextmanager
async def _conn(dsn: str) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
    async with await connect(dsn) as conn:
        yield conn


def test_the_rows_are_created_by_the_api_and_worker_roles(db: Database) -> None:
    """Both roles create and settle (0002's grants); no reservation column moves for Voyage."""

    async def body() -> None:
        for role in ("es_api", "es_worker"):
            async with await connect(make_conninfo(db.dsn, user=role)) as conn:
                await settle(conn, call(Stage.QUERY_EMBEDDING, 50, MID), CONFIG, PRICES)
        async with await connect(db.dsn) as conn:
            got = await (await conn.execute("SELECT sum(reserved_micro_usd), count(*) FROM spend_budgets")).fetchone()
        assert got == (0, 3)

    run(body())


@pytest.mark.parametrize("at", [DAY1, datetime(2027, 3, 31, 23, 59, tzinfo=UTC)])
def test_budget_pacing_creates_todays_rows(db: Database, at: datetime) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            paced = await pace(conn, CONFIG, at)
        assert set(paced) == {"voyage_day", "voyage_month", "variable_month"}
        assert paced["voyage_day"].period_start == at.date() and paced["voyage_month"].period_start == date(2027, 3, 1)

    run(body())
