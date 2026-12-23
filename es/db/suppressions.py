"""Suppressions: the one write function, the lift, and what covers a document (spec Part 02 §2.7, §2.8; Part 03
§3.6.3; Part 04 §4.11; REQ-B2-18, REQ-C1-14, REQ-F2-07, REQ-F2-08, REQ-C3-24; ADR-022).

``write_suppression`` is §3.6.3's storage transaction, run inside the caller's transaction, which must already hold the
rights lock exclusively (``apply_suppression`` opens one and takes it first; the ingest batch and the registry load
hold it themselves):

1. insert the row. A ``remove`` of scope ``document`` or ``url_key`` copies the stored document's WARC path, offset and
   length (§2.7's put-back pointer) and the stored id (``scope_document_id``, for both scopes), never for basis
   ``privacy_request`` or ``legal_order`` (0001's CHECKs, Q-69) and never while an active row of those bases holds the
   same ``scope_hash``. A row of those bases sets the pointer of
   every other row with its ``scope_hash`` to NULL, with one ``suppression.erase_pointer`` audit row each (Q-73: the
   one change ``forbid_mutation`` lets through, and only once such a row exists);
2. resolve the scope to stored documents (``SCOPE_DOCUMENTS``: ``scope_hash`` → ``url_key_hash``; ``host`` is the host
   and its subdomains; ``host_prefix`` a host plus a path prefix matching at a ``/`` boundary), the same rule
   ``ACTIVE_SUPPRESSIONS`` reads in the other direction;
3. apply the effect: ``remove`` → ``status = 'removed'``, ``removed_at``; ``ai_off`` → ``ai_input = 'deny'``, basis
   ``suppression``; ``blurb_off`` → ``blurb_allowed = false`` (the declared description stays stored, Q-88); then
   ``sync_search_rows``, so ``listable`` changes in the same commit, and the summaries in scope are deleted
   (``remove``, ``ai_off``);
4. write the ``audit_log`` row; 5. save the ``suppress`` safety record (§3.6.3 step 6; ``es.shell.safety``, M4c.5a):
   the row's image, in this transaction, for every new row, the automatic ones (ingest, the registry) included. A
   failed upload rolls the suppression back unless ``mirror_later``. A lift writes none. The commands that wrap this
   are M4b.4's.

**The lift** (``write_lift``) is a new row naming the rows it lifts (all active, one scope, one effect). It recomputes
the scope from the remaining active rows, the outlet and the stored signals (``fresh_records``, the resolver run
afresh, which may loosen); a removed document that no other active ``remove`` and no index opt-out holds returns:
``live`` with a clock value, or ``pending`` when it never had one (§3.5.1). A purged document returns only by
``reingest_record`` (put-back) when a lifted row kept its pointer.

Rows outlive the content: actor, request_ref and reason hold no URL, headline, text or personal data (O1).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from es import ids
from es.db.audit import write_audit
from es.db.rights_lock import RIGHTS_LOCK_KEY, take_rights_lock
from es.db.versions import ensure_version
from es.domain.rights import AiInput, SuppressionBasis, SuppressionEffect, SuppressionScope
from es.ingest.canon import CanonError, default_canonicalizer
from es.ingest.publish import take_clock
from es.ingest.rights import (
    RIGHTS_COMPONENT,
    RIGHTS_VERSION,
    ActiveSuppression,
    OutletRights,
    RightsRecord,
    index_optout,
    record_from_columns,
    resolve,
)
from es.shell.legal import LegalError, LegalKind, check_citation, cited_request, record_citation
from es.shell.safety import JOURNAL, SafetyRecords, Upload, save_record
from es.worker.queue import LockOrderError, enqueue

__all__ = [
    "ACTIVE",
    "ACTIVE_SUPPRESSIONS",
    "NO_POINTER_BASES",
    "REINGEST_KIND",
    "SYSTEM_INGEST",
    "Applied",
    "Lifted",
    "Location",
    "Scope",
    "Suppression",
    "SuppressionError",
    "active_suppressions",
    "apply_effect",
    "apply_suppression",
    "erase_pointers",
    "fresh_records",
    "lift_suppressions",
    "putback_location",
    "scope_documents",
    "split_url_key",
    "write_lift",
    "write_records",
    "write_suppression",
]

type AsyncConn = psycopg.AsyncConnection[Any]

SYSTEM_INGEST = "system:ingest"  # §2.8 "Automatic rows": the actor of a row ingest writes
REINGEST_KIND = "reingest_record"  # §3.8.1: put-back's single-record re-ingest, natural key the suppression id
NO_POINTER_BASES = frozenset({SuppressionBasis.PRIVACY_REQUEST, SuppressionBasis.LEGAL_ORDER})  # Q-69, Q-73


class SuppressionError(ValueError):
    """The write refused: nothing was written."""


def split_url_key(url_key: str) -> tuple[str, str]:
    """A ``url_key``'s host (lower case, without a port) and its path (``/`` when it has none), as the scope rules
    read them."""
    host, _, rest = url_key.partition("/")
    return host.partition(":")[0].lower(), "/" + rest


def _host(value: str) -> str:
    """A host as url_keys carry it (``es.ingest.canon``): IDNA-encoded, lower case, no trailing dot."""
    host = value.strip().rstrip(".")
    try:
        host = host.encode("idna").decode("ascii").lower() if host else ""
    except UnicodeError:
        host = ""
    if not host or any(c in host for c in "/:?#@ ") or "." not in host:
        raise SuppressionError(f"not a host name: {value!r}")
    return host


def _prefix(value: str) -> str:
    prefix = value.strip()
    if not prefix.startswith("/") or any(c in prefix for c in "?# "):
        raise SuppressionError(f"a path prefix starts with / and holds no query: {value!r}")
    return prefix.rstrip("/") or "/"


@dataclass(frozen=True)
class Scope:
    """§2.8's scope. Build one with ``document``, ``url``, ``host`` or ``host_prefix``."""

    kind: SuppressionScope
    document_id: UUID | None = None
    url_key: str | None = None
    hostname: str | None = None
    path_prefix: str | None = None

    @classmethod
    def document(cls, document_id: UUID) -> Scope:
        return cls(SuppressionScope.DOCUMENT, document_id=document_id)

    @classmethod
    def url(cls, url_key: str) -> Scope:
        """A canonical ``url_key`` (Part 04 §4.8), stored or not: matched by its hash."""
        if not url_key or "://" in url_key:
            raise SuppressionError("a url_key is the canonical URL without its scheme")
        return cls(SuppressionScope.URL_KEY, url_key=url_key)

    @classmethod
    def host(cls, host: str) -> Scope:
        return cls(SuppressionScope.HOST, hostname=_host(host))

    @classmethod
    def host_prefix(cls, host: str, prefix: str) -> Scope:
        return cls(SuppressionScope.HOST_PREFIX, hostname=_host(host), path_prefix=_prefix(prefix))


