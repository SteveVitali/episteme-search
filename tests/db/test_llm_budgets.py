"""Claude's budgets on Postgres (M3.4 AC2, AC3, AC6 and ``call_claude``'s leg of AC4; REQ-C4-20, REQ-C4-21, REQ-B1-28,
REQ-F3-05; spec Part 06 §6.10, Part 10 §10.4, §10.5, Part 03 §3.8.1).

Clock fixtures: the pacing functions and the feature state take their instant from ``es.clock``, so a month is crossed
without moving the database clock (I-12). A reservation reads the database clock, so its tests seed the current UTC
periods and compute what they expect from them."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from typing import Any, cast
from uuid import UUID

import pytest
from psycopg.types.json import Jsonb

from es.api.problems import ProblemError
from es.api.services import production_services
from es.clock import FakeClock
from es.config.llm import load_llm
from es.config.prices import load_prices
from es.config.settings import Settings
from es.llm import spend
from es.llm.suspension import BudgetSuspension, Suspension, standard_worst_case
from es.search.budget import LLM, VOYAGE, BudgetConfig, Stage, VoyageCall, pace, read_budget, read_rows, settle
from es.worker.kinds import REGISTRY as KINDS
from es.worker.pacing import pace_all
from tests.db.jobs import connect
from tests.db.test_metering import World, world
from tests.fakes.claude import FakeClaude
from tests.fakes.voyage import FakeVoyage
from tests.support.api import assert_problem
from tests.support.claude import away_from_midnight, budget_rows, context, open_claude, seed_budgets, send, spend_rows
from tests.support.claude import summary_request as one_summary
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, run
from tests.support.search import DsnConnections, as_api, search_services
from tests.support.shell import owner

_ = world
CONFIG = BudgetConfig.from_quotas()
# §6.9's standard worst cases at the shipped prompt (version 2, S 972); version 1's were 96,929 and 47,045
ASK, SUMMARY = 96_972, 47_260
FITTED = 47_045  # `send()`'s reservation: `fitted()`, a summary at prompt version 1 and N = 4,029 (§6.9)
BETWEEN = 60_000
MONTH = 20_000_000
MID = datetime(2027, 3, 10, 12, tzinfo=UTC)  # synthetic instants: 22 days of March are left, today counted
MIDNIGHT = datetime(2027, 3, 11, tzinfo=UTC)
APRIL = datetime(2027, 4, 1, tzinfo=UTC)


def put(db: Database, budget: str, start: date, cap: int, *, committed: int = 0, reserved: int = 0) -> None:
    """One budget row as given, replacing one that is there."""
    owner(db, "DELETE FROM spend_budgets WHERE budget = %s AND period_start = %s", [budget, start])
    owner(
        db,
        "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, committed_micro_usd, reserved_micro_usd) "
        "VALUES (%s, %s, %s, %s, %s)",
        [budget, start, cap, committed, reserved],
    )


def cap_of(db: Database, budget: str, start: date) -> int:
    return int(owner(db, "SELECT cap_micro_usd FROM spend_budgets WHERE budget = %s AND period_start = %s",
                     [budget, start])[0][0])  # fmt: skip


def put_block(db: Database, value: Any) -> None:
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('llm_vendor_block', %s) "
              "ON CONFLICT (key) DO UPDATE SET value = excluded.value", [Jsonb(value)])  # fmt: skip


def stored_block(db: Database) -> Any:
    return (owner(db, "SELECT value FROM instance_state WHERE key = 'llm_vendor_block'") or [(None,)])[0][0]


def pace_at(db: Database, at: datetime, config: BudgetConfig = CONFIG) -> None:
    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            await pace_all(conn, config, at)

    run(body())


# ---- AC2 (REQ-C4-20): the formula, the month's turn, a cap change -----------------------------------------------


def test_the_day_is_paced_at_midnight_from_what_the_month_has_left(db: Database) -> None:
    """``floor(1.5 x (llm_month.cap - committed - reserved) / days_left)``: on the 10th of a 31-day month, on the last
    day of February, and on the next day with a new month's rows; February's rows stay as they ended."""
    put(db, "llm_month", date(2027, 2, 1), MONTH, committed=12_000_000, reserved=1_000_000)
    pace_at(db, datetime(2027, 2, 28, tzinfo=UTC))
    assert cap_of(db, "llm_day", date(2027, 2, 28)) == 10_500_000  # 1.5 x 7,000,000 / 1
    pace_at(db, datetime(2027, 3, 1, tzinfo=UTC))
    assert (
        cap_of(db, "llm_month", date(2027, 3, 1)) == MONTH
        and cap_of(db, "variable_month", date(2027, 3, 1)) == 31_000_000
    )
    assert cap_of(db, "llm_day", date(2027, 3, 1)) == 967_741  # 1.5 x 20,000,000 / 31
    owner(db, "UPDATE spend_budgets SET committed_micro_usd = 3000000, reserved_micro_usd = 500000 "
              "WHERE budget = 'llm_month' AND period_start = '2027-03-01'")  # fmt: skip
    pace_at(db, datetime(2027, 3, 10, tzinfo=UTC))
    assert cap_of(db, "llm_day", date(2027, 3, 10)) == 1_125_000  # 1.5 x 16,500,000 / 22
    assert owner(db, "SELECT budget, cap_micro_usd, committed_micro_usd, reserved_micro_usd FROM spend_budgets "
                     "WHERE period_start = '2027-02-01' AND budget = 'llm_month'") == [
        ("llm_month", MONTH, 12_000_000, 1_000_000)]  # fmt: skip


def test_a_month_already_over_its_cap_paces_the_day_to_zero(db: Database) -> None:
    put(db, "llm_month", date(2027, 3, 1), MONTH, committed=MONTH, reserved=1)
    pace_at(db, MID)
    assert cap_of(db, "llm_day", MID.date()) == 0


@pytest.mark.parametrize("by", ["job", "reader"])
def test_a_cap_change_during_the_day_adds_back_todays_committed_and_reserved(db: Database, by: str) -> None:
    """The month's terms are those of the start of the day: 4,000,000 used, less today's 500,000. The job and the first
    reader of the changed configuration apply the same function; with no change the day's cap stays as it was."""
    put(db, "llm_month", date(2027, 3, 1), MONTH, committed=3_000_000, reserved=1_000_000)
    put(db, "llm_day", MID.date(), 1_234_567, committed=400_000, reserved=100_000)
    pace_at(db, MID)
    assert cap_of(db, "llm_day", MID.date()) == 1_234_567
    changed = replace(CONFIG, llm_month=15_000_000)
    if by == "job":
        pace_at(db, MID, changed)
    else:

        async def body() -> None:
            async with await connect(as_api(db.dsn)) as conn:
                rows = await read_rows(conn, changed, MID, LLM)
                assert rows["llm_day"].left == 784_090 - 500_000

        run(body())
    assert cap_of(db, "llm_month", date(2027, 3, 1)) == 15_000_000
    assert cap_of(db, "llm_day", MID.date()) == 784_090  # floor(1.5 x (15,000,000 - 3,500,000) / 22)


