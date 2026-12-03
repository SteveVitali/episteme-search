"""The pipeline layer's fixtures (spec §11.4.1): the loopback archive (``tests/support/fixture_server.py``) serving the
generated WARC files and listings, the test clock, and a CC-NEWS client in test mode whose bucket and backoff wait on
that clock."""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from es.clock import FakeClock
from es.sources.ccnews.client import CcNewsClient, TokenBucket
from tests.support.fixture_server import FixtureServer
from tests.support.warcgen import FILES, FIXTURES, LISTINGS

# The first poll after the month turned: 00:20 UTC on 1 February 2026 (synthetic, the fixtures' month boundary).
POLL_AT = datetime(2026, 2, 1, 0, 20, tzinfo=UTC)
LAST_MODIFIED = "Sun, 01 Feb 2026 00:05:00 GMT"


def listing_path(month: str) -> str:
    return f"crawl-data/CC-NEWS/{month}/warc.paths.gz"


@dataclass
class Sleeps:
    """The waits the client asked for, applied to the test clock."""

    clock: FakeClock
    waits: list[float] = field(default_factory=list)

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.clock.advance(timedelta(seconds=seconds))


@pytest.fixture
def test_clock() -> FakeClock:
    return FakeClock(POLL_AT)


@pytest.fixture
def sleeps(test_clock: FakeClock) -> Sleeps:
    return Sleeps(test_clock)


@pytest.fixture
def archive(test_clock: FakeClock) -> Iterator[FixtureServer]:
    with FixtureServer(clock=test_clock.now) as server:
        for name, path in FILES.items():
            server.put(path, (FIXTURES / "warc" / name).read_bytes())
        for month in LISTINGS:
            data = (FIXTURES / "listings" / month / "warc.paths.gz").read_bytes()
            server.put(listing_path(month), data, last_modified=LAST_MODIFIED)
        yield server


def make_client(
    archive: FixtureServer, clock: FakeClock, sleeps: Sleeps, timeout: httpx.Timeout | None = None
) -> CcNewsClient:
    return CcNewsClient.fixture(
        archive.base_url,
        bucket=TokenBucket(clock=clock, sleep=sleeps),
        sleep=sleeps,
        rng=random.Random(7),  # noqa: S311 -- seeded jitter, so tests can predict it
        timeout=timeout or httpx.Timeout(5.0),
    )


@pytest.fixture
def client(archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps) -> Iterator[CcNewsClient]:
    with make_client(archive, test_clock, sleeps) as c:
        yield c
