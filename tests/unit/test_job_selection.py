"""The `test` job's three pytest targets run the default selection (spec §11.4.1, §11.4.3, §11.6; REQ-E1-09; M3.4c
AC-2). A file of its own: it is one long test, and a file is what a worker takes."""

from __future__ import annotations

from tests.support import selection
from tests.support.pins import REPO_ROOT


def test_the_job_s_targets_collect_the_default_selection_each_test_once() -> None:
    assert selection.check(REPO_ROOT) == []
