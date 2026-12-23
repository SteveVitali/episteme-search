"""Shared test configuration. The socket guard and the marker audit load from tests/support/netguard.py; the database
harness of §11.4.2 (a template migrated once, a clone per test) from tests/support/database.py; the workers' start order
(``--start-first``) from tests/support/order.py."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from es.clock import FakeClock
from es.shell.safety import DirectoryStore, install_store
from tests.support.mirror_guard import install_mirror_guard

pytest_plugins = ["tests.support.netguard", "tests.support.database", "tests.support.order", "pytester"]

# The real-client rule (spec §11.4.5; REQ-E1-06): the whole session runs in ES_MODE=test, which
# ``es.vendors.factory.require_real_client`` reads from the environment as well as from any Settings a test builds, so
# no test can build a real vendor or source client. Child processes the tests start inherit it.
os.environ["ES_MODE"] = "test"

# A fixed, synthetic instant for tests that need "now" (not a retrieval or observation date).
TEST_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def clock() -> FakeClock:
    """The test clock of spec §11.4.5: starts at TEST_EPOCH and moves only when the test moves it."""
    return FakeClock(TEST_EPOCH)


@pytest.fixture(autouse=True)
def _mirror_guard(request: pytest.FixtureRequest) -> None:
    """The one-writer check on every test database (M1.4 AC 6; ``tests/support/mirror_guard.py``): every test that
    clones a database (``db``) commits under the guard, so a writer of a mirrored fact that skips ``sync_search_rows``
    fails whichever test drives it. ``@pytest.mark.mirror_unguarded`` opts a test out (it must say why)."""
    if "db" not in request.fixturenames or request.node.get_closest_marker("mirror_unguarded"):
        return
    database = request.getfixturevalue("db")
    with database.connect() as conn:
        install_mirror_guard(conn)


@pytest.fixture(autouse=True)
def safety_store(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[DirectoryStore]:
    """Every test's process store of safety records (Part 03 §3.11.1: "a directory in tests"; M4c.5a): a fresh
    directory, installed in this process and named by ``ES_SAFETY_DIR`` for the processes a test starts."""
    root = tmp_path_factory.mktemp("safety")
    monkeypatch.setenv("ES_SAFETY_DIR", str(root))
    store = DirectoryStore(root)
    install_store(store)
    yield store
    install_store(None)
