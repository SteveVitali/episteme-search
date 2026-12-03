"""The CC-NEWS client's rate and backoff (spec Part 04 §4.3; REQ-C3-02; M0.5 AC 2), on the test clock."""

from __future__ import annotations

import itertools
import random
import socket
from datetime import timedelta

import httpx
import pytest

from es.clock import FakeClock
from es.sources.ccnews.client import (
    CCNEWS_HOST,
    BackoffPolicy,
    CcNewsClient,
    TokenBucket,
    UpstreamUnavailableError,
    host_bucket,
)
from es.sources.ccnews.poller import fetch_listings, listing_months
from es.sources.ccnews.reader import ReaderLimits, SegmentReader
from es.worker.queue import RetryableJobError
from tests.pipeline.conftest import POLL_AT, Sleeps, listing_path, make_client
from tests.support.fixture_server import Fault, FixtureServer
from tests.support.warcgen import FILES

SEGMENTS = FILES["segments.warc.gz"]


def _max_in_any_second(times: list[float]) -> int:
    return max(sum(1 for u in times if t <= u < t + 1.0) for t in times)


def test_poller_and_reader_share_one_bucket_and_stay_within_three_requests_a_second(
    archive: FixtureServer, client: CcNewsClient, test_clock: FakeClock
) -> None:
    fetch_listings(client, listing_months(test_clock.now()), {})
    reader = SegmentReader(client, SEGMENTS, client.head(SEGMENTS), limits=ReaderLimits(segment_docs=1))
    while (segment := reader.next_segment()) is not None:
        for _ in segment:
            segment.admitted()
    fetch_listings(client, listing_months(test_clock.now()), {})
    log = archive.requests()
    assert len(log) >= 16  # 2 listings, a HEAD, 12 one-document segments, 2 listings again
    assert {r.path for r in log} >= {SEGMENTS, listing_path("2026/01"), listing_path("2026/02")}
    times = [(r.at - POLL_AT).total_seconds() for r in log if r.at is not None]
    assert len(times) == len(log)
    assert _max_in_any_second(times) == 3  # the bound, reached: one bucket paced both stages
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert min(gaps) >= 1 / 3


def test_the_bucket_waits_on_the_injected_clock_only() -> None:
    clock = FakeClock(POLL_AT)
    waits = Sleeps(clock)
    bucket = TokenBucket(3.0, clock=clock, sleep=waits)
    for _ in range(7):
        bucket.acquire()
    assert waits.waits == [0.333334] * 6  # whole microseconds, rounded up
    assert clock.now() - POLL_AT == timedelta(seconds=6 * 0.333334)
    clock.advance(timedelta(seconds=10))  # an idle bucket holds one token, not thirty
    bucket.acquire()
    bucket.acquire()
    assert len(waits.waits) == 7


def test_a_clock_stepped_back_refills_nothing() -> None:
    clock = FakeClock(POLL_AT)
    waits = Sleeps(clock)
    bucket = TokenBucket(3.0, clock=clock, sleep=waits)
    bucket.acquire()
    clock.travel_to(POLL_AT - timedelta(hours=1))
    bucket.acquire()
    assert waits.waits == [0.333334]


def test_backoff_is_full_jitter_from_two_seconds_and_the_request_succeeds(
    archive: FixtureServer, client: CcNewsClient, sleeps: Sleeps
) -> None:
    path = listing_path("2026/02")
    archive.inject(path, Fault(status=503), Fault(status=429), Fault(status=502), Fault.none())
    with client.open("GET", path) as response:
        assert response.status_code == 200
    statuses = [r.status for r in archive.requests(path)]
    assert statuses == [503, 429, 502, 200]
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    expected = [rng.uniform(0.0, ceiling) for ceiling in (2.0, 4.0, 8.0)]
    backoffs = [w for w in sleeps.waits if w not in (0.333334,)]
    assert backoffs == pytest.approx(expected)
    assert all(0 <= w <= c for w, c in zip(backoffs, (2.0, 4.0, 8.0), strict=True))


def test_eight_failed_tries_hand_the_job_back_to_the_queue(
    archive: FixtureServer, client: CcNewsClient, sleeps: Sleeps
) -> None:
    path = listing_path("2026/01")
    archive.inject(path, *[Fault(status=503)] * 9)
    with pytest.raises(UpstreamUnavailableError) as raised, client.open("GET", path):
        pass
    assert isinstance(raised.value, RetryableJobError)
    assert len(archive.requests(path)) == 8
    policy = BackoffPolicy()
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    assert [w for w in sleeps.waits if w != 0.333334] == pytest.approx(
        [rng.uniform(0.0, policy.ceiling(n)) for n in range(1, 8)]
    )


def test_the_backoff_ceiling_doubles_from_two_seconds_to_the_five_minute_cap() -> None:
    policy = BackoffPolicy()
    assert [policy.ceiling(n) for n in range(1, 11)] == [2, 4, 8, 16, 32, 64, 128, 256, 300, 300]
    assert policy.tries == 8


def test_a_timeout_is_retried_with_backoff(archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps) -> None:
    path = listing_path("2026/02")
    archive.inject(path, Fault(delay_s=1.0))
    with make_client(archive, test_clock, sleeps, timeout=httpx.Timeout(0.2)) as client, client.open("GET", path) as r:
        assert r.status_code == 200
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    assert [w for w in sleeps.waits if w != 0.333334] == pytest.approx([rng.uniform(0.0, 2.0)])


@pytest.mark.parametrize("status", [400, 403, 404])
def test_a_client_error_is_not_retried(archive: FixtureServer, client: CcNewsClient, status: int) -> None:
    path = listing_path("2026/01")
    archive.inject(path, Fault(status=status))
    with client.open("GET", path) as response:
        assert response.status_code == status
    assert len(archive.requests(path)) == 1


def test_every_production_client_shares_the_process_bucket_for_the_archive_host() -> None:
    # One client per job (the poller's, M0.8's reader's, a backfill's): §4.3's one bucket holds across all of them.
    contact = "https://contact.example/"
    with CcNewsClient.production(contact) as poll, CcNewsClient.production(contact) as read:
        assert poll.bucket is read.bucket is host_bucket(CCNEWS_HOST)
    assert host_bucket("other.example") is not host_bucket(CCNEWS_HOST)


def test_a_refused_connection_is_retried_with_backoff_then_handed_back(test_clock: FakeClock, sleeps: Sleeps) -> None:
    with socket.socket() as probe:  # a loopback port with nothing listening on it
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    client = CcNewsClient.fixture(
        f"http://127.0.0.1:{port}",
        bucket=TokenBucket(clock=test_clock, sleep=sleeps),
        sleep=sleeps,
        rng=random.Random(7),  # noqa: S311 -- the client's seeded jitter, replayed
    )
    with client, pytest.raises(UpstreamUnavailableError, match="8 tries"), client.open("GET", "x"):
        pass
    rng = random.Random(7)  # noqa: S311 -- the client's seeded jitter, replayed
    policy = BackoffPolicy()
    assert [w for w in sleeps.waits if w != 0.333334] == pytest.approx(
        [rng.uniform(0.0, policy.ceiling(n)) for n in range(1, 8)]
    )
