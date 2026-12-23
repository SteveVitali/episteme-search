"""The content commands of ``es-admin``: suppressions, the AI-output purge and the vendor block (spec Part 02 §2.7 to
§2.9; Part 03 §3.11.1; Part 06 §6.10; Part 08 §8.10, §8.12; REQ-B2-21, REQ-B2-22, REQ-B2-36, REQ-C6-28, REQ-C6-31;
M4b.4, ADR-070).

- ``suppression apply`` (scope ``--document``, ``--url``, ``--host`` or ``--host-prefix``; ``--effect``; ``--basis``;
  ``--reason``; ``--request``): §2.8's "Apply" in one transaction holding the rights lock: M1.7b's write function
  (which checks the cited request, §8.10, and runs Q-73's pointer erase for the bases that erase), then the ``suppress``
  safety record at its call point. Effective on every path at commit (§2.8 "Read").
- ``suppression lift <id>…``: §2.8's lift, citing a request where one asked for it.
- ``ai-output purge <doc_id>`` (``--ai-off``, ``--request``): §2.9's AI-output report: the document's ``summaries`` row
  deleted with its ``purge_output`` safety record and the ``ai_output.purge`` audit row; ``--ai-off`` adds the
  document-scope ``ai_off`` suppression with basis ``policy`` in the same transaction. The outlet's
  ``summary_disabled`` is ``outlet flag <domain> summary_disabled on --request <id>``.
- ``llm clear-vendor-block``: Part 06 §6.10's operator clear of ``instance_state.llm_vendor_block``.

``--mirror-later`` (§8.12; Part 03 §3.11.1): the command commits even when the bucket is unreachable; its records wait
in ``ops_journal`` with their images, the worker uploads them and the ``safety-record-unsaved`` alert stands until it
has (``es.shell.safety``; M4c.5a).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

import psycopg

from es.db.audit import write_audit
from es.db.rights_lock import take_rights_lock
from es.db.suppressions import (
    Applied,
    Lifted,
    Scope,
    Suppression,
    SuppressionError,
    lift_suppressions,
    split_url_key,
    write_suppression,
)
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ids import IdPrefix, InvalidIdError, format_id, parse_id
from es.ingest.canon import CanonError, default_canonicalizer
from es.llm.spend import VENDOR_BLOCK_KEY
from es.shell.legal import LegalError, check_citation, cited_request
from es.shell.safety import JOURNAL, SafetyRecords, Upload, save_record

__all__ = [
    "OPERATOR_BASES",
    "ContentCommandError",
    "Purged",
    "ai_output_purge",
    "clear_vendor_block",
    "parse_scope",
    "suppression_apply",
    "suppression_lift",
]

type AsyncConn = psycopg.AsyncConnection[Any]

ACTOR: Final = "es-admin"
# The bases an operator applies by hand (§2.8): the two automatic ones belong to ingest and the registry.
OPERATOR_BASES: Final = tuple(
    b.value for b in SuppressionBasis if b not in (SuppressionBasis.SIGNAL_OPTOUT, SuppressionBasis.CRAWL_BLOCKED)
)


class ContentCommandError(ValueError):
    """The command refused: nothing was written."""


def _document_id(value: str) -> UUID:
    try:
        return parse_id(value, IdPrefix.DOCUMENT)
    except InvalidIdError as exc:
        raise ContentCommandError(str(exc)) from None


def parse_scope(
    *, document: str | None = None, url: str | None = None, host: str | None = None, host_prefix: str | None = None
) -> Scope:
    """Exactly one of the four scopes of §2.8: a ``doc_`` id, a URL (canonicalized to its ``url_key``), a host, or
    ``host/path-prefix``."""
    given = [v for v in (document, url, host, host_prefix) if v is not None]
    if len(given) != 1:
        raise ContentCommandError("name one scope: --document, --url, --host or --host-prefix")
    try:
        if document is not None:
            return Scope.document(_document_id(document))
        if url is not None:
            return Scope.url(default_canonicalizer().canonicalize(url).url_key)
        if host is not None:
            return Scope.host(host)
        assert host_prefix is not None  # noqa: S101 -- one of the four is given
        name, slash, path = host_prefix.partition("/")
        if not slash:
            raise ContentCommandError("--host-prefix is host/path (the path at a / boundary)")
        return Scope.host_prefix(name, "/" + path)
    except (CanonError, SuppressionError) as exc:
        raise ContentCommandError(str(exc)) from None


async def suppression_apply(
    conn: AsyncConn, scope: Scope, effect: str, basis: str, *, reason: str, request_ref: str | None = None,
    mirror_later: bool = False, safety: SafetyRecords = JOURNAL,
) -> Applied:  # fmt: skip
    """§2.8 "Apply" with its safety record (``op = 'suppress'``), in one transaction under the rights lock."""
    if basis not in OPERATOR_BASES:
        raise ContentCommandError(f"--basis is one of {', '.join(OPERATOR_BASES)}")
    try:
        request = Suppression(scope, SuppressionEffect(effect), SuppressionBasis(basis), ACTOR, reason.strip(),
                              request_ref)  # fmt: skip
        async with conn.transaction():
            await take_rights_lock(conn, exclusive=True)
            applied = await write_suppression(conn, request, mirror_later=mirror_later, safety=safety)
    except (SuppressionError, ValueError) as exc:
        raise ContentCommandError(str(exc)) from None
    return applied


async def suppression_lift(
    conn: AsyncConn, lifted: list[str], *, reason: str, request_ref: str | None = None
) -> Lifted:
    """§2.8 "Lift and put-back": a new row naming the rows it lifts (no safety record: a lift restricts nothing)."""
    try:
        ids = [UUID(x) for x in lifted]
        return await lift_suppressions(conn, ids, actor=ACTOR, reason=reason.strip(), request_ref=request_ref)
    except (SuppressionError, ValueError) as exc:
        raise ContentCommandError(str(exc)) from None


@dataclass(frozen=True, slots=True)
class Purged:
    document_id: UUID
    summary_deleted: bool
    suppression: Applied | None


async def ai_output_purge(
    conn: AsyncConn, document: str, *, reason: str, request_ref: str | None = None, ai_off: bool = False,
    mirror_later: bool = False, safety: SafetyRecords = JOURNAL,
) -> Purged:  # fmt: skip
    """§2.9 "AI-output reports": delete the document's summary, save ``purge_output``, write ``ai_output.purge``;
    ``ai_off`` adds the document-scope ``ai_off`` suppression with basis ``policy``. One transaction."""
    document_id = _document_id(document)
    if not reason.strip():
        raise ContentCommandError("ai-output purge takes --reason")
    try:
        async with conn.transaction():
            await take_rights_lock(conn, exclusive=True)
            row = await (
                await conn.execute("SELECT url_key FROM documents WHERE document_id = %s", [document_id])
            ).fetchone()
            if row is None:
                raise ContentCommandError(f"no stored document {format_id(IdPrefix.DOCUMENT, document_id)}")
            if request_ref is not None and not ai_off:
                check_citation(await cited_request(conn, request_ref), hosts=[split_url_key(str(row[0]))[0]])
            deleted = (await conn.execute("DELETE FROM summaries WHERE document_id = %s", [document_id])).rowcount > 0
            if not deleted and not ai_off:
                raise ContentCommandError("the document has no summary to purge; add --ai-off to switch it off")
            doc_ref = format_id(IdPrefix.DOCUMENT, document_id)
            applied = None
            if ai_off:  # first: its checks run before any upload, so a refused one leaves no object behind
                request = Suppression(Scope.document(document_id), SuppressionEffect.AI_OFF, SuppressionBasis.POLICY,
                                      ACTOR, reason.strip(), request_ref)  # fmt: skip
                applied = await write_suppression(conn, request, mirror_later=mirror_later, safety=safety)
            await save_record(safety, conn, op="purge_output", table_name="summaries", pk=doc_ref,
                              image={"document_id": doc_ref},
                              upload=Upload.LATER if mirror_later else Upload.NOW)  # fmt: skip
            await write_audit(
                conn, actor=ACTOR, action="ai_output.purge", object_kind="document", object_id=doc_ref,
                new={"summary_deleted": deleted, "ai_off": applied is not None, "reason": reason.strip(),
                     "request_ref": request_ref, "mirror_later": mirror_later},
            )  # fmt: skip
    except (SuppressionError, LegalError) as exc:
        raise ContentCommandError(str(exc)) from None
    return Purged(document_id, deleted, applied)


async def clear_vendor_block(conn: AsyncConn, *, reason: str | None = None) -> str:
    """§6.10: the operator's clear of the vendor block; refused when none is set. Returns the time it was set."""
    async with conn.transaction():
        row = await (
            await conn.execute("SELECT value FROM instance_state WHERE key = %s FOR UPDATE", [VENDOR_BLOCK_KEY])
        ).fetchone()  # locked: a block set meanwhile waits, and is not cleared unseen
        value = None if row is None else row[0]
        if value is None:
            raise ContentCommandError("no vendor block is set")
        await conn.execute("DELETE FROM instance_state WHERE key = %s", [VENDOR_BLOCK_KEY])
        await write_audit(
            conn, actor=ACTOR, action="llm.clear_vendor_block", object_kind="instance_state",
            object_id=VENDOR_BLOCK_KEY, old={"set_at": value}, new={"reason": reason},
        )  # fmt: skip
    return str(value)
