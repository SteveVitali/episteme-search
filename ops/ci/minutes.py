#!/usr/bin/env python3
"""The CI minutes report and the minutes throttle (spec §11.6 "Minutes"; REQ-E1-10; Q-59).

One decision function, ``decide``, serves every scheduled heavy job: ``nightly`` uses it from M0.1 and the
scheduled ``eval-replay`` of M1.10 reuses it. Above ``THRESHOLD_MINUTES`` in a calendar month (UTC) those jobs run
weekly, on ``WEEKLY_WEEKDAY``, until the month ends; at or below it they run daily. Either way a scheduled job runs
only when ``main`` changed since its last completed run. A job may name a work step (``--work-step``; M1.10a,
ADR-040): a run is then completed only when that step succeeded, in a run created in the current UTC month, so
``eval-replay``'s materializing runs (measure skipped) keep the schedule working until the month's slice is measured.

The report reads run timings with the workflow's own read token (``GITHUB_TOKEN`` with ``actions: read``); it adds
no secret (I-8). That token sees this repository only, so the count is this repository's Linux job minutes: GitHub's
account billing endpoint needs a user token, which CI may not hold (ADR-002).

    python3 ops/ci/minutes.py --repo OWNER/NAME --workflow nightly.yml --work-job nightly --sha SHA [--event E]
        [--work-step "<step name>"]

prints the report and writes ``run``, ``cadence`` and ``minutes`` to ``GITHUB_OUTPUT``. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

THRESHOLD_MINUTES = 1800
WEEKLY_WEEKDAY = 0  # Monday, UTC
API = "https://api.github.com"

Cadence = Literal["daily", "weekly"]
GetJson = Callable[[str], Any]


@dataclass(frozen=True)
class Decision:
    run: bool
    cadence: Cadence
    reason: str


def cadence_for(month_minutes: float, threshold: float = THRESHOLD_MINUTES) -> Cadence:
    """Daily at or below the threshold, weekly above it (spec §11.6: "Above 1,800 ...")."""
    return "weekly" if month_minutes > threshold else "daily"


def decide(now: datetime, month_minutes: float, main_changed: bool, event: str = "schedule") -> Decision:
    """Whether a scheduled heavy job (``nightly``, the scheduled ``eval-replay``) does its work now."""
    cadence = cadence_for(month_minutes)
    if event == "workflow_dispatch":
        return Decision(True, cadence, "started by hand: the throttle applies to scheduled runs only")
    if not main_changed:
        return Decision(False, cadence, "main has not changed since the last completed run")
    if cadence == "weekly" and now.astimezone(UTC).weekday() != WEEKLY_WEEKDAY:
        return Decision(
            False,
            cadence,
            f"{month_minutes:.0f} minutes this month exceed {THRESHOLD_MINUTES}: weekly until the month ends",
        )
    return Decision(True, cadence, f"{cadence} cadence; main changed")


# --------------------------------------------------------------------------------------------------------------
# Reading the timings


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def job_minutes(job: dict[str, Any]) -> int:
    """Billed minutes of one job: its run time rounded up to the next whole minute, as GitHub bills Linux jobs."""
    started, completed = _parse_time(job.get("started_at")), _parse_time(job.get("completed_at"))
    if started is None or completed is None or completed <= started:
        return 0
    return math.ceil((completed - started).total_seconds() / 60)


def _paged(get_json: GetJson, url: str, key: str, per_page: int = 100) -> Iterator[dict[str, Any]]:
    page = 1
    while True:
        sep = "&" if "?" in url else "?"
        body = get_json(f"{url}{sep}per_page={per_page}&page={page}")
        items = body.get(key, [])
        yield from items
        if len(items) < per_page:
            return
        page += 1


def month_start(now: datetime) -> datetime:
    now = now.astimezone(UTC)
    return datetime(now.year, now.month, 1, tzinfo=UTC)


def month_minutes(get_json: GetJson, repo: str, now: datetime) -> int:
    """This repository's billed Linux job minutes for runs created in the current UTC month."""
    since = month_start(now).strftime("%Y-%m-%d")
    runs_url = f"{API}/repos/{repo}/actions/runs?created=" + urllib.parse.quote(f">={since}")
    total = 0
    for run in _paged(get_json, runs_url, "workflow_runs"):
        jobs_url = f"{API}/repos/{repo}/actions/runs/{run['id']}/jobs?filter=all"
        total += sum(job_minutes(job) for job in _paged(get_json, jobs_url, "jobs"))
    return total


