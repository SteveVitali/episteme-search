"""``document_aliases`` reads (spec Part 01 §1.5.1, Part 03 §3.3): a merged-away document id resolves to its survivor.

A merge repoints every alias of the merged-away document to the new survivor in the same transaction
(``es.ingest.write``), so one lookup is enough: an alias never names another alias.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg

__all__ = ["survivors_of"]


async def survivors_of(conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID]) -> dict[UUID, UUID]:
    """The survivor of each id in ``ids`` that is a merged-away alias; ids that are not aliases are absent."""
    if not ids:
        return {}
    cursor = await conn.execute(
        "SELECT alias_id, survivor_id FROM document_aliases WHERE alias_id = ANY(%s)", [list(dict.fromkeys(ids))]
    )
    return {alias: survivor for alias, survivor in await cursor.fetchall()}
