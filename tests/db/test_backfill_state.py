"""The backfill state report (spec Part 04 §4.14 "Open" and "Done"; REQ-C3-18; M4c.9, ADR-081): ``python -m
es.ops.backfill_state`` read as ``es_api`` over seeded files, from the seed to done. Where the report and
``es.ingest.embed.backfill_open`` (the embed stage's exemption) read the same thing they agree; they differ on a
pending file whose job is dead or purged, which the report shows as stalled and the exemption does not hold open.
Synthetic rows; no vendor call."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from es.ingest.embed import backfill_open
from es.ops import admin, backfill_state
from es.ops.backfill_state import BackfillState, read_state, render
from tests.db.jobs import connect
from tests.db.test_embed_stage import pending
from tests.support.database import Database
from tests.support.pipeline import as_worker, load_fixture_registry, run
from tests.support.sweep import set_vector, unit


def _path(at: datetime, n: int) -> str:
    return f"crawl-data/CC-NEWS/{at:%Y/%m}/CC-NEWS-{at:%Y%m%d%H%M%S}-{n:05d}.warc.gz"


def _state(db: Database) -> tuple[BackfillState, bool]:
    async def body() -> tuple[BackfillState, bool]:
        async with await connect(db.dsn_as("es_api")) as conn:
            state = await read_state(conn)
        async with await connect(as_worker(db.dsn)) as conn:
            return state, await backfill_open(conn)

    result: tuple[BackfillState, bool] = run(body())
    return result


def _file(db: Database, path: str, sql: str, params: Any = ()) -> None:
    with db.connect() as conn:
        conn.execute(f"UPDATE ingest_files SET {sql} WHERE path = %s", [*params, path])  # noqa: S608 -- literals here


def _job(db: Database, path: str, state: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE jobs SET state = %s::job_state, finished_at = CASE WHEN %s IN ('queued', 'running') THEN NULL "
            "ELSE now() END WHERE kind = 'ingest_file' AND natural_key = %s",
            [state, state, path],
        )


def _seed(db: Database) -> tuple[str, str, str, str, str]:
    """Four files seeded, a polled month's file before the window, and a live file the poll wrote."""
    with db.connect() as conn:
        row = conn.execute("SELECT now()").fetchone()
        assert row is not None and isinstance(row[0], datetime)
        now = row[0].astimezone(UTC)
    a, b, c, d = (_path(now - timedelta(days=n), n) for n in (1, 2, 3, 4))
    old = _path(now - timedelta(days=400), 9)
    live = _path(now, 10)

    async def seed() -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            await load_fixture_registry(conn)  # the seed refuses while no registry version is stored (Q-110)
            await admin.backfill_seed(conn, [a, b, c, d], reason="launch")

    run(seed())
    with db.connect() as conn:
        conn.execute(  # a polled month's file the seed recorded before the window
            "INSERT INTO ingest_files (adapter_id, path, state, state_reason, listed_at) VALUES (1, %s, 'skipped', "
            "'before_window', (SELECT max(at) FROM audit_log WHERE action = 'backfill_seed'))",
            [old],
        )
        conn.execute("INSERT INTO ingest_files (adapter_id, path) VALUES (1, %s)", [live])  # the poll's file
        conn.execute("INSERT INTO jobs (kind, natural_key, priority, payload) VALUES ('ingest_file', %s, 10, '{}')",
                     [live])  # fmt: skip
    return a, b, c, d, live


def _progress(db: Database, paths: tuple[str, str, str, str, str]) -> Any:
    """a done with two documents, one embedded; b reading under a dead job; c failed; d done. Returns the document
    that awaits a first vector."""
    a, b, c, d, live = paths
    _file(db, a, "state = 'done', size_bytes = 1000, resume_offset = 1000, counters = '{\"admitted\": 2}'")
    _job(db, a, "succeeded")
    _file(db, b, "state = 'processing', size_bytes = 800, resume_offset = 300, counters = '{\"admitted\": 1}'")
    _job(db, b, "dead")
    _file(db, c, "state = 'failed', state_reason = 'object_changed', size_bytes = 500, resume_offset = 100")
    _job(db, c, "failed")
    _file(db, d, "state = 'done', size_bytes = 200, resume_offset = 200")
    _job(db, d, "succeeded")
    with db.connect() as conn:
        embedded, awaiting = pending(conn, ["Harbor ferry schedule", "School board budget"])
        set_vector(conn, embedded, unit(1.0))
        conn.execute("UPDATE documents SET origin_file_id = (SELECT file_id FROM ingest_files WHERE path = %s) "
                     "WHERE document_id = ANY (%s)", [a, [embedded, awaiting]])  # fmt: skip
        (other,) = pending(conn, ["Storm warning issued"])  # the live file's document is not the backfill's
        conn.execute("UPDATE documents SET origin_file_id = (SELECT file_id FROM ingest_files WHERE path = %s) "
                     "WHERE document_id = %s", [live, other])  # fmt: skip
    return awaiting


def test_the_report_reads_not_seeded_then_open_from_the_seed(db: Database) -> None:
    state, exempt = _state(db)
    assert state.phase == "not-seeded" and not exempt and "not seeded" in render(state)
    _seed(db)
    state, exempt = _state(db)
    assert state.phase == "open" and exempt
    assert dict(state.files) == {"listed": 4, "processing": 0, "done": 0, "skipped": 1, "failed": 0}
    assert state.total == 5 and state.finished == 1 and state.stalled == () and state.seeded_at is not None
    assert state.reasons == ("4 file(s) not yet done, skipped or failed",)


