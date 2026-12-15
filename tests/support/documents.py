"""Documents for the API tests of EP-02, EP-03 and EP-04 (M2.1): the one fixture document the registry-driven tests
read, and the rows a test plants (an alias, a summary cache row). Synthetic text only (I-6).

``FIXTURE_DOCUMENT`` is the id ``tests.support.api.url`` puts in every ``{document_id}``; ``seed_fixture_document``
stores it once per database (live, embedded with FakeVoyage's projection), so a registry-driven call of EP-02, EP-03
or EP-04 reaches its success leg.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg

from es.db.summaries import SummaryVersions
from es.llm.summary_cache import InForce
from tests.db.search_rows import Doc, outlet

__all__ = [
    "BODY",
    "FIXTURE_DOCUMENT",
    "FIXTURE_VERSIONS",
    "FixtureInForce",
    "alias",
    "cards",
    "plant_summary",
    "seed_fixture_document",
    "uuid_of",
    "wire",
]

FIXTURE_DOCUMENT = UUID("01900000-0000-7000-8000-000000000000")
# The summary versions a test plants rows under, and the reader that says they are in force (ADR-043 §2).
FIXTURE_VERSIONS = SummaryVersions(model="fixture-model", prompt_version=1, guard_version=1)


class FixtureInForce(InForce):
    async def read(self, conn: Any) -> SummaryVersions | None:
        return FIXTURE_VERSIONS


type Conn = psycopg.Connection[Any]


BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."


def wire(document_id: UUID) -> str:
    return f"doc_{document_id}"


def uuid_of(node: dict[str, Any]) -> UUID:
    return UUID(node["document_id"].removeprefix("doc_"))


def seed_fixture_document(dsn: str) -> None:
    """Store ``FIXTURE_DOCUMENT`` (live, with a vector) unless the database holds it already."""
    from tests.db.test_search_pipeline import put

    with psycopg.connect(dsn) as conn:
        if conn.execute("SELECT 1 FROM documents WHERE document_id = %s", [FIXTURE_DOCUMENT]).fetchone():
            return
        now: datetime = conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
        source = outlet(conn, "fixture-document.example")
        body = "A ferry timetable changed on Monday after the harbor board met with residents."
        put(conn, source, [Doc("Harbor ferry timetable", now - timedelta(hours=1), body, document_id=FIXTURE_DOCUMENT)])


def alias(conn: Conn, alias_id: UUID, survivor: UUID) -> None:
    """A ``document_aliases`` row (§3.3 step 5's insert; the merged-away id itself is never a document)."""
    conn.execute(
        "INSERT INTO document_aliases (alias_id, survivor_id, reason) VALUES (%s, %s, 'merged')", [alias_id, survivor]
    )


def plant_summary(
    conn: Conn,
    document_id: UUID,
    *,
    state: str = "ready",
    text: str | None = "Officials changed the ferry timetable.",
    versions: SummaryVersions = FIXTURE_VERSIONS,
    source_sha256: bytes | None = None,
    generated_ago: timedelta = timedelta(hours=1),
) -> None:
    """A ``summaries`` row for ``document_id``; its ``source_sha256`` is the document's ``body_sha256`` unless given."""
    conn.execute(
        "INSERT INTO summaries (document_id, state, text, model, prompt_version, guard_version, source_sha256, "
        "generated_at) SELECT %(doc)s, %(state)s::summary_state, %(text)s, %(model)s, %(prompt)s, %(guard)s, "
        "coalesce(%(sha)s, d.body_sha256), now() - %(ago)s::interval FROM documents d WHERE d.document_id = %(doc)s",
        {
            "doc": document_id, "state": state, "text": text if state == "ready" else None, "model": versions.model,
            "prompt": versions.prompt_version, "guard": versions.guard_version, "sha": source_sha256,
            "ago": generated_ago,
        },
    )  # fmt: skip


def cards(client: Any, ids: list[str]) -> list[dict[str, Any]]:
    """The cards EP-03 answers for ``ids`` (wire ids), 25 to a call (§1.2.1's bound), in the order asked."""
    out: list[dict[str, Any]] = []
    for start in range(0, len(ids), 25):
        response = client.get("/v1/documents", params={"ids": ",".join(ids[start : start + 25])})
        assert response.status_code == 200, response.text
        out += [edge["node"] for edge in response.json()["edges"]]
    return out
