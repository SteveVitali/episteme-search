"""The workers' start order (``tests/support/order.py``; spec §11.4.2; M4c.2a deliverables 2 and 3; ADR-073): the named
files' tests move ahead of the rest, in the order named, and nothing else moves; every name in the Makefile and in
``images.yml`` is a test file its command runs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from tests.support import selection
from tests.support.order import OPTION
from tests.support.pins import REPO_ROOT

FILES = {
    "test_a.py": "def test_a1(): pass\ndef test_a2(): pass\n",
    "test_b.py": "def test_b1(): pass\ndef test_b2(): pass\n",
    "test_c.py": "def test_c1(): pass\ndef test_c2(): pass\n",
}


def _order(pytester: pytest.Pytester, *args: str) -> list[str]:
    pytester.makepyfile(**{name.removesuffix(".py"): text for name, text in FILES.items()})
    result = pytester.runpytest_inprocess("--collect-only", "-q", "-p", "tests.support.order", *args)
    return [line for line in result.outlines if "::" in line]


def test_the_named_files_start_first_in_the_order_named_and_nothing_else_moves(pytester: pytest.Pytester) -> None:
    order = _order(pytester, f"{OPTION}=test_c.py,test_b.py")
    assert order == [f"test_{f}.py::test_{f}{n}" for f in "cba" for n in (1, 2)]


def test_without_the_option_or_with_a_name_it_does_not_find_nothing_moves(pytester: pytest.Pytester) -> None:
    collected = [f"test_{f}.py::test_{f}{n}" for f in "abc" for n in (1, 2)]
    assert _order(pytester) == collected
    assert _order(pytester, f"{OPTION}=test_gone.py") == collected
    assert _order(pytester, f"{OPTION}=test_gone.py,test_b.py") == collected[2:4] + collected[:2] + collected[4:]


def _start_first(args: list[str]) -> list[str]:
    (value,) = [word.split("=", 1)[1] for word in args if word.startswith(f"{OPTION}=")]
    return value.split(",")


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(lambda: selection.target_commands(REPO_ROOT, "pytest")[0], id="make pytest"),
        pytest.param(lambda: selection.images_commands(REPO_ROOT)[selection.DB_STEP][1], id="images db step"),
    ],
)
def test_every_name_is_a_test_file_the_command_runs(command: Callable[[], list[str]]) -> None:
    """A renamed or deleted file must not leave a name that silently moves nothing."""
    args = command()
    named = _start_first(args)
    assert named and len(named) == len(set(named)), named
    ignored = {word.split("=", 1)[1] for word in args if word.startswith("--ignore=")}
    for path in named:
        assert Path(path).name.startswith("test_") and (REPO_ROOT / path).is_file(), path
        assert not any(path == i or path.startswith(i.rstrip("/") + "/") for i in ignored), path
