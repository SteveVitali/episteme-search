"""P1 to P5: one batch of observations into the store, in one fenced transaction (spec Part 04 §4.2, §4.9, §4.11,
§4.13; Part 03 §3.3, §3.4, §3.5.1; REQ-C3-01, REQ-C3-16, REQ-A1-05, REQ-C1-05, REQ-B2-41, REQ-C3-14; ADR-009).

``prepare`` runs before the transaction and is pure: P1's identity (M0.7's canonicalizer) and P4's fingerprints
(M0.7's ``sketch_text``: the transient body, or title plus description for a guard-failed or bodiless capture).
``write_batch`` is §4.13's batch transaction, in its order:

1. the fence (the caller's ``FencedStep``); the rights lock, then the outlets' flags and the active suppressions
   re-read, so P2 and P3 decide on what they say now. The lock is **shared**, or **exclusive** when the batch may write
   a suppression (§2.8: such a transaction takes it exclusively, first): it carries a tombstone, or a capture whose own
   signals say ``search=no`` or ``index=no`` (M1.7b; ADR-022);
2. the clock (§3.4's one order: fence, rights, clock, rows), ``n`` values for the stored live or pending documents
   the batch may republish (an upper bound; unused values are allowed); taken even for 0, so ladders run one at a
   time;
3. the unit's ``ingest_files`` row (its committed ``resume_offset`` is the first unapplied source sequence: an
   observation below it is dropped), then each observation in source order: P2 (M0.5's admission), P3 (M0.4's
   resolver over the page signals and the adapter's block, most restrictive), then by ``url_key_hash``: a new
   document (§3.5.1's first transition: ``documents``, ``document_texts`` for full text only, ``search_text``,
   ``search_docs`` unlisted), then P4's ladder; a stored one is rung 0 (M0.7's classifier; a later material capture
   replaces text, fields, fingerprints, ``origin_*`` and ``crawled_at``, rebuilds ``search_text``, deletes the summary
   and clears the vector), or the §3.3 merge when an Episteme observation meets a CC-NEWS document. A stored document
   whose capture opts out of the index gets §2.8's automatic ``remove`` (basis ``signal_optout``, actor
   ``system:ingest``), and a tombstone (§4.2) a ``remove`` with the source's stated basis, both through
   ``es.db.suppressions.write_suppression``, in source order with the observations;
4. ``embed`` jobs for the documents that need a vector, at most 128 each, in ``first_seen_at`` order; the counters
   added to the file's (never replaced); the resume offset; at the unit's end the state and its cursor.

Rights never loosen: a stored record and a new one combine through ``rights.merge``. Nothing here logs a body, and no
HTML or WARC byte reaches the database (the adapter hands over text; §4.11). A single-record unit (put-back, §4.11)
applies its one record whatever the file's resume point, keeps the document id it names, and leaves the file's row,
counters and cursor as they are.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
import tldextract
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from es import ids
from es.config.dedup import DedupConfig
from es.db.dedup import LadderDocument, recapture_reference, register_dedup_vid, run_ladder
from es.db.rights_lock import take_rights_lock
from es.db.suppressions import (
    ACTIVE,
    ACTIVE_SUPPRESSIONS,
    SYSTEM_INGEST,
    Scope,
    Suppression,
    active_suppressions,
    write_suppression,
)
from es.db.versions import ensure_version
from es.domain.observation import Observation, Tombstone
from es.domain.rights import AiInput, ContentClass, SuppressionBasis, SuppressionEffect
from es.extract.client import register_extraction_vid
from es.ingest.admission import Candidate, Reason, WindowBounds, first_failure, window_bounds
from es.ingest.canon import CanonError, Identity, UrlCanonicalizer, register_url_canon_vid
from es.ingest.counters import Counts
from es.ingest.dedup import Fingerprints, RecaptureAction, classify_recapture, fingerprints, sketch_text
from es.ingest.publish import Clock, publish, take_clock
from es.ingest.rights import (
    RIGHTS_COMPONENT,
    RIGHTS_VERSION,
    ActiveSuppression,
    OutletRights,
    RightsRecord,
    adapter_signals,
    merge,
    page_index_optout,
    record_from_columns,
    resolve,
)
from es.ingest.signals import Kind
from es.ingest.texts import TSVECTOR_SQL, DocumentText, lexical_parts
from es.obs.metrics import METRICS
from es.registry.hosts import HostMatcher, psl_extractor
from es.registry.loader import outlet_rights_from_row
from es.sources.port import Checkpoint, RecordPointer, cursor_advances
from es.worker.queue import FencedStep, LockStage, enqueue_embed

__all__ = [
    "ACTIVE_SUPPRESSIONS",
    "EMBED_BATCH",
    "REKEYED_METRIC",
    "TOMBSTONE_METRIC",
    "TOMBSTONE_REASON",
    "BatchResult",
    "Outlet",
    "Pipeline",
    "Prepared",
    "Unit",
    "prepare",
    "read_outlets",
    "write_batch",
]

log = logging.getLogger(__name__)

type AsyncConn = psycopg.AsyncConnection[Any]

EMBED_BATCH = 128  # §4.12: embed jobs of 128 documents at most
EPISTEME_EXTRACTION = "episteme-supplied/1"  # adapter 2's text is Episteme's extraction, recorded under this version
REKEYED_METRIC = "episteme_url_key_changed"
METRICS.declare(REKEYED_METRIC, "Episteme observations set aside: their id is stored under another url_key (D-M0.8-4)")
TOMBSTONE_METRIC = "tombstones_applied"
METRICS.declare(TOMBSTONE_METRIC, "source tombstones written as remove suppressions (Part 04 §4.2)")
UNSUPPRESSED_EVENT = "ingest_optout_unsuppressed"


@dataclass
class Pipeline:
    """What every batch shares: the canonicalizer, the ladder's configuration, the host matcher's suffix list and the
    window reader (``admission.window_bounds`` in production)."""

    canonicalizer: UrlCanonicalizer
    dedup: DedupConfig
    suffixes: tldextract.TLDExtract | None = None
    window: Callable[[AsyncConn], Awaitable[WindowBounds]] = window_bounds
    _vids: dict[tuple[str, str], int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.suffixes is None:
            self.suffixes = psl_extractor()

    async def vid(self, conn: AsyncConn, component: str, version: str) -> int:
        key = (component, version)
        if key not in self._vids:
            if component == "url_canon":
                self._vids[key] = await register_url_canon_vid(conn, version)
            elif component == "extraction":
                self._vids[key] = await register_extraction_vid(conn, version)
            elif component == "dedup":
                self._vids[key] = await register_dedup_vid(conn, self.dedup)
            else:
                self._vids[key] = await ensure_version(conn, component, version)
        return self._vids[key]


@dataclass(frozen=True)
class Unit:
    """The unit a batch belongs to: its ``ingest_files`` row (both adapters keep one), adapter, scope, the cursor its
    last batch commits and the priority its ``embed`` jobs inherit (§4.2). ``single_record`` is put-back's one record
    (§4.11), which may carry the ``document_id`` the removed document had."""

    file_id: int
    adapter_id: int
    scope: str
    cursor_after: Mapping[str, Any]
    priority: int = 100
    single_record: bool = False
    document_id: UUID | None = None
    counted_through: int = 0  # a rerun's counted prefix: its batches up to here were counted before (D-M0.8-5)
    counted_etag: str | None = None  # the object the failed run read; another object starts its counters afresh


@dataclass(frozen=True)
class Prepared:
    observation: Observation
    identity: Identity
    fingerprints: Fingerprints
    word_count: int
    guard_failed: bool


@dataclass
class BatchResult:
    counts: Counts
    inserted: list[UUID] = field(default_factory=list)
    embed_jobs: list[str] = field(default_factory=list)
    dropped: int = 0


def prepare(pipeline: Pipeline, observations: Sequence[Observation], counts: Counts) -> list[Prepared]:
    """P1 and P4's pure half. A URL that does not canonicalize yields no document (counted ``parse_fail``)."""
    out: list[Prepared] = []
    for obs in observations:
        try:
            identity = pipeline.canonicalizer.identity(obs.fetched_url, obs.canonical_url)
        except CanonError:
            counts.add({"parse_fail": 1})
            continue
        guard_failed = any(s.kind == Kind.EXTRACTION_GUARD for s in obs.page_signals)
        text = sketch_text(obs.body_text, obs.title, obs.description, guard_failed=guard_failed)
        fp = fingerprints(text, pipeline.dedup, minhash=pipeline.dedup.rung3_enabled and obs.body_text is not None)
        words = len(obs.body_text.split()) if obs.body_text else 0
        out.append(Prepared(obs, identity, fp, words, guard_failed))
    return sorted(out, key=lambda p: p.observation.origin.source_seq)


