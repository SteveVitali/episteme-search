"""The worker process of spec Part 03 §3.8 and §3.8.1 over a migrated clone (REQ-C1-11, REQ-A3-17; M0.3 AC 2, 5, 7,
8): real worker processes killed mid-job and run two at once, and the in-process worker's error, cancel and wake-up
paths. The test kinds are ``tests/fakes/queue_kinds.py``. The workers run as ``es_worker``, the role the service
connects as from M1.2a (migration 0002); setup and checks stay on the owner's connection."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import timedelta
from functools import partial
from pathlib import Path

import pytest

from es.worker import queue
from es.worker.worker import Worker
from tests.db.jobs import age, connect, job_row, wait_for
from tests.fakes.queue_kinds import CANARY, EFFECTS_DDL, FAST, registry
from tests.support.database import Database

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def worker_process(dsn: str, log: Path, lease_seconds: float = 60) -> Iterator[subprocess.Popen[bytes]]:
    """A real worker process (``python -m tests.fakes.queue_kinds``) over the test registry, logging to ``log``."""
    with log.open("wb") as sink:
        proc = subprocess.Popen(
            [sys.executable, "-m", "tests.fakes.queue_kinds", dsn, str(lease_seconds)],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=sink,
        )
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


async def started(*logs: Path) -> None:
    async def all_started() -> bool:
        return all(" started: " in log.read_text() for log in logs)

    await wait_for(all_started, what="the worker processes to start")


@asynccontextmanager
async def running(worker: Worker) -> AsyncIterator[asyncio.Task[None]]:
    task = asyncio.create_task(worker.run())
    try:
        yield task
    finally:
        worker.stop()
        await asyncio.wait_for(task, 10)


async def _effects(dsn: str) -> list[tuple[object, ...]]:
    async with await connect(dsn) as conn:
        return await (await conn.execute("SELECT job_id, generation FROM test_effects ORDER BY 1, 2")).fetchall()


async def _state(dsn: str, job_id: int) -> str:
    async with await connect(dsn) as conn:
        return str((await job_row(conn, job_id))["state"])


# AC 2 ----------------------------------------------------------------------------------------------------------


def test_a_worker_killed_mid_job_has_the_job_reclaimed_and_committed_once(db: Database, tmp_path: Path) -> None:
    async def setup() -> int:
        async with await connect(db.dsn) as conn:
            await conn.execute(EFFECTS_DDL)
            job_id = await queue.enqueue(conn, "test_effect", "k1", payload={"hang": 600, "hang_generations": [1]})
            assert job_id is not None
            return job_id

    async def reached_effect() -> bool:
        async with await connect(db.dsn) as conn:
            return (await (await conn.execute("SELECT is_called FROM test_progress")).fetchone()) == (True,)

    job_id = asyncio.run(setup())
    with worker_process(db.dsn_as("es_worker"), tmp_path / "worker.log") as proc:
        asyncio.run(wait_for(reached_effect, what="the handler to reach its uncommitted effect"))
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=10)

    async def resume() -> None:
        async with await connect(db.dsn) as conn:
            killed = await job_row(conn, job_id)
            assert (killed["state"], killed["generation"]) == ("running", 1)
            assert await _effects(db.dsn) == []  # the killed holder's open transaction never committed
            await age(conn, job_id, lease=True)  # its lease lapses
            assert await queue.reap(conn) == 1
            await age(conn, job_id, run_after=True)  # past the reaper's backoff
        async with running(Worker(db.dsn_as("es_worker"), registry(), FAST)):
            await wait_for(lambda: _is(db.dsn, job_id, "succeeded"), what="the reclaimed job to succeed")
        async with await connect(db.dsn) as conn:
            row = await job_row(conn, job_id)
            assert (row["state"], row["generation"], row["attempts"]) == ("succeeded", 2, 2)
        assert await _effects(db.dsn) == [(job_id, 2)]  # committed once, by the new claim

    asyncio.run(resume())


async def _is(dsn: str, job_id: int, state: str) -> bool:
    return await _state(dsn, job_id) == state


# AC 7 ----------------------------------------------------------------------------------------------------------


def test_two_worker_processes_over_one_queue_commit_every_effect_once(db: Database, tmp_path: Path) -> None:
    """Both processes claim; one job's lease is made to lapse while its first holder waits between steps, so the
    other generation commits it and the first holder's next fence fails."""
    count = 40
    logs = (tmp_path / "first.log", tmp_path / "second.log")

    async def run() -> tuple[int, list[int]]:
        async with await connect(db.dsn) as conn:
            await conn.execute(EFFECTS_DDL)
            await started(*logs)  # both are listening before any work exists
            steal = await queue.enqueue(conn, "test_steps", "steal", payload={"hang": 3, "hang_generations": [1]})
            assert steal is not None
            ids = []
            for n in range(count):
                job_id = await queue.enqueue(
                    conn, "test_effect", f"k{n}", payload={"hang": 0.05, "hang_generations": [1]}
                )
                assert job_id is not None
                ids.append(job_id)

            async def first_step_of(generation: int) -> bool:
                cur = await conn.execute(
                    "SELECT 1 FROM test_effects WHERE natural_key = 'steal#1' AND generation = %s", (generation,)
                )
                return await cur.fetchone() is not None

            await wait_for(lambda: first_step_of(1), what="the first holder's first step")
            await age(conn, steal, lease=True)  # its holder waits between steps; its lease lapses
            await wait_for(lambda: _is(db.dsn, steal, "queued"), what="a reaper to requeue it")
            await age(conn, steal, run_after=True)

            async def all_succeeded() -> bool:
                row = await (await conn.execute("SELECT count(*) FROM jobs WHERE state = 'succeeded'")).fetchone()
                return row == (count + 1,)

            await wait_for(all_succeeded, timeout=60, what="every job to succeed")
            await asyncio.sleep(3.5)  # the first holder wakes and tries its second step
            return steal, ids

    role = db.dsn_as("es_worker")
    with worker_process(role, logs[0], 600) as first, worker_process(role, logs[1], 600) as second:
        steal, ids = asyncio.run(run())
        for proc in (first, second):
            proc.send_signal(signal.SIGTERM)
        assert [first.wait(timeout=15), second.wait(timeout=15)] == [0, 0]  # a clean stop on SIGTERM

    async def check() -> None:
        async with await connect(db.dsn) as conn:
            effects = await (
                await conn.execute("SELECT job_id, generation, natural_key FROM test_effects ORDER BY 2, 3")
            ).fetchall()
            owners = await (
                await conn.execute(
                    "SELECT DISTINCT split_part(lease_owner, ':', 2) FROM jobs WHERE kind = 'test_effect'"
                )
            ).fetchall()
            row = await job_row(conn, steal)
        assert sorted(int(str(j)) for j, g, _ in effects if j != steal) == sorted(ids)  # each exactly once
        assert {g for j, g, _ in effects if j != steal} == {1}
        assert [(g, k) for j, g, k in effects if j == steal] == [(1, "steal#1"), (2, "steal#1"), (2, "steal#2")]
        assert (row["state"], row["generation"]) == ("succeeded", 2)
        assert len(owners) == 2  # both processes claimed
        assert any("claim no longer current" in log.read_text() for log in logs)  # the stale fence, logged

    asyncio.run(check())


