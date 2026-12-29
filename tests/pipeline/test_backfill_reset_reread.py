"""A file read without a registry, reset, and read again (M4c.10b; spec Part 04 §4.14 "Reset", §4.13 "Counters" and
"stale worker commits", Part 02 §2.4; Q-110; ADR-088; REQ-A1-10 and REQ-C3-17 cited).

HUMAN-H19's files were read while production stored no registry version: every capture unlisted, nothing stored. Here
the same happens to M4c.9's synthetic file ``f1`` (served by the loopback archive under a name inside the window), in
one empty database, under the empty host match the production source builds from an empty ``outlets``. Then the
registry is loaded, ``backfill reset`` queues the file afresh, and the job reads it again. Compared with ``f1`` read
once with the registry in another empty database:

- a file read to ``done`` ends with the same counters (the ``cost`` group excepted) and the same rows;
- a file left ``processing`` by a stopped worker ends the same, and the stopped claim, fenced by the reset's new
  generation, commits nothing;
- a file part-read without the registry and then resumed after the load (the old release's path, before the guard)
  is selected by "read before the first version"; its re-read stores every page once and adds nothing for the pages
  stored before, which come back as redeliveries: fewer counts than a fresh read, the undercount ADR-088 accepts.
"""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import Any

import pytest

from es.ingest.run import register_units, run_unit
from es.ops import admin
from es.registry.hosts import HostMatcher, psl_extractor
from es.sources.ccnews.adapter import CcNewsSource, unit_of
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.reader import ReaderLimits
from es.worker.queue import StaleClaimError
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.pipeline.test_three_file_backfill import _COMPARED, _counters, _pages, _rows, _uncosted
from tests.support.database import Database
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import (
    Aged,
    KilledError,
    age_delta,
    as_worker,
    ccnews_source,
    in_process_extract,
    job,
    load_fixture_registry,
    run,
    run_embeds,
    test_pipeline,
)
from tests.support.registry import RESERVED_SUFFIXES
from tests.support.warcgen import build_warc


async def _serve(dsn: str, archive: FixtureServer) -> str:
    """``f1``'s bytes under a CC-NEWS name a day old (inside any window); its path."""
    async with await connect(dsn) as conn:
        now = (await (await conn.execute("SELECT now()")).fetchone())[0].astimezone(UTC)  # type: ignore[index]
    at = (now - timedelta(days=1)).replace(microsecond=0)
    path = f"crawl-data/CC-NEWS/{at:%Y/%m}/CC-NEWS-{at:%Y%m%d%H%M%S}-00201.warc.gz"
    archive.put(path, build_warc("f1", _pages()["f1"])[0])
    return path


def _unlisted(client: CcNewsClient, delta: timedelta, fail_after: int | None = None) -> Aged:
    """The production source's view of an empty ``outlets``: a host match over no outlet (§2.4 "Host match")."""
    matcher: HostMatcher[Any] = HostMatcher({}, psl_extractor(RESERVED_SUFFIXES))
    # Nothing is admitted, so segments end by size only: 2 KiB cuts the 13 KB file into several (a stopped read then
    # has an offset).
    limits = ReaderLimits(segment_bytes=2048, segment_docs=2)
    source = CcNewsSource(client, matcher, in_process_extract, limits=limits, chunk=1)
    return Aged(source, delta, fail_after)


async def _fresh(dsn: str, client: CcNewsClient, path: str) -> tuple[dict[str, int], dict[str, Any]]:
    """``path`` read once with the registry loaded, then its embeds: its counters and its rows by ``url_key``."""
    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        delta = await age_delta(conn)
    unit = unit_of(path)
    async with await connect(as_worker(dsn)) as conn:
        file_id = (await register_units(conn, [unit]))[unit.unit_key]
    async with job(as_worker(dsn), "ingest_file", path, {"file_id": file_id, "path": path}) as ctx:
        assert (await run_unit(ctx, ccnews_source(client, delta=delta), test_pipeline(), unit, file_id)).done
    await run_embeds(dsn, FakeVoyage())
    return await _counters(dsn), {r["url_key"]: r for r in await _rows(dsn, _DOCS)}


