"""S1, the poller (spec Part 04 §4.3; REQ-A1-01, REQ-C3-02; M0.5 AC 1): listings across a month boundary, from the
fixture server, recorded in a migrated clone."""

from __future__ import annotations

import asyncio
import gzip
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from es.clock import FakeClock
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.poller import (
    LISTING_MAX_BYTES,
    ListingTooLargeError,
    ListingUnavailableError,
    Month,
    accepted,
    fetch_listings,
    listing_months,
    make_handler,
    parse_listing,
    read_validators,
    record_listings,
)
from es.worker.kinds import REGISTRY, Registry, Schedule
from es.worker.worker import Worker
from tests.db.jobs import connect, wait_for
from tests.db.search_rows import Doc, outlet, store
from tests.fakes.queue_kinds import FAST
from tests.pipeline.conftest import LAST_MODIFIED, Sleeps, listing_path, make_client
from tests.support.database import Database
from tests.support.fixture_server import Fault, FixtureServer
from tests.support.warcgen import FILES, LISTINGS

EXPECTED = sorted(set(FILES.values()))  # every listed file, once
JAN, FEB = Month(2026, 1), Month(2026, 2)


async def _poll(conn: Any, client: CcNewsClient, clock: FakeClock) -> Any:
    months = listing_months(clock.now())
    validators = await read_validators(conn, months)
    listings = await asyncio.to_thread(fetch_listings, client, months, validators)
    async with conn.transaction():
        return await record_listings(conn, listings)


async def _files_and_jobs(conn: Any) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    files = await (await conn.execute("SELECT file_id, path, state::text FROM ingest_files ORDER BY path")).fetchall()
    jobs = await (
        await conn.execute("SELECT natural_key, priority, payload FROM jobs WHERE kind = 'ingest_file' ORDER BY 1")
    ).fetchall()
    return files, jobs


def test_listings_across_a_month_boundary_with_a_503_enqueue_every_file_exactly_once(
    db: Database, archive: FixtureServer, client: CcNewsClient, test_clock: FakeClock
) -> None:
    archive.inject(listing_path("2026/01"), Fault(status=503))

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            first = await _poll(conn, client, test_clock)
            assert first.bad_lines == 2  # a February path in January's listing; a name without .gz in February's
            assert first.listed == 5  # the late January file is listed in January's listing (and only there)
            assert len(first.new_files) == 5
            files, jobs = await _files_and_jobs(conn)
            assert [f[1] for f in files] == EXPECTED and {f[2] for f in files} == {"listed"}
            by_path = {f[1]: f[0] for f in files}
            assert [j[0] for j in jobs] == EXPECTED
            assert all(j[1] == 10 and j[2] == {"file_id": by_path[j[0]], "path": j[0]} for j in jobs)

            second = await _poll(conn, client, test_clock)  # validators kept: both answer 304
            assert (second.new_files, second.unchanged, second.listed) == ([], 2, 0)
            await conn.execute("DELETE FROM instance_state WHERE key LIKE 'ccnews_listing:%'")
            third = await _poll(conn, client, test_clock)  # full GETs again: the unique insert adds nothing
            assert (third.new_files, third.listed) == ([], 5)
            assert await _files_and_jobs(conn) == (files, jobs)

    asyncio.run(body())
    jan = archive.requests(listing_path("2026/01"))
    assert [r.status for r in jan] == [503, 200, 304, 200]  # the 503 was retried within the poll
    conditional = jan[2].headers
    assert conditional["If-None-Match"] == archive.resource(listing_path("2026/01")).etag
    assert conditional["If-Modified-Since"] == LAST_MODIFIED
    assert "If-None-Match" not in jan[1].headers and "If-None-Match" not in jan[3].headers


def test_a_listing_over_five_megabytes_is_refused_and_nothing_is_recorded(
    db: Database, archive: FixtureServer, client: CcNewsClient, test_clock: FakeClock
) -> None:
    archive.put(listing_path("2026/02"), os.urandom(LISTING_MAX_BYTES + 1))

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            with pytest.raises(ListingTooLargeError):
                await _poll(conn, client, test_clock)
            assert await _files_and_jobs(conn) == ([], [])
            assert await read_validators(conn, [JAN, FEB]) == {}

    asyncio.run(body())


