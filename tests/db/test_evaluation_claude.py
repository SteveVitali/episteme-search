"""Evaluation's entry to Claude on Postgres (M3.8 AC9; I-3, I-13; ADR-054; spec Part 10 §10.10 "Runs", §10.12; Part 06
§6.1, §6.9).

The client is ``EvaluationClaude`` on FakeClaude over a test database: what reaches the vendor, what is reserved and
settled, and what a turn gets back. The last tests run the product's own Ask and summary code on it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest
from es_eval import answerrun, s1, spend
from es_eval.keys import MissingEvaluationKeyError

from es.api.problems import ProblemError
from es.clock import SYSTEM_CLOCK
from es.config.prices import load_prices
from es.llm.builder import FittedRequest, build
from es.llm.evaluation import (
    HELD,
    BatchLostError,
    EvaluationClaude,
    Reply,
    Submitted,
    batch_prices,
    evaluation_budgets,
    evaluation_claude,
    request_key,
)
from es.llm.system_prompt import system_prompt
from es.vendors.factory import RealClientRefusedError
from tests.fakes.claude import (
    BATCHES,
    MESSAGES,
    USAGE_LIMIT_MESSAGE,
    FakeClaude,
    batch_message,
    failure,
    message,
)
from tests.fakes.claude import Reply as Answer
from tests.fakes.claude import stream as stream_of
from tests.support.ask import QUESTION, AskWorld, ask_world
from tests.support.claude import SETTINGS, block, budget_rows, context, fitted, send, spend_rows
from tests.support.database import Database
from tests.support.eval_record import write_passing_record
from tests.support.pipeline import run
from tests.support.search import DsnConnections, as_api

PRICE = load_prices().claude(SETTINGS.model)
CAP = 22_520_000
WORST = 47_045  # ``fitted()``'s reservation at list price (tests/db/test_llm_call.py)
USAGE = {"input_tokens": 3_000, "cache_read_input_tokens": system_prompt().tokens}


def client(dsn: str, fake: FakeClaude, *, batch: bool = True, cap: int = CAP, **changes: Any) -> EvaluationClaude:
    budgets = evaluation_budgets(cap)
    return EvaluationClaude(DsnConnections(as_api(dsn)).connection, fake.sdk, budgets=budgets, batch=batch, **changes)


def summary(n: int) -> FittedRequest:
    return fitted(build("summary", SETTINGS, [block(n)]))


async def hold(claude: EvaluationClaude, *numbers: int) -> None:
    for n in numbers:
        with pytest.raises(Exception, match=HELD):
            await send(claude, summary(n))


async def no_wait(_seconds: float) -> None: ...


def text_of(events: list[Any]) -> str:
    return "".join(e.delta.text for e in events if e.type == "content_block_delta" and e.delta.type == "text_delta")


# ---- the Batch path -------------------------------------------------------------------------------------------------


def test_a_held_request_is_reserved_with_the_batch_settled_at_half_price_and_replayed(db: Database) -> None:
    fake = FakeClaude(batched=lambda _p: batch_message("First line.\nSecond line.", usage=USAGE, output_tokens=100))
    claude = client(db.dsn, fake)

    async def body() -> tuple[Submitted, dict[str, tuple[int, int]], list[Any]]:
        await hold(claude, 1, 2)
        assert fake.calls_to(BATCHES) == []
        assert await spend_rows(db.dsn) == []
        sent = await claude.submit()
        assert sent is not None
        reserved = await budget_rows(db.dsn)
        await claude.collect(sent, wait=no_wait)
        return sent, reserved, await send(claude, summary(2))

    sent, reserved, events = run(body())
    [posted] = fake.bodies(BATCHES)[:1]
    assert [r["params"] for r in posted["requests"]] == [summary(n).request.message_params() for n in (1, 2)]
    assert [UUID(r["custom_id"]) for r in posted["requests"]] == list(sent.calls)
    half = -(-WORST // 2)
    assert reserved["llm_month"] == (2 * half, 0)
    cost = PRICE.input * 3_000 / 2 + PRICE.cache_read * system_prompt().tokens / 2 + PRICE.output * 50
    paid = [p.micro_usd for p in claude.paid]
    assert paid == [-(-cost.numerator // cost.denominator)] * 2
    assert run(budget_rows(db.dsn))["llm_month"] == (0, sum(paid))
    rows = run(spend_rows(db.dsn))
    assert [(r["state"], r["stop_reason"], r["output_tokens"]) for r in rows] == [("settled", "end_turn", 100)] * 2
    assert text_of(events) == "First line.\nSecond line."
    assert len(fake.calls_to(MESSAGES)) == 0  # the replay sent nothing
    assert max(len(e.delta.text) for e in events if e.type == "content_block_delta") <= 40


@pytest.mark.parametrize("rights", [[], None])
def test_a_request_without_rights_is_not_even_held(db: Database, rights: Any) -> None:
    claude = client(db.dsn, FakeClaude())

    async def body() -> None:
        with pytest.raises(ProblemError, match="contract-violation"):
            await claude.call_claude(
                route="summary", prompt_rights=cast(Any, rights), request=summary(1), budget_ctx=context()
            )

    run(body())
    assert claude.held == {}


def test_a_batch_over_the_cap_sends_nothing_and_leaves_no_reservation(db: Database) -> None:
    fake = FakeClaude()
    claude = client(db.dsn, fake, cap=30_000)  # one half-price reservation fits, two do not

    async def body() -> None:
        await hold(claude, 1, 2)
        with pytest.raises(ProblemError, match="llm-budget-exhausted"):
            await claude.submit()

    run(body())
    assert fake.calls_to(BATCHES) == []
    assert run(budget_rows(db.dsn))["llm_month"] == (0, 0)
    assert claude.paid == []


ERRORED = {"type": "errored", "error": {"type": "error", "request_id": None,
                                        "error": {"type": "api_error", "message": "synthetic"}}}  # fmt: skip


@pytest.mark.parametrize(
    ("result", "state", "cost"),
    [(ERRORED, "released", 0), ({"type": "expired"}, "released", 0), ({"type": "canceled"}, "released", 0),
     (None, "orphaned", -(-WORST // 2))],
)  # fmt: skip
def test_every_way_a_batched_call_can_end_settles_it_once(
    db: Database, result: dict[str, Any] | None, state: str, cost: int
) -> None:
    claude = client(db.dsn, FakeClaude(batched=lambda _p: result))

    async def body() -> None:
        await hold(claude, 1)
        sent = await claude.submit()
        assert sent is not None
        await claude.collect(sent, wait=no_wait)

    run(body())
    assert [r["state"] for r in run(spend_rows(db.dsn))] == [state]
    assert run(budget_rows(db.dsn))["llm_month"] == (0, cost)
    assert [p.micro_usd for p in claude.paid] == ([cost] if cost else [])
    assert claude.replies == {}


@pytest.mark.parametrize(
    ("answer", "raised", "state", "blocked"),
    [
        (failure(500, "api_error"), "http_500", "released", False),
        (failure(400, "invalid_request_error", USAGE_LIMIT_MESSAGE), "llm-budget-exhausted", "released", True),
        (Answer(error=ConnectionError("synthetic")), "did not confirm", "orphaned", False),
    ],
)
def test_a_batch_the_vendor_refuses_or_never_confirms(
    db: Database, answer: Answer, raised: str, state: str, blocked: bool
) -> None:
    claude = client(db.dsn, FakeClaude(batch_replies=[answer]))

    async def body() -> None:
        await hold(claude, 1, 2)
        with pytest.raises((ProblemError, BatchLostError, Exception), match=raised):
            await claude.submit()

    run(body())
    assert {r["state"] for r in run(spend_rows(db.dsn))} == {state}
    assert run(budget_rows(db.dsn))["llm_month"][0] == 0
    with db.connect() as conn:
        found = conn.execute("SELECT count(*) FROM instance_state WHERE key = 'llm_vendor_block'").fetchone()
    assert found == (int(blocked),)


def test_another_process_collects_the_batch_it_is_told_about(db: Database) -> None:
    fake = FakeClaude(polls=2)
    waits: list[float] = []

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    async def body() -> dict[str, Reply]:
        first = client(db.dsn, fake)
        await hold(first, 1)
        sent = await first.submit()
        assert sent is not None
        second = client(db.dsn, fake)
        await second.collect(sent, poll_s=7.0, wait=wait)
        await second.discard(sent.batch_id)
        return dict(second.replies)

    replies = run(body())
    assert waits == [7.0, 7.0]
    assert list(replies) == [request_key(summary(1).request)]
    assert [r["state"] for r in run(spend_rows(db.dsn))] == ["settled"]
    assert fake.batches == {}


# ---- the streamed path ----------------------------------------------------------------------------------------------


def test_a_streamed_call_costs_list_price_is_recorded_and_not_paid_for_twice(db: Database) -> None:
    events = message("One line.\nAnother.", usage=USAGE, output_tokens=100)
    fake = FakeClaude(replies=[stream_of(events)])
    claude = client(db.dsn, fake, batch=False)

    async def body() -> tuple[str, str]:
        return text_of(await send(claude, summary(1))), text_of(await send(claude, summary(1)))

    assert run(body()) == ("One line.\nAnother.",) * 2
    assert len(fake.calls_to(MESSAGES)) == 1
    [reply] = claude.replies.values()
    assert (reply.blocks, reply.stop_reason, reply.model) == (("One line.\nAnother.",), "end_turn", "claude-opus-5-5")
    [paid] = claude.paid
    cost = PRICE.input * 3_000 + PRICE.cache_read * system_prompt().tokens + PRICE.output * 100
    assert paid.micro_usd == -(-cost.numerator // cost.denominator)
    assert run(budget_rows(db.dsn))["llm_month"] == (0, paid.micro_usd)


def test_the_daily_share_does_not_bound_an_evaluation_run(db: Database) -> None:
    claude = client(db.dsn, FakeClaude(), batch=False)
    run(send(claude, summary(1)))
    with db.connect() as conn:
        rows = conn.execute("SELECT budget, cap_micro_usd FROM spend_budgets").fetchall()
    caps: dict[Any, Any] = dict(rows)
    assert caps["llm_month"] == CAP
    assert caps["llm_day"] >= CAP


def test_batch_prices_are_half_of_each() -> None:
    whole, half = load_prices().claude(SETTINGS.model), batch_prices(load_prices()).claude(SETTINGS.model)
    for column in ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h"):
        assert getattr(half, column) * 2 == getattr(whole, column)


# ---- the guards of a real client ------------------------------------------------------------------------------------


def test_no_real_client_in_test_or_drill_mode() -> None:
    for mode in ("test", "drill"):
        with pytest.raises(RealClientRefusedError):
            evaluation_claude(cast(Any, None), "key", cap_micro_usd=CAP, environ={"ES_MODE": mode})


@pytest.mark.parametrize("marked", [False, True])
def test_connect_refuses_before_it_reads_a_key(db: Database, tmp_path: Path, marked: bool) -> None:
    """In order: a database that is not evaluation's, a run over the stop figure, no evaluation key, test mode."""
    prices = spend.read_prices(write_passing_record(tmp_path))
    ledger = spend.SpendLedger(tmp_path / "ledger.jsonl")
    small = [answerrun.claude_plan("6", "ask", 1, batch=False)]
    if not marked:
        with pytest.raises(s1.NotEvaluationDatabaseError):
            answerrun.connect(db.dsn, {}, small, batch=False, replies={}, ledger=ledger, prices=prices)
        return
    with db.connect() as conn:
        conn.execute(f"COMMENT ON FUNCTION search_window() IS '{s1.MARK} W=2026-09-25T00:00:00Z'")

    def attempt(plan: list[spend.PlannedCall], environment: dict[str, str]) -> None:
        answerrun.connect(db.dsn, environment, plan, batch=False, replies={}, ledger=ledger, prices=prices)

    with pytest.raises(spend.SpendRefusedError):
        attempt([answerrun.claude_plan("7", "ask", 10_000, batch=True)], {})
    with pytest.raises(spend.SpendRefusedError, match="no recorded pass"):
        answerrun.connect(db.dsn, {}, small, batch=False, replies={}, ledger=ledger, prices={})
    with pytest.raises(MissingEvaluationKeyError):
        attempt(small, {"ANTHROPIC_API_KEY": "the product's or the SDK's"})
    with pytest.raises(RealClientRefusedError):
        attempt(small, {"ES_EVAL_ANTHROPIC_API_KEY": "synthetic"})


