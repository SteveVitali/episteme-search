"""The ``summary`` member of a document card from the cache (spec Part 01 §1.9.1, §1.9.2; Part 06 §6.8, §6.12;
REQ-B1-23, REQ-A3-30).

A card's ``summary`` comes only from a valid cache row (``es.db.summaries.valid_summaries``, the one validity read):
a ``ready`` row renders as ``Summary`` with ``ai_generated: true``, the model that served it and ``provenance`` with
``derivation: generated``, ``method_kind: llm``, ``derived_from`` [the document] and ``retrieved_at`` its
``generated_at``. ``source_id`` is null: generated text has no outlet, as an Ask turn has none (ADR-043 §3). A valid
negative row shows nothing here; the projection then sets ``summary_status`` to ``not_generated`` (§1.9.2). Nothing
here generates a summary or calls a model.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import psycopg

from es.api.projection import LogicalRef, Summary, SummaryProvenance
from es.db.summaries import CachedSummary, SummaryVersions, valid_summaries
from es.ids import IdPrefix, format_id

__all__ = ["cached_summaries", "rendered"]


def rendered(row: CachedSummary) -> Summary | None:
    """The wire ``Summary`` of a valid ``ready`` row; None for a negative one."""
    if row.state != "ready" or row.text is None or row.generated_at is None:
        return None
    provenance = SummaryProvenance(
        source_id=None, source_version=None, retrieved_at=row.generated_at, derivation="generated", method_kind="llm",
        derived_from=[LogicalRef(logical_id=format_id(IdPrefix.DOCUMENT, row.document_id))], citation_verdict=None,
    )  # fmt: skip
    return Summary(
        text=row.text, generated_at=row.generated_at, ai_generated=True, model=row.model, provenance=provenance
    )


async def cached_summaries(
    conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID], versions: SummaryVersions | None
) -> dict[UUID, Summary]:
    """The summaries to show for ``ids``: one per document with a valid ``ready`` row."""
    found = await valid_summaries(conn, ids, versions)
    return {i: s for i, row in found.items() if (s := rendered(row)) is not None}
