"""The selection check: the `test` job's three pytest steps run the default selection, each test once (spec §11.4.1,
§11.6; REQ-E1-09; ADR-050); and the `images` job's two pytest steps run what they must (M4c.2a, ADR-073).

``make pytest``, ``make contract`` and ``make canary`` split §11.4.3's default selection between them. ``check``
collects the arguments of each target's pytest commands (``make -n`` prints them) and compares their union with a
**reference** that does not trust the configuration under check: every test pytest finds under ``tests`` with
``addopts`` emptied and its naming rules at their defaults, before any hook or option removes one, that carries none
of ``MARKS`` (§11.4.3's two, and `compose`); and
every test file on disk outside ``OUTSIDE`` must contribute an id. ``tests/unit/test_selection.py`` runs it in the
`test` job.

``check_images`` reads the pytest commands of the `images` job's two steps from ``.github/workflows/images.yml``: the
db step's ids, over all its commands, are the default selection under ``tests/db`` (the same reference, each test file
there contributing an id) and the `tests/db` ids of ``make pytest``; the image step's are every test under
``tests/images`` that carries the ``image`` mark; no id is collected twice within the job, and no order depends on the
hash seed.

    python -m tests.support.selection check
    python -m tests.support.selection compare --base REF [--head REF]   ids missing or added; exit 1 if one is missing
    python -m tests.support.selection check-images [--ref REF]          the `images` job's steps; exit 1 on a problem
    python -m tests.support.selection compare-images --base REF [--head REF]   the same, for the `images` job's ids
    python -m tests.support.selection outcomes A.xml B.xml              two JUnit reports; exit 1 on a difference

A collection runs in a child process (this file, as a script) without the worker options and without
``--canary-report``, so it starts no worker and writes no report; ``--start-first`` (the start order) is kept where the
tree holds its plugin. The images check also refuses a step whose command or ``env`` sets a variable pytest reads.
Standard library, pytest and PyYAML (pinned in the ``dev`` extra; the workflow file is read in the parent process
only): ``compare`` runs this file against a tree that may not hold it.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import yaml

__all__ = [
    "DB_STEP",
    "IMAGE_STEP",
    "TARGETS",
    "check",
    "check_images",
    "collect",
    "compare",
    "compare_images",
    "images_commands",
    "outcomes",
    "target_commands",
    "worker_options",
]

TARGETS = ("pytest", "contract", "canary")
MARKS = ("network", "image", "compose")  # what §11.4.3's default selection leaves out, not read from pyproject.toml
OUTSIDE = ("tests/network/", "tests/images/")  # the homes of those marks (`compose`: nightly's, M4c.3a)
_REFERENCE_ARGS = [
    *("-o", "addopts=", "-o", "python_files=test_*.py *_test.py", "-o", "python_classes=Test"),
    *("-o", "python_functions=test", "-p", "no:langsmith_plugin", "tests"),
]
_RUNS_NOTHING = {"--co", "--collect-only", "--setup-only", "--setup-plan"}
# The options of the two parallel targets (Makefile, PYTEST_PARALLEL), by whether a value follows as its own word.
_WORKER_VALUED = ("-n", "--numprocesses", "--dist", "--max-worker-restart")
_WORKER_FLAGS = ("--no-loadscope-reorder",)
# The workers' start order (tests/support/order.py, M4c.2a). A tree that holds the plugin is collected with it, so the
# check sees the order the job runs in; a tree without it (a small tree in a test of this check) is collected without
# the option, which only reorders.
_ORDER_VALUED = ("--start-first",)
_ORDER_PLUGIN = "tests/support/order.py"
# The variables through which pytest reads options or plugins from the environment: a step that sets one can narrow
# what it runs without a word in its command, so the images check refuses them.
_PYTEST_ENV = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD")
_REFERENCE = "reference"
# The `images` job (M4c.2a): its workflow file, and its two pytest steps by name.
IMAGES_WORKFLOW = ".github/workflows/images.yml"
IMAGES_JOB = "images"
DB_STEP = "Migrate and schema tests on the built db"
IMAGE_STEP = "Image tests"
_REFERENCE_DB = "reference tests/db"  # the default selection, under tests/db only
_REFERENCE_IMAGE = "reference image"  # every test under tests/images that carries the image mark
_REFERENCES = {
    _REFERENCE: [*_REFERENCE_ARGS[:-1], "tests"],
    _REFERENCE_DB: [*_REFERENCE_ARGS[:-1], "tests/db"],
    _REFERENCE_IMAGE: [*_REFERENCE_ARGS[:-1], "tests/images"],
}


class SelectionError(RuntimeError):
    """A collection that failed, or a Makefile target without a pytest command."""


def make_output(root: Path, *args: str) -> str:
    """What ``make`` prints, with nothing inherited from a ``make`` this process runs under."""
    env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES")}
    return subprocess.run(["make", "-C", str(root), *args], capture_output=True, text=True, check=True, env=env).stdout


def target_commands(root: Path, target: str) -> list[list[str]]:
    """The arguments of each pytest command of ``make <target>``, variables expanded."""
    printed = make_output(root, "-n", target).replace("\\\n", " ")
    commands = [words for line in printed.splitlines() if "pytest" in (words := shlex.split(line))]
    if not commands:
        raise SelectionError(f"make {target}: no pytest command")
    return [words[words.index("pytest") + 1 :] for words in commands]


def _split(args: Sequence[str], *, keep_order: bool = False) -> tuple[list[str], list[str]]:
    """(the worker options, the rest without ``--canary-report``, and without ``--start-first`` unless
    ``keep_order``)."""
    workers: list[str] = []
    rest: list[str] = []
    words = iter(args)
    for word in words:
        name = word.split("=", 1)[0]
        if name in _WORKER_FLAGS:
            workers.append(word)
        elif name in _WORKER_VALUED:
            workers += [word] if "=" in word else [word, next(words)]
        elif name in _ORDER_VALUED and keep_order:
            rest += [word] if "=" in word else [word, next(words)]
        elif name == "--canary-report" or name in _ORDER_VALUED:
            if "=" not in word:
                next(words)
        else:
            rest.append(word)
    return workers, rest


def worker_options(args: Sequence[str]) -> list[str]:
    return _split(args)[0]


# ---- collecting, in a child process --------------------------------------------------------------------------------


class _Recorder:
    """The node ids, in order: those left once every option and hook has removed its own, or, for the reference, all
    that were found, less the marks; for the image reference, all that were found that carry the ``image`` mark."""

    def __init__(self, reference: bool, image: bool = False) -> None:
        self.reference = reference
        self.image = image
        self.found: list[pytest.Item] = []
        self.ids: list[str] = []

    def pytest_itemcollected(self, item: pytest.Item) -> None:
        self.found.append(item)

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        default = [i for i in self.found if not any(i.get_closest_marker(mark) for mark in MARKS)]
        if self.image:
            default = [i for i in self.found if i.get_closest_marker("image")]
        self.ids = [item.nodeid for item in (default if self.reference else session.items)]


def _forget_tests() -> None:
    """Import the test modules afresh: pytest keeps the ids it generated on a module's marks and, reusing them, escapes
    a non-ASCII one twice."""
    tests = str(Path.cwd() / "tests") + os.sep
    for name, module in list(sys.modules.items()):
        if (getattr(module, "__file__", None) or "").startswith(tests) and name != "__main__":
            del sys.modules[name]


def _collect_here(selections: dict[str, list[str]]) -> dict[str, list[str]]:
    """Every selection, in this process: what the test modules import is imported once for all of them."""
    found = {}
    ambient = os.environ.pop("PYTEST_ADDOPTS", None)
    for name, args in selections.items():
        if ambient is not None and name not in _REFERENCES:
            os.environ["PYTEST_ADDOPTS"] = ambient  # what the target itself would read
        _forget_tests()
        recorder = _Recorder(name in _REFERENCES, image=name == _REFERENCE_IMAGE)
        code = pytest.main([*args, "--collect-only", "-qq", "-p", "no:cacheprovider"], plugins=[recorder])
        os.environ.pop("PYTEST_ADDOPTS", None)
        if code not in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
            raise SelectionError(f"collecting {name} ({shlex.join(args)}) ended with {code!r}")
        found[name] = recorder.ids
    return found


def collect(root: Path, selections: Mapping[str, Sequence[str]], *, hash_seed: int = 0) -> dict[str, list[str]]:
    """Each selection's node ids in ``root``, in collection order, with strings hashed under ``hash_seed``."""
    with tempfile.TemporaryDirectory(prefix="es-selection-") as scratch:
        out = Path(scratch, "ids.json")
        # -P: not this file's directory on sys.path. No bytecode: other tests read the tree meanwhile.
        command = [
            sys.executable,
            "-P",
            str(Path(__file__).resolve()),
            "_collect",
            str(out),
            json.dumps(dict(selections)),
        ]
        env = {**os.environ, "PYTHONHASHSEED": str(hash_seed), "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=False)
        if done.returncode != 0:
            raise SelectionError(f"collection failed in {root}:\n{done.stdout[-6000:]}{done.stderr[-2000:]}")
        ids: dict[str, list[str]] = json.loads(out.read_text(encoding="utf-8"))
    return ids


def _keeps_order(root: Path) -> bool:
    return (root / _ORDER_PLUGIN).is_file()


def job_selections(root: Path) -> dict[str, list[str]]:
    """The arguments of every pytest command of the three targets, named ``make pytest``, ``make pytest (2)``, …"""
    return {
        f"make {target}" + (f" ({n})" if n > 1 else ""): _split(args, keep_order=_keeps_order(root))[1]
        for target in TARGETS
        for n, args in enumerate(target_commands(root, target), 1)
    }


# ---- the check -------------------------------------------------------------------------------------------------------


def _shown(ids: Sequence[str]) -> str:
    return ", ".join(ids[:5]) + (f" and {len(ids) - 5} more" if len(ids) > 5 else "")


def check(root: Path) -> list[str]:
    """What is wrong with the job's selection in ``root``; empty when nothing is."""
    selections = job_selections(root)
    first = collect(root, {**selections, _REFERENCE: _REFERENCE_ARGS}, hash_seed=1)
    second = collect(root, selections, hash_seed=2)
    expected = first.pop(_REFERENCE)
    counts = Counter(i for ids in first.values() for i in ids)
    problems = [f"{name} runs nothing: {o}" for name, args in selections.items() for o in args if o in _RUNS_NOTHING]
    if missing := [i for i in expected if i not in counts]:
        problems.append(f"in the default selection but in no target: {_shown(missing)}")
    if extra := sorted(set(counts) - set(expected)):
        problems.append(f"in a target but not in the default selection: {_shown(extra)}")
    if twice := sorted(i for i, n in counts.items() if n > 1):
        problems.append(f"collected more than once: {_shown(twice)}")
    problems += [f"{n}: the collection order depends on the hash seed" for n in selections if first[n] != second[n]]
    files = {i.split("::", 1)[0] for i in expected}
    on_disk = (p.relative_to(root).as_posix() for p in sorted((root / "tests").rglob("test_*.py")))
    if silent := [f for f in on_disk if not f.startswith(OUTSIDE) and f not in files]:
        problems.append(f"test files that contribute no test: {_shown(silent)}")
    return problems


# ---- two refs, two reports -------------------------------------------------------------------------------------------


def _job_ids(root: Path) -> list[str]:
    return [i for ids in collect(root, job_selections(root)).values() for i in ids]


@contextmanager
def _exported(repo: Path, ref: str) -> Iterator[Path]:
    """The tree of ``ref``, extracted into a temporary directory."""
    archive = subprocess.run(["git", "-C", str(repo), "archive", ref], capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory(prefix="es-export-") as directory:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(directory, filter="data")
        yield Path(directory).resolve()


def _exported_ids(repo: Path, ref: str) -> list[str]:
    with _exported(repo, ref) as root:
        return _job_ids(root)


def compare(repo: Path, base: str, head: str | None = None) -> tuple[list[str], list[str], list[str]]:
    """(the job's ids at ``base``, those missing at ``head``, those added there); ``head`` None is the working tree."""
    before = _exported_ids(repo, base)
    after = _job_ids(repo) if head is None else _exported_ids(repo, head)
    return before, sorted(set(before) - set(after)), sorted(set(after) - set(before))


# ---- the `images` job (M4c.2a) ---------------------------------------------------------------------------------------


def _step_commands(run: str, step: str) -> list[list[str]]:
    """The arguments of each pytest command of a step's ``run`` text, its line continuations joined. A pytest line
    with a shell expansion cannot be read without running it, so it is an error, not a guess."""
    commands = []
    for line in run.replace("\\\n", " ").splitlines():
        if "pytest" not in line:
            continue
        try:
            words = shlex.split(line, comments=True)
        except ValueError as exc:
            raise SelectionError(f"{step}: a line the check cannot read ({exc}): {line.strip()}") from exc
        if "pytest" not in words:
            continue
        if any(c in line for c in "$`"):
            raise SelectionError(f"{step}: a pytest command with a shell expansion: {line.strip()}")
        before = words[: words.index("pytest")]
        if any(w == "env" or (w.partition("=")[1] and w.partition("=")[0].isidentifier()) for w in before):
            raise SelectionError(f"{step}: a pytest command that sets a variable: {line.strip()}")
        commands.append(words[words.index("pytest") + 1 :])
    if not commands:
        raise SelectionError(f"{step}: no pytest command")
    return commands


def images_commands(root: Path) -> dict[str, list[list[str]]]:
    """The arguments of each pytest command of the `images` job's two steps, by step name, as in ``images.yml``."""
    workflow: dict[str, Any] = yaml.safe_load((root / IMAGES_WORKFLOW).read_text(encoding="utf-8"))
    job = workflow["jobs"][IMAGES_JOB]
    by_name = {step.get("name"): step for step in job["steps"]}
    found = {}
    for step in (IMAGE_STEP, DB_STEP):
        if step not in by_name or "run" not in by_name[step]:
            raise SelectionError(f"{IMAGES_WORKFLOW}: no step named {step!r} with a run")
        for level, env in (("workflow", workflow), ("job", job), (step, by_name[step])):
            if set(env.get("env") or {}) & set(_PYTEST_ENV):
                raise SelectionError(f"{IMAGES_WORKFLOW}: the {level} env sets one of {', '.join(_PYTEST_ENV)}")
        found[step] = _step_commands(str(by_name[step]["run"]), step)
    return found


def _images_selections(root: Path) -> dict[str, list[str]]:
    """Every pytest command of the two steps, named ``<step>``, ``<step> (2)``, …, without the worker options."""
    return {
        step + (f" ({n})" if n > 1 else ""): _split(args, keep_order=_keeps_order(root))[1]
        for step, commands in images_commands(root).items()
        for n, args in enumerate(commands, 1)
    }


def _of_step(found: Mapping[str, list[str]], step: str) -> list[str]:
    return [i for name, ids in found.items() if name == step or name.startswith(f"{step} (") for i in ids]


def check_images(root: Path) -> list[str]:
    """What is wrong with the `images` job's two pytest steps in ``root``; empty when nothing is."""
    steps = _images_selections(root)
    pytest_commands = {f"make pytest ({n})": args for n, args in enumerate(_pytest_commands(root), 1)}
    references = {_REFERENCE_DB: _REFERENCES[_REFERENCE_DB], _REFERENCE_IMAGE: _REFERENCES[_REFERENCE_IMAGE]}
    first = collect(root, {**steps, **pytest_commands, **references}, hash_seed=1)
    second = collect(root, steps, hash_seed=2)
    problems = [f"{name} runs nothing: {o}" for name, args in steps.items() for o in args if o in _RUNS_NOTHING]
    db, image = _of_step(first, DB_STEP), _of_step(first, IMAGE_STEP)
    for step, ran, expected in (
        (DB_STEP, db, first[_REFERENCE_DB]),
        (IMAGE_STEP, image, first[_REFERENCE_IMAGE]),
    ):
        if missing := [i for i in expected if i not in set(ran)]:
            problems.append(f"{step}: in its reference but not run: {_shown(missing)}")
        if extra := sorted(set(ran) - set(expected)):
            problems.append(f"{step}: run but not in its reference: {_shown(extra)}")
    in_make = [i for name in pytest_commands for i in first[name] if i.startswith("tests/db/")]
    if sorted(set(db)) != sorted(set(in_make)):
        differ = sorted(set(db) ^ set(in_make))
        problems.append(f"{DB_STEP}: not the tests/db ids of make pytest: {_shown(differ)}")
    if twice := sorted(i for i, n in Counter([*db, *image]).items() if n > 1):
        problems.append(f"images: collected more than once: {_shown(twice)}")
    problems += [f"{n}: the collection order depends on the hash seed" for n in steps if first[n] != second[n]]
    files = {i.split("::", 1)[0] for i in first[_REFERENCE_DB]}
    on_disk = (p.relative_to(root).as_posix() for p in sorted((root / "tests/db").rglob("test_*.py")))
    if silent := [f for f in on_disk if f not in files]:
        problems.append(f"tests/db files that contribute no test: {_shown(silent)}")
    return problems


def _pytest_commands(root: Path) -> list[list[str]]:
    return [_split(args, keep_order=_keeps_order(root))[1] for args in target_commands(root, "pytest")]


def _images_ids(root: Path) -> list[str]:
    return [i for ids in collect(root, _images_selections(root)).values() for i in ids]


def compare_images(repo: Path, base: str, head: str | None = None) -> tuple[list[str], list[str], list[str]]:
    """``compare`` for the `images` job's ids: (those at ``base``, those missing at ``head``, those added there)."""
    with _exported(repo, base) as root:
        before = _images_ids(root)
    if head is None:
        after = _images_ids(repo)
    else:
        with _exported(repo, head) as root:
            after = _images_ids(root)
    return before, sorted(set(before) - set(after)), sorted(set(after) - set(before))


def _read_report(path: Path) -> Iterator[tuple[str, str]]:
    for case in ET.parse(path).iter("testcase"):  # noqa: S314 (a report this machine wrote)
        result = next((child.tag for child in case if child.tag in ("failure", "error", "skipped")), "passed")
        yield f"{case.get('classname')}::{case.get('name')}", result


def outcomes(a: Path, b: Path) -> tuple[Counter[str], Counter[str], list[str]]:
    """(outcomes counted in ``a``, in ``b``, one line per test whose outcome differs or that only one report has)."""
    one, two = (Counter(_read_report(path)) for path in (a, b))
    differing = [f"{a.name} only: {i} {o}" for (i, o) in (one - two).elements()]
    differing += [f"{b.name} only: {i} {o}" for (i, o) in (two - one).elements()]
    return Counter(o for _, o in one.elements()), Counter(o for _, o in two.elements()), sorted(differing)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.support.selection", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    refs = commands.add_parser("compare")
    refs.add_argument("--base", required=True)
    refs.add_argument("--head")
    images = commands.add_parser("check-images")
    images.add_argument("--ref", help="check this commit's tree instead of the working tree")
    image_refs = commands.add_parser("compare-images")
    image_refs.add_argument("--base", required=True)
    image_refs.add_argument("--head")
    reports = commands.add_parser("outcomes")
    reports.add_argument("a", type=Path)
    reports.add_argument("b", type=Path)
    child = commands.add_parser("_collect")
    child.add_argument("out", type=Path)
    child.add_argument("selections", type=json.loads)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    if args.command == "_collect":
        args.out.write_text(json.dumps(_collect_here(args.selections)), encoding="utf-8")
        return 0
    if args.command == "check":
        problems = check(root)
        print("\n".join(problems) or "selection: the three targets collect the default selection, each test once")
        return 1 if problems else 0
    if args.command == "check-images":
        if args.ref:
            with _exported(root, args.ref) as tree:
                problems = check_images(tree)
        else:
            problems = check_images(root)
        print("\n".join(problems) or "selection: the images job's two steps collect what they must, each test once")
        return 1 if problems else 0
    if args.command in ("compare", "compare-images"):
        before, missing, added = (compare if args.command == "compare" else compare_images)(root, args.base, args.head)
        print(
            f"{args.base}: {len(before)} ids; {args.head or 'working tree'}: {len(before) - len(missing) + len(added)}"
            f" ({len(missing)} missing, {len(added)} added)"
        )
        print("\n".join([f"missing: {i}" for i in missing] + [f"added: {i}" for i in added]))
        return 1 if missing else 0
    one, two, differing = outcomes(args.a, args.b)
    print(f"{args.a.name}: {dict(one)}; {args.b.name}: {dict(two)}")
    print("\n".join(differing) or "no difference")
    return 1 if differing else 0


if __name__ == "__main__":
    sys.exit(main())
