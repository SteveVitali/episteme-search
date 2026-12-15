"""``document_aliases`` reads (spec Part 01 §1.5.1, Part 03 §3.3, §3.10): a merged-away document id resolves to its
survivor.

``survivors_of`` is the one alias-resolution function (M2.1 owns it): EP-02 and EP-03 call it through
``es.api.merged.resolve_merged``, EP-04 through ``es.search.similar`` (the anchor), and Ask hydration (M3.5) reuses it
unchanged. It runs §3.10's "then by alias" shape:
the alias joined to ``listable_documents`` on its survivor, so an alias whose survivor is no longer listable resolves
to nothing and its read answers like an unknown id (404). A merge repoints every alias of the merged-away document to
the new survivor in the same transaction (``es.ingest.write``), so one lookup is enough: an alias never names another
alias. A merged-away id is purged at the merge (§3.3 step 5), so it is never itself a document.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg

__all__ = ["ALIAS_SQL", "BY_URL_SQL", "survivors_of"]

# Part 03 §3.10, "Lookup by URL, then by alias": EP-03's ``url`` form (on ``url_canon/1``'s key) and the alias step.
BY_URL_SQL = "SELECT document_id FROM listable_documents WHERE url_key_hash = %(hash)s"
ALIAS_SQL = """
SELECT a.alias_id, d.document_id FROM document_aliases a JOIN listable_documents d ON d.document_id = a.survivor_id
WHERE a.alias_id = ANY (%(ids)s::uuid[])
"""


async def survivors_of(conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID]) -> dict[UUID, UUID]:
    """The listable survivor of each id in ``ids`` that is a merged-away alias; every other id is absent."""
    if not ids:
        return {}
    cursor = await conn.execute(ALIAS_SQL, {"ids": list(dict.fromkeys(ids))})
    return {alias: survivor for alias, survivor in await cursor.fetchall()}
