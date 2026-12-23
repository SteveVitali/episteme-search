"""RB-8's tabletop: step 3 and step 4 of Part 10 §10.2's window ladder (M4c.6 AC-3; REQ-F3-04, REQ-D2-09; ADR-080
decision 7). A synthetic post-lever reading of 4.1 GB at the default 90 days gives 75; at or under the 4.0 GB alert the
window stays; below 30 days nothing changes and the operator is asked. Integers only, so no reading rounds wrongly."""

from __future__ import annotations

import argparse
from fractions import Fraction
from math import floor

import pytest

from es.config.ops import load_ops
from es.config.policy import load_policy_defaults
from es.ops.window_ladder import LadderStep, gigabytes, ladder_step, render

GB = 10**9
ALERT = load_ops().hot_set.alert_bytes


def test_the_tabletop_lowers_the_default_window_to_75_at_a_post_lever_reading_of_4_1_gb() -> None:
    default = load_policy_defaults()["window_days"]
    assert (default, ALERT) == (90, 4 * GB)  # §10.2's default and alert, from their configuration
    step = ladder_step(default, gigabytes("4.1"), ALERT)
    assert step == LadderStep("set", 90, 4_100_000_000, 75)
    assert "step 3 gives 75" in render(step, ALERT) and "es-admin window set 75 --reason <text>" in render(step, ALERT)


@pytest.mark.parametrize("reading", ["0", "3.5", "4.0"])
def test_at_or_under_the_alert_the_window_stays(reading: str) -> None:
    step = ladder_step(90, gigabytes(reading), ALERT)
    assert (step.action, step.proposed_days) == ("keep", None)
    assert "keep the window" in render(step, ALERT)


@pytest.mark.parametrize(("window", "reading", "expected"), [
    (90, "4.000000001", 75), (90, "4.2", 75), (90, "4.21", 70), (75, "4.1", 60), (60, "5.0", 40), (90, "10.5", 30),
])  # fmt: skip
def test_step_3_is_section_10_2s_formula_exactly(window: int, reading: str, expected: int) -> None:
    """floor(window * 3.5 / GB / 5) * 5, in exact arithmetic: 90 * 3.5 / 4.2 is 75, not 74.99... (one step lower)."""
    exact = floor(Fraction(window) * Fraction(35, 10) / Fraction(reading) / 5) * 5
    step = ladder_step(window, gigabytes(reading), ALERT)
    assert step.proposed_days == exact == expected and step.action == "set"


def test_below_30_days_nothing_changes_and_the_operator_is_asked() -> None:
    step = ladder_step(90, gigabytes("11"), ALERT)
    assert (step.action, step.proposed_days) == ("ask", 25)
    assert "below 30: change nothing, ask the operator" in render(step, ALERT)


@pytest.mark.parametrize("text", ["four", "-1", "nan", "inf", ""])
def test_a_reading_that_is_not_a_number_of_gb_is_refused(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        gigabytes(text)


@pytest.mark.parametrize(("window", "reading", "alert"), [(0, 1, 1), (90, -1, 1), (90, 1, 0)])
def test_nonsense_inputs_are_refused(window: int, reading: int, alert: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        ladder_step(window, reading, alert)
