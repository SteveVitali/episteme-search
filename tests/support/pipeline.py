"""What the pipeline's tests share (M0.8): sources over the fixtures, S4 in process, an ``ingest_file``-shaped job
context, the test pipeline, and the ageing shim.

**Ageing.** The fixtures' capture times are fixed (2026-01/02), and tests never move the database clock (§11.3
"Database time"), so a source is wrapped in ``Aged``: every time an observation carries moves by whole days so that
2026-02-01 lands two days before the database's ``now()``. Two runs on one day age alike, so ids stay comparable.
"""

from __future__ import annotations

import asyncio
import itertools
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from es.config.dedup import DEDUP_1
from es.domain.observation import Observation, Origin, Tombstone
from es.extract.client import ExtractBatch
from es.ingest.write import Pipeline
from es.registry import loader
from es.registry.hosts import psl_extractor
from es.sources.ccnews.observe import observe
from es.sources.ccnews.records import Extracted, RecordInput, Skipped
from es.sources.port import Checkpoint, Discovered, DocumentSource, Item, WorkUnit, next_seq
from es.worker import queue
from es.worker.worker import JobContext
from tests.db.dedup_rows import TEST_CANON
from tests.support.registry import RESERVED_SUFFIXES, fixture_registry

__all__ = [
    "Aged",
    "ListSource",
    "age_delta",
    "in_process_extract",
    "job",
    "load_fixture_registry",
    "test_pipeline",
]

FIXTURE_DAY = datetime(2026, 2, 1, tzinfo=UTC)
_RUNS = itertools.count()


def test_pipeline() -> Pipeline:
    return Pipeline(TEST_CANON, DEDUP_1, psl_extractor(RESERVED_SUFFIXES))


test_pipeline.__test__ = False  # type: ignore[attr-defined]  # a factory, not a test


def in_process_extract(records: Sequence[RecordInput]) -> ExtractBatch:
    """S4 in this process (M0.6's ``observe``), shaped as the ``extract`` service's answer."""
    results: list[Extracted | Skipped] = [observe(r) for r in records]
    counters: Counter[str] = Counter()
    vid = ""
    for result in results:
        if isinstance(result, Skipped):
            counters[result.reason] += 1
        else:
            vid = result.extraction_vid
            counters["guard_fail"] += int(result.guard_failed)
            counters["cpu_extract_ms"] += result.cpu_extract_ms
            counters["cpu_guard_ms"] += result.cpu_guard_ms
    return ExtractBatch(vid or "none", results, counters)


async def age_delta(conn: psycopg.AsyncConnection[Any]) -> timedelta:
    row = await (await conn.execute("SELECT now()")).fetchone()
    assert row is not None
    return timedelta(days=(row[0].astimezone(UTC).date() - FIXTURE_DAY.date()).days - 2)


def aged(item: Item, delta: timedelta) -> Item:
    if not isinstance(item, Observation):
        return item
    block = item.supplied_rights
    return replace(
        item,
        crawled_at=item.crawled_at + delta,
        published_at=item.published_at + delta if item.published_at else None,
        modified_at=item.modified_at + delta if item.modified_at else None,
        page_signals=tuple(replace(s, observed_at=s.observed_at + delta) for s in item.page_signals),
        supplied_rights=replace(block, observed_at=block.observed_at + delta) if block else None,
    )


@dataclass
class Aged:
    """A source whose observations are aged by ``delta``; ``fail_after`` raises after that many checkpoints (a killed
    worker, for the resume tests)."""

    source: DocumentSource
    delta: timedelta
    fail_after: int | None = None

    @property
    def adapter_id(self) -> int:
        return self.source.adapter_id

    def scopes(self) -> list[str]:
        return self.source.scopes()

    def discover(self, scope: str, cursor: dict[str, Any] | None, limit: int) -> Discovered:
        return self.source.discover(scope, cursor, limit)

    def read(self, unit: WorkUnit) -> Iterator[Item]:
        checkpoints = 0
        for item in self.source.read(unit):
            if isinstance(item, Checkpoint):
                if self.fail_after is not None and checkpoints >= self.fail_after:
                    raise KilledError("killed")
                checkpoints += 1
            yield aged(item, self.delta)


class KilledError(Exception):
    """The worker died (a test's stand-in for a kill)."""


@dataclass
class ListSource:
    """Given observations as one unit's batches (adapter 1 semantics): ``source_seq`` is the position; a checkpoint
    ends each batch. For tests that feed M0.7's observed pages straight to the pipeline."""

    batches: Sequence[Sequence[Observation | Tombstone]]
    adapter_id: int = 1
    reads: list[WorkUnit] = field(default_factory=list)

    def scopes(self) -> list[str]:
        return [""]

    def discover(self, scope: str, cursor: dict[str, Any] | None, limit: int) -> Discovered:
        return Discovered([], dict(cursor or {}), truncated=False)

    def read(self, unit: WorkUnit) -> Iterator[Item]:
        self.reads.append(unit)
        seq = 0
        start = next_seq(unit.resume_token)
        for i, batch in enumerate(self.batches):
            for obs in batch:
                if seq >= start:
                    origin = obs.origin
                    yield replace(obs, origin=Origin(origin.adapter_id, origin.origin_ref, seq))
                seq += 1
            if seq > start:
                yield Checkpoint({"next_seq": seq}, done=i == len(self.batches) - 1)


