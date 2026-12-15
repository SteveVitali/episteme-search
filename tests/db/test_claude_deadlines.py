"""One Claude call under its deadlines, with its one retry (M3.6 AC3, AC6; REQ-C4-12, REQ-C4-28, REQ-A3-14; spec Part 06
§6.7, §6.9, §6.13's Errors group). ``open_call`` is driven directly on Postgres over FakeClaude, for both routes; the
turn's outcomes over the API are in ``tests/db/test_ask_stream.py`` and ``tests/contract/test_ask_endpoint.py``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import httpx2
import pytest

from es.api.problems import ProblemError
from es.llm import spend
from es.llm.calls import open_call
from es.llm.client import AccountUnit, ClaudeCallError
from es.llm.limits import ASK_CALL, SUMMARY_CALL, CallLimits
from tests.fakes.claude import USAGE_LIMIT_MESSAGE, FakeClaude, Reply, broken, failure, message, paced, stream
from tests.support.claude import SETTINGS, block, budget_rows, context, fitted, open_claude, seed_budgets, spend_rows
from tests.support.database import Database
from tests.support.pipeline import run, until
from tests.support.shell import owner

GOOD = stream(message())
EVENTS = message()
OVERLOADED = failure(529, "overloaded_error")
ERROR_EVENT = {"type": "error", "error": {"type": "overloaded_error", "message": "synthetic"}}
NEVER = 60.0  # seconds: longer than any test waits
QUICK = CallLimits(whole_s=8.0, least_left_s=1.0, start_s=0.7, backoff_s=(0.0, 0.0))


class Unit:
    """An account's unit that counts what is done to it."""

    def __init__(self) -> None:
        self.taken = self.refunded = 0

    async def take(self) -> None:
        self.taken += 1

    async def refund(self) -> None:
        self.refunded += 1


async def call(
    db: Database, fake: FakeClaude, limits: CallLimits = QUICK, *, unit: AccountUnit | None = None, seeded: bool = False
) -> list[str]:
    """One call read to its end; returns the types of the events it gave."""
    if not seeded:
        await seed_budgets(db.dsn)
    claude = open_claude(db.dsn, fake)
    try:
        async with asyncio.timeout(30):
            until = time.monotonic() + limits.whole_s
            async with await open_call(claude, fitted(), context(unit=unit), limits, until) as opened:
                return [event.type async for event in opened]
    finally:
        await claude.aclose()


def rows(db: Database) -> list[tuple[str, str | None]]:
    return [(r["state"], r["error"]) for r in run(spend_rows(db.dsn))]


def failed(db: Database, fake: FakeClaude, limits: CallLimits = QUICK, **how: Any) -> ClaudeCallError:
    with pytest.raises(ClaudeCallError) as caught:
        run(call(db, fake, limits, **how))
    return caught.value


BEFORE_OUTPUT: list[tuple[str, Reply, tuple[str, str]]] = [
    ("429", failure(429, "rate_limit_error"), ("released", "http_429")),
    ("529", OVERLOADED, ("released", "http_529")),
    ("500", failure(500, "api_error"), ("released", "http_500")),
    ("503", failure(503, "api_error"), ("released", "http_503")),
    ("an error whose body broke", Reply(b"{", 529, error=httpx2.ReadError("synthetic")), ("released", "http_error")),
    ("no connection", Reply(error=httpx2.ConnectError("synthetic")), ("released", "not_sent")),
    ("a connection lost", Reply(error=httpx2.ReadError("synthetic")), ("orphaned", "transport")),
    ("a stream that says nothing", broken([]), ("orphaned", "stream_broken")),
    ("an error event first", broken([ERROR_EVENT]), ("orphaned", "stream_error")),
    ("no answer in time", Reply(hold=asyncio.Event()), ("orphaned", "start_timeout")),
    ("headers and no message_start in time", paced(NEVER, *EVENTS), ("orphaned", "start_timeout")),
]  # fmt: skip


@pytest.mark.parametrize(("reply", "row"), [c[1:] for c in BEFORE_OUTPUT], ids=[c[0] for c in BEFORE_OUTPUT])
def test_a_failure_before_output_is_tried_once_more(db: Database, reply: Reply, row: tuple[str, str]) -> None:
    """Each attempt reserves and settles on its own row; the account's unit is the turn's, taken once (I-13)."""
    fake, unit = FakeClaude(replies=[reply, GOOD]), Unit()
    events = run(call(db, fake, unit=unit))
    assert events[0] == "content_block_start" and events[-1] == "message_stop"
    assert len(fake.bodies()) == 2 and fake.bodies()[0] == fake.bodies()[1]
    assert rows(db) == [row, ("settled", None)]
    assert (unit.taken, unit.refunded) == (1, 0)
    assert {reserved for reserved, _ in run(budget_rows(db.dsn)).values()} == {0}


