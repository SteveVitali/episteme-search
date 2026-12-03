"""The shared helpers M0.4 owns: pipeline_versions registration, the rights lock, the audit_log write (deliverable 8;
spec §3.2.1, §2.8, §3.4)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from es.db.audit import write_audit, write_audit_sync
from es.db.rights_lock import take_rights_lock, take_rights_lock_sync
from es.db.versions import ensure_version, ensure_version_sync
from es.worker import queue
from es.worker.queue import LockOrderError, LockStage
from tests.db.jobs import connect
from tests.support.database import Database

type Conn = psycopg.Connection[Any]


def test_ensure_version_inserts_a_missing_pair_and_never_edits_one(db: Database, conn: Conn) -> None:
    first = ensure_version_sync(conn, "rights", "rights/1")
    created = conn.execute("SELECT created_at FROM pipeline_versions WHERE version_id = %s", [first]).fetchone()
    assert ensure_version_sync(conn, "rights", "rights/1") == first
    second = ensure_version_sync(conn, "rights", "rights/2")
    assert second != first
    # Finding an existing pair draws no identity value (version_id is a smallint): the next new pair is the next id.
    for _ in range(5):
        assert ensure_version_sync(conn, "rights", "rights/2") == second
    assert ensure_version_sync(conn, "rights", "rights/3") == second + 1
    assert conn.execute("SELECT created_at FROM pipeline_versions WHERE version_id = %s", [first]).fetchone() == created

    async def body() -> int:
        async with await connect(db.dsn) as aconn:
            return await ensure_version(aconn, "rights", "rights/1")

    assert asyncio.run(body()) == first
    assert conn.execute("SELECT count(*) FROM pipeline_versions WHERE component = 'rights'").fetchone() == (3,)
    for bad in (("", "v"), ("c", ""), (" c", "v"), ("c", "v ")):
        with pytest.raises(ValueError, match="trimmed"):
            ensure_version_sync(conn, *bad)


def _lock_timeout(conn: Conn) -> None:
    conn.execute("SET lock_timeout = '200ms'")


def test_exclusive_and_shared_rights_locks_exclude_each_other(db: Database) -> None:
    with db.connect(autocommit=False) as a, db.connect(autocommit=False) as b, db.connect(autocommit=False) as c:
        take_rights_lock_sync(a, exclusive=False)
        take_rights_lock_sync(b, exclusive=False)  # two batches share it
        _lock_timeout(c)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            take_rights_lock_sync(c, exclusive=True)
        c.rollback()
        a.rollback()
        b.rollback()  # transaction-level: released at the end of the transaction
        take_rights_lock_sync(c, exclusive=True)
        _lock_timeout(a)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            take_rights_lock_sync(a, exclusive=False)
        a.rollback()
        c.rollback()


def test_the_rights_lock_is_refused_outside_a_transaction(conn: Conn) -> None:
    with pytest.raises(LockOrderError, match="inside an open transaction"):
        take_rights_lock_sync(conn, exclusive=True)  # an autocommit statement would release it at once


def test_inside_a_fenced_step_the_rights_lock_follows_the_fence_and_precedes_the_clock(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await queue.enqueue(conn, "test_effect", "k")
            job = await queue.claim(conn, "w", {"test_effect": timedelta(minutes=5)})
            assert job is not None
            async with queue.fenced_step(conn, job) as step:
                await take_rights_lock(conn, exclusive=False, step=step)
                step.take(LockStage.CLOCK)
                with pytest.raises(LockOrderError, match="RIGHTS after CLOCK"):
                    await take_rights_lock(conn, exclusive=False, step=step)
                await step.finish()

    asyncio.run(body())


def test_audit_rows_commit_or_roll_back_with_their_change(db: Database, conn: Conn) -> None:
    with db.connect(autocommit=False) as tx:
        write_audit_sync(tx, actor="op", action="outlet.flag", object_kind="outlet", object_id="gazette.example",
                         old={"blurb_off": False}, new={"blurb_off": True})  # fmt: skip
        tx.rollback()
    assert conn.execute("SELECT count(*) FROM audit_log").fetchone() == (0,)

    async def body() -> int:
        async with await connect(db.dsn) as aconn, aconn.transaction():
            return await write_audit(aconn, actor="op", action="registry.load", object_kind="outlet",
                                     object_id="gazette.example", new={"registry_version": 1})  # fmt: skip

    audit_id = asyncio.run(body())
    row = conn.execute("SELECT actor, action, object_kind, object_id, old_value, new_value FROM audit_log").fetchone()
    assert row == ("op", "registry.load", "outlet", "gazette.example", None, {"registry_version": 1})
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute("UPDATE audit_log SET actor = 'x' WHERE audit_id = %s", [audit_id])
    with pytest.raises(ValueError, match="actor"):
        write_audit_sync(conn, actor=" ", action="a", object_kind="k", object_id="i")
