"""The retrieval tables as REQ-C2-02 names them (M1.4 AC 1; spec Part 05 §5.1.2, Part 03 §3.2): 0001's
``search_docs`` (narrow, the binary code, fillfactor 90), ``search_text`` (``tsv`` under GIN, compressed lz4, and the
head vector that ranks), ``doc_embeddings`` (``halfvec(1024)``, storage PLAIN), ``embedding_spaces`` (one active row)
and ``lexeme_df``.

The whole catalog is pinned by ``tests/db/catalog_snapshot.json`` (REQ-F2-02); this test states the retrieval subset
from the spec, so a change to it fails with the requirement's name rather than as a snapshot diff.
"""

from __future__ import annotations

from typing import Any

import psycopg

type Conn = psycopg.Connection[Any]

# (table, column) -> (type, NOT NULL, storage when it differs from the type's default, compression)
EXPECTED_COLUMNS = {
    ("search_docs", "published_at"): ("timestamp with time zone", True, None, None),
    ("search_docs", "document_id"): ("uuid", True, None, None),
    ("search_docs", "outlet_id"): ("uuid", True, None, None),
    ("search_docs", "syndication_group_id"): ("uuid", False, None, None),
    ("search_docs", "space_id"): ("smallint", False, None, None),
    ("search_docs", "listable"): ("boolean", True, None, None),
    ("search_docs", "ai_input"): ("boolean", True, None, None),
    ("search_docs", "teaser_only"): ("boolean", True, None, None),
    ("search_docs", "is_group_canonical"): ("boolean", True, None, None),
    ("search_docs", "code"): ("bit(1024)", False, None, None),
    ("search_text", "published_at"): ("timestamp with time zone", True, None, None),
    ("search_text", "document_id"): ("uuid", True, None, None),
    ("search_text", "outlet_id"): ("uuid", True, None, None),
    ("search_text", "syndication_group_id"): ("uuid", False, None, None),
    ("search_text", "listable"): ("boolean", True, None, None),
    ("search_text", "is_group_canonical"): ("boolean", True, None, None),
    ("search_text", "tsv_head"): ("tsvector", True, None, None),
    ("search_text", "tsv"): ("tsvector", True, None, "l"),
    ("doc_embeddings", "embedded_at"): ("timestamp with time zone", True, None, None),
    ("doc_embeddings", "source_simhash64"): ("bigint", True, None, None),
    ("doc_embeddings", "document_id"): ("uuid", True, None, None),
    ("doc_embeddings", "input_tokens"): ("integer", True, None, None),
    ("doc_embeddings", "space_id"): ("smallint", True, None, None),
    ("doc_embeddings", "source_sha256"): ("bytea", True, None, None),
    ("doc_embeddings", "emb"): ("halfvec(1024)", True, "p", None),
    ("lexeme_df", "word"): ("text", True, None, None),
    ("lexeme_df", "ndoc"): ("integer", True, None, None),
    ("lexeme_df", "built_at"): ("timestamp with time zone", True, None, None),
}


def test_the_retrieval_columns_have_their_types_storage_and_compression(conn: Conn) -> None:
    rows = conn.execute(
        """
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
               CASE WHEN a.attstorage <> t.typstorage THEN a.attstorage::text END, nullif(a.attcompression::text, '')
          FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_type t ON t.oid = a.atttypid
         WHERE c.relname IN ('search_docs', 'search_text', 'doc_embeddings', 'lexeme_df') AND a.attnum > 0
           AND NOT a.attisdropped
        """
    ).fetchall()
    assert {(r[0], r[1]): tuple(r[2:]) for r in rows} == EXPECTED_COLUMNS


def test_fillfactor_indexes_and_keys(conn: Conn) -> None:
    options = dict(
        conn.execute(
            "SELECT relname, coalesce(reloptions, '{}') FROM pg_class "
            "WHERE relname IN ('search_docs', 'search_text', 'doc_embeddings', 'lexeme_df', 'embedding_spaces')"
        ).fetchall()
    )
    assert options == {
        "search_docs": ["fillfactor=90"],
        "search_text": ["fillfactor=90"],
        "doc_embeddings": [],
        "lexeme_df": [],
        "embedding_spaces": [],
    }
    indexes = dict(
        conn.execute(
            "SELECT indexrelid::regclass::text, pg_get_indexdef(indexrelid) FROM pg_index "
            "WHERE indrelid IN ('search_docs'::regclass, 'search_text'::regclass, 'lexeme_df'::regclass)"
        ).fetchall()
    )
    assert "USING gin (tsv)" in indexes["search_text_tsv"]  # matching reads tsv through GIN (§5.2.1)
    assert not any("tsv_head" in d for d in indexes.values())  # the head vector ranks; it is never indexed
    assert "(word)" in indexes["lexeme_df_pkey"]
    assert {"search_docs_pub", "search_docs_outlet_pub", "search_text_pub", "search_text_outlet_pub"} <= set(indexes)
    # No ANN index at launch (§5.1.1): nothing on code or emb.
    assert conn.execute(
        "SELECT count(*) FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey) "
        "WHERE a.attname IN ('code', 'emb')"
    ).fetchone() == (0,)
    # The search rows cascade from documents; one active embedding space at most.
    cascades = conn.execute(
        "SELECT conrelid::regclass::text FROM pg_constraint WHERE confrelid = 'documents'::regclass "
        "AND confdeltype = 'c' AND conrelid::regclass::text IN ('search_docs', 'search_text', 'doc_embeddings')"
    ).fetchall()
    assert sorted(c[0] for c in cascades) == ["doc_embeddings", "search_docs", "search_text"]
    one_active = conn.execute("SELECT pg_get_indexdef('embedding_spaces_one_active'::regclass)").fetchone()
    assert one_active is not None and "WHERE (status = 'active'::space_status)" in one_active[0]