def _completed(job: dict[str, Any], work_job: str, work_step: str | None) -> bool:
    if job.get("name") != work_job or job.get("conclusion") != "success":
        return False
    if work_step is None:
        return True
    return any(s.get("name") == work_step and s.get("conclusion") == "success" for s in job.get("steps") or [])


def last_completed_sha(
    get_json: GetJson,
    repo: str,
    workflow: str,
    work_job: str,
    scan: int = 30,
    *,
    work_step: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """The head commit of the newest successful run on main whose ``work_job`` succeeded (not skipped).

    With ``work_step`` (M1.10a, ADR-040) a run counts as completed only when that step of the job succeeded too and
    the run was created in ``now``'s UTC month: a scheduled ``eval-replay`` that only materialized (its measure step
    skipped) or measured under last month's cache key leaves ``main`` "changed", so the next scheduled run works."""
    if work_step is not None and now is None:
        raise ValueError("work_step needs now: a completed run is one of the current UTC month")
    url = f"{API}/repos/{repo}/actions/workflows/{workflow}/runs?branch=main&status=success&per_page={scan}"
    for run in get_json(url).get("workflow_runs", []):
        if work_step is not None and now is not None:
            created = _parse_time(run.get("created_at"))
            if created is None or created < month_start(now):
                continue
        jobs = get_json(f"{API}/repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
        if any(_completed(j, work_job, work_step) for j in jobs.get("jobs", [])):
            sha = run.get("head_sha")
            return str(sha) if sha else None
    return None


def github_get_json(token: str) -> GetJson:
    def get_json(url: str) -> Any:
        if not url.startswith(API + "/"):
            raise ValueError(f"refusing a non-GitHub-API URL: {url}")
        request = urllib.request.Request(  # noqa: S310 - the scheme and host are fixed above
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return json.load(response)

    return get_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--workflow", required=True, help="workflow file name, e.g. nightly.yml")
    parser.add_argument("--work-job", required=True, help="the job whose success marks a completed run")
    parser.add_argument("--sha", required=True, help="the commit of main this run would test")
    parser.add_argument("--event", default="schedule")
    parser.add_argument(
        "--work-step",
        default=None,
        help="a step of the work job that must have succeeded too, in a run of this UTC month (eval-replay's measure)",
    )
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("minutes: GITHUB_TOKEN is not set", file=sys.stderr)
        return 2
    get_json = github_get_json(token)
    # The one wall-clock read here: CI tooling outside es/, so the clock lint does not apply (spec §11.3 scopes es/).
    now = datetime.now(UTC)
    minutes = month_minutes(get_json, args.repo, now)
    last = last_completed_sha(get_json, args.repo, args.workflow, args.work_job, work_step=args.work_step, now=now)
    decision = decide(now, minutes, main_changed=(last != args.sha), event=args.event)
    report = [
        f"## CI minutes, {month_start(now):%Y-%m} (UTC)",
        "",
        f"- This repository's billed Linux job minutes so far this month: **{minutes}**"
        f" (throttle above {THRESHOLD_MINUTES}; the account's other repositories are not visible to this token).",
        f"- Cadence of scheduled heavy jobs: **{decision.cadence}**.",
        f"- `{args.workflow}` / `{args.work_job}`{f' / step `{args.work_step}`' if args.work_step else ''} at "
        f"{args.sha[:7]}: last completed at "
        f"{(last or 'none')[:7]}; runs now: **{'yes' if decision.run else 'no'}** ({decision.reason}).",
    ]
    text = "\n".join(report)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(f"run={'true' if decision.run else 'false'}\ncadence={decision.cadence}\nminutes={minutes}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
