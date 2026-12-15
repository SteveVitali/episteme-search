"""Similar documents (spec Part 05 §5.8 steps 1 to 3, §5.3.5, §5.4, §5.5, §5.7.3; Part 03 §3.10; REQ-B1-24,
REQ-C2-18; I-2, I-13).

EP-04 ranks the documents nearest one stored document. Everything happens in one ``REPEATABLE READ`` snapshot
(``es.search.pipeline.snapshot``), with no Voyage call, no model call, no lexical leg, no rerank and no recency:

1. **Anchor.** The requested id is followed through ``document_aliases`` (``es.db.aliases.survivors_of``), then read
   through ``listable_documents`` with its ``doc_embeddings`` row (§3.10's similar-anchor shape). Not listable:
   ``AnchorNotFoundError`` (404). No vector in the active space: ``NoEmbeddingError`` (409 ``similar-not-available``,
   ``no_embedding``, a transient state while the embedding is pending).
2. **Scan.** §5.3.5's statement (``es.search.dense.scan_sql``) with the anchor's stored vector, the request's filters
   and the window bound, and ``document_id <> $self`` inside the inner query, before its ``LIMIT``; **only for an
   anchor with a group**, ``syndication_group_id IS DISTINCT FROM $group`` (for an ungrouped anchor that predicate
   would drop every ungrouped row).
3. **Collapse** (always; ``es.search.collapse``): one representative per group, the canonical when it passes the
   filters; the group's best cosine is its score. Ordered by that cosine descending, then the representative's
   ``document_id``; an item whose cosine rounds to 0 or less is dropped, so ``score`` lies in (0, 1]; at most 100.

The result is in memory: the route (``es.api.routes.similar``) freezes it and hydrates through M1.6b's code (step 4).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg

from es.config.search import DenseSettings, load_search_settings
from es.db.aliases import survivors_of
from es.search.collapse import canonicals, collapse, copy_counts, representative
from es.search.dense import RescoreTrace, scan_sql
from es.search.frozen import MAX_MEMBERS
from es.search.lexical import LexicalFilters
from es.search.pipeline import Connections, RankedItem, snapshot

__all__ = [
    "ANCHOR_SQL",
    "AnchorNotFoundError",
    "NoEmbeddingError",
    "SimilarDocuments",
    "SimilarRequest",
    "SimilarResult",
    "similar_predicates",
]

type AsyncConn = psycopg.AsyncConnection[Any]

# Part 03 §3.10's similar-anchor shape; the vector is read as its text literal and sent back unchanged.
ANCHOR_SQL = """
SELECT d.document_id, d.syndication_group_id, e.space_id, e.emb::text
FROM listable_documents d LEFT JOIN doc_embeddings e USING (document_id) WHERE d.document_id = %(self)s
"""
_SELF = " AND document_id <> %(self)s"
_GROUP = " AND syndication_group_id IS DISTINCT FROM %(group)s"


class AnchorNotFoundError(LookupError):
    """The anchor is unknown, removed, expired or pending: EP-04 answers 404 ``not-found``."""


class NoEmbeddingError(LookupError):
    """The anchor has no vector in the active space: 409 ``similar-not-available``, reason ``no_embedding``."""


def similar_predicates(grouped: bool) -> str:
    """§5.8 step 2's predicates: the anchor itself always; its group only when it has one."""
    return _SELF + (_GROUP if grouped else "")


@dataclass(frozen=True, slots=True)
class SimilarRequest:
    """An admitted EP-04 request's inputs: the id as requested and EP-01's filters (``sources`` None is no filter, an
    empty tuple matches nothing)."""

    document_id: UUID
    published_after: datetime | None = None
    published_before: datetime | None = None
    sources: tuple[UUID, ...] | None = None
    exclude_sources: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class SimilarResult:
    """The anchor as resolved (the survivor of a merged id), at most 100 members in served order with their scores,
    and the snapshot's watermark, window start and ``ingested_through``. ``RankedItem.fused`` is 0: nothing is
    fused here."""

    requested: UUID
    anchor: UUID
    items: tuple[RankedItem, ...]
    watermark: int
    window_start: datetime | None
    ingested_through: datetime | None
    trace: RescoreTrace | None = None

    @property
    def merged(self) -> bool:
        return self.anchor != self.requested


