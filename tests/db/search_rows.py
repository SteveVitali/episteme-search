"""Search rows for the lexical leg's database tests (M1.4): synthetic documents with chosen text and dates.

The text vectors come from the publishing code's own builders (``es.ingest.texts``: ``lexical_parts`` and
``TSVECTOR_SQL``), and the rows follow §3.5.1's transitions: inserted unlisted, then published (``live``, an
``ingest_seq``, ``sync_search_rows``) in one transaction. ``remove`` is §3.5.1's ``remove`` transition as 0001
states it; M1.7a's suppression writer replaces it. Synthetic text only (I-6).
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg

from es.ingest.texts import TSVECTOR_SQL, DocumentText, lexical_parts
from tests.db import rows

__all__ = ["Doc", "bulk", "mirror_mismatches", "outlet", "publish", "remove", "store"]

type Conn = psycopg.Connection[Any]

_KEYS = itertools.count(1)


@dataclass(frozen=True)
class Doc:
    """One synthetic document. ``body=None`` stores it teaser-only (Q-33)."""

    title: str
    published_at: datetime
    body: str | None = None
    description: str | None = None
    ai_input: str = "allow"
    document_id: UUID | None = None  # None: uuidv7(), rising in insertion order
    url_key: str | None = None  # None: search.example/<n>


def outlet(conn: Conn, domain: str) -> UUID:
    return rows.outlet(conn, domain)


_INSERT = """
INSERT INTO documents (document_id, outlet_id, registry_version, published_at, crawled_at, first_seen_at, simhash64,
                       word_count, content_class, teaser_reason, ai_input, ai_input_basis, published_at_basis,
                       adapter_id, url_canon_vid, extraction_vid, rights_vid, body_sha256, url_key_hash, url_key, url,
                       title, publisher_description, rights_signals)
VALUES (coalesce(%(id)s::uuid, uuidv7()), %(outlet)s, %(registry)s, %(published_at)s, %(published_at)s,
        %(published_at)s, hashtextextended(%(key)s, 0), %(words)s, %(class)s, %(reason)s, %(ai)s, 'default',
        'metadata', 1, %(v0)s, %(v1)s, %(v2)s, sha256(convert_to(%(key)s, 'UTF8')),
        substring(sha256(convert_to(%(key)s, 'UTF8')) FROM 1 FOR 16), %(key)s, 'https://' || %(key)s, %(title)s,
        %(description)s, '[]'::jsonb)
RETURNING document_id
"""

# write.py's two statements (es/ingest/write.py ``_SEARCH_TEXT``, ``_SEARCH_DOCS``): the rows enter unlisted.
_SEARCH_TEXT = f"""
INSERT INTO search_text (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, tsv_head, tsv)
SELECT d.published_at, d.document_id, d.outlet_id, d.syndication_group_id, d.is_group_canonical,
       {TSVECTOR_SQL}, {TSVECTOR_SQL}
  FROM documents d WHERE d.document_id = %s
"""  # noqa: S608 -- TSVECTOR_SQL is a constant of bind placeholders
_SEARCH_DOCS = """
INSERT INTO search_docs (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, ai_input,
                         teaser_only)
SELECT published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, ai_input = 'allow',
       content_class = 'teaser_only'
  FROM documents WHERE document_id = %s
"""


def _versions(conn: Conn) -> dict[str, int]:
    return {f"v{i}": rows.pipeline_version(conn, c) for i, c in enumerate(("url_canon", "extraction", "rights"))}


def store(conn: Conn, outlet_id: UUID, docs: Sequence[Doc], *, live: bool = True) -> list[UUID]:
    """Insert ``docs`` unlisted with their search rows, then (``live``) publish them; returns their ids in order."""
    versions, registry = _versions(conn), rows.registry_version(conn)
    ids: list[UUID] = []
    with conn.transaction():
        for doc in docs:
            key = doc.url_key or f"search.example/{next(_KEYS)}"
            text = DocumentText(doc.title, doc.description, doc.body, doc.body is None)
            row = conn.execute(
                _INSERT,
                versions
                | {
                    "id": doc.document_id,
                    "outlet": outlet_id,
                    "registry": registry,
                    "published_at": doc.published_at,
                    "key": key,
                    "words": len((doc.body or "").split()),
                    "class": "teaser_only" if doc.body is None else "fulltext",
                    "reason": "paywall" if doc.body is None else None,
                    "ai": doc.ai_input,
                    "title": doc.title,
                    "description": doc.description,
                },
            ).fetchone()
            assert row is not None
            document_id: UUID = row[0]
            if doc.body is not None:  # a full-text document's body (the embedding stage reads it)
                conn.execute("INSERT INTO document_texts (document_id, body) VALUES (%s, %s)", [document_id, doc.body])
            head, full = lexical_parts(text, head=True), lexical_parts(text, head=False)
            conn.execute(_SEARCH_TEXT, [*head.params(), *full.params(), document_id])
            conn.execute(_SEARCH_DOCS, [document_id])
            ids.append(document_id)
    if live:
        publish(conn, ids)
    return ids


def publish(conn: Conn, ids: Sequence[UUID]) -> None:
    """§3.5.1 ``pending`` → ``live`` (§3.10's publication statement) with ``sync_search_rows``, in one transaction."""
    with conn.transaction():
        conn.execute(
            "UPDATE documents d SET status = 'live', indexed_at = now(), ingest_seq = v.seq "
            "FROM (SELECT id, (SELECT coalesce(max(ingest_seq), 0) FROM documents) + n AS seq "
            "      FROM unnest(%s::uuid[]) WITH ORDINALITY AS u (id, n)) v "
            "WHERE d.document_id = v.id AND d.status = 'pending'",
            [list(ids)],
        )
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [list(ids)])