@dataclass(frozen=True)
class Suppression:
    """One demand: its scope, effect and basis, who recorded it, the ``legal_requests`` id if any, a short reason, and
    when it arrived (None: the transaction's ``now()``)."""

    scope: Scope
    effect: SuppressionEffect
    basis: SuppressionBasis
    actor: str
    reason: str | None = None
    request_ref: str | None = None
    received_at: datetime | None = None


@dataclass(frozen=True)
class Applied:
    suppression_id: UUID
    documents: tuple[UUID, ...]  # the stored documents in scope
    summaries_deleted: int
    pointer: bool  # the row kept the put-back pointer
    erased: tuple[UUID, ...]  # rows whose pointer this row erased (Q-73)


@dataclass(frozen=True)
class Lifted:
    suppression_id: UUID
    documents: tuple[UUID, ...]  # the stored documents in scope, re-resolved
    restored: tuple[UUID, ...]  # removed documents that returned (live or pending)
    putback: tuple[UUID, ...]  # lifted rows whose pointer was queued for re-ingest


@dataclass(frozen=True)
class Location:
    """Where put-back reads one record (§4.11's table): a stored document's own pointer, or a purged one's from the
    suppression row that kept it."""

    path: str
    offset: int
    length: int | None
    stored: bool
    document_id: UUID | None


# ---------------------------------------------------------------------------------------------------- matching

# §2.8 "active": not a lift, in effect, and named by no lift in effect. "In effect" compares with the statement's
# start, not the transaction's (``now()``): a batch whose transaction began before a suppression committed reads it
# after the rights lock, and that row's ``effective_at`` (its writer's ``now()``) is later than the batch's ``now()``.
ACTIVE = """NOT s.is_lift AND s.effective_at <= statement_timestamp()
   AND NOT EXISTS (SELECT 1 FROM suppressions l WHERE l.is_lift AND s.suppression_id = ANY (l.lifts)
                                                 AND l.effective_at <= statement_timestamp())"""