# AC 5 ----------------------------------------------------------------------------------------------------------


# Two ways a cancel reaches a running handler: its heartbeat finds the claim gone and stops it (short lease), or the
# heartbeat is not due yet and the next step's fence fails (long lease, short wait between the steps).
@pytest.mark.parametrize(
    ("lease", "hang", "log_line"),
    [(0.9, 600, "claim lost while running; handler stopped"), (60, 3.0, "claim no longer current")],
    ids=["heartbeat", "next-fence"],
)
def test_a_running_job_cancelled_between_steps_commits_no_further_effect(
    db: Database, caplog: pytest.LogCaptureFixture, lease: float, hang: float, log_line: str
) -> None:
    caplog.set_level(logging.INFO, logger="es.worker")

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(EFFECTS_DDL)
            job_id = await queue.enqueue(conn, "test_steps", "k1", payload={"hang": hang, "hang_generations": [1]})
            assert job_id is not None

            async def first_step_committed() -> bool:
                return len(await _effects(db.dsn)) == 1

            async def stopped() -> bool:
                return any(log_line in r.getMessage() for r in caplog.records)

            worker = Worker(db.dsn_as("es_worker"), registry(), replace(FAST, lease=timedelta(seconds=lease)))
            async with running(worker) as task:
                await wait_for(first_step_committed, what="the first step's commit")
                assert await queue.cancel(conn, job_id)
                await wait_for(stopped, timeout=10, what=log_line)
                assert not task.done()
            row = await job_row(conn, job_id)
            assert (row["state"], row["generation"]) == ("cancelled", 1)
            assert await _effects(db.dsn) == [(job_id, 1)]  # the first step only

    asyncio.run(body())


