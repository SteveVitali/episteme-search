"""The leases that bound generations (spec Part 06 §6.7; REQ-C4-13, REQ-C4-19; I-16).

A lease is a row of the UNLOGGED table ``inflight_leases``, taken with one statement and freed by a ``DELETE`` that also
matches the holder, so a holder that comes back late never frees its successor. A crash empties the table, which only
frees leases; a holder that died loses its lease at ``expires_at``.

- ``ask`` and ``summary``: one a kind and account, across its keys and across REST and MCP. Refusal: 429
  ``rate-limited`` with ``quota`` ``ask_concurrent`` or ``summary_concurrent``, and the seconds to expiry.
- ``claude_slot``: ``claude_slots`` of six fixed rows, one a Claude stream on the VM, whatever the worker or the route.
  Refusal: 503 ``service-unavailable``. An Ask takes one after its abstain test and before its ``ask_daily`` unit; a
  summary (M3.7) before its reservation, and holds it over a regeneration.

The database clock decides expiry. ``expire_short`` deletes the rows that lapsed (``expire``), which frees nothing: the
statement takes an expired row over.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal, Self
from uuid import UUID

import psycopg

from es.api.problems import ProblemError
from es.config.llm import MAX_CLAUDE_SLOTS
from es.llm.limits import GenerationLimits
from es.shell.closing import Closing

__all__ = ["SLOTS", "SLOT_RETRY_AFTER_S", "Lease", "Leases", "expire"]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]
type Connect = Callable[[], AbstractAsyncContextManager[AsyncConn]]
type Kind = Literal["ask", "summary", "claude_slot"]

SLOTS: Final = tuple(UUID(int=n) for n in range(1, MAX_CLAUDE_SLOTS + 1))
SLOT_RETRY_AFTER_S: Final = 5
RELEASE_WAIT_S: Final = 0.5  # what a turn waits for a release before it answers
_REFUSED: Final = {"ask": "Another question", "summary": "Another summary"}

# §6.7's statement, verbatim but for the placeholders' spelling; no row back: the lease is held.
_TAKE = """INSERT INTO inflight_leases (subject, kind, holder_turn_id, expires_at)
VALUES (%(subject)s, %(kind)s, %(holder)s, now() + %(ttl)s)
ON CONFLICT (subject, kind) DO UPDATE
   SET holder_turn_id = excluded.holder_turn_id, expires_at = excluded.expires_at
 WHERE inflight_leases.expires_at < now()
RETURNING holder_turn_id"""
_RELEASE = """DELETE FROM inflight_leases
WHERE subject = %(subject)s AND kind = %(kind)s AND holder_turn_id = %(holder)s"""
_LEFT = """SELECT ceil(extract(epoch FROM expires_at - now()))::int FROM inflight_leases
WHERE subject = %(subject)s AND kind = %(kind)s"""
_EXPIRE = "DELETE FROM inflight_leases WHERE expires_at <= %s"


@dataclass
class Lease:
    """A lease held by ``holder`` until ``release``, which the first call does. It never fails its caller, nor holds it
    up for long."""

    owner: Leases
    kind: Kind
    subject: UUID
    holder: UUID
    held: bool = True

    async def release(self) -> None:
        if self.held:
            self.held = False
            await self.owner.closing.within(RELEASE_WAIT_S, self.owner.delete(self))

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.release()


class Leases:
    """Leases on ``connect`` (the API's pool), as long as ``limits`` says."""

    def __init__(self, connect: Connect, limits: GenerationLimits, closing: Closing) -> None:
        self.connect = connect
        self.limits = limits
        self.closing = closing

    async def of_account(self, kind: Literal["ask", "summary"], account: UUID, holder: UUID) -> Lease:
        """The account's one lease of ``kind``, or 429."""
        ttl = self.limits.ask_lease_s if kind == "ask" else self.limits.summary_lease_s
        lease = await self._first(kind, [account], holder, ttl)
        if lease is not None:
            return lease
        async with self.connect() as conn:
            row = await (await conn.execute(_LEFT, {"subject": account, "kind": kind})).fetchone()
        raise ProblemError(
            "rate-limited", f"{_REFUSED[kind]} of this account is still being answered.",
            retry_after=max(1, row[0]) if row is not None else 1, extensions={"quota": f"{kind}_concurrent"},
        )  # fmt: skip

    async def slot(self, holder: UUID) -> Lease:
        """One of the configured Claude slots, or 503."""
        lease = await self._first("claude_slot", SLOTS[: self.limits.claude_slots], holder, self.limits.slot_lease_s)
        if lease is None:
            log.warning("every Claude slot is held (%d)", self.limits.claude_slots)
            raise ProblemError(
                "service-unavailable", "The service is briefly unavailable.", retry_after=SLOT_RETRY_AFTER_S
            )
        return lease

    async def _first(self, kind: Kind, subjects: Sequence[UUID], holder: UUID, ttl_s: float) -> Lease | None:
        lease: Lease | None = None
        try:
            async with self.connect() as conn:
                for subject in subjects:
                    lease = Lease(self, kind, subject, holder)
                    params = {"subject": subject, "kind": kind, "holder": holder, "ttl": timedelta(seconds=ttl_s)}
                    if await (await conn.execute(_TAKE, params)).fetchone() is not None:
                        return lease
        except BaseException:  # a cancelled caller, a lost connection: what was taken may be held
            if lease is not None:
                await lease.release()
            raise
        return None

    async def delete(self, lease: Lease) -> None:
        params = {"subject": lease.subject, "kind": lease.kind, "holder": lease.holder}
        try:
            async with self.connect() as conn:
                await conn.execute(_RELEASE, params)
        except Exception as exc:
            log.warning("a %s lease was not released and will lapse: %s", lease.kind, type(exc).__name__)


async def expire(conn: AsyncConn, now: datetime) -> int:
    """``expire_short``'s step: delete the leases expired at ``now``; returns how many."""
    cur = await conn.execute(_EXPIRE, [now])
    return cur.rowcount
