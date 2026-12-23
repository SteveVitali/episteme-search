"""The retention jobs and the ``purge_documents`` call pattern (spec Part 03 §3.6.1, §3.6.2, §3.5.3, §3.8.1; Part 02
§2.12; REQ-B2-30, REQ-F2-04, REQ-F2-05, REQ-F2-06, REQ-F2-10; ADR-021).

**The call pattern** (``purge``): ``purge_documents`` (0001) is the one deleter of documents. A caller hands it at most
``BATCH`` ids in its own transaction; the function keeps groups whole (an heir for a group whose canonical leaves, the
empty group deleted, member counts recomputed, the heirs synced), the nine dependent tables follow by cascade, and the
group's deferred key is checked at commit. A second call with the same ids does nothing. ``retention`` calls it for
expired documents; M1.7b's ``purge_removed`` calls it for removed ones.

**``retention``** (daily, 03:00 UTC, a 15-minute lease) runs its steps in §3.6.1's order, each step and each batch a
fenced transaction of its own, so a killed run resumes where it stopped and a second run deletes nothing:

1. the window: ``search_window()`` NULL (the key missing) → ``ALERT retention_no_window`` and the job fails, deleting
   nothing;
2. documents with ``published_at <= now() - (SELECT search_window())``, at most ``BATCH`` a transaction, until none
   is left (an index scan of ``documents_published``, which covers every status); then the 97-day bound: a document
   older than 97 days still stored → ``ALERT retention_overdue``, and the job fails after its remaining steps;
3. ``ingest_files`` listed more than 104 days ago (97 + 7) that no document references;
4. the rest, each with the writer that owns its table appending its own step: dedup sketches at 7 days and review
   pairs at 30 (REQ-C1-26's sketches), finished jobs at 7 days after ``finished_at`` (§3.8); (M3.1) the fold of each
   closed UTC day still whole in ``usage_events`` into ``usage_daily``, an upsert that replaces the day's rows, so a
   repeat changes nothing (Part 08 §8.6), then ``usage_events`` and ``quota_counters`` at 35 days and ``usage_daily``
   at 13 months (§2.12); (M4a.2) ``monitor_matches`` and terminal ``webhook_deliveries`` at 30 days; (M4c.5a)
   ``ops_journal`` rows 13 days after their upload. Spend, idempotency and session rows and ``legal_requests`` arrive
   with their writers.

**``retention_monthly``** (the 1st, 04:00 UTC) deletes, under the retention flag (``SET LOCAL app.retention_purge =
'on'``, which 0001's ``forbid_mutation`` lets through for a DELETE), ``audit_log`` rows older than 3 years and (M1.7b)
lifted suppressions with their lifts, 3 years after the lift took effect: the lift row and every row it names. An
active row is never deleted, so what blocks re-ingest stays; and ``legal_requests`` closed 3 years ago (M4b.4).

**``outlet_stats``** (hourly) refreshes ``outlet_window_stats``, the one stored count of the window (§3.5.3); the
window command refreshes it too, in its own transaction (``es.ops.policy.set_window``).

Periods are hours (``make_interval(hours => …)``), so a length does not move with a daylight-saving change, as
``search_window()``'s does not; every time is the transaction clock's (§11.3 "Database time"). The job reads and deletes
``documents`` directly: retention is on the writer side of §3.5.4's table.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar
from uuid import UUID

from es.worker.queue import AsyncConn, LockStage, PermanentJobError

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = [
    "AUDIT_YEARS",
    "BATCH",
    "FILE_HOURS",
    "FINISHED_JOB_HOURS",
    "MATCH_HOURS",
    "MAX_AGE_HOURS",
    "NO_WINDOW_EVENT",
    "OVERDUE_EVENT",
    "REVIEW_PAIR_HOURS",
    "SKETCH_HOURS",
    "SUPPRESSION_YEARS",
    "USAGE_DAILY_MONTHS",
    "USAGE_HOURS",
    "RetentionOverdueError",
    "RetentionReport",
    "WindowMissingError",
    "make_retention_handler",
    "outlet_stats",
    "overdue",
    "purge",
    "purge_expired",
    "retention",
    "retention_monthly",
    "run_step",
    "window_is_set",
]

log = logging.getLogger("es.worker")

BATCH = 5_000  # §3.6.1: at most 5,000 ids a batch
MAX_AGE_HOURS = 97 * 24  # §2.12: no document survives past 97 days (90 by CHECK + 7)
FILE_HOURS = 104 * 24  # §3.6.1: ingest_files 104 days after listed_at (97 + 7), unreferenced only
SKETCH_HOURS = 7 * 24  # §2.12: dedup sketches 7 days
REVIEW_PAIR_HOURS = 30 * 24  # §2.12: dedup review pairs 30 days
FINISHED_JOB_HOURS = 7 * 24  # §3.6.1: finished jobs 7 days after finished_at
USAGE_HOURS = 35 * 24  # §2.12: usage_events and quota_counters 35 days
USAGE_DAILY_MONTHS = 13  # §2.12 †: usage_daily 13 months
AUDIT_YEARS = 3  # §2.12 †: audit_log 3 years (an accepted default, Q-40)
NO_WINDOW_EVENT = "retention_no_window"
OVERDUE_EVENT = "retention_overdue"


class WindowMissingError(PermanentJobError):
    """``search_window()`` is NULL: ``window_days`` is missing, so retention deletes nothing (§3.5.3)."""

    code: ClassVar[str | None] = NO_WINDOW_EVENT


class RetentionOverdueError(PermanentJobError):
    """A document older than 97 days is still stored after the last batch (§3.6.1)."""

    code: ClassVar[str | None] = OVERDUE_EVENT


# ---- the purge_documents call pattern (§3.6.2) ----------------------------------------------------------------

_PURGE = "SELECT purge_documents(%s::uuid[])"
# Ingest's dedup locks a group, then its matched member (es.db.dedup._lock_match); purge_documents deletes a member
# before it updates the member's group. Taking the groups first, in key order, keeps one order for both writers, so a
# wire copy matching an expiring member waits on the group instead of deadlocking against the purge.
_LOCK_GROUPS = """
SELECT 1 FROM syndication_groups
WHERE group_id IN (SELECT syndication_group_id FROM documents WHERE document_id = ANY (%s::uuid[]))
ORDER BY group_id
FOR UPDATE
"""


async def purge(conn: AsyncConn, ids: Sequence[UUID]) -> int:
    """``purge_documents`` over at most ``BATCH`` ids in the caller's transaction (groups kept whole, the dependent
    rows by cascade, the deferred group key checked at commit); returns the documents deleted. Ids already gone are
    ignored, so a repeated call deletes nothing. The ids' groups are locked first, in the order ingest takes them."""
    if len(ids) > BATCH:
        raise ValueError(f"purge takes at most {BATCH} ids a call, not {len(ids)}")
    if not ids:
        return 0
    await conn.execute(_LOCK_GROUPS, [list(ids)])
    row = await (await conn.execute(_PURGE, [list(ids)])).fetchone()
    return 0 if row is None or row[0] is None else int(row[0])


