"""The job queue of spec Part 03 §3.8 (REQ-C1-11, REQ-A3-17): one ``jobs`` table, no broker.

A job is found by its natural key, claimed with a lease, and commits its effects only while its claim is current:

- ``enqueue`` inserts ``(kind, natural_key)`` or does nothing when the key exists; an insert also runs
  ``NOTIFY jobs`` in the enqueuing transaction, so the worker wakes when it commits.
- ``claim`` takes the next ready job of a slot's kinds with ``FOR UPDATE SKIP LOCKED``, at ``generation + 1``.
- ``fenced_step`` opens a transaction whose first statement is the fence; it raises ``StaleClaimError`` (and rolls
  back) when the fence touches 0 rows: the lease lapsed and another claim took the job, or an operator cancelled it.
  §3.4's one lock order follows it: the fence, the rights lock (M0.4), the ingest clock, then document rows; the step
  checks the order of what it is told it takes (``FencedStep.take``).
- ``heartbeat`` is the fence statement in its own transaction, run every third of the lease.
- ``FencedStep.finish`` sets ``succeeded`` in the transaction of the last effects; ``retry`` runs the reaper's SET list
  under the fence's predicate (``queued`` with a backoff, or ``dead`` at ``max_attempts``); ``fail`` is permanent.
- ``cancel`` is the operator's operation (``es-admin job cancel``, M0.8, calls it); it takes effect at a step
  boundary: an open step holds the job's row, so the cancel waits for it, and the holder's next fence fails.
- ``reap`` is the reaper; it skips a row an open step holds.

Every time is the transaction clock's ``now()`` (§11.3 "Database time"; I-12). ``last_error`` holds an error class and
code read from the exception's *class*, never its message, so no article or query text reaches it (I-1).
"""

from __future__ import annotations

import enum
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any, ClassVar
from uuid import UUID

import psycopg
from psycopg import pq
from psycopg.types.json import Jsonb

__all__ = [
    "DEFAULT_CONFIG",
    "TERMINAL_STATES",
    "AsyncConn",
    "ClaimedJob",
    "EmbedEnqueue",
    "EmbedKeyBusyError",
    "FencedStep",
    "HeldBy",
    "InvalidPayloadError",
    "LockOrderError",
    "LockStage",
    "PermanentJobError",
    "QueueConfig",
    "RetryableJobError",
    "StaleClaimError",
    "backoff",
    "cancel",
    "claim",
    "enqueue",
    "enqueue_embed",
    "error_code",
    "fail",
    "fenced_step",
    "heartbeat",
    "next_embed_key",
    "reap",
    "retry",
]

type AsyncConn = psycopg.AsyncConnection[Any]

# §3.8: the states a job never leaves on its own (a finished row is kept 7 days, then purged).
TERMINAL_STATES: tuple[str, ...] = ("succeeded", "failed", "dead", "cancelled")


@dataclass(frozen=True)
class QueueConfig:
    """§3.8's constants (all "assumed" there, so they are configuration). ``max_attempts`` (8) and the default
    priority (100) are column defaults of migration 0001; a kind's own lease is in its registry row."""

    lease: timedelta = timedelta(minutes=5)
    backoff_base: timedelta = timedelta(seconds=30)
    backoff_cap: timedelta = timedelta(hours=1)
    retry_jitter: float = 0.2  # ±20% on application retries; the reaper's backoff has none
    poll_interval: timedelta = timedelta(seconds=5)  # the fallback when no NOTIFY arrives
    reaper_interval: timedelta = timedelta(seconds=15)
    scheduler_interval: timedelta = timedelta(seconds=5)

    def __post_init__(self) -> None:
        if self.lease <= timedelta(0) or self.backoff_base <= timedelta(0) or self.backoff_cap < self.backoff_base:
            raise ValueError("lease and backoff must be positive, and the cap at least the base")
        if not 0 <= self.retry_jitter < 1:
            raise ValueError("retry_jitter is a fraction in [0, 1)")
        if min(self.poll_interval, self.reaper_interval, self.scheduler_interval) <= timedelta(0):
            raise ValueError("loop intervals must be positive")


DEFAULT_CONFIG = QueueConfig()


def backoff(attempts: int, config: QueueConfig = DEFAULT_CONFIG) -> timedelta:
    """§3.8's backoff before the next claim after claim number ``attempts``: base * 2^(attempts - 1), at most the
    cap (the reaper's expression, for reading and tests; the statements compute it in the database)."""
    return min(config.backoff_base * (1 << max(attempts - 1, 0)), config.backoff_cap)


