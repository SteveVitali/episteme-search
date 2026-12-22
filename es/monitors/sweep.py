"""The global sweep of spec Part 07 §7.2: the job ``monitors_eval`` (REQ-C5-01, REQ-C5-02, REQ-C5-03, REQ-C5-04,
REQ-C1-25, REQ-A3-18; I-2, I-4, I-12; ADR-062).

One job evaluates every monitor. It loops over windows of documents by ``ingest_seq`` until it has caught up with the
ingest clock, each window one ``REPEATABLE READ`` transaction whose first statement is the job fence, so the clock,
the documents and the monitors come from one snapshot:

1. the fence (``JobContext.step(isolation=REPEATABLE_READ)``);
2. the clock, ``lo`` = ``monitor_eval_through``, the evaluated count and the active space's θ (``_READ``);
3. ``hi`` = min(clock, ``lo`` + max(32, ⌊250,000 ÷ evaluated⌋)); with no evaluated monitor ``hi`` = clock and
   nothing is matched (O1);
4. §7.2's statement (``STATEMENT``), built from M4a.1's rule expressions (``es.monitors.rules``), so the dry run and
   the sweep evaluate one rule. The rows with ``day_rank`` ≤ the plan's ``monitor_matches_daily`` are inserted with
   ``ON CONFLICT (document_id, monitor_id) DO NOTHING``; the rest are dropped and counted;
5. each monitor with a match or a drop gets ``last_match_at`` (on a match) and its day counters (``caps.record_day``);
6. ``monitor_eval_through`` = ``hi`` and ``monitor_eval_at`` = ``now()``, then the commit.

``match_seq`` is the document's ``ingest_seq`` and ``match_id`` is derived from the monitor and the document
(``es.ids.match_id``), so a replay or a restore mints the same id. The seen-set is ``monitor_matches`` itself. The sweep
never calls Voyage: it reads the stored query embedding and the stored document vectors (I-4).

**Conflicts.** SQLSTATE 40001 (an owner changed a matching monitor, or the fence met the heartbeat) or 23503 (a
monitor deleted or a document purged under the window) roll the window back; it is retried at once, at most 3 times,
then the job fails (``SweepConflictError``, not retried) and the next minute's job continues from the same cursor (O1).

**After the last window** the job calls ``after_sweep`` with its context: M4a.4's outbox step (§7.5), in its own fenced
transaction. Until then it does nothing.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

import psycopg
from psycopg import errors

from es.config.quotas import Quotas, load_quotas
from es.ids import match_id
from es.monitors import caps, metrics
from es.monitors.lifecycle import EVAL_THROUGH, EVALUATED
from es.monitors.rules import collapse_key, cosine, lexical_match, outlets_pass, semantic_match
from es.worker.queue import PermanentJobError

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = [
    "MATCH_RETENTION",
    "MAX_CONFLICTS",
    "MIN_WINDOW",
    "PAIRS_PER_WINDOW",
    "STATEMENT",
    "AfterSweep",
    "SweepConflictError",
    "Window",
    "make_monitors_eval",
    "monitors_eval",
    "no_outbox",
    "window_bounds",
]

log = logging.getLogger("es.monitors")

PAIRS_PER_WINDOW: Final = 250_000  # §7.2: about 0.6 s
MIN_WINDOW: Final = 32
MAX_CONFLICTS: Final = 3
MATCH_RETENTION: Final = "interval '30 days'"  # §7.1 condition 2, independent of window_days
_CONFLICTS = (errors.SerializationFailure, errors.ForeignKeyViolation)  # 40001, 23503

type AfterSweep = Callable[["JobContext"], Awaitable[None]]


class SweepConflictError(PermanentJobError):
    """A window that conflicted on every try; the next minute's job continues from the same cursor."""

    code = "monitors_eval_conflict"