# ---------------------------------------------------------------------------------------------------------- reads

_OUTLETS = """
SELECT o.*, v.loaded_at FROM outlets o JOIN outlet_registry_versions v USING (registry_version)
"""

_STORED = """
SELECT document_id, adapter_id, status::text AS status, origin_file_id, origin_offset, origin_version, crawled_at,
       first_seen_at, syndication_group_id, is_group_canonical, content_class::text AS content_class,
       teaser_reason::text AS teaser_reason, ai_input::text AS ai_input, ai_input_basis::text AS ai_input_basis,
       blurb_allowed, blurb_max_chars, rights_signals, registry_version, rights_vid
  FROM documents WHERE url_key_hash = %s FOR UPDATE
"""


@dataclass(frozen=True)
class Outlet:
    outlet_id: UUID
    rights: OutletRights
    episteme_source_id: UUID | None


async def read_outlets(conn: AsyncConn) -> dict[str, Outlet]:
    """Every stored outlet by domain, with its flags as stored now."""
    async with conn.cursor(row_factory=dict_row) as cur:
        rows = await (await cur.execute(_OUTLETS)).fetchall()
    return {
        r["domain"]: Outlet(
            r["outlet_id"], outlet_rights_from_row(r, r["registry_version"], r["loaded_at"]), r["episteme_source_id"]
        )
        for r in rows
    }


