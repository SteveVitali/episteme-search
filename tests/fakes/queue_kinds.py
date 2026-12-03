"""Test-only job kinds that exercise fenced effects (M0.3), and a worker process that runs them.

``python -m tests.fakes.queue_kinds <dsn> [lease seconds]`` runs a real worker process over the test registry until
SIGTERM, so the database tests can kill one mid-job or run two at once.

The effects land in ``test_effects`` (``EFFECTS_DDL``, created in the test's clone): one row per committed effect, with
the claim's generation. ``test_progress`` is a sequence, which is not transactional, so a test can see that a handler
reached its effect before the effect commits.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from dataclasses import replace
from datetime import timedelta
from typing import ClassVar

from es.worker.kinds import JobKind, Registry, Slot
from es.worker.queue import LockStage, PermanentJobError, QueueConfig, RetryableJobError
from es.worker.worker import JobContext, Worker

__all__ = [
    "CANARY",
    "EFFECTS_DDL",
    "FAST",
    "CanaryError",
    "ChangedObjectError",
    "registry",
]

EFFECTS_DDL = """
CREATE TABLE test_effects (job_id bigint NOT NULL, generation integer NOT NULL, natural_key text NOT NULL);
CREATE SEQUENCE test_progress;
"""

# An invented word that must never reach last_error or a log line (Appendix D "canary").
CANARY = "qelvorintast"

# Loop timings for tests: quick wake-ups, a short reaper period. Leases are set per test.
FAST = QueueConfig(
    poll_interval=timedelta(milliseconds=200),
    reaper_interval=timedelta(milliseconds=300),
    scheduler_interval=timedelta(milliseconds=300),
)


class CanaryError(RetryableJobError):
    code: ClassVar[str | None] = "fixture_retry"


class ChangedObjectError(PermanentJobError):
    code: ClassVar[str | None] = "object_changed"


async def record_effect(ctx: JobContext) -> None:
    """One fenced step: insert the effect row, tick ``test_progress``, optionally wait (payload ``hang`` seconds on
    the generations listed in ``hang_generations``), then finish in the same transaction."""
    job = ctx.job
    async with ctx.step() as step:
        step.take(LockStage.ROWS)
        await step.conn.execute(
            "INSERT INTO test_effects (job_id, generation, natural_key) VALUES (%s, %s, %s)",
            (job.job_id, job.generation, job.natural_key),
        )
        await step.conn.execute("SELECT nextval('test_progress')")
        if job.generation in job.payload.get("hang_generations", []):
            await asyncio.sleep(float(job.payload.get("hang", 0)))
        await step.finish()


async def two_steps(ctx: JobContext) -> None:
    """Two fenced steps with a wait between them (payload ``hang`` seconds, on ``hang_generations``), outside any
    transaction: where an operator's cancel lands."""
    job = ctx.job
    for step_number in (1, 2):
        async with ctx.step() as step:
            await step.conn.execute(
                "INSERT INTO test_effects (job_id, generation, natural_key) VALUES (%s, %s, %s)",
                (job.job_id, job.generation, f"{job.natural_key}#{step_number}"),
            )
            await step.conn.execute("SELECT nextval('test_progress')")
            if step_number == 2:
                await step.finish()
        if step_number == 1 and job.generation in job.payload.get("hang_generations", []):
            await asyncio.sleep(float(job.payload.get("hang", 0)))


async def work_after_finish(ctx: JobContext) -> None:
    """Finish in a step, then keep working outside any transaction (payload ``after`` seconds) and record that it
    got to the end: a heartbeat that finds the job succeeded must not stop it."""
    async with ctx.step() as step:
        await step.finish()
    await asyncio.sleep(float(ctx.job.payload.get("after", 0)))
    async with ctx.pool.connection() as conn:
        await conn.execute("SELECT nextval('test_progress')")


async def raise_retryable(ctx: JobContext) -> None:
    raise CanaryError(f"upstream refused the article {CANARY}")


async def raise_permanent(ctx: JobContext) -> None:
    raise ChangedObjectError(f"object changed under {CANARY}")


async def raise_db_error(ctx: JobContext) -> None:
    """A database error whose detail would echo the canary value (a unique violation)."""
    async with ctx.step() as step:
        await step.conn.execute("CREATE TEMP TABLE once (v text UNIQUE)")
        await step.conn.execute("INSERT INTO once VALUES (%s), (%s)", (CANARY, CANARY))


def registry() -> Registry:
    reg = Registry({"test": Slot("test", 3), "other": Slot("other", 1)})
    reg.add(JobKind("test_effect", "test", record_effect))
    reg.add(JobKind("test_steps", "test", two_steps))
    reg.add(JobKind("test_after_finish", "test", work_after_finish))
    reg.add(JobKind("test_retryable", "other", raise_retryable))
    reg.add(JobKind("test_permanent", "other", raise_permanent))
    reg.add(JobKind("test_db_error", "other", raise_db_error))
    return reg


async def _serve(dsn: str, lease: timedelta) -> None:
    worker = Worker(dsn, registry(), replace(FAST, lease=lease))
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, worker.stop)
    await worker.run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s %(message)s")
    asyncio.run(_serve(sys.argv[1], timedelta(seconds=float(sys.argv[2]) if len(sys.argv) > 2 else 60)))