# ----------------------------------------------------------------------------------------------------------------
# Errors and last_error


class StaleClaimError(Exception):
    """The fence touched 0 rows: this claim is no longer current (lease lost and reclaimed, or cancelled)."""


class LockOrderError(RuntimeError):
    """A step took a lock out of §3.4's order (fence, rights lock, ingest clock, document rows)."""


class RetryableJobError(Exception):
    """A failure worth another claim. Subclasses set the class attribute ``code``; instance data never reaches
    ``last_error``. Any exception that is not a ``PermanentJobError`` is treated as retryable."""

    code: ClassVar[str | None] = None


class PermanentJobError(Exception):
    """A failure no retry can fix (for example a changed WARC object): the job ends ``failed`` (§3.8)."""

    code: ClassVar[str | None] = None


class InvalidPayloadError(PermanentJobError):
    """A job whose ``payload`` is not a JSON object; ``claim`` fails it rather than hand it to a handler."""

    code: ClassVar[str | None] = "payload_not_object"


_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def error_code(exc: BaseException) -> str:
    """``<module>.<class>`` and, when the class declares one, ``:<code>`` (an application ``code`` or psycopg's
    ``sqlstate``). Both are read from the exception's class, so its message and arguments, which may carry article
    or query text, are never recorded (I-1; REQ-C1-11's ``last_error``)."""
    cls = type(exc)
    name = f"{cls.__module__}.{cls.__qualname__}"
    for attribute in ("code", "sqlstate"):
        value = getattr(cls, attribute, None)
        if isinstance(value, str) and _CODE.fullmatch(value):
            return f"{name}:{value}"
    return name


# ----------------------------------------------------------------------------------------------------------------
# Enqueue


@dataclass(frozen=True)
class ClaimedJob:
    job_id: int
    kind: str
    natural_key: str
    payload: dict[str, Any]
    generation: int
    attempts: int
    max_attempts: int
    lease: timedelta  # the lease this claim was taken with; the fence and heartbeat renew it


_ENQUEUE = """
INSERT INTO jobs (kind, natural_key, priority, run_after, payload)
VALUES (%(kind)s, %(key)s, %(priority)s, coalesce(%(run_after)s, now()), %(payload)s)
ON CONFLICT (kind, natural_key) DO NOTHING
RETURNING job_id
"""


async def enqueue(
    conn: AsyncConn,
    kind: str,
    natural_key: str,
    *,
    priority: int = 100,
    run_after: Any = None,
    payload: dict[str, Any] | None = None,
) -> int | None:
    """Insert a job, or do nothing when ``(kind, natural_key)`` exists. Returns the new ``job_id``, or None for the
    no-op. Runs inside the caller's transaction when there is one (a savepoint otherwise opens one), and an insert
    also runs ``NOTIFY jobs`` there, delivered when that transaction commits."""
    if not kind or not natural_key:
        raise ValueError("a job needs a kind and a natural key")
    params = {
        "kind": kind,
        "key": natural_key,
        "priority": priority,
        "run_after": run_after,
        "payload": Jsonb(payload or {}),
    }
    async with conn.transaction():
        row = await (await conn.execute(_ENQUEUE, params)).fetchone()
        if row is None:
            return None
        await conn.execute("NOTIFY jobs")
    return int(row[0])


# §3.8.1 and Part 04 §4.2: `embed:<first document_id>:<n>`, n one more than the largest suffix among that document's
# terminal embed jobs, or 0 with none. A count would fall when the purge deletes old rows and repeat a live key.
_NEXT_EMBED_SUFFIX = """
SELECT coalesce(max(substr(natural_key, length(%(prefix)s) + 1)::bigint) + 1, 0)
FROM jobs
WHERE kind = 'embed' AND starts_with(natural_key, %(prefix)s) AND state = ANY (%(terminal)s::job_state[])
  AND substr(natural_key, length(%(prefix)s) + 1) ~ '^[0-9]{1,18}$'
"""


async def next_embed_key(conn: AsyncConn, first_document_id: object) -> str:
    """The natural key for an ``embed`` job whose batch starts with ``first_document_id`` (its UUID text form)."""
    prefix = f"embed:{_uuid_text(first_document_id)}:"
    row = await (
        await conn.execute(_NEXT_EMBED_SUFFIX, {"prefix": prefix, "terminal": list(TERMINAL_STATES)})
    ).fetchone()
    return f"{prefix}{row[0] if row is not None else 0}"


