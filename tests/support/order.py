"""Start named test files first (spec §11.4.2's workers; M4c.2a, ADR-073).

``--start-first PATH[,PATH...]`` moves the tests of the named files, in the order named, ahead of every other test;
the others keep their collection order, and so does each file's own tests. Under ``--dist loadfile
--no-loadscope-reorder`` a worker takes files in this order, so the longest files start first and no worker is left
with one of them at the end. Only the order changes: ``tests/support/selection.py`` checks that the ids are the
default selection, each once, in an order that does not depend on the hash seed. A named file that holds no collected
test is an error, so a renamed or deleted file cannot leave a stale name behind.

Loaded as a pytest plugin by ``tests/conftest.py``. Without the option nothing moves.
"""

from __future__ import annotations

import pytest

__all__ = ["OPTION"]

OPTION = "--start-first"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        OPTION,
        default="",
        metavar="PATH[,PATH...]",
        help="run the tests of these files first, in this order (M4c.2a; the workers' start order)",
    )


def _named(config: pytest.Config) -> list[str]:
    return [path for path in str(config.getoption("start_first")).split(",") if path]


@pytest.hookimpl(trylast=True)  # after every hook that removes or adds a test
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    named = _named(config)
    if not named:
        return
    rank = {path: n for n, path in enumerate(named)}
    found = {item.nodeid.split("::", 1)[0] for item in items}
    if absent := [path for path in named if path not in found]:
        raise pytest.UsageError(f"{OPTION}: no collected test in {', '.join(absent)}")
    items[:] = sorted(items, key=lambda item: rank.get(item.nodeid.split("::", 1)[0], len(named)))
