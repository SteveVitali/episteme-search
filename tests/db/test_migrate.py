"""The migration runner on the pinned image (spec Part 03 §3.2.2; REQ-C1-03, REQ-F2-01, REQ-E1-18) and the entry
``python -m es.ops.migrate_and_gate`` (§3.1).
"""

from __future__ import annotations

import asyncio
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import cast

import psycopg
import pytest
from psycopg import sql

from es.config.policy import load_policy_defaults
from es.db.migrate import LOCK_KEY, MIGRATIONS_DIR, OWNER, MigrationError, MigrationResult, discover, migrate, pending
from es.ops import migrate_and_gate
from es.shell.safety import DirectoryStore
from tests.db.catalog import catalog_snapshot
from tests.support.database import Database, PgServer

type Conn = psycopg.Connection[tuple[object, ...]]

# The shipped migrations' numbers; scratch files go after the newest, so these tests hold as migrations are added.
SHIPPED = tuple(m.version for m in discover())
NEWEST = SHIPPED[-1]


def copy_migrations(tmp_path: Path, *bodies: str, first: int = NEWEST + 1) -> Path:
    """The shipped migrations plus one scratch file per body, numbered from ``first``, in a scratch directory."""
    directory = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, directory)
    for version, body in enumerate(bodies, first):
        (directory / f"{version:04d}_scratch.sql").write_text(body, encoding="utf-8")
    return directory


def public_tables(conn: Conn) -> set[str]:
    rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()
    return {str(name) for (name,) in rows}


def applied(conn: Conn) -> dict[int, bytes]:
    rows = conn.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
    return {cast(int, v): bytes(cast(bytes, c)) for v, c in rows}


def test_a_fresh_migrate_applies_0001_as_the_superuser_owner(empty_db: Database) -> None:
    with empty_db.connect() as conn:
        result = migrate(conn)
        assert result == MigrationResult(applied=SHIPPED, current=NEWEST, ahead=())
        assert applied(conn) == {m.version: m.checksum for m in discover()}
        owner = conn.execute(
            "SELECT r.rolname, r.rolsuper FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
            "WHERE c.relname = 'documents'"
        ).fetchone()
        assert owner == ("es_owner", True)


def test_a_second_run_is_a_no_op_through_schema_migrations(empty_db: Database) -> None:
    with empty_db.connect() as conn:
        migrate(conn)
        before = (catalog_snapshot(conn), conn.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall())
        result = migrate(conn)
        assert result.applied == ()
        assert result.current == NEWEST
        assert (
            catalog_snapshot(conn),
            conn.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall(),
        ) == (before)


def test_0001_refuses_to_run_twice_so_skipping_it_is_the_runners_job(empty_db: Database) -> None:
    with empty_db.connect() as conn:
        migrate(conn)
        with pytest.raises(psycopg.errors.DuplicateObject), conn.transaction():
            conn.execute((MIGRATIONS_DIR / "0001_init.sql").read_bytes())


def test_each_file_runs_in_one_transaction_with_its_row(empty_db: Database, tmp_path: Path) -> None:
    broken = copy_migrations(tmp_path, "CREATE TABLE half_done (id integer);\nSELECT 1 / 0;\n")
    with empty_db.connect() as conn:
        with pytest.raises(psycopg.errors.DivisionByZero):
            migrate(conn, broken)
        assert tuple(applied(conn)) == SHIPPED  # each earlier file committed on its own
        assert "half_done" not in public_tables(conn)  # the failing file left nothing behind
        assert conn.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_KEY]).fetchone() == (True,)  # lock released


def test_a_failing_0001_leaves_an_empty_database(empty_db: Database, tmp_path: Path) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_init.sql").write_bytes((MIGRATIONS_DIR / "0001_init.sql").read_bytes() + b"SELECT 1 / 0;\n")
    with empty_db.connect() as conn:
        with pytest.raises(psycopg.errors.DivisionByZero):
            migrate(conn, directory)
        assert public_tables(conn) == set()
        rows = conn.execute("SELECT extname FROM pg_extension WHERE extname <> 'plpgsql'").fetchall()
        assert rows == []