_DOCS = """
SELECT d.document_id, d.url_key, d.status::text, d.content_class::text, d.ai_input::text, d.body_sha256, d.simhash64,
       d.outlet_id, d.crawled_at, d.first_seen_at, d.word_count, d.title, t.body, f.path, d.origin_offset
  FROM documents d LEFT JOIN document_texts t USING (document_id) JOIN ingest_files f ON f.file_id = d.origin_file_id
 ORDER BY d.url_key
"""


async def _reset(db: Database) -> admin.ResetResult:
    async with await connect(db.dsn_as("es_api")) as conn:  # the role es-admin connects as
        return await admin.backfill_reset(conn, reason="registry loaded")


async def _claim_and_run(dsn: str, client: CcNewsClient, delta: timedelta, path: str, file_id: int) -> Any:
    """The re-queued job as the worker claims it, read to its end with the registry."""
    from psycopg_pool import AsyncConnectionPool

    from es.worker import queue
    from es.worker.worker import JobContext

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        as_worker(dsn), min_size=1, max_size=3, open=False, kwargs={"autocommit": True}
    )
    await pool.open()
    try:
        async with pool.connection() as conn:
            claimed = await queue.claim(conn, "test-reset", {"ingest_file": timedelta(minutes=5)})
        assert claimed is not None and claimed.payload == {"file_id": file_id, "path": path}
        unit = unit_of(path)
        return await run_unit(JobContext(claimed, pool), ccnews_source(client, delta=delta), test_pipeline(), unit,
                              file_id)  # fmt: skip
    finally:
        await pool.close()


def _same_rows(fresh: dict[str, Any], again: dict[str, Any]) -> list[tuple[str, str]]:
    return [(k, c) for k in fresh for c in _COMPARED if fresh[k][c] != again[k][c]]


