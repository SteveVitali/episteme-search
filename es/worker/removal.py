"""The removal jobs: ``purge_removed`` and ``suppression_check`` (spec Part 02 §2.8, Part 03 §3.6.1, §3.6.3, §3.8.1;
REQ-B2-20, REQ-C1-14, REQ-F2-07, REQ-B2-12; ADR-022).

**``purge_removed``** (every 15 minutes) deletes every ``removed`` document through M1.7a's call pattern
(``es.worker.retention.purge``: groups kept whole, the nine dependent tables by cascade), at most ``BATCH`` a fenced
transaction, oldest ``removed_at`` first, until none is left; so a removal is purged within 24 h of its
``effective_at`` with a wide margin. Each batch holds the rights lock **shared** (fence, rights, rows): a lift takes it
exclusively, so a document a lift returns is never deleted between the lift's read and its commit. What remains is the
suppression row (hashed key or host, effect, basis and, where allowed, the pointer), which blocks re-ingest. After its
last batch the job alerts and fails if a document removed more than 24 h ago is still stored.

**``suppression_check``** (nightly, 02:00 UTC) compares the documents' flags with the active rows and repairs drift in
the restrictive direction only: a document in an active row's scope that is not ``removed`` (``remove``), not denied
with basis ``suppression`` (``ai_off``) or still ``blurb_allowed`` (``blurb_off``) gets the effect again
(``es.db.suppressions.apply_effect``), under the rights lock held exclusively, and the job raises
``ALERT suppression_drift``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, ClassVar

from psycopg.rows import dict_row

from es.db.rights_lock import take_rights_lock
from es.db.suppressions import ACTIVE, apply_effect, scope_documents
from es.domain.rights import SuppressionEffect
from es.worker.queue import AsyncConn, LockStage, PermanentJobError
from es.worker.retention import BATCH, purge

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = [
    "DRIFT_EVENT",
    "OVERDUE_EVENT",
    "PURGE_HOURS",
    "PurgeOverdueError",
    "make_purge_removed",
    "purge_removed",
    "purge_removed_batch",
    "removed_overdue",
    "suppression_check",
]

log = logging.getLogger("es.worker")

PURGE_HOURS = 24  # §2.8, REQ-B2-20: always within 24 h of effective_at
OVERDUE_EVENT = "purge_removed_overdue"
DRIFT_EVENT = "suppression_drift"


class PurgeOverdueError(PermanentJobError):
    """A document removed more than 24 h ago is still stored after the last batch."""

    code: ClassVar[str | None] = OVERDUE_EVENT


_REMOVED = """
SELECT document_id FROM documents WHERE status = 'removed'
 ORDER BY removed_at, document_id
 LIMIT %(limit)s
"""
_OVERDUE = (
    "SELECT count(*) FROM documents WHERE status = 'removed' AND removed_at <= now() - make_interval(hours => %s)"
)


async def purge_removed_batch(conn: AsyncConn, *, batch: int = BATCH) -> tuple[int, int]:
    """One batch of removed documents through ``purge``, in the caller's transaction: (selected, deleted)."""
    ids = [r[0] for r in await (await conn.execute(_REMOVED, {"limit": batch})).fetchall()]
    return len(ids), await purge(conn, ids)


async def removed_overdue(conn: AsyncConn) -> int:
    row = await (await conn.execute(_OVERDUE, [PURGE_HOURS])).fetchone()
    return int(row[0]) if row is not None else 0


def make_purge_removed(*, batch: int = BATCH) -> Callable[[JobContext], Coroutine[Any, Any, None]]:
    """The ``purge_removed`` handler; ``batch`` below ``BATCH`` lets a test see several batches."""
    if not 0 < batch <= BATCH:
        raise ValueError(f"a batch holds 1 to {BATCH} ids")

    async def handler(job: JobContext) -> None:
        deleted = 0
        while True:  # each batch commits on its own behind the fence
            async with job.step() as step:
                await take_rights_lock(step.conn, exclusive=False, step=step)
                step.take(LockStage.ROWS)
                selected, n = await purge_removed_batch(step.conn, batch=batch)
            deleted += n
            if selected < batch:
                break
        async with job.step() as step:
            overdue = await removed_overdue(step.conn)
        log.info("purge_removed: documents=%d overdue=%d", deleted, overdue)
        if overdue:
            log.error("ALERT %s: %d removed documents older than 24 h remain", OVERDUE_EVENT, overdue)
            raise PurgeOverdueError

    return handler


purge_removed = make_purge_removed()


_ACTIVE_ROWS = f"""
SELECT s.suppression_id, s.scope::text AS scope, s.effect::text AS effect, s.scope_hash, s.scope_host,
       s.scope_path_prefix, s.scope_document_id
  FROM suppressions s
 WHERE {ACTIVE}
 ORDER BY s.effective_at, s.suppression_id
"""  # noqa: S608 -- ACTIVE is a constant fragment
_DRIFT = {
    SuppressionEffect.REMOVE: "status <> 'removed'",
    SuppressionEffect.AI_OFF: "(ai_input, ai_input_basis) IS DISTINCT FROM ('deny'::ai_input_value, 'suppression')",
    SuppressionEffect.BLURB_OFF: "blurb_allowed",
}


async def suppression_check(job: JobContext) -> None:
    """The nightly check of §3.6.3, in one fenced step that takes the rights lock exclusively first."""
    repaired: dict[str, int] = {}
    async with job.step() as step:
        conn = step.conn
        await take_rights_lock(conn, exclusive=True, step=step)
        step.take(LockStage.ROWS)
        async with conn.cursor(row_factory=dict_row) as cur:
            rows = await (await cur.execute(_ACTIVE_ROWS)).fetchall()
        for row in rows:
            effect = SuppressionEffect(row["effect"])
            in_scope = await scope_documents(conn, row)
            if not in_scope:
                continue
            drift = await (
                await conn.execute(
                    f"SELECT document_id FROM documents WHERE document_id = ANY (%s) AND {_DRIFT[effect]}",  # noqa: S608
                    [in_scope],
                )
            ).fetchall()
            if drift:
                await apply_effect(conn, effect, [r[0] for r in drift])
                repaired[effect.value] = repaired.get(effect.value, 0) + len(drift)
        await step.finish()
    log.info("suppression_check: rows=%d repaired=%s", len(rows), repaired or "none")
    if repaired:
        log.error("ALERT %s: documents repaired in the restrictive direction: %s", DRIFT_EVENT, repaired)