# A NULL window makes the predicate NULL: nothing is selected, so nothing is deleted (§3.5.3).
_EXPIRED = """
SELECT document_id FROM documents
WHERE published_at <= now() - (SELECT search_window())
ORDER BY published_at, document_id
LIMIT %(limit)s
"""


async def purge_expired(conn: AsyncConn, *, batch: int = BATCH) -> tuple[int, int]:
    """One batch of expired documents through ``purge``, in the caller's transaction: returns (selected, deleted)."""
    rows = await (await conn.execute(_EXPIRED, {"limit": batch})).fetchall()
    ids = [r[0] for r in rows]
    return len(ids), await purge(conn, ids)


async def window_is_set(conn: AsyncConn) -> bool:
    row = await (await conn.execute("SELECT search_window() IS NOT NULL")).fetchone()
    return bool(row and row[0])


_OVERDUE = "SELECT count(*) FROM documents WHERE published_at < now() - make_interval(hours => %s)"


async def overdue(conn: AsyncConn) -> int:
    """Documents older than 97 days still stored (§3.6.1's alert)."""
    row = await (await conn.execute(_OVERDUE, [MAX_AGE_HOURS])).fetchone()
    return int(row[0]) if row is not None else 0


# ---- the other steps, in §3.6.1's order -----------------------------------------------------------------------

# REQ-F2-10: a file is deleted only when no document references it; documents.origin_file_id is a NO ACTION key, so
# a racing reference makes the delete fail rather than strand a row.
_FILES = """
DELETE FROM ingest_files f
WHERE f.listed_at <= now() - make_interval(hours => %s)
  AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.origin_file_id = f.file_id)
"""
_SKETCHES = "DELETE FROM dedup_sketches WHERE created_at <= now() - make_interval(hours => %s)"
_REVIEW_PAIRS = "DELETE FROM dedup_review_pairs WHERE created_at <= now() - make_interval(hours => %s)"
_FINISHED_JOBS = (
    "DELETE FROM jobs WHERE state IN ('succeeded', 'failed', 'dead', 'cancelled') "
    "AND finished_at <= now() - make_interval(hours => %s)"
)