def test_the_report_reads_progress_stalled_and_failed_files(db: Database) -> None:
    paths = _seed(db)
    _, b, c, _, _ = paths
    _progress(db, paths)
    state, exempt = _state(db)
    assert state.phase == "open" and exempt
    assert dict(state.files) == {"listed": 0, "processing": 1, "done": 2, "skipped": 1, "failed": 1}
    assert state.stalled == (b,) and state.failed == (c,)
    assert (state.bytes_read, state.bytes_known, state.admitted) == (1600, 2500, 3)
    assert (state.embedded, state.awaiting_vector, state.embed_failed) == (1, 1, 0)
    assert state.reasons == ("1 file(s) not yet done, skipped or failed", "1 document(s) await a first vector")
    text = render(state)
    assert "files: 4 of 5 finished (80%)" in text and f"stalled: {b}" in text and f"failed: {c}" in text
    assert "1,600 read of 2,500 known" in text and "1 await a first vector" in text


def test_the_report_ends_with_failures_then_done_after_the_rerun(db: Database) -> None:
    paths = _seed(db)
    _, b, c, _, _ = paths
    awaiting = _progress(db, paths)
    # The excepted document: the exemption closes, the report stays open on the stalled file.
    with db.connect() as conn:
        conn.execute("UPDATE documents SET embed_failed_at = now() WHERE document_id = %s", [awaiting])
    state, exempt = _state(db)
    assert state.phase == "open" and not exempt and state.embed_failed == 1 and state.awaiting_vector == 0
    assert state.reasons == ("1 file(s) not yet done, skipped or failed",)

    # b ends; c is still failed: open has ended, and not as done (§4.14 "Done").
    _file(db, b, "state = 'done', resume_offset = 800")
    state, exempt = _state(db)
    assert state.phase == "ended-with-failures" and not state.open and not state.done and not exempt
    assert "not done: open ended with failed files" in render(state)
    assert state.as_json()["phase"] == "ended-with-failures" and state.as_json()["failed"] == [c]

    # The operator re-runs c (es-admin backfill seed --file): open again until it ends; then done.
    async def rerun() -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            await admin.backfill_file(conn, c, reason="re-read")

    run(rerun())
    state, exempt = _state(db)
    assert state.phase == "open" and exempt and state.files["listed"] == 1 and state.stalled == ()
    _file(db, c, "state = 'done', size_bytes = 500, resume_offset = 500")
    _job(db, c, "succeeded")
    state, exempt = _state(db)
    assert state.phase == "done" and state.done and not exempt
    assert render(state).startswith("backfill: done (seeded ")
    assert tuple(state.files) == backfill_state.FILE_STATES


def test_the_report_does_not_depend_on_the_jobs_which_are_purged_a_week_after_they_finish(db: Database) -> None:
    """A failed file is still failed, and a pending file is stalled, once every ``ingest_file`` job row is gone; an
    operator's skip (``es-admin ingest-file skip``) finishes a file."""
    paths = _seed(db)
    _, b, c, _, _ = paths
    _progress(db, paths)
    with db.connect() as conn:
        conn.execute(
            "UPDATE documents SET embed_failed_at = now() WHERE embed_failed_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM doc_embeddings e WHERE e.document_id = documents.document_id)"
        )
        conn.execute("DELETE FROM jobs WHERE kind = 'ingest_file'")  # as es.worker.retention purges them
    state, exempt = _state(db)
    assert state.phase == "open" and not exempt
    assert state.total == 5 and state.stalled == (b,) and state.failed == (c,)

    async def skip(path: str) -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            await admin.ingest_file_skip(conn, path, reason="truncated upstream")

    run(skip(b))
    state, _ = _state(db)
    assert state.phase == "ended-with-failures" and state.files["skipped"] == 2 and state.stalled == ()
    run(skip(c))
    state, _ = _state(db)
    assert state.phase == "done" and state.files == {"listed": 0, "processing": 0, "done": 2, "skipped": 3,
                                                     "failed": 0}  # fmt: skip


def test_the_report_reads_under_its_own_limit_and_the_session_keeps_the_roles(db: Database) -> None:
    """M4c.7a: the transaction's limit is :data:`STATEMENT_TIMEOUT`, set local to it; the session's stays es_api's
    5 s (Part 03 §3.1.1) before and after, and the report still reads."""

    async def body() -> tuple[str, str, str, str]:
        async with await connect(db.dsn_as("es_api")) as conn:
            before = str((await (await conn.execute("SHOW statement_timeout")).fetchone() or [""])[0])
            async with backfill_state.read_transaction(conn):
                inside = str((await (await conn.execute("SHOW statement_timeout")).fetchone() or [""])[0])
                read_only = str((await (await conn.execute("SHOW transaction_read_only")).fetchone() or [""])[0])
            await read_state(conn)
            after = str((await (await conn.execute("SHOW statement_timeout")).fetchone() or [""])[0])
            return before, inside, read_only, after

    before, inside, read_only, after = run(body())
    assert backfill_state.STATEMENT_TIMEOUT == "60s"
    assert (before, inside, read_only, after) == ("5s", "1min", "on", "5s")


def test_the_reports_transaction_refuses_a_write(db: Database) -> None:
    """The limit rides a read-only transaction: a write inside it fails, so the command still writes nothing."""
    import psycopg

    async def body() -> str:
        async with await connect(db.dsn_as("es_api")) as conn:
            try:
                async with backfill_state.read_transaction(conn):
                    await conn.execute("UPDATE ingest_files SET state_reason = state_reason")
            except psycopg.errors.ReadOnlySqlTransaction as exc:
                return type(exc).__name__
        return "wrote"

    assert run(body()) == "ReadOnlySqlTransaction"