def test_the_pacing_job_creates_both_vendors_rows_for_the_database_role_it_runs_as(db: Database) -> None:
    """00:00 UTC daily; one run writes the five rows and clears a vendor block of an earlier month."""
    kind = KINDS.get("budget_pacing")
    assert kind is not None and kind.schedule is not None
    assert (kind.schedule.every, kind.schedule.offset) == (timedelta(days=1), timedelta(0))
    put_block(db, "2026-01-31T23:59:59+00:00")

    async def body() -> None:
        await away_from_midnight()
        async with job(as_worker(db.dsn), "budget_pacing", "budget_pacing") as ctx:
            await kind.handler(ctx)

    run(body())
    rows = {r[0]: r[1] for r in owner(db, "SELECT budget, period_start FROM spend_budgets")}
    today = datetime.now(UTC).date()
    assert rows == {"llm_day": today, "voyage_day": today} | dict.fromkeys(
        ("llm_month", "voyage_month", "variable_month"), today.replace(day=1)
    )
    assert stored_block(db) is None


def _today_cap(used: int = 0) -> int:
    today = datetime.now(UTC).date()
    left = ((today.replace(day=28) + timedelta(days=4)).replace(day=1) - today).days
    return math.floor(Fraction(3, 2) * (MONTH - used) / left)


def _reservation(n: int) -> spend.SpendCall:
    return spend.SpendCall(UUID(int=n), "summary", "claude-opus-5-5", "low", 1, (), None, None, None, None)