class EmbedKeyBusyError(RetryableJobError):
    """``enqueue_embed`` could not place every document of its batch in a job that will read it after this
    transaction commits: the chosen key was inserted by another transaction in the meantime, or every document heads
    a live job and one of them is running (or held by a claim or step). The enclosing transaction retries under the
    queue's backoff (ADR-031); no document is dropped."""

    code: ClassVar[str | None] = "embed_key_busy"


@dataclass(frozen=True)
class HeldBy:
    """A document relied on to a ``queued`` embed job that this transaction holds locked (``FOR UPDATE``), so no
    claim can take the job before commit and its step 1 reads the document afterwards."""

    document_id: str
    natural_key: str
    job_id: int


@dataclass(frozen=True)
class EmbedEnqueue:
    """What ``enqueue_embed`` did with each document. Either a new job (``natural_key``, ``job_id``) carries every
    document of the batch (``held`` is empty), or none was inserted and ``held`` names, for every document, the
    locked, queued job whose key it heads."""

    natural_key: str | None
    job_id: int | None
    document_ids: tuple[str, ...]
    held: tuple[HeldBy, ...] = ()


_EMBED_HOLDER = "SELECT job_id, state::text FROM jobs WHERE kind = 'embed' AND natural_key = %s"
_LOCK_QUEUED_HOLDER = """
SELECT job_id FROM jobs WHERE job_id = %(job)s AND state = 'queued' AND payload -> 'document_ids' ? %(doc)s
FOR UPDATE SKIP LOCKED
"""


async def enqueue_embed(
    conn: AsyncConn,
    document_ids: Sequence[object],
    *,
    priority: int = 100,
) -> EmbedEnqueue:
    """Place ``document_ids`` (one batch, in ``first_seen_at`` order, at most 128) in ``embed`` jobs (§4.12, §4.2,
    §3.8.1; ADR-031, which supersedes in part ADR-004 decision 7).

    The key keeps its form and rule: ``embed:<first document_id>:<n>``, n from :func:`next_embed_key`. The head is
    the first document whose computed key no live job holds, and the new job's payload (``{"document_ids": [...]}``,
    the head first) carries **every** document of the batch: a document another job also holds is embedded once, as a
    second run over an embedded document calls nothing. When every document heads a live job, each holder that is
    ``queued`` is locked in this transaction and relied on (a claim skips it until commit, so its step 1 reads the
    documents afterwards); a ``running`` holder (it may have read them already) or one another transaction holds
    raises :class:`EmbedKeyBusyError`, and so does an insert that meets a key inserted since it was chosen. Never
    returns without every document placed."""
    ids = [_uuid_text(d) for d in document_ids]
    if not ids:
        raise ValueError("an embed job needs at least one document")
    async with conn.transaction():
        holders: list[tuple[str, str, int, str]] = []  # (document, key, job_id, state)
        for doc in ids:
            key = await next_embed_key(conn, doc)
            row = await (await conn.execute(_EMBED_HOLDER, [key])).fetchone()
            if row is None:  # a free key: one new job carries the whole batch, headed by this document
                payload = {"document_ids": [doc, *(d for d in ids if d != doc)]}
                job_id = await enqueue(conn, "embed", key, priority=priority, payload=payload)
                if job_id is None:  # inserted by another transaction since it was read as free
                    raise EmbedKeyBusyError()
                return EmbedEnqueue(key, job_id, tuple(ids))
            holders.append((doc, key, int(row[0]), str(row[1])))
        held: list[HeldBy] = []
        for doc, key, job_id, state in holders:
            if state != "queued":  # running: its step 1 may have read the documents already
                raise EmbedKeyBusyError()
            locked = await (await conn.execute(_LOCK_QUEUED_HOLDER, {"job": job_id, "doc": doc})).fetchone()
            if locked is None:  # claimed, stepped or changed since the read: not relied on
                raise EmbedKeyBusyError()
            held.append(HeldBy(doc, key, job_id))
        return EmbedEnqueue(None, None, tuple(ids), tuple(held))


def _uuid_text(value: object) -> str:
    return str(value if isinstance(value, UUID) else UUID(str(value)))


# ----------------------------------------------------------------------------------------------------------------
# Claim, fence, heartbeat


