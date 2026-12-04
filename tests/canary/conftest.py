"""The canary suite's fixtures and its report (spec §11.5.2; REQ-E1-08).

The suite reuses the pipeline layer's loopback archive, test clock and CC-NEWS client (``tests/pipeline/conftest.py``).
``make canary`` passes ``--canary-report <path>``: at the end of the session the coverage (``tests/canary/coverage.py``)
and every test's outcome are written there as JSON, the machine-readable file each stage exit report quotes (ADR-015).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.pipeline.conftest import archive, client, sleeps, test_clock

__all__ = ["archive", "client", "sleeps", "test_clock"]

_OUTCOMES: dict[str, str] = {}


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--canary-report", default=None, help="write the canary coverage and result to this JSON file")


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.when == "call" or report.outcome != "passed":
        _OUTCOMES[report.nodeid] = report.outcome if report.when == "call" else f"{report.when} {report.outcome}"


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    target = session.config.getoption("--canary-report")
    if not target:
        return
    from tests.canary.coverage import coverage

    covered = coverage()
    failed = sorted(n for n, o in _OUTCOMES.items() if o != "passed")
    report: dict[str, Any] = {
        "suite": "tests/canary (spec §11.5.2)",
        "coverage": covered,
        "result": {
            "outcome": "pass" if exitstatus == 0 and not failed and not covered["violations"] else "fail",
            "tests": dict(sorted(_OUTCOMES.items())),
            "failed": failed,
        },
    }
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