def test_the_first_reservation_of_a_period_creates_its_rows_with_the_same_formula(db: Database) -> None:
    """§6.9 step 1: every row missing, then only the day's (as at 00:00Z before the job has run, with spend in the
    month), then a changed cap: each is applied by the reservation that meets it."""

    async def reserve(n: int, config: BudgetConfig = CONFIG) -> None:
        async with await connect(as_api(db.dsn)) as conn:
            await spend.reserve(conn, _reservation(n), SUMMARY, config)

    run(away_from_midnight())
    today = datetime.now(UTC).date()
    month = today.replace(day=1)
    run(reserve(1))
    assert cap_of(db, "llm_month", month) == MONTH and cap_of(db, "variable_month", month) == 31_000_000
    assert cap_of(db, "llm_day", today) == _today_cap()
    assert run(budget_rows(db.dsn)) == dict.fromkeys(spend.BUDGETS, (SUMMARY, 0))
    owner(db, "DELETE FROM spend_budgets WHERE budget = 'llm_day'")
    owner(db, "UPDATE spend_budgets SET committed_micro_usd = 2000000 WHERE budget = 'llm_month'")
    run(reserve(2))
    assert cap_of(db, "llm_day", today) == _today_cap(2_000_000 + SUMMARY)
    run(reserve(3, replace(CONFIG, llm_month=30_000_000)))
    assert cap_of(db, "llm_month", month) == 30_000_000


# ---- AC2: what a failed reservation answers -----------------------------------------------------------------------


NOON = datetime(2026, 12, 15, 12, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("rows", "at", "reset"),
    [
        ({"llm_day"}, NOON, datetime(2026, 12, 16, tzinfo=UTC)),
        ({"llm_month"}, NOON, datetime(2027, 1, 1, tzinfo=UTC)),
        ({"variable_month"}, NOON, datetime(2027, 1, 1, tzinfo=UTC)),
        ({"llm_vendor_block"}, NOON, datetime(2027, 1, 1, tzinfo=UTC)),
        ({"llm_day", "llm_month"}, NOON, datetime(2027, 1, 1, tzinfo=UTC)),
        ({"llm_day", "llm_vendor_block"}, NOON, datetime(2027, 1, 1, tzinfo=UTC)),
        ({"llm_day"}, datetime(2027, 1, 31, 23, 59, 59, tzinfo=UTC), datetime(2027, 2, 1, tzinfo=UTC)),
        ({"llm_month"}, datetime(2027, 1, 31, 23, 59, 59, tzinfo=UTC), datetime(2027, 2, 1, tzinfo=UTC)),
    ],
)
def test_the_reset_of_each_refusal(rows: set[str], at: datetime, reset: datetime) -> None:
    """§6.10's "Shut-off" table; when several refuse, the latest of their resets."""
    problem = spend.budget_exhausted(rows, at)
    assert (problem.spec.slug, problem.status) == ("llm-budget-exhausted", 503)
    assert problem.extensions["quota_reset"] == reset
    assert problem.extensions["retry_after"] == math.ceil((reset - at).total_seconds())


@pytest.mark.parametrize("refusing", [*spend.BUDGETS, "llm_vendor_block"])
def test_a_failed_reservation_on_each_row_and_under_the_block_shuts_generation_off(db: Database, refusing: str) -> None:
    """503 ``llm-budget-exhausted`` with §6.10's reset, nothing reserved and nothing sent."""
    caps = {} if refusing == "llm_vendor_block" else {refusing: FITTED - 1}
    fake = FakeClaude()

    async def body() -> ProblemError:
        await seed_budgets(db.dsn, caps)
        if not caps:
            async with await connect(as_api(db.dsn)) as conn:
                await spend.set_vendor_block(conn, "usage_limit_reached")
        with pytest.raises(ProblemError) as refused:
            await send(open_claude(db.dsn, fake, caps))
        return refused.value

    problem = run(body())
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    month = (midnight.replace(day=1) + timedelta(days=32)).replace(day=1)
    assert (problem.spec.slug, problem.status) == ("llm-budget-exhausted", 503)
    assert problem.extensions["quota_reset"] == (midnight + timedelta(days=1) if refusing == "llm_day" else month)
    assert problem.headers["Retry-After"] == str(problem.extensions["retry_after"])
    assert fake.calls == [] and run(spend_rows(db.dsn)) == []
    assert run(budget_rows(db.dsn)) == dict.fromkeys(spend.BUDGETS, (0, 0))