def remove(conn: Conn, ids: Sequence[UUID]) -> None:
    """§3.5.1 ``live`` → ``removed`` with ``sync_search_rows`` in the same transaction (M1.7a writes the
    suppression)."""
    with conn.transaction():
        conn.execute(
            "UPDATE documents SET status = 'removed', removed_at = now() WHERE document_id = ANY (%s::uuid[])",
            [list(ids)],
        )
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [list(ids)])


def bulk(conn: Conn, outlet_id: UUID, count: int, *, title: str, newest: datetime, step_seconds: int = 60) -> None:
    """``count`` live full-text documents titled ``title`` plus a number, one every ``step_seconds`` back from
    ``newest``, their vectors built by the same weighted expression as ``TSVECTOR_SQL`` (title A, body D)."""
    params = _versions(conn) | {
        "outlet": outlet_id,
        "registry": rows.registry_version(conn),
        "count": count,
        "title": title,
        "newest": newest,
        "step": step_seconds,
        "prefix": f"bulk.example/{next(_KEYS)}/",
    }
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO documents (document_id, outlet_id, registry_version, published_at, crawled_at, first_seen_at,
                                   simhash64, word_count, content_class, ai_input, ai_input_basis, published_at_basis,
                                   adapter_id, url_canon_vid, extraction_vid, rights_vid, body_sha256, url_key_hash,
                                   url_key, url, title, rights_signals, status, ingest_seq, indexed_at)
            SELECT uuidv7(), %(outlet)s, %(registry)s, %(newest)s - i * make_interval(secs => %(step)s),
                   %(newest)s, %(newest)s, hashtextextended(%(prefix)s || i, 0), 12, 'fulltext', 'allow', 'default',
                   'metadata', 1, %(v0)s, %(v1)s, %(v2)s, sha256(convert_to(%(prefix)s || i, 'UTF8')),
                   substring(sha256(convert_to(%(prefix)s || i, 'UTF8')) FROM 1 FOR 16), %(prefix)s || i,
                   'https://' || %(prefix)s || i, %(title)s || ' ' || i, '[]'::jsonb, 'live',
                   (SELECT coalesce(max(ingest_seq), 0) FROM documents) + i + 1, now()
              FROM generate_series(0, %(count)s - 1) AS i
            """,
            params,
        )
        conn.execute(
            """
            INSERT INTO search_text (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical,
                                     tsv_head, tsv)
            SELECT published_at, document_id, outlet_id, syndication_group_id, is_group_canonical,
                   setweight(to_tsvector('english', title), 'A'), setweight(to_tsvector('english', title), 'A')
              FROM documents WHERE url_key LIKE %(prefix)s || '%%'
            """,
            params,
        )
        conn.execute(
            """
            INSERT INTO search_docs (published_at, document_id, outlet_id, syndication_group_id, is_group_canonical,
                                     ai_input, teaser_only)
            SELECT published_at, document_id, outlet_id, syndication_group_id, is_group_canonical, true, false
              FROM documents WHERE url_key LIKE %(prefix)s || '%%'
            """,
            params,
        )
        conn.execute(
            "SELECT sync_search_rows(array_agg(document_id)) FROM documents WHERE url_key LIKE %(prefix)s || '%%'",
            params,
        )


def mirror_mismatches(conn: Conn) -> list[tuple[Any, ...]]:
    """Search rows whose mirrored columns differ from their document (0001's ``sync_search_rows`` mapping)."""
    return list(
        conn.execute(
            """
            SELECT 'search_docs', s.document_id FROM search_docs s JOIN documents d USING (document_id)
             WHERE (s.outlet_id, s.published_at, s.syndication_group_id, s.is_group_canonical, s.ai_input,
                    s.teaser_only, s.listable) IS DISTINCT FROM
                   (d.outlet_id, d.published_at, d.syndication_group_id, d.is_group_canonical, d.ai_input = 'allow',
                    d.content_class = 'teaser_only', d.status = 'live')
            UNION ALL
            SELECT 'search_text', s.document_id FROM search_text s JOIN documents d USING (document_id)
             WHERE (s.outlet_id, s.published_at, s.syndication_group_id, s.is_group_canonical, s.listable)
                   IS DISTINCT FROM
                   (d.outlet_id, d.published_at, d.syndication_group_id, d.is_group_canonical, d.status = 'live')
            """
        ).fetchall()
    )