async def _suppressions(conn: AsyncConn, p: Prepared, document_id: UUID | None) -> list[ActiveSuppression]:
    canon = p.identity.canonical
    return await active_suppressions(conn, canon.url_key, canon.url_key_hash, document_id)


def _outlet_for(
    unit: Unit, obs: Observation, outlets: Mapping[str, Outlet], matcher: HostMatcher[Outlet]
) -> Outlet | None:
    """CC-NEWS: the host match of §4.5. Episteme: the outlet whose ``episteme_source_id`` is the unit's scope (a
    per-source scope, E-1 absent), else the host match (§4.2 P2)."""
    if unit.adapter_id == 2:
        for outlet in outlets.values():
            if outlet.episteme_source_id is not None and str(outlet.episteme_source_id) == unit.scope:
                return outlet
    return matcher.match(obs.host)


# ---------------------------------------------------------------------------------------------------------- writes

_INSERT = """
INSERT INTO documents (
  published_at, crawled_at, first_seen_at, modified_at, simhash64, origin_offset, document_id, outlet_id,
  syndication_group_id, is_group_canonical, origin_record_id, origin_file_id, origin_length, origin_version,
  registry_version, word_count, content_class, teaser_reason, ai_input, ai_input_basis, published_at_basis,
  adapter_id, url_canon_vid, extraction_vid, rights_vid, blurb_max_chars, blurb_allowed, body_sha256, url_key_hash,
  url_key, url, fetched_url, title, authors, section, language, publisher_description, rights_signals)
VALUES (
  %(published_at)s, %(crawled_at)s, %(first_seen_at)s, %(modified_at)s, %(simhash64)s, %(origin_offset)s, %(id)s,
  %(outlet_id)s, %(group)s, %(is_group_canonical)s, %(origin_record_id)s, %(origin_file_id)s, %(origin_length)s,
  %(origin_version)s, %(registry_version)s, %(word_count)s, %(content_class)s, %(teaser_reason)s, %(ai_input)s,
  %(ai_input_basis)s, %(published_at_basis)s, %(adapter_id)s, %(url_canon_vid)s, %(extraction_vid)s, %(rights_vid)s,
  %(blurb_max_chars)s, %(blurb_allowed)s, %(body_sha256)s, %(url_key_hash)s, %(url_key)s, %(url)s, %(fetched_url)s,
  %(title)s, %(authors)s, %(section)s, %(language)s, %(publisher_description)s, %(rights_signals)s)
ON CONFLICT (url_key_hash) DO NOTHING
"""

# The columns a material recapture replaces (§4.9): text, fields, fingerprints, origin_* and crawled_at.
_REPLACE = """
UPDATE documents SET
  published_at = %(published_at)s, crawled_at = %(crawled_at)s, first_seen_at = %(first_seen_at)s,
  modified_at = %(modified_at)s, simhash64 = %(simhash64)s, origin_offset = %(origin_offset)s,
  origin_record_id = %(origin_record_id)s, origin_file_id = %(origin_file_id)s, origin_length = %(origin_length)s,
  origin_version = %(origin_version)s, registry_version = %(registry_version)s, word_count = %(word_count)s,
  content_class = %(content_class)s, teaser_reason = %(teaser_reason)s, ai_input = %(ai_input)s,
  ai_input_basis = %(ai_input_basis)s, published_at_basis = %(published_at_basis)s,
  url_canon_vid = %(url_canon_vid)s, extraction_vid = %(extraction_vid)s, rights_vid = %(rights_vid)s,
  blurb_max_chars = %(blurb_max_chars)s, blurb_allowed = %(blurb_allowed)s, body_sha256 = %(body_sha256)s,
  url = %(url)s, fetched_url = %(fetched_url)s, title = %(title)s, authors = %(authors)s, section = %(section)s,
  language = %(language)s, publisher_description = %(publisher_description)s, rights_signals = %(rights_signals)s
WHERE document_id = %(id)s
"""

_RIGHTS = """
UPDATE documents SET content_class = %(content_class)s, teaser_reason = %(teaser_reason)s, ai_input = %(ai_input)s,
  ai_input_basis = %(ai_input_basis)s, blurb_max_chars = %(blurb_max_chars)s, blurb_allowed = %(blurb_allowed)s,
  rights_signals = %(rights_signals)s, registry_version = %(registry_version)s, rights_vid = %(rights_vid)s,
  first_seen_at = %(first_seen_at)s
WHERE document_id = %(id)s
"""

_SEARCH_TEXT = f"""
INSERT INTO search_text (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, tsv_head, tsv)
SELECT d.published_at, d.document_id, d.outlet_id, d.syndication_group_id, d.is_group_canonical,
       {TSVECTOR_SQL}, {TSVECTOR_SQL}
  FROM documents d WHERE d.document_id = %s
ON CONFLICT (document_id) DO UPDATE SET tsv_head = excluded.tsv_head, tsv = excluded.tsv
"""  # noqa: S608 -- TSVECTOR_SQL is a constant of bind placeholders

