"""§11.5.1 row 5: the problem slugs and notice codes against their reviewed snapshot (spec Part 01 §1.6.3, §1.7;
REQ-B1-05). Moved here from M1.1a's ``tests/unit/test_api_problems.py``. An addition is reviewed by adding it to
``tests/fixtures/api/registry_snapshot.json`` in the same change; a rename, a removal or a changed status fails.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from es.api.envelope import NOTICE_CODES
from es.api.problems import PROBLEMS

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "tests" / "fixtures" / "api" / "registry_snapshot.json"


def current() -> dict[str, Any]:
    return {"problem_slugs": {s: p.status for s, p in PROBLEMS.items()}, "notice_codes": list(NOTICE_CODES)}


def snapshot_breaks(now: dict[str, Any], reviewed: dict[str, Any]) -> list[str]:
    """§11.5.1 row 5: a removed or renamed slug or code, a changed status, or an addition nobody reviewed."""
    found = []
    for kind in ("problem_slugs", "notice_codes"):
        old, new = set(reviewed[kind]), set(now[kind])
        found += [f"{kind}: {x} removed or renamed" for x in sorted(old - new)]
        found += [f"{kind}: {x} added without updating the snapshot" for x in sorted(new - old)]
    found += [f"problem_slugs: {s} changed status" for s in reviewed["problem_slugs"]
              if s in now["problem_slugs"] and now["problem_slugs"][s] != reviewed["problem_slugs"][s]]  # fmt: skip
    return found


def test_the_registries_match_their_reviewed_snapshot() -> None:
    reviewed = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert snapshot_breaks(current(), reviewed) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda s: s["problem_slugs"].pop("quota-exceeded"), "quota-exceeded removed"),
        (lambda s: s["problem_slugs"].update({"rate-limit": s["problem_slugs"].pop("rate-limited")}), "rate-limited"),
        (lambda s: s["notice_codes"].remove("window-clamped"), "window-clamped removed"),
        (lambda s: s["problem_slugs"].update({"not-found": 410}), "not-found changed status"),
        (lambda s: s["notice_codes"].append("brand-new"), "brand-new added"),
    ],
)
def test_the_snapshot_fails_on_a_rename_removal_or_unreviewed_change(change: Any, expected: str) -> None:
    reviewed = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    changed = current()
    change(changed)
    assert any(expected in line for line in snapshot_breaks(changed, reviewed))