# §3.8's claim with the slot's kinds; each kind's lease is looked up from the parallel arrays.
_CLAIM = """
UPDATE jobs SET state = 'running', generation = generation + 1, attempts = attempts + 1, lease_owner = %(worker)s,
       lease_expires_at = now() + (SELECT k.lease FROM unnest(%(kinds)s::text[], %(leases)s::interval[])
                                                       AS k(kind, lease) WHERE k.kind = jobs.kind),
       updated_at = now()
WHERE job_id = (SELECT job_id FROM jobs WHERE state = 'queued' AND run_after <= now() AND kind = ANY (%(kinds)s::text[])
                ORDER BY priority, run_after FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING job_id, kind, natural_key, payload, generation, attempts, max_attempts, lease_expires_at - now()
"""


async def claim(conn: AsyncConn, worker: str, leases: dict[str, timedelta]) -> ClaimedJob | None:
    """Claim the next ready job whose kind is a key of ``leases`` (one slot's kinds and their leases), in its own
    transaction. None when nothing is ready."""
    if not leases:
        return None
    kinds = list(leases)
    params = {"worker": worker, "kinds": kinds, "leases": [leases[k] for k in kinds]}
    while True:
        async with conn.transaction():
            row = await (await conn.execute(_CLAIM, params)).fetchone()
        if row is None:
            return None
        job_id, kind, key, payload, generation, attempts, max_attempts, lease = row
        job = ClaimedJob(int(job_id), kind, key, {}, int(generation), int(attempts), int(max_attempts), lease)
        if isinstance(payload, dict):
            return replace(job, payload=payload)
        # Only a payload written around ``enqueue`` (which takes a dict) gets here; no handler can run it.
        await fail(conn, job, InvalidPayloadError())


_FENCE = """
UPDATE jobs SET lease_expires_at = now() + %(lease)s, updated_at = now()
WHERE job_id = %(job)s AND generation = %(generation)s AND state = 'running'
"""


async def _fence(conn: AsyncConn, job: ClaimedJob) -> bool:
    cur = await conn.execute(_FENCE, {"lease": job.lease, "job": job.job_id, "generation": job.generation})
    return cur.rowcount == 1


async def heartbeat(conn: AsyncConn, job: ClaimedJob) -> bool:
    """Renew the lease in its own transaction; False when the claim is no longer current."""
    async with conn.transaction():
        return await _fence(conn, job)


class LockStage(enum.IntEnum):
    """§3.4's one lock order (O2). A step takes these in increasing order, the fence always first."""

    FENCE = 0
    RIGHTS = 1  # Part 02 §2.8's rights lock (M0.4)
    CLOCK = 2  # the ingest clock row (§3.4)
    ROWS = 3  # document rows


@dataclass
class FencedStep:
    """One fenced transaction. ``conn`` runs the step's statements; ``take`` records each lock as it is taken."""

    conn: AsyncConn
    job: ClaimedJob
    finished: bool = False
    _stage: LockStage = field(default=LockStage.FENCE, repr=False)

    def take(self, stage: LockStage) -> None:
        """Declare the next lock this step takes; refuses to go back in §3.4's order."""
        if stage < self._stage:
            raise LockOrderError(f"{stage.name} after {self._stage.name}: §3.4 orders fence, rights, clock, rows")
        self._stage = stage

    async def finish(self) -> None:
        """Mark the job ``succeeded`` in this, the transaction of its last effects."""
        cur = await self.conn.execute(_FINISH, {"job": self.job.job_id, "generation": self.job.generation})
        if cur.rowcount != 1:  # the fence of this transaction holds the row, so this is a broken invariant
            raise StaleClaimError(f"job {self.job.job_id} generation {self.job.generation}: finish touched 0 rows")
        self.finished = True


_FINISH = """
UPDATE jobs SET state = 'succeeded', finished_at = now(), lease_expires_at = NULL, updated_at = now()
WHERE job_id = %(job)s AND generation = %(generation)s AND state = 'running'
"""


@asynccontextmanager
async def fenced_step(
    conn: AsyncConn, job: ClaimedJob, *, isolation: psycopg.IsolationLevel | None = None
) -> AsyncIterator[FencedStep]:
    """A transaction whose first statement is the fence (it also renews the lease). Raises ``StaleClaimError`` and
    rolls back when the fence touches 0 rows; any exception in the body rolls the step's effects back. ``isolation``
    opens it at that level (``BEGIN ISOLATION LEVEL …``), so the fence's snapshot is the step's (the sweep's
    ``REPEATABLE READ``, Part 07 §7.2); the connection's own level is restored after."""
    if conn.info.transaction_status != pq.TransactionStatus.IDLE:
        raise LockOrderError("a fenced step opens its own transaction: the fence must be its first statement")
    previous = conn.isolation_level
    if isolation is not None:
        await conn.set_isolation_level(isolation)
    try:
        async with conn.transaction():
            if not await _fence(conn, job):
                raise StaleClaimError(f"job {job.job_id} generation {job.generation} is no longer current")
            yield FencedStep(conn, job)
    finally:
        if isolation is not None and conn.info.transaction_status == pq.TransactionStatus.IDLE:
            await conn.set_isolation_level(previous)


