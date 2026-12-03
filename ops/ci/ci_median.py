#!/usr/bin/env python3
"""The median `test` run, read from CI history (spec §11.1 M0 exit (5); Appendix G "M0 exit"; §11.6).

Appendix G asks that the median `test` run take at most 8 minutes, read from CI rather than a laptop. The sample is
the newest ``N`` completed `test` jobs that ran pytest to its end, green or red (a docs-only change skips the step),
over every branch and event of ``ci.yml``. A cancelled job (superseded, or stopped at its timeout) is left out unless
it ran at least the bound, so a job that timed out is counted and can only raise the median. A job's time is its
``completed_at`` minus its ``started_at``. Stage-exit reports reuse this reader (the M0 exit report is the first).

    python3 ops/ci/ci_median.py --repo OWNER/NAME [--runs 10] [--token-from-gh]

prints the sample and its median; it exits 1 when the median passes ``--limit-minutes`` (default 8). It reads with a
token from ``GITHUB_TOKEN`` (or ``gh auth token`` with ``--token-from-gh``) and writes nothing. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import statistics
import subprocess
import sys
from collections.abc import Iterator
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


def _in_sample(job: dict[str, Any], seconds: float, limit_minutes: float) -> bool:
    step = {step.get("name"): step.get("conclusion") for step in job.get("steps", [])}.get(WORK_STEP)
    if step in ("success", "failure"):
        return True  # pytest ran to its end
    return step == "cancelled" and seconds >= limit_minutes * 60  # stopped at or past the bound: a timeout counts


def completed_test_runs(
    get_json: GetJson,
    repo: str,
    workflow: str = "ci.yml",
    job_name: str = "test",
    limit_minutes: float = LIMIT_MINUTES,
) -> Iterator[CiRun]:
    """Completed `test` jobs that ran pytest to its end, or were stopped past the bound, newest run first."""
    url = f"{API}/repos/{repo}/actions/workflows/{workflow}/runs?status=completed"
    for run in _paged(get_json, url, "workflow_runs"):
        jobs = get_json(f"{API}/repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
        for job in jobs.get("jobs", []):
            started, completed = _parse_time(job.get("started_at")), _parse_time(job.get("completed_at"))
            if job.get("name") != job_name or not (started and completed):
                continue
            seconds = (completed - started).total_seconds()
            if _in_sample(job, seconds, limit_minutes):
                yield CiRun(int(run["id"]), str(run.get("head_sha", "")), str(run.get("event", "")), started, seconds)


def median_minutes(
    get_json: GetJson, repo: str, runs: int = 10, limit_minutes: float = LIMIT_MINUTES
) -> tuple[float, list[CiRun]]:
    sample: list[CiRun] = []
    for run in completed_test_runs(get_json, repo, limit_minutes=limit_minutes):
        sample.append(run)
        if len(sample) == runs:
            break
    if len(sample) < runs:
        raise LookupError(f"only {len(sample)} `test` runs ran pytest; the median needs {runs}")
    return statistics.median(r.seconds for r in sample) / 60, sample


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--limit-minutes", type=float, default=LIMIT_MINUTES)
    parser.add_argument("--token-from-gh", action="store_true", help="read the token with `gh auth token`")
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "")
    if args.token_from_gh:
        token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
    if not token:
        parser.error("no token: set GITHUB_TOKEN or pass --token-from-gh")
    median, sample = median_minutes(github_get_json(token), args.repo, args.runs, args.limit_minutes)
    for run in sample:
        print(f"run {run.run_id} {run.head_sha[:7]} {run.event} {run.started_at.isoformat()} {run.seconds:.0f} s")
    verdict = "within" if median <= args.limit_minutes else "OVER"
    print(f"median of {len(sample)} `test` runs: {median:.2f} min ({verdict} the {args.limit_minutes:g}-minute bound)")
    return 0 if median <= args.limit_minutes else 1


if __name__ == "__main__":
    sys.exit(main())
