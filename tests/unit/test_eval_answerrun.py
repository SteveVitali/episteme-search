"""What an answer run pins and what it may cost (M3.8 AC6, AC8; REQ-F3-14, REQ-F3-18; spec Part 10 §10.10 "An
evaluation run, in order", §10.14 "The rule", "Cut order"; Q-27, Q-104; ADR-054). The runs themselves are in
``tests/db/test_evaluation_claude.py``."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from es_eval import spend
from es_eval.answerrun import RunConfig, admit, claude_plan
from es_eval.spend import CAP_USD, HELD_RESERVE_USD, PlannedCall, SpendLedger, SpendRefusedError

from es.config.llm import load_llm
from es.llm.builder import route_input_cap
from es.llm.system_prompt import system_prompt
from tests.support.eval_record import write_passing_record
from tests.support.evaluation import CLOCK

CONFIG: dict[str, Any] = {
    "run_id": "m39-r1", "snapshot": "s1", "watermark": 7, "commit": "c0ffee", "prompt_version": 1, "effort": "low",
    "k": 10, "pack_budget": 5_000, "rerank_window": 50, "recency": {"weight": 0.1}, "judges": {},
}  # fmt: skip


@pytest.fixture
def prices(tmp_path: Path) -> dict[tuple[str, str], spend.Price]:
    return spend.read_prices(write_passing_record(tmp_path))


def ledger(directory: Path, spent: str, prices: Any) -> SpendLedger:
    made = SpendLedger(directory / "ledger.jsonl")
    made.record(prices, CLOCK, run_id="past", line="4", provider="openai", model_requested="gpt-6.1-terra",
                model_returned="gpt-6.1-terra", prompt_version="faith-1", input_tokens=1, output_tokens=1,
                usd=Decimal(spent))  # fmt: skip
    return made


def call(line: str, usd: str, count: int = 1) -> PlannedCall:
    """``count`` calls of ``usd`` each: gpt-6.1-terra output tokens at $5 a million."""
    return PlannedCall(line, "openai", "gpt-6.1-terra", 0, int(Decimal(usd) * 200_000), count)


# ---- the pinned configuration ---------------------------------------------------------------------------------------


def test_a_configuration_naming_terra_as_a_labeler_is_refused() -> None:
    RunConfig(**CONFIG)
    for labelers in (("label-sol", "faithfulness"), ("faithfulness", "label-astra"), ("label-sol",)):
        with pytest.raises(ValueError, match="labels no answer"):
            RunConfig(**CONFIG, labelers=labelers)
    with pytest.raises(ValueError, match="labels no answer"):
        RunConfig(**CONFIG, judge="label-sol")


def test_a_runs_pins_are_written_once(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    RunConfig(**CONFIG).write(path)
    RunConfig(**CONFIG).write(path)  # a resumed run
    assert json.loads(path.read_text(encoding="utf-8"))["k"] == 10
    with pytest.raises(ValueError, match="another configuration"):
        RunConfig(**CONFIG | {"k": 9}).write(path)


# ---- AC8: the estimate and the cut order -----------------------------------------------------------------------------


def test_the_answer_lines_run_up_to_the_stop_figure_and_not_past_it(tmp_path: Path, prices: Any) -> None:
    """Every answer line of §10.14 at its budget, after what the search runs spent."""
    assert Decimal("22.52") == CAP_USD
    answer = {line.id: line.usd for line in spend.LINES if line.id in {str(n) for n in range(4, 16)} and line.usd}
    plan = [call(n, str(usd / 40), 40) if n == "12" else call(n, str(usd)) for n, usd in answer.items()]
    book = ledger(tmp_path, str(CAP_USD - HELD_RESERVE_USD - sum(answer.values())), prices)
    found = admit(plan, prices, book)
    assert (found.cuts, found.figures["total"]) == ((), CAP_USD) and found.plan == tuple(plan)
    over = [*plan, call("5", "0.000005")]
    assert admit(over, prices, book).cuts == ("12",)  # the one cut this plan has left
    assert spend.estimate(over, prices) - spend.estimate(plan, prices) == Decimal("0.000005")


def test_one_call_past_the_stop_figure_is_refused_when_nothing_is_left_to_cut(tmp_path: Path, prices: Any) -> None:
    book = ledger(tmp_path, "10.00", prices)
    room = CAP_USD - HELD_RESERVE_USD - Decimal("10.00")
    assert admit([call("11", str(room))], prices, book).figures["total"] == CAP_USD
    with pytest.raises(SpendRefusedError, match="held reserve is the operator's"):
        admit([call("11", str(room)), call("5", "0.000005")], prices, book)


def test_a_projected_cost_past_the_stop_figure_is_refused_before_anything_is_spent(tmp_path: Path, prices: Any) -> None:
    book = ledger(tmp_path, "19.00", prices)
    before = book.path.read_bytes()
    with pytest.raises(SpendRefusedError, match=r"refused: .* after the cuts \[\]"):
        admit([call("7", "0.275")], prices, book)
    assert book.path.read_bytes() == before
    assert admit([call("7", "0.27")], prices, book).figures["total"] == CAP_USD


PLAN = [call("7", "1"), call("12", "0.05", 20), call("B", "0.95"), call("C", "0.90")]  # 1 + 1 + .95 + .90 = 3.85


@pytest.mark.parametrize(
    ("spent", "cuts", "estimate"),
    [
        ("15.42", (), "3.85"),
        ("15.425", ("C",), "2.95"),
        ("16.32", ("C",), "2.95"),
        ("16.325", ("C", "B"), "2.00"),
        ("17.27", ("C", "B"), "2.00"),
        ("17.275", ("C", "B", "12"), "1.50"),
        ("17.77", ("C", "B", "12"), "1.50"),
    ],
)
def test_the_cuts_come_in_their_order_and_no_more_than_it_takes(
    tmp_path: Path, prices: Any, spent: str, cuts: tuple[str, ...], estimate: str
) -> None:
    found = admit(PLAN, prices, ledger(tmp_path, spent, prices))
    assert (found.cuts, found.figures["estimate"]) == (cuts, Decimal(estimate))
    assert {c.line for c in found.plan} == {"7", "12", "B", "C"} - ({*cuts} - {"12"})
    assert next(c.count for c in found.plan if c.line == "12") == (10 if "12" in cuts else 20)


def test_the_reserve_is_the_last_cut_and_the_operators(tmp_path: Path, prices: Any) -> None:
    book = ledger(tmp_path, "17.775", prices)
    with pytest.raises(SpendRefusedError, match="the held reserve is the operator's to release"):
        admit(PLAN, prices, book)
    found = admit(PLAN, prices, book, may_use_reserve=True)
    assert found.cuts == spend.CUT_ORDER and found.figures["held_reserve"] == 0
    with pytest.raises(SpendRefusedError, match="after the cuts"):
        admit(PLAN, prices, ledger(tmp_path, "3.25", prices), may_use_reserve=True)


def test_a_cut_that_takes_nothing_is_passed_over(tmp_path: Path, prices: Any) -> None:
    found = admit([call("7", "1"), call("B", "0.95")], prices, ledger(tmp_path, "18.00", prices))
    assert found.cuts == ("B",)


def test_a_claude_call_is_planned_at_its_worst(prices: Any) -> None:
    settings, prompt = load_llm(), system_prompt()
    ask = claude_plan("7", "ask", 60, batch=False)
    summary = claude_plan("9", "summary", 30, batch=True)
    assert (ask.model, ask.count, ask.max_output_tokens) == (settings.model, 60, settings.routes["ask"].max_tokens)
    assert ask.max_input_tokens >= route_input_cap("ask", prompt) + prompt.tokens * 0.25
    assert (summary.count, summary.batch) == (60, True)  # each may be generated twice
    assert spend.estimate([ask], prices) > 0


def test_a_rows_own_cost_stands_where_the_tokens_do_not_give_it(tmp_path: Path, prices: Any) -> None:
    book = ledger(tmp_path, "0.012345", prices)
    assert book.spent() == Decimal("0.012345")
