"""Helpers for the queue's database tests: async connections to a clone, and row reads and ageing.

Tests age rows (``lease_expires_at``, ``run_after``, ``next_run_at``) instead of moving the database clock (§11.3
"Database time").
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg

from es.worker.queue import AsyncConn

__all__ = ["age", "connect", "job_row", "wait_for"]


async def connect(dsn: str) -> AsyncConn:
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True)


async def job_row(conn: AsyncConn, job_id: int) -> dict[str, Any]:
    cur = await conn.execute(
        "SELECT state::text, generation, attempts, lease_owner, last_error, finished_at, run_after - updated_at,"
        " lease_expires_at FROM jobs WHERE job_id = %s",
        (job_id,),
    )
    row = await cur.fetchone()
    assert row is not None, f"no job {job_id}"
    names = ("state", "generation", "attempts", "lease_owner", "last_error", "finished_at", "backoff", "lease_expires")
    return dict(zip(names, row, strict=True))


async def age(conn: AsyncConn, job_id: int, *, lease: bool = False, run_after: bool = False) -> None:
    """Move a job's lease end and/or ``run_after`` one second into the past."""
    if lease:
        await conn.execute(
            "UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE job_id = %s", (job_id,)
        )
    if run_after:
        await conn.execute("UPDATE jobs SET run_after = now() - interval '1 second' WHERE job_id = %s", (job_id,))


async def wait_for(predicate: Callable[[], Awaitable[bool]], timeout: float = 30.0, what: str = "condition") -> None:
    try:
        async with asyncio.timeout(timeout):
            while not await predicate():
                await asyncio.sleep(0.05)
    except TimeoutError:
        raise AssertionError(f"timed out after {timeout} s waiting for {what}") from None
