"""Rows for the window and retention tests (M1.7a): aged documents, the nine dependent tables of
``purge_documents``, and reads of what is left.

Rows are aged by their own dates (``published_at``, ``created_at``, ``listed_at``, ``finished_at``, ``at``), set
relative to the database's ``now()``; the database clock is never moved (Part 11 §11.3 "Database time"). Text is
synthetic (I-6).
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg

from tests.db import rows
from tests.db.search_rows import Doc, outlet, store
from tests.db.test_search_pipeline import embed

__all__ = [
    "BODY",
    "DEPENDENT_TABLES",
    "aged",
    "db_now",
    "dependent_counts",
    "existing",
    "group_rows",
    "nine",
    "stored_file",
]

type Conn = psycopg.Connection[Any]

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."
# Part 03 §3.6.2: the nine tables whose rows follow a document by cascade (REQ-F2-06).
DEPENDENT_TABLES = (
    "document_texts",
    "document_aliases",
    "dedup_sketches",
    "dedup_review_pairs",
    "search_docs",
    "search_text",
    "doc_embeddings",
    "summaries",
    "monitor_matches",
)
_SEQ = itertools.count(1)


def db_now(conn: Conn) -> datetime:
    row = conn.execute("SELECT now()").fetchone()
    assert row is not None
    value: datetime = row[0]
    return value


def aged(
    conn: Conn, outlet_id: UUID, days: float, *, title: str = "Orchard frost report", vectors: bool = False
) -> UUID:
    """One live full-text document published ``days`` ago (by the database clock), with its search rows."""
    [document_id] = store(conn, outlet_id, [Doc(title, db_now(conn) - timedelta(days=days), BODY)])
    if vectors:
        embed(conn, [document_id])
    return document_id


def _monitor(conn: Conn) -> UUID:
    n = next(_SEQ)
    account = conn.execute(
        "INSERT INTO accounts (tos_accepted_at, eligibility_affirmed_at, github_user_id, account_id, github_login, "
        "tos_version) VALUES (now(), now(), %s, uuidv7(), %s, 'test') RETURNING account_id",
        [900_000 + n, f"retention-{n}"],
    ).fetchone()
    assert account is not None
    monitor = conn.execute(
        "INSERT INTO monitors (watch_from, monitor_id, account_id, channel, name, q, query_tsq) "
        "VALUES (0, uuidv7(), %s, 'poll', 'synthetic', 'orchard', to_tsquery('english', 'orchard')) "
        "RETURNING monitor_id",
        [account[0]],
    ).fetchone()
    assert monitor is not None
    return UUID(str(monitor[0]))


def nine(conn: Conn, document_id: UUID, other_id: UUID) -> None:
    """Give ``document_id`` a row in each of the nine dependent tables (``document_texts``, ``search_docs`` and
    ``search_text`` come with ``aged``); ``other_id`` is its review pair's other side."""
    with conn.transaction():
        embed(conn, [document_id])
        conn.execute(
            "INSERT INTO document_aliases (alias_id, survivor_id, reason) VALUES (uuidv7(), %s, 'merge')",
            [document_id],
        )
        conn.execute("INSERT INTO dedup_sketches (document_id, minhash_bands) VALUES (%s, '{1,2,3}')", [document_id])
        conn.execute(
            "INSERT INTO dedup_review_pairs (document_id, other_document_id, resemblance, containment, dedup_vid) "
            "VALUES (%s, %s, 0.5, 0.5, %s)",
            [document_id, other_id, rows.pipeline_version(conn, "dedup")],
        )
        conn.execute(
            "INSERT INTO summaries (document_id, prompt_version, guard_version, state, source_sha256, model, text) "
            "VALUES (%s, 1, 1, 'ready', sha256('synthetic'::bytea), 'synthetic', 'A synthetic summary.')",
            [document_id],
        )
        conn.execute(
            "INSERT INTO monitor_matches (match_seq, match_id, monitor_id, document_id, match_basis) "
            "VALUES (%s, uuidv7(), %s, %s, 'lexical')",
            [next(_SEQ), _monitor(conn), document_id],
        )


def dependent_counts(conn: Conn, document_id: UUID) -> dict[str, int]:
    """Rows of ``document_id`` in each dependent table (both sides of a review pair)."""
    counts: dict[str, int] = {}
    for table in DEPENDENT_TABLES:
        where = (
            "document_id = %(id)s OR other_document_id = %(id)s"
            if table == "dedup_review_pairs"
            else ("survivor_id = %(id)s" if table == "document_aliases" else "document_id = %(id)s")
        )
        row = conn.execute(f"SELECT count(*) FROM {table} WHERE {where}", {"id": document_id}).fetchone()  # noqa: S608
        counts[table] = int(row[0]) if row else 0
    return counts


def existing(conn: Conn, ids: Sequence[UUID]) -> set[UUID]:
    return {r[0] for r in conn.execute("SELECT document_id FROM documents WHERE document_id = ANY (%s)", [list(ids)])}


def group_rows(conn: Conn) -> list[tuple[Any, ...]]:
    """Every group with its canonical, member count, and the counts of its members and of its canonical flags."""
    return [
        tuple(r)
        for r in conn.execute(
            "SELECT g.group_id, g.canonical_document_id, g.member_count, "
            "       (SELECT count(*) FROM documents d WHERE d.syndication_group_id = g.group_id), "
            "       (SELECT count(*) FROM documents d WHERE d.syndication_group_id = g.group_id "
            "          AND d.is_group_canonical), "
            "       (SELECT d.syndication_group_id = g.group_id AND d.is_group_canonical FROM documents d "
            "          WHERE d.document_id = g.canonical_document_id) "
            "FROM syndication_groups g ORDER BY g.created_at, g.group_id"
        ).fetchall()
    ]


def stored_file(conn: Conn, days: float, *, path: str) -> int:
    """An ``ingest_files`` row listed ``days`` ago."""
    row = conn.execute(
        "INSERT INTO ingest_files (listed_at, path, state) VALUES (now() - make_interval(secs => %s), %s, 'done') "
        "RETURNING file_id",
        [days * 86_400, path],
    ).fetchone()
    assert row is not None
    return int(row[0])


def new_outlet(conn: Conn, domain: str) -> UUID:
    return outlet(conn, domain)
