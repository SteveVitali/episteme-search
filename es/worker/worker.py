"""The one worker process of spec Part 03 §3.8 and §3.8.1: one asyncio process, the slots as concurrency limits,
``LISTEN jobs`` with a poll fallback, and the resident loops (the scheduler, the claim loop, the reaper and, from
M4a.4, the delivery slots with their reaper, ``es.monitors.deliveries``; from M4c.3b, the worker half of the ops check,
``es.ops.ops_check``). Resident loops are not jobs, so a busy slot
never delays them (O1).

A second worker process running over the same queue stays correct (a deploy can overlap two): claims use SKIP LOCKED,
every effect is fenced, and the scheduler and reaper are single statements or SKIP LOCKED transactions.

A handler receives a ``JobContext`` and commits each step's effects through ``ctx.step()``, whose transaction starts
with the fence. Returning normally finishes the job (in the last step's transaction when that step called
``finish``); a ``PermanentJobError`` fails it; any other exception retries it with §3.8's backoff. A heartbeat renews
the lease every third of it and cancels the handler once the claim is no longer current (a lost lease or a cancel).
Logs name the job, kind, generation and error class, never an exception's message (I-1).
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import secrets
import socket
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import psycopg
from psycopg_pool import AsyncConnectionPool

from es.worker import queue, schedules
from es.worker.kinds import REGISTRY, SLOTS, Registry, Slot
from es.worker.queue import (
    DEFAULT_CONFIG,
    ClaimedJob,
    FencedStep,
    PermanentJobError,
    QueueConfig,
    StaleClaimError,
    error_code,
)

if TYPE_CHECKING:
    from es.monitors.deliveries import DeliveryRunner

__all__ = [
    "MIRROR_INTERVAL", "OPS_CHECK_INTERVAL", "DeliveriesFactory", "JobContext", "OpsCheckPass", "Worker",
    "default_worker_id",
]  # fmt: skip

# The deliveries slots (Part 07 §7.5, M4a.4): a resident loop built over the worker's pool once it is open.
type DeliveriesFactory = Callable[[AsyncConnectionPool[Any]], "DeliveryRunner"]
# The worker half of the ops check (Part 09 §9.11; M4c.3b): a resident loop every 60 s, so a busy slot never delays it.
type OpsCheckPass = Callable[[AsyncConnectionPool[Any]], Coroutine[Any, Any, None]]
OPS_CHECK_INTERVAL = timedelta(seconds=60)
# The safety records' upload retry (Part 03 §3.11.1, Q-93; M4c.5a): another resident loop of the same shape, so a
# suspension's record is uploaded well inside the ops check's 5 minutes.
MIRROR_INTERVAL = timedelta(seconds=60)

log = logging.getLogger("es.worker")


def default_worker_id() -> str:
    """``lease_owner``: host, process id and a random tag (two processes on one host never share it)."""
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"


@dataclass
class JobContext:
    """What a handler gets: its claim, and fenced steps over the worker's pool."""

    job: ClaimedJob
    pool: AsyncConnectionPool[Any]
    finished: bool = False
    lost: asyncio.Event = field(default_factory=asyncio.Event)

    @asynccontextmanager
    async def step(self, *, isolation: psycopg.IsolationLevel | None = None) -> AsyncIterator[FencedStep]:
        """One fenced transaction (``queue.fenced_step``, at ``isolation`` when given) on a pooled connection; raises
        ``StaleClaimError`` when the claim is no longer current, before any effect runs."""
        async with self.pool.connection() as conn:
            async with queue.fenced_step(conn, self.job, isolation=isolation) as fenced:
                yield fenced
            if fenced.finished:
                self.finished = True


