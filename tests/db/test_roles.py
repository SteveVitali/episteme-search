"""Migration 0002: the application roles, their grants and settings (spec Part 03 §3.2.3, Part 05 §5.1.1; REQ-C1-22,
and REQ-F2-15's per-role clause, opened by M0.2 and discharged here).

The statements run directly as each role, on a clone of the migrated template: what §3.2.3 grants succeeds and commits,
every other write is refused. The commands that issue them (the window command, M1.7a; the suppression commands and
the Q-73 erase, M1.7b) are later tickets; the rights they need exist from here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from typing import cast

import psycopg
import pytest
from psycopg import sql

from es.db.migrate import discover
from tests.support.database import Database

type Conn = psycopg.Connection[tuple[object, ...]]

ROLES = ("es_api", "es_worker")
WRITES = ("INSERT", "UPDATE", "DELETE")
# §3.2.3: es_api's exceptions. Both are append-only (forbid_mutation), so UPDATE and DELETE are not even granted.
API_READ_INSERT_ONLY = {"suppressions", "audit_log"}
POINTER_COLUMNS = {"origin_path", "origin_offset", "origin_length"}


def as_role(db: Database, role: str) -> Conn:
    """An autocommit connection to the clone as ``role`` (the test server trusts loopback, as the local stack does)."""
    return psycopg.connect(db.server.dsn_for(db.name) + f" user={role}", autocommit=True, connect_timeout=10)


@pytest.fixture
def api(db: Database) -> Iterator[Conn]:
    with as_role(db, "es_api") as conn:
        yield conn


@pytest.fixture
def worker(db: Database) -> Iterator[Conn]:
    with as_role(db, "es_worker") as conn:
        yield conn


def _relations(conn: Conn) -> list[tuple[str, str]]:
    """(name, kind) of every table, view and materialized view in public: r, p, v, m."""
    rows = conn.execute(
        "SELECT c.relname, c.relkind::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r','p','v','m') ORDER BY 1"
    ).fetchall()
    return [(str(name), str(kind)) for name, kind in rows]


def test_0002_is_the_roles_migration_and_is_applied(conn: Conn) -> None:
    migrations = {m.version: m for m in discover()}
    assert migrations[2].name == "0002_roles.sql"
    row = conn.execute("SELECT checksum FROM schema_migrations WHERE version = 2").fetchone()
    assert row is not None and bytes(cast(bytes, row[0])) == migrations[2].checksum


def test_the_application_roles_are_neither_superusers_nor_owners_and_pg_stat_statements_is_the_owners(
    conn: Conn,
) -> None:
    """REQ-F2-15: pg_stat_statements is created by the superuser owner; the application roles are never superusers."""
    rows = conn.execute(
        "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin "
        "FROM pg_roles WHERE rolname IN ('es_owner', 'es_api', 'es_worker') ORDER BY rolname"
    ).fetchall()
    found = {str(r[0]): r[1:] for r in rows}
    assert found["es_owner"][0] is True
    for role in ROLES:
        assert found[role] == (False, False, False, False, False, True), role
    owned = conn.execute(
        "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner WHERE r.rolname = ANY(%s)", [list(ROLES)]
    ).fetchone()
    assert owned == (0,)
    ext = conn.execute(
        "SELECT r.rolname FROM pg_extension e JOIN pg_roles r ON r.oid = e.extowner "
        "WHERE e.extname = 'pg_stat_statements'"
    ).fetchone()
    assert ext == ("es_owner",)


@pytest.mark.parametrize("role", ROLES)
def test_each_role_has_exactly_its_table_rights(conn: Conn, role: str) -> None:
    """§3.2.3 over the whole catalog, derived from it (a table a later migration adds is covered by 0002's default
    privileges): SELECT everywhere; INSERT, UPDATE and DELETE on every table but es_api's two exceptions; no TRUNCATE,
    REFERENCES or TRIGGER anywhere; MAINTAIN only on outlet_window_stats; schema_migrations, the runner's record,
    read-only (es_owner alone migrates)."""
    relations = _relations(conn)
    assert len(relations) > 40
    for name, kind in relations:

        def has(privilege: str, table: str = name) -> bool:
            row = conn.execute(
                "SELECT has_table_privilege(%s, %s, %s)", [role, f"public.{table}", privilege]
            ).fetchone()
            return bool(row and row[0])

        assert has("SELECT"), (role, name)
        for privilege in ("TRUNCATE", "REFERENCES", "TRIGGER"):
            assert not has(privilege), (role, name, privilege)
        assert has("MAINTAIN") == (name == "outlet_window_stats"), (role, name)
        if kind == "m":
            continue  # a materialized view takes no writes
        if name == "schema_migrations":
            assert not any(has(p) for p in WRITES), (role, name)
            continue
        expected = not (role == "es_api" and name in API_READ_INSERT_ONLY)
        assert has("INSERT"), (role, name)
        assert has("UPDATE") == expected, (role, name)
        assert has("DELETE") == expected, (role, name)


def test_es_api_may_update_only_the_three_pointer_columns_of_suppressions(conn: Conn) -> None:
    columns = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'suppressions' ORDER BY 1"
    ).fetchall()
    for (column,) in columns:
        row = conn.execute("SELECT has_column_privilege('es_api', 'public.suppressions', %s, 'UPDATE')", [column])
        assert row.fetchone() == (column in POINTER_COLUMNS,), column
    for (column,) in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'audit_log'"
    ).fetchall():
        assert conn.execute(
            "SELECT has_column_privilege('es_api', 'public.audit_log', %s, 'UPDATE')", [column]
        ).fetchone() == (False,)


@pytest.mark.parametrize("role", ROLES)
def test_no_ddl_and_no_truncate(db: Database, role: str) -> None:
    with as_role(db, role) as conn:
        for statement in (
            "CREATE TABLE es_role_probe (x int)",
            "CREATE FUNCTION es_role_probe() RETURNS int LANGUAGE sql AS 'SELECT 1'",
            "ALTER TABLE documents ADD COLUMN es_role_probe int",
            "DROP TABLE rate_limits",
            "TRUNCATE rate_limits",
            "CREATE INDEX es_role_probe ON rate_limits (tat)",
            "DELETE FROM schema_migrations WHERE version = 2",
            "UPDATE schema_migrations SET checksum = checksum WHERE version = 1",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)


def test_es_api_settings_are_section_5_1_1s_and_other_roles_keep_the_defaults(db: Database) -> None:
    """§5.1.1's planner settings (0002; ``max_parallel_workers_per_gather`` tuned to 0 on the VM by 0004, M4c.7b,
    ADR-093) and Part 03 §3.1.1's ``statement_timeout`` of 5 s (0003) on es_api; the worker keeps the server's values,
    ``statement_timeout`` 0 included."""
    with as_role(db, "es_api") as conn:
        settings = conn.execute(
            "SELECT current_setting('work_mem'), current_setting('max_parallel_workers_per_gather'), "
            "current_setting('jit'), current_setting('statement_timeout')"
        ).fetchone()
        assert settings == ("64MB", "0", "off", "5s")
    with as_role(db, "es_worker") as conn, db.connect() as owner:
        query = (
            "SELECT current_setting('work_mem'), current_setting('max_parallel_workers_per_gather'), "
            "current_setting('statement_timeout')"
        )
        assert conn.execute(query).fetchone() == owner.execute(query).fetchone()
        assert conn.execute("SELECT current_setting('statement_timeout')").fetchone() == ("0",)


def test_es_api_changes_window_days_and_refreshes_the_stats_in_one_transaction(api: Conn) -> None:
    """AC-7: the window_days change with its view refresh commits as es_api (§3.5.3; the command is M1.7a's)."""
    with api.transaction():
        api.execute(
            "UPDATE policy_config SET value = '60', version = version + 1, changed_by = 'test', changed_at = now() "
            "WHERE key = 'window_days'"
        )
        api.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY outlet_window_stats")
    assert api.execute("SELECT value FROM policy_config WHERE key = 'window_days'").fetchone() == (60,)


def test_es_worker_refreshes_the_stats(worker: Conn) -> None:
    worker.execute("REFRESH MATERIALIZED VIEW outlet_window_stats")


def _suppression(conn: Conn, scope_hash: bytes, basis: str, *, pointer: bool, is_lift: bool = False) -> None:
    conn.execute(
        "INSERT INTO suppressions (received_at, effective_at, suppression_id, scope, effect, basis, is_lift, "
        "scope_hash, lifts, actor, origin_path, origin_offset, origin_length) "
        "VALUES (now(), now(), uuidv7(), 'url_key', 'remove', %s, %s, %s, %s, 'test', %s, %s, %s)",
        [basis, is_lift, scope_hash, ["01900000-0000-7000-8000-000000000001"] if is_lift else [],
         "crawl-data/CC-NEWS/2026/01/x.warc.gz" if pointer else None, 10 if pointer else None,
         20 if pointer else None],
    )  # fmt: skip


def test_es_api_commits_the_q73_pointer_erase_and_no_other_suppressions_update(api: Conn) -> None:
    """AC-7: as es_api, the Q-73 erase (the three pointer columns to NULL once a privacy request or legal order holds
    for that scope_hash) commits with its audit row; any other UPDATE of suppressions is refused, by the grant (a
    column outside the three) or by forbid_mutation (the three columns without a qualifying row); DELETE is refused."""
    scope_hash = hashlib.sha256(b"synthetic url_key").digest()[:16]
    with api.transaction():
        _suppression(api, scope_hash, "dmca_notice", pointer=True)
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        api.execute(
            "UPDATE suppressions SET origin_path = NULL, origin_offset = NULL, origin_length = NULL "
            "WHERE scope_hash = %s",
            [scope_hash],
        )  # no qualifying row yet
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        api.execute("UPDATE suppressions SET reason = 'edited' WHERE scope_hash = %s", [scope_hash])
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        api.execute("DELETE FROM suppressions WHERE scope_hash = %s", [scope_hash])
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        api.execute("UPDATE audit_log SET actor = 'x'")
    with api.transaction():  # the command's transaction: the order, the erase and one audit row per erased row
        _suppression(api, scope_hash, "privacy_request", pointer=False)
        erased = api.execute(
            "UPDATE suppressions SET origin_path = NULL, origin_offset = NULL, origin_length = NULL "
            "WHERE scope_hash = %s AND origin_path IS NOT NULL",
            [scope_hash],
        ).rowcount
        api.execute(
            "INSERT INTO audit_log (actor, action, object_kind, object_id) VALUES ('test', 'pointer_erase', "
            "'suppression', 'q73')"
        )
    assert erased == 1
    left = api.execute("SELECT count(*) FROM suppressions WHERE origin_path IS NOT NULL").fetchone()
    assert left == (0,)
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):  # a new pointer value is still refused
        api.execute("UPDATE suppressions SET origin_path = 'other', origin_offset = 1 WHERE scope_hash = %s",
                    [scope_hash])  # fmt: skip


def test_es_worker_deletes_append_only_rows_only_under_the_retention_purge_setting(worker: Conn) -> None:
    worker.execute("INSERT INTO audit_log (actor, action, object_kind, object_id) VALUES ('t', 'a', 'k', 'i')")
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        worker.execute("DELETE FROM audit_log WHERE actor = 't'")
    with worker.transaction():
        worker.execute("SET LOCAL app.retention_purge = 'on'")
        assert worker.execute("DELETE FROM audit_log WHERE actor = 't'").rowcount == 1


@pytest.mark.parametrize("role", ROLES)
def test_each_role_reads_the_views_which_need_policy_config(db: Database, role: str) -> None:
    with as_role(db, role) as conn:
        for view in ("listable_documents", "llm_eligible_documents", "outlet_window_stats"):
            conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(view))).fetchone()
        assert conn.execute("SELECT search_window() IS NOT NULL").fetchone() == (True,)