_SEARCH_DOCS = """
INSERT INTO search_docs (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, ai_input,
                         teaser_only)
SELECT published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, ai_input = 'allow',
       content_class = 'teaser_only'
  FROM documents WHERE document_id = %s
ON CONFLICT (document_id) DO UPDATE SET space_id = NULL, code = NULL
"""


@dataclass
class _Batch:
    pipeline: Pipeline
    unit: Unit
    step: FencedStep
    bounds: WindowBounds
    clock: Clock
    checkpoint: Checkpoint
    outlets: Mapping[str, Outlet]
    matcher: HostMatcher[Outlet]
    result: BatchResult
    rights_vid: int
    extraction_vid: int
    exclusive: bool = False  # the rights lock is held exclusively: the batch may write a suppression
    needs_vector: list[UUID] = field(default_factory=list)
    republish: list[UUID] = field(default_factory=list)

    @property
    def conn(self) -> AsyncConn:
        return self.step.conn

    def text_of(self, p: Prepared, record: RightsRecord) -> DocumentText:
        teaser = record.content_class is ContentClass.TEASER_ONLY
        body = None if teaser else p.observation.body_text
        return DocumentText(p.observation.title, p.observation.description, body, teaser)

    async def columns(
        self, p: Prepared, record: RightsRecord, outlet: Outlet, first_seen_at: datetime
    ) -> dict[str, Any]:
        obs, canon = p.observation, p.identity.canonical
        pointer = self.checkpoint.records.get(obs.origin.source_seq)
        cc_news = obs.origin.adapter_id == 1
        cols = record.columns()
        return cols | {
            "rights_signals": Jsonb(cols["rights_signals"]),
            "published_at": obs.published_at or obs.crawled_at,
            "crawled_at": obs.crawled_at,
            "first_seen_at": first_seen_at,
            "modified_at": obs.modified_at,
            "simhash64": p.fingerprints.simhash64,
            "body_sha256": p.fingerprints.body_sha256,
            "origin_offset": obs.origin.origin_ref[1] if cc_news else None,
            "origin_file_id": self.unit.file_id if cc_news else None,
            "origin_length": pointer.length if isinstance(pointer, RecordPointer) else None,
            "origin_record_id": _record_uuid(pointer.record_id) if isinstance(pointer, RecordPointer) else None,
            "origin_version": None if cc_news else obs.origin.origin_ref[1],
            "outlet_id": outlet.outlet_id,
            "word_count": p.word_count,
            "published_at_basis": obs.published_at_basis,
            "adapter_id": obs.origin.adapter_id,
            "url_canon_vid": await self.pipeline.vid(self.conn, "url_canon", canon.version),
            "extraction_vid": self.extraction_vid,
            "url_key_hash": canon.url_key_hash,
            "url_key": canon.url_key,
            "url": canon.url,
            "fetched_url": obs.fetched_url,
            "title": obs.title,
            "authors": list(obs.authors),
            "section": obs.section,
            "language": obs.language,
            "publisher_description": obs.description,
        }

    async def write_texts(self, document_id: UUID, text: DocumentText) -> None:
        """``document_texts`` for full text only (Q-33), ``search_text`` from the shared builders, ``search_docs``
        unlisted and without a vector."""
        conn = self.conn
        if text.body is not None:
            await conn.execute(
                "INSERT INTO document_texts (document_id, body) VALUES (%s, %s) "
                "ON CONFLICT (document_id) DO UPDATE SET body = excluded.body",
                [document_id, text.body],
            )
        else:
            await conn.execute("DELETE FROM document_texts WHERE document_id = %s", [document_id])
        head, full = lexical_parts(text, head=True), lexical_parts(text, head=False)
        await conn.execute(_SEARCH_TEXT, [*head.params(), *full.params(), document_id])
        await conn.execute(_SEARCH_DOCS, [document_id])
        self.needs_vector.append(document_id)


def _record_uuid(record_id: str) -> UUID | None:
    try:
        return UUID(record_id.strip("<>").removeprefix("urn:uuid:"))
    except ValueError:
        return None


def _count_rights(counts: Counts, record: RightsRecord) -> None:
    if record.teaser_reason is not None:
        counts.add({f"teaser_{record.teaser_reason.value}": 1})
    if record.ai_input is AiInput.DENY:
        counts.add({f"deny_{record.ai_input_basis.value}": 1})


