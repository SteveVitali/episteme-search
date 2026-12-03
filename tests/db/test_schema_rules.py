"""Storage and policy rules over the migrated schema (spec Part 03 §3.2, §3.7; Part 04 §4.9):

- REQ-C1-27: no HTML, no key secret, and query text only where §3.7 allows (the schema test; the workload canary
  closes at M3.2 and M4a.1 per §11.1);
- REQ-C1-26: the dedup candidate shape uses the four Simhash block indexes (EXPLAIN);
- REQ-A2-10: every document resolves to a non-null `scope` through its outlet (the schema side);
- REQ-F2-15: `pg_stat_statements` belongs to the superuser owner and no other role is a superuser (the owner side;
  the per-role privilege test closes at M1.2a per §11.1).

The column checks read every table and view the migrations create, so a later migration that adds an HTML or a secret
column fails here.
"""

from __future__ import annotations

import json
from typing import Any, cast

import psycopg
import pytest

from es import ids
from tests.db import rows

type Conn = psycopg.Connection[tuple[object, ...]]


def columns(conn: Conn) -> dict[tuple[str, str], str]:
    """(relation, column) → type, for every table, view and materialized view in `public` (extensions excluded)."""
    found = conn.execute(
        """
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
          FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') AND a.attnum > 0 AND NOT a.attisdropped
           AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                                                       AND d.deptype = 'e')
        """
    ).fetchall()
    return {(str(rel), str(col)): str(type_) for rel, col, type_ in found}


def named(conn: Conn, *words: str, exact: tuple[str, ...] = ()) -> dict[tuple[str, str], str]:
    """Columns with one of ``words`` among the underscore-separated parts of their name, or named one of ``exact``."""
    return {
        key: type_ for key, type_ in columns(conn).items() if set(key[1].split("_")) & set(words) or key[1] in exact
    }


def check_definitions(conn: Conn, table: str) -> list[str]:
    found = conn.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = %s::regclass AND contype = 'c'", [table]
    ).fetchall()
    return [str(d) for (d,) in found]


# ---- REQ-C1-27 ------------------------------------------------------------------------------------------------------


def test_no_column_holds_html_or_a_warc_record(conn: Conn) -> None:
    """HTML and WARC records live in the public archive, by pointer (§3.7)."""
    assert named(conn, "html", "warc", "markup", "raw", "record", "xml", "page") == {
        (relation, "origin_record_id"): "uuid"  # the WARC-Record-ID, a pointer
        for relation in ("documents", "listable_documents", "llm_eligible_documents")
    }
    assert not [key for key, type_ in columns(conn).items() if type_ in {"xml", "json"}]
    # The pointer into the archive, never content.
    assert named(conn, "origin") == {
        ("documents", "origin_record_id"): "uuid",
        ("documents", "origin_file_id"): "integer",
        ("documents", "origin_offset"): "bigint",
        ("documents", "origin_length"): "integer",
        ("documents", "origin_version"): "integer",
        ("suppressions", "origin_path"): "text",
        ("suppressions", "origin_offset"): "bigint",
        ("suppressions", "origin_length"): "integer",
        ("llm_eligible_documents", "origin_record_id"): "uuid",
        ("llm_eligible_documents", "origin_file_id"): "integer",
        ("llm_eligible_documents", "origin_offset"): "bigint",
        ("llm_eligible_documents", "origin_length"): "integer",
        ("llm_eligible_documents", "origin_version"): "integer",
        ("listable_documents", "origin_record_id"): "uuid",
        ("listable_documents", "origin_file_id"): "integer",
        ("listable_documents", "origin_offset"): "bigint",
        ("listable_documents", "origin_length"): "integer",
        ("listable_documents", "origin_version"): "integer",
    }


def test_article_text_lives_only_in_document_texts(conn: Conn) -> None:
    """The body is `document_texts.body` (and the view that joins it); the rest of a document is title, the declared
    description and text vectors (§3.7)."""
    assert named(conn, exact=("body", "content", "article", "text", "fulltext", "full_text", "html")) == {
        ("document_texts", "body"): "text",
        ("llm_eligible_documents", "body"): "text",
        ("summaries", "text"): "text",  # the generated summary, not article text
    }


