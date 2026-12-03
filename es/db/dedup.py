"""P4's database half: the dedup ladder over the stored window (spec Part 04 §4.9, Part 03 §3.7; REQ-A1-06,
REQ-A3-02, REQ-C3-12, REQ-C1-26; ADR-008).

``run_ladder`` runs inside M0.8's batch transaction, after the new document's row (with its ``body_sha256`` and
``simhash64``) is inserted:

- rungs 1 and 2 probe the four 16-bit block indexes of ``simhash64`` (0001's ``documents_simhash_b0..b3``) over the
  whole window: an equal ``body_sha256`` links by rung 1; a Hamming distance within ``simhash_distance`` links by rung 2
  when the new document has at least ``min_prose_shingles`` prose shingles (a short text's ``simhash64`` is a hash
  prefix, so rung 2 never links it);
- rung 3 runs only while ``rung3_enabled``: a full-text document with a body writes its ``dedup_sketches`` row, then
  compares (``es.ingest.dedup.decide``) at most ``rung3_candidate_cap`` full-text documents of **other outlets** that
  share a band and were crawled within ``rung3_crawl_window_days`` of it (record dates, I-12); a review decision writes
  a ``dedup_review_pairs`` row and never links; ``common_source_overlap`` is counted. While rung 3 is off, nothing here
  computes a MinHash or writes either table;
- stars: among the matches the lowest rung wins, then the smallest election key ``(published_at, crawled_at,
  document_id)``; the new document joins the matched document's group (the first link creates it) and never becomes a
  hub; groups are never merged; every join re-elects the canonical, then ``sync_search_rows`` runs over the group.

``recapture_reference`` reads rung 0's reference for ``es.ingest.dedup.classify_recapture``. Nothing here logs or
stores text; review pairs hold ids and measures (I-1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from es.config.dedup import DEDUP_COMPONENT, DedupConfig
from es.db.versions import ensure_version
from es.ingest.dedup import DecisionKind, Fingerprints, decide, fingerprints, hamming

__all__ = [
    "LadderDocument",
    "LadderOutcome",
    "Match",
    "Reference",
    "recapture_reference",
    "register_dedup_vid",
    "run_ladder",
]

type AsyncConn = psycopg.AsyncConnection[Any]

RUNG_EXACT = 1
RUNG_SIMHASH = 2
RUNG_MINHASH = 3

# The four block predicates, spelled as 0001's expression indexes so the planner uses them (§3.7).
_BLOCK_CANDIDATES = """
SELECT document_id, outlet_id, published_at, crawled_at, body_sha256, simhash64
  FROM documents
 WHERE document_id <> %(id)s AND status <> 'removed'
   AND (((simhash64 >> 48) & 65535) = %(b0)s OR ((simhash64 >> 32) & 65535) = %(b1)s
        OR ((simhash64 >> 16) & 65535) = %(b2)s OR (simhash64 & 65535) = %(b3)s)
"""

_BAND_CANDIDATES = """
SELECT d.document_id, d.outlet_id, d.published_at, d.crawled_at, d.url_key, t.body
  FROM dedup_sketches s
  JOIN documents d ON d.document_id = s.document_id
  JOIN document_texts t ON t.document_id = s.document_id
 WHERE s.document_id <> %(id)s AND s.minhash_bands && %(bands)s::integer[]
   AND d.outlet_id <> %(outlet)s AND d.status <> 'removed' AND d.content_class = 'fulltext'
   AND d.crawled_at BETWEEN %(from)s AND %(to)s
 ORDER BY d.document_id
 LIMIT %(cap)s
"""


@dataclass(frozen=True, slots=True)
class LadderDocument:
    """The new document as the ladder reads it. ``body`` is its stored body (a full-text document) or None;
    ``syndicates_from_key`` is the ``url_key`` its ``rel=canonical`` named across domains (§4.8), if any."""

    document_id: UUID
    outlet_id: UUID
    published_at: datetime
    crawled_at: datetime
    url_key: str
    fulltext: bool
    fingerprints: Fingerprints
    body: str | None = None
    syndicates_from_key: str | None = None


@dataclass(frozen=True, slots=True)
class Match:
    """One candidate the ladder would link to, with its rung and election key."""

    document_id: UUID
    rung: int
    published_at: datetime
    crawled_at: datetime

    @property
    def order(self) -> tuple[int, datetime, datetime, UUID]:
        return (self.rung, self.published_at, self.crawled_at, self.document_id)


@dataclass(slots=True)
class LadderOutcome:
    """What the ladder did for one document: the winning match (None: single), the group it is in after, and the
    counters M0.8 adds to the file's (``compared`` rung-3 comparisons, review pairs written, quote overlaps)."""

    matched: Match | None = None
    group_id: UUID | None = None
    sketch_written: bool = False
    compared: int = 0
    review_pairs: int = 0
    common_source_overlap: int = 0
    matches: list[Match] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Reference:
    """Rung 0's reference: the capture last embedded, else the stored body."""

    body_sha256: bytes
    simhash64: int
    embedded: bool