class SimilarDocuments:
    """Steps 1 to 3 of §5.8 over ``connections`` (autocommit connections, as the search pipeline takes them)."""

    def __init__(self, connections: Connections, settings: DenseSettings | None = None) -> None:
        self.connections = connections
        self.settings = settings if settings is not None else load_search_settings().dense

    async def find(self, request: SimilarRequest) -> SimilarResult:
        async with self.connections.connection() as conn, snapshot(conn) as view:
            anchor = (await survivors_of(conn, [request.document_id])).get(request.document_id, request.document_id)
            row = await (await conn.execute(ANCHOR_SQL, {"self": anchor})).fetchone()
            if row is None or view.window_start is None:
                raise AnchorNotFoundError(str(request.document_id))
            found = _Anchor(*row)
            if found.space_id is None or found.space_id != view.space_id or found.vector is None:
                raise NoEmbeddingError(str(anchor))
            filters = LexicalFilters(
                view.window_start, request.published_after, request.published_before, request.sources,
                request.exclude_sources,
            )  # fmt: skip
            items, trace = await self._rank(conn, found, filters)
        return SimilarResult(
            request.document_id, anchor, items, view.watermark, view.window_start, view.ingested_through, trace
        )

    async def _rank(
        self, conn: AsyncConn, anchor: _Anchor, filters: LexicalFilters
    ) -> tuple[tuple[RankedItem, ...], RescoreTrace]:
        c = self.settings.candidates
        if filters.matches_nothing:
            return (), RescoreTrace("dense.rescore", c, 0, ())
        params = {
            "qv": anchor.vector, "space": anchor.space_id, "lo": filters.lo, "hi": filters.published_before,
            "src": list(filters.sources or ()), "ex": list(filters.exclude_sources), "c": c,
            "self": anchor.document_id, "group": anchor.group,
        }  # fmt: skip
        statement = scan_sql(filters, similar_predicates(anchor.group is not None))
        rows = await (await conn.execute(statement, params)).fetchall()
        hits = [_Hit(r[0], r[1], r[2], r[3], float(r[5])) for r in rows]
        trace = RescoreTrace("dense.rescore", c, int(rows[0][6]) if rows else 0, tuple(h.document_id for h in hits))
        best = {h.document_id: h.cosine for h in hits}
        kept = collapse(hits, collapse=True)  # each key's first row in cosine order: the group's best cosine
        groups = {k.key.id for k in kept if k.key.grouped}
        canon = await canonicals(conn, groups, filters) if groups else {}
        ranked = []
        for k in kept:
            cosine = best[k.member.document_id]
            rep = representative([(0, k.member)], canon.get(k.key.id) if k.key.grouped else None)
            ranked.append((cosine, rep))
        ranked.sort(key=lambda x: (-x[0], x[1].document_id))
        members = [(min(round(c, 4), 1.0), rep) for c, rep in ranked if round(c, 4) > 0][:MAX_MEMBERS]
        counts = await copy_counts(conn, {r.syndication_group_id for _, r in members if r.syndication_group_id})
        items = tuple(
            RankedItem(r.document_id, score, r.published_at, g, None if g is None else counts.get(g, 0), 0)
            for score, r in members
            for g in (r.syndication_group_id,)
        )
        return items, trace


@dataclass(frozen=True, slots=True)
class _Anchor:
    """§3.10's similar-anchor row: the document, its group, and its vector's space and text (None without one)."""

    document_id: UUID
    group: UUID | None
    space_id: int | None
    vector: str | None


@dataclass(frozen=True, slots=True)
class _Hit:
    """One rescored row of the scan, as collapse reads it."""

    document_id: UUID
    syndication_group_id: UUID | None
    is_group_canonical: bool
    published_at: datetime
    cosine: float