def test_no_key_or_webhook_secret_is_stored(conn: Conn) -> None:
    """Keys are stored as SHA-256; webhook secrets are derived, never stored (§3.7, Part 07 §7.5)."""
    assert named(conn, "secret", "password", "passwd", "credential", "private", "apikey") == {
        ("api_keys", "secret_sha256"): "bytea",
        ("monitors", "secret_version"): "integer",  # the secret is HMAC(master, monitor_id, version)
        ("monitors", "secret_prefix"): "text",  # a display prefix
        ("monitors", "prev_secret_valid_until"): "timestamp with time zone",
    }
    assert "CHECK ((octet_length(secret_sha256) = 32))" in check_definitions(conn, "api_keys")
    assert "CHECK ((display_prefix ~ '^esk_[0-9A-Za-z]{8}$'::text))" in check_definitions(conn, "api_keys")
    tokens = named(conn, "token", "tokens")
    assert tokens and set(tokens.values()) == {"integer"}  # token counts only, never a token


def test_query_text_is_stored_only_where_section_3_7_allows(conn: Conn) -> None:
    """`monitors.q` with its derived forms, and the 24 h idempotency response (Q-65); no prompt, thinking or answer."""
    assert named(conn, "query", "prompt", "question", "answer", "thinking", "terms", exact=("q",)) == {
        ("monitors", "q"): "text",
        ("monitors", "query_tsq"): "tsquery",
        ("monitors", "query_space_id"): "smallint",
        ("monitors", "query_embedding"): "halfvec(1024)",
        ("spend_calls", "prompt_version"): "smallint",
        ("spend_calls", "thinking_tokens"): "integer",
        ("summaries", "prompt_version"): "smallint",
    }
    assert columns(conn)[("idempotency_records", "response")] == "bytea"
    assert "CHECK (((expires_at - created_at) <= '24:00:00'::interval))" in check_definitions(
        conn, "idempotency_records"
    )
    frozen = {col for (rel, col) in columns(conn) if rel == "search_sets"}
    assert "params_hash" in frozen and not frozen & {"q", "query", "params"}  # a frozen set keeps a hash


def test_no_raw_ip_address_is_stored(conn: Conn) -> None:
    """Rate limits key on an HMAC (Part 08 §8.5); no `inet` or `cidr` column exists (§3.7)."""
    assert not [key for key, type_ in columns(conn).items() if type_ in {"inet", "cidr", "macaddr", "macaddr8"}]
    assert columns(conn)[("rate_limits", "subject")] == "bytea"


# ---- REQ-C1-26 ------------------------------------------------------------------------------------------------------

# Rungs 1 and 2 of Part 04 §4.9 probe the four 16-bit block indexes of `simhash64` across the whole window; any pair
# within Hamming distance 3 shares a block (§3.7). M0.7's dedup query keeps this shape.
CANDIDATES = """
SELECT document_id, simhash64, body_sha256 FROM documents
 WHERE (((simhash64 >> 48) & 65535) = %(b0)s OR ((simhash64 >> 32) & 65535) = %(b1)s
        OR ((simhash64 >> 16) & 65535) = %(b2)s OR (simhash64 & 65535) = %(b3)s)
   AND published_at > now() - (SELECT search_window())
"""
BLOCK_INDEXES = {"documents_simhash_b0", "documents_simhash_b1", "documents_simhash_b2", "documents_simhash_b3"}


def index_names(plan: Any) -> set[str]:
    if isinstance(plan, dict):
        found = {plan["Index Name"]} if "Index Name" in plan else set()
        return found.union(*(index_names(v) for v in plan.values()))
    if isinstance(plan, list):
        return set().union(*(index_names(v) for v in plan))
    return set()


