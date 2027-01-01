"""The database `migrate` prepared (M0 exit (1); REQ-C1-03, REQ-F2-01): `make up` and the `images` workflow run
``python -m es.ops.migrate_and_gate`` against the db, then this checks the result there.
"""

from __future__ import annotations

from typing import cast

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from es.config.policy import load_policy_defaults
from es.db.migrate import discover

pytestmark = pytest.mark.image

Conn = psycopg.Connection[tuple[object, ...]]


def test_every_migration_is_applied_with_its_checksum(image_db: Conn) -> None:
    rows = image_db.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
    applied = {cast(int, version): bytes(cast(bytes, checksum)) for version, checksum in rows}
    assert applied == {m.version: m.checksum for m in discover()}


def test_the_policy_seed_ran(image_db: Conn) -> None:
    rows = image_db.execute("SELECT key FROM policy_config WHERE changed_by = 'seed'").fetchall()
    assert {str(key) for (key,) in rows} >= set(load_policy_defaults())
    row = image_db.execute("SELECT search_window() IS NOT NULL").fetchone()
    assert row == (True,)


def test_the_owner_is_the_only_superuser(image_db: Conn) -> None:
    rows = image_db.execute("SELECT rolname FROM pg_roles WHERE rolsuper ORDER BY rolname").fetchall()
    assert [str(name) for (name,) in rows] == ["es_owner"]


def test_0002_made_the_application_roles_and_they_connect_without_ddl(image_db: Conn, db_dsn: str) -> None:
    """Appendix G "M1.2, M4c.5": 0002 ran as code on the pinned image; each role logs in, reads, and creates nothing.
    The full privilege matrix is tests/db/test_roles.py, on this same image in the workflow's next step."""
    rows = image_db.execute(
        "SELECT rolname, rolsuper, rolcanlogin FROM pg_roles WHERE rolname IN ('es_api', 'es_worker') ORDER BY 1"
    ).fetchall()
    assert rows == [("es_api", False, True), ("es_worker", False, True)]
    settings = image_db.execute(
        "SELECT s.setconfig FROM pg_db_role_setting s JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = 'es_api'"
    ).fetchone()
    assert settings is not None
    assert set(cast(list[str], settings[0])) == {  # 0002's three (0004 tunes the workers), 0003's statement timeout
        "work_mem=64MB",
        "max_parallel_workers_per_gather=0",
        "jit=off",
        "statement_timeout=5s",
    }
    for role in ("es_api", "es_worker"):
        with psycopg.connect(make_conninfo(db_dsn, user=role), autocommit=True, connect_timeout=10) as conn:
            assert conn.execute("SELECT current_user, count(*) >= 0 FROM api_keys").fetchone() == (role, True)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("CREATE TABLE es_role_probe (x int)")
