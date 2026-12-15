"""The dense leg (spec Part 05 §5.3.5; REQ-C2-08, REQ-A3-06, REQ-A3-07; I-2).

``DenseRetriever`` is the seam; ``SqlDenseRetriever`` is the launch implementation, §5.3.5's statement:

1. **Candidates.** The exact Hamming top C over ``search_docs.code`` (``code <~> binary_quantize(q)``, ties by
   ``document_id``), under every filter that applies (``listable``, the space, the window and date bounds,
   ``sources``, ``exclude_sources``, Ask's re-run predicate) inside the inner query, before its ``LIMIT``; only the
   predicates in use are sent. C is ``search.dense.candidates`` (200 at launch).
2. **Rescoring.** Each candidate is rescored by cosine on its stored ``doc_embeddings.emb`` (``halfvec``), ordered by
   cosine distance, ties by ``document_id``, at most 200 rows. No candidate is returned on its Hamming distance: every
   hit carries both scores and the result's ``trace`` records the rescoring step over every returned candidate.

A document without a vector is not in this leg (it stays findable lexically). The query vector must belong to the
active space read in the request's snapshot: any other is refused (``SpaceRefusedError``), so a query never compares
vectors of two spaces. The caller owns the transaction (§5.1.3 step 5: the snapshot, imported on a second connection
by M1.6a's pipeline, ``es.search.pipeline``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from es.config.search import DenseSettings, load_search_settings
from es.search.lexical import LIST_LENGTH, LexicalFilters
from es.search.query_embedding import QueryVector

__all__ = [
    "DenseHit",
    "DenseResult",
    "DenseRetriever",
    "RescoreTrace",
    "SpaceRefusedError",
    "SqlDenseRetriever",
    "scan_sql",
    "search_docs_predicates",
]

type AsyncConn = psycopg.AsyncConnection[Any]


class SpaceRefusedError(ValueError):
    """A query vector of a space other than the active one (§5.3.1: "the query encoder refuses any other space")."""


# The inner query's predicates, each sent only when in use (§5.2.3's rule, which §5.3.5 shares).
_HI = " AND published_at < %(hi)s"
_SOURCES = " AND outlet_id = ANY (%(src)s::uuid[])"
_EXCLUDE = " AND NOT (outlet_id = ANY (%(ex)s::uuid[]))"
_AI_ELIGIBLE = " AND ai_input AND NOT teaser_only"

# §5.3.5's statement, with the Hamming distance and the number of rescored candidates carried out for the trace.
_SCAN = """
SELECT c.document_id, c.syndication_group_id, c.is_group_canonical, c.published_at, c.hamming,
       1 - (e.emb <=> %(qv)s::halfvec(1024)) AS cos, count(*) OVER () AS rescored
FROM (SELECT document_id, syndication_group_id, is_group_canonical, published_at,
             code <~> binary_quantize(%(qv)s::halfvec(1024))::bit(1024) AS hamming
      FROM search_docs
      WHERE listable AND space_id = %(space)s AND published_at >= %(lo)s{predicates}
      ORDER BY code <~> binary_quantize(%(qv)s::halfvec(1024))::bit(1024), document_id LIMIT %(c)s) c
JOIN doc_embeddings e USING (document_id)
ORDER BY e.emb <=> %(qv)s::halfvec(1024), c.document_id LIMIT {length}
"""


def search_docs_predicates(filters: LexicalFilters) -> str:
    """§5.4's predicates on ``search_docs`` beyond ``listable``, the space and the lower bound, exactly those in use
    (bind names ``hi``, ``src``, ``ex``). The dense scan and collapse's canonical query (M1.6a) share them."""
    return "".join(
        fragment
        for fragment, used in (
            (_HI, filters.published_before is not None),
            (_SOURCES, filters.sources is not None),
            (_EXCLUDE, bool(filters.exclude_sources)),
            (_AI_ELIGIBLE, filters.ai_eligible),
        )
        if used
    )


def scan_sql(filters: LexicalFilters, extra: str = "") -> str:
    """The statement with exactly the predicates in use. ``extra`` appends predicate fragments (each starting with
    `` AND``) inside the inner query, before its ``LIMIT``: similar documents' ``document_id <> $self`` and group rule
    (Part 05 §5.8, ``es.search.similar``)."""
    return _SCAN.format(predicates=search_docs_predicates(filters) + extra, length=LIST_LENGTH)


@dataclass(frozen=True, slots=True)
class DenseHit:
    document_id: UUID
    syndication_group_id: UUID | None
    is_group_canonical: bool
    published_at: datetime
    hamming: int  # the candidate stage's distance (trace only; never an order of the result)
    cosine: float  # the rescored similarity, which orders the result


@dataclass(frozen=True, slots=True)
class RescoreTrace:
    """The trace step of §5.3.5's rescoring: C asked, candidates rescored and returned (REQ-A3-06)."""

    step: str
    candidates: int
    rescored: int
    returned: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class DenseResult:
    hits: tuple[DenseHit, ...] = ()
    trace: RescoreTrace | None = None


class DenseRetriever(Protocol):
    async def retrieve(
        self, conn: AsyncConn, query: QueryVector, filters: LexicalFilters, *, active_space_id: int | None
    ) -> DenseResult: ...


class SqlDenseRetriever:
    """The launch implementation: exact binary candidates, then exact cosine rescoring (§5.3.5)."""

    def __init__(self, settings: DenseSettings | None = None) -> None:
        self.settings = settings if settings is not None else load_search_settings().dense

    async def retrieve(
        self, conn: AsyncConn, query: QueryVector, filters: LexicalFilters, *, active_space_id: int | None
    ) -> DenseResult:
        if query.space_id != active_space_id:
            raise SpaceRefusedError(f"query space {query.space_id} is not the active space {active_space_id}")
        if filters.matches_nothing:
            return DenseResult(trace=RescoreTrace("dense.rescore", self.settings.candidates, 0, ()))
        params = {
            "qv": query.literal(),
            "space": query.space_id,
            "lo": filters.lo,
            "hi": filters.published_before,
            "src": list(filters.sources or ()),
            "ex": list(filters.exclude_sources),
            "c": self.settings.candidates,
        }
        async with conn.cursor(row_factory=dict_row) as cur:
            rows = await (await cur.execute(scan_sql(filters), params)).fetchall()
        hits = tuple(
            DenseHit(
                r["document_id"],
                r["syndication_group_id"],
                r["is_group_canonical"],
                r["published_at"],
                int(r["hamming"]),
                float(r["cos"]),
            )
            for r in rows
        )
        rescored = int(rows[0]["rescored"]) if rows else 0  # every candidate with a vector, before the cut at 200
        trace = RescoreTrace("dense.rescore", self.settings.candidates, rescored, tuple(h.document_id for h in hits))
        return DenseResult(hits, trace)