# The active rows covering one document (§2.8 "active"; ingest's re-read under the rights lock, the lift, outlet flag).
# host: the host or a subdomain of it; host_prefix: the host, and the prefix at a `/` boundary (or before a query).
ACTIVE_SUPPRESSIONS = f"""
SELECT s.suppression_id::text AS suppression_id, s.effect::text AS effect FROM suppressions s
 WHERE {ACTIVE}
   AND ((s.scope IN ('document', 'url_key') AND s.scope_hash = %(hash)s::bytea)
        OR (s.scope = 'document' AND s.scope_document_id = %(id)s::uuid)
        OR (s.scope = 'host' AND (%(host)s::text = s.scope_host
                                  OR right(%(host)s::text, length(s.scope_host) + 1) = '.' || s.scope_host))
        OR (s.scope = 'host_prefix' AND s.scope_host = %(host)s::text
            AND (s.scope_path_prefix = '/' OR %(path)s::text = s.scope_path_prefix
                 OR starts_with(%(path)s::text, s.scope_path_prefix || '/')
                 OR starts_with(%(path)s::text, s.scope_path_prefix || '?'))))
"""  # noqa: S608 -- ACTIVE is a constant fragment

# The stored documents in one row's scope: the same rule, from the row's side.
SCOPE_DOCUMENTS = """
SELECT document_id FROM documents d
 CROSS JOIN LATERAL (SELECT lower(split_part(split_part(d.url_key, '/', 1), ':', 1)) AS host,
                            '/' || substr(d.url_key, length(split_part(d.url_key, '/', 1)) + 2) AS path) k
 WHERE CASE %(scope)s::supp_scope
         WHEN 'document' THEN d.document_id = %(doc)s::uuid OR d.url_key_hash = %(hash)s::bytea
         WHEN 'url_key' THEN d.url_key_hash = %(hash)s::bytea
         WHEN 'host' THEN k.host = %(host)s::text OR right(k.host, length(%(host)s::text) + 1) = '.' || %(host)s::text
         ELSE k.host = %(host)s::text
              AND (%(prefix)s::text = '/' OR k.path = %(prefix)s::text OR starts_with(k.path, %(prefix)s::text || '/')
                   OR starts_with(k.path, %(prefix)s::text || '?'))
       END
 ORDER BY document_id
"""


async def active_suppressions(
    conn: AsyncConn, url_key: str, url_key_hash: bytes, document_id: UUID | None
) -> list[ActiveSuppression]:
    """The active rows covering one document (stored or about to be), for the resolver and admission."""
    host, path = split_url_key(url_key)
    params = {"hash": url_key_hash, "id": document_id, "host": host, "path": path}
    rows = await (await conn.execute(ACTIVE_SUPPRESSIONS, params)).fetchall()
    return [ActiveSuppression(SuppressionEffect(effect), sid) for sid, effect in rows]


async def scope_documents(conn: AsyncConn, row: Mapping[str, Any]) -> list[UUID]:
    """The stored documents in the scope of one ``suppressions`` row (or of the fields it will have)."""
    params = {
        "scope": str(row["scope"]),
        "doc": row.get("scope_document_id"),
        "hash": row.get("scope_hash"),
        "host": row.get("scope_host"),
        "prefix": row.get("scope_path_prefix"),
    }
    return [r[0] for r in await (await conn.execute(SCOPE_DOCUMENTS, params)).fetchall()]


# ---------------------------------------------------------------------------------------------------- the write

_HELD = """
SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted
                 AND mode = 'ExclusiveLock' AND classid = %s::oid AND objid = %s::oid AND objsubid = 1)
"""


async def _require_exclusive(conn: AsyncConn) -> None:
    """§2.8: a transaction that applies or lifts a suppression holds the rights lock exclusively, taken first."""
    key = RIGHTS_LOCK_KEY & 0xFFFF_FFFF_FFFF_FFFF
    row = await (await conn.execute(_HELD, [key >> 32, key & 0xFFFF_FFFF])).fetchone()
    if not (row and row[0]):
        raise LockOrderError("a suppression is written under the rights lock, held exclusively (Part 02 §2.8)")


