"""One unit through the pipeline, batch by batch, and the ``ingest_file`` job (spec Part 04 §4.2, §4.13; REQ-C3-16,
REQ-A1-10, REQ-C3-17; ADR-009).

A unit of either adapter has one ``ingest_files`` row (``path`` = the unit key; CC-NEWS's are written by the poller
and ``backfill seed``, others by ``register_units``). ``run_unit`` reads the row's committed resume point, asks the
source to ``read`` from it, and commits one fenced batch per ``Checkpoint`` (``write.write_batch``); the source's
blocking work runs in a thread between transactions, never inside one. After each commit the batch's counters are
exported under their §4.13 names (``es.obs.metrics``); when the unit ends its totals are logged (names and numbers
only, I-1) and the job is finished in its last batch's transaction.

A killed worker loses at most the batch in flight: the job is reclaimed at generation + 1 and resumes at the
committed resume point, so a resumed unit applies and counts each record once.

**``reingest_record``** (put-back, Part 04 §4.11, Part 02 §2.8; REQ-C3-24): the lift of a ``remove`` whose document
was purged queues one job per lifted row that kept its pointer. The handler reads the location §4.11's table gives
(``es.db.suppressions.putback_location``: a stored document's own pointer, else the suppression row's), reads that one
record through the source (S2's ranged read, S4), and applies it as a single-record unit in one fenced batch: P1 to
P6 again, P2's admission against the registry now (no late admission of an unlisted domain, Q-51), the window and the
suppressions now, and the document id the row names (§3.3). A stored document, a missing pointer or a file row gone
(older than any window) ends the job with no effect.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any
from uuid import UUID

import psycopg

from es.db.suppressions import putback_location
from es.domain.observation import Observation, Tombstone
from es.ingest.counters import Counts
from es.ingest.freshness import after_progress
from es.ingest.write import Pipeline, Unit, write_batch
from es.obs.metrics import METRICS
from es.sources.port import Checkpoint, DocumentSource, Item, WorkUnit
from es.worker.queue import InvalidPayloadError, PermanentJobError, error_code

if TYPE_CHECKING:
    from es.worker.kinds import Handler
    from es.worker.worker import JobContext

__all__ = ["RecordReader", "UnitRun", "make_ingest_handler", "make_reingest_handler", "register_units", "run_unit"]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]
type Batch = tuple[list[Observation | Tombstone], Checkpoint]
# Put-back's single read: (path, offset, length) → the record's observation and a checkpoint carrying its pointer and
# extraction version, or None when the record holds no capture.
type RecordReader = Callable[[str, int, int], tuple[Observation, Checkpoint] | None]


@dataclass
class UnitRun:
    batches: int = 0
    dropped: int = 0
    counts: Counts = field(default_factory=Counts)
    done: bool = False


def _next_batch(items: Iterator[Item]) -> Batch | None:
    """The observations up to the next checkpoint; None when the source has nothing more."""
    batch: list[Observation | Tombstone] = []
    for item in items:
        if isinstance(item, Checkpoint):
            return batch, item
        batch.append(item)
    if batch:
        raise RuntimeError("a source ended a unit without a checkpoint")
    return None


async def register_units(conn: AsyncConn, units: Sequence[WorkUnit]) -> dict[str, int]:
    """One ``ingest_files`` row a unit (``ON CONFLICT (path) DO NOTHING``); returns each unit's ``file_id``."""
    out: dict[str, int] = {}
    for unit in units:
        await conn.execute(
            "INSERT INTO ingest_files (adapter_id, path) VALUES (%s, %s) ON CONFLICT (path) DO NOTHING",
            [unit.adapter_id, unit.unit_key],
        )
        row = await (await conn.execute("SELECT file_id FROM ingest_files WHERE path = %s", [unit.unit_key])).fetchone()
        if row is None:
            raise LookupError(unit.unit_key)
        out[unit.unit_key] = int(row[0])
    return out


async def run_unit(
    ctx: JobContext, source: DocumentSource, pipeline: Pipeline, unit: WorkUnit, file_id: int, *, priority: int = 100
) -> UnitRun:
    async with ctx.pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT resume_offset, etag, size_bytes, state::text FROM ingest_files WHERE file_id = %s", [file_id]
            )
        ).fetchone()
    if row is None:
        raise InvalidPayloadError()
    run = UnitRun()
    if row[3] in ("done", "skipped", "failed"):  # nothing left to read: the job ends without effects
        async with ctx.step() as step:
            await step.finish()
        run.done = True
        return run
    token = {k: v for k, v in (("next_seq", int(row[0])), ("etag", row[1]), ("size", row[2])) if v is not None}
    counted = int(ctx.job.payload.get("counted_through", 0))  # set by ``backfill seed --file`` (es.ops.admin)
    if counted:
        token["cut_at"] = counted  # no segment of the rerun straddles the counted prefix
    items = iter(source.read(replace(unit, resume_token=token)))
    target = Unit(file_id, unit.adapter_id, unit.scope, unit.cursor_after, priority, counted_through=counted,
                  counted_etag=ctx.job.payload.get("counted_etag"))  # fmt: skip
    while (batch := await _read(ctx, file_id, items)) is not None:
        observations, checkpoint = batch
        async with ctx.step() as step:
            result = await write_batch(step, pipeline, target, observations, checkpoint)
            if checkpoint.done:
                await step.finish()
        METRICS.add_all(result.counts.as_json())  # after the commit, under the stored names
        run.batches += 1
        run.dropped += result.dropped
        run.counts.add(result.counts)
        if checkpoint.done:
            run.done = True
            await _log_totals(ctx, file_id, unit.unit_key)
            await after_progress(ctx.pool)  # the file finished: freshness may move (REQ-C3-20)
            break
    if not run.done:
        raise RuntimeError(f"{unit.unit_key}: the source ended before its last checkpoint")
    return run


