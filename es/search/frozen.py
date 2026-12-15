"""Frozen result sets (spec Part 05 §5.7.1, Part 03 §3.4, §3.6.1; REQ-C1-23, REQ-C2-17, REQ-D2-10; I-2, I-12).

A first page of EP-01 (and, from M2.1, EP-04) writes one ``search_sets`` row, a search with no results included: at
most 100 representatives in served order with their scores, the mode served, the watermark of the request's snapshot,
the first page's notices, the parameter hash, the anchor of a similar-documents set, and ``expires_at`` the lifetime
after creation. The lifetime is ``search_set_lifetime_s`` in ``config/quotas.toml`` (``[service]``, Part 10 §10.5,
read through M0.2's loader); paging does not extend it. Times come from ``es.clock`` (I-12), so the lifetime is
tested on a fake clock.

``lookup`` is a later page's step 1: the row of this account that has not expired; the caller compares the parameter
hash and the anchor, and any mismatch, like a missing row, is ``invalid-cursor``. The table is UNLOGGED: a crash empties
it, and the next page answers ``invalid-cursor``. Hydration (steps 2 and 3, through ``listable_documents``) is the
endpoint's (``es.api.routes.search``); nothing here re-ranks, embeds or calls a model.

``expire_short`` is the maintenance job of Part 03 §3.6.1 (every 5 minutes): it deletes the sets whose ``expires_at``
has passed, and the ``idempotency_records`` (M3.2) and ``inflight_leases`` (M3.6) past theirs.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from es.clock import SYSTEM_CLOCK, Clock
from es.config.quotas import Quotas, load_quotas
from es.search.pipeline import RankedItem

__all__ = [
    "LIFETIME_KEY",
    "MAX_MEMBERS",
    "FrozenSet",
    "expire",
    "expire_short",
    "freeze",
    "lookup",
    "newest_order",
    "set_lifetime",
]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]
type SetKind = Literal["search", "similar"]

LIFETIME_KEY = "search_set_lifetime_s"
MAX_MEMBERS = 100  # §5.1.4: a frozen set holds at most 100 items


def set_lifetime(quotas: Quotas | None = None) -> timedelta:
    """The frozen-set lifetime of Part 10 §10.5 (``[service] search_set_lifetime_s``), positive."""
    seconds = (quotas or load_quotas()).service.integer(LIFETIME_KEY)
    if seconds <= 0:
        raise ValueError(f"{LIFETIME_KEY} must be positive, not {seconds}")
    return timedelta(seconds=seconds)


@dataclass(frozen=True, slots=True)
class FrozenSet:
    """One ``search_sets`` row. ``document_ids`` and ``scores`` are in served order; rank n is index n - 1."""

    set_id: UUID
    account_id: UUID
    kind: SetKind
    anchor_id: UUID | None
    retrieval: str
    watermark: int
    document_ids: tuple[UUID, ...]
    scores: tuple[float, ...]
    notices: tuple[Mapping[str, Any], ...]
    params_hash: bytes
    created_at: datetime
    expires_at: datetime


def newest_order(items: Sequence[RankedItem]) -> tuple[RankedItem, ...]:
    """§5.7.1 ``sort=newest``: the same members by ``published_at`` descending, then ``document_id``; each keeps its
    relevance score."""
    return tuple(sorted(items, key=lambda i: (-i.published_at.timestamp(), i.document_id)))


_INSERT = """
INSERT INTO search_sets (set_id, account_id, kind, anchor_id, retrieval, watermark, document_ids, scores, notices,
                         params_hash, created_at, expires_at)
VALUES (uuidv7(), %(account)s, %(kind)s::set_kind, %(anchor)s, %(retrieval)s::retrieval_mode, %(watermark)s,
        %(ids)s::uuid[], %(scores)s::real[], %(notices)s, %(hash)s, %(now)s, %(expires)s)