@pytest.mark.parametrize("llm_month", [0, 2_000])
def test_call_claude_refuses_a_count_and_a_message_with_no_provider_call_at_a_zero_budget(
    db: Database, llm_month: int
) -> None:
    """AC4 (REQ-B1-28): no seeded row at all; the configuration alone shuts Claude off, ``count_tokens`` included."""
    fake = FakeClaude()

    async def body() -> None:
        claude = open_claude(db.dsn, fake, {"llm_month": llm_month})
        for attempt in (send(claude), claude.counter(context())(one_summary())):
            with pytest.raises(ProblemError) as refused:
                await attempt
            assert refused.value.spec.slug == "llm-budget-exhausted"

    run(body())
    assert fake.calls == [] and run(spend_rows(db.dsn)) == []


# ---- the vendor block's month (REQ-C4-21) --------------------------------------------------------------------------


def test_a_block_of_an_earlier_month_stops_nothing_and_the_next_months_job_deletes_it(db: Database) -> None:
    """Set on 31 March: the job of that day leaves it, the job of 1 April deletes it; before that job has run, it
    already refuses nothing."""
    put_block(db, "2027-03-31T23:59:59.5+00:00")
    pace_at(db, datetime(2027, 3, 31, 23, 59, 59, tzinfo=UTC))
    assert stored_block(db) is not None
    pace_at(db, APRIL)
    assert stored_block(db) is None
    put_block(db, "2026-01-31T23:59:59+00:00")  # an earlier month by the database clock too

    async def body() -> None:
        await seed_budgets(db.dsn)
        await send(open_claude(db.dsn, FakeClaude()))

    run(body())
    assert [r["state"] for r in run(spend_rows(db.dsn))] == ["settled"]


