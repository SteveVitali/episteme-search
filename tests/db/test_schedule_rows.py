"""A kind's schedule row (spec Part 03 §3.8.1; Part 04 §4.3): the worker inserts the missing row at the first period
start after ``now()``, and never changes an existing one (an operator may have disabled it)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from es.worker import schedules
from es.worker.kinds import REGISTRY, JobKind, Registry, Schedule
from tests.db.jobs import connect
from tests.fakes.queue_kinds import record_effect
from tests.support.database import Database


def test_the_ccnews_list_row_is_created_once_at_twenty_past_the_next_hour(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            created = await schedules.ensure(conn, REGISTRY)
            assert created == [k.name for k in REGISTRY if k.schedule is not None] and "ccnews_list" in created
            row = await (
                await conn.execute(
                    "SELECT kind, every, enabled, next_run_at > now(), next_run_at <= now() + interval '1 hour',"
                    " extract(minute FROM next_run_at AT TIME ZONE 'UTC'), extract(second FROM next_run_at)"
                    " FROM schedules WHERE name = 'ccnews_list'"
                )
            ).fetchone()
            assert row == ("ccnews_list", timedelta(hours=1), True, True, True, 20, 0)
            await conn.execute("UPDATE schedules SET enabled = false, every = interval '2 hours'")
            assert await schedules.ensure(conn, REGISTRY) == []
            kept = await (await conn.execute("SELECT enabled, every FROM schedules")).fetchone()
            assert kept == (False, timedelta(hours=2))

    asyncio.run(body())


def test_kinds_without_a_schedule_get_no_row(db: Database) -> None:
    registry = Registry()
    registry.add(JobKind("test_effect", "ingest", record_effect))
    registry.add(JobKind("every_fifteen", "maintenance", record_effect, schedule=Schedule(timedelta(minutes=15))))

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            assert await schedules.ensure(conn, registry) == ["every_fifteen"]
            minute = await (
                await conn.execute("SELECT extract(minute FROM next_run_at)::int % 15 FROM schedules")
            ).fetchone()
            assert minute == (0,)

    asyncio.run(body())


@pytest.mark.parametrize(("every", "offset"), [(timedelta(0), timedelta(0)), (timedelta(hours=1), timedelta(hours=1))])
def test_a_schedule_needs_a_positive_period_and_an_offset_inside_it(every: timedelta, offset: timedelta) -> None:
    with pytest.raises(ValueError, match="positive period"):
        Schedule(every, offset)