class Worker:
    def __init__(
        self,
        dsn: str,
        registry: Registry = REGISTRY,
        config: QueueConfig = DEFAULT_CONFIG,
        *,
        worker_id: str | None = None,
        rng: random.Random | None = None,
        deliveries: DeliveriesFactory | None = None,
        ops_check: OpsCheckPass | None = None,
        mirror: OpsCheckPass | None = None,
    ) -> None:
        self.dsn = dsn
        self._deliveries = deliveries
        self._ops_check = ops_check
        self._mirror = mirror
        self.registry = registry
        self.config = config
        self.worker_id = worker_id or default_worker_id()
        self._rng = rng or random.Random()  # noqa: S311 -- retry jitter, not a secret
        # Each slot with kinds, and its kinds' leases (the claim statement's parallel arrays).
        self._slots: list[tuple[Slot, dict[str, timedelta]]] = [
            (slot, {k.name: k.lease or config.lease for k in kinds}) for slot, kinds in registry.by_slot().items()
        ]
        self._busy: dict[str, int] = {slot.name: 0 for slot, _ in self._slots}
        self._running: set[asyncio.Task[None]] = set()
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()
        self._schedules_ensured = False

    def stop(self) -> None:
        """Ask ``run`` to return; running jobs are cancelled and their leases lapse to the reaper."""
        self._stop.set()

    async def run(self) -> None:
        """Run the resident loops until ``stop``. A loop that dies of an unexpected error ends the process (its
        supervisor restarts it) rather than leaving the worker half-alive."""
        size = 3 + 2 * sum(slot.size for slot, _ in self._slots)  # claim, reaper, scheduler; a step + a beat per job
        if self._deliveries is not None:
            size += SLOTS["deliveries"].size + 1  # one connection per place at a time, and the deliveries reaper
        size += (self._ops_check is not None) + (self._mirror is not None)
        pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
            self.dsn, min_size=1, max_size=size, open=False, kwargs=self._connection_options(), name="es.worker"
        )
        try:
            await pool.open(wait=True, timeout=30)
            log.info("worker %s started: slots %s", self.worker_id, ", ".join(s.name for s, _ in self._slots) or "none")
            loops = [
                asyncio.create_task(self._listen_loop(), name="listen"),
                asyncio.create_task(self._every(self.config.reaper_interval, self._reap, pool), name="reaper"),
                asyncio.create_task(
                    self._every(self.config.scheduler_interval, self._schedule, pool), name="scheduler"
                ),
                asyncio.create_task(self._claim_loop(pool), name="claim"),
            ]
            if self._deliveries is not None:
                loops.append(asyncio.create_task(self._deliveries(pool).run(), name="deliveries"))
            if self._ops_check is not None:
                loops.append(
                    asyncio.create_task(self._every(OPS_CHECK_INTERVAL, self._ops_check, pool), name="ops-check")
                )
            if self._mirror is not None:
                loops.append(asyncio.create_task(self._every(MIRROR_INTERVAL, self._mirror, pool), name="mirror"))
            stopper = asyncio.create_task(self._stop.wait(), name="stop")
            done, _ = await asyncio.wait([stopper, *loops], return_when=asyncio.FIRST_COMPLETED)
            for task in [stopper, *loops, *self._running]:
                task.cancel()
            await asyncio.gather(stopper, *loops, *self._running, return_exceptions=True)
            for task in done - {stopper}:
                if not task.cancelled() and task.exception() is not None:
                    raise RuntimeError(f"worker loop {task.get_name()} died") from task.exception()
        finally:
            await pool.close()
            log.info("worker %s stopped", self.worker_id)

    def _connection_options(self) -> dict[str, Any]:
        """Autocommit, and a bound on a holder that vanished mid-step: the reaper skips a row an open step holds, so
        the server ends a session idle in a transaction for longer than the longest lease, and keepalives find a
        half-open client (ADR-004)."""
        longest = max([self.config.lease, *(lease for _, leases in self._slots for lease in leases.values())])
        return {
            "autocommit": True,
            "options": f"-c idle_in_transaction_session_timeout={int(longest.total_seconds() * 1000)}",
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 3,
        }

    # -- resident loops ------------------------------------------------------------------------------------------

    async def _listen_loop(self) -> None:
        """``LISTEN jobs``: an enqueue's NOTIFY wakes the claim loop. Reconnects after a lost connection; the claim
        loop's poll covers the gap."""
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(self.dsn, autocommit=True) as conn:
                    await conn.execute("LISTEN jobs")
                    self._wake.set()  # anything enqueued while not listening
                    async for _ in conn.notifies():
                        self._wake.set()
            except psycopg.Error as exc:
                log.warning("listen: %s; reconnecting", error_code(exc))
                await asyncio.sleep(self.config.poll_interval.total_seconds())

    async def _every(
        self,
        interval: timedelta,
        action: Callable[[AsyncConnectionPool[Any]], Coroutine[Any, Any, None]],
        pool: AsyncConnectionPool[Any],
    ) -> None:
        while True:
            try:
                await action(pool)
            except psycopg.Error as exc:
                log.warning("%s: %s", action.__name__.lstrip("_"), error_code(exc))
            await asyncio.sleep(interval.total_seconds())

    async def _reap(self, pool: AsyncConnectionPool[Any]) -> None:
        async with pool.connection() as conn:
            moved = await queue.reap(conn, self.config)
        if moved:
            log.info("reaper: %d job(s) with a lapsed lease requeued or dead", moved)
            self._wake.set()

    async def _schedule(self, pool: AsyncConnectionPool[Any]) -> None:
        async with pool.connection() as conn:
            if not self._schedules_ensured:
                for name in await schedules.ensure(conn, self.registry):
                    log.info("schedule %s created", name)
                self._schedules_ensured = True
            fired = await schedules.tick(conn, self.registry)
        for f in fired:
            log.info("schedule %s fired %s (%s)", f.schedule, f.natural_key, "queued" if f.job_id else "existed")

    async def _claim_loop(self, pool: AsyncConnectionPool[Any]) -> None:
        while True:
            self._wake.clear()
            try:
                claimed = await self._fill(pool)
            except psycopg.Error as exc:
                log.warning("claim: %s", error_code(exc))
                claimed = 0
            if claimed:
                continue  # more may be ready
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self.config.poll_interval.total_seconds())

    async def _fill(self, pool: AsyncConnectionPool[Any]) -> int:
        """Claim one job per free slot place; returns how many it claimed."""
        claimed = 0
        async with pool.connection() as conn:
            for slot, leases in self._slots:
                while self._busy[slot.name] < slot.size and not self._stop.is_set():
                    job = await queue.claim(conn, self.worker_id, leases)
                    if job is None:
                        break
                    self._start(slot, job, pool)
                    claimed += 1
        return claimed

    def _start(self, slot: Slot, job: ClaimedJob, pool: AsyncConnectionPool[Any]) -> None:
        self._busy[slot.name] += 1
        task = asyncio.create_task(self._run_job(job, pool), name=f"job-{job.job_id}")
        self._running.add(task)

        def done(t: asyncio.Task[None]) -> None:
            self._running.discard(t)
            self._busy[slot.name] -= 1
            self._wake.set()
            if not t.cancelled() and (exc := t.exception()) is not None:  # a bug outside the handler's error paths
                log.error(
                    "job %d: %s escaped the job runner; its lease lapses to the reaper", job.job_id, error_code(exc)
                )

        task.add_done_callback(done)

    # -- one job -------------------------------------------------------------------------------------------------

    async def _run_job(self, job: ClaimedJob, pool: AsyncConnectionPool[Any]) -> None:
        kind = self.registry.get(job.kind)
        if kind is None:  # claims name registered kinds only; if not, the lease lapses to the reaper
            log.error("job %d: claimed kind %s has no registry row", job.job_id, job.kind)
            return
        ctx = JobContext(job, pool)
        handler = asyncio.create_task(kind.handler(ctx), name=f"handler-{job.job_id}")
        beat = asyncio.create_task(self._heartbeat(ctx, handler, pool), name=f"heartbeat-{job.job_id}")
        where = f"job {job.job_id} {job.kind} generation {job.generation}"
        try:
            await handler
            if not ctx.finished:
                async with ctx.step() as step:
                    await step.finish()
            log.info("%s succeeded", where)
        except StaleClaimError:
            log.info("%s: claim no longer current; its effects rolled back", where)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if ctx.lost.is_set() and not (current is not None and current.cancelling()):
                log.info("%s: claim lost while running; handler stopped", where)
                return
            raise
        except PermanentJobError as exc:
            await self._settle(job, where, exc, pool, permanent=True)
        except Exception as exc:
            await self._settle(job, where, exc, pool, permanent=False)
        finally:
            beat.cancel()
            await asyncio.gather(beat, return_exceptions=True)

    async def _settle(
        self, job: ClaimedJob, where: str, exc: Exception, pool: AsyncConnectionPool[Any], *, permanent: bool
    ) -> None:
        """Record a handler's error: ``failed`` for a permanent one, else §3.8's retry (``queued`` or ``dead``)."""
        try:
            async with pool.connection() as conn:
                if permanent:
                    state = "failed" if await queue.fail(conn, job, exc) else None
                else:
                    jitter = self._rng.uniform(1 - self.config.retry_jitter, 1 + self.config.retry_jitter)
                    state = await queue.retry(conn, job, exc, jitter=jitter, config=self.config)
        except psycopg.Error as db_exc:
            log.warning("%s: %s; recording it failed (%s), the reaper will", where, error_code(exc), error_code(db_exc))
            return
        log.warning("%s: %s -> %s", where, error_code(exc), state or "claim no longer current, nothing written")

    async def _heartbeat(self, ctx: JobContext, handler: asyncio.Task[None], pool: AsyncConnectionPool[Any]) -> None:
        interval = ctx.job.lease.total_seconds() / 3
        while True:
            await asyncio.sleep(interval)
            try:
                async with pool.connection() as conn:
                    current = await queue.heartbeat(conn, ctx.job)
            except psycopg.Error as exc:
                log.warning("job %d heartbeat: %s", ctx.job.job_id, error_code(exc))
                continue
            if not current:
                if not await self._succeeded(ctx.job, pool):  # a beat queued behind the final step finds it done
                    ctx.lost.set()
                    handler.cancel()
                return

    async def _succeeded(self, job: ClaimedJob, pool: AsyncConnectionPool[Any]) -> bool:
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT 1 FROM jobs WHERE job_id = %s AND generation = %s AND state = 'succeeded'",
                (job.job_id, job.generation),
            )
            return await cur.fetchone() is not None
