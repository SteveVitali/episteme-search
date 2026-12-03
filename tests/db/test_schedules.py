"""The scheduler of spec Part 03 §3.8 "Schedules" (REQ-C1-11; M0.3 AC 6). Missed periods are made by ageing
``next_run_at``, never by moving the database clock."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from es.worker import schedules
from es.worker.kinds import JobKind, Registry, Slot
from es.worker.queue import AsyncConn
from es.worker.worker import JobContext
from tests.db.jobs import connect
from tests.support.database import Database


async def _noop(ctx: JobContext) -> None:
    return None


def _registry() -> Registry:
    reg = Registry({"maintenance": Slot("maintenance", 1)})
    reg.add(JobKind("hourly_kind", "maintenance", _noop, priority=10))
    return reg


async def _jobs(conn: AsyncConn) -> list[tuple[object, ...]]:
    return await (
        await conn.execute("SELECT kind, natural_key, priority, payload FROM jobs ORDER BY job_id")
    ).fetchall()


def test_a_schedule_fires_once_per_period_and_only_the_latest_missed_one(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            # Five whole periods and ten minutes behind: the periods at -5h10m ... -10m were missed.
            await conn.execute(
                "INSERT INTO schedules (name, kind, every, next_run_at, payload) VALUES"
                "('hourly', 'hourly_kind', interval '1 hour',"
                " date_trunc('second', now()) - interval '5 hours 10 minutes', '{\"x\": 1}')"
            )
            (expected_period,) = await (
                await conn.execute("SELECT next_run_at + interval '5 hours' FROM schedules")
            ).fetchone() or (None,)
            fired = await schedules.tick(conn, _registry())
            assert [(f.schedule, f.period) for f in fired] == [("hourly", expected_period)]
            assert isinstance(expected_period, datetime)
            key = f"hourly:{expected_period.astimezone(UTC):%Y-%m-%dT%H:%M:%S}Z"
            assert await _jobs(conn) == [("hourly_kind", key, 10, {"x": 1})]
            row = await (
                await conn.execute(
                    "SELECT next_run_at = %s + interval '1 hour', next_run_at > now(), last_run_at IS NOT NULL"
                    " FROM schedules",
                    (expected_period,),
                )
            ).fetchone()
            assert row == (True, True, True)

            assert await schedules.tick(conn, _registry()) == []  # nothing due until the next period
            assert len(await _jobs(conn)) == 1

            # The next period comes due (aged to five minutes after the last): it fires once, under its own key.
            await conn.execute("UPDATE schedules SET next_run_at = next_run_at - interval '55 minutes'")
            again = await schedules.tick(conn, _registry())
            assert len(again) == 1 and again[0].natural_key != key
            assert len(await _jobs(conn)) == 2

    asyncio.run(body())


def test_a_period_fired_twice_enqueues_once(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(
                "INSERT INTO schedules (name, kind, every, next_run_at) VALUES"
                " ('hourly', 'hourly_kind', interval '1 hour', now() - interval '10 minutes')"
            )
            first = await schedules.tick(conn, _registry())
            # A restore or a clock step puts next_run_at back on the same period: the queue refuses the repeat.
            await conn.execute("UPDATE schedules SET next_run_at = next_run_at - interval '1 hour'")
            second = await schedules.tick(conn, _registry())
            assert first[0].natural_key == second[0].natural_key
            assert first[0].job_id is not None and second[0].job_id is None
            assert len(await _jobs(conn)) == 1

    asyncio.run(body())


def test_concurrent_schedulers_fire_each_period_once(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            for n in range(10):
                await conn.execute(
                    "INSERT INTO schedules (name, kind, every, next_run_at) VALUES"
                    " (%s, 'hourly_kind', interval '1 hour', now() - interval '3 hours')",
                    (f"s{n}",),
                )
        conns = [await connect(db.dsn) for _ in range(4)]
        try:
            results = await asyncio.gather(*(schedules.tick(c, _registry()) for c in conns))
        finally:
            for c in conns:
                await c.close()
        fired = [f for r in results for f in r if f.job_id is not None]
        assert sorted(f.schedule for f in fired) == [f"s{n}" for n in range(10)]
        async with await connect(db.dsn) as conn:
            assert len(await _jobs(conn)) == 10

    asyncio.run(body())


def test_monthly_schedules_keep_their_utc_hour_whatever_the_session_time_zone(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute("SET TimeZone = 'America/New_York'")  # crosses a daylight-saving change below
            await conn.execute(
                "INSERT INTO schedules (name, kind, every, next_run_at) VALUES"
                " ('monthly', 'retention_monthly', interval '1 month', '2025-10-01T04:00:00Z')"
            )
            fired = await schedules.tick(conn, Registry())
            assert len(fired) == 1
            period = fired[0].period.astimezone(UTC)
            assert (period.day, period.hour, period.minute) == (1, 4, 0)
            assert fired[0].natural_key == f"monthly:{period:%Y-%m-%dT%H:%M:%S}Z"
            (next_run,) = await (await conn.execute("SELECT next_run_at FROM schedules")).fetchone() or (None,)
            assert isinstance(next_run, datetime)
            assert (next_run.astimezone(UTC).day, next_run.astimezone(UTC).hour) == (1, 4)
            assert await _jobs(conn) == [("retention_monthly", fired[0].natural_key, 100, {})]  # unregistered: 100

    asyncio.run(body())


def test_disabled_and_non_advancing_schedules_never_fire(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(
                "INSERT INTO schedules (name, kind, every, next_run_at, enabled) VALUES"
                " ('off', 'hourly_kind', interval '1 hour', now() - interval '2 hours', false),"
                " ('zero', 'hourly_kind', interval '0', now() - interval '2 hours', true)"
            )
            assert await schedules.tick(conn, _registry()) == []
            assert await _jobs(conn) == []

    asyncio.run(body())


def test_a_schedule_with_a_non_object_payload_is_skipped_and_the_rest_fire(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(
                "INSERT INTO schedules (name, kind, every, next_run_at, payload) VALUES"
                " ('bad', 'hourly_kind', interval '1 hour', now() - interval '1 minute', '[]'),"
                " ('good', 'hourly_kind', interval '1 hour', now() - interval '1 minute', '{}')"
            )
            fired = await schedules.tick(conn, _registry())
            assert [f.schedule for f in fired] == ["good"]
            assert len(await _jobs(conn)) == 1

    asyncio.run(body())