# M3.1 (Part 08 §8.6, Part 03 §3.6.1): every closed UTC day whose events are all still kept (the day after the one
# the 35-day cut falls in, to yesterday) is folded into usage_daily; the upsert replaces each (day, account, key,
# class) row, so a repeat, or a day folded again on a later run, changes nothing. It runs before the events' cut, and a
# missed run is caught up by the next one. The parameter is the events' retention in hours. It joins accounts, so a
# deleted account's remaining events are never folded again (Part 08 §8.11: "the roll-up … skip it"; M4b.2).
_FOLD_USAGE = """
INSERT INTO usage_daily (day, account_id, key_id, calls, units, endpoint_class)
SELECT (called_at AT TIME ZONE 'UTC')::date, account_id, key_id, count(*), sum(units), endpoint_class
FROM usage_events JOIN accounts USING (account_id)
WHERE called_at >= date_trunc('day', now() - make_interval(hours => %s), 'UTC') + interval '1 day'
  AND called_at < date_trunc('day', now(), 'UTC')
GROUP BY 1, account_id, key_id, endpoint_class
ON CONFLICT (day, account_id, key_id, endpoint_class) DO UPDATE SET calls = EXCLUDED.calls, units = EXCLUDED.units
"""
_USAGE_EVENTS = "DELETE FROM usage_events WHERE called_at <= now() - make_interval(hours => %s)"
_QUOTA_COUNTERS = "DELETE FROM quota_counters WHERE window_start <= now() - make_interval(hours => %s)"
_USAGE_DAILY = "DELETE FROM usage_daily WHERE day < ((now() AT TIME ZONE 'UTC') - make_interval(months => %s))::date"
# M4a.2 (Part 07 §7.3 "Match retention", Part 03 §3.6.1): matches at 30 days, by when they were made, which also bounds
# the seen-set (§3.9.4); terminal deliveries at 30 days after their last attempt (or their creation, never attempted).
_MONITOR_MATCHES = "DELETE FROM monitor_matches WHERE matched_at <= now() - make_interval(hours => %s)"
_DELIVERIES = (
    "DELETE FROM webhook_deliveries WHERE state IN ('succeeded', 'dropped', 'cancelled') "
    "AND coalesce(last_attempt_at, created_at) <= now() - make_interval(hours => %s)"
)
MATCH_HOURS = 30 * 24
# M4c.5a (Part 03 §3.11.1 "Kept"): an uploaded safety record's row 13 days after its upload, so the gate, which reads no
# object older than 12 days, never applies a deleted row again. A row still waiting for its upload is kept.
_OPS_JOURNAL = "DELETE FROM ops_journal WHERE mirrored_at <= now() - make_interval(hours => %s)"
OPS_JOURNAL_HOURS = 13 * 24

# (name, statement, period) after the documents, in order; the period is in the unit its statement names (hours, or
# months for usage_daily). A later writer appends its own step (the manifest's shared decision: M3.1 usage and quotas,
# M3.2 idempotency is expire_short's, M3.3 spend, M4a.2 and M4a.4 matches and deliveries, M4c.5a ops_journal). The
# report counts each step's rows: deleted, or for the fold, written.
_STEPS: tuple[tuple[str, str, int], ...] = (
    ("ingest_files", _FILES, FILE_HOURS),
    ("dedup_sketches", _SKETCHES, SKETCH_HOURS),
    ("dedup_review_pairs", _REVIEW_PAIRS, REVIEW_PAIR_HOURS),
    ("jobs", _FINISHED_JOBS, FINISHED_JOB_HOURS),
    ("usage_daily_fold", _FOLD_USAGE, USAGE_HOURS),
    ("usage_events", _USAGE_EVENTS, USAGE_HOURS),
    ("quota_counters", _QUOTA_COUNTERS, USAGE_HOURS),
    ("usage_daily", _USAGE_DAILY, USAGE_DAILY_MONTHS),
    ("monitor_matches", _MONITOR_MATCHES, MATCH_HOURS),
    ("webhook_deliveries", _DELIVERIES, MATCH_HOURS),
    ("ops_journal", _OPS_JOURNAL, OPS_JOURNAL_HOURS),
)


async def run_step(conn: AsyncConn, statement: str, hours: int) -> int:
    """One step after the documents, in the caller's transaction; returns the rows it deleted (or, the fold, wrote).
    ``hours`` is the step's period in its statement's unit. The window is read again in that transaction, so a key
    deleted after the run's first check still deletes nothing (§3.6.1)."""
    if not await window_is_set(conn):
        log.error("ALERT %s: search_window() is null; nothing deleted", NO_WINDOW_EVENT)
        raise WindowMissingError
    cur = await conn.execute(statement, [hours])
    return max(cur.rowcount, 0)