def test_a_file_read_to_done_without_a_registry_reads_again_with_a_fresh_reads_counters_and_rows(
    db: Database, db2: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    async def body() -> None:
        path = await _serve(db.dsn, archive)
        expected, fresh = await _fresh(db.dsn, client, path)
        async with await connect(db2.dsn) as conn:
            delta = await age_delta(conn)
        unit = unit_of(path)
        async with await connect(as_worker(db2.dsn)) as conn:
            file_id = (await register_units(conn, [unit]))[unit.unit_key]
        async with job(as_worker(db2.dsn), "ingest_file", path, {"file_id": file_id, "path": path}) as ctx:
            assert (await run_unit(ctx, _unlisted(client, delta), test_pipeline(), unit, file_id)).done
        lost = await _counters(db2.dsn)
        assert lost["unlisted"] > 0 and "admitted" not in lost and await _rows(db2.dsn, _DOCS) == []
        async with await connect(db2.dsn) as conn:
            await load_fixture_registry(conn)
        result = await _reset(db2)
        assert [(x.path, x.clause, x.action) for x in result.lines] == [(path, admin.BEFORE_REGISTRY, admin.REQUEUE)]
        assert (await _rows(db2.dsn, "SELECT state::text, counters FROM ingest_files")) == [
            {"state": "listed", "counters": {}}
        ]
        assert (await _claim_and_run(db2.dsn, client, delta, path, file_id)).done
        await run_embeds(db2.dsn, FakeVoyage())
        assert _uncosted(await _counters(db2.dsn)) == _uncosted(expected)
        again = {r["url_key"]: r for r in await _rows(db2.dsn, _DOCS)}
        assert set(again) == set(fresh) and _same_rows(fresh, again) == []

    run(body())


def test_a_stopped_workers_processing_file_reads_again_and_its_fenced_claim_commits_nothing(
    db: Database, db2: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    """The H19 file left ``processing`` at a non-zero offset, its job ``running`` under the stopped worker's lapsed
    lease: the reset clears its counters and offset and bumps the job's generation, so the old claim's next batch
    touches 0 rows (``StaleClaimError``), and the new claim's read counts each record once. The fence here holds
    by the job's state (``queued``) as well as its generation; ``generation`` + 1 itself is pinned by
    ``tests/db/test_backfill_reset.py``'s effect test."""

    async def body() -> None:
        path = await _serve(db.dsn, archive)
        expected, _fresh_rows = await _fresh(db.dsn, client, path)
        async with await connect(db2.dsn) as conn:
            delta = await age_delta(conn)
        unit = unit_of(path)
        async with await connect(as_worker(db2.dsn)) as conn:
            file_id = (await register_units(conn, [unit]))[unit.unit_key]
        async with job(as_worker(db2.dsn), "ingest_file", path, {"file_id": file_id, "path": path}) as stopped:
            with pytest.raises(KilledError):
                await run_unit(stopped, _unlisted(client, delta, fail_after=1), test_pipeline(), unit, file_id)
            (row,) = await _rows(db2.dsn, "SELECT state::text, resume_offset FROM ingest_files")
            assert row["state"] == "processing" and row["resume_offset"] > 0
            async with await connect(db2.dsn) as conn:
                await conn.execute("UPDATE jobs SET lease_expires_at = now() - interval '1 second'")
                await load_fixture_registry(conn)
            result = await _reset(db2)
            assert [(x.clause, x.action) for x in result.lines] == [(admin.BEFORE_REGISTRY, admin.REQUEUE)]
            with pytest.raises(StaleClaimError):  # the old claim reads on, with the registry now: fenced
                await run_unit(stopped, ccnews_source(client, delta=delta), test_pipeline(), unit, file_id)
            assert await _rows(db2.dsn, "SELECT state::text, resume_offset, counters FROM ingest_files") == [
                {"state": "listed", "resume_offset": 0, "counters": {}}
            ]
        assert (await _claim_and_run(db2.dsn, client, delta, path, file_id)).done
        await run_embeds(db2.dsn, FakeVoyage())
        assert _uncosted(await _counters(db2.dsn)) == _uncosted(expected)

    run(body())


def test_a_file_part_read_without_the_registry_then_resumed_is_reset_and_stores_every_page_once(
    db: Database, db2: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    async def body() -> None:
        path = await _serve(db.dsn, archive)
        expected, fresh = await _fresh(db.dsn, client, path)
        async with await connect(db2.dsn) as conn:
            delta = await age_delta(conn)
        unit = unit_of(path)
        async with await connect(as_worker(db2.dsn)) as conn:
            file_id = (await register_units(conn, [unit]))[unit.unit_key]
        async with job(as_worker(db2.dsn), "ingest_file", path, {"file_id": file_id, "path": path}) as ctx:
            with pytest.raises(KilledError):
                await run_unit(ctx, _unlisted(client, delta, fail_after=1), test_pipeline(), unit, file_id)
            async with await connect(db2.dsn) as conn:
                await load_fixture_registry(conn)
            # The old release resumes the file with the registry now loaded: the later pages are stored.
            assert (await run_unit(ctx, ccnews_source(client, delta=delta), test_pipeline(), unit, file_id)).done
        part = {r["url_key"] for r in await _rows(db2.dsn, _DOCS)}
        assert 0 < len(part) < len(fresh)
        result = await _reset(db2)
        assert [(x.clause, x.action) for x in result.lines] == [(admin.BEFORE_REGISTRY, admin.REQUEUE)]
        assert (await _claim_and_run(db2.dsn, client, delta, path, file_id)).done
        again = await _rows(db2.dsn, _DOCS)
        assert sorted(r["url_key"] for r in again) == sorted(fresh)  # every page once: no document twice
        counters = await _counters(db2.dsn)
        assert counters["captures"] == expected["captures"]
        assert 0 < counters["admitted"] < expected["admitted"]  # the stored pages came back as redeliveries

    run(body())
