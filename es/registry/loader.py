"""The registry load (spec Part 02 §2.4 "Loading" step 3, Part 03 §3.5.2; REQ-A2-01, REQ-A2-07, REQ-B2-13, REQ-C1-10).

One transaction, which takes the rights lock exclusively first (§2.8), then:

1. refuses a loosening row (``es.registry.data.check_no_loosening``) against the stored outlets, read under the lock;
2. inserts the ``outlet_registry_versions`` row (number, SHA-256, row count) and registers the suffix-list snapshot
   and the rules version in ``pipeline_versions``;
3. upserts ``outlets`` by ``domain``. ``crawl_blocked``, ``blurb_off`` and ``summary_disabled`` are set by a load but
   never cleared: only the audited ``outlet flag`` command (M1.3) clears one, because an operator may have set it on a
   publisher's request (O1);
4. for every outlet the version tightens (``metadata_only``, ``crawl_blocked``, ``summary_disabled``, ``blurb_off``,
   ``in_scope = false``) re-resolves its stored documents through the resolver (most restrictive with what they had,
   so nothing loosens), runs ``sync_search_rows`` over them and deletes their summaries. The documents stay listable:
   their ``status`` is untouched;
5. writes one ``audit_log`` row per inserted or changed outlet;
6. for every stored outlet the version newly opts out of the index (a ``Content-Signal`` ``search=no`` or ``index=no``
   on its row, or an RSL term denying it), writes a host-scope ``remove`` suppression, basis ``signal_optout``, through
   ``es.db.suppressions.write_suppression`` under the same lock: its stored documents are ``removed`` in this
   transaction and purged within 24 h by ``purge_removed`` (§2.5, §2.8; REQ-B2-12; D-M0.4-1). The row stays until an
   operator lifts it (§2.8 "Automatic rows").

From M4c, step 4 also saves one ``restrict_outlet`` safety record per tightened outlet (M4c.5a). Loading a version
already stored with the same SHA-256 changes nothing; a different file under a stored number, or a number below the
newest stored one, is refused.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from es import ids
from es.db.audit import write_audit
from es.db.rights_lock import take_rights_lock
from es.db.versions import ensure_version
from es.domain.rights import RightsClass, SuppressionBasis, SuppressionEffect
from es.ingest.rights import (
    RIGHTS_COMPONENT,
    RIGHTS_VERSION,
    OutletRights,
    index_optout,
    merge,
    record_from_columns,
    resolve,
)
from es.registry.data import (
    CurrentOutlet,
    OutletScope,
    RegistryFile,
    RegistryRefusedError,
    Row,
    check_no_loosening,
)
from es.registry.hosts import PSL_COMPONENT, psl_snapshot_version
from es.shell.safety import JOURNAL, SafetyRecords, save_record

__all__ = ["LoadResult", "load_registry", "outlet_rights_from_row", "registry_loaded", "reresolve_outlet", "summary"]

type AsyncConn = psycopg.AsyncConnection[Any]

# The outlets columns a registry row sets, besides the flags.
_MAPPED = (
    "name",
    "scope",
    "language",
    "in_scope",
    "exclusion_reason",
    "entry_source",
    "rights_class",
    "rights_evidence",
    "robots_state",
    "robots_checked_at",
    "ccbot_disallowed",
    "ai_crawlers_disallowed",
    "content_signal",
    "rsl_license",
)
_FLAGS = ("crawl_blocked", "blurb_off", "summary_disabled")
# Part 02 §2.9's audit table (M4b.4): `outlet.rights` for an outlet whose in_scope, rights_class or a flag changed (a
# new outlet included); `registry.update` for one whose other columns changed; one `registry.load` per version.
_RIGHTS_KEYS = frozenset({"in_scope", "rights_class", *_FLAGS})


@dataclass
class LoadResult:
    version: int
    already_loaded: bool = False
    inserted: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    tightened: list[str] = field(default_factory=list)
    documents_reresolved: int = 0
    summaries_deleted: int = 0
    opted_out: list[str] = field(default_factory=list)
    documents_removed: int = 0


def _row_values(row: Row, current: Mapping[str, Any] | None) -> dict[str, Any]:
    values: dict[str, Any] = {
        "name": row.name,
        "scope": row.scope.value,
        "language": row.language,
        "in_scope": row.in_scope,
        "exclusion_reason": row.exclusion_reason,
        "entry_source": row.entry_source,
        "rights_class": row.rights_class.value,
        "rights_evidence": row.rights_evidence,
        "robots_state": row.robots_state,
        "robots_checked_at": row.robots_checked_at,
        "ccbot_disallowed": row.ccbot_disallowed,
        "ai_crawlers_disallowed": list(row.ai_crawlers_disallowed),
        "content_signal": row.content_signal,
        "rsl_license": row.rsl_license,
    }
    # The flag rule: a load sets a flag (crawl_blocked from ccbot_disallowed = yes) and never clears one.
    prev = current or {}
    values["crawl_blocked"] = bool(prev.get("crawl_blocked")) or row.crawl_blocked
    values["blurb_off"] = bool(prev.get("blurb_off"))
    values["summary_disabled"] = bool(prev.get("summary_disabled"))
    return values


def _tightens(old: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
    return (
        (old["rights_class"] == RightsClass.LLM_INPUT_OK and new["rights_class"] == RightsClass.METADATA_ONLY)
        or any(new[f] and not old[f] for f in _FLAGS)
        or (old["in_scope"] and not new["in_scope"])
    )


def _tightened_columns(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """The columns ``_tightens`` saw tighten, at their new values (the ``restrict_outlet`` image, §3.11.1)."""
    columns: dict[str, Any] = {f: True for f in _FLAGS if new[f] and not old[f]}
    if old["rights_class"] == RightsClass.LLM_INPUT_OK and new["rights_class"] == RightsClass.METADATA_ONLY:
        columns["rights_class"] = str(RightsClass.METADATA_ONLY)
    if old["in_scope"] and not new["in_scope"]:
        columns["in_scope"] = False
    return columns


def _jsonable(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _diff(old: Mapping[str, Any] | None, new: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    keys = [k for k in (*_MAPPED, *_FLAGS) if old is None or old[k] != new[k]]
    before = {} if old is None else {k: _jsonable(old[k]) for k in keys}
    return before, {k: _jsonable(new[k]) for k in keys}


_UPSERT = """
INSERT INTO outlets (outlet_id, registry_version, domain, source_key, name, scope, language, in_scope, exclusion_reason,
                     entry_source, rights_class, rights_evidence, robots_state, robots_checked_at, ccbot_disallowed,
                     ai_crawlers_disallowed, content_signal, rsl_license, crawl_blocked, blurb_off, summary_disabled)
