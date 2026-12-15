"""The selection check itself (``tests/support/selection.py``; spec §11.4.3, §11.6; REQ-E1-09; M3.4c AC-1, AC-2): on
small trees, each way a test could leave the job unseen. ``test_job_selection.py`` runs it on the real tree."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.support import selection
from tests.support.pins import REPO_ROOT

CONFIG = """[tool.pytest.ini_options]
addopts = ["-m", "not network and not image"]
markers = ["network: needs the network", "image: needs an image", "slow: slow"]
"""
REPORTING_CONFTEST = """
def pytest_addoption(parser):
    parser.addoption("--canary-report")

def pytest_sessionfinish(session):
    if target := session.config.getoption("--canary-report"):
        open(target, "w").write("overwritten")
"""
DROPPING_CONFTEST = """
def pytest_collection_modifyitems(items):
    items[:] = [item for item in items if item.name != "test_two"]
"""
UNIT_TESTS = """
import pytest

def test_one(): pass

@pytest.mark.slow
def test_two(): pass
"""
NETWORK_TESTS = """
import pytest

@pytest.mark.network
def test_seven(): pass
"""
TREE = {
    "Makefile": (REPO_ROOT / "Makefile").read_text(encoding="utf-8"),
    "pyproject.toml": CONFIG,
    "tests/unit/test_a.py": UNIT_TESTS,
    "tests/unit/test_b.py": "def test_three(): pass\n",
    "tests/pipeline/test_poller.py": "def test_alone(): pass\n",  # the Makefile runs it by name
    "tests/contract/test_c.py": "def test_four(): pass\n",
    "tests/canary/conftest.py": REPORTING_CONFTEST,
    "tests/canary/test_d.py": "def test_five(): pass\n\ndef test_six(): pass\n",
    "tests/network/test_e.py": NETWORK_TESTS,
    "build/canary/report.json": "an earlier run's report",
}


def _plant(root: Path, changed: dict[str, str]) -> Path:
    for name, text in {**TREE, **changed}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _makefile(target: str, options: str) -> dict[str, str]:
    """The repository's Makefile with ``options`` added to one target's pytest command."""
    end = {
        "pytest": "--ignore=tests/contract --ignore=tests/canary\n",
        "contract": "--dist worksteal tests/contract\n",
        "canary": '--canary-report "$(CANARY_REPORT)"\n',
    }[target]
    assert TREE["Makefile"].count(end) == 1
    return {"Makefile": TREE["Makefile"].replace(end, f"{end.rstrip()} {options}\n")}


def test_a_sound_tree_passes_and_its_canary_report_is_left_alone(tmp_path: Path) -> None:
    root = _plant(tmp_path, {})
    assert selection.check(root) == []
    assert (root / "build/canary/report.json").read_text() == TREE["build/canary/report.json"]


_SET = '@pytest.mark.parametrize("x", {"a", "b", "c", "d", "e", "f", "g", "h"})\n'


@pytest.mark.parametrize(
    ("changed", "problem"),
    [
        (_makefile("pytest", "-k one"), "in no target: tests/unit/test_a.py::test_two, tests/unit/test_b.py"),
        (
            _makefile("pytest", "-m 'not network and not image and not slow'"),
            "in no target: tests/unit/test_a.py::test_two",
        ),
        (_makefile("canary", "--deselect tests/canary/test_d.py::test_six"), "in no target: tests/canary/test_d.py"),
        (_makefile("contract", "--ignore=tests/contract/test_c.py"), "in no target: tests/contract/test_c.py"),
        ({"pyproject.toml": CONFIG.replace("not image", "not image and not slow")}, "tests/unit/test_a.py::test_two"),
        ({"tests/unit/conftest.py": 'collect_ignore = ["test_b.py"]\n'}, "no test: tests/unit/test_b.py"),
        (_makefile("contract", "tests/unit/test_b.py"), "more than once: tests/unit/test_b.py::test_three"),
        (
            {"pyproject.toml": CONFIG + 'python_functions = ["test_[!t]*"]\n'},
            "in no target: tests/unit/test_a.py::test_two",
        ),
        ({"tests/unit/conftest.py": DROPPING_CONFTEST}, "in no target: tests/unit/test_a.py::test_two"),
        (_makefile("pytest", "--collect-only"), "make pytest runs nothing: --collect-only"),
        (
            {"Makefile": TREE["Makefile"].replace("pytest $(PYTEST_ALONE)\n", "pytest $(PYTEST_ALONE) -k other\n")},
            "in no target: tests/pipeline/test_poller.py::test_alone",
        ),
        (
            {"tests/unit/test_s.py": f"import pytest\n\n{_SET}def test_x(x): pass\n"},
            "make pytest: the collection order",
        ),
    ],
    ids=[
        "-k",
        "-m",
        "--deselect",
        "--ignore",
        "addopts",
        "collect_ignore",
        "two targets",
        "naming rule",
        "hook",
        "--collect-only",
        "a file that runs alone",
        "hash order",
    ],
)
def test_the_check_fails_when_a_test_could_go_missing(tmp_path: Path, changed: dict[str, str], problem: str) -> None:
    problems = selection.check(_plant(tmp_path, changed))
    assert len(problems) == 1 and problem in problems[0], problems


def test_a_tree_that_does_not_collect_is_an_error_not_a_pass(tmp_path: Path) -> None:
    with pytest.raises(selection.SelectionError, match="no_such_module"):
        selection.check(_plant(tmp_path, {"tests/unit/test_b.py": "import no_such_module\n"}))


def test_compare_names_each_id_missing_or_added_between_two_trees(tmp_path: Path) -> None:
    root = _plant(tmp_path, {})
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t" + "@" + "example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    (root / "tests/contract/test_c.py").write_text("def test_renamed(): pass\n", encoding="utf-8")
    missing, added = ["tests/contract/test_c.py::test_four"], ["tests/contract/test_c.py::test_renamed"]
    before, *differences = selection.compare(root, "HEAD")
    assert len(before) == 7 and differences == [missing, added]
    subprocess.run([*git, "commit", "-q", "-a", "-m", "head"], check=True)
    assert selection.compare(root, "HEAD~1", "HEAD")[1:] == (missing, added)
    assert selection.compare(root, "HEAD")[1:] == ([], [])


def test_outcomes_compares_two_reports_by_test_and_outcome(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    passed, skipped = '<testcase classname="t" name="a"/>', '<testcase classname="t" name="a"><skipped/></testcase>'
    reports = {"a.xml": passed, "same.xml": passed, "b.xml": skipped, "none.xml": ""}
    for name, cases in reports.items():
        (tmp_path / name).write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>", encoding="utf-8")
    one = str(tmp_path / "a.xml")
    assert selection.main(["outcomes", one, str(tmp_path / "same.xml")]) == 0
    assert selection.main(["outcomes", one, str(tmp_path / "b.xml")]) == 1
    assert selection.main(["outcomes", one, str(tmp_path / "none.xml")]) == 1
    assert "b.xml only: t::a skipped" in capsys.readouterr().out