async def _read(ctx: JobContext, file_id: int, items: Iterator[Item]) -> Batch | None:
    """The next batch, read in a thread. A permanent source error (``object_changed``, §4.4) fails the file with its
    reason before the job fails."""
    try:
        return await asyncio.to_thread(_next_batch, items)
    except PermanentJobError as exc:
        async with ctx.step() as step:
            await step.conn.execute(
                "UPDATE ingest_files SET state = 'failed', state_reason = %s, finished_at = now() WHERE file_id = %s",
                [error_code(exc), file_id],
            )
        raise


async def _log_totals(ctx: JobContext, file_id: int, unit_key: str) -> None:
    async with ctx.pool.connection() as conn:
        row = await (await conn.execute("SELECT counters FROM ingest_files WHERE file_id = %s", [file_id])).fetchone()
    totals = Counts(row[0] if row else {})
    log.info("ingest_file %s done: %s", unit_key, " ".join(f"{k}={v}" for k, v in totals.as_json().items()))


def make_ingest_handler(
    source_factory: Callable[[AsyncConn], Awaitable[DocumentSource]],
    pipeline_factory: Callable[[], Pipeline],
    unit_of: Callable[[str], WorkUnit],
) -> Handler:
    """The ``ingest_file`` handler (payload ``{"file_id", "path"}``, natural key the path, §4.2)."""

    async def handle(ctx: JobContext) -> None:
        try:
            file_id, path = int(ctx.job.payload["file_id"]), str(ctx.job.payload["path"])
        except KeyError, TypeError, ValueError:
            raise InvalidPayloadError() from None
        async with ctx.pool.connection() as conn:
            row = await (await conn.execute("SELECT priority FROM jobs WHERE job_id = %s", [ctx.job.job_id])).fetchone()
            source = await source_factory(conn)
        priority = int(row[0]) if row else 100
        try:
            await run_unit(ctx, source, pipeline_factory(), unit_of(path), file_id, priority=priority)
        finally:
            close = getattr(source, "close", None)
            if callable(close):
                close()

    return handle


_POINTER_ROW = "SELECT scope_hash, scope_document_id FROM suppressions WHERE suppression_id = %s"


def make_reingest_handler(
    reader_factory: Callable[[AsyncConn], Awaitable[RecordReader]],
    pipeline_factory: Callable[[], Pipeline],
    *,
    adapter_id: int = 1,
) -> Handler:
    """The ``reingest_record`` handler (payload ``{"suppression_id"}``, natural key the suppression id, §3.8.1)."""

    async def handle(ctx: JobContext) -> None:
        try:
            suppression_id = UUID(str(ctx.job.payload["suppression_id"]))
        except KeyError, TypeError, ValueError:
            raise InvalidPayloadError() from None
        async with ctx.pool.connection() as conn:
            row = await (await conn.execute(_POINTER_ROW, [suppression_id])).fetchone()
            location = await putback_location(conn, bytes(row[0])) if row and row[0] is not None else None
            file_row = None
            if location is not None and not location.stored and location.length is not None:
                file_row = await (
                    await conn.execute("SELECT file_id FROM ingest_files WHERE path = %s", [location.path])
                ).fetchone()
            reader = await reader_factory(conn) if file_row else None
        if row is None or location is None or location.stored or location.length is None or not file_row or not reader:
            why = "stored" if location and location.stored else "no pointer or file row"
            log.info("reingest_record %s: nothing to put back (%s)", suppression_id, why)
            return
        read = await asyncio.to_thread(reader, location.path, location.offset, location.length)
        if read is None:
            log.warning("reingest_record %s: the record holds no capture", suppression_id)
            return
        observation, checkpoint = read
        unit = Unit(int(file_row[0]), adapter_id, "", {}, single_record=True, document_id=row[1])
        async with ctx.step() as step:
            result = await write_batch(step, pipeline_factory(), unit, [observation], checkpoint)
            await step.finish()
        log.info(
            "reingest_record %s: %s",
            suppression_id,
            " ".join(f"{k}={v}" for k, v in result.counts.as_json().items() if not k.startswith("cpu_")),
        )

    return handle
