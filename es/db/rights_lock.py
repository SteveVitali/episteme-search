"""The rights lock (spec Part 02 §2.8; Part 03 §3.4's lock order; ADR-005).

One transaction-level advisory lock joins removal to ingest. A transaction that applies or lifts a suppression, sets an
outlet flag or loads a registry version takes it **exclusively, first**. A transaction that inserts documents or
rewrites their rights columns (the ingest batch, the single-record re-ingest, the merge) takes it **shared**, right
after its job fence, and then, in a new statement, re-reads the active suppressions and the outlets' flags. Either the
batch sees the committed row, or the suppression sees the committed document.

Inside a fenced step, pass the step: ``take`` records the lock in §3.4's order (fence, rights, clock, rows) and refuses
it after the clock or a document row. Outside one, the lock must be the transaction's first lock: the helper refuses a
call outside a transaction, because a transaction-level lock taken in autocommit is released at once.
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg import pq

from es.worker.queue import FencedStep, LockOrderError, LockStage

__all__ = ["RIGHTS_LOCK_KEY", "take_rights_lock", "take_rights_lock_sync"]

# The constant key: the ASCII bytes of "es.right" as a signed 64-bit integer (the migration lock is "es.migr").
RIGHTS_LOCK_KEY = int.from_bytes(b"es.right", "big", signed=True)

_EXCLUSIVE = "SELECT pg_advisory_xact_lock(%s)"
_SHARED = "SELECT pg_advisory_xact_lock_shared(%s)"


def _statement(*, exclusive: bool) -> str:
    return _EXCLUSIVE if exclusive else _SHARED


def _require_transaction(conn: psycopg.Connection[Any] | psycopg.AsyncConnection[Any]) -> None:
    """A transaction-level lock taken in autocommit outside a transaction block is released at once. A
    non-autocommit connection's first statement opens the transaction, so it is accepted idle."""
    status = conn.info.transaction_status
    if status == pq.TransactionStatus.INTRANS or (status == pq.TransactionStatus.IDLE and not conn.autocommit):
        return
    raise LockOrderError("the rights lock is transaction-level: take it inside an open transaction")


async def take_rights_lock(
    conn: psycopg.AsyncConnection[Any], *, exclusive: bool, step: FencedStep | None = None
) -> None:
    """Take the rights lock, exclusive or shared, for the rest of this transaction."""
    if step is not None:
        step.take(LockStage.RIGHTS)
    _require_transaction(conn)
    await conn.execute(_statement(exclusive=exclusive), [RIGHTS_LOCK_KEY])


def take_rights_lock_sync(conn: psycopg.Connection[Any], *, exclusive: bool) -> None:
    """``take_rights_lock`` for a synchronous connection (``es-admin`` commands)."""
    _require_transaction(conn)
    conn.execute(_statement(exclusive=exclusive), [RIGHTS_LOCK_KEY])
