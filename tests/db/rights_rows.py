"""Stored documents with a resolved rights record, their search rows and a summary (M0.4's database tests).

Synthetic rows over the test registry's reserved names (I-6). M0.8's writer replaces this for the pipeline.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from es import ids
from es.db.versions import ensure_version_sync
from es.ingest.rights import RightsRecord
from tests.conftest import TEST_EPOCH

type Conn = psycopg.Connection[Any]


def store_document(
    conn: Conn, outlet_domain: str, record: RightsRecord, key: str, *, summary: bool = True, url_key: str | None = None
) -> UUID:
    """Insert one live document of ``outlet_domain`` with ``record``'s rights columns, its two search rows (listable)
    and, when ``summary``, a ready summary. ``url_key`` defaults to ``<outlet_domain>/<key>``. Returns the document
    id."""
    vids = [ensure_version_sync(conn, c, "test-1") for c in ("url_canon", "extraction")]
    seq = conn.execute("UPDATE ingest_clock SET seq = seq + 1 RETURNING seq").fetchone()
    assert seq is not None
    url_key = url_key or f"{outlet_domain}/{key}"
    doc_id = ids.document_id(url_key, TEST_EPOCH)
    cols = record.columns()
    conn.execute(
        """
        INSERT INTO documents (document_id, outlet_id, registry_version, published_at, crawled_at, first_seen_at,
                               ingest_seq, status, simhash64, word_count, content_class, teaser_reason, ai_input,
                               ai_input_basis, blurb_allowed, blurb_max_chars, rights_signals, published_at_basis,
                               adapter_id, url_canon_vid, extraction_vid, rights_vid, body_sha256, url_key_hash,
                               url_key, url, title)
        SELECT %(id)s, o.outlet_id, %(registry_version)s, now() - interval '1 day', now(), now(), %(seq)s, 'live', 1,
               100, %(content_class)s, %(teaser_reason)s, %(ai_input)s, %(ai_input_basis)s, %(blurb_allowed)s,
               %(blurb_max_chars)s, %(rights_signals)s, 'metadata', 1, %(v0)s, %(v1)s, %(rights_vid)s,
               sha256(convert_to(%(key)s, 'UTF8')), %(hash)s, %(key)s, 'https://' || %(key)s, 'Synthetic ' || %(key)s
          FROM outlets o WHERE o.domain = %(domain)s
        """,
        cols
        | {
            "id": doc_id,
            "seq": seq[0],
            "rights_signals": Jsonb(cols["rights_signals"]),
            "v0": vids[0],
            "v1": vids[1],
            "key": url_key,
            "hash": ids.url_key_hash(url_key),
            "domain": outlet_domain,
        },
    )
    conn.execute(
        "INSERT INTO search_docs (published_at, document_id, outlet_id, listable, ai_input, teaser_only) "
        "SELECT published_at, document_id, outlet_id, true, ai_input = 'allow', content_class = 'teaser_only' "
        "FROM documents WHERE document_id = %s",
        [doc_id],
    )
    conn.execute(
        "INSERT INTO search_text (published_at, document_id, outlet_id, listable, tsv_head, tsv) "
        "SELECT published_at, document_id, outlet_id, true, to_tsvector('simple', title), to_tsvector('simple', title) "
        "FROM documents WHERE document_id = %s",
        [doc_id],
    )
    if summary:
        conn.execute(
            "INSERT INTO summaries (document_id, prompt_version, guard_version, state, source_sha256, model, text) "
            "VALUES (%s, 1, 1, 'ready', sha256('x'::bytea), 'synthetic', 'A synthetic summary.')",
            [doc_id],
        )
    return doc_id


def document_state(conn: Conn, doc_id: UUID) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT d.status::text, d.ai_input::text, d.ai_input_basis::text, d.content_class::text, d.registry_version,
               d.rights_vid, s.listable, s.ai_input, t.listable, (SELECT count(*) FROM summaries m
                                                                 WHERE m.document_id = d.document_id)
          FROM documents d JOIN search_docs s USING (document_id) JOIN search_text t USING (document_id)
         WHERE d.document_id = %s
        """,
        [doc_id],
    ).fetchone()
    assert row is not None
    keys = ("status", "ai_input", "basis", "content_class", "registry_version", "rights_vid", "docs_listable",
            "docs_ai_input", "text_listable", "summaries")  # fmt: skip
    return dict(zip(keys, row, strict=True))