def test_an_edited_applied_migration_fails(empty_db: Database, tmp_path: Path) -> None:
    with empty_db.connect() as conn:
        migrate(conn)
        edited = copy_migrations(tmp_path)
        path = edited / "0001_init.sql"
        path.write_bytes(path.read_bytes() + b"-- one more comment\n")
        with pytest.raises(MigrationError, match=r"0001_init\.sql was edited after it was applied"):
            migrate(conn, edited)


def test_a_gap_in_the_numbers_fails_before_anything_runs(empty_db: Database, tmp_path: Path) -> None:
    gapped = copy_migrations(tmp_path, "CREATE TABLE late (id integer);\n", first=NEWEST + 2)
    with empty_db.connect() as conn:
        with pytest.raises(MigrationError, match=f"a gap in the migration numbers: missing {NEWEST + 1:04d}"):
            migrate(conn, gapped)
        assert public_tables(conn) == set()


def test_a_later_migration_applies_in_order(empty_db: Database, tmp_path: Path) -> None:
    newer = copy_migrations(tmp_path, "CREATE TABLE probe (id integer);\n")
    with empty_db.connect() as conn:
        migrate(conn)
        result = migrate(conn, newer)
        assert result.applied == (NEWEST + 1,) and result.current == NEWEST + 1
        assert "probe" in public_tables(conn)


def test_a_database_ahead_of_the_code_is_reported_not_refused(empty_db: Database, tmp_path: Path) -> None:
    """A rollback runs the previous release's migrate on a schema its successor expanded (§9.9)."""
    newer = copy_migrations(tmp_path, "CREATE TABLE probe (id integer);\n")
    with empty_db.connect() as conn:
        migrate(conn, newer)
        result = migrate(conn)
        assert result == MigrationResult(applied=(), current=NEWEST + 1, ahead=(NEWEST + 1,))


def test_pending_names_what_a_run_would_apply_and_applies_nothing(empty_db: Database, tmp_path: Path) -> None:
    """es-deploy's question before step 4 (Part 09 §9.9): which files are pending, under the runner's own checks."""
    newer = copy_migrations(tmp_path, "CREATE TABLE probe (id integer);\n", "CREATE TABLE probe2 (id integer);\n")
    with empty_db.connect() as conn:
        assert pending(conn) == SHIPPED  # an empty database: every file
        migrate(conn)
        assert pending(conn) == () and pending(conn, newer) == (NEWEST + 1, NEWEST + 2)
        assert "probe" not in public_tables(conn) and set(applied(conn)) == set(SHIPPED)
        conn.execute("UPDATE schema_migrations SET checksum = '\\x00' WHERE version = 1")
        with pytest.raises(MigrationError, match="edited after it was applied"):
            pending(conn)


def test_an_unapplied_file_below_an_applied_one_fails(empty_db: Database, tmp_path: Path) -> None:
    newer = copy_migrations(tmp_path, "SELECT 1;\n", "SELECT 2;\n")
    skipped, later = NEWEST + 1, NEWEST + 2
    with empty_db.connect() as conn:
        migrate(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)", [later, discover(newer)[-1].checksum]
        )
        with pytest.raises(
            MigrationError, match=f"{skipped:04d}_scratch.sql is not applied but version {later:04d} is"
        ):
            migrate(conn, newer)