async def _apply(batch: _Batch, p: Prepared) -> None:
    """P2 to P4 for one observation."""
    obs, counts, conn = p.observation, batch.result.counts, batch.conn
    outlet = _outlet_for(batch.unit, obs, batch.outlets, batch.matcher)
    if outlet is None:
        counts.add({"unlisted": 1})
        return
    canon = p.identity.canonical
    async with conn.cursor(row_factory=dict_row) as cur:
        stored = await (await cur.execute(_STORED, [canon.url_key_hash])).fetchone()
    if stored is not None and _redelivered(batch, obs, stored):
        return
    if stored is None and obs.supplied_document_id is not None and await _rekeyed(conn, obs.supplied_document_id):
        # An Episteme id already stored under another url_key: §3.3 keeps the id and keys identity by url_key, and
        # neither says which wins; the observation is set aside (logged, counted) rather than fail the unit (D-M0.8-4).
        METRICS.add(REKEYED_METRIC, 1)
        log.warning("episteme document %s arrived under a new url_key; set aside", obs.supplied_document_id)
        return
    stored_id = stored["document_id"] if stored else None
    suppressions = await _suppressions(conn, p, stored_id or obs.supplied_document_id)
    candidate = Candidate(obs, outlet.rights, obs.published_at or obs.crawled_at, suppressions)
    reason = first_failure(candidate, batch.bounds)
    if reason is not None:
        counts.add({reason.value: 1})
        opted_out = reason is Reason.INDEX_NO or page_index_optout(obs.page_signals) is not None
        removed = any(x.effect is SuppressionEffect.REMOVE for x in suppressions)
        if stored is not None and opted_out and not removed:
            # §2.8 "Automatic rows": the signal was observed on a capture of a stored document, whichever check the
            # capture failed first (REQ-B2-12: purged within 24 h of the signal being observed).
            await _optout(batch, stored["document_id"])
        return
    signals = [*obs.page_signals, *adapter_signals(obs.supplied_rights)]
    record = resolve(
        outlet.rights,
        signals,
        rights_vid=batch.rights_vid,
        suppressions=suppressions,
        blurb_max_chars=obs.snippet_directive,
    )
    counts.add({"admitted": 1})
    _count_rights(counts, record)
    if stored is None:
        await _insert(batch, p, record, outlet)
    elif obs.origin.adapter_id == 2 and stored["adapter_id"] == 1:
        await _merge(batch, p, record, outlet, stored)
    else:
        await _recapture(batch, p, record, outlet, stored)


async def _optout(batch: _Batch, document_id: UUID) -> None:
    """§2.8 "Automatic rows": ``search=no`` or ``index=no`` seen on a capture of a stored document (check 5 passed, so
    no active ``remove`` covers it) writes a ``remove``, basis ``signal_optout``, actor ``system:ingest``. A batch holds
    the lock exclusively when a capture's own signals opt out; an outlet's opt-out was applied by the registry load that
    set it (a host-scope row, ``es.registry.loader``), so a stored document it leaves uncovered here is an alert."""
    if not batch.exclusive:
        log.error(
            "ALERT %s: stored document %s opted out by its outlet, no remove row", UNSUPPRESSED_EVENT, document_id
        )
        return
    request = Suppression(
        Scope.document(document_id), SuppressionEffect.REMOVE, SuppressionBasis.SIGNAL_OPTOUT, SYSTEM_INGEST,
        reason="Content-Signal search=no or index=no on a capture",
    )  # fmt: skip
    await write_suppression(batch.conn, request)


def tombstone_basis(reason: str) -> SuppressionBasis:
    """§4.2: a tombstone's ``remove`` carries Episteme's stated basis; a reason that is not one of 0001's bases is
    recorded as ``policy`` (the row still removes; the source's text is not stored, §2.8)."""
    try:
        return SuppressionBasis(reason.strip().lower())
    except ValueError:
        return SuppressionBasis.POLICY


TOMBSTONE_REASON = "source tombstone"
# The source's own active row for this key: only that makes a tombstone a redelivery. Another row covering the document
# (an operator's, a host's) may be lifted later, and the source's demand must outlive it.
_TOMBSTONED = f"""
SELECT EXISTS (SELECT 1 FROM suppressions s WHERE {ACTIVE} AND s.effect = 'remove'
                 AND s.scope IN ('document', 'url_key') AND s.scope_hash = %s AND s.actor = %s AND s.reason = %s)
"""  # noqa: S608 -- ACTIVE is a constant fragment


async def _tombstone(batch: _Batch, tombstone: Tombstone) -> None:
    """§4.2 "Tombstones": a ``remove`` of the stored document (document scope), or of its ``url_key`` when it is not
    stored, so a later capture is refused; nothing when the source's own row for the key is active (a redelivery)."""
    conn = batch.conn
    key_hash = ids.url_key_hash(tombstone.url_key) if tombstone.url_key else None
    row = await (
        await conn.execute(
            "SELECT document_id, url_key, url_key_hash FROM documents WHERE document_id = %s OR url_key_hash = %s "
            "ORDER BY document_id = %s DESC LIMIT 1 FOR UPDATE",
            [tombstone.document_id, key_hash, tombstone.document_id],
        )
    ).fetchone()
    if row is not None:
        scope, key_hash = Scope.document(row[0]), bytes(row[2])
    elif tombstone.url_key and key_hash is not None:
        scope = Scope.url(tombstone.url_key)
    else:
        log.warning("tombstone of unknown document %s without a url_key: nothing to suppress", tombstone.document_id)
        return
    tombstoned = await (await conn.execute(_TOMBSTONED, [key_hash, SYSTEM_INGEST, TOMBSTONE_REASON])).fetchone()
    if tombstoned and tombstoned[0]:  # this source's own row: the tombstone delivered again
        return
    basis = tombstone_basis(tombstone.reason)
    await write_suppression(conn, Suppression(scope, SuppressionEffect.REMOVE, basis, SYSTEM_INGEST, TOMBSTONE_REASON))
    METRICS.add(TOMBSTONE_METRIC, 1)


