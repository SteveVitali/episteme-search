"""The database `migrate` prepared (M0 exit (1); REQ-C1-03, REQ-F2-01): `make up` and the `images` workflow run
``python -m es.ops.migrate_and_gate`` against the db, then this checks the result there.
"""

from __future__ import annotations

from typing import cast

import psycopg
import pytest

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
