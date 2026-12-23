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
flag on its next batch (it re-reads the outlets under the shared lock). ``--request`` (M4b.4) cites a
``legal_requests`` row, checked like a suppression's ``request_ref`` (§8.10; ``es.shell.legal.check_citation``): an
accepted request, and for a publisher request a DMARC pass and the outlet inside its verified domain. The audit row is
§2.9's ``outlet.rights``. Setting a flag saves the ``restrict_outlet`` safety record (Part 03 §3.11.1: the outlet id and
the flag) in the transaction; a failed upload rolls it back unless ``mirror_later`` (M4c.5a). Clearing writes none.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from es.db.audit import write_audit
from es.db.rights_lock import take_rights_lock
from es.db.suppressions import fresh_records, write_records
from es.db.versions import ensure_version
from es.ingest.rights import RIGHTS_COMPONENT, RIGHTS_VERSION, OutletRights
from es.registry.loader import outlet_rights_from_row, reresolve_outlet
from es.shell.legal import LegalError, check_citation, cited_request
from es.shell.safety import JOURNAL, SafetyRecords, Upload, save_record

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


async def _resolve_afresh(conn: AsyncConn, outlet: OutletRights, outlet_id: UUID, rights_vid: int) -> tuple[int, int]:
    """Re-resolve every stored document of one outlet afresh (not merged with its stored record), sync its search
    rows, and delete the summaries of any document the fresh record denies (§2.5: a tightening deletes the summary;
    a current rule may deny what an older one allowed); the caller holds the rights lock exclusively. Returns
    (documents re-resolved, summaries deleted)."""
    async with conn.cursor(row_factory=dict_row) as cur:
        docs = await (await cur.execute(_DOCUMENTS, [outlet_id])).fetchall()
    records = await fresh_records(conn, docs, lambda _doc: outlet, rights_vid)
    return len(docs), await write_records(conn, records)


async def set_outlet_flag(
    conn: AsyncConn, domain: str, flag: str, on: bool, *, actor: str, reason: str, request_ref: str | None = None,
    mirror_later: bool = False, safety: SafetyRecords = JOURNAL,
) -> FlagResult:  # fmt: skip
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
        if request_ref is not None:
            try:
                check_citation(await cited_request(conn, request_ref), hosts=[row["domain"]], flag=flag)
            except LegalError as exc:
                raise FlagError(str(exc)) from None
        await conn.execute(
            sql.SQL("UPDATE outlets SET {} = %s, updated_at = now() WHERE outlet_id = %s").format(sql.Identifier(flag)),
            [on, row["outlet_id"]],
        )
        await write_audit(
            conn, actor=actor, action="outlet.rights", object_kind="outlet", object_id=row["domain"],
            old={flag: bool(row[flag])},
            new={flag: on, "reason": reason.strip()} | ({"request_ref": request_ref} if request_ref else {})
            | ({"mirror_later": True} if mirror_later else {}),
        )  # fmt: skip
        rights_vid = await ensure_version(conn, RIGHTS_COMPONENT, RIGHTS_VERSION)
        outlet = outlet_rights_from_row(row | {flag: on}, row["registry_version"], row["loaded_at"])
        if on:
            n_docs, n_summaries = await reresolve_outlet(conn, outlet, row["outlet_id"], rights_vid)
            outlet_ref = str(row["outlet_id"])
            await save_record(safety, conn, op="restrict_outlet", table_name="outlets", pk=outlet_ref,
                              image={"outlet_id": outlet_ref, "domain": row["domain"], "columns": {flag: True}},
                              upload=Upload.LATER if mirror_later else Upload.NOW)  # fmt: skip
        else:
            n_docs, n_summaries = await _resolve_afresh(conn, outlet, row["outlet_id"], rights_vid)
    return FlagResult(row["domain"], flag, on, n_docs, n_summaries)
