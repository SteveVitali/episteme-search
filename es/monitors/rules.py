"""The match rule's expressions, the leg state and the dry run (spec Part 07 §7.1, §7.3 "Collapse", "Dry run";
REQ-C5-01's expressions, REQ-C5-05, REQ-C5-06's refusal; ADR-061).

The per-mode predicate and the collapse key are written once here as SQL expressions over named columns, so the dry
run and M4a.2's sweep (§7.2's statement) evaluate one rule:

| Piece | Expression |
|---|---|
| lexical leg | ``coalesce((CASE <mode> WHEN 'lexical' THEN <tsv> WHEN 'hybrid' THEN <tsv_head> END) @@ <tsq>,false)`` |
| cosine | ``1 - (<emb> <=> <query_embedding>)`` as ``real``, NULL unless both vectors exist |
| semantic leg | ``coalesce(<mode> <> 'lexical' AND <cos> >= <theta>, false)``; ``theta`` NULL while the leg is off |
| collapse key | ``CASE WHEN <collapse> THEN coalesce(<group>, <document>) ELSE <document> END`` |
| outlets | ``(cardinality(<sources>) = 0 OR <outlet> = ANY (<sources>)) AND NOT (<outlet> = ANY (<exclude>))`` |

**The leg** (§7.1): ``off`` while the active space's ``monitor_theta`` is NULL; ``pending`` while θ is set and the
monitor has no ``query_embedding``; ``on`` otherwise. While off, ``semantic`` is refused (400 on ``query.retrieval``).
While off or pending, a non-lexical monitor's EP-08 and EP-11 carry ``retrieval-degraded`` (``served: "lexical"``).

**The dry run** (§7.3) counts what the monitor would match among listable documents (``listable_documents`` and
``search_text.listable``) with ``published_at`` in the last 24 hours of the transaction clock (not after it),
bounded on the indexed ``search_text.published_at`` (O1), without ``watch_from`` and without the seen-set, one per
collapse key. It reads the query embedding already made (none is made for it): it never calls Voyage. More than
``DRY_RUN_LIMIT`` is 400 on ``query.q``; otherwise the notice ``monitor-preview`` with ``matched_last_24h``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

import psycopg

from es.api.envelope import Notices
from es.api.problems import InvalidParam, invalid_request

__all__ = [
    "DEGRADED",
    "DRY_RUN_LIMIT",
    "DRY_RUN_SQL",
    "Leg",
    "QuerySpec",
    "collapse_key",
    "cosine",
    "dry_run",
    "leg_state",
    "lexical_match",
    "outlets_pass",
    "preview",
    "semantic_match",
]

type AsyncConn = psycopg.AsyncConnection[Any]
type Mode = Literal["hybrid", "lexical", "semantic"]

DRY_RUN_LIMIT = 200  # §7.3: at most 200 matches in 24 h
# §1.6.3's template for the degradation notice (the search pipeline's own, Part 05 §5.11).
DEGRADED = ("retrieval-degraded", "The semantic leg was unavailable, so lexical results were served.")


def lexical_match(mode: str, tsv: str, tsv_head: str, tsq: str) -> str:
    return f"coalesce((CASE {mode} WHEN 'lexical' THEN {tsv} WHEN 'hybrid' THEN {tsv_head} END) @@ {tsq}, false)"


def cosine(emb: str, query_embedding: str) -> str:
    return (
        f"CASE WHEN {emb} IS NULL OR {query_embedding} IS NULL THEN NULL "
        f"ELSE (1 - ({emb} <=> {query_embedding}))::real END"
    )


def semantic_match(mode: str, cos: str, theta: str) -> str:
    return f"coalesce({mode} <> 'lexical' AND {cos} >= {theta}, false)"


def collapse_key(collapse: str, group: str, document: str) -> str:
    return f"CASE WHEN {collapse} THEN coalesce({group}, {document}) ELSE {document} END"


def outlets_pass(sources: str, exclude: str, outlet: str) -> str:
    return f"(cardinality({sources}) = 0 OR {outlet} = ANY ({sources})) AND NOT ({outlet} = ANY ({exclude}))"


class Leg(StrEnum):
    OFF = "off"
    PENDING = "pending"
    ON = "on"


def leg_state(theta: float | None, has_embedding: bool) -> Leg:
    if theta is None:
        return Leg.OFF
    return Leg.ON if has_embedding else Leg.PENDING


@dataclass(frozen=True)
class QuerySpec:
    """A monitor's ``query`` as stored: outlets resolved to ids."""

    q: str
    retrieval: Mode
    sources: tuple[UUID, ...]
    exclude_sources: tuple[UUID, ...]
    collapse_syndicated: bool


_P = {"mode": "%(mode)s::retrieval_mode", "qe": "%(qe)s::halfvec", "theta": "%(theta)s::real"}
DRY_RUN_SQL = f"""
WITH candidates AS (
  SELECT t.document_id, t.syndication_group_id,
         {lexical_match(_P["mode"], "t.tsv", "t.tsv_head", "websearch_to_tsquery('english', %(q)s)")} AS lex,
         {cosine("e.emb", _P["qe"])} AS cos
    FROM search_text t
    JOIN listable_documents d USING (document_id)
    LEFT JOIN doc_embeddings e USING (document_id)
   WHERE t.listable AND t.published_at > now() - interval '24 hours' AND t.published_at <= now()
     AND {outlets_pass("%(sources)s::uuid[]", "%(exclude)s::uuid[]", "t.outlet_id")}
)
SELECT count(DISTINCT {collapse_key("%(collapse)s::boolean", "c.syndication_group_id", "c.document_id")})
  FROM candidates c
 WHERE c.lex OR {semantic_match(_P["mode"], "c.cos", _P["theta"])}
"""  # noqa: S608 -- constants only


def dry_run_params(spec: QuerySpec, vector: str | None, theta: float | None) -> dict[str, Any]:
    return {
        "q": spec.q, "mode": spec.retrieval, "qe": vector, "theta": theta, "sources": list(spec.sources),
        "exclude": list(spec.exclude_sources), "collapse": spec.collapse_syndicated,
    }  # fmt: skip


async def dry_run(conn: AsyncConn, spec: QuerySpec, vector: str | None, theta: float | None) -> int:
    """How many matches ``spec`` makes over the last 24 hours (``vector``: the query embedding as a ``halfvec``
    literal, or None)."""
    row = await (await conn.execute(DRY_RUN_SQL, dry_run_params(spec, vector, theta))).fetchone()
    return int(row[0]) if row is not None else 0


def preview(matched: int, notices: Notices) -> None:
    """§7.3's two results: above the limit 400 on ``query.q`` (nothing is stored), else ``monitor-preview``."""
    if matched > DRY_RUN_LIMIT:
        reason = f"too broad: {matched} matches in the last 24 hours; the limit is {DRY_RUN_LIMIT} a day"
        raise invalid_request("The query matches too many documents.", [InvalidParam(name="query.q", reason=reason)])
    notices.add(
        "monitor-preview", "A dry run of the query over the last 24 hours passed.",
        details={"matched_last_24h": matched},
    )  # fmt: skip
