"""The selection check: the `test` job's three pytest steps run the default selection, each test once (spec §11.4.1,
§11.6; REQ-E1-09; ADR-050).

``make pytest``, ``make contract`` and ``make canary`` split §11.4.3's default selection between them. ``check``
collects the arguments of each target's pytest commands (``make -n`` prints them) and compares their union with a
**reference** that does not trust the configuration under check: every test pytest finds under ``tests`` with
``addopts`` emptied and its naming rules at their defaults, before any hook or option removes one, that carries neither
of §11.4.3's two marks; and
every test file on disk outside ``OUTSIDE`` must contribute an id. ``tests/unit/test_selection.py`` runs it in the
`test` job.

    python -m tests.support.selection check
    python -m tests.support.selection compare --base REF [--head REF]   ids missing or added; exit 1 if one is missing
    python -m tests.support.selection outcomes A.xml B.xml              two JUnit reports; exit 1 on a difference

A collection runs in a child process (this file, as a script) without the worker options and without
``--canary-report``, so it starts no worker and writes no report. Standard library and pytest only: ``compare`` runs
this file against a tree that may not hold it.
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
from pathlib import Path

import pytest

__all__ = ["TARGETS", "check", "collect", "compare", "outcomes", "target_commands", "worker_options"]

TARGETS = ("pytest", "contract", "canary")
MARKS = ("network", "image")  # what §11.4.3's default selection leaves out, on purpose not read from pyproject.toml
OUTSIDE = ("tests/network/", "tests/images/")  # the homes of those two marks
_REFERENCE_ARGS = [
    *("-o", "addopts=", "-o", "python_files=test_*.py *_test.py", "-o", "python_classes=Test"),
    *("-o", "python_functions=test", "-p", "no:langsmith_plugin", "tests"),
]
_RUNS_NOTHING = {"--co", "--collect-only", "--setup-only", "--setup-plan"}
# The options of the two parallel targets (Makefile, PYTEST_PARALLEL), by whether a value follows as its own word.
_WORKER_VALUED = ("-n", "--numprocesses", "--dist", "--max-worker-restart")
_WORKER_FLAGS = ("--no-loadscope-reorder",)
_REFERENCE = "reference"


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


def _split(args: Sequence[str]) -> tuple[list[str], list[str]]:
    """(the worker options, the rest without ``--canary-report``)."""
    workers: list[str] = []
    rest: list[str] = []
    words = iter(args)
    for word in words:
        name = word.split("=", 1)[0]
        if name in _WORKER_FLAGS:
            workers.append(word)
        elif name in _WORKER_VALUED:
            workers += [word] if "=" in word else [word, next(words)]
        elif name == "--canary-report":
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
    that were found, less the two marks."""

    def __init__(self, reference: bool) -> None:
        self.reference = reference
        self.found: list[pytest.Item] = []
        self.ids: list[str] = []

    def pytest_itemcollected(self, item: pytest.Item) -> None:
        self.found.append(item)

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        default = [i for i in self.found if not any(i.get_closest_marker(mark) for mark in MARKS)]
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
        if ambient is not None and name != _REFERENCE:
            os.environ["PYTEST_ADDOPTS"] = ambient  # what the target itself would read
        _forget_tests()
        recorder = _Recorder(name == _REFERENCE)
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


def job_selections(root: Path) -> dict[str, list[str]]:
    """The arguments of every pytest command of the three targets, named ``make pytest``, ``make pytest (2)``, …"""
    return {
        f"make {target}" + (f" ({n})" if n > 1 else ""): _split(args)[1]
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


def _exported_ids(repo: Path, ref: str) -> list[str]:
    archive = subprocess.run(["git", "-C", str(repo), "archive", ref], capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory(prefix="es-export-") as directory:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(directory, filter="data")
        return _job_ids(Path(directory).resolve())


def compare(repo: Path, base: str, head: str | None = None) -> tuple[list[str], list[str], list[str]]:
    """(the job's ids at ``base``, those missing at ``head``, those added there); ``head`` None is the working tree."""
    before = _exported_ids(repo, base)
    after = _job_ids(repo) if head is None else _exported_ids(repo, head)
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
    if args.command == "compare":
        before, missing, added = compare(root, args.base, args.head)
        print(
            f"{args.base}: {len(before)} ids; {args.head or 'working tree'}: {len(before) - len(missing) + len(added)}"
        )
        print("\n".join([f"missing: {i}" for i in missing] + [f"added: {i}" for i in added]))
        return 1 if missing else 0
    one, two, differing = outcomes(args.a, args.b)
    print(f"{args.a.name}: {dict(one)}; {args.b.name}: {dict(two)}")
    print("\n".join(differing) or "no difference")
    return 1 if differing else 0


if __name__ == "__main__":
    sys.exit(main())
