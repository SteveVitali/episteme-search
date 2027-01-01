"""``ingested_through`` and the CC-NEWS stall (spec Part 04 §4.3, Part 01 §1.6.2; REQ-C3-20; I-12).

**``ingested_through``** (``instance_state``, Part 03 §3.4) is the last WARC-Date of the newest CC-NEWS file that has no
unfinished earlier file. A file is unfinished while its ``ingest_file`` job at priority 10 is not terminal (``queued``
or ``running``); a backfill job (priority 100) never holds it back, so it keeps moving during a newest-first backfill. A
file's last WARC-Date is the latest ``crawled_at`` among its documents (``crawled_at`` is the record's WARC-Date, Part
04 §4.7; ``documents_origin_file`` indexes the read); a file that stored no document is passed over for the newest
earlier one that did. The value is stored as an ISO-8601 instant (the shape M1.6a's snapshot reads, ADR-018 §10) and
never decreases (the restore of M4c.5b is the one exception, and its owner's). ``update_ingested_through`` runs when a
file finishes (``es.ingest.run``) and after every ``ccnews_list`` (``es.sources.ccnews.poller``), so a file finished in
another way (a permanent failure) is counted within the hour. Both call it through ``after_progress``, after the job's
last fenced step: a database error there is logged, never raised into the finished job, and the next poll retries. The
write is guarded in SQL as well, so two first writes racing (no row to lock yet) cannot store the smaller value.

**The stall.** ``ccnews_stalled`` fires after 6 hours without a new path (uploads take at most 5.3 h, measured): the
age, against ``es.clock``, of ``instance_state.ccnews_last_new_path_at``, which ``record_listings`` stamps in the
transaction that records a new live path (so the job purge after 7 days cannot hide a long stall); before that key
exists, the newest CC-NEWS file listed with a live job. ``check_stall`` runs after every ``ccnews_list``, a failed one
included (an unreachable listing is the likeliest stall), and logs the event (``ALERT ccnews_stalled``) while the
condition holds; the worker half of the ops check reads it every minute (``read_stall``), and A8 pages on it
(M4c.3b; A2 until M4c.7y, Q-117). Before the first live path is listed there is no age, and nothing fires.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from es.clock import SYSTEM_CLOCK, Clock
from es.search.pipeline import stored_instant  # the reader of the stored shape (ADR-018 §10)

__all__ = [
    "INGESTED_THROUGH_KEY",
    "LAST_NEW_PATH_KEY",
    "STALL_AFTER",
    "STALL_EVENT",
    "Stall",
    "after_progress",
    "check_stall",
    "newest_complete",
    "note_new_path",
    "read_stall",
    "stalled",
    "update_ingested_through",
]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]

INGESTED_THROUGH_KEY = "ingested_through"
LAST_NEW_PATH_KEY = "ccnews_last_new_path_at"
STALL_AFTER = timedelta(hours=6)  # Part 04 §4.3
STALL_EVENT = "ccnews_stalled"
CCNEWS_ADAPTER = 1
LIVE_PRIORITY = 10

# The newest finished CC-NEWS file earlier than the first unfinished live one, and its last WARC-Date. A file without
# a job row finished long ago (finished jobs are deleted after 7 days, Part 03 §3.6.1).
_NEWEST_COMPLETE = """
WITH open_live AS (
  SELECT min(f.path) AS path
    FROM jobs j JOIN ingest_files f ON f.path = j.natural_key
   WHERE j.kind = 'ingest_file' AND j.priority = %(live)s AND j.state IN ('queued', 'running')
     AND f.adapter_id = %(adapter)s
)
SELECT f.path, (SELECT max(d.crawled_at) FROM documents d WHERE d.origin_file_id = f.file_id)
  FROM ingest_files f LEFT JOIN jobs j ON j.kind = 'ingest_file' AND j.natural_key = f.path
 WHERE f.adapter_id = %(adapter)s
   AND (j.state IS NULL OR j.state NOT IN ('queued', 'running'))
   AND f.state IN ('done', 'skipped', 'failed')
   AND EXISTS (SELECT 1 FROM documents d WHERE d.origin_file_id = f.file_id)
   AND ((SELECT path FROM open_live) IS NULL OR f.path < (SELECT path FROM open_live))
 ORDER BY f.path DESC
 LIMIT 1
