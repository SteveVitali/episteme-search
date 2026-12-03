"""The minutes report and the one throttle function (spec §11.6 "Minutes"; REQ-E1-10; Q-59)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from tests.support.loader import load_script

minutes = load_script("ops/ci/minutes.py")

MONDAY = datetime(2026, 11, 30, 4, 23, tzinfo=UTC)  # synthetic instants for the decision function
assert MONDAY.weekday() == minutes.WEEKLY_WEEKDAY


@pytest.mark.parametrize(
    ("used", "cadence"),
    [(0, "daily"), (1799, "daily"), (1800, "daily"), (1800.5, "weekly"), (1801, "weekly"), (2260, "weekly")],
)
def test_cadence_turns_weekly_above_1800(used: float, cadence: str) -> None:
    assert minutes.THRESHOLD_MINUTES == 1800
    assert minutes.cadence_for(used) == cadence


@pytest.mark.parametrize("job", ["nightly", "eval-replay (scheduled, M1.10)"])
def test_above_1800_a_scheduled_job_runs_once_a_week(job: str) -> None:
    """Above 1,800 minutes in a month, `nightly` and the scheduled `eval-replay` become weekly (§11.6)."""
    week = [MONDAY + timedelta(days=d) for d in range(7)]
    assert [minutes.decide(day, 1801, main_changed=True).run for day in week] == [True] + [False] * 6, job
    assert all(minutes.decide(day, 1800, main_changed=True).run for day in week), job
    assert all(minutes.decide(day, 1801, main_changed=True).cadence == "weekly" for day in week)


def test_unchanged_main_never_runs_on_schedule() -> None:
    decision = minutes.decide(MONDAY, 10, main_changed=False)
    assert not decision.run
    assert "not changed" in decision.reason


def test_a_hand_started_run_always_runs() -> None:
    tuesday = MONDAY + timedelta(days=1)
    decision = minutes.decide(tuesday, 5000, main_changed=False, event="workflow_dispatch")
    assert decision.run
    assert decision.cadence == "weekly"


def test_weekday_is_read_in_utc() -> None:
    local = MONDAY.astimezone(__import__("datetime").timezone(timedelta(hours=-8)))  # Sunday evening at UTC-8
    assert local.weekday() != MONDAY.weekday()
    assert minutes.decide(local, 1801, main_changed=True).run


@pytest.mark.parametrize(
    ("start", "end", "billed"),
    [
        ("2026-11-02T00:00:00Z", "2026-11-02T00:00:01Z", 1),
        ("2026-11-02T00:00:00Z", "2026-11-02T00:01:00Z", 1),
        ("2026-11-02T00:00:00Z", "2026-11-02T00:01:01Z", 2),
        ("2026-11-02T00:00:00Z", "2026-11-02T00:07:59Z", 8),
        ("2026-11-02T00:00:00Z", "2026-11-02T00:00:00Z", 0),
        (None, "2026-11-02T00:00:00Z", 0),
        ("2026-11-02T00:00:00Z", None, 0),
    ],
)
def test_job_minutes_round_up_per_job(start: str | None, end: str | None, billed: int) -> None:
    assert minutes.job_minutes({"started_at": start, "completed_at": end}) == billed


class FakeApi:
    """Answers the three GitHub endpoints the report reads; records every URL."""

    def __init__(self, runs: list[dict[str, Any]], jobs: dict[int, list[dict[str, Any]]], per_page: int = 100) -> None:
        self.runs, self.jobs, self.per_page = runs, jobs, per_page
        self.urls: list[str] = []

    def __call__(self, url: str) -> Any:
        self.urls.append(url)
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        assert parsed.scheme == "https" and parsed.netloc == "api.github.com"
        page = int(query.get("page", ["1"])[0])
        per_page = int(query.get("per_page", ["100"])[0])
        if "/jobs" in parsed.path:
            run_id = int(parsed.path.split("/runs/")[1].split("/")[0])
            items = self.jobs[run_id]
            return {"jobs": items[(page - 1) * per_page : page * per_page]}
        if "/workflows/" in parsed.path:
            return {"workflow_runs": self.runs}
        return {"workflow_runs": self.runs[(page - 1) * per_page : page * per_page]}


def _job(name: str, seconds: int, conclusion: str = "success") -> dict[str, Any]:
    start = datetime(2026, 11, 3, tzinfo=UTC)
    return {
        "name": name,
        "conclusion": conclusion,
        "started_at": start.isoformat().replace("+00:00", "Z"),
        "completed_at": (start + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z"),
    }


def test_month_minutes_sums_every_job_of_every_run_this_month() -> None:
    runs = [{"id": i, "head_sha": f"{i:040x}"} for i in range(1, 151)]  # two pages of runs
    jobs = {i: [_job("test", 61), _job("images", 30)] for i in range(1, 151)}
    api = FakeApi(runs, jobs)
    assert minutes.month_minutes(api, "o/r", MONDAY + timedelta(days=2)) == 150 * (2 + 1)
    first = parse_qs(urlparse(api.urls[0]).query)
    assert first["created"] == [">=2026-12-01"]


def test_last_completed_sha_skips_runs_whose_work_was_throttled() -> None:
    runs = [{"id": 2, "head_sha": "b" * 40}, {"id": 1, "head_sha": "a" * 40}]
    jobs = {2: [_job("minutes", 10), _job("nightly", 0, "skipped")], 1: [_job("minutes", 10), _job("nightly", 300)]}
    api = FakeApi(runs, jobs)
    assert minutes.last_completed_sha(api, "o/r", "nightly.yml", "nightly") == "a" * 40
    assert minutes.last_completed_sha(FakeApi([], {}), "o/r", "nightly.yml", "nightly") is None


def test_the_client_reaches_only_the_github_api() -> None:
    get_json = minutes.github_get_json("token-not-used")
    with pytest.raises(ValueError, match="non-GitHub-API"):
        get_json("https://example.invalid/repos/o/r")


def test_main_refuses_to_run_without_the_workflow_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert minutes.main(["--repo", "o/r", "--workflow", "nightly.yml", "--work-job", "nightly", "--sha", "a" * 40]) == 2
