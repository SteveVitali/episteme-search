"""The one summary-validity read (spec Part 06 §6.8 "Validity", Part 03 §3.9.3; REQ-B1-23, REQ-A3-30; M2.1 owns it).

A ``summaries`` row is served only while all of this holds, read in one statement (``VALID_SQL``): ``state`` is not
``generating``; ``source_sha256`` equals the document's ``body_sha256``; ``model``, ``prompt_version`` and
``guard_version`` are the current ones; the document is in ``llm_eligible_documents``; and a ``failed`` row was
generated within 7 days. A ``ready`` row is a summary to show; a valid negative row (``unsummarizable``, a recent
``failed``) stands under the same key and shows as ``not_generated`` (§1.9.2). M3.7's EP-05 reuses this read for its
cache hits and cached negatives and adds no second implementation (the lint row ``summary-validity`` of
``tests/lint/reads.py`` holds it).

**Current versions** (``SummaryVersions``): the model that serves summaries and ``prompt_version`` arrive with M3.3's
``es/llm``, and the guard's ``pipeline_versions`` row is written at the ``api`` start (M3.5). Until a caller supplies
them (M3.7), nothing is current, so no row is valid and every document reads ``not_generated`` (fail closed; nothing
generates before M3.7 anyway). Tests plant rows with fixture versions (ADR-043 §2). No read here calls a model or
Voyage.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import psycopg

__all__ = ["FAILED_STANDS", "VALID_SQL", "CachedSummary", "SummaryVersions", "valid_summaries"]

FAILED_STANDS = timedelta(days=7)  # §6.8: "`failed` also needs `generated_at` within 7 days"

type CachedState = Literal["ready", "unsummarizable", "failed"]


@dataclass(frozen=True, slots=True)
class SummaryVersions:
    """The current model id, ``prompt_version`` and ``guard_version`` (the guard's ``pipeline_versions`` id)."""

    model: str
    prompt_version: int
    guard_version: int


@dataclass(frozen=True, slots=True)
class CachedSummary:
    """A valid cache row: ``text`` is set exactly when ``state`` is ``ready`` (0001's CHECK)."""

    document_id: UUID
    state: CachedState
    text: str | None
    generated_at: datetime | None
    model: str


# §6.8's validity, one statement. The document side is llm_eligible_documents (Part 03 §3.5.4: "summary validity").
VALID_SQL = """
SELECT s.document_id, s.state::text, s.text, s.generated_at, s.model
  FROM summaries s JOIN llm_eligible_documents d USING (document_id)
 WHERE s.document_id = ANY (%(ids)s::uuid[]) AND s.state <> 'generating' AND s.source_sha256 = d.body_sha256
   AND s.model = %(model)s AND s.prompt_version = %(prompt)s AND s.guard_version = %(guard)s
   AND (s.state <> 'failed' OR s.generated_at > now() - %(failed_stands)s::interval)
"""


async def valid_summaries(
    conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID], versions: SummaryVersions | None
) -> dict[UUID, CachedSummary]:
    """The valid cache row of each document among ``ids`` that has one; with no current versions, none."""
    if versions is None or not ids:
        return {}
    params = {
        "ids": list(dict.fromkeys(ids)),
        "model": versions.model,
        "prompt": versions.prompt_version,
        "guard": versions.guard_version,
        "failed_stands": FAILED_STANDS,
    }
    rows = await (await conn.execute(VALID_SQL, params)).fetchall()
    return {r[0]: CachedSummary(r[0], r[1], r[2], r[3], r[4]) for r in rows}
