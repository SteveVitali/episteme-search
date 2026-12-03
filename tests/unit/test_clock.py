"""es.clock, the only wall-clock reader (spec §11.3; §11.4.5 "Clock"; REQ-E1-21; I-12)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from es.clock import SYSTEM_CLOCK, Clock, FakeClock, SystemClock
from tests.conftest import TEST_EPOCH


def test_system_clock_reads_aware_utc() -> None:
    before = datetime.now(UTC)
    now = SYSTEM_CLOCK.now()
    after = datetime.now(UTC)
    assert now.tzinfo is UTC
    assert before <= now <= after
    assert SYSTEM_CLOCK.today() in {before.date(), after.date()}
    assert isinstance(SYSTEM_CLOCK, SystemClock)


@pytest.mark.parametrize("clock_obj", [SystemClock(), FakeClock(TEST_EPOCH)])
def test_both_clocks_satisfy_the_protocol(clock_obj: object) -> None:
    assert isinstance(clock_obj, Clock)


def test_fake_clock_refuses_naive_instants() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        FakeClock(datetime(2026, 1, 1))  # noqa: DTZ001 - the naive instant is the point of the test
    clock = FakeClock(TEST_EPOCH)
    with pytest.raises(ValueError, match="timezone-aware"):
        clock.travel_to(datetime(2026, 1, 1))  # noqa: DTZ001


def test_fake_clock_normalizes_to_utc() -> None:
    clock = FakeClock(datetime(2026, 1, 1, 5, 0, tzinfo=timezone(timedelta(hours=5))))
    assert clock.now() == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert clock.now().tzinfo is UTC


def test_fake_clock_stands_still_until_moved(clock: FakeClock) -> None:
    assert clock.now() == TEST_EPOCH
    assert clock.now() == TEST_EPOCH
    assert clock.today() == TEST_EPOCH.date()


def test_fake_clock_advances_forward(clock: FakeClock) -> None:
    assert clock.advance(timedelta(days=1, seconds=30)) == TEST_EPOCH + timedelta(days=1, seconds=30)
    assert clock.today() == TEST_EPOCH.date() + timedelta(days=1)
    assert clock.advance(timedelta(0)) == clock.now()
    with pytest.raises(ValueError, match="forward only"):
        clock.advance(timedelta(seconds=-1))


def test_fake_clock_time_travels_both_ways(clock: FakeClock) -> None:
    later = TEST_EPOCH + timedelta(days=400)
    assert clock.travel_to(later) == later
    earlier = TEST_EPOCH - timedelta(days=30)
    assert clock.travel_to(earlier) == earlier
    assert clock.now() == earlier
