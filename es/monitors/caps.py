"""The daily cap of spec Part 07 §7.3 ("Daily cap"; REQ-C5-04, the part owned here; ADR-061).

At most ``monitor_matches_daily`` (200) matches per monitor and UTC day, in arrival order; the day is the sweep
transaction's (the database clock, I-12). The counters are ``monitors.day_match_date``, ``day_match_count`` and
``day_matches_dropped``: a match or a drop on a new UTC day resets both counts and moves the date. A dropped match is
counted and not stored. The notice ``monitor-match-cap-reached`` (details ``{day, dropped}``) is carried on EP-13 and
on deliveries built while ``day_matches_dropped`` > 0.

M4a.2's sweep calls ``record_day`` in its window (step 5) with the kept and dropped counts per monitor, and reads
``used_today`` (the sweep statement's ``used_today`` column is the same rule in SQL); EP-13 (M4a.2) and the deliveries
(M4a.4) call ``cap_notice`` on the monitor's counters.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

import psycopg

from es.api.envelope import Notices

__all__ = ["CAP_MESSAGE", "DayCounters", "cap_notice", "record_day", "used_today"]

type AsyncConn = psycopg.AsyncConnection[Any]

CAP_MESSAGE = "The monitor reached its daily match cap; later matches of the day were dropped."

# Step 5 of a window, for many monitors at once: the counts of a new day start from zero.
_RECORD = """
UPDATE monitors m SET
  day_match_count = CASE WHEN m.day_match_date = d.day THEN m.day_match_count ELSE 0 END + v.kept,
  day_matches_dropped = CASE WHEN m.day_match_date = d.day THEN m.day_matches_dropped ELSE 0 END + v.dropped,
  day_match_date = d.day
FROM (SELECT (now() AT TIME ZONE 'UTC')::date AS day) d,
     unnest(%(ids)s::uuid[], %(kept)s::integer[], %(dropped)s::integer[]) AS v(monitor_id, kept, dropped)
WHERE m.monitor_id = v.monitor_id
RETURNING m.monitor_id, m.day_match_date, m.day_match_count, m.day_matches_dropped
"""


@dataclass(frozen=True, slots=True)
class DayCounters:
    """A monitor's three columns."""

    day: date | None
    count: int = 0
    dropped: int = 0

    def used_today(self, today: date) -> int:
        return used_today(self, today)

    def after(self, today: date, kept: int, dropped: int) -> DayCounters:
        """The counters after ``kept`` matches and ``dropped`` drops on ``today`` (the rule ``record_day`` writes)."""
        same = self.day == today
        return DayCounters(today, (self.count if same else 0) + kept, (self.dropped if same else 0) + dropped)


def used_today(counters: DayCounters, today: date) -> int:
    """The matches already kept today: the count, or 0 when the stored date is another day."""
    return counters.count if counters.day == today else 0


async def record_day(conn: AsyncConn, counts: Sequence[tuple[UUID, int, int]]) -> dict[UUID, DayCounters]:
    """Add (monitor, kept, dropped) to the counters on the transaction's UTC day; the new counters by monitor."""
    if not counts:
        return {}
    params = {"ids": [c[0] for c in counts], "kept": [c[1] for c in counts], "dropped": [c[2] for c in counts]}
    rows = await (await conn.execute(_RECORD, params)).fetchall()
    return {r[0]: DayCounters(r[1], int(r[2]), int(r[3])) for r in rows}


def cap_notice(counters: DayCounters, notices: Notices) -> None:
    """``monitor-match-cap-reached`` with ``{day, dropped}`` from the counters, while ``dropped`` > 0."""
    if counters.dropped > 0 and counters.day is not None:
        notices.add(
            "monitor-match-cap-reached", CAP_MESSAGE,
            details={"day": counters.day.isoformat(), "dropped": counters.dropped},
        )  # fmt: skip
