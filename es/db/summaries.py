"""The summary cache: its one validity read and its writes (spec Part 06 §6.8, Part 03 §3.9.3; REQ-B1-23, REQ-A3-30,
REQ-C1-24, REQ-C4-15; M2.1 owns the read, M3.7 the writes).

**Validity.** A ``summaries`` row is served only while all of this holds, read in one statement (``VALID_SQL``):
``state`` is not ``generating``; ``source_sha256`` equals the document's ``body_sha256``; ``model``, ``prompt_version``
and ``guard_version`` are the current ones; the document is in ``llm_eligible_documents``; and a ``failed`` row was
generated within 7 days. A ``ready`` row is a summary to show; a valid negative row (``unsummarizable``, a recent
``failed``) stands under the same key and shows as ``not_generated`` (§1.9.2), and EP-05 gives its reason. There is no
second implementation (the lint row ``summary-validity`` of ``tests/lint/reads.py`` holds it); ``sweep`` deletes by the
same condition.

**Versions.** The caller supplies the current ``SummaryVersions`` (``es.llm.summary_cache`` reads them). With none,
nothing is valid, so every document reads ``not_generated``.

**Generating.** ``claim`` is §3.9.3's statement: at most one request holds a document's row, for ``lease_s``. The holder
is ``owner_request_id``, and ``extend``, ``complete`` and ``abandon`` change nothing for anybody else. ``complete`` also
needs the document to be eligible still with the body that was claimed, so a text about a removed, denied or replaced
body is never stored. Suppression, a registry change and a material re-capture delete the row in their own transactions.
No statement here reads article text, and nothing here calls a model.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import psycopg

__all__ = [
    "FAILED_STANDS",
    "VALID_SQL",
    "CachedState",
    "CachedSummary",
    "SummaryVersions",
    "abandon",
    "claim",
    "complete",
    "extend",
    "generating",
    "source_sha256",
    "sweep",
    "valid_summaries",
]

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
_STANDS = """s.state <> 'generating' AND s.source_sha256 = d.body_sha256
   AND s.model = %(model)s AND s.prompt_version = %(prompt)s AND s.guard_version = %(guard)s
   AND (s.state <> 'failed' OR s.generated_at > now() - %(failed_stands)s::interval)"""
VALID_SQL = f"""
SELECT s.document_id, s.state::text, s.text, s.generated_at, s.model
  FROM summaries s JOIN llm_eligible_documents d USING (document_id)
 WHERE s.document_id = ANY (%(ids)s::uuid[]) AND {_STANDS}
"""  # noqa: S608 -- constants only
_SWEEP = f"""
DELETE FROM summaries s
 WHERE CASE WHEN s.state = 'generating' THEN s.lease_expires_at <= now()
            ELSE NOT EXISTS (SELECT 1 FROM llm_eligible_documents d
                              WHERE d.document_id = s.document_id AND {_STANDS}) END
"""  # noqa: S608 -- constants only

# §3.9.3's statement, verbatim but for the placeholders' spelling and the 7 days, which are ``FAILED_STANDS``.
_CLAIM = """
INSERT INTO summaries AS s (document_id, state, lease_expires_at, owner_request_id, source_sha256, model,
                            prompt_version, guard_version)
VALUES (%(doc)s, 'generating', now() + %(lease)s, %(owner)s, %(sha)s, %(model)s, %(prompt)s, %(guard)s)
ON CONFLICT (document_id) DO UPDATE SET state = 'generating', lease_expires_at = excluded.lease_expires_at,
  owner_request_id = excluded.owner_request_id, source_sha256 = excluded.source_sha256, model = excluded.model,
  prompt_version = excluded.prompt_version, guard_version = excluded.guard_version, text = NULL, generated_at = NULL,
  spend_call_id = NULL
WHERE (s.state = 'generating' AND s.lease_expires_at <= now())
   OR (s.state <> 'generating' AND (s.source_sha256, s.model, s.prompt_version, s.guard_version)
       IS DISTINCT FROM (excluded.source_sha256, excluded.model, excluded.prompt_version, excluded.guard_version))
   OR (s.state = 'failed' AND s.generated_at <= now() - %(failed_stands)s::interval)