def test_the_bound_is_five_megabytes_and_a_listing_at_it_is_read() -> None:
    assert LISTING_MAX_BYTES == 5_000_000  # §4.3: "a listing over 5 MB is refused"
    line = "crawl-data/CC-NEWS/2026/02/CC-NEWS-20260201004410-00104.warc.gz\n"
    text = (line * (LISTING_MAX_BYTES // len(line))).encode()
    text += b"\n" * (LISTING_MAX_BYTES - len(text))  # exactly at the bound: not over it
    paths, bad = parse_listing(FEB, gzip.compress(text, mtime=0))
    assert len(paths) == LISTING_MAX_BYTES // len(line) and bad == 0
    with pytest.raises(ListingTooLargeError):
        parse_listing(FEB, gzip.compress(text + b"\n", mtime=0))


def test_a_listing_without_a_content_length_is_bounded_while_it_streams(
    archive: FixtureServer, client: CcNewsClient
) -> None:
    archive.inject(listing_path("2026/01"), Fault(close_delimited=True))
    (jan,) = fetch_listings(client, [JAN], {})  # a close-delimited listing within the bound is read as usual
    assert (len(jan.paths), jan.bad_lines) == (3, 1)
    archive.put(listing_path("2026/02"), os.urandom(LISTING_MAX_BYTES + 1))
    archive.inject(listing_path("2026/02"), Fault(close_delimited=True))
    with pytest.raises(ListingTooLargeError, match="over 5000000 bytes"):
        fetch_listings(client, [FEB], {})


def test_a_listing_answered_otherwise_or_not_gzip_is_unavailable(archive: FixtureServer, client: CcNewsClient) -> None:
    archive.inject(listing_path("2026/01"), Fault(status=403))
    with pytest.raises(ListingUnavailableError, match="403"):
        fetch_listings(client, [JAN], {})
    archive.put(listing_path("2026/02"), b"crawl-data/CC-NEWS/2026/02/not-gzip\n")
    with pytest.raises(ListingUnavailableError, match="decompress"):
        fetch_listings(client, [FEB], {})


def test_the_validators_are_written_in_the_transaction_that_records_the_files(
    db: Database, client: CcNewsClient, test_clock: FakeClock
) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            listings = await asyncio.to_thread(fetch_listings, client, listing_months(test_clock.now()), {})
            seen: list[object] = []

            async def record_then_fail() -> None:
                async with conn.transaction():
                    seen.append(len((await record_listings(conn, listings)).new_files))
                    seen.append(set(await read_validators(conn, [JAN, FEB])))
                    raise RuntimeError("rolled back")

            with pytest.raises(RuntimeError, match="rolled back"):
                await record_then_fail()
            assert seen == [5, {JAN, FEB}]
            assert await _files_and_jobs(conn) == ([], [])
            assert await read_validators(conn, [JAN, FEB]) == {}

    asyncio.run(body())


def test_a_listing_that_expands_past_five_megabytes_is_refused() -> None:
    line = "crawl-data/CC-NEWS/2026/02/CC-NEWS-20260201004410-00104.warc.gz\n"
    bomb = gzip.compress((line * (LISTING_MAX_BYTES // len(line) + 2)).encode(), mtime=0)
    assert len(bomb) < LISTING_MAX_BYTES
    with pytest.raises(ListingTooLargeError):
        parse_listing(FEB, bomb)


def test_a_new_month_without_a_listing_yet_is_no_error(
    db: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    clock = FakeClock(datetime(2026, 3, 1, 0, 20, tzinfo=UTC))  # March has no listing: 404, nothing new

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            result = await _poll(conn, client, clock)
            assert (len(result.new_files), result.unchanged) == (2, 1)  # February's two files; March unchanged

    asyncio.run(body())


@pytest.mark.parametrize(
    ("line", "month", "ok"),
    [
        ("crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc.gz", JAN, True),
        ("crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc.gz", FEB, False),  # another month
        ("crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc", JAN, False),
        ("crawl-data/CC-NEWS/2026/01/CC-NEWS-2026013123530-00103.warc.gz", JAN, False),
        ("crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-0103.warc.gz", JAN, False),
        ("/crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc.gz", JAN, False),
        ("crawl-data/CC-MAIN-2026-05/segments/x.warc.gz", JAN, False),
        ("crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc.gz\nX", JAN, False),
        ("crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc.gz\n", JAN, False),
        (" crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc.gz", JAN, False),  # padded: not repaired
        ("crawl-data/CC-NEWS/\u0662\u0660\u0662\u0666/01/CC-NEWS-20260131235301-00103.warc.gz", JAN, False),  # Arabic
    ],
)
def test_the_accepted_line_rule(line: str, month: Month, ok: bool) -> None:
    assert accepted(line, month) is ok


def test_the_months_are_the_previous_and_the_current_utc_month() -> None:
    assert listing_months(datetime(2026, 1, 1, 0, 20, tzinfo=UTC)) == (Month(2025, 12), JAN)
    assert listing_months(datetime(2026, 2, 28, 23, 59, tzinfo=UTC)) == (JAN, FEB)
    with pytest.raises(ValueError, match="timezone-aware"):
        listing_months(datetime(2026, 2, 1))  # noqa: DTZ001 -- the refusal under test


def test_the_fixture_listings_hold_the_lines_the_tests_expect() -> None:
    assert sum(len(lines) for lines in LISTINGS.values()) == 7
    assert parse_listing(JAN, gzip.compress("\n".join(LISTINGS["2026/01"]).encode()))[1] == 1


def test_the_ccnews_list_job_runs_hourly_at_twenty_past_on_the_scheduler(
    db: Database, archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps
) -> None:
    production = REGISTRY.get("ccnews_list")
    assert production is not None
    assert (production.slot, production.priority) == ("ingest", 10)
    assert production.schedule == Schedule(every=timedelta(hours=1), offset=timedelta(minutes=20))

    registry = Registry()
    handler = make_handler(lambda: make_client(archive, test_clock, sleeps), test_clock)
    registry.add(replace(production, handler=handler))  # ingest_file has no handler yet (M0.8): its jobs wait

    finished_at = datetime(2026, 2, 27, 23, 59, 30, tzinfo=UTC)  # synthetic WARC-Date of an earlier, finished file
    with db.connect() as sync:
        file_id = sync.execute(
            "INSERT INTO ingest_files (path, state) VALUES ('crawl-data/CC-NEWS/2000/01/early.warc.gz', 'done') "
            "RETURNING file_id"
        ).fetchone()[0]  # type: ignore[index]
        o = outlet(sync, "early.example")
        [doc] = store(sync, o, [Doc("Early story", finished_at - timedelta(hours=1), "Body of the early story.")])
        sync.execute("UPDATE documents SET origin_file_id = %s, crawled_at = %s WHERE document_id = %s",
                     [file_id, finished_at, doc])  # fmt: skip

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            worker = Worker(db.dsn, registry, FAST)
            task = asyncio.create_task(worker.run())

            async def created() -> bool:
                row = await (
                    await conn.execute(
                        "SELECT next_run_at > now(), extract(minute FROM next_run_at AT TIME ZONE 'UTC'),"
                        " every FROM schedules WHERE name = 'ccnews_list'"
                    )
                ).fetchone()
                return row is not None and row[0] and row[1] == 20

            await wait_for(created, what="the ccnews_list schedule row")
            await conn.execute("UPDATE schedules SET next_run_at = now() - interval '1 second'")

            async def recorded() -> bool:
                n = await (await conn.execute("SELECT count(*) FROM ingest_files")).fetchone()
                done = await (await conn.execute("SELECT state::text FROM jobs WHERE kind = 'ccnews_list'")).fetchall()
                return n is not None and n[0] == 5 + 1 and [d[0] for d in done] == ["succeeded"]  # + the early file

            await wait_for(recorded, what="the poll's rows")
            worker.stop()
            await task
            # The handler's hook (REQ-C3-20): the five new files are queued live jobs, later than the finished one.
            row = await (
                await conn.execute("SELECT value FROM instance_state WHERE key = 'ingested_through'")
            ).fetchone()
            assert row is not None and datetime.fromisoformat(row[0]) == finished_at

    asyncio.run(body())