VALUES (%(outlet_id)s, %(registry_version)s, %(domain)s, 'domain:' || %(domain)s, %(name)s, %(scope)s::outlet_scope,
        %(language)s, %(in_scope)s, %(exclusion_reason)s, %(entry_source)s, %(rights_class)s::rights_class,
        %(rights_evidence)s, %(robots_state)s, %(robots_checked_at)s, %(ccbot_disallowed)s, %(ai_crawlers_disallowed)s,
        %(content_signal)s, %(rsl_license)s, %(crawl_blocked)s, %(blurb_off)s, %(summary_disabled)s)
ON CONFLICT (domain) DO UPDATE SET
  registry_version = excluded.registry_version, name = excluded.name, scope = excluded.scope,
  language = excluded.language, in_scope = excluded.in_scope, exclusion_reason = excluded.exclusion_reason,
  entry_source = excluded.entry_source, rights_class = excluded.rights_class,
  rights_evidence = excluded.rights_evidence, robots_state = excluded.robots_state,
  robots_checked_at = excluded.robots_checked_at, ccbot_disallowed = excluded.ccbot_disallowed,
  ai_crawlers_disallowed = excluded.ai_crawlers_disallowed, content_signal = excluded.content_signal,
  rsl_license = excluded.rsl_license, crawl_blocked = excluded.crawl_blocked, blurb_off = excluded.blurb_off,
  summary_disabled = excluded.summary_disabled,
  updated_at = CASE WHEN (outlets.name, outlets.scope, outlets.language, outlets.in_scope, outlets.exclusion_reason,
                          outlets.entry_source, outlets.rights_class, outlets.rights_evidence, outlets.robots_state,
                          outlets.robots_checked_at, outlets.ccbot_disallowed, outlets.ai_crawlers_disallowed,
                          outlets.content_signal, outlets.rsl_license, outlets.crawl_blocked, outlets.blurb_off,
                          outlets.summary_disabled)
                         IS DISTINCT FROM
                         (excluded.name, excluded.scope, excluded.language, excluded.in_scope,
                          excluded.exclusion_reason, excluded.entry_source, excluded.rights_class,
                          excluded.rights_evidence, excluded.robots_state, excluded.robots_checked_at,
                          excluded.ccbot_disallowed, excluded.ai_crawlers_disallowed, excluded.content_signal,
                          excluded.rsl_license, excluded.crawl_blocked, excluded.blurb_off, excluded.summary_disabled)
                    THEN now() ELSE outlets.updated_at END
