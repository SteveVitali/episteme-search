"""``es-admin outlet flag`` (spec Part 02 §2.4 "Loading", Part 08 §8.12; REQ-B2-13's operator clause).

One transaction, which takes the rights lock exclusively first (§2.8): it sets or clears one of ``crawl_blocked``,
``blurb_off`` and ``summary_disabled`` on one outlet, writes its ``audit_log`` row with the reason, and re-resolves the
outlet's stored documents as a registry load's step 3 does, syncing their search rows in the same transaction:

- **setting** a flag tightens: each document becomes the most restrictive of what it had and a fresh resolution
  (``es.registry.loader.reresolve_outlet``), and its summaries are deleted, ``blurb_off`` included, as a load's step 3
  does for any tightened outlet (§2.4; ADR-015);
- **clearing** a flag is the audited command that may loosen (§2.5: "a lift or an audited operator command calls
  ``resolve`` afresh"): each document is resolved afresh from its stored page, header, detector and adapter signals,
  the outlet row now and the active suppressions that cover it, so a page's own denial or a suppression still holds;
  a document the fresh record denies loses any summary it has.

The documents stay listable either way: ``status`` is untouched (REQ-B2-13: metadata still listable). Ingest reads the
flag on its next batch (it re-reads the outlets under the shared lock). ``--request`` (a ``legal_requests`` row) is
M4b.4's and the ``restrict_outlet`` safety record with ``--mirror-later`` M4c.5a's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from es.db.audit import write_audit
from es.db.rights_lock import take_rights_lock
from es.db.versions import ensure_version
from es.domain.rights import AiInput, SuppressionEffect
from es.ingest.rights import (
    RIGHTS_COMPONENT,
    RIGHTS_VERSION,
    ActiveSuppression,
    OutletRights,
    record_from_columns,
    resolve,
)
from es.ingest.write import ACTIVE_SUPPRESSIONS
from es.registry.loader import outlet_rights_from_row, reresolve_outlet

__all__ = ["OUTLET_FLAGS", "FlagError", "FlagResult", "set_outlet_flag"]

OUTLET_FLAGS = ("crawl_blocked", "blurb_off", "summary_disabled")

type AsyncConn = psycopg.AsyncConnection[Any]


class FlagError(ValueError):
    """The command refused: nothing was written."""


@dataclass(frozen=True)
class FlagResult:
    domain: str
    flag: str
    on: bool
    documents_reresolved: int
    summaries_deleted: int


_OUTLET = """
SELECT o.*, v.loaded_at FROM outlets o JOIN outlet_registry_versions v USING (registry_version)
 WHERE o.domain = %s FOR UPDATE OF o
"""
_DOCUMENTS = """
SELECT document_id, url_key, url_key_hash, content_class::text AS content_class, teaser_reason::text AS teaser_reason,
       ai_input::text AS ai_input, ai_input_basis::text AS ai_input_basis, blurb_allowed, blurb_max_chars,
       rights_signals, registry_version, rights_vid
  FROM documents WHERE outlet_id = %s ORDER BY document_id FOR UPDATE
"""
_REWRITE = """
UPDATE documents SET content_class = %(content_class)s::content_class,
       teaser_reason = %(teaser_reason)s::teaser_reason, ai_input = %(ai_input)s::ai_input_value,
       ai_input_basis = %(ai_input_basis)s::ai_input_basis, blurb_allowed = %(blurb_allowed)s,
       blurb_max_chars = %(blurb_max_chars)s, rights_signals = %(rights_signals)s,
       registry_version = %(registry_version)s, rights_vid = %(rights_vid)s
 WHERE document_id = %(document_id)s
"""


async def _suppressions(conn: AsyncConn, doc: dict[str, Any]) -> list[ActiveSuppression]:
    host, _, path = doc["url_key"].partition("/")
    params = {"hash": doc["url_key_hash"], "id": doc["document_id"], "host": host, "path": "/" + path}
    rows = await (await conn.execute(ACTIVE_SUPPRESSIONS, params)).fetchall()
    return [ActiveSuppression(SuppressionEffect(effect), sid) for sid, effect in rows]


async def _resolve_afresh(conn: AsyncConn, outlet: OutletRights, outlet_id: UUID, rights_vid: int) -> tuple[int, int]:
    """Re-resolve every stored document of one outlet afresh (not merged with its stored record), sync its search
    rows, and delete the summaries of any document the fresh record denies (§2.5: a tightening deletes the summary;
    a current rule may deny what an older one allowed); the caller holds the rights lock exclusively. Returns
    (documents re-resolved, summaries deleted)."""
    async with conn.cursor(row_factory=dict_row) as cur:
        docs = await (await cur.execute(_DOCUMENTS, [outlet_id])).fetchall()
    denied = []
    for doc in docs:
        stored = record_from_columns(doc)
        fresh = resolve(
            outlet, stored.rights_signals, rights_vid=rights_vid, suppressions=await _suppressions(conn, doc),
            blurb_max_chars=stored.blurb_max_chars,
        )  # fmt: skip
        cols = fresh.columns()
        cols["rights_signals"] = Jsonb(cols["rights_signals"])
        await conn.execute(_REWRITE, cols | {"document_id": doc["document_id"]})
        if fresh.ai_input is AiInput.DENY:
            denied.append(doc["document_id"])
    if docs:
        await conn.execute("SELECT sync_search_rows(%s)", [[d["document_id"] for d in docs]])
    deleted = await conn.execute("DELETE FROM summaries WHERE document_id = ANY (%s)", [denied]) if denied else None
    return len(docs), (deleted.rowcount if deleted is not None else 0)


async def set_outlet_flag(conn: AsyncConn, domain: str, flag: str, on: bool, *, actor: str, reason: str) -> FlagResult:
    """Set (``on``) or clear one flag of the outlet ``domain`` and re-resolve its documents, in one transaction (the
    caller's connection must be idle: this opens it)."""
    if flag not in OUTLET_FLAGS:
        raise FlagError(f"unknown flag {flag!r}; one of {', '.join(OUTLET_FLAGS)}")
    if not reason or not reason.strip():
        raise FlagError("outlet flag needs --reason")
    async with conn.transaction():
        await take_rights_lock(conn, exclusive=True)
        async with conn.cursor(row_factory=dict_row) as cur:
            row = await (await cur.execute(_OUTLET, [domain.strip().lower()])).fetchone()
        if row is None:
            raise FlagError(f"no outlet {domain!r} in the registry")
        if bool(row[flag]) == on:
            raise FlagError(f"{row['domain']}: {flag} is already {'on' if on else 'off'}")
        await conn.execute(
            sql.SQL("UPDATE outlets SET {} = %s, updated_at = now() WHERE outlet_id = %s").format(sql.Identifier(flag)),
            [on, row["outlet_id"]],
        )
        await write_audit(
            conn, actor=actor, action="outlet.flag", object_kind="outlet", object_id=row["domain"],
            old={flag: bool(row[flag])}, new={flag: on, "reason": reason.strip()},
        )  # fmt: skip
        rights_vid = await ensure_version(conn, RIGHTS_COMPONENT, RIGHTS_VERSION)
        outlet = outlet_rights_from_row(row | {flag: on}, row["registry_version"], row["loaded_at"])
        if on:
            n_docs, n_summaries = await reresolve_outlet(conn, outlet, row["outlet_id"], rights_vid)
        else:
            n_docs, n_summaries = await _resolve_afresh(conn, outlet, row["outlet_id"], rights_vid)
    return FlagResult(row["domain"], flag, on, n_docs, n_summaries)
