#!/usr/bin/env python3
"""The median `test` run, read from CI history (spec §11.1 M0 exit (5); Appendix G "M0 exit"; §11.6), or the median of
another job (M4c.2a: `images`).

Appendix G asks that the median `test` run take at most 8 minutes, read from CI rather than a laptop. The sample is
the newest ``N`` completed `test` jobs that ran pytest to its end, green or red (a docs-only change skips the step),
over every branch and event of ``ci.yml``. A cancelled job (superseded, or stopped at its timeout) is left out unless
it ran at least the bound, so a job that timed out is counted and can only raise the median. A job's time is its
``completed_at`` minus its ``started_at``. Stage-exit reports reuse this reader (the M0 exit report is the first).

    python3 ops/ci/ci_median.py --repo OWNER/NAME [--runs 10] [--token-from-gh] [--since TIME] [--exclude RUN_ID ...]

prints the sample and its median; it exits 1 when the median passes ``--limit-minutes`` (default 8). With ``--since``
(an ISO 8601 time with its offset) the sample is the first ``N`` such jobs that started at or after it, oldest first:
the reading after a change lands (M3.4c). ``--exclude`` leaves a run out and prints it. The tool reads with a
token from ``GITHUB_TOKEN`` (or ``gh auth token`` with ``--token-from-gh``) and writes nothing. Standard library only.

``--workflow``, ``--job`` and ``--step`` name another job and the step that must have run to its end, and ``--event``
(repeatable) keeps only runs of those events; their defaults read `test` as above, over every event. The `images` read
(M4c.2a; its 7.5-minute target, half its timeout):

    python3 ops/ci/ci_median.py --repo OWNER/NAME --token-from-gh --workflow images.yml --job images \
      --step "Migrate and schema tests on the built db" --event pull_request --event workflow_dispatch \
      --limit-minutes 7.5
"""

from __future__ import annotations

import argparse
import os
import statistics
import subprocess
import sys
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from minutes import API, GetJson, _paged, _parse_time, github_get_json

WORK_STEP = "pytest (default selection, the Postgres layer included)"
LIMIT_MINUTES = 8.0


@dataclass(frozen=True)
class CiRun:
    run_id: int
    head_sha: str
    event: str
    started_at: datetime
    seconds: float


def _in_sample(job: dict[str, Any], seconds: float, limit_minutes: float, work_step: str = WORK_STEP) -> bool:
    step = {step.get("name"): step.get("conclusion") for step in job.get("steps", [])}.get(work_step)
    if step in ("success", "failure"):
        return True  # the work step ran to its end
    return step == "cancelled" and seconds >= limit_minutes * 60  # stopped at or past the bound: a timeout counts


def completed_test_runs(
    get_json: GetJson,
    repo: str,
    workflow: str = "ci.yml",
    job_name: str = "test",
    limit_minutes: float = LIMIT_MINUTES,
    *,
    since: datetime | None = None,
    work_step: str = WORK_STEP,
    events: Collection[str] = (),
) -> Iterator[CiRun]:
    """Completed ``job_name`` jobs that ran ``work_step`` to its end, or were stopped past the bound, newest run first;
    with ``since``, those that started at or after it; with ``events``, only runs of those events."""
    url = f"{API}/repos/{repo}/actions/workflows/{workflow}/runs?status=completed"
    for run in _paged(get_json, url, "workflow_runs"):
        if events and run.get("event") not in events:
            continue
        # Every page is read: runs are listed by creation, and a rerun starts later than that. A run last updated before
        # ``since`` has no job that started after it, so its jobs are not read.
        if since and (updated := _parse_time(run.get("updated_at"))) and updated < since:
            continue
        jobs = get_json(f"{API}/repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
        for job in jobs.get("jobs", []):
            started, completed = _parse_time(job.get("started_at")), _parse_time(job.get("completed_at"))
            if job.get("name") != job_name or not (started and completed):
                continue
            seconds = (completed - started).total_seconds()
            if since and started < since:
                continue
            if _in_sample(job, seconds, limit_minutes, work_step):
                yield CiRun(int(run["id"]), str(run.get("head_sha", "")), str(run.get("event", "")), started, seconds)


def _line(run: CiRun) -> str:
    return f"run {run.run_id} {run.head_sha[:7]} {run.event} {run.started_at.isoformat()} {run.seconds:.0f} s"


def _instant(text: str) -> datetime:
    instant = _parse_time(text)
    if instant is None or instant.tzinfo is None:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time with its offset")
    return instant


def median_minutes(
    get_json: GetJson,
    repo: str,
    runs: int = 10,
    limit_minutes: float = LIMIT_MINUTES,
    *,
    since: datetime | None = None,
    exclude: Collection[int] = (),
    workflow: str = "ci.yml",
    job_name: str = "test",
    work_step: str = WORK_STEP,
    events: Collection[str] = (),
) -> tuple[float, list[CiRun]]:
    """The median of the newest ``runs`` of the sample, or of the first ``runs`` from ``since`` on, oldest first."""
    found = completed_test_runs(
        get_json, repo, workflow, job_name, limit_minutes, since=since, work_step=work_step, events=events
    )
    if since:
        found = iter(sorted(found, key=lambda run: run.started_at))
    sample: list[CiRun] = []
    for run in found:
        if run.run_id in exclude:
            print(f"left out: {_line(run)}")
            continue
        sample.append(run)
        if len(sample) == runs:
            break
    if len(sample) < runs:
        raise LookupError(f"only {len(sample)} `{job_name}` runs ran {work_step!r}; the median needs {runs}")
    return statistics.median(r.seconds for r in sample) / 60, sample


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--limit-minutes", type=float, default=LIMIT_MINUTES)
    parser.add_argument("--since", type=_instant, help="the first runs that started at or after this time")
    parser.add_argument("--exclude", type=int, action="append", default=[], metavar="RUN_ID", help="leave this run out")
    parser.add_argument("--token-from-gh", action="store_true", help="read the token with `gh auth token`")
    parser.add_argument("--workflow", default="ci.yml", help="the workflow file (default ci.yml)")
    parser.add_argument("--job", default="test", help="the job's name (default test)")
    parser.add_argument("--step", default=WORK_STEP, help="the step that must have run to its end (default pytest's)")
    parser.add_argument("--event", action="append", default=[], help="keep only runs of this event (repeatable)")
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "")
    if args.token_from_gh:
        token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
    if not token:
        parser.error("no token: set GITHUB_TOKEN or pass --token-from-gh")
    median, sample = median_minutes(
        github_get_json(token),
        args.repo,
        args.runs,
        args.limit_minutes,
        since=args.since,
        exclude=args.exclude,
        workflow=args.workflow,
        job_name=args.job,
        work_step=args.step,
        events=args.event,
    )
    for run in sample:
        print(_line(run))
    verdict = "within" if median <= args.limit_minutes else "OVER"
    bound = f"{args.limit_minutes:g}-minute bound"
    print(f"median of {len(sample)} `{args.job}` runs: {median:.2f} min ({verdict} the {bound})")
    return 0 if median <= args.limit_minutes else 1


if __name__ == "__main__":
    sys.exit(main())
