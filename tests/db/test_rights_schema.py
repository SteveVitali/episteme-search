"""Personal data and provenance in the schema (M0.4 AC 16, 17; REQ-B2-16, REQ-B2-17; spec §2.7, §3.2.1)."""

from __future__ import annotations

import re
from typing import Any

import psycopg
import pytest

from es import ids

type Conn = psycopg.Connection[Any]

PERSONAL = re.compile(r"e_?mail|phone|telephone|address|street|postal|zip|profile|person|birth|ssn", re.IGNORECASE)
# The tables that hold what the pipeline derives from articles and outlets (Parts 02, 04, 05, 06): none may hold an
# email address, telephone number, postal address or person profile (§2.7). Bylines are `documents.authors`.
ARTICLE_TABLES = (
    "outlets", "documents", "document_texts", "document_aliases", "syndication_groups", "dedup_sketches",
    "dedup_review_pairs", "search_docs", "search_text", "doc_embeddings", "summaries", "suppressions",
    "monitor_matches", "search_sets",
)  # fmt: skip
# Outside them, the only such column is the notice sender's own contact on a legal request (Part 02 §2.9), which
# nothing extracts from an article. A new one anywhere needs this review again.
REVIEWED_ELSEWHERE = {("legal_requests", "requester_email")}


def _columns(conn: Conn) -> list[tuple[str, str]]:
    return conn.execute(
        "SELECT c.table_name, c.column_name FROM information_schema.columns c "
        "JOIN information_schema.tables t USING (table_schema, table_name) "
        "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' ORDER BY 1, 2"
    ).fetchall()


def test_schema_review_finds_no_personal_data_field(conn: Conn) -> None:
    columns = _columns(conn)
    assert {t for t, _ in columns} >= set(ARTICLE_TABLES)
    flagged = {(t, c) for t, c in columns if PERSONAL.search(c)}
    assert not {(t, c) for t, c in flagged if t in ARTICLE_TABLES}
    assert flagged == REVIEWED_ELSEWHERE
    assert not [t for t, _ in columns if PERSONAL.search(t)]  # no person or profile table


def test_bylines_are_document_metadata_only(conn: Conn) -> None:
    authors = [(t, c) for t, c in _columns(conn) if c in ("authors", "byline", "bylines", "author")]
    assert authors == [("documents", "authors")]


def _nullability(conn: Conn, table: str) -> dict[str, bool]:
    return dict(
        conn.execute(
            "SELECT column_name, is_nullable = 'YES' FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s",
            [table],
        ).fetchall()
    )


def test_the_provenance_columns_are_present_and_required_as_0001_states(conn: Conn) -> None:
    documents = _nullability(conn, "documents")
    # Required on every document: its adapter and its origin URL. The WARC pointer is nullable because an Episteme
    # document (adapter 2) has none; CC-NEWS's writer (M0.8) always sets it.
    assert {c: documents[c] for c in ("adapter_id", "url", "url_key", "crawled_at")} == dict.fromkeys(
        ("adapter_id", "url", "url_key", "crawled_at"), False
    )
    assert {c: documents[c] for c in ("origin_file_id", "origin_offset", "origin_length", "origin_record_id",
                                       "fetched_url")} == dict.fromkeys(
        ("origin_file_id", "origin_offset", "origin_length", "origin_record_id", "fetched_url"), True
    )  # fmt: skip
    suppressions = _nullability(conn, "suppressions")
    assert {c: suppressions[c] for c in ("origin_path", "origin_offset", "origin_length")} == dict.fromkeys(
        ("origin_path", "origin_offset", "origin_length"), True
    )


SCOPE_HASH = ids.url_key_hash("gazette.example/a-story")


def _suppress(conn: Conn, basis: str, *, pointer: bool, scope: str = "url_key", is_lift: bool = False) -> None:
    conn.execute(
        """
        INSERT INTO suppressions (received_at, effective_at, suppression_id, scope, effect, basis, scope_hash,
                                  actor, origin_path, origin_offset, origin_length)
        VALUES (now(), now(), uuidv7(), %(scope)s, 'remove', %(basis)s, %(hash)s, 'test', %(path)s, %(off)s, %(len)s)
        """,
        {
            "scope": scope,
            "basis": basis,
            "hash": SCOPE_HASH,
            "path": "crawl-data/CC-NEWS/synthetic.warc.gz" if pointer else None,
            "off": 100 if pointer else None,
            "len": 200 if pointer else None,
        },
    )


@pytest.mark.parametrize("basis", ["privacy_request", "legal_order"])
def test_the_put_back_pointer_check_refuses_a_pointer_on_a_privacy_or_legal_row(conn: Conn, basis: str) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        _suppress(conn, basis, pointer=True)
    _suppress(conn, basis, pointer=False)  # without a pointer it is accepted


@pytest.mark.parametrize("basis", ["dmca_notice", "publisher_request", "policy", "signal_optout"])
def test_other_bases_keep_the_pointer(conn: Conn, basis: str) -> None:
    _suppress(conn, basis, pointer=True)


_ERASE = (
    "UPDATE suppressions SET origin_path = NULL, origin_offset = NULL, origin_length = NULL "
    "WHERE scope_hash = %s AND origin_path IS NOT NULL"
)


def test_the_erase_trigger_refuses_an_erase_no_privacy_or_legal_row_covers(conn: Conn) -> None:
    _suppress(conn, "dmca_notice", pointer=True)
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute(_ERASE, [SCOPE_HASH])
    _suppress(conn, "privacy_request", pointer=False)
    conn.execute(_ERASE, [SCOPE_HASH])  # now covered: the one erase of §2.7
    assert conn.execute("SELECT count(*) FROM suppressions WHERE origin_path IS NOT NULL").fetchone() == (0,)
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute("UPDATE suppressions SET reason = 'changed' WHERE scope_hash = %s", [SCOPE_HASH])
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute("DELETE FROM suppressions WHERE scope_hash = %s", [SCOPE_HASH])