_DOCUMENT = "SELECT url_key_hash FROM documents WHERE document_id = %s"
_BY_HASH = "SELECT document_id FROM documents WHERE url_key_hash = %s"
_POINTER = """
SELECT f.path, d.origin_offset, d.origin_length FROM documents d JOIN ingest_files f ON f.file_id = d.origin_file_id
 WHERE d.url_key_hash = %s AND d.origin_offset IS NOT NULL
"""
_HELD_BY_PRIVACY = f"""
SELECT EXISTS (SELECT 1 FROM suppressions s WHERE {ACTIVE} AND s.scope_hash = %s
                 AND s.basis IN ('privacy_request', 'legal_order'))
"""  # noqa: S608 -- ACTIVE is a constant fragment
_INSERT = """
INSERT INTO suppressions (received_at, effective_at, suppression_id, scope_document_id, scope, effect, basis, is_lift,
                          scope_hash, scope_host, scope_path_prefix, lifts, request_ref, actor, reason, origin_path,
                          origin_offset, origin_length)
VALUES (coalesce(%(received_at)s, now()), now(), uuidv7(), %(scope_document_id)s, %(scope)s, %(effect)s, %(basis)s,
        %(is_lift)s, %(scope_hash)s, %(scope_host)s, %(scope_path_prefix)s, %(lifts)s::uuid[], %(request_ref)s,
        %(actor)s, %(reason)s, %(origin_path)s, %(origin_offset)s, %(origin_length)s)
RETURNING suppression_id
"""
_ERASE = """
UPDATE suppressions SET origin_path = NULL, origin_offset = NULL, origin_length = NULL
 WHERE scope_hash = %s AND origin_path IS NOT NULL AND suppression_id <> %s
RETURNING suppression_id
"""


# A URL with or without its scheme: a host name (two labels or more) followed by a path.
_URL_LIKE = re.compile(r"://|\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/")


def _check_text(value: str | None, name: str) -> None:
    if value is not None and (_URL_LIKE.search(value) or "\n" in value or len(value) > 200):
        raise SuppressionError(f"{name} is a short line with no URL (it outlives the content, §2.8)")


async def _scope_fields(conn: AsyncConn, scope: Scope) -> dict[str, Any]:
    if scope.kind is SuppressionScope.DOCUMENT:
        row = await (await conn.execute(_DOCUMENT, [scope.document_id])).fetchone()
        if row is None:
            raise SuppressionError(f"no stored document {scope.document_id}; suppress its url_key instead")
        return {"scope_document_id": scope.document_id, "scope_hash": bytes(row[0])}
    if scope.kind is SuppressionScope.URL_KEY and scope.url_key is not None:
        # The stored document's id, when there is one, so put-back mints it again (§3.3): a later capture may have
        # moved the pointer to a record whose own time derives another id.
        key_hash = ids.url_key_hash(scope.url_key)
        stored = await (await conn.execute(_BY_HASH, [key_hash])).fetchone()
        return {"scope_hash": key_hash, "scope_document_id": stored[0] if stored else None}
    return {"scope_host": scope.hostname, "scope_path_prefix": scope.path_prefix}


def _target_keys(urls: Iterable[str]) -> list[str]:
    keys = []
    for url in urls:
        try:
            keys.append(default_canonicalizer().canonicalize(url).url_key)
        except CanonError:
            continue
    return keys


async def _cite(
    conn: AsyncConn, request_ref: str | None, scope: Scope | None, *, basis: str | None = None,
    effect: str | None = None, hosts: Sequence[str] = (),
) -> UUID | None:  # fmt: skip
    """M4b.4's ``request_ref`` check (§8.10, Q-91): the cited ``legal_requests`` row, accepted, and for a publisher
    request a DMARC pass with the scope inside its verified domain (``es.shell.legal.check_citation``)."""
    if request_ref is None:
        return None
    try:
        cited = await cited_request(conn, request_ref)
        url_key = None
        if scope is not None and scope.kind is SuppressionScope.DOCUMENT:
            row = await (await conn.execute("SELECT url_key FROM documents WHERE document_id = %s",
                                            [scope.document_id])).fetchone()  # fmt: skip
            url_key = row[0] if row else None
        elif scope is not None:
            url_key = scope.url_key
        if scope is not None:
            hosts = [split_url_key(url_key)[0] if url_key else str(scope.hostname)]
        targets = _target_keys(cited.target_urls) if cited.kind is LegalKind.DMCA else []
        check_citation(cited, hosts=hosts, basis=basis, effect=effect,
                       url_keys=[url_key] if url_key else [], target_keys=targets)  # fmt: skip
    except LegalError as exc:
        raise SuppressionError(str(exc)) from None
    return cited.request_id


async def _pointer(conn: AsyncConn, request: Suppression, scope_hash: bytes | None) -> tuple[Any, Any, Any]:
    """§2.7: a ``remove`` of one document or URL keeps the WARC location, except for the two bases of Q-69 and while
    an active row of theirs holds the same ``scope_hash``."""
    if (
        request.effect is not SuppressionEffect.REMOVE
        or scope_hash is None
        or request.basis in NO_POINTER_BASES
        or (await _fetch_bool(conn, _HELD_BY_PRIVACY, [scope_hash]))
    ):
        return None, None, None
    row = await (await conn.execute(_POINTER, [scope_hash])).fetchone()
    return (row[0], row[1], row[2]) if row else (None, None, None)


