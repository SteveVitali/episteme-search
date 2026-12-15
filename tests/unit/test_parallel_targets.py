"""With workers, a failure still fails (spec §11.4.2, §11.6; REQ-E1-09; M3.4c AC-9): the two parallel targets' own
options on a failing test, a crashed worker and a module that does not import."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import selection
from tests.support.pins import REPO_ROOT


def _options(target: str) -> list[str]:
    """The worker options of the target's first pytest command."""
    return selection.worker_options(selection.target_commands(REPO_ROOT, target)[0])


def test_the_two_parallel_targets_use_one_fixed_worker_count() -> None:
    suite, contract = _options("pytest"), _options("contract")
    assert suite[:3] == contract[:3] == ["-n", suite[1], "--max-worker-restart=0"] and suite[1].isdigit()
    assert suite[3:] == ["--dist", "loadfile", "--no-loadscope-reorder"]  # tests/db/test_harness.py needs loadfile
    assert contract[3:] == ["--dist", "worksteal"]


def test_the_poller_s_file_runs_on_no_worker() -> None:
    """One of its tests reads a row written just after the state it waits for, so load makes it fail (ADR-050)."""
    _, *alone = selection.target_commands(REPO_ROOT, "pytest")
    assert alone == [["tests/pipeline/test_poller.py"]]


def test_the_other_selections_stay_serial() -> None:
    assert _options("canary") == _options("migrations") == []
    assert "addopts" in (text := (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")) and "--dist" not in text


def test_hypothesis_writes_outside_the_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``tests/unit/test_compose.py`` reads every file of the tree while other workers run property tests."""
    monkeypatch.delenv("HYPOTHESIS_STORAGE_DIRECTORY", raising=False)  # set already under `make pytest`
    probe = tmp_path / "probe.mk"
    recipe = 'pytest contract: shown\nshown:\n\t@echo "storage=$$HYPOTHESIS_STORAGE_DIRECTORY"\n'
    probe.write_text(f"include {REPO_ROOT}/Makefile\n{recipe}", encoding="utf-8")
    for target in ("pytest", "contract"):
        printed = selection.make_output(REPO_ROOT, "-f", str(probe), "RUN=true", target)
        (storage,) = [line.split("=", 1)[1] for line in printed.splitlines() if line.startswith("storage=")]
        assert Path(storage).is_absolute() and not Path(storage).resolve().is_relative_to(REPO_ROOT)


def test_the_test_server_s_statement_store_holds_every_worker_s_entries() -> None:
    """At the default 5,000 entries it evicts, which lowers counts that some tests read twice."""
    recipe = (REPO_ROOT / "Makefile").read_text(encoding="utf-8").split("\ntestdb:\n", 1)[1].split("\n\n", 1)[0]
    assert "-c pg_stat_statements.max=100000" in recipe


_LOG = """
import os, pathlib

def ran():
    with pathlib.Path(__file__).with_suffix(".ran").open("a") as log:
        log.write("x")

"""


@pytest.mark.parametrize("target", ["pytest", "contract"])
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
def test_a_failure_on_a_worker_fails_the_run_and_is_named(tmp_path: Path, source: str, named: str, target: str) -> None:
    (tmp_path / "test_bad.py").write_text(source, encoding="utf-8")
    (tmp_path / "test_good.py").write_text("def test_fine(): pass\n", encoding="utf-8")
    options = _options(target)
    options[1] = "2"  # two workers are enough, whatever the Makefile's number is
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


def test_no_plugin_that_retries_a_test_is_locked() -> None:
    lock = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "pytest-xdist"' in lock
    assert not any(f'name = "{name}"' in lock for name in ("pytest-rerunfailures", "pytest-retry", "flaky"))
