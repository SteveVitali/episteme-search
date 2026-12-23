"""The median `test` run read from CI history (spec §11.1 M0 exit (5); Appendix G "M0 exit"; ``ops/ci/ci_median.py``).
Against a fake GitHub API: no network."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import pytest

from tests.support.loader import load_script

ci_median = load_script("ops/ci/ci_median.py")
WORK = ci_median.WORK_STEP


def _job(seconds: int, *, work: str = "success", conclusion: str = "success", name: str = "test") -> dict[str, Any]:
    return {
        "name": name,
        "conclusion": conclusion,
        "started_at": "2026-09-01T10:00:00Z",
        "completed_at": f"2026-09-01T10:{seconds // 60:02d}:{seconds % 60:02d}Z",
        "steps": [{"name": "Classify the change", "conclusion": "success"}, {"name": WORK, "conclusion": work}],
    }


def _api(jobs_by_run: dict[int, list[dict[str, Any]]]) -> Any:
    runs = [{"id": run_id, "head_sha": f"{run_id:07d}abc", "event": "pull_request"} for run_id in jobs_by_run]

    def get_json(url: str) -> Any:
        path = urlparse(url).path
        if path.endswith("/workflows/ci.yml/runs"):
            return {"workflow_runs": runs if "page=1" in url else []}
        run_id = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": jobs_by_run[run_id]}

    return get_json


def test_the_median_is_over_the_newest_runs_that_ran_pytest() -> None:
    jobs = {
        1: [_job(600)],  # 10 min
        2: [_job(30, work="skipped")],  # docs-only: not in the sample
        3: [_job(20, conclusion="cancelled", work="cancelled")],  # superseded early: not in the sample
        4: [_job(120)],
        5: [_job(500, conclusion="failure", work="failure")],  # red, but pytest ran to its end: in the sample
        6: [_job(180), _job(999, name="lint")],
        7: [_job(1500, conclusion="cancelled", work="cancelled")],  # stopped past the bound (a timeout): counted
        8: [_job(240)],
    }
    median, sample = ci_median.median_minutes(_api(jobs), "o/r", runs=5)
    assert [run.run_id for run in sample] == [1, 4, 5, 6, 7]
    assert median == 500 / 60  # 600, 120, 500, 180, 1500 s → 500 s


def test_too_few_runs_is_an_error_not_a_median() -> None:
    with pytest.raises(LookupError, match="only 1"):
        ci_median.median_minutes(_api({1: [_job(60)]}), "o/r", runs=10)


def test_the_bound_is_8_minutes(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert ci_median.LIMIT_MINUTES == 8.0
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    for seconds, code in ((480, 0), (481, 1)):
        api = _api({n: [_job(seconds)] for n in range(1, 11)})
        monkeypatch.setattr(ci_median, "github_get_json", lambda token, api=api: api)
        assert ci_median.main(["--repo", "o/r"]) == code
    assert "OVER the 8-minute bound" in capsys.readouterr().out


def _dated_api(started: dict[int, tuple[str, int]]) -> Any:
    """Runs listed newest created first (by falling id), each with one `test` job: its start and its seconds."""
    jobs, runs = {}, []
    for run_id, (at, seconds) in started.items():
        begin = datetime.fromisoformat(at)
        end = (begin + timedelta(seconds=seconds)).isoformat()
        jobs[run_id] = [_job(seconds) | {"started_at": at, "completed_at": end}]
        runs.append({"id": run_id, "head_sha": f"{run_id:07d}abc", "event": "push", "updated_at": end})
    inner = _api(jobs)

    def get_json(url: str) -> Any:
        return {"workflow_runs": runs if "page=1" in url else []} if "/workflows/" in url else inner(url)

    return get_json


STARTED = {
    9: ("2026-09-01T15:00:00+00:00", 900),  # past the first three: not in the sample
    8: ("2026-09-01T14:00:00+00:00", 240),
    7: ("2026-09-01T13:00:00+00:00", 999),  # a head without the change: excluded by hand
    6: ("2026-09-01T12:00:00+00:00", 300),  # exactly at the time
    5: ("2026-09-01T11:59:59+00:00", 800),  # still running at the time, started before it
    4: ("2026-09-01T13:30:00+00:00", 360),  # created before the time, rerun after it
    3: ("2026-09-01T09:00:00+00:00", 800),
}


def test_since_takes_the_first_runs_after_a_time_oldest_first(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr(ci_median, "github_get_json", lambda token: _dated_api(STARTED))
    command = ["--repo", "o/r", "--runs", "3", "--since", "2026-09-01T12:00:00Z"]
    assert ci_median.main([*command, "--exclude", "7"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split(" 00000")[0] for line in lines[:-1]] == ["left out: run 7", "run 6", "run 4", "run 8"]
    assert lines[-1].startswith("median of 3 `test` runs: 5.00 min (within")
    assert ci_median.main(command) == 0  # without --exclude: 6, 7 and 4
    assert "median of 3 `test` runs: 6.00 min" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        ci_median.main(["--repo", "o/r", "--since", "2026-09-01T12:00:00"])  # no offset


def test_exclude_also_applies_to_the_newest_runs() -> None:
    median, sample = ci_median.median_minutes(_api({n: [_job(60 * n)] for n in (1, 2, 3)}), "o/r", 2, exclude=[1])
    assert [run.run_id for run in sample] == [2, 3] and median == 2.5


IMAGES_STEP = "Migrate and schema tests on the built db"
IMAGES = ["--workflow", "images.yml", "--job", "images", "--step", IMAGES_STEP]


def _images_api(runs: dict[int, tuple[str, list[dict[str, Any]]]]) -> Any:
    """The `images` workflow's runs (event, jobs); any other workflow's list is a failure of the reader."""
    listed = [{"id": run_id, "head_sha": f"{run_id:07d}abc", "event": event} for run_id, (event, _) in runs.items()]

    def get_json(url: str) -> Any:
        path = urlparse(url).path
        if "/workflows/" in path:
            assert path.endswith("/workflows/images.yml/runs"), url
            return {"workflow_runs": listed if "page=1" in url else []}
        return {"jobs": runs[int(path.split("/runs/")[1].split("/")[0])][1]}

    return get_json


def _images_job(seconds: int, *, work: str = "success", name: str = "images") -> dict[str, Any]:
    job = _job(seconds, work=work, name=name)
    job["steps"] = [{"name": "Image tests", "conclusion": "success"}, {"name": IMAGES_STEP, "conclusion": work}]
    return job


def test_another_job_is_read_by_its_workflow_job_step_and_events(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """M4c.2a: the `images` read keeps its job, the runs whose db step ran to its end, and the events it names."""
    runs = {
        1: ("pull_request", [_images_job(300)]),
        2: ("push", [_images_job(900)]),  # an event the read leaves out
        3: ("workflow_dispatch", [_images_job(400), _job(999)]),  # a job of another name is not read
        4: ("pull_request", [_images_job(60, work="skipped")]),  # the db step did not run
        5: ("pull_request", [_images_job(500, work="failure")]),  # red, but the step ran to its end
    }
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr(ci_median, "github_get_json", lambda token: _images_api(runs))
    events = ["--event", "pull_request", "--event", "workflow_dispatch"]
    command = ["--repo", "o/r", "--runs", "3", "--limit-minutes", "7.5", *IMAGES, *events]
    assert ci_median.main(command) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[1] for line in lines[:-1]] == ["1", "3", "5"]
    assert lines[-1] == "median of 3 `images` runs: 6.67 min (within the 7.5-minute bound)"
    assert ci_median.main([*command[:-4], "--event", "push", "--runs", "1"]) == 1  # 15 min, over 7.5
    assert "median of 1 `images` runs: 15.00 min (OVER the 7.5-minute bound)" in capsys.readouterr().out
    with pytest.raises(LookupError, match=r"only 3 `images` runs ran 'Migrate and schema tests on the built db'"):
        ci_median.median_minutes(
            _images_api(runs), "o/r", 4, workflow="images.yml", job_name="images", work_step=IMAGES_STEP,
            events=("pull_request", "workflow_dispatch"),
        )  # fmt: skip


def test_without_the_new_options_the_reader_reads_the_test_job_over_every_event() -> None:
    """The defaults are today's: ``ci.yml``, the job `test`, pytest's step, every event."""
    jobs = {1: [_job(120)], 2: [_job(240)]}
    events = {1: "push", 2: "workflow_dispatch"}
    inner = _api(jobs)

    def get_json(url: str) -> Any:
        listed = inner(url)
        for run in listed.get("workflow_runs", []):
            run["event"] = events[run["id"]]
        return listed

    median, sample = ci_median.median_minutes(get_json, "o/r", runs=2)
    assert [run.event for run in sample] == ["push", "workflow_dispatch"] and median == 3.0
    parser_defaults = {"workflow": "ci.yml", "job": "test", "step": WORK, "event": []}
    seen: dict[str, Any] = {}

    def fake_median(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise SystemExit(0)

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GITHUB_TOKEN", "t")
        patch.setattr(ci_median, "median_minutes", fake_median)
        with pytest.raises(SystemExit):
            ci_median.main(["--repo", "o/r"])
    assert {
        "workflow": seen["workflow"],
        "job": seen["job_name"],
        "step": seen["work_step"],
        "event": seen["events"],
    } == (parser_defaults)