def _blocks(simhash64: int) -> dict[str, int]:
    return {
        "b0": (simhash64 >> 48) & 0xFFFF,
        "b1": (simhash64 >> 32) & 0xFFFF,
        "b2": (simhash64 >> 16) & 0xFFFF,
        "b3": simhash64 & 0xFFFF,
    }


async def register_dedup_vid(conn: AsyncConn, config: DedupConfig) -> int:
    """``dedup_vid`` for ``config.version`` (``pipeline_versions``, component ``dedup``)."""
    return await ensure_version(conn, DEDUP_COMPONENT, config.version)


async def _exact_and_simhash(conn: AsyncConn, doc: LadderDocument, config: DedupConfig) -> list[Match]:
    fp = doc.fingerprints
    matches: list[Match] = []
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(_BLOCK_CANDIDATES, {"id": doc.document_id, **_blocks(fp.simhash64)})
        for row in await cur.fetchall():
            if bytes(row["body_sha256"]) == fp.body_sha256:
                rung = RUNG_EXACT
            elif fp.long_enough(config) and hamming(fp.simhash64, row["simhash64"]) <= config.simhash_distance:
                rung = RUNG_SIMHASH
            else:
                continue
            matches.append(Match(row["document_id"], rung, row["published_at"], row["crawled_at"]))
    return matches


async def _minhash(
    conn: AsyncConn,
    doc: LadderDocument,
    config: DedupConfig,
    dedup_vid: int,
    outcome: LadderOutcome,
    *,
    matched: set[UUID],
) -> list[Match]:
    """Rung 3 (only called while it is on): write the sketch, then decide each banded cross-outlet candidate that
    rung 1 or 2 has not already matched (a pair is judged once, by its lowest rung)."""
    bands = fingerprints(doc.body or "", config, minhash=True).bands if doc.body is not None else None
    if bands is None:
        return []
    cur = await conn.execute(
        "INSERT INTO dedup_sketches (document_id, minhash_bands) VALUES (%s, %s) ON CONFLICT (document_id) DO NOTHING",
        [doc.document_id, list(bands)],
    )
    outcome.sketch_written = cur.rowcount == 1
    window = timedelta(days=config.rung3_crawl_window_days)
    params = {
        "id": doc.document_id,
        "bands": list(bands),
        "outlet": doc.outlet_id,
        "from": doc.crawled_at - window,
        "to": doc.crawled_at + window,
        "cap": config.rung3_candidate_cap,
    }
    matches: list[Match] = []
    async with conn.cursor(row_factory=dict_row) as cur2:
        await cur2.execute(_BAND_CANDIDATES, params)
        rows = await cur2.fetchall()
    for row in rows:
        if row["document_id"] in matched:
            continue
        other = fingerprints(row["body"], config)
        hinted = doc.syndicates_from_key is not None and doc.syndicates_from_key == row["url_key"]
        decision = decide(doc.fingerprints, other, config, hinted=hinted)
        outcome.compared += 1
        if decision.kind is DecisionKind.LINK:
            matches.append(Match(row["document_id"], RUNG_MINHASH, row["published_at"], row["crawled_at"]))
        elif decision.kind is DecisionKind.REVIEW:
            written = await conn.execute(
                "INSERT INTO dedup_review_pairs (document_id, other_document_id, resemblance, containment, dedup_vid) "
                "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (document_id, other_document_id) DO NOTHING",
                [
                    doc.document_id,
                    row["document_id"],
                    decision.prose.resemblance,
                    decision.prose.containment,
                    dedup_vid,
                ],
            )
            outcome.review_pairs += written.rowcount
        elif decision.kind is DecisionKind.COMMON_SOURCE_OVERLAP:
            outcome.common_source_overlap += 1
    return matches


async def _lock_match(conn: AsyncConn, match: Match) -> UUID | None:
    """Lock the matched document's group (when it has one) and then the document, as ``purge_documents`` orders
    them: the group's row first. Returns the group id read under both locks."""
    for _ in range(3):
        seen = await (
            await conn.execute("SELECT syndication_group_id FROM documents WHERE document_id = %s", [match.document_id])
        ).fetchone()
        if seen is None:  # pragma: no cover - the candidate was read in this transaction
            raise LookupError(f"matched document {match.document_id} vanished")
        if seen[0] is not None:
            await conn.execute("SELECT 1 FROM syndication_groups WHERE group_id = %s FOR UPDATE", [seen[0]])
        row = await (
            await conn.execute(
                "SELECT syndication_group_id FROM documents WHERE document_id = %s FOR UPDATE", [match.document_id]
            )
        ).fetchone()
        if row is None:  # pragma: no cover - purged between the two reads
            raise LookupError(f"matched document {match.document_id} vanished")
        if row[0] == seen[0]:
            group_id: UUID | None = row[0]
            return group_id
    raise RuntimeError(f"the group of {match.document_id} kept changing")  # pragma: no cover - O2 serializes writers