RETURNING set_id
"""
_LOOKUP = """
SELECT set_id, account_id, kind::text, anchor_id, retrieval::text, watermark, document_ids, scores, notices,
       params_hash, created_at, expires_at
  FROM search_sets WHERE set_id = %(set)s AND account_id = %(account)s AND expires_at > %(now)s
"""


async def freeze(
    conn: AsyncConn,
    *,
    account_id: UUID,
    retrieval: str,
    watermark: int,
    items: Sequence[RankedItem],
    notices: Sequence[Mapping[str, Any]],
    params_hash: bytes,
    now: datetime,
    lifetime: timedelta,
    kind: SetKind = "search",
    anchor_id: UUID | None = None,
) -> FrozenSet:
    """Insert the set (step 10, in the caller's ``READ COMMITTED`` transaction) and return it."""
    if len(items) > MAX_MEMBERS:
        raise ValueError(f"a frozen set holds at most {MAX_MEMBERS} items, not {len(items)}")
    if (kind == "similar") != (anchor_id is not None):
        raise ValueError("a similar-documents set has an anchor, a search set none")
    ids = [i.document_id for i in items]
    scores = [i.score for i in items]
    expires = now + lifetime
    row = await (
        await conn.execute(
            _INSERT,
            {
                "account": account_id,
                "kind": kind,
                "anchor": anchor_id,
                "retrieval": retrieval,
                "watermark": watermark,
                "ids": ids,
                "scores": scores,
                "notices": Jsonb(list(notices)),
                "hash": params_hash,
                "now": now,
                "expires": expires,
            },
        )
    ).fetchone()
    if row is None:
        raise psycopg.DataError("search_sets returned no set_id")
    return FrozenSet(
        row[0], account_id, kind, anchor_id, retrieval, watermark, tuple(ids), tuple(scores),
        tuple(notices), params_hash, now, expires,
    )  # fmt: skip


async def lookup(conn: AsyncConn, set_id: UUID, account_id: UUID, now: datetime) -> FrozenSet | None:
    """The set ``set_id`` of ``account_id`` if it has not expired at ``now``; None otherwise (another account's set,
    an expired or a vanished one: the caller answers ``invalid-cursor`` for all three)."""
    row = await (await conn.execute(_LOOKUP, {"set": set_id, "account": account_id, "now": now})).fetchone()
    if row is None:
        return None
    notices = row[8] if isinstance(row[8], list) else json.loads(row[8])
    return FrozenSet(
        row[0], row[1], row[2], row[3], row[4], int(row[5]), tuple(row[6]), tuple(float(s) for s in row[7]),
        tuple(notices), bytes(row[9]), row[10], row[11],
    )  # fmt: skip


# ---- the expire_short job (Part 03 §3.6.1: every 5 minutes) ----------------------------------------------------

_EXPIRE = "DELETE FROM search_sets WHERE expires_at <= %s"


async def expire(conn: AsyncConn, now: datetime) -> int:
    """Delete the sets expired at ``now``; returns how many."""
    cur = await conn.execute(_EXPIRE, [now])
    return cur.rowcount


async def expire_short(ctx: Any, clock: Clock = SYSTEM_CLOCK) -> None:
    """The ``expire_short`` handler (§3.6.1): expired ``search_sets``, ``idempotency_records`` (M3.2; 24 h at most,
    Q-65) and ``inflight_leases`` (M3.6). Deleting an expired row is idempotent and is not the job's own effect on
    anything a fence guards, so it runs on a pooled connection like ``budget_pacing``."""
    from es.llm.leases import expire as expire_leases  # noqa: PLC0415 -- as the next line
    from es.shell.idempotency import expire as expire_idempotency  # noqa: PLC0415 -- the shell imports the registry, which imports this module

    now = clock.now()
    async with ctx.pool.connection() as conn:
        deleted = await expire(conn, now)
        records = await expire_idempotency(conn, now)
        leases = await expire_leases(conn, now)
    log.info(
        "expire_short: search_sets deleted=%d idempotency_records deleted=%d inflight_leases deleted=%d", deleted,
        records, leases,
    )  # fmt: skip
