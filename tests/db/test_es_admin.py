"""``es-admin``'s M0.8 commands (spec Part 08 §8.12, Part 04 §4.14; M0.8 AC 15): ``backfill seed [--file]``,
``ingest-file skip`` and ``job cancel``, each with its audit row and reason. File names are CC-NEWS-shaped and dated
relative to the database's ``now()`` (rows are aged, the clock is not moved). The commands run as ``es_api``, the
role ``es-admin`` connects as from M1.2a; the checks read as the owner."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from es.ops import admin
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.pipeline import load_fixture_registry, run


def _path(at: datetime, n: int) -> str:
    return f"crawl-data/CC-NEWS/{at:%Y/%m}/CC-NEWS-{at:%Y%m%d%H%M%S}-{n:05d}.warc.gz"


async def _now(conn: Any) -> datetime:
    row = await (await conn.execute("SELECT now()")).fetchone()
    assert row is not None
    return row[0].astimezone(UTC)  # type: ignore[no-any-return]


async def _rows(dsn: str, sql: str, params: Any = None) -> list[tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        return list(await (await conn.execute(sql, params)).fetchall())


def test_backfill_seed_writes_the_window_newest_first_skips_older_polled_files_and_enables_the_poll(
    db: Database,
) -> None:
    async def body() -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            await load_fixture_registry(conn)  # the seed refuses while no registry version is stored (Q-110)
            await conn.execute("UPDATE policy_config SET value = '30' WHERE key = 'window_days'")
            await conn.execute("UPDATE schedules SET enabled = false")
            now = (await _now(conn)).replace(microsecond=0)
            month_start = now.replace(day=1, hour=0, minute=0, second=0)
            inside = [_path(now - timedelta(days=d), d) for d in (1, 5, 20)]
            previous_start = (month_start - timedelta(days=1)).replace(day=1)
            # The previous month's first file: outside 30 days except on the first days after a February.
            polled_old = _path(previous_start, 90)
            outside = now - previous_start > timedelta(days=30)
            older = _path(month_start - timedelta(days=70), 91)  # not a polled month
            result = await admin.backfill_seed(conn, [*inside, polled_old, older, inside[0]], reason="launch")
        assert result.seeded == inside and result.skipped == [polled_old]  # newest first
        files = dict(
            await _rows(db.dsn, "SELECT path, state::text || ':' || coalesce(state_reason, '') FROM ingest_files")
        )
        assert files == {**dict.fromkeys(inside, "listed:"), polled_old: "skipped:before_window"}
        jobs = await _rows(
            db.dsn,
            "SELECT natural_key, priority, payload->>'path' FROM jobs WHERE kind = 'ingest_file' ORDER BY run_after",
        )
        assert [(k, p) for k, p, _ in jobs] == [(path, 100) for path in inside] and all(k == q for k, _, q in jobs)
        assert await _rows(db.dsn, "SELECT enabled FROM schedules WHERE name = 'ccnews_list'") == [(True,)]
        audit = await _rows(db.dsn, "SELECT actor, action, new_value FROM audit_log WHERE action = 'backfill_seed'")
        counts = {"seeded": len(inside), "skipped_before_window": int(outside), "reason": "launch"}
        assert audit == [("es-admin", "backfill_seed", counts)]

    run(body())


def test_backfill_seed_file_reruns_a_failed_file_only(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            await load_fixture_registry(conn)  # the seed refuses while no registry version is stored (Q-110)
            path = _path(await _now(conn), 1)
            await admin.backfill_seed(conn, [path])
            with pytest.raises(admin.AdminError, match="not a failed file"):
                await admin.backfill_file(conn, path, reason="too early")
            await conn.execute(
                "UPDATE ingest_files SET state = 'failed', state_reason = 'object_changed', resume_offset = 9, "
                "counters = '{\"captures\": 3}'"
            )
            await conn.execute("UPDATE jobs SET state = 'failed', finished_at = now() WHERE kind = 'ingest_file'")
            await admin.backfill_file(conn, path, reason="object replaced upstream")
        # The counters are kept and the job carries how far they reach (D-M0.8-5): the batches the failed run
        # committed are read again and not counted twice; the file ends with an uninterrupted run's counters.
        assert await _rows(db.dsn, "SELECT state::text, resume_offset, counters FROM ingest_files") == [
            ("listed", 0, {"captures": 3})
        ]
        assert await _rows(
            db.dsn, "SELECT state::text, attempts, payload->'counted_through' FROM jobs WHERE kind = 'ingest_file'"
        ) == [("queued", 0, 9)]
        assert await _rows(
            db.dsn, "SELECT object_id, new_value->>'reason' FROM audit_log WHERE action = 'backfill_file'"
        ) == [(path, "object replaced upstream")]

    run(body())


def test_a_second_rerun_of_the_same_object_keeps_the_larger_counted_prefix(db: Database) -> None:
    """D-M0.8-5: the first rerun fails before the failed run's cursor (9), so it counted nothing up to it; the second
    rerun still skips counting up to 9. Once the object differs (another etag), only the latest run's cursor counts."""

    async def fail(conn: Any, path: str, offset: int, etag: str) -> None:
        await conn.execute("UPDATE ingest_files SET state = 'failed', state_reason = 'object_changed', "
                           "resume_offset = %s, etag = %s", [offset, etag])  # fmt: skip
        await conn.execute("UPDATE jobs SET state = 'failed', finished_at = now() WHERE kind = 'ingest_file'")

    async def body() -> list[Any]:
        seen = []
        async with await connect(db.dsn_as("es_api")) as conn:
            await load_fixture_registry(conn)  # the seed refuses while no registry version is stored (Q-110)
            path = _path(await _now(conn), 3)
            await admin.backfill_seed(conn, [path])
            for offset, etag in ((9, '"e1"'), (4, '"e1"'), (12, '"e1"'), (5, '"e2"')):
                await fail(conn, path, offset, etag)
                await admin.backfill_file(conn, path, reason="re-read")
                (row,) = await _rows(db.dsn, "SELECT payload FROM jobs WHERE kind = 'ingest_file'")
                seen.append((row[0]["counted_through"], row[0]["counted_etag"]))
        return seen

    assert run(body()) == [(9, '"e1"'), (9, '"e1"'), (12, '"e1"'), (5, '"e2"')]