async def _rekeyed(conn: AsyncConn, document_id: UUID) -> bool:
    row = await (await conn.execute("SELECT 1 FROM documents WHERE document_id = %s", [document_id])).fetchone()
    return row is not None


def _redelivered(batch: _Batch, obs: Observation, stored: Mapping[str, Any]) -> bool:
    """§3.12 "Idempotence": the same ``(adapter_id, origin_ref)`` again changes nothing, and neither does an Episteme
    version not newer than the stored ``origin_version``. Neither is counted again."""
    if obs.origin.adapter_id != stored["adapter_id"]:
        return False
    if obs.origin.adapter_id == 1:
        return bool(
            (stored["origin_file_id"], stored["origin_offset"]) == (batch.unit.file_id, obs.origin.origin_ref[1])
        )
    return bool((stored["origin_version"] or 0) >= obs.origin.origin_ref[1])


async def _insert(batch: _Batch, p: Prepared, record: RightsRecord, outlet: Outlet) -> None:
    obs, canon = p.observation, p.identity.canonical
    document_id = obs.supplied_document_id or batch.unit.document_id or ids.document_id(canon.url_key, obs.crawled_at)
    cols = await batch.columns(p, record, outlet, obs.crawled_at)
    cols |= {"id": document_id, "group": None, "is_group_canonical": True}
    cur = await batch.conn.execute(_INSERT, cols)
    if cur.rowcount != 1:  # the same url_key twice in one batch: the first stored it
        return
    await batch.write_texts(document_id, batch.text_of(p, record))
    batch.result.inserted.append(document_id)
    await _ladder(batch, p, document_id, outlet, record)


async def _ladder(batch: _Batch, p: Prepared, document_id: UUID, outlet: Outlet, record: RightsRecord) -> None:
    obs = p.observation
    hint = p.identity.syndicates_from.url_key if p.identity.syndicates_from else None
    fulltext = record.content_class is ContentClass.FULLTEXT
    doc = LadderDocument(
        document_id,
        outlet.outlet_id,
        obs.published_at or obs.crawled_at,
        obs.crawled_at,
        p.identity.canonical.url_key,
        fulltext,
        p.fingerprints,
        obs.body_text if fulltext else None,
        hint,
    )
    dedup_vid = await batch.pipeline.vid(batch.conn, "dedup", batch.pipeline.dedup.version)
    outcome = await run_ladder(batch.conn, doc, batch.pipeline.dedup, dedup_vid)
    counts = batch.result.counts
    if outcome.matched is not None:
        counts.add({f"rung{outcome.matched.rung}": 1})
    counts.add({"review_pairs": outcome.review_pairs, "common_source_overlap": outcome.common_source_overlap})


_DELETE_SUMMARY = "DELETE FROM summaries WHERE document_id = %s"


async def _recapture(
    batch: _Batch, p: Prepared, record: RightsRecord, outlet: Outlet, stored: Mapping[str, Any]
) -> None:
    """Rung 0 (§4.9) for a capture that is not a redelivery."""
    obs, conn, counts = p.observation, batch.conn, batch.result.counts
    document_id: UUID = stored["document_id"]
    ref = await recapture_reference(conn, document_id)
    recap = classify_recapture(
        p.fingerprints,
        obs.crawled_at,
        reference_sha256=ref.body_sha256,
        reference_simhash64=ref.simhash64,
        stored_crawled_at=stored["crawled_at"],
        stored_first_seen_at=stored["first_seen_at"],
        config=batch.pipeline.dedup,
    )
    counts.add({f"rung0_{recap.cls.value}": 1})
    old = record_from_columns(stored)
    merged = merge(old, record)  # P3 runs on every capture; a tightening applies whatever the class
    if recap.action is RecaptureAction.REPLACE:
        cols = await batch.columns(p, merged, outlet, recap.first_seen_at)
        await conn.execute(_REPLACE, cols | {"id": document_id})
        await _replaced(batch, document_id, batch.text_of(p, merged), stored["status"])
        return
    cols = merged.columns()
    await conn.execute(
        _RIGHTS,
        cols
        | {"rights_signals": Jsonb(cols["rights_signals"])}
        | {
            "first_seen_at": recap.first_seen_at,
            "id": document_id,
        },
    )
    if old.content_class is ContentClass.FULLTEXT and merged.content_class is ContentClass.TEASER_ONLY:
        # Teaser now: the stored body goes, and the document is embedded again without it (I-4).
        title, description = await _stored_title(conn, document_id)
        await _replaced(batch, document_id, DocumentText(title, description, None, True), stored["status"])
    elif merged.columns() != old.columns():
        await conn.execute("SELECT sync_search_rows(%s::uuid[])", [[document_id]])
        if _restricts(old, merged):  # Part 02 §2.5: a tightening deletes the summary, whatever the capture's class
            await conn.execute(_DELETE_SUMMARY, [document_id])


