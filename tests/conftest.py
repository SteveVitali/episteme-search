"""Shared test configuration. The socket guard and the marker audit load from tests/support/netguard.py; the database
harness of §11.4.2 (a template migrated once, a clone per test) from tests/support/database.py."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from es.clock import FakeClock

pytest_plugins = ["tests.support.netguard", "tests.support.database", "pytester"]

# A fixed, synthetic instant for tests that need "now" (not a retrieval or observation date).
TEST_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def clock() -> FakeClock:
    """The test clock of spec §11.4.5: starts at TEST_EPOCH and moves only when the test moves it."""
    return FakeClock(TEST_EPOCH)
