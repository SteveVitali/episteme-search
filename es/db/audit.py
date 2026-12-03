"""The ``audit_log`` write helper (spec Part 02 §2.9, Part 03 §3.2.1; ADR-005).

``audit_log`` is append-only: ``forbid_mutation()`` refuses UPDATE and DELETE. Every operator-visible change writes one
row through ``write_audit`` in the transaction of the change, so the row commits or rolls back with it. ``at`` is the
transaction clock's ``now()`` (0001's default; I-12). Values are JSON; callers pass no URL, headline, article text or
personal data, because the row outlives the content (§2.8).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

__all__ = ["write_audit", "write_audit_sync"]

_INSERT = (
    "INSERT INTO audit_log (actor, action, object_kind, object_id, old_value, new_value) "
    "VALUES (%(actor)s, %(action)s, %(object_kind)s, %(object_id)s, %(old)s, %(new)s) RETURNING audit_id"
)


def _params(
    *,
    actor: str,
    action: str,
    object_kind: str,
    object_id: str,
    old: Mapping[str, Any] | None,
    new: Mapping[str, Any] | None,
) -> dict[str, Any]:
    for name, value in (("actor", actor), ("action", action), ("object_kind", object_kind), ("object_id", object_id)):
        if not value or not value.strip():
            raise ValueError(f"audit_log.{name} must be non-empty")
    return {
        "actor": actor,
        "action": action,
        "object_kind": object_kind,
        "object_id": object_id,
        "old": None if old is None else Jsonb(dict(old)),
        "new": None if new is None else Jsonb(dict(new)),
    }


def _audit_id(row: tuple[Any, ...] | None) -> int:
    if row is None:  # pragma: no cover - RETURNING of a successful INSERT always has a row
        raise RuntimeError("audit_log insert returned no row")
    return int(row[0])


async def write_audit(
    conn: psycopg.AsyncConnection[Any],
    *,
    actor: str,
    action: str,
    object_kind: str,
    object_id: str,
    old: Mapping[str, Any] | None = None,
    new: Mapping[str, Any] | None = None,
) -> int:
    """Append one audit row in the current transaction; returns its ``audit_id``."""
    cur = await conn.execute(
        _INSERT, _params(actor=actor, action=action, object_kind=object_kind, object_id=object_id, old=old, new=new)
    )
    row = await cur.fetchone()
    return _audit_id(row)


def write_audit_sync(
    conn: psycopg.Connection[Any],
    *,
    actor: str,
    action: str,
    object_kind: str,
    object_id: str,
    old: Mapping[str, Any] | None = None,
    new: Mapping[str, Any] | None = None,
) -> int:
    """``write_audit`` for a synchronous connection."""
    row = conn.execute(
        _INSERT, _params(actor=actor, action=action, object_kind=object_kind, object_id=object_id, old=old, new=new)
    ).fetchone()
    return _audit_id(row)
