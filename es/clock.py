"""The only wall-clock reader (spec §11.3 "Clock"; REQ-E1-21; invariant I-12).

Code never reads the wall clock itself: it receives a ``Clock`` and asks it. Production passes
``SYSTEM_CLOCK``; tests pass a ``FakeClock`` and move it (spec §11.4.5, "Clock": time travel).
The clock lint refuses every other wall-clock read under ``es/``. ``time.monotonic`` stays allowed
everywhere for measuring durations.

Database predicates use the transaction clock, not this one (Part 03 §3.4, §3.5).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Protocol, runtime_checkable

__all__ = ["SYSTEM_CLOCK", "Clock", "FakeClock", "SystemClock"]


@runtime_checkable
class Clock(Protocol):
    """A source of the current instant. ``now`` is always timezone-aware UTC."""

    def now(self) -> datetime: ...

    def today(self) -> date: ...


class SystemClock:
    """The wall clock. The one place in ``es/`` that reads it."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return self.now().date()

    def __repr__(self) -> str:
        return "SystemClock()"


SYSTEM_CLOCK: Clock = SystemClock()


def _as_utc(instant: datetime) -> datetime:
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("a clock instant must be timezone-aware")
    return instant.astimezone(UTC)


class FakeClock:
    """A clock that moves only when told to: ``advance`` forward, ``travel_to`` anywhere."""

    def __init__(self, start: datetime) -> None:
        self._now = _as_utc(start)

    def now(self) -> datetime:
        return self._now

    def today(self) -> date:
        return self._now.date()

    def advance(self, delta: timedelta) -> datetime:
        """Move forward by ``delta`` and return the new instant. Use ``travel_to`` to go back."""
        if delta < timedelta(0):
            raise ValueError("advance() moves forward only; use travel_to() to go back")
        self._now += delta
        return self._now

    def travel_to(self, instant: datetime) -> datetime:
        """Jump to ``instant`` (forward or back) and return it."""
        self._now = _as_utc(instant)
        return self._now

    def __repr__(self) -> str:
        return f"FakeClock({self._now.isoformat()})"