async def _insert(conn: AsyncConn, row: Mapping[str, Any]) -> UUID:
    inserted = await (await conn.execute(_INSERT, row)).fetchone()
    if inserted is None:  # pragma: no cover - RETURNING of a successful INSERT always has a row
        raise RuntimeError("suppressions insert returned no row")
    suppression_id: UUID = inserted[0]
    return suppression_id


async def _fetch_bool(conn: AsyncConn, statement: str, params: Sequence[Any]) -> bool:
    row = await (await conn.execute(statement, params)).fetchone()
    return bool(row and row[0])


async def apply_effect(conn: AsyncConn, effect: SuppressionEffect, document_ids: Sequence[UUID]) -> int:
    """§3.6.3 steps 3 and 4 over ``document_ids``: the effect, ``sync_search_rows``, the summaries (``remove``,
    ``ai_off``). Restrictive only, so applying it again changes nothing. Returns the summaries deleted."""
    if not document_ids:
        return 0
    ids_ = list(document_ids)
    if effect is SuppressionEffect.REMOVE:
        await conn.execute(
            "UPDATE documents SET status = 'removed', removed_at = now() "
            "WHERE document_id = ANY (%s) AND status <> 'removed'",
            [ids_],
        )
    elif effect is SuppressionEffect.AI_OFF:
        await conn.execute(
            "UPDATE documents SET ai_input = 'deny', ai_input_basis = 'suppression' WHERE document_id = ANY (%s) "
            "AND (ai_input, ai_input_basis) IS DISTINCT FROM ('deny'::ai_input_value, 'suppression'::ai_input_basis)",
            [ids_],
        )
    else:
        await conn.execute(
            "UPDATE documents SET blurb_allowed = false WHERE document_id = ANY (%s) AND blurb_allowed", [ids_]
        )
    await conn.execute("SELECT sync_search_rows(%s::uuid[])", [ids_])
    if effect is SuppressionEffect.BLURB_OFF:  # the declared description stays stored and is never shown (Q-88)
        return 0
    cur = await conn.execute("DELETE FROM summaries WHERE document_id = ANY (%s)", [ids_])
    return max(cur.rowcount, 0)


async def erase_pointers(conn: AsyncConn, scope_hash: bytes, suppression_id: UUID, *, actor: str) -> list[UUID]:
    """Q-73 (§3.6.3 step 1): a ``privacy_request`` or ``legal_order`` row sets the pointer of every other row with its
    ``scope_hash`` to NULL, with one audit row each; the restore gate applies it too. Returns the rows erased."""
    erased: list[UUID] = [r[0] for r in await (await conn.execute(_ERASE, [scope_hash, suppression_id])).fetchall()]
    for other in erased:
        await write_audit(
            conn, actor=actor, action="suppression.erase_pointer", object_kind="suppression", object_id=str(other),
            old={"pointer": True}, new={"pointer": False, "erased_by": str(suppression_id)},
        )  # fmt: skip
    return erased


async def write_suppression(
    conn: AsyncConn, request: Suppression, *, mirror_later: bool = False, safety: SafetyRecords = JOURNAL
) -> Applied:
    """§3.6.3 in the caller's transaction, which holds the rights lock exclusively; step 6 saves the row's ``suppress``
    safety record (``mirror_later``: committed now, uploaded by the worker)."""
    for name in ("actor", "reason", "request_ref"):
        _check_text(getattr(request, name), name)
    if not request.actor.strip():
        raise SuppressionError("a suppression names its actor")
    await _require_exclusive(conn)
    cited = await _cite(conn, request.request_ref, request.scope, basis=request.basis.value,
                        effect=request.effect.value)  # fmt: skip
    fields = await _scope_fields(conn, request.scope)
    scope_hash = fields.get("scope_hash")
    path, offset, length = await _pointer(conn, request, scope_hash)
    row = {
        "received_at": request.received_at,
        "scope_document_id": None,
        "scope": request.scope.kind.value,
        "effect": request.effect.value,
        "basis": request.basis.value,
        "is_lift": False,
        "scope_hash": None,
        "scope_host": None,
        "scope_path_prefix": None,
        "lifts": [],
        "request_ref": request.request_ref,
        "actor": request.actor,
        "reason": request.reason,
        "origin_path": path,
        "origin_offset": offset,
        "origin_length": length,
    } | fields
    suppression_id = await _insert(conn, row)
    if cited is not None:
        await record_citation(conn, cited, suppression_id)
    erased: list[UUID] = []
    if request.basis in NO_POINTER_BASES and scope_hash is not None:
        erased = await erase_pointers(conn, scope_hash, suppression_id, actor=request.actor)
    documents = await scope_documents(conn, row)
    summaries = await apply_effect(conn, request.effect, documents)
    await write_audit(
        conn, actor=request.actor, action="suppression.apply", object_kind="suppression", object_id=str(suppression_id),
        new=_audit_value(row, documents, request.reason) | {"pointer": path is not None, "erased": len(erased)},
    )  # fmt: skip
    image = await (await conn.execute(_ROW_IMAGE, [suppression_id])).fetchone()
    assert image is not None  # noqa: S101 -- inserted above
    await save_record(safety, conn, op="suppress", table_name="suppressions", pk=str(suppression_id), image=image[0],
                      upload=Upload.LATER if mirror_later else Upload.NOW)  # fmt: skip
    return Applied(suppression_id, tuple(documents), summaries, path is not None, tuple(erased))