def test_the_retry_is_the_last_one_and_its_failure_the_answer(db: Database) -> None:
    """A 429 or a 529 that outlives the retry carries the provider's ``retry-after`` (§6.7)."""
    second = failure(429, "rate_limit_error", headers={"retry-after": "17"})
    error = failed(db, FakeClaude(replies=[OVERLOADED, second, GOOD]))
    assert (error.status, error.retry_after, error.started) == (429, "17", False)
    assert rows(db) == [("released", "http_529"), ("released", "http_429")]


AFTER_OUTPUT_OR_REFUSED: list[tuple[str, Reply]] = [
    ("a bad request", failure(400, "invalid_request_error")),
    ("a wrong key", failure(401, "authentication_error")),
    ("too large", failure(413, "request_too_large")),
    ("broken after message_start", broken(EVENTS[:1])),
    ("broken after text", broken(EVENTS[:6], httpx2.ReadError("synthetic"))),
    ("an error event after message_start", broken([EVENTS[0], ERROR_EVENT])),
]


@pytest.mark.parametrize("reply", [c[1] for c in AFTER_OUTPUT_OR_REFUSED], ids=[c[0] for c in AFTER_OUTPUT_OR_REFUSED])
def test_nothing_else_is_tried_again(db: Database, reply: Reply) -> None:
    fake = FakeClaude(replies=[reply, GOOD])
    failed(db, fake)
    assert len(fake.bodies()) == len(rows(db)) == 1


@pytest.mark.parametrize(
    "refusal",
    [
        failure(400, "invalid_request_error", USAGE_LIMIT_MESSAGE),
        failure(429, "rate_limit_error", code="enforced_spend_limit_reached"),
    ],
    ids=["the usage limit", "the spend limit"],
)
@pytest.mark.parametrize("before", [[], [OVERLOADED]], ids=["at once", "at the retry"])
def test_a_vendor_spend_refusal_is_never_tried_again(db: Database, refusal: Reply, before: Sequence[Reply]) -> None:
    """Also when it is the retry that meets it: the answer is the budget's, not the first failure's (§9.2)."""
    fake = FakeClaude(replies=[*before, refusal, GOOD])
    with pytest.raises(ProblemError) as caught:
        run(call(db, fake))
    assert caught.value.spec.slug == "llm-budget-exhausted" and len(fake.bodies()) == len(before) + 1


def test_a_second_reservation_that_fails_means_no_retry(db: Database) -> None:
    """§6.7 (O1): the budget holds one worst case; the first call's failure stands, and the unit stays the turn's."""
    run(seed_budgets(db.dsn))
    fake, unit = FakeClaude(replies=[OVERLOADED, GOOD]), Unit()

    def spent() -> None:
        owner(db, "UPDATE spend_budgets SET cap_micro_usd = 1 WHERE budget = 'llm_day'")

    fake.before_call = spent
    error = failed(db, fake, unit=unit, seeded=True)
    assert error.status == 529 and len(fake.bodies()) == 1
    assert rows(db) == [("released", "http_529")] and (unit.taken, unit.refunded) == (1, 0)


def test_a_database_that_fails_at_the_second_reservation_means_no_retry(db: Database) -> None:
    run(seed_budgets(db.dsn))
    fake = FakeClaude(replies=[OVERLOADED, GOOD])

    def gone() -> None:
        owner(db, "ALTER TABLE spend_budgets RENAME TO spend_budgets_gone")

    fake.before_call = gone
    assert failed(db, fake, seeded=True).status == 529 and len(fake.bodies()) == 1