def test_a_block_set_again_while_the_job_clears_the_old_one_stays(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_block(db, "2027-04-01T00:00:01+00:00")  # what a refusal wrote after the job had read March's value

    async def stale(_: Any) -> str:
        return "2027-03-20T10:00:00+00:00"

    monkeypatch.setattr(spend, "read_vendor_block", stale)
    pace_at(db, APRIL)
    assert stored_block(db) == "2027-04-01T00:00:01+00:00"


@pytest.mark.parametrize("value", [True, "until further notice", "2027-03-01", 7, {"at": "2027-03-01"}])
def test_a_block_that_is_not_a_time_holds_until_it_is_cleared_by_hand(value: Any) -> None:
    assert spend.block_in_force(value, APRIL)
    assert not spend.block_in_force(None, APRIL)


# ---- AC3 (REQ-C4-21): the feature state ----------------------------------------------------------------------------


def state_of(db: Database, at: datetime | FakeClock, config: BudgetConfig = CONFIG) -> tuple[Suspension, Suspension]:
    """(Ask's state, summaries' state), read as ``es_api``."""
    clock = at if isinstance(at, FakeClock) else FakeClock(at)
    suspension = BudgetSuspension(DsnConnections(as_api(db.dsn)).connection, config, clock=clock)

    async def body() -> tuple[Suspension, Suspension]:
        return await suspension.state("ask"), await suspension.state("summary")

    found: tuple[Suspension, Suspension] = run(body())
    return found


def headroom(db: Database, row: str, left: int, reserved: int = 0) -> None:
    """March 2027's rows with plenty left, and ``left`` on ``row``."""
    caps = {"llm_day": 1_000_000, "llm_month": MONTH, "variable_month": 31_000_000}
    for budget, cap in caps.items():
        start = MID.date() if budget == "llm_day" else date(2027, 3, 1)
        short = budget == row
        put(db, budget, start, cap, committed=cap - left - reserved if short else 0, reserved=reserved if short else 0)


AVAILABLE = Suspension("available")


def test_the_standard_worst_cases_come_from_configuration() -> None:
    settings, prices = load_llm(), load_prices()
    assert standard_worst_case("ask", settings, prices) == ASK
    assert standard_worst_case("summary", settings, prices) == SUMMARY
    route = settings.routes["summary"]
    longer = replace(
        settings, routes={**settings.routes, "summary": replace(route, max_tokens=route.max_tokens + 1_000)}
    )
    per_thousand = math.ceil(prices.claude(settings.model).output * 1_000)
    assert standard_worst_case("summary", longer, prices) == SUMMARY + per_thousand


@pytest.mark.parametrize(("row", "reset"), [("llm_day", MIDNIGHT), ("llm_month", APRIL), ("variable_month", APRIL)])
def test_between_the_two_worst_cases_on_any_row_ask_is_suspended_and_summaries_are_not(
    db: Database, row: str, reset: datetime
) -> None:
    """Both edges are exact, and a reserved amount counts like a committed one."""
    suspended = Suspension("suspended", reset)
    for left, reserved, expected in (
        (ASK, 0, (AVAILABLE, AVAILABLE)),
        (ASK - 1, 0, (suspended, AVAILABLE)),
        (BETWEEN, 50_000, (suspended, AVAILABLE)),
        (SUMMARY, 0, (suspended, AVAILABLE)),
        (SUMMARY - 1, 0, (suspended, suspended)),
    ):
        headroom(db, row, left, reserved)
        assert state_of(db, MID) == expected, left


def test_the_vendor_block_suspends_both_until_the_next_month(db: Database) -> None:
    put_block(db, "2027-03-02T08:00:00+00:00")
    assert state_of(db, MID) == (Suspension("suspended", APRIL),) * 2
    headroom(db, "llm_day", 0)
    assert state_of(db, MID) == (Suspension("suspended", APRIL),) * 2  # the later of the two resets
    assert state_of(db, APRIL) == (AVAILABLE, AVAILABLE)  # the job has not run


def test_the_state_resumes_by_itself_when_the_period_turns(db: Database) -> None:
    """The day's row alone: suspended to the last second of the day, available at 00:00Z. The month's: every later day
    of the month is suspended too, and the first of the next is not. No job runs in between."""
    headroom(db, "llm_day", 0)
    clock = FakeClock(MIDNIGHT - timedelta(seconds=1))
    assert [s.status for s in state_of(db, clock)] == ["suspended", "suspended"]
    clock.advance(timedelta(seconds=1))
    assert state_of(db, clock) == (AVAILABLE, AVAILABLE)
    headroom(db, "llm_month", SUMMARY - 1)
    clock.travel_to(datetime(2027, 3, 31, 23, 59, 59, tzinfo=UTC))
    assert state_of(db, clock) == (Suspension("suspended", APRIL),) * 2
    clock.advance(timedelta(seconds=1))
    assert state_of(db, clock) == (AVAILABLE, AVAILABLE)


def test_ep15_renders_the_state_and_is_503_when_it_cannot_be_read(world: World) -> None:
    """EP-15 with the product's provider: Ask ``suspended`` with ``resumes_at``, summaries ``available``."""
    w, services = world, world.app.state.es.services
    headroom(w.db, "llm_day", BETWEEN)
    connections = DsnConnections(as_api(w.db.dsn))
    services.llm_suspension = BudgetSuspension(connections.connection, CONFIG, clock=FakeClock(MID))
    assert w.get("/v1/usage").json()["data"]["llm_features"] == {
        "ask": {"status": "suspended", "resumes_at": "2027-03-11T00:00:00Z"},
        "summary": {"status": "available", "resumes_at": None},
    }
    owner(w.db, "REVOKE SELECT ON spend_budgets FROM es_api")
    assert_problem(w.get("/v1/usage"), "service-unavailable")


def test_production_gives_ep15_the_state_its_claude_client_follows() -> None:
    services = production_services(
        cast(Any, DsnConnections("")), Settings("postgresql://x@127.0.0.1/es", mode="production")
    )
    assert services.claude is not None and isinstance(services.llm_suspension, BudgetSuspension)
    assert services.llm_suspension is services.claude.suspension


# ---- AC6 (REQ-F3-05): twice the rerank traffic -----------------------------------------------------------------------

PAGES = 92  # one recorded call stands for 92 reranked first pages of 13,400 tokens (output.md §7.1)
PAGES_A_DAY = 2 * 920  # output.md's design point, doubled


def test_twice_the_rerank_traffic_skips_rerank_first_and_never_lowers_claudes_budget(world: World) -> None:
    """A month on a budget clock. Every day refuses rerank on some pages, and rerank is always refused before anything
    else: query embedding and the document queue are short only in the last days, when ``voyage_month`` itself is
    nearly spent. ``llm_month`` and each ``llm_day`` keep the caps of a month without Voyage spend, and
    ``variable_month`` always leaves room for all of ``llm_month``. At an instant when rerank is refused, a real search
    answers 200 with ``rerank-skipped`` reason ``budget``, and both LLM features are available."""
    w, prices = world, load_prices()
    start = datetime(2027, 3, 1, tzinfo=UTC)
    numbers = iter(range(1, 10**6))
    skipped_at: list[datetime] = []
    others_refused_at: set[datetime] = set()

    async def spend_on(conn: Any, stage: Stage, tokens: int, at: datetime) -> None:
        model = "rerank-3-lite" if stage is Stage.RERANK else "voyage-4-lite"
        await settle(conn, VoyageCall(UUID(int=next(numbers)), stage, model, tokens, at), CONFIG, prices)

    async def spend_until(instants: Iterator[datetime], until: Callable[[datetime], bool] = lambda _: False) -> None:
        async with await connect(w.db.dsn) as conn:
            for at in instants:
                if at.hour == 0:
                    await pace_all(conn, CONFIG, at)
                budget = await read_budget(conn, CONFIG, at)
                if not budget.allows(Stage.QUERY_EMBEDDING):
                    others_refused_at.add(at)
                if budget.allows(Stage.RERANK):
                    await spend_on(conn, Stage.RERANK, PAGES * 13_400, at)
                else:
                    skipped_at.append(at)
                    if until(at):
                        return
                if (await read_budget(conn, CONFIG, at)).allows(Stage.DOCUMENT_EMBEDDING, estimated_cost=4_100):
                    await spend_on(conn, Stage.DOCUMENT_EMBEDDING, 205_000, at)  # 82,000 µUSD of documents a day
                else:
                    others_refused_at.add(at)

    month = iter([start + timedelta(days=d, hours=h) for d in range(31) for h in range(PAGES_A_DAY // PAGES)])
    run(spend_until(month, lambda at: at.day == 15))
    at, rerank = skipped_at[-1], FakeVoyage()
    w.app.state.es.services = search_services(w.db.dsn, clock=FakeClock(at), rerank=rerank)
    response = w.search()
    assert response.status_code == 200, response.text
    notices = {n["code"]: n["details"] for n in response.json()["notices"]}
    assert notices["rerank-skipped"] == {"reason": "budget"} and rerank.calls_to("rerank") == []
    assert "retrieval-degraded" not in notices
    assert state_of(w.db, at) == (AVAILABLE, AVAILABLE)

    run(spend_until(month))
    assert {at.date() for at in skipped_at} == {(start + timedelta(days=d)).date() for d in range(31)}
    assert others_refused_at < set(skipped_at) and min(others_refused_at).day >= 28
    llm = owner(w.db, "SELECT budget, period_start, cap_micro_usd FROM spend_budgets WHERE budget LIKE 'llm%' "
                      "ORDER BY budget, period_start")  # fmt: skip
    days = [("llm_day", (start + timedelta(days=d)).date(), math.floor(Fraction(3, 2) * MONTH / (31 - d)))
            for d in range(31)]  # fmt: skip
    assert llm == [*days, ("llm_month", date(2027, 3, 1), MONTH)]
    [(room,)] = owner(
        w.db, "SELECT cap_micro_usd - committed_micro_usd FROM spend_budgets WHERE budget = 'variable_month'"
    )
    assert room >= MONTH


def test_pacing_one_vendor_never_touches_the_others_rows(db: Database) -> None:
    async def body() -> None:
        async with await connect(as_api(db.dsn)) as conn:
            assert set(await pace(conn, CONFIG, MID, VOYAGE)) == set(VOYAGE.budgets)
            rows = {r[0] for r in owner(db, "SELECT budget FROM spend_budgets")}
            assert rows == {"voyage_day", "voyage_month", "variable_month"}
            await pace(conn, replace(CONFIG, llm_month=1_000_000), MID, LLM)
            await pace(conn, replace(CONFIG, voyage_month=1_000_000), MID, VOYAGE)
        assert cap_of(db, "llm_day", MID.date()) == 68_181  # floor(1.5 x 1,000,000 / 22), set by its own line

    run(body())
