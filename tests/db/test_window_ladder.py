"""RB-8's tabletop on the database (M4c.6 AC-3; REQ-F3-04, REQ-D2-09; ADR-080 decision 7): ``read_step`` reads the
window in force through ``search_window()`` and either the measured hot set or a post-lever reading; a synthetic
reading of 4.1 GB at the default 90 days gives 75, and the audited window command then sets it. Read as ``es_api``,
where ``python -m es.ops.window_ladder`` runs; the module itself writes nothing."""

from __future__ import annotations

import asyncio

from es.config.ops import load_ops
from es.ops.policy import set_window
from es.ops.window_ladder import LadderStep, gigabytes, read_step
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.shell import owner


def _step(db: Database, reading: int | None) -> LadderStep:
    async def body() -> LadderStep:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await read_step(conn, reading)

    return asyncio.run(body())


def _versions(db: Database) -> list[tuple[object, ...]]:
    return owner(db, "SELECT value, version FROM policy_config WHERE key = 'window_days'")


def test_the_tabletop_reading_gives_75_and_the_window_command_sets_it(db: Database) -> None:
    before = _versions(db)
    assert before == [(90, 1)]  # the seed: the default (Part 03 §3.5)
    step = _step(db, gigabytes("4.1"))
    assert step == LadderStep("set", 90, 4_100_000_000, 75)
    assert _versions(db) == before  # the ladder writes nothing

    async def apply() -> None:
        async with await connect(db.dsn_as("es_api")) as conn:
            await set_window(conn, step.proposed_days or 0, actor="test-operator", reason="RB-8 tabletop")

    asyncio.run(apply())
    assert _versions(db) == [(75, 2)]
    assert owner(db, "SELECT actor, new_value->>'value' FROM audit_log WHERE action = 'policy.set'") == [
        ("test-operator", "75")
    ]
    assert _step(db, gigabytes("4.1")) == LadderStep("set", 75, 4_100_000_000, 60)  # the next reading starts at 75


def test_without_a_reading_the_measured_hot_set_of_a_fresh_database_keeps_the_window(db: Database) -> None:
    step = _step(db, None)
    assert step.action == "keep" and step.window_days == 90
    assert 0 < step.hot_set_bytes <= load_ops().hot_set.alert_bytes
