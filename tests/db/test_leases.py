"""The leases of ``inflight_leases`` (M3.6 AC4, AC9; REQ-C4-13, REQ-C4-19; spec Part 06 §6.7, Part 03 §3.6.1): one Ask
and one summary an account, a fixed number of Claude streams, what lapses and what is freed. The HTTP legs run the
whole admission chain; the summary route's are ``test_summary_endpoint.py``'s."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest

from es.api.problems import ProblemError
from es.clock import FakeClock
from es.llm.leases import SLOTS, Lease, Leases
from es.llm.limits import load_limits
from es.search.frozen import expire_short
from es.shell.closing import Closing
from tests.db.test_metering import counters, events
from tests.support.api import assert_problem
from tests.support.ask import AskWorld, ask_world, reply
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, run
from tests.support.search import DsnConnections, as_api
from tests.support.shell import db_now, owner

GOOD = "A boat sails. [D1]"
ACCOUNT, OTHER = uuid4(), uuid4()


def leases(db: Database, **changes: Any) -> Leases:
    return Leases(DsnConnections(as_api(db.dsn)).connection, replace(load_limits(), **changes), Closing())


def rows(db: Database) -> set[tuple[str, UUID, UUID]]:
    return {(r[0], r[1], r[2]) for r in owner(db, "SELECT kind, subject, holder_turn_id FROM inflight_leases")}


def lapse(db: Database) -> None:
    """Every lease's holder died long ago (the database clock is never moved: the rows are aged)."""
    owner(db, "UPDATE inflight_leases SET expires_at = now() - interval '1 second'")


def refusal(coro: Any) -> ProblemError:
    with pytest.raises(ProblemError) as caught:
        run(coro)
    return caught.value


@pytest.mark.parametrize(("kind", "ttl"), [("ask", 100), ("summary", 70)])
def test_an_account_holds_one_lease_of_a_kind(db: Database, kind: Any, ttl: int) -> None:
    """The second is refused with the seconds to expiry; another account and the other kind are not. A release frees
    it at once."""
    held = leases(db)
    other: Any = {"ask": "summary", "summary": "ask"}[kind]
    first = run(held.of_account(kind, ACCOUNT, uuid4()))
    problem = refusal(held.of_account(kind, ACCOUNT, uuid4()))
    assert (problem.spec.slug, problem.status, problem.extensions["quota"]) == (
        "rate-limited", 429, f"{kind}_concurrent"
    )  # fmt: skip
    assert ttl - 20 < problem.extensions["retry_after"] <= ttl
    run(held.of_account(kind, OTHER, uuid4()))
    run(held.of_account(other, ACCOUNT, uuid4()))
    run(first.release())
    run(held.of_account(kind, ACCOUNT, uuid4()))


def test_a_dead_holders_lease_lapses_and_its_late_release_frees_nothing(db: Database) -> None:
    held, dead, next_ = leases(db), uuid4(), uuid4()
    lost = run(held.of_account("ask", ACCOUNT, dead))
    lapse(db)
    successor = run(held.of_account("ask", ACCOUNT, next_))
    run(lost.release())
    assert rows(db) == {("ask", ACCOUNT, next_)}
    run(successor.release())
    run(successor.release())  # a second release does nothing
    assert rows(db) == set()


def test_claude_slots_are_counted_across_turns(db: Database) -> None:
    """The configured number and no more, whoever holds them; a lapsed one is taken over; all six by default."""
    held = leases(db, claude_slots=2)
    one, _two = run(held.slot(uuid4())), run(held.slot(uuid4()))
    problem = refusal(held.slot(uuid4()))
    assert (problem.spec.slug, problem.status, problem.extensions) == ("service-unavailable", 503, {"retry_after": 5})
    run(one.release())
    run(held.slot(uuid4()))
    refusal(held.slot(uuid4()))
    lapse(db)
    for _ in range(2):
        run(held.slot(uuid4()))
    wide = leases(db)
    for _ in range(4):
        run(wide.slot(uuid4()))
    refusal(wide.slot(uuid4()))
    assert {s for k, s, _ in rows(db) if k == "claude_slot"} == set(SLOTS) and len(SLOTS) == 6


def test_concurrent_takers_never_share_a_slot(db: Database) -> None:
    held = leases(db, claude_slots=3)

    async def race() -> list[Any]:
        return await asyncio.gather(*(held.slot(uuid4()) for _ in range(8)), return_exceptions=True)

    found = run(race())
    won = [f for f in found if isinstance(f, Lease)]
    assert len({w.subject for w in won}) == len(won) == 3
    assert sum(isinstance(f, ProblemError) for f in found) == 5


@pytest.mark.parametrize("lost", [False, True], ids=["cancelled", "its connection lost"])
def test_a_taker_cut_as_its_lease_commits_leaves_none(db: Database, lost: bool) -> None:
    """The statement has committed and its caller does not learn of it: the lease is freed, not left to lapse."""
    conns, committed = DsnConnections(as_api(db.dsn)), asyncio.Event()

    @asynccontextmanager
    async def slow_to_return() -> AsyncIterator[Any]:
        async with conns.connection() as conn:
            yield conn
        if not committed.is_set():
            committed.set()
            if lost:
                raise psycopg.OperationalError("synthetic")
            await asyncio.sleep(30)

    async def cut() -> None:
        held = Leases(slow_to_return, load_limits(), Closing())
        taker = asyncio.create_task(held.slot(uuid4()))
        await asyncio.wait_for(committed.wait(), 10)
        if not lost:
            assert len(rows(db)) == 1
            taker.cancel()
        with pytest.raises(psycopg.OperationalError if lost else asyncio.CancelledError):
            await taker

    run(cut())
    assert rows(db) == set()