"""
_CURRENT = "SELECT value FROM instance_state WHERE key = %s FOR UPDATE"
_WRITE = """
INSERT INTO instance_state (key, value, updated_at) VALUES (%(key)s, %(value)s, now())
ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
 WHERE (instance_state.value #>> '{}')::timestamptz < (excluded.value #>> '{}')::timestamptz
"""  # the guard keeps it monotonic when two first writes race (no row to lock yet)


async def newest_complete(conn: AsyncConn) -> datetime | None:
    """The last WARC-Date of the newest file with no unfinished earlier file that stored a document, or None."""
    row = await (await conn.execute(_NEWEST_COMPLETE, {"live": LIVE_PRIORITY, "adapter": CCNEWS_ADAPTER})).fetchone()
    return None if row is None else row[1]


async def update_ingested_through(conn: AsyncConn) -> datetime | None:
    """Move ``instance_state.ingested_through`` forward to ``newest_complete``, in one transaction; returns the value
    now stored (None when there is none). It never moves backwards."""
    async with conn.transaction():
        candidate = await newest_complete(conn)
        row = await (await conn.execute(_CURRENT, [INGESTED_THROUGH_KEY])).fetchone()
        current = stored_instant(row[0]) if row is not None else None
        if candidate is None or (current is not None and candidate <= current):
            return current
        await conn.execute(_WRITE, {"key": INGESTED_THROUGH_KEY, "value": Jsonb(candidate.isoformat())})
        return candidate


async def after_progress(pool: Any, clock: Clock = SYSTEM_CLOCK, *, stall: bool = False) -> None:
    """The hooks' call: move ``ingested_through`` and, after a listing (failed or not), check the stall. It runs after
    the job's last fenced step, so a database error here is logged and left to the next poll (within the hour) rather
    than raised into a finished job, or in place of a failed poll's own error."""
    try:
        async with pool.connection() as conn:
            await update_ingested_through(conn)
            if stall:
                await check_stall(conn, clock)
    except psycopg.Error as exc:
        log.warning("ingested_through: not updated (%s); the next ccnews_list retries", type(exc).__name__)


# ---- the stall ----------------------------------------------------------------------------------------------------

_NOTE_NEW_PATH = """
INSERT INTO instance_state (key, value, updated_at) VALUES (%s, to_jsonb(now()), now())
ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
"""
_LAST_NEW_PATH = "SELECT value FROM instance_state WHERE key = %s"
_LAST_LISTED = """
SELECT max(f.listed_at)
  FROM ingest_files f JOIN jobs j ON j.kind = 'ingest_file' AND j.natural_key = f.path AND j.priority = %(live)s
 WHERE f.adapter_id = %(adapter)s
"""


@dataclass(frozen=True, slots=True)
class Stall:
    last_listed_at: datetime | None
    age: timedelta | None

    @property
    def stalled(self) -> bool:
        return stalled(self.age)


def stalled(age: timedelta | None) -> bool:
    """§4.3: the stall fires after 6 hours without a new path (an age of exactly 6 hours does not)."""
    return age is not None and age > STALL_AFTER


async def note_new_path(conn: AsyncConn) -> None:
    """Stamp the time a new live CC-NEWS path was recorded, in the caller's transaction (``record_listings``)."""
    await conn.execute(_NOTE_NEW_PATH, [LAST_NEW_PATH_KEY])


async def check_stall(conn: AsyncConn, clock: Clock) -> Stall:
    """The age of the newest live CC-NEWS path at ``clock.now()``; logs ``ccnews_stalled`` while it is over 6 hours."""
    stall = await read_stall(conn, clock)
    if stall.stalled and stall.age is not None:
        log.warning("ALERT %s: no new CC-NEWS path for %.1f h", STALL_EVENT, stall.age.total_seconds() / 3600)
    return stall


async def read_stall(conn: AsyncConn, clock: Clock) -> Stall:
    """``check_stall`` without the log line: the worker half of the ops check reads it every minute (M4c.3b)."""
    row = await (await conn.execute(_LAST_NEW_PATH, [LAST_NEW_PATH_KEY])).fetchone()
    last = stored_instant(row[0]) if row is not None else None
    if last is None:  # before the first stamp: the newest file listed with a live job
        found = await (await conn.execute(_LAST_LISTED, {"live": LIVE_PRIORITY, "adapter": CCNEWS_ADAPTER})).fetchone()
        last = found[0] if found is not None else None
    return Stall(last, None if last is None else max(timedelta(0), clock.now() - last))
