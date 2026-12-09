"""The queue operations of spec Part 03 §3.8 against a migrated clone (REQ-C1-11, REQ-A3-17; M0.3 AC 1-5, 8)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from psycopg import pq

from es.worker import queue
from es.worker.queue import ClaimedJob, LockStage, StaleClaimError, backoff
from tests.db.jobs import age, connect, job_row
from tests.fakes.queue_kinds import CANARY, EFFECTS_DDL, CanaryError
from tests.support.database import Database

LEASES = {"test_effect": timedelta(minutes=5)}
DOC = UUID("01890a5d-ac96-774b-bcce-b302099a8057")


async def _setup(db: Database) -> psycopg.AsyncConnection[tuple[object, ...]]:
    conn = await connect(db.dsn)
    await conn.execute(EFFECTS_DDL)
    return conn


async def _effect(step: queue.FencedStep) -> None:
    step.take(LockStage.ROWS)
    await step.conn.execute(
        "INSERT INTO test_effects (job_id, generation, natural_key) VALUES (%s, %s, %s)",
        (step.job.job_id, step.job.generation, step.job.natural_key),
    )


async def _enter(conn: psycopg.AsyncConnection[tuple[object, ...]], job: ClaimedJob) -> None:
    async with queue.fenced_step(conn, job) as step:
        await _effect(step)


async def _effects(conn: psycopg.AsyncConnection[tuple[object, ...]]) -> list[tuple[object, ...]]:
    return await (await conn.execute("SELECT job_id, generation FROM test_effects ORDER BY 1, 2")).fetchall()


# AC 1 ----------------------------------------------------------------------------------------------------------


def test_duplicate_enqueue_is_a_no_op_and_notifies_only_on_insert(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn, await connect(db.dsn) as listener:
            await listener.execute("LISTEN jobs")
            first = await queue.enqueue(conn, "test_effect", "k1", priority=10, payload={"a": 1})
            again = await queue.enqueue(conn, "test_effect", "k1", priority=1, payload={"a": 2})
            assert first is not None and again is None
            rows = await (await conn.execute("SELECT priority, payload FROM jobs")).fetchall()
            assert rows == [(10, {"a": 1})]  # the second call changed nothing
            notes = [n async for n in listener.notifies(timeout=0.5)]
            assert [n.channel for n in notes] == ["jobs"]  # one NOTIFY: the insert's, none for the no-op

    asyncio.run(body())


def test_enqueue_joins_the_callers_transaction(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:

            async def callers_work() -> None:
                async with conn.transaction():
                    await queue.enqueue(conn, "test_effect", "k1")
                    raise RuntimeError("the caller's work failed")

            with pytest.raises(RuntimeError):
                await callers_work()
            assert (await (await conn.execute("SELECT count(*) FROM jobs")).fetchone()) == (0,)

    asyncio.run(body())


# AC 2 (the stale holder) -----------------------------------------------------------------------------------------


def test_a_lapsed_claim_is_reclaimed_at_the_next_generation_and_the_stale_fence_rolls_back(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn, await connect(db.dsn) as stale_conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            stale = await queue.claim(conn, "worker-a", LEASES)
            assert stale is not None and stale.generation == 1
            await age(conn, job_id, lease=True)
            assert await queue.reap(conn) == 1
            requeued = await job_row(conn, job_id)
            assert requeued["state"] == "queued" and requeued["backoff"] == timedelta(seconds=30)
            await age(conn, job_id, run_after=True)
            fresh = await queue.claim(conn, "worker-b", LEASES)
            assert fresh is not None and (fresh.job_id, fresh.generation) == (job_id, 2)
            # While the new claim runs, the stale holder's fence touches 0 rows (the generation moved on).
            with pytest.raises(StaleClaimError):
                await _enter(stale_conn, stale)
            async with queue.fenced_step(conn, fresh) as step:
                await _effect(step)
                await step.finish()

            with pytest.raises(StaleClaimError):
                async with queue.fenced_step(stale_conn, stale) as step:
                    await _effect(step)  # never runs: the fence came first and touched 0 rows
            assert stale_conn.info.transaction_status == pq.TransactionStatus.IDLE  # rolled back
            assert not await queue.heartbeat(stale_conn, stale)
            assert await queue.retry(stale_conn, stale, CanaryError()) is None
            assert not await queue.fail(stale_conn, stale, CanaryError())

            assert await _effects(conn) == [(job_id, 2)]
            row = await job_row(conn, job_id)
            assert (row["state"], row["generation"], row["attempts"], row["lease_owner"]) == (
                "succeeded",
                2,
                2,
                "worker-b",
            )
            assert row["finished_at"] is not None and row["last_error"] is None

    asyncio.run(body())


def test_an_effect_that_fails_rolls_back_with_the_step(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            await queue.enqueue(conn, "test_effect", "k1")
            job = await queue.claim(conn, "w", LEASES)
            assert job is not None

            async def failing_step() -> None:
                async with queue.fenced_step(conn, job) as step:
                    await _effect(step)
                    _ = 1 / 0

            with pytest.raises(ZeroDivisionError):
                await failing_step()
            assert await _effects(conn) == []
            assert (await job_row(conn, job.job_id))["state"] == "running"

    asyncio.run(body())


def test_the_fence_must_open_its_transaction(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            await queue.enqueue(conn, "test_effect", "k1")
            job = await queue.claim(conn, "w", LEASES)
            assert job is not None
            async with conn.transaction():
                await conn.execute("SELECT 1")
                with pytest.raises(queue.LockOrderError):
                    async with queue.fenced_step(conn, job):
                        pass

    asyncio.run(body())


def test_fence_and_heartbeat_renew_the_lease(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            job = await queue.claim(conn, "w", {"test_effect": timedelta(minutes=15)})
            assert job is not None and job.lease == timedelta(minutes=15)
            await conn.execute(
                "UPDATE jobs SET lease_expires_at = now() + interval '1 minute' WHERE job_id = %s", (job_id,)
            )
            assert await queue.heartbeat(conn, job)
            left = await (await conn.execute("SELECT lease_expires_at - updated_at FROM jobs")).fetchone()
            assert left == (timedelta(minutes=15),)

    asyncio.run(body())


# AC 3 ----------------------------------------------------------------------------------------------------------


def test_every_claim_ending_in_a_retryable_error_is_dead_after_eight_with_the_backoff(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            for attempt in range(1, 9):
                await age(conn, job_id, run_after=True)
                job = await queue.claim(conn, "w", LEASES)
                assert job is not None and (job.attempts, job.generation) == (attempt, attempt)
                state = await queue.retry(conn, job, CanaryError(CANARY))
                row = await job_row(conn, job_id)
                if attempt < 8:
                    assert state == row["state"] == "queued"
                    assert row["backoff"] == min(timedelta(seconds=30) * 2 ** (attempt - 1), timedelta(hours=1))
                    assert row["backoff"] == backoff(attempt)
                    assert row["finished_at"] is None and row["lease_expires"] is None
                else:
                    assert state == row["state"] == "dead"
                    assert row["finished_at"] is not None
            await age(conn, job_id, run_after=True)
            assert await queue.claim(conn, "w", LEASES) is None  # dead is never claimed again

    asyncio.run(body())


def test_lost_leases_count_toward_dead(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            for _ in range(8):
                await age(conn, job_id, run_after=True)
                assert await queue.claim(conn, "w", LEASES) is not None
                await age(conn, job_id, lease=True)
                assert await queue.reap(conn) == 1
            row = await job_row(conn, job_id)
            assert (row["state"], row["attempts"]) == ("dead", 8) and row["finished_at"] is not None

    asyncio.run(body())


def test_application_retries_take_the_jitter_within_twenty_percent(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            job = await queue.claim(conn, "w", LEASES)
            assert job is not None
            with pytest.raises(ValueError, match="outside"):
                await queue.retry(conn, job, CanaryError(), jitter=1.21)
            await queue.retry(conn, job, CanaryError(), jitter=1.2)
            assert (await job_row(conn, job_id))["backoff"] == timedelta(seconds=36)

    asyncio.run(body())


def test_the_jittered_backoff_never_exceeds_the_hour(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            job = await queue.claim(conn, "w", LEASES)
            assert job is not None
            await conn.execute("UPDATE jobs SET attempts = 9, max_attempts = 20")  # 30 s x 2^8 is past the cap
            assert await queue.retry(conn, job, CanaryError(), jitter=1.2) == "queued"
            assert (await job_row(conn, job_id))["backoff"] == timedelta(hours=1)

    asyncio.run(body())


def test_a_job_whose_payload_is_not_an_object_is_failed_at_claim(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await conn.execute(
                "INSERT INTO jobs (kind, natural_key, payload, priority) VALUES ('test_effect', 'bad', '[1]', 1)"
            )
            good = await queue.enqueue(conn, "test_effect", "good")
            job = await queue.claim(conn, "w", LEASES)
            assert job is not None and job.job_id == good  # the bad one was failed on the way
            (state, error) = await (
                await conn.execute("SELECT state::text, last_error FROM jobs WHERE natural_key = 'bad'")
            ).fetchone() or (None, None)
            assert (state, error) == ("failed", "es.worker.queue.InvalidPayloadError:payload_not_object")

    asyncio.run(body())


def test_a_permanent_error_fails_the_job_without_retry(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            job = await queue.claim(conn, "w", LEASES)
            assert job is not None
            assert await queue.fail(conn, job, CanaryError(CANARY))
            row = await job_row(conn, job_id)
            assert row["state"] == "failed" and row["finished_at"] is not None
            await age(conn, job_id, run_after=True)
            assert await queue.claim(conn, "w", LEASES) is None

    asyncio.run(body())


# AC 4 ----------------------------------------------------------------------------------------------------------


def test_an_embed_key_is_not_refused_after_older_rows_were_purged(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            assert await queue.next_embed_key(conn, DOC) == f"embed:{DOC}:0"
            for suffix, state in ((0, "succeeded"), (1, "dead"), (2, "cancelled")):
                await conn.execute(
                    "INSERT INTO jobs (kind, natural_key, state, finished_at) VALUES ('embed', %s, %s, now())",
                    (f"embed:{DOC}:{suffix}", state),
                )
            # Another document's key and a non-numeric suffix never count.
            await conn.execute(
                "INSERT INTO jobs (kind, natural_key, state) VALUES ('embed', %s, 'failed'), ('embed', %s, 'failed')",
                (f"embed:{UUID(int=DOC.int + 1)}:9", f"embed:{DOC}:x"),
            )
            # The purge deletes the older finished rows: a count would now give 1 and repeat a taken key.
            await conn.execute("DELETE FROM jobs WHERE natural_key IN (%s, %s)", (f"embed:{DOC}:0", f"embed:{DOC}:1"))
            placed = await queue.enqueue_embed(conn, [str(DOC)], priority=10)
            key, job_id = placed.natural_key, placed.job_id
            assert key == f"embed:{DOC}:3" and job_id is not None
            # A queued job holds that key. ADR-031 (superseding ADR-004 decision 7 in part): the second enqueue is no
            # silent no-op; the document heads that queued job, which this transaction locks and relies on.
            async with conn.transaction():
                again = await queue.enqueue_embed(conn, [DOC])
                assert again == queue.EmbedEnqueue(None, None, (str(DOC),), (queue.HeldBy(str(DOC), key, job_id),))
            assert await (await conn.execute("SELECT count(*) FROM jobs WHERE kind = 'embed' AND state = 'queued'")
                          ).fetchone() == (1,)  # fmt: skip
            # Once it is terminal, the next key moves on.
            await conn.execute("UPDATE jobs SET state = 'succeeded' WHERE job_id = %s", (job_id,))
            assert await queue.next_embed_key(conn, DOC) == f"embed:{DOC}:4"

    asyncio.run(body())


# AC 5 ----------------------------------------------------------------------------------------------------------


def test_a_job_cancelled_while_running_commits_no_further_effect(db: Database) -> None:
    async def body() -> None:
        async with await _setup(db) as conn, await connect(db.dsn) as operator:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None
            job = await queue.claim(conn, "w", LEASES)
            assert job is not None
            async with queue.fenced_step(conn, job) as step:  # a first step commits before the cancel
                await _effect(step)
            assert await queue.cancel(operator, job_id)
            with pytest.raises(StaleClaimError):
                async with queue.fenced_step(conn, job) as step:
                    await _effect(step)
            assert not await queue.heartbeat(conn, job)
            assert await queue.retry(conn, job, CanaryError()) is None
            assert await _effects(conn) == [(job_id, 1)]
            row = await job_row(conn, job_id)
            assert row["state"] == "cancelled" and row["finished_at"] is not None
            await age(conn, job_id, lease=True)
            assert await queue.reap(conn) == 0  # the reaper never revives a cancelled job
            assert not await queue.cancel(operator, job_id)  # already terminal

    asyncio.run(body())


def test_a_queued_job_cancelled_never_runs(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            job_id = await queue.enqueue(conn, "test_effect", "k1")
            assert job_id is not None and await queue.cancel(conn, job_id)
            assert await queue.claim(conn, "w", LEASES) is None
            assert not await queue.cancel(conn, job_id + 1000)

    asyncio.run(body())


# Claim order and slots -------------------------------------------------------------------------------------------


def test_claim_takes_priority_then_run_after_within_the_slot_kinds(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await queue.enqueue(conn, "test_effect", "late", priority=100)
            await queue.enqueue(conn, "other_kind", "other", priority=1)
            await queue.enqueue(conn, "test_effect", "urgent", priority=10)
            await queue.enqueue(conn, "test_effect", "future", priority=1, run_after=_future())
            order: list[str] = []
            while (job := await queue.claim(conn, "w", LEASES)) is not None:
                order.append(job.natural_key)
            assert order == ["urgent", "late"]  # not the other slot's kind, not the job delayed by run_after

    asyncio.run(body())


def test_two_claimers_never_take_the_same_job(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            for n in range(20):
                await queue.enqueue(conn, "test_effect", f"k{n}")
        conns = [await connect(db.dsn) for _ in range(4)]
        try:

            async def drain(c: psycopg.AsyncConnection[tuple[object, ...]], name: str) -> list[ClaimedJob]:
                got = []
                while (job := await queue.claim(c, name, LEASES)) is not None:
                    got.append(job)
                return got

            results = await asyncio.gather(*(drain(c, f"w{i}") for i, c in enumerate(conns)))
        finally:
            for c in conns:
                await c.close()
        ids = [job.job_id for got in results for job in got]
        assert len(ids) == len(set(ids)) == 20

    asyncio.run(body())


def _future() -> object:
    from datetime import UTC, datetime

    return datetime(2999, 1, 1, tzinfo=UTC)  # future-ok: synthetic: a run_after no test reaches