def test_a_release_that_cannot_be_written_never_fails_its_turn(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    held = leases(db)
    lease = run(held.of_account("ask", ACCOUNT, uuid4()))

    @asynccontextmanager
    async def down() -> AsyncIterator[Any]:
        raise psycopg.OperationalError("synthetic")
        yield

    held.connect = down
    run(lease.release())
    assert "ask lease was not released" in caplog.text and len(rows(db)) == 1


def test_expire_short_deletes_the_lapsed_leases_only(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    """§3.6.1: the rows of holders that died, without which the table would only be rewritten."""
    held = leases(db)
    run(held.of_account("ask", ACCOUNT, uuid4()))
    run(held.slot(uuid4()))
    lapse(db)
    alive = run(held.of_account("ask", OTHER, uuid4()))
    caplog.set_level(logging.INFO)

    async def sweep() -> None:
        async with job(as_worker(db.dsn), "expire_short", "leases") as ctx:
            await expire_short(ctx, FakeClock(db_now(db)))

    run(sweep())
    assert rows(db) == {("ask", OTHER, alive.holder)} and "inflight_leases deleted=2" in caplog.text


# ---- over HTTP -----------------------------------------------------------------------------------------------------


def spent(world: AskWorld) -> dict[str, int]:
    return {q: n for (_, q), n in counters(world.db).items() if q != "rerank_daily"}


def test_a_second_ask_of_the_account_is_refused_before_anything_is_charged(db: Database) -> None:
    """REQ-C4-13, REQ-C4-19's lease leg: the lease comes before the first quota. A killed turn's lease lapses, and the
    next Ask runs and leaves none behind."""
    world = ask_world(db)
    run(leases(db).of_account("ask", world.account, uuid4()))
    refused = world.ask()
    body = assert_problem(refused, "rate-limited")
    assert body["quota"] == "ask_concurrent" and 80 < body["retry_after"] <= 100
    assert refused.headers["retry-after"] == str(body["retry_after"])
    assert counters(db) == {} and events(db) == [] and world.claude.calls == [] and world.embed.calls == []
    lapse(db)
    world.claude.replies.append(reply(GOOD))
    assert world.ask().status_code == 200
    assert rows(db) == set() and spent(world) == {"search_daily": 1, "ask_daily": 1}


def test_a_turn_beyond_the_slots_is_a_503_that_charges_and_reserves_nothing(db: Database) -> None:
    """The slot is taken after the abstain test, so an abstained turn needs none, and before ``ask_daily``."""
    world = ask_world(db)
    world.limit(claude_slots=1)
    other = run(leases(db).slot(uuid4()))
    assert assert_problem(world.ask(), "service-unavailable")["retry_after"] == 5
    assert spent(world) == {} and world.claude_rows() == [] and world.claude.bodies() == []
    assert world.ask(sources=["nowhere.example"]).json()["data"]["refusal"]["reason"] == "ungrounded_no_context"
    run(other.release())
    world.claude.replies.append(reply(GOOD))
    assert world.ask().status_code == 200 and rows(db) == set()


def test_a_stream_beyond_the_slots_ends_in_the_503(db: Database) -> None:
    world = ask_world(db)
    world.limit(claude_slots=1)
    run(leases(db).slot(uuid4()))
    seen = run(world.stream())
    assert seen.names == ["turn", "documents", "error"]
    assert (seen.one("error")["status"], seen.one("error")["retry_after"]) == (503, 5)
    assert spent(world) == {} and world.claude.bodies() == [] and len(rows(db)) == 1


def test_a_refused_or_failed_ask_leaves_no_lease(db: Database) -> None:
    """Every way out of the route: the quota, the suspended budget, a source that cannot be read, the turn."""
    world = ask_world(db)
    owner(db, "INSERT INTO quota_counters (account_id, quota, window_start, used) "
              "VALUES (%s, 'ask_daily', date_trunc('day', now(), 'UTC'), 3)", [world.account])  # fmt: skip
    assert_problem(world.ask(), "quota-exceeded")
    assert rows(db) == set()
    owner(db, "DELETE FROM quota_counters")
    owner(db, "ALTER TABLE outlets RENAME TO outlets_gone")
    assert_problem(world.ask(sources=["alpha.example"]), "service-unavailable")
    assert rows(db) == set()
    owner(db, "ALTER TABLE outlets_gone RENAME TO outlets")
    owner(db, "ALTER TABLE search_docs RENAME TO search_docs_gone")
    assert_problem(world.ask(), "service-unavailable")
    assert rows(db) == set()


def test_the_lease_table_gone_is_a_503(db: Database) -> None:
    world = ask_world(db)
    owner(db, "ALTER TABLE inflight_leases RENAME TO inflight_leases_gone")
    assert_problem(world.ask(), "service-unavailable")
    assert counters(db) == {}


def test_a_lease_is_longer_than_what_it_guards(db: Database) -> None:
    held = leases(db)
    for take in (held.of_account("ask", ACCOUNT, uuid4()), held.of_account("summary", ACCOUNT, uuid4()),
                 held.slot(uuid4())):  # fmt: skip
        run(take)
    now = db_now(db)
    left = {k: e - now for k, e in owner(db, "SELECT kind, expires_at FROM inflight_leases")}
    expected = {"ask": 100, "summary": 70, "claude_slot": 70}
    assert {k: round(v / timedelta(seconds=5)) * 5 for k, v in left.items()} == expected