def test_the_retry_waits_one_to_two_seconds_and_needs_its_time(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait is drawn from ``backoff_s``, the shipped one being 1 to 2 s, and what is left after it decides."""
    drawn: list[tuple[float, float]] = []

    def longest(low: float, high: float) -> float:
        drawn.append((low, high))
        return high

    monkeypatch.setattr("random.uniform", longest)
    waits = replace(QUICK, whole_s=4.0, least_left_s=2.0, backoff_s=(0.1, 0.3))
    begun = time.monotonic()
    run(call(db, FakeClaude(replies=[OVERLOADED, GOOD]), waits))
    assert time.monotonic() - begun >= 0.3
    fake = FakeClaude(replies=[OVERLOADED, GOOD])
    failed(db, fake, replace(waits, backoff_s=(0.1, 2.5)), seeded=True)
    assert len(fake.bodies()) == 1 and drawn == [(0.1, 0.3), (0.1, 2.5)]
    assert ASK_CALL.backoff_s == SUMMARY_CALL.backoff_s == (1.0, 2.0)
    assert (ASK_CALL.least_left_s, SUMMARY_CALL.least_left_s) == (20.0, 10.0)


def test_a_call_ends_at_its_deadline_after_output(db: Database) -> None:
    """The whole call, whatever it has said: cut and settled once, and not tried again. The events before the cut
    were given as they came."""
    seen: list[str] = []
    fake = FakeClaude(replies=[paced(*EVENTS[:6], NEVER, *EVENTS[6:]), GOOD])

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, fake)
        async with await open_call(claude, fitted(), context(), QUICK, time.monotonic() + 1.5) as opened:
            async for event in opened:
                seen.append(event.type)
        await claude.aclose()

    begun = time.monotonic()
    with pytest.raises(ClaudeCallError) as caught:
        run(body())
    assert (caught.value.code, caught.value.started) == ("deadline", True) and time.monotonic() - begun < 5
    assert seen[-1] == "content_block_delta" and len(fake.closed) == 1
    assert len(fake.bodies()) == 1 and rows(db) == [("settled", "deadline")]


def test_the_headers_and_message_start_share_one_wait(db: Database) -> None:
    """``start_s`` runs from sending (§6.7): an answer that begins late leaves ``message_start`` only the rest."""
    headers = asyncio.Event()

    def sent() -> None:
        asyncio.get_running_loop().call_later(0.6, headers.set)

    fake = FakeClaude(replies=[replace(paced(0.6, *EVENTS), hold=headers), GOOD])
    fake.before_call = sent
    begun = time.monotonic()
    error = failed(db, fake, CallLimits(whole_s=3.0, least_left_s=2.5, start_s=1.0))
    assert error.code == "start_timeout" and len(fake.bodies()) == 1 and time.monotonic() - begun < 1.8
    assert rows(db) == [("orphaned", "start_timeout")]


def test_a_complete_reply_does_not_wait_for_its_connection(db: Database) -> None:
    """``message_stop`` ends the message: a connection that then stays open costs a second, not the deadline."""
    begun = time.monotonic()
    events = run(call(db, FakeClaude(replies=[paced(*EVENTS, NEVER)]), replace(QUICK, whole_s=20.0)))
    assert events[-1] == "message_stop" and time.monotonic() - begun < 5
    assert rows(db) == [("settled", None)]


def test_the_retry_ends_at_the_first_calls_deadline(db: Database) -> None:
    """60 s are the call's, its retry included: the second attempt has what the first left."""
    fake = FakeClaude(replies=[OVERLOADED, paced(*EVENTS[:6], NEVER)])
    begun = time.monotonic()
    error = failed(db, fake, replace(QUICK, whole_s=2.0, least_left_s=0.8, backoff_s=(0.4, 0.4)))
    assert error.code == "deadline" and time.monotonic() - begun < 5
    assert rows(db) == [("released", "http_529"), ("settled", "deadline")]


def test_a_call_that_could_not_begin_in_time_is_not_made(db: Database) -> None:
    fake, unit = FakeClaude(), Unit()
    error = failed(db, fake, replace(QUICK, whole_s=0.1, start_s=0.2), unit=unit)
    assert error.code == "no_time_left"
    assert fake.calls == [] and rows(db) == [] and unit.taken == 0


def test_a_caller_cancelled_before_message_start_closes_and_settles(db: Database) -> None:
    fake = FakeClaude(replies=[paced(NEVER)])

    async def body() -> None:
        task = asyncio.create_task(call(db, fake, replace(QUICK, start_s=20.0, whole_s=30.0)))
        await until(lambda: bool(fake.calls))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(body())
    assert len(fake.closed) == 1 and rows(db) == [("orphaned", "closed")]


def test_both_routes_call_under_the_same_rule(db: Database) -> None:
    """M3.7's summaries use the same call: the route is the request's."""
    from es.llm.builder import build

    asked = fitted(build("ask", SETTINGS, [block(1)], question="Which boats run?"))

    async def body() -> None:
        await seed_budgets(db.dsn)
        claude = open_claude(db.dsn, FakeClaude(replies=[OVERLOADED, GOOD]))
        async with await open_call(claude, asked, context(), QUICK, time.monotonic() + 5) as opened:
            assert [e async for e in opened]
        await claude.aclose()

    run(body())
    assert [r["feature"] for r in run(spend_rows(db.dsn))] == ["ask", "ask"]
    assert set(spend.BUDGETS) == set(run(budget_rows(db.dsn)))
