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


# ---- the `images` job's two steps (M4c.2a AC-2) ----------------------------------------------------------------------

IMAGE_STEP_RUN = "uv run --no-sync pytest -m image tests/images"
DB_STEP_RUN = (
    "uv run --no-sync pytest tests/db -n 2 --dist loadfile --max-worker-restart=0 --ignore=tests/db/test_alone.py\n"
    "uv run --no-sync pytest tests/db/test_alone.py\n"
)


def _images_yml(image: str = IMAGE_STEP_RUN, db: str = DB_STEP_RUN) -> str:
    def block(text: str) -> str:
        return "|\n" + "".join(f"          {line}\n" for line in text.splitlines())

    return (
        "jobs:\n  images:\n    steps:\n"
        f"      - name: {selection.IMAGE_STEP}\n        run: {block(image)}"
        f"      - name: {selection.DB_STEP}\n        run: {block(db)}"
    )


IMAGE_TESTS = """
import pytest

@pytest.mark.image
def test_built(): pass
"""
IMAGES_TREE = {
    ".github/workflows/images.yml": _images_yml(),
    "tests/db/test_rows.py": UNIT_TESTS,  # test_one, and test_two marked slow
    "tests/db/test_more.py": "def test_db_three(): pass\n",
    "tests/db/test_alone.py": "def test_db_alone(): pass\n",
    "tests/images/test_img.py": IMAGE_TESTS,
}


def _plant_images(root: Path, changed: dict[str, str]) -> Path:
    return _plant(root, {**IMAGES_TREE, **changed})


def _db_step(options: str, command: int = 0) -> dict[str, str]:
    """The small tree's images.yml with ``options`` added to one of the db step's pytest commands."""
    lines = DB_STEP_RUN.splitlines()
    lines[command] += f" {options}"
    return {".github/workflows/images.yml": _images_yml(db="\n".join(lines))}


def test_a_sound_images_job_passes(tmp_path: Path) -> None:
    root = _plant_images(tmp_path, {})
    assert selection.check(root) == []  # the `test` job's check is unchanged by the images steps
    assert selection.check_images(root) == []
    commands = selection.images_commands(root)
    assert commands[selection.IMAGE_STEP] == [["-m", "image", "tests/images"]]
    assert [args[0] for args in commands[selection.DB_STEP]] == ["tests/db", "tests/db/test_alone.py"]


@pytest.mark.parametrize(
    ("changed", "problem"),
    [
        (
            _db_step("-k one"),
            "in its reference but not run: tests/db/test_more.py::test_db_three, tests/db/test_rows.py::test_two",
        ),
        (_db_step("-m 'not network and not image and not slow'"), "not run: tests/db/test_rows.py::test_two"),
        (_db_step("--deselect tests/db/test_more.py::test_db_three"), "not run: tests/db/test_more.py::test_db_three"),
        (_db_step("--ignore=tests/db/test_more.py"), "not run: tests/db/test_more.py::test_db_three"),
        (
            {
                ".github/workflows/images.yml": _images_yml(
                    db=DB_STEP_RUN.replace("pytest tests/db -n", "pytest tests/db/test_rows.py -n")
                )
            },
            "not run: tests/db/test_more.py::test_db_three",
        ),
        (
            {
                ".github/workflows/images.yml": _images_yml(
                    image="uv run --no-sync pytest -m image tests/images -k nothing"
                )
            },
            "Image tests: in its reference but not run: tests/images/test_img.py::test_built",
        ),
        (
            {
                ".github/workflows/images.yml": _images_yml(
                    image="uv run --no-sync pytest -m 'image and slow' tests/images"
                )
            },
            "Image tests: in its reference but not run: tests/images/test_img.py::test_built",
        ),
        (
            _db_step("tests/db/test_more.py", command=1),
            "images: collected more than once: tests/db/test_more.py::test_db_three",
        ),
        (_db_step("tests/unit/test_b.py", command=1), "run but not in its reference: tests/unit/test_b.py::test_three"),
        (_db_step("--collect-only", command=1), "runs nothing: --collect-only"),
        (
            {"tests/db/test_s.py": f"import pytest\n\n{_SET}def test_x(x): pass\n"},
            "Migrate and schema tests on the built db: the collection order",
        ),
    ],
    ids=[
        "-k",
        "-m",
        "--deselect",
        "an extra --ignore",
        "a narrower path",
        "-k in the image step",
        "-m in the image step",
        "twice in the job",
        "a test of another step",
        "--collect-only",
        "hash order",
    ],
)
def test_the_images_check_fails_when_a_test_could_go_missing(
    tmp_path: Path, changed: dict[str, str], problem: str
) -> None:
    problems = selection.check_images(_plant_images(tmp_path, changed))
    assert any(problem in p for p in problems), problems