def _restricts(old: RightsRecord, merged: RightsRecord) -> bool:
    """Whether a capture tightened the document's rights. Other columns can change with them the same: the signals
    seen, the registry's and the rules' versions."""
    return (old.ai_input, old.blurb_allowed, old.blurb_max_chars) != (
        merged.ai_input, merged.blurb_allowed, merged.blurb_max_chars,
    )  # fmt: skip


async def _stored_title(conn: AsyncConn, document_id: UUID) -> tuple[str, str | None]:
    row = await (
        await conn.execute("SELECT title, publisher_description FROM documents WHERE document_id = %s", [document_id])
    ).fetchone()
    if row is None:
        raise LookupError(document_id)
    return row[0], row[1]


async def _replaced(batch: _Batch, document_id: UUID, text: DocumentText, status: str) -> None:
    """§4.9's material effects after the row's columns changed: texts and ``search_text`` rebuilt, the cached summary
    deleted, the vector cleared (``search_docs.space_id`` and ``code`` NULL), ``sync_search_rows``; a live document
    takes a new clock value, since what a search returns for it changed (§3.4)."""
    await batch.write_texts(document_id, text)
    await batch.conn.execute(_DELETE_SUMMARY, [document_id])
    if status == "live":
        batch.republish.append(document_id)
    else:
        await batch.conn.execute("SELECT sync_search_rows(%s::uuid[])", [[document_id]])


async def _merge(batch: _Batch, p: Prepared, record: RightsRecord, outlet: Outlet, stored: Mapping[str, Any]) -> None:
    """§3.3 "Merge": the stored CC-NEWS row gives way to one survivor with Episteme's id. Steps 0 and 1 (the rights
    lock, the clock, the row lock, the re-read suppressions and flags) are the batch's."""
    obs, conn = p.observation, batch.conn
    old_id: UUID = stored["document_id"]
    new_id = obs.supplied_document_id
    if new_id is None:  # an adapter-2 observation always carries Episteme's id (§3.12)
        raise ValueError("an Episteme observation without its document id")
    # 2: free the key.
    await conn.execute(
        "UPDATE documents SET url_key_hash = substr(sha256(convert_to('merged:' || document_id::text, 'UTF8')), 1, 16) "
        "WHERE document_id = %s",
        [old_id],
    )
    # 3: the survivor, in the stored row's group (not canonical there; purge re-elects), rights most restrictive.
    merged = merge(record_from_columns(stored), record)
    first_seen = min(stored["first_seen_at"], obs.crawled_at)
    group = stored["syndication_group_id"]
    cols = await batch.columns(p, merged, outlet, first_seen)
    await conn.execute(_INSERT, cols | {"id": new_id, "group": group, "is_group_canonical": group is None})
    await batch.write_texts(new_id, batch.text_of(p, merged))
    # 4: the seen-set and older aliases move to the survivor.
    await conn.execute("UPDATE monitor_matches SET document_id = %s WHERE document_id = %s", [new_id, old_id])
    await conn.execute("UPDATE document_aliases SET survivor_id = %s WHERE survivor_id = %s", [new_id, old_id])
    # 5: purge the stored row (re-electing when it was canonical) and alias it.
    await conn.execute("SELECT purge_documents(%s::uuid[])", [[old_id]])
    await conn.execute(
        "INSERT INTO document_aliases (alias_id, survivor_id, reason) VALUES (%s, %s, 'merged')", [old_id, new_id]
    )
    await conn.execute("SELECT sync_search_rows(%s::uuid[])", [[new_id]])
    batch.result.inserted.append(new_id)
    # 6: a stored live document stays live through the merge, under the batch's clock value.
    if stored["status"] == "live":
        batch.republish.append(new_id)


async def _enqueue_embeds(batch: _Batch) -> None:
    """§4.12's queue: jobs of at most 128 documents in ``first_seen_at`` order, at the unit's priority (§4.2)."""
    wanted = sorted(set(batch.needs_vector))
    if not wanted:
        return
    rows = await (
        await batch.conn.execute(
            "SELECT document_id FROM documents WHERE document_id = ANY (%s) AND rights_signals IS NOT NULL "
            "ORDER BY first_seen_at, document_id",
            [wanted],
        )
    ).fetchall()
    ordered = [r[0] for r in rows]
    for i in range(0, len(ordered), EMBED_BATCH):
        # Every document of the chunk is placed: in a new job, or (each heading a queued job) in a job this transaction
        # holds locked; a collision raises a retryable error and the batch transaction retries (ADR-031).
        placed = await enqueue_embed(batch.conn, ordered[i : i + EMBED_BATCH], priority=batch.unit.priority)
        if placed.natural_key is not None:
            batch.result.embed_jobs.append(placed.natural_key)