def _audit_value(row: Mapping[str, Any], documents: Sequence[UUID], reason: str | None) -> dict[str, Any]:
    value = {k: row[k] for k in ("scope", "effect", "basis", "request_ref") if row[k] is not None}
    if row["scope_host"]:
        value["host"] = row["scope_host"]
    return value | {"documents": len(documents), "reason": reason}


_ROW_IMAGE = "SELECT to_jsonb(s) FROM suppressions s WHERE suppression_id = %s"  # §3.11.1: the row


async def apply_suppression(conn: AsyncConn, request: Suppression) -> Applied:
    """``write_suppression`` in its own transaction, the rights lock taken exclusively first (the caller's connection
    must be idle)."""
    async with conn.transaction():
        await take_rights_lock(conn, exclusive=True)
        return await write_suppression(conn, request)


# ---------------------------------------------------------------------------------------------------- re-resolution

_RIGHTS_COLUMNS = """
SELECT d.document_id, d.outlet_id, d.url_key, d.url_key_hash, d.status::text AS status, d.ingest_seq,
       d.content_class::text AS content_class, d.teaser_reason::text AS teaser_reason, d.ai_input::text AS ai_input,
       d.ai_input_basis::text AS ai_input_basis, d.blurb_allowed, d.blurb_max_chars, d.rights_signals,
       d.registry_version, d.rights_vid
  FROM documents d WHERE d.document_id = ANY (%s) ORDER BY d.document_id
"""
_REWRITE = """
UPDATE documents SET content_class = %(content_class)s::content_class,
       teaser_reason = %(teaser_reason)s::teaser_reason, ai_input = %(ai_input)s::ai_input_value,
       ai_input_basis = %(ai_input_basis)s::ai_input_basis, blurb_allowed = %(blurb_allowed)s,
       blurb_max_chars = %(blurb_max_chars)s, rights_signals = %(rights_signals)s,
       registry_version = %(registry_version)s, rights_vid = %(rights_vid)s
 WHERE document_id = %(document_id)s
"""


async def fresh_records(
    conn: AsyncConn, documents: Iterable[Mapping[str, Any]], outlet_of: Callable[[Mapping[str, Any]], OutletRights],
    rights_vid: int,
) -> dict[UUID, RightsRecord]:  # fmt: skip
    """Each document resolved afresh (§2.5: "a lift or an audited operator command calls resolve afresh"): its stored
    signals, its outlet now and the active suppressions that cover it; not merged with what it had."""
    out: dict[UUID, RightsRecord] = {}
    for doc in documents:
        stored = record_from_columns(doc)
        covering = await active_suppressions(conn, doc["url_key"], bytes(doc["url_key_hash"]), doc["document_id"])
        out[doc["document_id"]] = resolve(
            outlet_of(doc), stored.rights_signals, rights_vid=rights_vid, suppressions=covering,
            blurb_max_chars=stored.blurb_max_chars,
        )  # fmt: skip
    return out


async def write_records(conn: AsyncConn, records: Mapping[UUID, RightsRecord]) -> int:
    """Rewrite the rights columns, sync the search rows, delete the summaries of the documents now denied. Returns
    the summaries deleted."""
    if not records:
        return 0
    for document_id, record in records.items():
        cols = record.columns()
        await conn.execute(
            _REWRITE, cols | {"rights_signals": Jsonb(cols["rights_signals"]), "document_id": document_id}
        )
    await conn.execute("SELECT sync_search_rows(%s::uuid[])", [list(records)])
    denied = [d for d, r in records.items() if r.ai_input is AiInput.DENY]
    if not denied:
        return 0
    return max((await conn.execute("DELETE FROM summaries WHERE document_id = ANY (%s)", [denied])).rowcount, 0)


# ---------------------------------------------------------------------------------------------------- the lift