"""

# Enum columns read back as text (psycopg loads an unregistered enum as str).
_SELECT_OUTLETS = f"SELECT outlet_id, domain, {', '.join(_MAPPED)}, {', '.join(_FLAGS)} FROM outlets"  # noqa: S608
_CURRENT = _SELECT_OUTLETS + " ORDER BY domain FOR UPDATE"


def outlet_rights_from_row(row: Mapping[str, Any], registry_version: int, loaded_at: datetime) -> OutletRights:
    """The resolver's view of a stored ``outlets`` row (its flags as stored, which an audited command may have set)."""
    file_row = Row(
        domain=row["domain"],
        name=row["name"],
        scope=OutletScope(row["scope"]),
        language=row["language"],
        in_scope=row["in_scope"],
        exclusion_reason=row["exclusion_reason"],
        entry_source=row["entry_source"],
        explicit_class=RightsClass(row["rights_class"]),
        rights_evidence=row["rights_evidence"],
        robots_state=row["robots_state"],
        robots_checked_at=row["robots_checked_at"],
        ccbot_disallowed=row["ccbot_disallowed"],
        ai_crawlers_disallowed=tuple(row["ai_crawlers_disallowed"] or ()),
        content_signal=row["content_signal"],
        rsl_license=row["rsl_license"],
    )
    return file_row.outlet_rights(
        registry_version,
        loaded_at,
        crawl_blocked=bool(row["crawl_blocked"]),
        summary_disabled=bool(row["summary_disabled"]),
        blurb_off=bool(row["blurb_off"]),
    )