@dataclass
class RetentionReport:
    """What one run deleted, by step, and how many documents past 97 days remained."""

    documents: int = 0
    batches: int = 0
    overdue: int = 0
    deleted: dict[str, int] = field(default_factory=dict)

    def line(self) -> str:
        rest = " ".join(f"{k}={v}" for k, v in self.deleted.items())
        return f"documents={self.documents} batches={self.batches} {rest} overdue={self.overdue}".rstrip()


def make_retention_handler(
    *, batch: int = BATCH, on_report: Callable[[RetentionReport], None] | None = None
) -> Callable[[JobContext], Coroutine[Any, Any, None]]:
    """The ``retention`` handler; ``batch`` below ``BATCH`` lets a test see several batches."""
    if not 0 < batch <= BATCH:
        raise ValueError(f"a batch holds 1 to {BATCH} ids")

    async def handler(job: JobContext) -> None:
        report = RetentionReport()
        async with job.step() as step:
            if not await window_is_set(step.conn):
                log.error("ALERT %s: search_window() is null; nothing deleted", NO_WINDOW_EVENT)
                raise WindowMissingError
        while True:  # each batch commits on its own behind the fence (a killed run resumes)
            async with job.step() as step:
                step.take(LockStage.ROWS)
                selected, deleted = await purge_expired(step.conn, batch=batch)
            report.documents += deleted
            report.batches += int(selected > 0)
            if selected < batch:
                break
        async with job.step() as step:
            report.overdue = await overdue(step.conn)
        for name, statement, hours in _STEPS:
            async with job.step() as step:
                report.deleted[name] = await run_step(step.conn, statement, hours)
        if on_report is not None:
            on_report(report)
        log.info("retention: %s", report.line())
        if report.overdue:
            log.error("ALERT %s: %d documents older than 97 days remain", OVERDUE_EVENT, report.overdue)
            raise RetentionOverdueError

    return handler


retention = make_retention_handler()


# ---- retention_monthly (§3.6.1: the 1st, 04:00 UTC, under the retention flag) --------------------------------

_AUDIT = "DELETE FROM audit_log WHERE at <= now() - make_interval(years => %s)"
# §3.6.1: lifted suppressions with their lifts, 3 years (§2.12). A lift whose effect is that old goes with the rows it
# names; a row lifted by it is no longer active, so nothing that blocks re-ingest leaves.
_LIFTED_SUPPRESSIONS = """
WITH old AS (SELECT suppression_id, lifts FROM suppressions
              WHERE is_lift AND effective_at <= now() - make_interval(years => %s))
DELETE FROM suppressions
 WHERE suppression_id IN (SELECT suppression_id FROM old UNION SELECT unnest(lifts) FROM old)
"""
SUPPRESSION_YEARS = 3  # §2.12 / §3.6.1: lifted suppressions with their lifts
# §2.12 / §3.6.1 (M4b.4): a closed legal request, with its requester's contact details, 3 years after it closed (C-12).
_CLOSED_REQUESTS = (
    "DELETE FROM legal_requests WHERE state = 'closed' AND closed_at <= now() - make_interval(years => %s)"
)
LEGAL_YEARS = 3


async def retention_monthly(job: JobContext) -> None:
    """``audit_log`` rows older than 3 years, lifted suppressions with their lifts, and ``legal_requests`` closed 3
    years ago, under the retention flag, in one fenced step with the job's finish."""
    async with job.step() as step:
        await step.conn.execute("SET LOCAL app.retention_purge = 'on'")
        audit = await step.conn.execute(_AUDIT, [AUDIT_YEARS])
        lifted = await step.conn.execute(_LIFTED_SUPPRESSIONS, [SUPPRESSION_YEARS])
        requests = await step.conn.execute(_CLOSED_REQUESTS, [LEGAL_YEARS])
        await step.finish()
    log.info("retention_monthly: audit_log=%d suppressions=%d legal_requests=%d", max(audit.rowcount, 0),
             max(lifted.rowcount, 0), max(requests.rowcount, 0))  # fmt: skip


# ---- outlet_stats (§3.5.3, §3.8.1: hourly) -------------------------------------------------------------------


async def outlet_stats(job: JobContext) -> None:
    """Refresh ``outlet_window_stats`` concurrently (readers keep the old counts until it commits), with the finish."""
    async with job.step() as step:
        await step.conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY outlet_window_stats")
        await step.finish()
