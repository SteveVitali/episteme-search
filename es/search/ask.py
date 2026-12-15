"""Retrieval for Ask (spec Part 05 §5.9; Part 06 §6.2 "Candidates" to "Exclusion notices"; REQ-C2-22, REQ-C4-31,
REQ-B1-18; I-2). ``eligibility`` is §6.2's exclusion table, which EP-05 reads too (§6.8).

``retrieve_for_ask`` runs the hybrid pipeline once and walks its order: the first ``max_documents`` members that
``llm_eligible_documents`` holds are chosen, and a member it does not hold is skipped and counted under the first cause
of §6.2's table. When the order holds fewer eligible documents than asked for, steps 4 to 9 run once more with the hard
predicate, on the same query vector, and the second order replaces the first; the counts stay the first walk's. There is
no third run. A document that was removed or left the window has no cause: it does not exist for the caller.

Eligibility is read here as membership and causes only. The text of the chosen documents is read later, by the prompt
builder, through the same view (``es.llm.builder.read_documents``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any
from uuid import UUID

import psycopg

from es.search.budget import VoyageCall
from es.search.pipeline import Connections, RankedItem, SearchPipeline, SearchRequest, SearchResult
from es.search.query_embedding import RetrievalUnavailableError

__all__ = ["AskCandidates", "Eligibility", "Exclusion", "all_listable", "eligibility", "retrieve_for_ask"]


class Exclusion(StrEnum):
    """Why a skipped document is counted: the notice codes of §6.2's table."""

    AI_INPUT = "ai-input-excluded"
    TEASER_ONLY = "teaser-only-excluded"


# Membership in the one eligibility view, and for a listable document outside it the first cause that applies. An id
# that is not listable returns no row. No text is read.
_ELIGIBILITY = """
SELECT d.document_id, e.document_id IS NOT NULL,
       d.ai_input = 'deny' OR o.rights_class = 'metadata_only' OR o.summary_disabled OR o.crawl_blocked,
       d.content_class = 'teaser_only'
  FROM listable_documents d JOIN outlets o USING (outlet_id) LEFT JOIN llm_eligible_documents e USING (document_id)
 WHERE d.document_id = ANY (%s::uuid[])
"""


@dataclass(frozen=True, slots=True)
class Eligibility:
    """Whether a listable document's text may go to Claude, and the first cause when it may not (§6.2's table). Neither:
    it left the window or has no stored text."""

    eligible: bool
    cause: Exclusion | None


async def eligibility(conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID]) -> dict[UUID, Eligibility]:
    """Each of ``ids`` that is listable."""
    rows = await (await conn.execute(_ELIGIBILITY, [list(ids)])).fetchall()
    return {
        row[0]: Eligibility(
            row[1], None if row[1] else Exclusion.AI_INPUT if row[2] else Exclusion.TEASER_ONLY if row[3] else None
        )
        for row in rows
    }


@dataclass(frozen=True, slots=True)
class _Walk:
    chosen: tuple[RankedItem, ...]
    excluded: tuple[tuple[int, Exclusion], ...]  # (position in the order, cause), in order


@dataclass(frozen=True, slots=True)
class AskCandidates:
    """§5.9 step 3's hand-over. ``result`` is the order the documents were chosen from (its served mode, notices,
    watermark and leg evidence); ``calls`` are the Voyage calls of every run, to meter."""

    result: SearchResult
    chosen: tuple[RankedItem, ...]
    calls: tuple[VoyageCall, ...]
    reran: bool
    excluded: tuple[tuple[int, Exclusion], ...]

    def exclusions(self, packed: Sequence[UUID]) -> dict[Exclusion, int]:
        """The documents skipped before the pack filled (§6.2), by cause. ``packed`` are the documents the pack took:
        when the token budget ended the fill early, what the walk met after the last of them is not counted. After a
        re-run the first walk had not filled the pack, so all it skipped counts."""
        last: int | None = None
        if not self.reran and len(packed) < len(self.chosen):
            held = set(packed)
            last = max((n for n, item in enumerate(self.result.items) if item.document_id in held), default=None)
        counts: dict[Exclusion, int] = {}
        for position, cause in self.excluded:
            if last is None or position < last:
                counts[cause] = counts.get(cause, 0) + 1
        return counts

    @property
    def lexical_matches(self) -> int:
        """Matches at either level of the lexical leg."""
        return sum(level.matched for level in self.result.lexical.levels) if self.result.lexical else 0

    @property
    def top_cosine(self) -> float | None:
        """The dense leg's best similarity; None when it did not run or returned nothing."""
        return max((hit.cosine for hit in self.result.dense.hits), default=None) if self.result.dense else None


async def _walk(conn: psycopg.AsyncConnection[Any], items: Sequence[RankedItem], limit: int) -> _Walk:
    read = await eligibility(conn, [i.document_id for i in items])
    chosen: list[RankedItem] = []
    excluded: list[tuple[int, Exclusion]] = []
    for position, item in enumerate(items):
        if len(chosen) == limit:
            break
        found = read.get(item.document_id)
        if found is None:
            continue
        if found.eligible:
            chosen.append(item)
        elif found.cause is not None:
            excluded.append((position, found.cause))
    return _Walk(tuple(chosen), tuple(excluded))


async def retrieve_for_ask(
    pipeline: SearchPipeline, connections: Connections, request: SearchRequest, max_documents: int
) -> AskCandidates:
    """§5.9 steps 1 and 2. A database failure is ``RetrievalUnavailableError`` with every Voyage call made so far, so
    that the caller still meters them."""
    request = replace(request, mode="hybrid", collapse=True, sort="relevance", ai_eligible=False)
    result = await pipeline.search(request)
    calls = result.calls
    try:
        async with connections.connection() as conn:
            first = walk = await _walk(conn, result.items, max_documents)
        reran = len(first.chosen) < max_documents
        if reran:
            result = await pipeline.search(replace(request, ai_eligible=True), result.prepared)
            calls += result.calls
            async with connections.connection() as conn:
                walk = await _walk(conn, result.items, max_documents)
    except RetrievalUnavailableError as exc:
        raise RetrievalUnavailableError(*exc.args, calls=calls + exc.calls) from exc
    except psycopg.Error as exc:
        raise RetrievalUnavailableError(type(exc).__name__, calls=calls) from exc
    return AskCandidates(result, walk.chosen, calls, reran, first.excluded)


async def all_listable(conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID]) -> bool:
    """Whether every one of ``ids``, distinct, is still listable: the check before a unit that cites them is served
    (Part 06 §6.5 "Streaming")."""
    row = await (
        await conn.execute("SELECT count(*) FROM listable_documents WHERE document_id = ANY (%s::uuid[])", [list(ids)])
    ).fetchone()
    return row is not None and int(row[0]) == len(ids)
