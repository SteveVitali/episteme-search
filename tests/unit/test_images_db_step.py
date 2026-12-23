"""The `images` job's db step on workers (spec §11.4.2, §11.6; REQ-E1-09, REQ-E1-04; M4c.2a deliverable 2, AC-5, AC-10;
ADR-073): a fixed worker count, a crashed worker ends the run, a failure still fails, and the files that read the
statement store run on no worker, before the others, while the store is nearly empty."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import selection
from tests.support.pins import REPO_ROOT

# A file reads the statement store when it counts or lists its entries: a `FROM pg_stat_statements` query, or the shell
# helper that sums `es_api`'s calls. The built db's store holds 5,000 entries, and each clone adds its own: beside busy
# workers, or once the others have filled it, an eviction can lower a count between a test's two reads (ADR-073).
_READS_THE_STORE = re.compile(r"FROM pg_stat_statements\b|api_statement_calls\(")
# Reads the view only to see that the preloaded extension answers (`count(*) ... is not None`), whatever it holds.
_ANSWERS_ONLY = {"tests/db/test_schema_rules.py"}


def _db_commands() -> list[list[str]]:
    return selection.images_commands(REPO_ROOT)[selection.DB_STEP]


def _store_readers() -> list[str]:
    found = (path.relative_to(REPO_ROOT).as_posix() for path in sorted((REPO_ROOT / "tests/db").rglob("*.py")))
    readers = [p for p in found if _READS_THE_STORE.search((REPO_ROOT / p).read_text(encoding="utf-8"))]
    return [p for p in readers if p not in _ANSWERS_ONLY]


def test_the_db_step_runs_on_a_fixed_number_of_workers_and_a_crash_is_not_replaced() -> None:
    _, parallel = _db_commands()
    options = selection.worker_options(parallel)
    assert options[:3] == ["-n", options[1], "--max-worker-restart=0"] and options[1].isdigit(), options
    assert int(options[1]) > 1
    assert options[3:] == ["--dist", "loadfile", "--no-loadscope-reorder"]  # tests/db/test_harness.py needs loadfile


def test_the_statement_store_readers_run_first_on_no_worker() -> None:
    """A reader moved back onto the workers, a new reader left on them, or the readers moved after the others (onto a
    full store) fails here (AC-5)."""
    commands = _db_commands()
    assert len(commands) == 2
    alone, parallel = commands
    readers = _store_readers()
    assert readers and "tests/db/test_limits_db.py" in readers  # the rule still finds what it was written for
    assert all(f"--ignore={path}" in parallel for path in readers), parallel
    assert selection.worker_options(alone) == [] and selection.worker_options(parallel) != []
    assert sorted(alone) == readers  # nothing but the readers, and no option


def test_the_image_step_stays_serial() -> None:
    (image,) = selection.images_commands(REPO_ROOT)[selection.IMAGE_STEP]
    assert image == ["-m", "image", "tests/images"]


_LOG = """
import os, pathlib

def ran():
    with pathlib.Path(__file__).with_suffix(".ran").open("a") as log:
        log.write("x")

"""


@pytest.mark.parametrize(
    ("source", "named"),
    [
        (_LOG + "def test_planted():\n    ran()\n    assert 1 == 2\n", "FAILED test_bad.py::test_planted"),
        (
            _LOG + "def test_planted():\n    ran()\n    os._exit(3)\n",
            "crashed while running 'test_bad.py::test_planted'",
        ),
        (_LOG + "ran()\nimport no_such_module\n", "ERROR test_bad.py"),
    ],
    ids=["a failing test", "a crashed worker", "a collection error"],
)
def test_a_failure_on_a_worker_of_the_db_step_fails_the_run_and_is_named(
    tmp_path: Path, source: str, named: str
) -> None:
    """AC-10, with the step's own worker options (two workers are enough, whatever its number is)."""
    (tmp_path / "test_bad.py").write_text(source, encoding="utf-8")
    (tmp_path / "test_good.py").write_text("def test_fine(): pass\n", encoding="utf-8")
    options = selection.worker_options(_db_commands()[1])
    options[1] = "2"
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "xdist.plugin", "-p", "no:cacheprovider", *options],
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"} | {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode not in (0, 5), done.stdout
    assert named in done.stdout, done.stdout
    assert "replacing crashed worker" not in done.stdout
    if not named.startswith("ERROR"):  # a module is collected once per worker
        assert (tmp_path / "test_bad.ran").read_text() == "x"  # run once: nothing is retried
