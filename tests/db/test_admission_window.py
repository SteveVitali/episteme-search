"""Admission's window check through ``search_window()`` in the committing transaction (spec Part 04 §4.5; REQ-C3-05;
M0.5 AC 5), at ``window_days`` 90 and 60. Rows are not aged: the candidates' dates are set relative to the
transaction's ``now()`` (§11.3 "Database time")."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from es.ingest.admission import AdmissionCounters, Reason, window_bounds
from tests.db.jobs import connect
from tests.support.database import Database
from tests.unit.test_admission import candidate


@pytest.mark.parametrize("window_days", [90, 60])
def test_the_window_is_read_from_search_window_when_the_batch_commits(db: Database, window_days: int) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(
                "UPDATE policy_config SET value = to_jsonb(%s::int) WHERE key = 'window_days'", (window_days,)
            )
            async with conn.transaction():
                bounds = await window_bounds(conn)
                now = (await (await conn.execute("SELECT now()")).fetchone())[0]  # type: ignore[index]
            assert bounds.now == now and bounds.window == timedelta(days=window_days)
            counters = AdmissionCounters()
            ages = {"inside": window_days - 1, "edge": window_days, "seventy": 70, "outside": window_days + 1}
            results = {
                name: counters.admit(
                    candidate("gazette-council", "gazette.example", published_at=bounds.now - timedelta(days=d)),
                    bounds,
                )
                for name, d in ages.items()
            }
            assert results["inside"] and not results["edge"] and not results["outside"]
            assert results["seventy"] is (window_days == 90)  # admitted at 90, stale at 60
            assert counters.rejected[Reason.STALE] == 3 - int(window_days == 90)

    asyncio.run(body())


def test_a_window_changed_before_the_commit_is_the_one_used(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute("UPDATE policy_config SET value = '90' WHERE key = 'window_days'")
            async with conn.transaction():
                await conn.execute("UPDATE policy_config SET value = '60' WHERE key = 'window_days'")
                assert (await window_bounds(conn)).window == timedelta(days=60)

    asyncio.run(body())


def test_a_missing_window_is_an_error_not_an_admission(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
            with pytest.raises(RuntimeError, match="window_days"):
                await window_bounds(conn)

    asyncio.run(body())
