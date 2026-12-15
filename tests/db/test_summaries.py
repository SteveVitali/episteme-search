"""The one validity read of the summary cache (``es.db.summaries``; Part 06 §6.8 "Validity"; REQ-A3-30; M2.1 AC4).

A row is valid for a document exactly when it is not ``generating``, its ``source_sha256`` is the document's
``body_sha256``, its model, prompt and guard versions are the current ones, and, if ``failed``, it is under 7 days old;
the document side is ``llm_eligible_documents`` (a document that left it has no valid row). Synthetic text only (I-6).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.db.summaries import FAILED_STANDS, valid_summaries
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, remove
from tests.db.test_search_pipeline import BODY, put
from tests.support.database import Database
from tests.support.documents import FIXTURE_VERSIONS, plant_summary
from tests.support.pipeline import run

type Conn = psycopg.Connection[Any]


def _valid(db: Database, ids: list[UUID], versions: Any = FIXTURE_VERSIONS) -> dict[UUID, Any]:
    async def read() -> dict[UUID, Any]:
        async with await connect(db.dsn) as conn:
            return await valid_summaries(conn, ids, versions)

    found: dict[UUID, Any] = run(read())
    return found


@pytest.fixture
def docs(conn: Conn) -> list[UUID]:
    now = conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    source = outlet(conn, "summaries.example")
    return put(conn, source, [Doc(f"Harbor ferry timetable {i}", now - timedelta(hours=i + 1), BODY) for i in range(4)])


def test_a_ready_row_at_the_current_versions_is_valid(conn: Conn, db: Database, docs: list[UUID]) -> None:
    plant_summary(conn, docs[0], text="Officials changed the timetable.")
    found = _valid(db, docs)
    assert set(found) == {docs[0]}
    row = found[docs[0]]
    assert (row.state, row.text, row.model) == ("ready", "Officials changed the timetable.", FIXTURE_VERSIONS.model)


def test_negative_rows_are_valid_and_a_generating_lease_is_not(conn: Conn, db: Database, docs: list[UUID]) -> None:
    plant_summary(conn, docs[0], state="unsummarizable")
    plant_summary(conn, docs[1], state="failed")
    plant_summary(conn, docs[2], state="generating")
    found = _valid(db, docs)
    assert {d: r.state for d, r in found.items()} == {docs[0]: "unsummarizable", docs[1]: "failed"}


def test_a_failed_row_stands_for_7_days(conn: Conn, db: Database, docs: list[UUID]) -> None:
    assert timedelta(days=7) == FAILED_STANDS
    plant_summary(conn, docs[0], state="failed", generated_ago=timedelta(days=7) - timedelta(minutes=5))
    plant_summary(conn, docs[1], state="failed", generated_ago=timedelta(days=7) + timedelta(minutes=5))
    plant_summary(conn, docs[2], state="ready", generated_ago=timedelta(days=40))  # a ready row does not age out
    assert set(_valid(db, docs)) == {docs[0], docs[2]}


@pytest.mark.parametrize(
    "stale",
    [
        {"versions": replace(FIXTURE_VERSIONS, model="older-model")},
        {"versions": replace(FIXTURE_VERSIONS, prompt_version=2)},
        {"versions": replace(FIXTURE_VERSIONS, guard_version=2)},
        {"source_sha256": b"\x01" * 32},
    ],
    ids=["model", "prompt", "guard", "source"],
)
def test_a_row_of_other_versions_or_another_body_is_not_valid(
    conn: Conn, db: Database, docs: list[UUID], stale: dict[str, Any]
) -> None:
    plant_summary(conn, docs[0], **stale)
    assert _valid(db, docs) == {}


def test_a_document_that_left_llm_eligible_documents_has_no_valid_row(
    conn: Conn, db: Database, docs: list[UUID]
) -> None:
    plant_summary(conn, docs[0])
    plant_summary(conn, docs[1])
    remove(conn, [docs[0]])
    with conn.transaction():  # rights re-resolved to deny, the mirror synced in the same transaction
        conn.execute("UPDATE documents SET ai_input = 'deny' WHERE document_id = %s", [docs[1]])
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[docs[1]]])
    assert _valid(db, docs) == {}


def test_without_current_versions_nothing_is_valid(conn: Conn, db: Database, docs: list[UUID]) -> None:
    """Until M3.3 and M3.5 supply the current versions the read fails closed (ADR-043 §2)."""
    plant_summary(conn, docs[0])
    assert _valid(db, docs, versions=None) == {}
    assert _valid(db, [], versions=FIXTURE_VERSIONS) == {}