def window_bounds(lo: int, clock: int, evaluated: int) -> int:
    """§7.2's ``hi``: min(clock, lo + max(32, ⌊250,000 ÷ evaluated⌋)); the clock with no evaluated monitor."""
    if evaluated <= 0:
        return max(lo, clock)
    return max(lo, min(clock, lo + max(MIN_WINDOW, PAIRS_PER_WINDOW // evaluated)))


# Step 2: the clock, the cursor, the evaluated count and θ, all in the window's snapshot.
_READ = f"""
SELECT (SELECT seq FROM ingest_clock), {EVAL_THROUGH},
       (SELECT count(*) FROM monitors m JOIN accounts a USING (account_id) WHERE {EVALUATED}),
       (SELECT monitor_theta FROM embedding_spaces WHERE status = 'active')
"""  # noqa: S608 -- constants only

# §7.1's five conditions: listable (the view and the mirror), the 30-day bound, watch_from, the outlets, the predicate.
_NEW_WINDOW = f"""
  SELECT d.document_id, d.ingest_seq, d.outlet_id, t.syndication_group_id, t.tsv, t.tsv_head, e.emb
  FROM listable_documents d
  JOIN search_text t USING (document_id)
  LEFT JOIN doc_embeddings e USING (document_id)
  WHERE d.ingest_seq > %(lo)s AND d.ingest_seq <= %(hi)s AND t.listable
    AND t.published_at > now() - {MATCH_RETENTION}"""  # noqa: S608 -- constants only
_WINDOW_SIZE = f"SELECT count(*) FROM ({_NEW_WINDOW}) n"  # noqa: S608 -- the pairs-checked metric's factor
STATEMENT = f"""
WITH new_window AS MATERIALIZED ({_NEW_WINDOW}
), evaluated_monitors AS MATERIALIZED (
  SELECT m.monitor_id, m.retrieval, m.collapse_syndicated, m.watch_from, m.sources, m.exclude_sources, m.query_tsq,
         m.query_embedding, a.plan,
         CASE WHEN m.day_match_date = (now() AT TIME ZONE 'UTC')::date THEN m.day_match_count ELSE 0 END AS used_today
  FROM monitors m JOIN accounts a USING (account_id)
  WHERE {EVALUATED}
), pairs AS (
  SELECT m.monitor_id, m.retrieval, m.collapse_syndicated, m.used_today, m.plan,
         n.document_id, n.ingest_seq, n.syndication_group_id,
         {cosine("n.emb", "m.query_embedding")} AS cos,
         {lexical_match("m.retrieval", "n.tsv", "n.tsv_head", "m.query_tsq")} AS lex
  FROM evaluated_monitors m CROSS JOIN new_window n
  WHERE n.ingest_seq > m.watch_from AND {outlets_pass("m.sources", "m.exclude_sources", "n.outlet_id")}
), hits AS (                                          -- %(theta)s is NULL while the leg is off
  SELECT p.*, {semantic_match("p.retrieval", "p.cos", "%(theta)s::real")} AS sem FROM pairs p
), fresh AS (                                         -- the seen-set and the collapse
  SELECT h.*, row_number() OVER (
           PARTITION BY h.monitor_id, {collapse_key("h.collapse_syndicated", "h.syndication_group_id", "h.document_id")}
           ORDER BY h.ingest_seq, h.document_id) AS copy_rank
  FROM hits h
  WHERE (h.lex OR h.sem)
    AND NOT EXISTS (SELECT FROM monitor_matches x
                    WHERE x.document_id = h.document_id AND x.monitor_id = h.monitor_id)
    AND NOT (h.collapse_syndicated AND h.syndication_group_id IS NOT NULL
             AND EXISTS (SELECT FROM monitor_matches x
                         WHERE x.monitor_id = h.monitor_id AND x.syndication_group_id = h.syndication_group_id)))
SELECT monitor_id, document_id, ingest_seq, syndication_group_id, cos,
       CASE WHEN lex AND sem THEN 'both' WHEN sem THEN 'semantic' ELSE 'lexical' END AS match_basis,
       row_number() OVER (PARTITION BY monitor_id ORDER BY ingest_seq, document_id) + used_today AS day_rank, plan
FROM fresh WHERE copy_rank = 1
ORDER BY monitor_id, ingest_seq, document_id
"""  # noqa: S608 -- constants only

_INSERT = """
INSERT INTO monitor_matches (match_seq, match_id, monitor_id, document_id, syndication_group_id, score, match_basis)
SELECT * FROM unnest(%s::bigint[], %s::uuid[], %s::uuid[], %s::uuid[], %s::uuid[], %s::real[], %s::match_basis[])
ON CONFLICT (document_id, monitor_id) DO NOTHING
RETURNING monitor_id
"""
_LAST_MATCH = "UPDATE monitors SET last_match_at = now() WHERE monitor_id = ANY (%s::uuid[])"
_ADVANCE = """
UPDATE instance_state SET value = CASE key WHEN 'monitor_eval_through' THEN to_jsonb(%s::bigint)
                                           ELSE to_jsonb(now()) END, updated_at = now()
WHERE key IN ('monitor_eval_through', 'monitor_eval_at')
"""


@dataclass(frozen=True, slots=True)
class Window:
    """What one committed window did."""

    lo: int
    hi: int
    clock: int
    evaluated: int
    documents: int
    matches: int
    dropped: int

    @property
    def caught_up(self) -> bool:
        return self.hi >= self.clock


async def _evaluate(conn: psycopg.AsyncConnection[Any], quotas: Quotas) -> Window:
    """Steps 2 to 6 of one window, inside its fenced transaction."""
    row = await (await conn.execute(_READ)).fetchone()
    clock, lo, evaluated, theta = row if row is not None else (0, 0, 0, None)
    hi = window_bounds(int(lo), int(clock), int(evaluated))
    documents = matched = dropped = 0
    if evaluated and hi > lo:
        bounds = {"lo": lo, "hi": hi}
        documents = int(((await (await conn.execute(_WINDOW_SIZE, bounds)).fetchone()) or (0,))[0])
        rows = await (await conn.execute(STATEMENT, bounds | {"theta": theta})).fetchall()
        matched, dropped = await _store(conn, rows, quotas)
    await conn.execute(_ADVANCE, [hi])
    return Window(int(lo), hi, int(clock), int(evaluated), documents, matched, dropped)


async def _store(conn: psycopg.AsyncConnection[Any], rows: list[tuple[Any, ...]], quotas: Quotas) -> tuple[int, int]:
    """Steps 4 and 5: insert the rows within the day's cap, count the rest, then the monitors' columns."""
    columns: list[list[Any]] = [[] for _ in range(7)]
    dropped: dict[UUID, int] = defaultdict(int)
    for monitor, document, seq, group, cos, basis, day_rank, plan in rows:
        if day_rank > quotas.plan(plan).integer("monitor_matches_daily"):
            dropped[monitor] += 1
            continue
        for column, value in zip(columns, (seq, match_id(monitor, document), monitor, document, group, cos, basis),
                                 strict=True):  # fmt: skip
            column.append(value)
    kept: dict[UUID, int] = defaultdict(int)
    if columns[0]:
        for (monitor,) in await (await conn.execute(_INSERT, columns)).fetchall():
            kept[monitor] += 1
        await conn.execute(_LAST_MATCH, [list(kept)])
    await caps.record_day(conn, [(m, kept.get(m, 0), dropped.get(m, 0)) for m in {*kept, *dropped}])
    return sum(kept.values()), sum(dropped.values())


async def run_window(job: JobContext, quotas: Quotas) -> Window:
    """One window, retried at once on a conflict, at most ``MAX_CONFLICTS`` times."""
    for attempt in range(MAX_CONFLICTS + 1):
        started = time.monotonic()
        try:
            async with job.step(isolation=psycopg.IsolationLevel.REPEATABLE_READ) as step:
                window = await _evaluate(step.conn, quotas)
        except _CONFLICTS as exc:
            metrics.record_conflict()
            if attempt == MAX_CONFLICTS:
                raise SweepConflictError(f"a sweep window conflicted {attempt + 1} times") from exc
            continue
        ms = int((time.monotonic() - started) * 1000)
        metrics.record_window(ms=ms, pairs=window.documents * window.evaluated, matches=window.matches,
                              dropped=window.dropped)  # fmt: skip
        if ms > metrics.WINDOW_ALERT_MS:
            log.error("ALERT monitors_eval_window_slow: a window took %d ms", ms)
        return window
    raise AssertionError("unreachable")  # pragma: no cover


async def no_outbox(job: JobContext) -> None:
    """The after-sweep call point until M4a.4 fills it with the outbox step (§7.5)."""


def make_monitors_eval(
    *, quotas: Quotas | None = None, after_sweep: AfterSweep = no_outbox
) -> Callable[[JobContext], Coroutine[Any, Any, None]]:
    """The ``monitors_eval`` handler: windows until caught up (at least one, which moves ``monitor_eval_at``), then
    ``after_sweep``."""

    async def handler(job: JobContext) -> None:
        loaded = quotas or load_quotas()
        started = time.monotonic()
        windows = [await run_window(job, loaded)]
        while not windows[-1].caught_up:
            windows.append(await run_window(job, loaded))
        ms = int((time.monotonic() - started) * 1000)
        metrics.record_sweep(ms=ms)
        # §9.11: a metric is a log line or a database check. One line a sweep, counts only (no q, URL or account).
        log.info("monitors_eval done: windows=%d through=%d documents=%d pairs=%d matches=%d dropped=%d ms=%d",
                 len(windows), windows[-1].hi, sum(w.documents for w in windows),
                 sum(w.documents * w.evaluated for w in windows), sum(w.matches for w in windows),
                 sum(w.dropped for w in windows), ms)  # fmt: skip
        await after_sweep(job)

    return handler


monitors_eval = make_monitors_eval()
