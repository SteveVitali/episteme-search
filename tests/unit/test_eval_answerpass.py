"""What M3.9's passes may cost, printed for the operator's go (spec Part 10 §10.10 "Set", "Runs", §10.14 "The rule";
REQ-D3-26; Q-27; ADR-055, ADR-057)."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from es_eval import answerpass, cli, golden, spend
from es_eval.answerpass import expected_usd, pass_one, pass_two, print_beside, print_estimate, projected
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


@pytest.mark.parametrize("plan", [pass_one, pass_two])
def test_a_session_may_use_twice_the_output_expected_of_it(prices: Any, plan: Any) -> None:
    for step in plan():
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
    printed: list[tuple[str, str]] = []

    def estimate(steps: Any, _prices: Any, _ledger: Any, *, name: str = "pass 1", **_: Any) -> int:
        printed.append((steps[0].what, name))
        return 0

    def beside(_steps: Any, _prices: Any, _ledger: Any) -> None:
        printed.append(("", "beside"))

    monkeypatch.setattr(answerpass, "print_estimate", estimate)
    monkeypatch.setattr(answerpass, "print_beside", beside)
    assert cli.main(["answers", "estimate"]) == 0
    assert cli.main(["answers", "estimate", "--pass", "1"]) == 0
    assert printed == [(pass_two()[0].what, "pass 2"), ("", "beside"), (pass_one()[0].what, "pass 1")]
    with pytest.raises(SystemExit):
        cli.main(["answers", "estimate", "--env-file", "x"])
    capsys.readouterr()


# ---- pass 2 (ADR-057) ------------------------------------------------------------------------------------------------


def steps_of(line: str, plan: Any = None) -> list[Any]:
    return [s for s in (plan or pass_two()) if s.worst.line == line]


def test_pass_one_ran_the_items_its_committed_report_lists(tmp_path: Path) -> None:
    assert answerpass.ran_in_pass_one() == {"ask": 33, "summary": 17}
    report = tmp_path / "pilot.json"
    report.write_text(json.dumps({"per_item": [{"item_id": i} for i in ("ga-1", "ga-n-2", "gsum-3")]}), "utf-8")
    assert answerpass.ran_in_pass_one(report) == {"ask": 2, "summary": 1}


def test_r1_runs_what_pass_one_left_of_every_non_reserve_item_and_streams_twenty_in_all() -> None:
    asks = sum(answerpass.non_reserve(name) for name in answerpass.ASK_SETS)
    assert (asks, answerpass.non_reserve("gsum")) == (59, 32)  # GA 40, GA-N 3, GA-U 12, GA-X 4; GSum 32
    plan = pass_two({"ask": 33, "summary": 17})
    streamed, batched, summaries = (s.worst for s in steps_of("7", plan))
    assert (streamed.count, streamed.batch) == (answerpass.R1_STREAMED - answerpass.PILOT, False) == (10, False)
    assert (batched.count, batched.batch) == (16 + 2, True)  # one in ten again, where the pack moved
    assert (summaries.count, summaries.batch) == (2 * (15 + 2), True)  # a summary may be generated twice


def test_r2_and_r3_run_the_dev_answerable_items_and_ga_xs_four_outside_the_reserve() -> None:
    (r23,) = (s.worst for s in steps_of("8"))
    assert (r23.count, r23.batch) == (2 * (30 + 4) + 7, True)
    (judged,) = (s.worst for s in pass_two() if s.what == "judge R2 and R3")
    assert judged.count == 68


def test_the_judge_is_terra_on_the_label_set_the_perturbations_and_every_other_served_answer() -> None:
    calibration = steps_of("4")
    assert {s.worst.model for s in calibration} == {ROLES["faithfulness"].model} == {"gpt-6.1-terra"}
    assert [s.worst.count for s in calibration] == [24, 15, answerpass.PERTURBATIONS]
    runs = steps_of("5")
    assert {s.worst.model for s in runs} == {"gpt-6.1-terra"}
    assert [s.worst.count for s in runs] == [59 - 24, 32 - 15, 68]  # the labelled 39 are judged in calibration


def test_both_labelers_label_the_flags_and_fewer_are_expected_than_allowed(prices: Any) -> None:
    flags = steps_of("13")
    assert [s.worst.model for s in flags] == [ROLES[role].model for role in LABELERS]
    for step in flags:
        assert (step.usual_count, step.worst.count) == answerpass.FLAGGED
        full = expected_usd(replace(step, usual_count=None), prices)
        assert expected_usd(step, prices) * step.worst.count == full * step.usual_count


def test_luna_judges_gs_ms_seeds_and_the_rerank_top_ups_on_line_two() -> None:
    assert [(s.worst.model, s.worst.count) for s in steps_of("2")] == [
        ("gpt-6-luna", answerpass.GS_M_SEEDS),
        ("gpt-6-luna", answerpass.TOP_UP[1]),
    ]
    assert {s.worst.line for s in pass_two()} == {"2", "4", "5", "7", "8", "13"}  # never R6's line 9, nor B or C


def test_after_pass_two_only_r6_and_its_flags_are_ahead(prices: Any) -> None:
    steps, later = pass_two(), answerpass.AFTER_PASS_TWO
    ahead = sum((line.usd for line in spend.LINES if line.id in later), Decimal(0))
    flags = sum((expected_usd(s, prices) for s in steps_of("13", steps)), Decimal(0))
    rest = sum((expected_usd(s, prices) for s in steps), Decimal(0))
    assert projected(steps, prices, Decimal(1), later) == Decimal(1) + rest + ahead - flags + spend.HELD_RESERVE_USD


def test_pass_two_prints_b_c_and_the_room_beside_its_plan(tmp_path: Path, prices: Any, capsys: Any) -> None:
    ledger = book(tmp_path, prices, Decimal(5))
    assert print_estimate(pass_two(), prices, ledger, name="pass 2", later_lines=answerpass.AFTER_PASS_TWO) == 0
    print_beside(pass_two(), prices, ledger)
    said = capsys.readouterr().out
    worst = spend.estimate([s.worst for s in pass_two()], prices)
    room = spend.CAP_USD - spend.HELD_RESERVE_USD - Decimal(5) - worst
    assert "pass 2: expected $" in said and f"at most ${worst:.2f}" in said
    assert "line B" in said and "line C" in said
    assert f"after this plan at its worst, the reserve held: ${room:.2f}" in said
    assert "outside Q-27" in said