# ---- the product's own code, in process -----------------------------------------------------------------------------


def evaluation(world: AskWorld, claude: EvaluationClaude) -> Any:
    """The product's services as the application has them, with evaluation's client."""
    return replace(world.app.state.es.services, claude=claude, llm_suspension=claude.suspension)


def turns(
    world: AskWorld, claude: EvaluationClaude, made: Mapping[str, Callable[[], Awaitable[Any]]], **how: Any
) -> tuple[answerrun.Turns[Any], list[str]]:
    seen: list[str] = []

    def stored() -> None:
        assert all(p.call_id in {r.call_id for r in claude.replies.values()} for p in claude.paid)
        claude.paid.clear()  # as ledger_rows does
        seen.append("stored")

    found = run(answerrun.run_turns(
        claude, made, sent=lambda _b: seen.append("sent"), stored=stored, poll_s=0.0, **how
    ))  # fmt: skip
    return found, seen


@pytest.mark.parametrize("batch", [False, True])
def test_the_products_ask_turn_runs_on_either_path(db: Database, batch: bool) -> None:
    world = ask_world(db)
    good, bad = "The board adds 14 sailings a week. [D1]", "It costs 77 dollars. [D1]"
    fake = FakeClaude(
        batched=lambda _p: batch_message(f"{good}\n{bad}", usage=USAGE),
        respond=lambda _b: stream_of(message(f"{good}\n{bad}", usage=USAGE)),
    )
    claude = client(db.dsn, fake, batch=batch, cap=100_000_000)
    svc = evaluation(world, claude)
    found, seen = turns(world, claude, {"ga-001": lambda: answerrun.ask_turn(svc, "r1", "ga-001", QUESTION)})
    turn = found.done["ga-001"]
    assert [u.text for u in turn.units] == ["The board adds 14 sailings a week."]
    assert (turn.flagged, turn.refusal.reason, turn.model) == (1, "low_confidence_partial", "claude-opus-5-5")
    assert seen == (["sent", "stored"] if batch else ["stored"])
    assert len(claude.replies) == 1
    assert fake.batches == {}  # deleted at the vendor after it was stored


