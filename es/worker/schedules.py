"""The scheduler of spec Part 03 §3.8 "Schedules" (REQ-C1-11): each period fires once, and after downtime only the
most recent missed period runs.

One transaction locks the due rows of ``schedules`` with SKIP LOCKED (a second worker skips them), enqueues each one's
kind and payload under the natural key ``<name>:<period start, RFC 3339 UTC>``, and moves ``next_run_at`` by ``every``
until it lies in the future. A repeated firing of one period is refused by the queue's unique key. Interval arithmetic
runs with ``TimeZone`` set to UTC for the transaction, so a monthly schedule keeps its UTC hour across daylight-saving
changes, and every time is the transaction clock's (§11.3 "Database time").
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from es.worker.kinds import MONTH, Registry
from es.worker.queue import AsyncConn, enqueue

__all__ = ["Fired", "ensure", "period_key", "tick"]

log = logging.getLogger("es.worker")

# Due rows, oldest first. A non-positive `every` would never reach the future, so such a row is skipped.
_DUE = """
SELECT name, kind, payload FROM schedules
WHERE enabled AND next_run_at <= now() AND every > interval '0'
ORDER BY next_run_at, name
FOR UPDATE SKIP LOCKED
"""

# The most recent period start at or before now(), and the next one after it, for one locked row.
_ADVANCE = """
WITH RECURSIVE periods (start) AS (
    SELECT next_run_at FROM schedules WHERE name = %(name)s
  UNION ALL
    SELECT p.start + s.every FROM periods p, schedules s WHERE s.name = %(name)s AND p.start + s.every <= now()
), latest AS (SELECT max(start) AS start FROM periods)
UPDATE schedules s SET next_run_at = latest.start + s.every, last_run_at = now()
FROM latest WHERE s.name = %(name)s
RETURNING latest.start
"""


# A kind's missing row: next_run_at is the first period start (origin 2000-01-01 00:00 UTC plus the offset) after now().
# date_bin takes no month stride, so a monthly kind has its own statement: the offset from this month's first UTC
# midnight, or from next month's once that has passed.
_ENSURE_MONTHLY = """
INSERT INTO schedules (name, kind, every, next_run_at)
SELECT %(name)s, %(name)s, interval '1 month',
       CASE WHEN first > now() THEN first ELSE first + interval '1 month' END
FROM (SELECT (date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') + %(offset)s AS first) AS m
ON CONFLICT (name) DO NOTHING
RETURNING name
"""
_ENSURE = """
INSERT INTO schedules (name, kind, every, next_run_at)
VALUES (%(name)s, %(name)s, %(every)s,
        date_bin(%(every)s, now(), timestamptz '2000-01-01 00:00:00+00' + %(offset)s) + %(every)s)
ON CONFLICT (name) DO NOTHING
RETURNING name
"""


async def ensure(conn: AsyncConn, registry: Registry) -> list[str]:
    """Insert the ``schedules`` row of each registered kind that declares a ``Schedule`` and has none; an existing row
    (an operator's ``enabled = false`` included) is left as it is. Returns the names inserted."""
    created: list[str] = []
    async with conn.transaction():
        await conn.execute("SET LOCAL TimeZone = 'UTC'")  # a month's length is the UTC calendar's
        for kind in registry:
            if kind.schedule is None:
                continue
            params = {"name": kind.name, "every": kind.schedule.every, "offset": kind.schedule.offset}
            statement = _ENSURE_MONTHLY if kind.schedule.every == MONTH else _ENSURE
            if await (await conn.execute(statement, params)).fetchone() is not None:
                created.append(kind.name)
    return created


@dataclass(frozen=True)
class Fired:
    schedule: str
    period: datetime
    natural_key: str
    job_id: int | None  # None when the period's job already existed


def period_key(name: str, period: datetime) -> str:
    """``<name>:<period start, RFC 3339 UTC>``; seconds always, a fraction only when the period has one."""
    instant = period.astimezone(UTC)
    text = instant.strftime("%Y-%m-%dT%H:%M:%S")
    if instant.microsecond:
        text += f".{instant.microsecond:06d}"
    return f"{name}:{text}Z"


async def tick(conn: AsyncConn, registry: Registry) -> list[Fired]:
    """Fire every due schedule once, in one transaction. A kind not in ``registry`` is still enqueued (at the default
    priority 100): its row waits until a worker that knows the kind runs."""
    fired: list[Fired] = []
    async with conn.transaction():
        await conn.execute("SET LOCAL TimeZone = 'UTC'")
        due: list[tuple[Any, ...]] = await (await conn.execute(_DUE)).fetchall()
        for name, kind, payload in due:
            if not isinstance(payload, dict):  # written around the code: skip it, never fail every schedule's tick
                log.warning("schedule %s: payload is not a JSON object; not fired", name)
                continue
            row = await (await conn.execute(_ADVANCE, {"name": name})).fetchone()
            if row is None:  # the row is locked by this transaction, so it is there
                raise RuntimeError(f"schedule {name!r} vanished while locked")
            period: datetime = row[0]
            key = period_key(name, period)
            registered = registry.get(kind)
            priority = registered.priority if registered is not None else 100
            job_id = await enqueue(conn, kind, key, priority=priority, payload=payload)
            fired.append(Fired(name, period, key, job_id))
    return fired
