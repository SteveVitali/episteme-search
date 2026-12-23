"""The db image: the startup test (REQ-C1-02, Part 03 §3.1.1) and the image check (REQ-C2-01, Part 05 §5.1).

Runnable before migration 0001 exists: the extension check creates the extensions in a scratch database and drops
it after. M0.2's catalog snapshot pins the installed set once 0001 runs.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql

from tests.support.pins import db_base_image

pytestmark = pytest.mark.image

Conn = psycopg.Connection[tuple[object, ...]]

# Part 03 §3.1.1, as `SHOW` reports each value.
SETTINGS = {
    "shared_buffers": "2GB",
    "effective_cache_size": "5GB",
    "work_mem": "16MB",
    "maintenance_work_mem": "512MB",
    "autovacuum_max_workers": "2",
    "autovacuum_work_mem": "256MB",
    "max_connections": "50",
    "max_wal_size": "2GB",
    "wal_compression": "zstd",
    "random_page_cost": "1.1",
    "idle_in_transaction_session_timeout": "30s",
    "log_parameter_max_length": "0",
    "log_parameter_max_length_on_error": "0",
    "shared_preload_libraries": "pg_stat_statements",
}
BM25_NAMES = re.compile(r"bm25|pg_search|pg_textsearch|paradedb", re.IGNORECASE)
SCRATCH_DB = "es_image_check"


def _one(conn: Conn, query: str) -> object:
    row = conn.execute(query).fetchone()
    assert row is not None
    return row[0]


def test_server_is_postgresql_18_or_later(image_db: Conn) -> None:
    version = int(str(_one(image_db, "SHOW server_version_num")))
    assert version >= 180000, version


@pytest.mark.parametrize(("name", "expected"), sorted(SETTINGS.items()))
def test_section_3_1_1_settings(image_db: Conn, name: str, expected: str) -> None:
    assert _one(image_db, f"SHOW {name}") == expected


def test_settings_come_from_the_config_file(image_db: Conn) -> None:
    rows = image_db.execute(
        "SELECT name, sourcefile FROM pg_settings WHERE name = ANY(%s)", [list(SETTINGS)]
    ).fetchall()
    assert {str(name) for name, _ in rows} == set(SETTINGS)
    for name, source in rows:
        assert source == "/etc/postgresql/postgresql.conf", name


@pytest.fixture
def scratch(image_db: Conn, db_dsn: str) -> Iterator[Conn]:
    image_db.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(SCRATCH_DB)))
    image_db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(SCRATCH_DB)))
    try:
        with psycopg.connect(db_dsn, dbname=SCRATCH_DB, autocommit=True, connect_timeout=10) as conn:
            yield conn
    finally:
        image_db.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(SCRATCH_DB)))


def test_image_check_extensions(scratch: Conn) -> None:
    scratch.execute("CREATE EXTENSION vector")
    scratch.execute("CREATE EXTENSION pg_stat_statements")
    rows = scratch.execute("SELECT extname, extversion FROM pg_extension").fetchall()
    installed = {str(name): str(version) for name, version in rows}
    assert set(installed) == {"plpgsql", "vector", "pg_stat_statements"}
    vector = tuple(int(p) for p in str(installed["vector"]).split("."))
    assert vector >= (0, 8, 7), installed["vector"]
    assert vector[:2] == (0, 8), installed["vector"]  # vector 0.8.x (Part 03 §3.1.1)
    # pg_stat_statements is preloaded, so its view answers.
    assert scratch.execute("SELECT count(*) FROM pg_stat_statements").fetchone() is not None


def test_no_bm25_extension_is_available(image_db: Conn) -> None:
    available = [str(r[0]) for r in image_db.execute("SELECT name FROM pg_available_extensions").fetchall()]
    assert "vector" in available and "pg_stat_statements" in available
    assert not [name for name in available if BM25_NAMES.search(name)]


def test_pgcrypto_is_not_installed_by_default(image_db: Conn) -> None:
    """uuidv7() and sha256() are built in, so pgcrypto is not installed (Part 03 §3.1.1)."""
    assert _one(image_db, "SELECT count(*) FROM pg_extension WHERE extname = 'pgcrypto'") == 0
    assert _one(image_db, "SELECT length(uuidv7()::text)") == 36
    assert _one(image_db, "SELECT length(sha256('x'::bytea))") == 32


def _in(image: str, script: str) -> str:
    return subprocess.run(["docker", "run", "--rm", "--entrypoint", "sh", image, "-c", script], capture_output=True,
                          text=True, check=True).stdout  # fmt: skip


def test_the_build_upgrades_the_os_packages_and_holds_postgresql() -> None:
    """Part 09 §9.12's `db` row (REQ-D1-29; M4c.3a): each build takes the base's OS updates, PostgreSQL held, so the
    server moves only by a digest bump. ``postgresql-18`` is the base image's own version, and against the archive
    now nothing but held packages is left to upgrade (a week with no update leaves apt's history empty, so it is not
    what is read)."""
    built = os.environ.get("ES_DB_IMAGE") or pytest.fail("ES_DB_IMAGE is not set: the images workflow builds es-db:ci")
    version = "dpkg-query --showformat '${Version}' --show postgresql-18"
    assert _in(built, version) == _in(db_base_image(), version)
    assert _in(built, "apt-mark showhold").split() == ["postgresql-18"]
    pending = _in(built, "apt-get update -qq >/dev/null && apt-get --simulate upgrade")
    assert re.search(r"^0 upgraded, 0 newly installed", pending, re.M), pending[-2000:]