def test_the_dedup_candidate_shape_uses_the_four_block_indexes(conn: Conn) -> None:
    rows.documents(conn, rows.outlet(conn), 5000)
    conn.execute("ANALYZE documents")
    row = conn.execute("SELECT simhash64 FROM documents ORDER BY document_id LIMIT 1").fetchone()
    assert row is not None
    simhash = cast(int, row[0])
    blocks = {f"b{i}": (simhash >> shift) & 0xFFFF for i, shift in enumerate((48, 32, 16, 0))}
    with conn.cursor() as cursor:
        cursor.execute(("EXPLAIN (FORMAT JSON) " + CANDIDATES).encode(), blocks)
        result = cursor.fetchone()
    assert result is not None
    plan = result[0] if isinstance(result[0], list) else json.loads(str(result[0]))
    assert index_names(plan) >= BLOCK_INDEXES, json.dumps(plan, indent=1)
    found = conn.execute(CANDIDATES.encode(), blocks).fetchall()
    assert simhash in {r[1] for r in found}


# ---- REQ-A2-10 ------------------------------------------------------------------------------------------------------


def test_every_document_resolves_to_a_non_null_scope_through_its_outlet(conn: Conn) -> None:
    outlets = {scope: rows.outlet(conn, f"{scope}.example", scope) for scope in ("national", "local", "wire")}
    for scope, outlet_id in outlets.items():
        rows.documents(conn, outlet_id, 3, prefix=scope)
    resolved = conn.execute(
        "SELECT d.document_id, o.scope::text FROM documents d LEFT JOIN outlets o USING (outlet_id)"
    ).fetchall()
    assert len(resolved) == 9 and all(scope is not None for _, scope in resolved)
    by_outlet = conn.execute(
        "SELECT o.domain, array_agg(DISTINCT o.scope::text) FROM documents d JOIN outlets o USING (outlet_id) "
        "GROUP BY o.domain ORDER BY o.domain"
    ).fetchall()
    assert by_outlet == [(f"{s}.example", [s]) for s in sorted(outlets)]


def test_the_schema_refuses_a_document_without_a_scope(conn: Conn) -> None:
    with pytest.raises(psycopg.errors.NotNullViolation):
        rows.outlet(conn, "no-scope.example", None)
    outlet_id = rows.outlet(conn)
    with pytest.raises(psycopg.errors.NotNullViolation):
        rows.documents(conn, None, 1)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        rows.documents(conn, ids.outlet_id("missing.example"), 1)
    rows.documents(conn, outlet_id, 1)
    with pytest.raises(psycopg.errors.NotNullViolation):
        conn.execute("UPDATE outlets SET scope = NULL WHERE outlet_id = %s", [outlet_id])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):  # an outlet with documents cannot leave
        conn.execute("DELETE FROM outlets WHERE outlet_id = %s", [outlet_id])
    row = conn.execute(
        "SELECT column_default FROM information_schema.columns WHERE table_name = 'outlets' AND column_name = 'scope'"
    ).fetchone()
    assert row == (None,)  # explicit, no default


# ---- REQ-F2-15 ------------------------------------------------------------------------------------------------------


def test_pg_stat_statements_belongs_to_the_superuser_owner_and_no_other_role_is_superuser(conn: Conn) -> None:
    owner = conn.execute(
        "SELECT r.rolname, r.rolsuper FROM pg_extension e JOIN pg_roles r ON r.oid = e.extowner "
        "WHERE e.extname = 'pg_stat_statements'"
    ).fetchone()
    assert owner == ("es_owner", True)
    superusers = conn.execute("SELECT rolname FROM pg_roles WHERE rolsuper ORDER BY rolname").fetchall()
    assert superusers == [("es_owner",)]
    assert conn.execute("SELECT count(*) FROM pg_stat_statements").fetchone() is not None  # preloaded, so it answers


def test_the_owner_owns_every_object_the_migrations_create(conn: Conn) -> None:
    others = conn.execute(
        """
        SELECT 'relation ' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relowner <> 'es_owner'::regrole
        UNION ALL
        SELECT 'function ' || p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.proowner <> 'es_owner'::regrole
        UNION ALL
        SELECT 'type ' || t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
         WHERE n.nspname = 'public' AND t.typowner <> 'es_owner'::regrole
        """
    ).fetchall()
    assert others == []