_ROWS = "SELECT * FROM suppressions WHERE suppression_id = ANY (%s)"
_LIFTED = "SELECT array_agg(x) FROM suppressions l, unnest(l.lifts) x WHERE l.is_lift AND x = ANY (%s)"
_OUTLETS = """
SELECT o.*, v.loaded_at FROM outlets o JOIN outlet_registry_versions v USING (registry_version)
 WHERE o.outlet_id = ANY (%s)
"""
_RESTORE = """
UPDATE documents d SET status = CASE WHEN v.seq IS NULL THEN 'pending'::doc_status ELSE 'live'::doc_status END,
       ingest_seq = coalesce(v.seq, d.ingest_seq), removed_at = NULL,
       indexed_at = CASE WHEN v.seq IS NULL THEN d.indexed_at ELSE now() END
  FROM unnest(%s::uuid[], %s::bigint[]) AS v (document_id, seq)
 WHERE d.document_id = v.document_id AND d.status = 'removed'
"""
_SCOPE_KEYS = ("scope", "scope_hash", "scope_host", "scope_path_prefix", "effect")  # one scope: the id aside


async def _stays_removed(conn: AsyncConn, doc: Mapping[str, Any], outlet: OutletRights) -> bool:
    """A removed document stays removed while another active ``remove`` covers it or the index axis is denied (the
    outlet row or its own page, §2.5). Read directly, not from the resolver's one ingest decision, which names
    ``crawl_blocked`` first and would hide both (a stored document of a crawl-blocked outlet stays live, §3.5.2)."""
    covering = await active_suppressions(conn, doc["url_key"], bytes(doc["url_key_hash"]), doc["document_id"])
    if any(s.effect is SuppressionEffect.REMOVE for s in covering):
        return True
    return index_optout(outlet, record_from_columns(doc).rights_signals) is not None


async def _lifted_rows(conn: AsyncConn, lifted: Sequence[UUID]) -> list[dict[str, Any]]:
    if not lifted or len(set(lifted)) != len(lifted):
        raise SuppressionError("a lift names one or more distinct suppressions")
    async with conn.cursor(row_factory=dict_row) as cur:
        rows = await (await cur.execute(_ROWS, [list(lifted)])).fetchall()
    found = {r["suppression_id"] for r in rows}
    if missing := [str(x) for x in lifted if x not in found]:
        raise SuppressionError(f"no suppression {', '.join(missing)}")
    if any(r["is_lift"] for r in rows):
        raise SuppressionError("a lift names suppressions, not other lifts")
    already = await (await conn.execute(_LIFTED, [list(lifted)])).fetchone()
    if already and already[0]:
        raise SuppressionError(f"already lifted: {', '.join(str(x) for x in already[0])}")
    if len({tuple(str(r[k]) for k in _SCOPE_KEYS) for r in rows}) != 1:
        raise SuppressionError("one lift names rows of one scope and one effect")
    return rows


async def _lifted_hosts(conn: AsyncConn, row: Mapping[str, Any]) -> list[str]:
    """The host a lifted row covers, for a citation's domain check: its ``scope_host``, or the stored document its
    hash names (a purged one's host is no longer known, and a publisher's citation of it is refused)."""
    if row["scope_host"]:
        return [str(row["scope_host"])]
    found = await (await conn.execute("SELECT url_key FROM documents WHERE url_key_hash = %s",
                                      [row["scope_hash"]])).fetchone()  # fmt: skip
    return [split_url_key(found[0])[0]] if found else []