_DOCUMENTS = """
SELECT document_id, content_class::text AS content_class, teaser_reason::text AS teaser_reason,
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


async def reresolve_outlet(conn: AsyncConn, outlet: OutletRights, outlet_id: UUID, rights_vid: int) -> tuple[int, int]:
    """Re-resolve every stored document of one outlet from its stored signals and the outlet row now (most restrictive
    with what it had), sync its search rows and delete its summaries. The caller holds the rights lock exclusively.
    Returns (documents re-resolved, summaries deleted)."""
    async with conn.cursor(row_factory=dict_row) as cur:
        docs = await (await cur.execute(_DOCUMENTS, [outlet_id])).fetchall()
    ids_: list[UUID] = []
    for doc in docs:
        stored = record_from_columns(doc)
        fresh = resolve(outlet, stored.rights_signals, rights_vid=rights_vid, blurb_max_chars=stored.blurb_max_chars)
        new = merge(stored, fresh)
        # The record now resolves against this registry version and these rules (a replay at them reproduces it).
        cols = new.columns() | {"registry_version": outlet.registry_version, "rights_vid": rights_vid}
        cols["rights_signals"] = Jsonb(cols["rights_signals"])
        await conn.execute(_REWRITE, cols | {"document_id": doc["document_id"]})
        ids_.append(doc["document_id"])
    if not ids_:
        return 0, 0
    await conn.execute("SELECT sync_search_rows(%s)", [ids_])
    cur2 = await conn.execute("DELETE FROM summaries WHERE document_id = ANY (%s)", [ids_])
    return len(ids_), cur2.rowcount


async def load_registry(
    conn: AsyncConn, registry: RegistryFile, *, actor: str, note: str | None = None, safety: SafetyRecords = JOURNAL
) -> LoadResult:
    """Load one registry version in one transaction (the caller's connection must be idle: this opens it). Each
    tightened outlet saves its ``restrict_outlet`` safety record, and each opt-out its ``suppress`` record (Part 03
    §3.5.2, §3.11.1); a failed upload rolls the whole load back."""
    result = LoadResult(registry.version)
    async with conn.transaction():
        await take_rights_lock(conn, exclusive=True)
        stored = await (
            await conn.execute(
                "SELECT registry_version, file_sha256 FROM outlet_registry_versions ORDER BY registry_version"
            )
        ).fetchall()
        known = {int(v): bytes(sha) for v, sha in stored}
        if registry.version in known:
            if known[registry.version] == registry.sha256:
                result.already_loaded = True
                return result
            raise RegistryRefusedError([f"version {registry.version} is stored with a different SHA-256"])
        if known and registry.version < max(known):
            raise RegistryRefusedError([f"version {registry.version} is older than stored version {max(known)}"])

        async with conn.cursor(row_factory=dict_row) as cur:
            current = {r["domain"]: r for r in await (await cur.execute(_CURRENT)).fetchall()}
        check_no_loosening(
            {d: CurrentOutlet(d, RightsClass(r["rights_class"]), bool(r["in_scope"])) for d, r in current.items()},
            registry,
        )

        version_row = await (
            await conn.execute(
                "INSERT INTO outlet_registry_versions (registry_version, file_sha256, row_count, note) "
                "VALUES (%s, %s, %s, %s) RETURNING loaded_at",
                [registry.version, registry.sha256, len(registry.rows), note],
            )
        ).fetchone()
        if version_row is None:  # pragma: no cover - RETURNING of a successful INSERT always has a row
            raise RuntimeError("outlet_registry_versions insert returned no row")
        loaded_at: datetime = version_row[0]
        await ensure_version(conn, PSL_COMPONENT, psl_snapshot_version())
        rights_vid = await ensure_version(conn, RIGHTS_COMPONENT, RIGHTS_VERSION)

        tightened: list[tuple[str, UUID, dict[str, Any]]] = []
        for row in registry.rows:
            old = current.get(row.domain)
            new = _row_values(row, old)
            outlet_id = old["outlet_id"] if old else ids.outlet_id(row.domain)
            await conn.execute(
                _UPSERT,
                new | {"outlet_id": outlet_id, "registry_version": registry.version, "domain": row.domain},
            )
            before, after = _diff(old, new)
            if old is None:
                result.inserted.append(row.domain)
            elif after:
                result.changed.append(row.domain)
            if old is None or after:
                await write_audit(
                    conn,
                    actor=actor,
                    action="outlet.rights" if old is None or _RIGHTS_KEYS & after.keys() else "registry.update",
                    object_kind="outlet",
                    object_id=row.domain,
                    old=before or None,
                    new=after | {"registry_version": registry.version},
                )
            if old is not None and _tightens(old, new):
                result.tightened.append(row.domain)
                tightened.append((row.domain, outlet_id, _tightened_columns(old, new)))
            if old is not None and _opts_out(new | {"domain": row.domain}) and not _opts_out(old):
                result.opted_out.append(row.domain)

        if tightened:
            async with conn.cursor(row_factory=dict_row) as cur:
                rows = await (
                    await cur.execute(_SELECT_OUTLETS + " WHERE outlet_id = ANY (%s)", [[o for _, o, _ in tightened]])
                ).fetchall()
            by_id = {r["outlet_id"]: r for r in rows}
            for domain, outlet_id, columns in tightened:
                outlet = outlet_rights_from_row(by_id[outlet_id], registry.version, loaded_at)
                n_docs, n_summaries = await reresolve_outlet(conn, outlet, outlet_id, rights_vid)
                image = {"outlet_id": str(outlet_id), "domain": domain, "columns": columns}
                await save_record(safety, conn, op="restrict_outlet", table_name="outlets", pk=str(outlet_id),
                                  image=image)  # fmt: skip
                result.documents_reresolved += n_docs
                result.summaries_deleted += n_summaries
        result.documents_removed = await _remove_opted_out(conn, result.opted_out, registry.version, actor, safety)
        await write_audit(
            conn, actor=actor, action="registry.load", object_kind="registry_version", object_id=str(registry.version),
            new={"rows": len(registry.rows), "inserted": len(result.inserted), "changed": len(result.changed),
                 "tightened": len(result.tightened), "note": note},
        )  # fmt: skip
    return result


async def registry_loaded(conn: AsyncConn) -> bool:
    """Whether any registry version is stored (§2.4 "The operator's load"; Q-110). While none is, no file is read and
    the backfill commands refuse: the host match would find no outlet, so every capture would be unlisted."""
    row = await (await conn.execute("SELECT EXISTS (SELECT FROM outlet_registry_versions)")).fetchone()
    return bool(row and row[0])


def _opts_out(row: Mapping[str, Any]) -> bool:
    """The row's registry evidence denies the index axis (``search=no``, ``index=no``; §2.5)."""
    return index_optout(outlet_rights_from_row(row, 0, datetime.min.replace(tzinfo=UTC)), ()) is not None


async def _remove_opted_out(
    conn: AsyncConn, domains: Sequence[str], version: int, actor: str, safety: SafetyRecords
) -> int:
    """Step 6: one host-scope ``signal_optout`` ``remove`` per outlet the version newly opts out; returns the stored
    documents it removed."""
    from es.db.suppressions import Scope, Suppression, write_suppression  # noqa: PLC0415 -- it imports this module

    removed = 0
    for domain in domains:
        request = Suppression(
            Scope.host(domain), SuppressionEffect.REMOVE, SuppressionBasis.SIGNAL_OPTOUT, actor,
            reason=f"registry version {version}: Content-Signal search=no or index=no",
        )  # fmt: skip
        removed += len((await write_suppression(conn, request, safety=safety)).documents)
    return removed


def summary(result: LoadResult) -> Sequence[str]:
    """One line per fact, for the operator command's output."""
    if result.already_loaded:
        return [f"registry version {result.version}: already loaded, nothing changed"]
    return [
        f"registry version {result.version}: {len(result.inserted)} inserted, {len(result.changed)} changed, "
        f"{len(result.tightened)} tightened",
        f"documents re-resolved: {result.documents_reresolved}; summaries deleted: {result.summaries_deleted}",
        f"opted out of the index: {len(result.opted_out)}; documents removed: {result.documents_removed}",
    ]
