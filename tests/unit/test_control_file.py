"""The VM's reader of ``control/gcp-budget.json`` (Part 09 §9.2 "Effects on the VM", §9.11; REQ-F3-06): what the
capper writes reads back; another month or a ratio below 1.0 is not in force; a missing file reads as none; a file of
another shape is refused without echoing it."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from es_capper.core import parse, render

from es.ops.control_file import CONTROL_FILE, ControlFileError, ControlReading, parse_control, read_control
from tests.support.budget_messages import BUDGET, NOW, message


def test_the_cappers_file_reads_back_with_its_month_ratio_and_age() -> None:
    raw = render(parse(message(BUDGET * Decimal("1.05"))), NOW)
    reading = parse_control(raw)
    assert reading == ControlReading("2027-03", 1.05, NOW)
    assert reading.age(NOW + timedelta(hours=25)) == timedelta(hours=25)
    assert reading.over_budget(NOW) and reading.is_current(NOW)


@pytest.mark.parametrize(
    ("ratio", "at", "in_force"),
    [
        (0.99, NOW, False),
        (1.0, NOW, True),
        (1.2, NOW, True),
        (1.2, datetime(2027, 4, 1, tzinfo=UTC), False),  # another month: ignored
        (1.2, datetime(2027, 2, 28, 23, 59, tzinfo=UTC), False),
    ],
)
def test_in_force_only_for_the_current_utc_month_from_1_0(ratio: float, at: datetime, in_force: bool) -> None:
    assert ControlReading("2027-03", ratio, NOW).over_budget(at) is in_force


def test_a_missing_file_reads_as_none_and_a_present_one_is_read(tmp_path: Path) -> None:
    path = tmp_path / "gcp-budget.json"
    assert read_control(path) is None
    path.write_bytes(render(parse(message(BUDGET)), NOW))
    assert read_control(path) == ControlReading("2027-03", 1.0, NOW)
    assert CONTROL_FILE.name == "gcp-budget.json"


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        {"month": "2027-03", "ratio": 1.0},
        {"month": "2027-03", "ratio": 1.0, "written_at": "2027-03-14T09:30:00Z", "extra": 1},
        {"month": "2027-13", "ratio": 1.0, "written_at": "2027-03-14T09:30:00Z"},
        {"month": "2027-03", "ratio": True, "written_at": "2027-03-14T09:30:00Z"},
        {"month": "2027-03", "ratio": -0.1, "written_at": "2027-03-14T09:30:00Z"},
        {"month": "2027-03", "ratio": "1.2", "written_at": "2027-03-14T09:30:00Z"},
        {"month": "2027-03", "ratio": 1.0, "written_at": "2027-03-14T09:30:00"},
        {"month": "2027-03", "ratio": 1.0, "written_at": "yesterday"},
    ],
)
def test_a_file_of_another_shape_is_refused_without_its_content(body: object) -> None:
    raw = body if isinstance(body, str) else json.dumps(body)
    with pytest.raises(ControlFileError) as caught:
        parse_control(raw)
    assert "yesterday" not in str(caught.value) and "not json" not in str(caught.value)