async def write_lift(
    conn: AsyncConn, lifted: Sequence[UUID], *, actor: str, reason: str | None = None, request_ref: str | None = None,
    received_at: datetime | None = None,
) -> Lifted:  # fmt: skip
    """§2.8 "Lift and put-back" in the caller's transaction, which holds the rights lock exclusively (taken first; the
    clock follows here, then the rows, §3.4's order)."""
    for name, value in (("actor", actor), ("reason", reason), ("request_ref", request_ref)):
        _check_text(value, name)
    if not actor.strip():
        raise SuppressionError("a lift names its actor")
    await _require_exclusive(conn)
    rows = await _lifted_rows(conn, lifted)
    first = rows[0]
    cited = await _cite(conn, request_ref, None, hosts=await _lifted_hosts(conn, first)) if request_ref else None
    row = {k: first[k] for k in (*_SCOPE_KEYS, "scope_document_id", "basis")} | {
        "received_at": received_at, "is_lift": True, "lifts": list(lifted), "request_ref": request_ref,
        "actor": actor, "reason": reason, "origin_path": None, "origin_offset": None, "origin_length": None,
    }  # fmt: skip
    lift_id = await _insert(conn, row)
    if cited is not None:
        await record_citation(conn, cited, lift_id)

    documents = await scope_documents(conn, row)
    async with conn.cursor(row_factory=dict_row) as cur:
        docs = await (await cur.execute(_RIGHTS_COLUMNS, [documents])).fetchall()
        outlets = await (await cur.execute(_OUTLETS, [list({d["outlet_id"] for d in docs})])).fetchall()
    from es.registry.loader import outlet_rights_from_row  # noqa: PLC0415 -- es.registry.loader imports this module

    by_outlet = {o["outlet_id"]: outlet_rights_from_row(o, o["registry_version"], o["loaded_at"]) for o in outlets}
    rights_vid = await ensure_version(conn, RIGHTS_COMPONENT, RIGHTS_VERSION)
    records = await fresh_records(conn, docs, lambda d: by_outlet[d["outlet_id"]], rights_vid)
    removed = [d for d in docs if d["status"] == "removed"]
    back = [d for d in removed if not await _stays_removed(conn, d, by_outlet[d["outlet_id"]])]
    live = [d["document_id"] for d in back if d["ingest_seq"] is not None]
    clock = await take_clock(conn, len(live)) if live else None
    seqs = [clock.take() if clock and d["document_id"] in live else None for d in back]
    await write_records(conn, records)
    if back:
        await conn.execute(_RESTORE, [[d["document_id"] for d in back], seqs])
        await conn.execute("SELECT sync_search_rows(%s::uuid[])", [[d["document_id"] for d in back]])

    putback = await _enqueue_putback(conn, rows)
    await write_audit(
        conn, actor=actor, action="suppression.lift", object_kind="suppression", object_id=str(lift_id),
        new=_audit_value(row, documents, reason) | {"lifts": [str(x) for x in lifted], "restored": len(back),
                                                     "putback": len(putback)},
    )  # fmt: skip
    return Lifted(lift_id, tuple(documents), tuple(d["document_id"] for d in back), tuple(putback))


_STORED = "SELECT EXISTS (SELECT 1 FROM documents WHERE url_key_hash = %s)"


async def _enqueue_putback(conn: AsyncConn, rows: Sequence[Mapping[str, Any]]) -> list[UUID]:
    """A purged document with a pointer returns by the single-record re-ingest of §4.11, one job a lifted row (natural
    key the suppression id, §3.8.1). A document still stored needs none."""
    queued: list[UUID] = []
    for r in rows:
        if r["origin_path"] is None or r["scope_hash"] is None:
            continue
        if not await _fetch_bool(conn, _STORED, [r["scope_hash"]]):
            key = str(r["suppression_id"])
            await enqueue(conn, REINGEST_KIND, key, payload={"suppression_id": key})
            queued.append(r["suppression_id"])
    return queued


async def lift_suppressions(
    conn: AsyncConn, lifted: Sequence[UUID], *, actor: str, reason: str | None = None, request_ref: str | None = None,
    received_at: datetime | None = None,
) -> Lifted:  # fmt: skip
    """``write_lift`` in its own transaction, the rights lock taken exclusively first."""
    async with conn.transaction():
        await take_rights_lock(conn, exclusive=True)
        return await write_lift(
            conn, lifted, actor=actor, reason=reason, request_ref=request_ref, received_at=received_at
        )


# ---------------------------------------------------------------------------------------------------- put-back reads

_STORED_POINTER = """
SELECT f.path, d.origin_offset, d.origin_length, d.document_id FROM documents d
  JOIN ingest_files f ON f.file_id = d.origin_file_id
 WHERE d.url_key_hash = %s AND d.origin_offset IS NOT NULL
"""
_SUPPRESSION_POINTER = """
SELECT origin_path, origin_offset, origin_length, scope_document_id FROM suppressions
 WHERE scope_hash = %s AND origin_path IS NOT NULL
 ORDER BY effective_at DESC, suppression_id DESC LIMIT 1
"""


async def putback_location(conn: AsyncConn, url_key_hash: bytes) -> Location | None:
    """§4.11's single-record location: a stored document's ``documents.origin_*``; a removed and purged one's
    ``suppressions.origin_*`` (the newest row that kept it); None without a pointer (an Episteme document, a privacy
    request or legal order, a host scope), which is never put back."""
    row = await (await conn.execute(_STORED_POINTER, [url_key_hash])).fetchone()
    if row is not None:
        return Location(row[0], int(row[1]), row[2], True, row[3])
    row = await (await conn.execute(_SUPPRESSION_POINTER, [url_key_hash])).fetchone()
    if row is not None:
        return Location(row[0], int(row[1]), row[2], False, row[3])
    return None