def test_migrate_needs_the_superuser_owner_and_autocommit(empty_db: Database, pg_server: PgServer) -> None:
    role = f"es_probe_{secrets.token_hex(4)}"  # roles are cluster-wide: a sibling session may share the server
    with pg_server.connect() as admin:
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))
        try:
            with psycopg.connect(empty_db.dsn, user=role, autocommit=True) as conn:
                with pytest.raises(MigrationError, match=f"superuser owner es_owner .*, not as {role}"):
                    migrate(conn)  # not the owner
                with pytest.raises(MigrationError, match=f"superuser owner {role} "):
                    migrate(conn, owner=role)  # named as the owner, but not a superuser
        finally:
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
    with empty_db.connect(autocommit=False) as conn, pytest.raises(MigrationError, match="autocommit"):
        migrate(conn)


def test_migrate_refuses_a_superuser_that_is_not_the_owner(empty_db: Database) -> None:
    """Another superuser would own every object it creates, against §3.2.3; the connection here is es_owner's."""
    with empty_db.connect() as conn:
        with pytest.raises(MigrationError, match="not as es_owner"):
            migrate(conn, owner="es_other_owner")
        assert conn.execute("SELECT to_regclass('public.schema_migrations')").fetchone() == (None,)
        migrate(conn)
        owners = conn.execute(
            "SELECT DISTINCT pg_get_userbyid(relowner) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public'"
        ).fetchall()
    assert owners == [(OWNER,)]


def test_a_file_s_session_settings_end_with_the_file(empty_db: Database, tmp_path: Path) -> None:
    """A session-level SET in one migration does not reach the next file or the seed (the runner resets them)."""
    directory = copy_migrations(tmp_path, "SET lock_timeout = '1234ms';\n", "SELECT 1;\n")
    with empty_db.connect() as conn:
        default = conn.execute("SHOW lock_timeout").fetchone()
        migrate(conn, directory)
        assert conn.execute("SHOW lock_timeout").fetchone() == default != ("1234ms",)
        held = conn.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
        assert held.fetchone() == (0,)  # and the runner released its lock


def _waiting_on_the_lock(admin: Conn, count: int, deadline: float = 15.0) -> bool:
    """Whether ``count`` sessions wait for the runner's advisory lock (pg_locks), polled until ``deadline`` s."""
    started = time.monotonic()
    while time.monotonic() - started < deadline:
        row = admin.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
            "AND ((classid::bigint << 32) | objid::bigint) = %s",
            [LOCK_KEY],
        ).fetchone()
        if row and row[0] == count:
            return True
        time.sleep(0.02)
    return False


def test_a_second_runner_waits_on_the_advisory_lock(empty_db: Database) -> None:
    results: list[MigrationResult] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            with empty_db.connect() as conn:
                results.append(migrate(conn))
        except BaseException as exc:  # surfaced in the main thread
            errors.append(exc)

    with empty_db.connect() as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", [LOCK_KEY])
        runners = [threading.Thread(target=run) for _ in range(2)]
        for runner in runners:
            runner.start()
        assert _waiting_on_the_lock(holder, 2), "both runners wait for the lock"
        assert not results and all(r.is_alive() for r in runners)
        holder.execute("SELECT pg_advisory_unlock(%s)", [LOCK_KEY])
    for runner in runners:
        runner.join(timeout=60)
    assert not errors, errors
    assert sorted(r.applied for r in results) == [(), SHIPPED]  # one applied them; the other found them applied


# ---- the entry ------------------------------------------------------------------------------------------------------


