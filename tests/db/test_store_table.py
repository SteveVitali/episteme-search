"""The store table against the live schema (spec Part 08 §8.11, §8.13; REQ-C6-24, REQ-C6-33; M4b.2).

§8.11: "A schema test fails when a user-linked column is missing from it." A table is user-linked when it holds an
account, key or monitor id, or references one of those tables, or the store table names it. Every user-linked table is
listed, and every column of a listed table is listed and still exists, so a new column or table fails here until the
policy discloses it (and M4b.4's privacy page, rendered from the same file, follows). The planted cases show the test
would catch one. §8.13: GitHub identity lives only on ``accounts``, keyed by ``account_id``.
"""

from __future__ import annotations

from typing import Any

import psycopg

from es.config.store_table import load_store_table
from tests.support.database import Database
from tests.support.search import rows_of

type Conn = psycopg.Connection[Any]

_LINK_COLUMNS = ("account_id", "key_id", "monitor_id", "subject")
_LINKED_TO = ("accounts", "api_keys", "monitors")


def _columns(conn: Conn) -> dict[str, set[str]]:
    """Every column of every ordinary or partitioned table in ``public`` (partitions folded into their parent)."""
    found: dict[str, set[str]] = {}
    for table, column in rows_of(
        conn,
        "SELECT c.relname, a.attname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition",
    ):
        found.setdefault(table, set()).add(column)
    return found


def _referencing(conn: Conn) -> set[str]:
    return {
        r[0]
        for r in rows_of(
            conn,
            "SELECT DISTINCT c.relname FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid "
            "JOIN pg_class t ON t.oid = k.confrelid WHERE k.contype = 'f' AND t.relname = ANY(%s) "
            "AND NOT c.relispartition",
            [list(_LINKED_TO)],
        )
    }


def findings(conn: Conn) -> list[str]:
    live = _columns(conn)
    listed = load_store_table().tables
    linked = {t for t, cols in live.items() if cols & set(_LINK_COLUMNS)} | _referencing(conn)
    out = [f"{t}: user-linked, not in the store table" for t in sorted(linked - set(listed))]
    for table, columns in sorted(listed.items()):
        if table not in live:
            out.append(f"{table}: listed, not in the schema")
            continue
        out += [f"{table}.{c}: not in the store table" for c in sorted(live[table] - set(columns))]
        out += [f"{table}.{c}: listed, not in the schema" for c in sorted(set(columns) - live[table])]
    return out


def test_every_user_linked_table_and_column_is_listed_and_every_listing_exists(conn: Conn) -> None:
    assert findings(conn) == []
    listed = load_store_table().tables
    named = {"accounts", "api_keys", "console_sessions", "usage_events", "usage_daily", "quota_counters", "rate_limits",
             "banned_identities", "monitors", "monitor_matches", "webhook_deliveries", "search_sets",
             "inflight_leases", "idempotency_records", "spend_calls", "legal_requests", "audit_log"}  # fmt: skip
    assert named <= set(listed)


def test_a_planted_column_or_table_fails_the_check(db: Database) -> None:
    with db.connect(autocommit=False) as conn:
        conn.execute("ALTER TABLE accounts ADD COLUMN email text")
        conn.execute("CREATE TABLE user_notes (note_id bigint PRIMARY KEY, account_id uuid REFERENCES accounts)")
        conn.execute("CREATE TABLE key_labels (label text, k uuid REFERENCES api_keys (key_id))")
        conn.execute("ALTER TABLE api_keys DROP COLUMN last_used_at")
        planted = findings(conn)
        conn.rollback()
    assert planted == [
        "key_labels: user-linked, not in the store table",
        "user_notes: user-linked, not in the store table",
        "accounts.email: not in the store table",
        "api_keys.last_used_at: listed, not in the schema",
    ]


def test_github_identity_lives_only_on_accounts_keyed_by_account_id(conn: Conn) -> None:
    """§8.13 (E-6, E-7) in the live catalog: no other table carries a GitHub column, no index or foreign key outside
    ``accounts`` uses the login (the ban's HMAC aside), and every foreign key to ``accounts`` is on ``account_id``."""
    github = rows_of(conn, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = "
                           "'public' AND column_name LIKE 'github%%' ORDER BY 1, 2")  # fmt: skip
    # the ban's column is §8.11's "HMAC of the GitHub id": it joins nothing and survives the account by design
    assert github == [
        ("accounts", "github_login"),
        ("accounts", "github_user_id"),
        ("banned_identities", "github_id_hash"),
    ]
    indexed = rows_of(conn, "SELECT tablename, indexname FROM pg_indexes WHERE schemaname = 'public' "
                            "AND indexdef ILIKE '%%github_login%%'")  # fmt: skip
    assert all(table == "accounts" for table, _ in indexed)
    to_accounts = rows_of(
        conn,
        "SELECT c.relname, a.attname, fa.attname FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid "
        "JOIN pg_class t ON t.oid = k.confrelid "
        "JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY(k.conkey) "
        "JOIN pg_attribute fa ON fa.attrelid = k.confrelid AND fa.attnum = ANY(k.confkey) "
        "WHERE k.contype = 'f' AND t.relname = 'accounts' AND NOT c.relispartition",
    )
    assert to_accounts and all(col == ref == "account_id" for _, col, ref in to_accounts), to_accounts