def test_a_cancel_waits_for_an_open_step_and_the_next_fence_fails(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn, await connect(db.dsn) as holder:
            await conn.execute(EFFECTS_DDL)
            job_id = await queue.enqueue(conn, "test_steps", "k1")
            assert job_id is not None
            job = await queue.claim(conn, "w", {"test_steps": timedelta(minutes=5)})
            assert job is not None
            release, fenced = asyncio.Event(), asyncio.Event()

            async def open_step() -> None:
                async with queue.fenced_step(holder, job) as step:
                    fenced.set()
                    await step.conn.execute("INSERT INTO test_effects VALUES (%s, 1, 'in-step')", (job_id,))
                    await release.wait()

            stepping = asyncio.create_task(open_step())
            await asyncio.wait_for(fenced.wait(), 10)
            cancelling = asyncio.create_task(queue.cancel(conn, job_id))
            await asyncio.sleep(0.3)
            assert not cancelling.done()  # the open step holds the row
            release.set()
            await stepping  # the step that was open when the cancel came commits
            assert await cancelling
            with pytest.raises(queue.StaleClaimError):
                await _enter(holder, job)
            assert await _effects(db.dsn) == [(job_id, 1)]

    asyncio.run(body())


async def _enter(conn: queue.AsyncConn, job: queue.ClaimedJob) -> None:
    async with queue.fenced_step(conn, job):
        pass


def test_the_reaper_skips_a_lapsed_row_held_by_an_open_step(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn, await connect(db.dsn) as holder:
            held = await queue.enqueue(conn, "test_steps", "held")
            other = await queue.enqueue(conn, "test_steps", "other")
            assert held is not None and other is not None
            leases = {"test_steps": timedelta(minutes=5)}
            first = await queue.claim(conn, "w", leases)
            assert first is not None and first.job_id == held
            assert await queue.claim(conn, "w", leases) is not None
            await age(conn, held, lease=True)  # both leases lapse before the reaper runs ...
            await age(conn, other, lease=True)
            async with queue.fenced_step(
                holder, first
            ):  # ... and the held job's holder opens a step (its fence passes)
                assert await asyncio.wait_for(queue.reap(conn), 5) == 1  # the other job; no wait on the held row
            assert (await job_row(conn, held))["state"] == "running"
            assert (await job_row(conn, other))["state"] == "queued"

    asyncio.run(body())


def test_a_heartbeat_after_the_finishing_step_does_not_stop_the_handler(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(EFFECTS_DDL)
            job_id = await queue.enqueue(conn, "test_after_finish", "k1", payload={"after": 1.0})
            assert job_id is not None

            async def reached_the_end() -> bool:
                return (await (await conn.execute("SELECT is_called FROM test_progress")).fetchone()) == (True,)

            # Heartbeats every 0.1 s land while the handler works on after its job succeeded.
            async with running(Worker(db.dsn_as("es_worker"), registry(), replace(FAST, lease=timedelta(seconds=0.3)))):
                await wait_for(reached_the_end, timeout=10, what="the handler to finish its work")
            assert (await job_row(conn, job_id))["state"] == "succeeded"

    asyncio.run(body())


def test_a_step_left_idle_past_the_longest_lease_is_ended_by_the_server(db: Database) -> None:
    """A holder that vanishes mid-step cannot keep its job forever (the reaper skips locked rows): the server ends a
    session idle in a transaction for longer than the longest lease, and the job is retried."""

    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(EFFECTS_DDL)
            job_id = await queue.enqueue(conn, "test_effect", "k1", payload={"hang": 3, "hang_generations": [1]})
            assert job_id is not None
            async with running(Worker(db.dsn_as("es_worker"), registry(), replace(FAST, lease=timedelta(seconds=1)))):
                await wait_for(partial(_settled, db.dsn, job_id, "queued"), timeout=15, what="the idle step's retry")
            row = await job_row(conn, job_id)
            assert row["generation"] == 1 and str(row["last_error"]).startswith("psycopg.")
            assert await _effects(db.dsn) == []  # the ended step's effect never committed

    asyncio.run(body())


# AC 8, and the retry and fail paths through the worker -----------------------------------------------------------


def test_errors_reach_last_error_and_logs_as_class_and_code_only(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    async def body() -> dict[str, dict[str, object]]:
        async with await connect(db.dsn) as conn:
            ids = {}
            for kind in ("test_retryable", "test_permanent", "test_db_error"):
                job_id = await queue.enqueue(conn, kind, f"{kind}:{CANARY}")
                assert job_id is not None
                ids[kind] = job_id
            async with running(Worker(db.dsn_as("es_worker"), registry(), FAST)):
                for kind, job_id in ids.items():
                    settled = "failed" if kind == "test_permanent" else "queued"
                    await wait_for(partial(_settled, db.dsn, job_id, settled), what=f"{kind} to settle")
            return {kind: await job_row(conn, job_id) for kind, job_id in ids.items()}

    rows = asyncio.run(body())
    assert rows["test_retryable"]["last_error"] == "tests.fakes.queue_kinds.CanaryError:fixture_retry"
    assert rows["test_permanent"]["last_error"] == "tests.fakes.queue_kinds.ChangedObjectError:object_changed"
    assert rows["test_db_error"]["last_error"] == "psycopg.errors.UniqueViolation:23505"
    assert rows["test_permanent"]["state"] == "failed"
    backoff = rows["test_retryable"]["backoff"]
    assert isinstance(backoff, timedelta)
    assert timedelta(seconds=24) <= backoff <= timedelta(seconds=36)  # 30 s ± 20% jitter
    for row in rows.values():
        assert CANARY not in str(row["last_error"])
    worker_lines = [r.getMessage() for r in caplog.records if r.name.startswith("es.worker")]
    assert any("CanaryError" in line for line in worker_lines)
    assert not [line for line in worker_lines if CANARY in line]
    assert all(r.exc_info is None for r in caplog.records if r.name.startswith("es.worker"))


async def _settled(dsn: str, job_id: int, state: str) -> bool:
    async with await connect(dsn) as conn:
        row = await job_row(conn, job_id)
    return row["state"] == state and row["last_error"] is not None


def test_an_enqueue_wakes_the_worker_without_waiting_for_the_poll(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(EFFECTS_DDL)
            slow_poll = replace(FAST, poll_interval=timedelta(minutes=10))
            async with running(Worker(db.dsn_as("es_worker"), registry(), slow_poll)):
                await asyncio.sleep(0.5)  # the worker is listening and idle
                job_id = await queue.enqueue(conn, "test_effect", "k1")
                assert job_id is not None
                await wait_for(lambda: _is(db.dsn, job_id, "succeeded"), timeout=5, what="NOTIFY to wake the worker")

    asyncio.run(body())


def test_the_worker_reaps_lapsed_leases_and_fires_schedules(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(EFFECTS_DDL)
            lapsed = await queue.enqueue(conn, "test_effect", "lapsed")
            assert lapsed is not None
            assert await queue.claim(conn, "gone", {"test_effect": timedelta(minutes=5)}) is not None
            await age(conn, lapsed, lease=True)
            await conn.execute(
                "INSERT INTO schedules (name, kind, every, next_run_at) VALUES"
                " ('tick', 'test_effect', interval '1 hour', now() - interval '1 minute')"
            )
            async with running(Worker(db.dsn_as("es_worker"), registry(), FAST)):
                await wait_for(lambda: _is(db.dsn, lapsed, "queued"), what="the reaper")

                async def scheduled_job_succeeded() -> bool:
                    cur = await conn.execute(
                        "SELECT state::text FROM jobs WHERE starts_with(natural_key, 'tick:') AND kind = 'test_effect'"
                    )
                    return await cur.fetchall() == [("succeeded",)]

                await wait_for(scheduled_job_succeeded, what="the scheduled job, fired once, to succeed")

    asyncio.run(body())


# The entry ------------------------------------------------------------------------------------------------------


def test_python_m_es_worker_runs_and_stops_cleanly_on_sigterm(db: Database) -> None:
    env = {**os.environ, "ES_DATABASE_URL": db.dsn_as("es_worker")}
    proc = subprocess.Popen(
        [sys.executable, "-m", "es.worker"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    try:
        assert proc.stderr is not None
        started = proc.stderr.readline().decode()
        assert "es.worker" in started and "started" in started
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=15) == 0
        assert "stopped" in proc.stderr.read().decode()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        if proc.stderr is not None:
            proc.stderr.close()


def test_python_m_es_worker_refuses_without_a_database_url() -> None:
    env = {k: v for k, v in os.environ.items() if k != "ES_DATABASE_URL"}
    done = subprocess.run(
        [sys.executable, "-m", "es.worker"], cwd=ROOT, env=env, capture_output=True, timeout=30, check=False
    )
    assert done.returncode == 2 and b"ES_DATABASE_URL is not set" in done.stderr
