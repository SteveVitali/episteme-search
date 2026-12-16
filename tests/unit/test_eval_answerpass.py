"""What M3.9's pass 1 may cost, printed for the operator's go (spec Part 10 §10.10 "Set", "Runs", §10.14 "The rule";
REQ-D3-26; Q-27; ADR-055)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from es_eval import answerpass, cli, golden, spend
from es_eval.answerpass import expected_usd, pass_one, print_estimate, projected
from es_eval.judges import ROLES
from es_eval.labels import LABELERS

from tests.support.eval_record import write_passing_record
from tests.support.evaluation import CLOCK


@pytest.fixture
def prices(tmp_path: Path) -> dict[tuple[str, str], spend.Price]:
    return spend.read_prices(write_passing_record(tmp_path))


def book(directory: Path, prices: Any, spent: Decimal) -> spend.SpendLedger:
    made = spend.SpendLedger(directory / "ledger.jsonl")
    made.record(prices, CLOCK, run_id="past", line="2", provider="openai", model_requested="gpt-6-luna",
                model_returned="gpt-6-luna", prompt_version="rel-1", input_tokens=1, output_tokens=1,
                usd=spent)  # fmt: skip
    return made


def counts(line: str, model: str) -> list[int]:
    return [s.worst.count for s in pass_one() if (s.worst.line, s.worst.model) == (line, model)]


def test_each_labeler_gets_24_answers_15_summaries_and_40_perturbations() -> None:
    for role in LABELERS:
        assert counts("11", ROLES[role].model) == [24, 15]
        assert counts("12", ROLES[role].model) == [40]


def test_claude_answers_what_is_labelled_the_pilot_streamed_and_the_rest_by_batch() -> None:
    claude = [s.worst for s in pass_one() if s.worst.provider == "anthropic"]
    pilot, rest = [c for c in claude if c.line == "6"], [c for c in claude if c.line == "7"]
    assert pilot + rest == claude
    assert [(c.count, c.batch) for c in pilot] == [(10, False), (20, False)]  # a summary may be generated twice
    assert [(c.count, c.batch) for c in rest] == [(14, True), (10, True)]


def test_every_model_is_the_role_that_the_spec_gives_the_step() -> None:
    by_line = {line: {s.worst.model for s in pass_one() if s.worst.line == line} for line in ("1", "14", "15")}
    assert by_line == {"1": {"gpt-6-luna"}, "14": {"gpt-6.2-astra"}, "15": {"gpt-6.2-sol", "gpt-6.2-astra"}}


def test_enough_is_drafted_and_only_the_drafter_and_the_pilot_are_called_directly() -> None:
    (drafting,) = [s.worst for s in pass_one() if s.worst.line == "1"]
    kept = golden.SIZES["GA"] + golden.SIZES["GA-N"]
    assert drafting.count > 1.6 * kept + golden.SIZES["GA-U"]
    assert all(n > golden.SIZES["GA-U"] for role in LABELERS for n in counts("15", ROLES[role].model))
    assert {s.worst.line for s in pass_one() if not s.worst.batch} == {"1", "6"}


def test_a_batch_call_is_expected_to_cost_half(prices: Any) -> None:
    each = {
        line: expected_usd(step, prices) / step.worst.count
        for line in ("6", "7")
        for step in pass_one()
        if step.worst.line == line and "Asks" in step.what
    }
    assert each["7"] * 2 == each["6"]


def test_a_session_may_use_twice_the_output_expected_of_it(prices: Any) -> None:
    for step in pass_one():
        assert expected_usd(step, prices) < spend.estimate([step.worst], prices)
        if step.tokens is not None:
            assert step.worst.max_input_tokens > step.tokens[0]
            assert step.worst.max_output_tokens >= 2 * step.tokens[1]


def test_a_step_without_an_expected_usage_is_an_error(prices: Any) -> None:
    step = next(s for s in pass_one() if s.tokens is not None)
    with pytest.raises(ValueError, match="no expected usage"):
        expected_usd(replace(step, tokens=None), prices)


def test_the_projection_takes_r1s_first_calls_from_r1s_line(prices: Any) -> None:
    """Both halves of R1 are one budget line: what pass 1 runs of it is not counted twice."""
    steps = pass_one()
    early = [s for s in steps if s.worst.line == "7"]
    later = sum((line.usd for line in spend.LINES if line.id in {"4", "5", "7", "8", "9", "13"}), Decimal(0))
    assert projected([], prices, Decimal("0.5")) == Decimal("0.5") + later + spend.HELD_RESERVE_USD
    assert early and projected(early, prices, Decimal(0)) == projected([], prices, Decimal(0))
    pilot = next(s for s in steps if s.worst.line == "6")
    assert projected([pilot], prices, Decimal(0)) - projected([], prices, Decimal(0)) == expected_usd(pilot, prices)


def test_the_estimate_says_whether_the_stop_rule_admits_it(tmp_path: Path, prices: Any, capsys: Any) -> None:
    worst = spend.estimate([s.worst for s in pass_one()], prices)
    room = spend.CAP_USD - spend.HELD_RESERVE_USD - worst
    ledger = book(tmp_path, prices, room)
    before = ledger.path.read_bytes()
    assert print_estimate(pass_one(), prices, ledger) == 0
    said = capsys.readouterr().out
    assert f"at most ${worst:.2f}" in said and "cuts: none" in said
    assert ledger.path.read_bytes() == before
    ledger.record(prices, CLOCK, run_id="past", line="2", provider="openai", model_requested="gpt-6-luna",
                  model_returned="gpt-6-luna", prompt_version="rel-1", input_tokens=1, output_tokens=1,
                  usd=Decimal("0.000001"))  # fmt: skip
    assert print_estimate(pass_one(), prices, ledger) == 0
    assert "cuts: 12" in capsys.readouterr().out
    ledger = book(tmp_path, prices, worst)
    assert print_estimate(pass_one(), prices, ledger) == 1
    assert "stop rule: refused" in capsys.readouterr().out


def test_the_command_reads_the_committed_records_and_no_key(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setattr(answerpass, "print_estimate", lambda steps, prices, ledger: len(steps) and 0)
    assert cli.main(["answers", "estimate"]) == 0
    with pytest.raises(SystemExit):
        cli.main(["answers", "estimate", "--env-file", "x"])
    capsys.readouterr()
