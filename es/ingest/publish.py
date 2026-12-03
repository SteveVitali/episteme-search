"""The ingest clock and publication (spec Part 03 §3.4, §3.5.1, §3.10; REQ-C3-14, REQ-B2-07).

``take_clock`` is §3.4's statement: ``n`` values, the row lock held to commit, so values are in commit order. It is
the third lock of the one order (fence, rights, clock, rows); a batch takes it even for ``n = 0``, which serializes the
ladder's writers. ``publish`` is §3.10's publication of a batch: ``pending`` → ``live`` with a clock value and
``indexed_at``, and a ``live`` document a new value (a late or replaced vector, a merge survivor), never a row whose
``rights_signals`` is null (§3.5.1: "never chosen by the embed stage or the sweep and never published"); the
mirrored search rows follow through ``sync_search_rows``.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg

from es.obs.metrics import METRICS
from es.worker.queue import FencedStep, LockStage

__all__ = ["REFUSED_METRIC", "Clock", "publish", "take_clock"]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]

REFUSED_METRIC = "publish_refused_null_rights"
METRICS.declare(REFUSED_METRIC, "documents publication refused because rights_signals is null (Part 03 §3.5.1)")


class Clock:
    """The values one transaction took, handed out in order."""

    def __init__(self, last: int, n: int) -> None:
        self._next = last - n + 1
        self._end = last

    def take(self) -> int:
        if self._next > self._end:
            raise RuntimeError("more clock values used than taken")
        value, self._next = self._next, self._next + 1
        return value


async def take_clock(conn: AsyncConn, n: int, step: FencedStep | None = None) -> Clock:
    """``UPDATE ingest_clock SET seq = seq + n RETURNING seq``: the values ``(seq - n, seq]``."""
    if step is not None:
        step.take(LockStage.CLOCK)
    row = await (await conn.execute("UPDATE ingest_clock SET seq = seq + %s RETURNING seq", [n])).fetchone()
    if row is None:
        raise RuntimeError("ingest_clock has no row (0001 inserts it)")
    return Clock(int(row[0]), n)


_PUBLISH = """
UPDATE documents d SET status = 'live', ingest_seq = v.seq, indexed_at = now()
FROM unnest(%s::uuid[], %s::bigint[]) AS v (document_id, seq)
WHERE d.document_id = v.document_id AND d.status IN ('pending', 'live') AND d.rights_signals IS NOT NULL
RETURNING d.document_id
"""


async def publish(conn: AsyncConn, ids: Sequence[UUID], clock: Clock) -> list[UUID]:
    """Give each document a clock value and make it ``live``. A document whose ``rights_signals`` is null is refused:
    it keeps its state, is logged by id and counted (``publish_refused_null_rights``). Returns the published ids."""
    if not ids:
        return []
    ordered = sorted(set(ids))  # a document republished twice in one batch takes one value
    seqs = [clock.take() for _ in ordered]
    rows = await (await conn.execute(_PUBLISH, [ordered, seqs])).fetchall()
    published = [r[0] for r in rows]
    null = "SELECT document_id FROM documents WHERE document_id = ANY (%s) AND rights_signals IS NULL"
    refused = [r[0] for r in await (await conn.execute(null, [ordered])).fetchall()]
    if refused:
        METRICS.add(REFUSED_METRIC, len(refused))
        log.warning("publication refused %d document(s) without rights_signals: %s", len(refused), refused)
    await conn.execute("SELECT sync_search_rows(%s::uuid[])", [ordered])
    return published