def test_an_addopts_narrowed_for_tests_db_fails_the_images_check(tmp_path: Path) -> None:
    narrowed = CONFIG.replace(
        '"not network and not image"]', '"not network and not image", "--ignore=tests/db/test_more.py"]'
    )
    assert narrowed != CONFIG
    problems = selection.check_images(_plant_images(tmp_path, {"pyproject.toml": narrowed}))
    assert any("Migrate and schema tests on the built db: in its reference but not run" in p for p in problems)
    assert any("tests/db/test_more.py::test_db_three" in p for p in problems), problems


def test_the_db_step_must_run_the_tests_db_ids_of_make_pytest(tmp_path: Path) -> None:
    """Both jobs run the same Postgres tests: a db test that ``make pytest`` leaves out is named."""
    makefile = TREE["Makefile"].replace(
        "--ignore=tests/contract --ignore=tests/canary\n",
        "--ignore=tests/contract --ignore=tests/canary --ignore=tests/db/test_more.py\n",
    )
    assert makefile != TREE["Makefile"]
    problems = selection.check_images(_plant_images(tmp_path, {"Makefile": makefile}))
    assert problems == [
        f"{selection.DB_STEP}: not the tests/db ids of make pytest: tests/db/test_more.py::test_db_three"
    ]


def test_a_pytest_command_the_check_cannot_read_is_an_error(tmp_path: Path) -> None:
    hidden = {".github/workflows/images.yml": _images_yml(db="uv run --no-sync pytest tests/db $EXTRA\n")}
    with pytest.raises(selection.SelectionError, match="shell expansion"):
        selection.check_images(_plant_images(tmp_path, hidden))
    with pytest.raises(selection.SelectionError, match="no step named"):
        selection.check_images(
            _plant_images(tmp_path, {".github/workflows/images.yml": "jobs:\n  images:\n    steps: []\n"})
        )


def test_compare_images_names_each_id_missing_or_added_with_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _plant_images(tmp_path, {})
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t" + "@" + "example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    (root / "tests/db/test_more.py").write_text("def test_db_renamed(): pass\n", encoding="utf-8")
    subprocess.run([*git, "commit", "-q", "-a", "-m", "head"], check=True)
    before, missing, added = selection.compare_images(root, "HEAD~1", "HEAD")
    assert len(before) == 5
    assert (missing, added) == (["tests/db/test_more.py::test_db_three"], ["tests/db/test_more.py::test_db_renamed"])
    assert selection.compare_images(root, "HEAD")[1:] == ([], [])


@pytest.mark.parametrize(
    ("images_yml", "refused"),
    [
        (_images_yml(db="PYTEST_ADDOPTS='-k one' uv run --no-sync pytest tests/db\n"), "sets a variable"),
        (_images_yml(db="env PYTEST_ADDOPTS=-x uv run --no-sync pytest tests/db\n"), "sets a variable"),
        ("env:\n  PYTEST_ADDOPTS: -k one\n" + _images_yml(), "the workflow env sets"),
        (
            _images_yml().replace("    steps:\n", "    env:\n      PYTEST_PLUGINS: some.plugin\n    steps:\n"),
            "the job env sets",
        ),
        (
            _images_yml().replace(
                f"      - name: {selection.DB_STEP}\n",
                f"      - name: {selection.DB_STEP}\n        env:\n          PYTEST_DISABLE_PLUGIN_AUTOLOAD: '1'\n",
            ),
            "env sets one of",
        ),
        (_images_yml(db="uv run --no-sync pytest tests/db -k 'unbalanced\n"), "cannot read"),
    ],
    ids=["an assignment", "env", "the workflow's env", "the job's env", "the step's env", "an unbalanced quote"],
)
def test_the_images_check_refuses_a_step_narrowed_through_the_environment(
    tmp_path: Path, images_yml: str, refused: str
) -> None:
    """M4c.2a AC-2: pytest reads options and plugins from the environment, which the run text does not show."""
    with pytest.raises(selection.SelectionError, match=refused):
        selection.check_images(_plant_images(tmp_path, {".github/workflows/images.yml": images_yml}))