async def load_fixture_registry(conn: psycopg.AsyncConnection[Any]) -> None:
    await loader.load_registry(conn, fixture_registry(), actor="test")


@asynccontextmanager
async def job(dsn: str, kind: str, key: str, payload: dict[str, Any] | None = None) -> AsyncIterator[JobContext]:
    """A claimed job of ``kind`` on a pool of autocommit connections (the worker's), as a handler gets it."""
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        dsn, min_size=1, max_size=3, open=False, kwargs={"autocommit": True}
    )
    await pool.open()
    try:
        async with pool.connection() as conn:
            await queue.enqueue(conn, kind, key, payload=payload or {})
            claimed = await queue.claim(conn, "test", {kind: timedelta(minutes=5)})
        assert claimed is not None
        yield JobContext(claimed, pool)
    finally:
        await pool.close()


async def reclaim(ctx: JobContext) -> JobContext:
    """The job after its worker died: its lease lapses and the next claim takes it at generation + 1."""
    async with ctx.pool.connection() as conn:
        await conn.execute(
            "UPDATE jobs SET lease_expires_at = now() - interval '1 second', run_after = now() WHERE job_id = %s",
            [ctx.job.job_id],
        )
        await queue.reap(conn)
        await conn.execute("UPDATE jobs SET run_after = now() WHERE job_id = %s", [ctx.job.job_id])
        claimed = await queue.claim(conn, "test-2", {ctx.job.kind: timedelta(minutes=5)})
    assert claimed is not None and claimed.generation == ctx.job.generation + 1
    return JobContext(claimed, ctx.pool)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


async def until(holds: Callable[[], bool], *, within: float = 20.0) -> None:
    """Wait until ``holds()``, looking again and again; ``TimeoutError`` after ``within`` seconds."""
    async with asyncio.timeout(within):
        while not holds():
            await asyncio.sleep(0.01)


# ---------------------------------------------------------------------------------------------------- whole runs


def ccnews_source(client: Any, *, delta: timedelta, fail_after: int | None = None, segment_docs: int = 2) -> Aged:
    """The CC-NEWS adapter over the fixture server, in batches of at most ``segment_docs`` admitted documents (two by
    default, so a file spans several batches), extracting in process, aged."""
    from es.sources.ccnews.adapter import CcNewsSource
    from es.sources.ccnews.reader import ReaderLimits
    from tests.support.registry import fixture_matcher

    source = CcNewsSource(
        client, fixture_matcher(), in_process_extract, limits=ReaderLimits(segment_docs=segment_docs), chunk=1
    )
    return Aged(source, delta, fail_after)


def as_worker(dsn: str) -> str:
    """``dsn`` as ``es_worker``: the pipeline runs inside the worker, which connects as that role from M1.2a
    (migration 0002), so the runs below have its rights, not the owner's."""
    return make_conninfo(dsn, user="es_worker")


async def run_source(dsn: str, source: DocumentSource, unit: WorkUnit) -> tuple[int, Any]:
    """``unit`` through the pipeline on a fresh ``ingest_file``-shaped job, as ``es_worker``. Returns (file_id, the
    run)."""
    from es.ingest.run import register_units, run_unit
    from tests.db.jobs import connect

    dsn = as_worker(dsn)
    async with await connect(dsn) as conn:
        file_id = (await register_units(conn, [unit]))[unit.unit_key]
    key = f"{unit.unit_key}#{next(_RUNS)}"  # a run of its own: a unit may be run again (redelivery)
    async with job(dsn, "ingest_file", key, {"file_id": file_id, "path": unit.unit_key}) as ctx:
        return file_id, await run_unit(ctx, source, test_pipeline(), unit, file_id)


OPT_OUT_AT = "2026-01-01T00:00:00Z"  # synthetic: the test's stand-in for the operator's H3 record (not a real date)


async def record_opt_out(dsn: str, at: str = OPT_OUT_AT) -> None:
    """The precondition of every Voyage stage (Part 02 §2.10): ``voyage_training_opt_out_at`` recorded. FakeVoyage has
    no gate of its own (§4.12); the embed stage reads the key and makes no call while it is unset."""
    from tests.db.jobs import connect

    async with await connect(dsn) as conn:
        await conn.execute(
            "INSERT INTO policy_config (key, value, changed_by) "
            "VALUES ('voyage_training_opt_out_at', to_jsonb(%s::text), 'test') ON CONFLICT (key) DO NOTHING",
            [at],
        )


async def run_embeds(dsn: str, client: Any, *, opt_out: bool = True) -> int:
    """Run every queued ``embed`` job on ``client`` (FakeVoyage), as ``es_worker``; returns how many ran. ``opt_out``
    records the training opt-out first, as the operator does before any Voyage call (H3)."""
    from es.ingest.embed import make_embed_handler

    if opt_out:
        await record_opt_out(dsn)
    dsn = as_worker(dsn)

    handler = make_embed_handler(lambda: client)
    ran = 0
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        dsn, min_size=1, max_size=3, open=False, kwargs={"autocommit": True}
    )
    await pool.open()
    try:
        while True:
            async with pool.connection() as conn:
                claimed = await queue.claim(conn, "test", {"embed": timedelta(minutes=5)})
            if claimed is None:
                return ran
            await handler(JobContext(claimed, pool))
            ran += 1
    finally:
        await pool.close()