def test_the_entry_migrates_then_seeds_and_a_rerun_is_a_no_op(
    empty_db: Database, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ES_DATABASE_URL", empty_db.dsn)
    # window: M1.7a, REQ-F2-17; gate and open: §3.11.2 steps 2 to 5 and 7 (M4c.5b), the gate before the seed (§3.2.4)
    assert [name for name, _ in migrate_and_gate.STEPS] == ["migrate", "gate", "seed", "window", "open"]
    assert migrate_and_gate.main() == 0
    assert capsys.readouterr().out.splitlines() == [
        f"migrate_and_gate: migrate: applied {', '.join(f'{v:04d}' for v in SHIPPED)}; schema at {NEWEST:04d}",
        "migrate_and_gate: gate: 0 safety record(s) applied",
        f"migrate_and_gate: seed: seeded {', '.join(sorted(load_policy_defaults()))}; space 1 active",
        "migrate_and_gate: window: search_window() is 90 days",
        "migrate_and_gate: open: serving_gate open",
    ]
    with empty_db.connect() as conn:
        gate = conn.execute("SELECT value->>'state' FROM instance_state WHERE key = 'serving_gate'").fetchone()
    assert gate == ("open",)
    assert migrate_and_gate.main() == 0
    assert capsys.readouterr().out.splitlines() == [
        f"migrate_and_gate: migrate: applied none pending; schema at {NEWEST:04d}",
        "migrate_and_gate: gate: 0 safety record(s) applied",
        "migrate_and_gate: seed: every key already present; space 1 active",
        "migrate_and_gate: window: search_window() is 90 days",
        "migrate_and_gate: open: serving_gate open",
    ]


def test_the_steps_run_for_a_caller_inside_an_event_loop(empty_db: Database, tmp_path: Path) -> None:
    """Evaluation's S1 builder calls ``prepare`` from inside a running loop (``es_eval.replay``): the gate's async steps
    then run on a loop of their own on a thread."""

    async def inside() -> list[str]:
        with empty_db.connect() as conn:
            return [
                name
                for name, _ in migrate_and_gate.prepare(conn, migrate_and_gate.Inputs(store=DirectoryStore(tmp_path)))
            ]

    assert asyncio.run(inside()) == ["migrate", "gate", "seed", "window", "open"]
    with empty_db.connect() as conn:
        assert conn.execute("SELECT value->>'state' FROM instance_state WHERE key = 'serving_gate'").fetchone() == (
            "open",
        )


def test_the_entry_s_migrate_only_option_stops_after_the_migrations(
    empty_db: Database, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """§3.11.2: ``--migrate-only`` stops after step 1, so the cold path's first step seeds nothing and opens nothing."""
    monkeypatch.setenv("ES_DATABASE_URL", empty_db.dsn)
    assert migrate_and_gate.main(["--migrate-only"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"migrate_and_gate: migrate: applied {', '.join(f'{v:04d}' for v in SHIPPED)}; schema at {NEWEST:04d}",
    ]
    with empty_db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM policy_config").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM instance_state WHERE key = 'serving_gate'").fetchone() == (0,)


def test_the_entry_s_pending_option_prints_the_versions_and_applies_nothing(
    empty_db: Database, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ES_DATABASE_URL", empty_db.dsn)
    assert migrate_and_gate.main(["--pending"]) == 0
    assert capsys.readouterr().out == f"migrate_and_gate: pending: {' '.join(f'{v:04d}' for v in SHIPPED)}\n"
    with empty_db.connect() as conn:
        assert "schema_migrations" not in public_tables(conn)
    assert migrate_and_gate.main([]) == 0
    capsys.readouterr()
    assert migrate_and_gate.main(["--pending"]) == 0
    assert capsys.readouterr().out == "migrate_and_gate: pending: none\n"
    assert migrate_and_gate.main(["--pending", "--more"]) == 2
    assert "usage" in capsys.readouterr().err


def test_the_entry_fails_without_a_database_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("ES_DATABASE_URL", raising=False)
    assert migrate_and_gate.main() == 1
    assert "ES_DATABASE_URL is not set" in capsys.readouterr().err


def test_the_entry_fails_on_a_refused_migration(
    empty_db: Database, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with empty_db.connect() as conn:
        migrate(conn)
        conn.execute("UPDATE schema_migrations SET checksum = '\\x00' WHERE version = 1")
    monkeypatch.setenv("ES_DATABASE_URL", empty_db.dsn)
    assert migrate_and_gate.main() == 1
    assert "0001_init.sql was edited after it was applied" in capsys.readouterr().err