async def write_batch(
    step: FencedStep,
    pipeline: Pipeline,
    unit: Unit,
    items: Sequence[Observation | Tombstone],
    checkpoint: Checkpoint,
) -> BatchResult:
    """§4.13's batch transaction, inside ``step`` (whose fence ran first). Returns what it wrote and its counters."""
    conn = step.conn
    counts = Counts(checkpoint.counters)
    tombstones = [i for i in items if isinstance(i, Tombstone)]
    prepared = prepare(pipeline, [i for i in items if isinstance(i, Observation)], counts)
    rights_vid = await pipeline.vid(conn, RIGHTS_COMPONENT, RIGHTS_VERSION)
    extraction = checkpoint.extraction_vid or EPISTEME_EXTRACTION
    extraction_vid = await pipeline.vid(conn, "extraction", extraction)

    # Exclusive when the batch may write a suppression (§2.8); decided from the items alone, before the lock.
    exclusive = bool(tombstones) or any(page_index_optout(p.observation.page_signals) for p in prepared)
    await take_rights_lock(conn, exclusive=exclusive, step=step)
    outlets = await read_outlets(conn)
    matcher = HostMatcher(outlets, pipeline.suffixes)
    bounds = await pipeline.window(conn)
    hashes = [p.identity.canonical.url_key_hash for p in prepared]
    # An upper bound read before the clock: every stored row the batch may publish, live or pending (an embed may
    # publish a pending one before this batch holds the clock). §3.4 lets a value go unused.
    stored = await (
        await conn.execute(
            "SELECT count(*) FROM documents WHERE url_key_hash = ANY (%s) AND status IN ('pending', 'live')", [hashes]
        )
    ).fetchone()
    clock = await take_clock(conn, int(stored[0]) if stored else 0, step)

    step.take(LockStage.ROWS)
    row = await (
        await conn.execute(
            "SELECT resume_offset, counters FROM ingest_files WHERE file_id = %s FOR UPDATE", [unit.file_id]
        )
    ).fetchone()
    if row is None:
        raise LookupError(f"ingest_files row {unit.file_id} is missing")
    applied, stored_counts = (0 if unit.single_record else int(row[0])), Counts(row[1])
    result = BatchResult(counts)
    batch = _Batch(
        pipeline, unit, step, bounds, clock, checkpoint, outlets, matcher, result, rights_vid, extraction_vid, exclusive
    )
    ordered: list[Prepared | Tombstone] = sorted([*prepared, *tombstones], key=_source_seq)
    for item in ordered:
        if _source_seq(item) < applied:  # an applied source sequence (§4.2 "Adapter contract")
            result.dropped += 1
        elif isinstance(item, Tombstone):
            await _tombstone(batch, item)
        else:
            await _apply(batch, item)
    await publish(conn, batch.republish, clock)
    await _enqueue_embeds(batch)
    if unit.single_record:  # put-back: the file's row, counters and cursor are not this record's (§4.11)
        return result

    token = checkpoint.resume_token
    counted = unit.counted_through
    if counted and unit.counted_etag is not None and token.get("etag") != unit.counted_etag:
        counted = 0  # the rerun reads another object than the failed run: those counters are not this object's
        if applied == 0:
            stored_counts = Counts()
    if 0 < int(token.get("next_seq", 0)) <= max(applied, counted):  # counted before: by this run, or by the failed
        counts.clear()  # run a rerun reads again (``backfill seed --file``, D-M0.8-5)
    stored_counts.add(counts)
    await conn.execute(
        """
        UPDATE ingest_files SET counters = %(counters)s, resume_offset = greatest(resume_offset, %(next)s),
               state = %(state)s, state_reason = coalesce(%(reason)s, state_reason),
               started_at = coalesce(started_at, now()), finished_at = CASE WHEN %(done)s THEN now() END,
               size_bytes = coalesce(%(size)s, size_bytes), etag = coalesce(%(etag)s, etag)
         WHERE file_id = %(file)s
        """,
        {
            "counters": Jsonb(stored_counts.as_json()),
            "next": int(token.get("next_seq", 0)),
            "state": "done" if checkpoint.done else "processing",
            "reason": checkpoint.state_reason,
            "done": checkpoint.done,
            "size": token.get("size"),
            "etag": token.get("etag"),
            "file": unit.file_id,
        },
    )
    if checkpoint.done:
        await _advance_cursor(conn, unit)
    return result


def _source_seq(item: Prepared | Tombstone) -> int:
    return item.origin.source_seq if isinstance(item, Tombstone) else item.observation.origin.source_seq


async def _advance_cursor(conn: AsyncConn, unit: Unit) -> None:
    """§3.12 "Progress": the unit's ``cursor_after``, in the transaction of its last batch; never backwards."""
    row = await (
        await conn.execute(
            "SELECT cursor FROM source_cursors WHERE adapter_id = %s AND scope = %s FOR UPDATE",
            [unit.adapter_id, unit.scope],
        )
    ).fetchone()
    if cursor_advances(unit.adapter_id, row[0] if row else None, unit.cursor_after):
        await conn.execute(
            "INSERT INTO source_cursors (adapter_id, scope, cursor) VALUES (%s, %s, %s) "
            "ON CONFLICT (adapter_id, scope) DO UPDATE SET cursor = excluded.cursor, updated_at = now()",
            [unit.adapter_id, unit.scope, Jsonb(dict(unit.cursor_after))],
        )
