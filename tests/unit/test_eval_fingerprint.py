"""Judge fingerprints and the calibration book (spec Part 10 §10.8 "Change of judge"; REQ-D3-12; M1.8a AC-3).
Tier 1: no network, no vendor."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from es_eval.fingerprint import (
    CalibrationBook,
    CalibrationRefusedError,
    JudgeChangedError,
    JudgeKey,
    Prompt,
    check_returned,
    require_calibrated,
)

from es.clock import FakeClock

CLOCK = FakeClock(datetime(2026, 9, 25, 12, 0, tzinfo=UTC))
REL_1 = Prompt("rel-1", "Grade each document 0 to 3 for the query.")
KEY = JudgeKey.of("relevance", "gpt-6-luna", REL_1, "low")
RETURNED = "gpt-6-luna-2026-11-01"


@pytest.fixture
def book(tmp_path: Path) -> CalibrationBook:
    return CalibrationBook(tmp_path / "calibration.jsonl")


def test_a_judge_without_a_calibration_record_is_refused(book: CalibrationBook) -> None:
    with pytest.raises(CalibrationRefusedError, match="no calibration record"):
        require_calibrated(book, KEY)


def test_a_passing_record_admits_the_run_and_names_the_calibrated_model(book: CalibrationBook) -> None:
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict="pass", run_id="cal-1", figures={"kappa": 0.71})
    record = require_calibrated(book, KEY)
    assert record.model_returned == RETURNED and record.at == "2026-09-25T12:00:00Z"


@pytest.mark.parametrize(
    "changed",
    [
        JudgeKey.of("relevance", "gpt-6-luna", Prompt("rel-2", REL_1.text), "low"),  # a new prompt version
        JudgeKey.of("relevance", "gpt-6-luna", Prompt("rel-1", REL_1.text + " Be strict."), "low"),  # same version
        JudgeKey.of("relevance", "gpt-6-luna", REL_1, "medium"),  # another effort
        JudgeKey.of("relevance", "gpt-6.1-terra", REL_1, "low"),  # another requested model
        JudgeKey.of("faithfulness", "gpt-6-luna", REL_1, "low"),  # another role
    ],
)
def test_a_changed_prompt_effort_model_or_role_finds_no_passing_record(
    book: CalibrationBook, changed: JudgeKey
) -> None:
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict="pass", run_id="cal-1")
    with pytest.raises(CalibrationRefusedError):
        require_calibrated(book, changed)


@pytest.mark.parametrize("verdict", ["fail", "invalidated"])
def test_the_latest_record_decides(book: CalibrationBook, verdict: str) -> None:
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict="pass", run_id="cal-1")
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict=verdict, run_id="cal-2")
    with pytest.raises(CalibrationRefusedError, match=f"latest calibration is {verdict}"):
        require_calibrated(book, KEY)
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict="pass", run_id="cal-3")  # re-calibrated
    assert require_calibrated(book, KEY).run_id == "cal-3"


def test_a_changed_returned_model_string_invalidates_the_record_and_refuses_the_next_run(book: CalibrationBook) -> None:
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict="pass", run_id="cal-1")
    record = require_calibrated(book, KEY)
    check_returned(book, record, RETURNED, CLOCK, "run-1")  # the same string: nothing happens
    assert len(book.records()) == 1
    with pytest.raises(JudgeChangedError, match="invalidated"):
        check_returned(book, record, "gpt-6-luna-2027-01-15", CLOCK, "run-1")
    last = book.records()[-1]
    assert (last.verdict, last.run_id, last.figures) == ("invalidated", "run-1", {"returned": "gpt-6-luna-2027-01-15"})
    with pytest.raises(CalibrationRefusedError):
        require_calibrated(book, KEY)


def test_the_book_is_appended_and_holds_identifiers_and_figures_only(book: CalibrationBook) -> None:
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict="pass", run_id="cal-1", figures={"kappa": 0.71})
    first = book.path.read_text(encoding="utf-8")
    book.append(CLOCK, KEY, model_returned=RETURNED, verdict="fail", run_id="cal-2")
    assert book.path.read_text(encoding="utf-8").startswith(first)
    row = json.loads(first)
    assert REL_1.text not in first and row["prompt_sha256"] == REL_1.sha256
    with pytest.raises(ValueError, match="one of"):
        book.append(CLOCK, KEY, model_returned=RETURNED, verdict="maybe", run_id="cal-3")
    with pytest.raises(ValueError, match="names the returned model"):
        book.append(CLOCK, KEY, model_returned="", verdict="pass", run_id="cal-3")