def test_ingest_file_skip_records_skipped_and_cancels_the_open_job(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            await load_fixture_registry(conn)  # the seed refuses while no registry version is stored (Q-110)
            path = _path(await _now(conn), 2)
            await admin.backfill_seed(conn, [path])
            await admin.ingest_file_skip(conn, path, reason="truncated upstream")
            with pytest.raises(admin.AdminError):
                await admin.ingest_file_skip(conn, "crawl-data/CC-NEWS/2026/01/none.warc.gz", reason="x")
            with pytest.raises(admin.AdminError, match="already skipped"):
                await admin.ingest_file_skip(conn, path, reason="twice")
        assert await _rows(db.dsn, "SELECT state::text, state_reason FROM ingest_files") == [("skipped", "operator")]
        assert await _rows(db.dsn, "SELECT state::text FROM jobs WHERE kind = 'ingest_file'") == [("cancelled",)]
        (audit,) = await _rows(
            db.dsn, "SELECT actor, object_id, new_value FROM audit_log WHERE action = 'ingest_file_skip'"
        )
        assert audit[:2] == ("es-admin", path) and audit[2]["reason"] == "truncated upstream"

    run(body())


def test_job_cancel_cancels_with_a_reason_and_refuses_a_finished_job(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            row = await (
                await conn.execute(
                    "INSERT INTO jobs (kind, natural_key) VALUES ('embed', 'embed:x:0') RETURNING job_id"
                )
            ).fetchone()
            assert row is not None
            await admin.job_cancel(conn, row[0], reason="stuck batch")
            with pytest.raises(admin.AdminError, match="already finished"):
                await admin.job_cancel(conn, row[0], reason="again")
        assert await _rows(db.dsn, "SELECT state::text FROM jobs") == [("cancelled",)]
        assert await _rows(
            db.dsn, "SELECT object_kind, old_value, new_value FROM audit_log WHERE action = 'job_cancel'"
        ) == [("job", {"state": "queued"}, {"state": "cancelled", "reason": "stuck batch"})]

    run(body())


def test_the_cli_requires_a_reason_where_section_8_12_shows_one() -> None:
    for argv in (["job", "cancel", "5"], ["ingest-file", "skip", "a.warc.gz"]):
        with pytest.raises(SystemExit) as exit_info:
            admin.main(argv)
        assert exit_info.value.code == 2