RETURNING document_id
"""
_HELD = "document_id = %(doc)s AND state = 'generating' AND owner_request_id = %(owner)s"
_EXTEND = f"UPDATE summaries SET lease_expires_at = now() + %(lease)s WHERE {_HELD}"  # noqa: S608 -- constants only
_ABANDON = f"DELETE FROM summaries WHERE {_HELD}"  # noqa: S608 -- constants only
_COMPLETE = f"""
UPDATE summaries s SET state = %(state)s::summary_state, text = %(text)s, model = coalesce(%(served)s, s.model),
       spend_call_id = %(call)s, generated_at = now(), lease_expires_at = NULL
 WHERE {_HELD} AND EXISTS (SELECT 1 FROM llm_eligible_documents d
                            WHERE d.document_id = s.document_id AND d.body_sha256 = s.source_sha256)
RETURNING s.document_id, s.state::text, s.text, s.generated_at, s.model
"""  # noqa: S608 -- constants only
_GENERATING = "SELECT lease_expires_at > now() FROM summaries WHERE document_id = %s AND state = 'generating'"
_SOURCE = "SELECT body_sha256 FROM llm_eligible_documents WHERE document_id = %s"


def _key(versions: SummaryVersions) -> dict[str, Any]:
    return {
        "model": versions.model,
        "prompt": versions.prompt_version,
        "guard": versions.guard_version,
        "failed_stands": FAILED_STANDS,
    }


async def valid_summaries(
    conn: psycopg.AsyncConnection[Any], ids: Sequence[UUID], versions: SummaryVersions | None
) -> dict[UUID, CachedSummary]:
    """The valid cache row of each document among ``ids`` that has one; with no current versions, none."""
    if versions is None or not ids:
        return {}
    params = {"ids": list(dict.fromkeys(ids)), **_key(versions)}
    rows = await (await conn.execute(VALID_SQL, params)).fetchall()
    return {r[0]: CachedSummary(r[0], r[1], r[2], r[3], r[4]) for r in rows}


async def source_sha256(conn: psycopg.AsyncConnection[Any], document_id: UUID) -> bytes | None:
    """The hash of the body a summary of ``document_id`` would be about; None when the document is not eligible."""
    row = await (await conn.execute(_SOURCE, [document_id])).fetchone()
    return None if row is None else bytes(row[0])


async def generating(conn: psycopg.AsyncConnection[Any], document_id: UUID) -> Literal["held", "lapsed"] | None:
    """Whether a request holds the document's row now, or held it until its lease lapsed; None when none does."""
    row = await (await conn.execute(_GENERATING, [document_id])).fetchone()
    return None if row is None else "held" if row[0] else "lapsed"


async def claim(
    conn: psycopg.AsyncConnection[Any], document_id: UUID, owner: UUID, versions: SummaryVersions, *, sha256: bytes,
    lease_s: float,
) -> bool:  # fmt: skip
    """Make ``owner`` the one request that generates the document's summary; False when another holds the row, or when
    the row is valid by now."""
    params = {
        "doc": document_id, "owner": owner, "sha": sha256, "lease": timedelta(seconds=lease_s), **_key(versions),
    }  # fmt: skip
    return await (await conn.execute(_CLAIM, params)).fetchone() is not None


async def extend(conn: psycopg.AsyncConnection[Any], document_id: UUID, owner: UUID, lease_s: float) -> bool:
    """The lease anew, before a second call; False when ``owner`` lost the row."""
    params = {"doc": document_id, "owner": owner, "lease": timedelta(seconds=lease_s)}
    return (await conn.execute(_EXTEND, params)).rowcount == 1


async def complete(
    conn: psycopg.AsyncConnection[Any], document_id: UUID, owner: UUID, *, state: CachedState, call_id: UUID,
    text: str | None = None, model: str | None = None,
) -> CachedSummary | None:  # fmt: skip
    """The row's outcome: ``ready`` with its ``text`` and the ``model`` that served it, or a negative state without
    text. None, and nothing written, when ``owner`` lost the row or the document changed meanwhile."""
    params = {
        "doc": document_id, "owner": owner, "state": state, "text": text, "served": model, "call": call_id,
    }  # fmt: skip
    row = await (await conn.execute(_COMPLETE, params)).fetchone()
    return None if row is None else CachedSummary(row[0], row[1], row[2], row[3], row[4])


async def abandon(conn: psycopg.AsyncConnection[Any], document_id: UUID, owner: UUID) -> None:
    """Delete the row ``owner`` holds without an outcome, so that the next request may generate at once."""
    await conn.execute(_ABANDON, {"doc": document_id, "owner": owner})


async def sweep(conn: psycopg.AsyncConnection[Any], versions: SummaryVersions) -> int:
    """Delete every row that is not valid at ``versions``, and each ``generating`` row whose lease lapsed; returns how
    many."""
    return (await conn.execute(_SWEEP, _key(versions))).rowcount