# ----------------------------------------------------------------------------------------------------------------
# Retry, fail, cancel, reap

# The reaper's SET list (§3.8). The application's retry multiplies the backoff by a jitter factor in [0.8, 1.2]
# before the cap, so no wait exceeds the hour (ADR-004).
_REQUEUE_SET = """
state = CASE WHEN attempts >= max_attempts THEN 'dead'::job_state ELSE 'queued'::job_state END,
finished_at = CASE WHEN attempts >= max_attempts THEN now() END, lease_owner = NULL, lease_expires_at = NULL,
run_after = now() + least(%(base)s * 2 ^ (attempts - 1) * %(jitter)s, %(cap)s), updated_at = now()
"""

# Both splice only the constant SET list above; every value is a bound parameter.
_RETRY = f"""
UPDATE jobs SET {_REQUEUE_SET}, last_error = %(error)s
WHERE job_id = %(job)s AND generation = %(generation)s AND state = 'running'
RETURNING state::text
"""  # noqa: S608

# §3.8's predicate, over the rows it can lock: a row locked by an open fenced step has a live holder (its fence renewed
# the lease), and waiting for it would stall the reaper for every other job (ADR-004).
_REAP = f"""
UPDATE jobs SET {_REQUEUE_SET}
WHERE job_id IN (SELECT job_id FROM jobs WHERE state = 'running' AND lease_expires_at < now() FOR UPDATE SKIP LOCKED)
"""  # noqa: S608

_FAIL = """
UPDATE jobs SET state = 'failed', finished_at = now(), lease_expires_at = NULL, last_error = %(error)s,
       updated_at = now()
WHERE job_id = %(job)s AND generation = %(generation)s AND state = 'running'
"""

_CANCEL = """
UPDATE jobs SET state = 'cancelled', finished_at = now(), lease_expires_at = NULL, updated_at = now()
WHERE job_id = %(job)s AND state IN ('queued', 'running')
"""


async def retry(
    conn: AsyncConn, job: ClaimedJob, exc: BaseException, *, jitter: float = 1.0, config: QueueConfig = DEFAULT_CONFIG
) -> str | None:
    """A retryable error: back to ``queued`` after the backoff (times ``jitter``), or ``dead`` at ``max_attempts``, with
    ``last_error`` set. Returns the new state, or None when the claim was no longer current (nothing written)."""
    if not 1 - config.retry_jitter <= jitter <= 1 + config.retry_jitter:
        raise ValueError(f"jitter {jitter} is outside ±{config.retry_jitter:.0%}")
    params = {
        "base": config.backoff_base,
        "cap": config.backoff_cap,
        "jitter": jitter,
        "error": error_code(exc),
        "job": job.job_id,
        "generation": job.generation,
    }
    async with conn.transaction():
        row = await (await conn.execute(_RETRY, params)).fetchone()
    return None if row is None else str(row[0])


async def fail(conn: AsyncConn, job: ClaimedJob, exc: BaseException) -> bool:
    """A permanent error: ``failed``, not retried. False when the claim was no longer current (nothing written)."""
    async with conn.transaction():
        cur = await conn.execute(_FAIL, {"error": error_code(exc), "job": job.job_id, "generation": job.generation})
    return cur.rowcount == 1


async def cancel(conn: AsyncConn, job_id: int) -> bool:
    """The operator's cancel: a queued job never runs, a running one's next fence fails. False when the job is
    already terminal or does not exist."""
    async with conn.transaction():
        cur = await conn.execute(_CANCEL, {"job": job_id})
    return cur.rowcount == 1


async def reap(conn: AsyncConn, config: QueueConfig = DEFAULT_CONFIG) -> int:
    """§3.8's reaper: every running job whose lease lapsed goes back to ``queued`` with a backoff, or to ``dead`` at
    ``max_attempts``. Returns the number of jobs it moved."""
    async with conn.transaction():
        cur = await conn.execute(_REAP, {"base": config.backoff_base, "cap": config.backoff_cap, "jitter": 1.0})
    return cur.rowcount