def test_a_summary_that_fails_the_gate_is_generated_again_in_a_second_batch(db: Database) -> None:
    world = ask_world(db)
    copied = "The Lakemont board approved 14 extra sailings a week, a spokesperson said."

    def reply(params: Any) -> Any:
        again = "Rephrase every sentence" in params["messages"][0]["content"]
        return batch_message("More boats will run each week." if again else copied, usage=USAGE)

    fake = FakeClaude(batched=reply)
    claude = client(db.dsn, fake, cap=100_000_000)
    svc = evaluation(world, claude)
    made = {"gsum-01": lambda: answerrun.summary_turn(svc, "r1", world.docs["d1"])}
    found, seen = turns(world, claude, made, rounds=2)
    assert found.done["gsum-01"].row.text == "More boats will run each week."
    assert seen == ["sent", "stored"] * 2
    assert len([c for c in fake.calls_to(BATCHES) if c.inputs["body"]]) == 2
    assert run(budget_rows(db.dsn))["llm_month"][0] == 0


def test_a_turn_that_wants_more_batches_than_allowed_stops_the_run(db: Database) -> None:
    world = ask_world(db)
    copied = "The Lakemont board approved 14 extra sailings a week, a spokesperson said."
    claude = client(db.dsn, FakeClaude(batched=lambda _p: batch_message(copied, usage=USAGE)), cap=100_000_000)
    svc = evaluation(world, claude)
    with pytest.raises(RuntimeError, match="another reply"):
        turns(world, claude, {"gsum-01": lambda: answerrun.summary_turn(svc, "r1", world.docs["d1"])}, rounds=1)


def test_each_paid_call_is_one_ledger_row_at_its_settled_cost(db: Database, tmp_path: Path) -> None:
    prices = spend.read_prices(write_passing_record(tmp_path))
    ledger = spend.SpendLedger(tmp_path / "ledger.jsonl")
    claude = client(db.dsn, FakeClaude(batched=lambda _p: batch_message(usage=USAGE, output_tokens=100)))

    async def body() -> None:
        await hold(claude, 1, 2)
        sent = await claude.submit()
        assert sent is not None
        await claude.collect(sent, wait=no_wait)

    run(body())
    total = sum(p.micro_usd for p in claude.paid)
    rows = answerrun.ledger_rows(claude, ledger, SYSTEM_CLOCK, prices, run_id="r1", lines={"summary": "7"})
    assert [(r.line, r.batch, r.output_tokens) for r in rows] == [("7", True, 100)] * 2
    assert rows[0].input_tokens == 3_000 + system_prompt().tokens
    assert ledger.spent() == Decimal(total) / 1_000_000
    assert claude.paid == []
    assert answerrun.ledger_rows(claude, ledger, SYSTEM_CLOCK, prices, run_id="r1", lines={}) == []
