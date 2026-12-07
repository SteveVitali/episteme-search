"""``ingested_through`` and the CC-NEWS stall on clock fixtures (spec Part 04 §4.3, Part 01 §1.6.2; REQ-C3-20; M1.6b
AC-7). Every instant is a fixture: the WARC-Dates of the stored documents and the listing times of the files, against
a ``FakeClock``."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from psycopg.types.json import Jsonb

from es.clock import FakeClock
from es.ingest import freshness
from es.ingest.freshness import (
    INGESTED_THROUGH_KEY,
    LAST_NEW_PATH_KEY,
    check_stall,
    newest_complete,
    update_ingested_through,
)
from es.search.pipeline import stored_instant
from es.sources.ccnews.poller import Listing, Month, make_handler, record_listings
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, store
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, run

T0 = datetime(2026, 12, 5, 0, tzinfo=UTC)  # synthetic
BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."


def _path(n: int) -> str:
    return f"crawl-data/CC-NEWS/2026/12/CC-NEWS-20261205{n:06d}-{n:05d}.warc.gz"


class Files:
    """CC-NEWS files with their jobs and documents, written as the owner."""

    def __init__(self, db: Database) -> None:
        self.db = db
        with db.connect() as conn:
            self.outlet = outlet(conn, "fresh.example")

    def add(self, n: int, *, state: str = "done", job: str | None = "succeeded", priority: int = 10,
            warc_dates: tuple[datetime, ...] = (), listed_at: datetime | None = None) -> int:  # fmt: skip
        with self.db.connect() as conn:
            row = conn.execute(
                "INSERT INTO ingest_files (path, adapter_id, state, listed_at) VALUES (%s, 1, %s::file_state, %s) "
                "RETURNING file_id",
                [_path(n), state, listed_at or T0 + timedelta(hours=n)],
            ).fetchone()
            assert row is not None
            if job is not None:
                conn.execute(
                    "INSERT INTO jobs (kind, natural_key, priority, state) "
                    "VALUES ('ingest_file', %s, %s, %s::job_state)",
                    [_path(n), priority, job],
                )
            for i, at in enumerate(warc_dates):
                [doc] = store(conn, self.outlet, [Doc(f"File {n} story {i}", at - timedelta(hours=1), BODY)])
                conn.execute("UPDATE documents SET origin_file_id = %s, crawled_at = %s WHERE document_id = %s",
                             [row[0], at, doc])  # fmt: skip
        return int(str(row[0]))

    def job(self, n: int, state: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE jobs SET state = %s::job_state WHERE natural_key = %s", [state, _path(n)])


async def _update(dsn: str) -> datetime | None:
    async with await connect(as_worker(dsn)) as conn:  # the worker writes it (the poller and the file run)
        return await update_ingested_through(conn)


def _stored(db: Database) -> Any:
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM instance_state WHERE key = %s", [INGESTED_THROUGH_KEY]).fetchone()
    return None if row is None else stored_instant(row[0])


def test_nothing_finished_stores_nothing(db: Database) -> None:
    files = Files(db)
    assert run(_update(db.dsn)) is None and _stored(db) is None
    files.add(1, state="processing", job="running", warc_dates=(T0,))
    assert run(_update(db.dsn)) is None and _stored(db) is None


def test_it_is_the_last_warc_date_of_the_newest_file_with_no_unfinished_earlier_live_file(db: Database) -> None:
    files = Files(db)
    files.add(1, warc_dates=(T0 + timedelta(minutes=5), T0 + timedelta(minutes=50), T0 + timedelta(minutes=20)))
    files.add(2, state="processing", job="running", warc_dates=(T0 + timedelta(hours=1, minutes=40),))
    files.add(3, warc_dates=(T0 + timedelta(hours=2, minutes=55),))
    assert run(_update(db.dsn)) == T0 + timedelta(minutes=50)  # file 3 waits for file 2
    assert _stored(db) == T0 + timedelta(minutes=50)
    files.job(2, "succeeded")
    with db.connect() as conn:
        conn.execute("UPDATE ingest_files SET state = 'done' WHERE path = %s", [_path(2)])
    assert run(_update(db.dsn)) == T0 + timedelta(hours=2, minutes=55)
    assert _stored(db) == T0 + timedelta(hours=2, minutes=55)


def test_a_queued_live_file_holds_it_back_and_a_backfill_file_never_does(db: Database) -> None:
    files = Files(db)
    files.add(1, warc_dates=(T0 + timedelta(minutes=30),))
    files.add(2, state="listed", job="queued", warc_dates=())
    files.add(3, warc_dates=(T0 + timedelta(hours=3),))
    assert run(_update(db.dsn)) == T0 + timedelta(minutes=30)
    files.job(2, "succeeded")
    files.add(0, state="listed", job="queued", priority=100)  # an earlier backfill file, still queued
    with db.connect() as conn:
        conn.execute("UPDATE ingest_files SET state = 'done' WHERE path = %s", [_path(2)])
    assert run(_update(db.dsn)) == T0 + timedelta(hours=3)


def test_a_permanently_failed_or_skipped_file_counts_as_finished(db: Database) -> None:
    files = Files(db)
    files.add(1, warc_dates=(T0 + timedelta(minutes=30),))
    files.add(2, state="failed", job="failed", warc_dates=(T0 + timedelta(hours=1, minutes=10),))
    assert run(_update(db.dsn)) == T0 + timedelta(hours=1, minutes=10)
    files.add(3, state="skipped", job="succeeded", warc_dates=())  # stored nothing: the value stays
    assert run(_update(db.dsn)) == T0 + timedelta(hours=1, minutes=10)
    files.add(4, job=None, warc_dates=(T0 + timedelta(hours=4),))  # its job row was purged after 7 days
    assert run(_update(db.dsn)) == T0 + timedelta(hours=4)


def test_it_never_moves_backwards(db: Database) -> None:
    files = Files(db)
    files.add(1, warc_dates=(T0 + timedelta(hours=2),))
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO instance_state (key, value) VALUES (%s, to_jsonb(%s::text))",
            [INGESTED_THROUGH_KEY, (T0 + timedelta(hours=5)).isoformat()],
        )
    assert run(_update(db.dsn)) == T0 + timedelta(hours=5) and _stored(db) == T0 + timedelta(hours=5)


def test_only_cc_news_files_count(db: Database) -> None:
    files = Files(db)
    files.add(1, warc_dates=(T0 + timedelta(minutes=30),))
    with db.connect() as conn:
        conn.execute("UPDATE ingest_files SET adapter_id = 2 WHERE path = %s", [_path(1)])

    async def newest() -> datetime | None:
        async with await connect(as_worker(db.dsn)) as conn:
            return await newest_complete(conn)

    assert run(newest()) is None


# ---- the stall (6 hours without a new path) ------------------------------------------------------------------------


async def _stall(dsn: str, at: datetime) -> Any:
    async with await connect(as_worker(dsn)) as conn:
        return await check_stall(conn, FakeClock(at))


def test_the_stall_fires_after_six_hours_without_a_new_live_path(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    files = Files(db)
    caplog.set_level(logging.WARNING, logger="es.ingest.freshness")
    assert run(_stall(db.dsn, T0)).age is None  # nothing listed yet: nothing fires
    last = T0 + timedelta(hours=2)
    files.add(1, listed_at=T0)
    files.add(2, listed_at=last)
    files.add(3, priority=100, listed_at=last + timedelta(hours=5))  # a backfill path is not a new live path
    at_six = run(_stall(db.dsn, last + timedelta(hours=6)))
    assert at_six.last_listed_at == last and at_six.age == timedelta(hours=6) and not at_six.stalled
    assert "ccnews_stalled" not in caplog.text
    over = run(_stall(db.dsn, last + timedelta(hours=6, seconds=1)))
    assert over.stalled and "ALERT ccnews_stalled: no new CC-NEWS path for 6.0 h" in caplog.text
    files.add(4, listed_at=last + timedelta(hours=6, minutes=30))  # a new path arrives
    assert not run(_stall(db.dsn, last + timedelta(hours=7))).stalled


def test_a_document_without_an_origin_file_is_ignored(db: Database) -> None:
    files = Files(db)
    files.add(1, warc_dates=(T0,))
    with db.connect() as conn:
        store(conn, files.outlet, [Doc("Unattached", T0 + timedelta(days=1), BODY)])
    assert run(_update(db.dsn)) == T0
    assert isinstance(files.outlet, UUID)


def _stamp(db: Database, at: datetime) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO instance_state (key, value) VALUES (%s, to_jsonb(%s::text)) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            [LAST_NEW_PATH_KEY, at.isoformat()],
        )


def test_the_stall_reads_the_last_new_path_stamp_which_outlives_the_job_purge(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    """A stall longer than the 7 days finished jobs are kept: no job row is left, the stamp still ages."""
    files = Files(db)
    caplog.set_level(logging.WARNING, logger="es.ingest.freshness")
    files.add(1, job=None, listed_at=T0)  # its job was purged
    _stamp(db, T0)
    week = run(_stall(db.dsn, T0 + timedelta(days=8)))
    assert week.last_listed_at == T0 and week.stalled and "ALERT ccnews_stalled" in caplog.text
    files.add(2, listed_at=T0 + timedelta(days=9))  # a live job listed later than the stamp: the stamp still rules
    assert run(_stall(db.dsn, T0 + timedelta(days=8))).last_listed_at == T0


def test_recording_a_new_live_path_stamps_it_and_an_old_path_does_not(db: Database) -> None:
    async def record(paths: list[str]) -> None:
        async with await connect(as_worker(db.dsn)) as conn, conn.transaction():
            await record_listings(conn, [Listing(Month(2026, 12), 200, paths)])

    def stamp() -> Any:
        with db.connect() as conn:
            row = conn.execute("SELECT value FROM instance_state WHERE key = %s", [LAST_NEW_PATH_KEY]).fetchone()
        return None if row is None else stored_instant(row[0])

    run(record([_path(1)]))
    first = stamp()
    assert first is not None
    with db.connect() as conn:
        conn.execute("UPDATE instance_state SET value = to_jsonb('2026-01-01T00:00:00+00:00'::text) WHERE key = %s",
                     [LAST_NEW_PATH_KEY])  # fmt: skip
    run(record([_path(1)]))  # already recorded: not a new path
    assert stamp() == datetime(2026, 1, 1, tzinfo=UTC)
    run(record([_path(2)]))
    assert stamp() > datetime(2026, 1, 1, tzinfo=UTC)


def test_a_failed_poll_still_checks_the_stall(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    """The listing unreachable for hours is the likeliest stall: the handler's error does not skip the check."""

    class Unreachable:
        def __getattr__(self, name: str) -> Any:
            def fail(*args: Any, **kwargs: Any) -> Any:
                raise ConnectionError("listing unreachable")

            return fail

        def close(self) -> None:
            return None

    _stamp(db, T0)
    caplog.set_level(logging.WARNING, logger="es.ingest.freshness")
    handler = make_handler(Unreachable, FakeClock(T0 + timedelta(hours=7)))  # type: ignore[arg-type]

    async def poll() -> None:
        async with job(as_worker(db.dsn), "ccnews_list", "stall-test") as ctx:
            await handler(ctx)

    with pytest.raises(ConnectionError):
        run(poll())
    assert "ALERT ccnews_stalled: no new CC-NEWS path for 7.0 h" in caplog.text


def test_a_smaller_first_write_never_replaces_a_larger_one(db: Database) -> None:
    """Two first writes racing (no row to lock yet): the guarded upsert keeps the larger instant."""
    with db.connect() as conn:
        for at in (T0 + timedelta(hours=5), T0 + timedelta(hours=2)):
            conn.execute(freshness._WRITE, {"key": INGESTED_THROUGH_KEY, "value": Jsonb(at.isoformat())})
    assert _stored(db) == T0 + timedelta(hours=5)


def test_an_empty_newest_file_gives_way_to_the_newest_earlier_one_that_stored_documents(db: Database) -> None:
    files = Files(db)
    files.add(1, warc_dates=(T0 + timedelta(minutes=40),))
    files.add(2, state="skipped", job="succeeded")  # newest finished, stored nothing
    assert run(_update(db.dsn)) == T0 + timedelta(minutes=40)