async def _join(conn: AsyncConn, document_id: UUID, match: Match) -> UUID:
    """Star join: ``document_id`` joins ``match``'s group (created by this first link if it has none), the group's
    canonical is elected again, and its search rows follow. Returns the group id."""
    group_id = await _lock_match(conn, match)
    if group_id is None:
        created = await (
            await conn.execute(
                "INSERT INTO syndication_groups (group_id, canonical_document_id, member_count) "
                "VALUES (uuidv7(), %s, 1) RETURNING group_id",
                [match.document_id],
            )
        ).fetchone()
        if created is None:  # pragma: no cover - INSERT … RETURNING returns its row
            raise RuntimeError("syndication group insert returned no row")
        group_id = created[0]
        await conn.execute(
            "UPDATE documents SET syndication_group_id = %s WHERE document_id = %s", [group_id, match.document_id]
        )
    await conn.execute("UPDATE documents SET syndication_group_id = %s WHERE document_id = %s", [group_id, document_id])
    # The election (§4.9 "Stars"): earliest published_at, then crawled_at, then document_id; a removed member (purged
    # within a day) is elected only when nothing else is left, as purge_documents elects an heir.
    await conn.execute(
        """
        WITH members AS (
          SELECT document_id, row_number() OVER (ORDER BY (status = 'removed'), published_at, crawled_at, document_id)
                 AS rank
            FROM documents WHERE syndication_group_id = %(g)s
        ), counted AS (SELECT count(*)::integer AS n FROM members),
        flags AS (
          UPDATE documents d SET is_group_canonical = (m.rank = 1)
            FROM members m WHERE d.document_id = m.document_id AND d.is_group_canonical IS DISTINCT FROM (m.rank = 1)
        )
        UPDATE syndication_groups s
           SET canonical_document_id = (SELECT document_id FROM members WHERE rank = 1),
               member_count = (SELECT n FROM counted)
         WHERE s.group_id = %(g)s
        """,
        {"g": group_id},
    )
    await conn.execute(
        "SELECT sync_search_rows(array_agg(document_id)) FROM documents WHERE syndication_group_id = %s", [group_id]
    )
    return group_id


async def run_ladder(conn: AsyncConn, doc: LadderDocument, config: DedupConfig, dedup_vid: int) -> LadderOutcome:
    """Run rungs 1 to 3 for a newly inserted document and link it to the winning match. A document already in a
    group (a re-run) is left as it is: groups are never merged, and a member never moves.

    Runs inside the batch transaction after the document's insert, so after the job fence, the rights lock and the
    clock (§3.4's one lock order, O2); the clock's row lock makes it the only ladder writer at a time."""
    outcome = LadderOutcome()
    current = await (
        await conn.execute("SELECT syndication_group_id FROM documents WHERE document_id = %s", [doc.document_id])
    ).fetchone()
    if current is None:
        raise LookupError(f"document {doc.document_id} is not stored; the ladder runs after its insert")
    matches = await _exact_and_simhash(conn, doc, config)
    if config.rung3_enabled and doc.fulltext:
        matches += await _minhash(conn, doc, config, dedup_vid, outcome, matched={m.document_id for m in matches})
    outcome.matches = sorted(matches, key=lambda m: m.order)
    if current[0] is not None:
        outcome.group_id = current[0]
        return outcome
    if outcome.matches:
        outcome.matched = outcome.matches[0]
        outcome.group_id = await _join(conn, doc.document_id, outcome.matched)
    return outcome


async def recapture_reference(conn: AsyncConn, document_id: UUID) -> Reference:
    """Rung 0's reference for a stored document: ``doc_embeddings``' source fingerprints when it has a vector, else
    the stored body's (``documents.body_sha256``, ``simhash64``)."""
    row = await (
        await conn.execute(
            "SELECT e.source_sha256, e.source_simhash64, d.body_sha256, d.simhash64 "
            "FROM documents d LEFT JOIN doc_embeddings e ON e.document_id = d.document_id WHERE d.document_id = %s",
            [document_id],
        )
    ).fetchone()
    if row is None:
        raise LookupError(f"document {document_id} is not stored")
    if row[0] is not None:
        return Reference(bytes(row[0]), int(row[1]), embedded=True)
    return Reference(bytes(row[2]), int(row[3]), embedded=False)
