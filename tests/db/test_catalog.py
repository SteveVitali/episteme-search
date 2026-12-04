"""The catalog snapshot test (REQ-F2-02; spec Part 03 §3.2): the applied catalog equals the committed snapshot, which
the committed script (`python -m tests.db.catalog --write`) generates; 0001 alone has §3.2's counts.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import psycopg
import pytest

from es.db.migrate import MIGRATIONS_DIR, migrate
from tests.db.catalog import SNAPSHOT_FILE, catalog_snapshot, counts, diff, render
from tests.support.database import Database
from tests.support.pins import db_base_versions

type Conn = psycopg.Connection[tuple[object, ...]]

# §3.2 and REQ-F2-02 for 0001 as amended (S-61). 0001 is frozen (an applied file never changes, §11.7), so pinning
# its counts is pinning a frozen artifact, not a living record. Checks are counted as §3.2 says: 29 in `public`.
COUNTS_OF_0001 = {
    "tables": 43,
    "tables_logged": 40,
    "tables_unlogged": 3,
    "indexes": 98,
    "indexes_logged": 94,
    "indexes_unlogged": 4,
    "views": 2,
    "materialized_views": 1,
    "enums": 31,
    "foreign_keys": 30,
    "checks": 29,
    "functions": 4,
    "triggers": 2,
}


def only_0001(tmp_path: Path, edit: bytes | None = None) -> Path:
    directory = tmp_path / "migrations"
    directory.mkdir()
    shutil.copy(MIGRATIONS_DIR / "0001_init.sql", directory)
    if edit is not None:
        path = directory / "0001_init.sql"
        text = path.read_bytes()
        old, new = edit.split(b"=>")
        assert text.count(old) == 1
        path.write_bytes(text.replace(old, new))
    return directory


@pytest.mark.mirror_unguarded  # the snapshot is the migrated catalog; the test-only guard is not part of it
def test_the_applied_catalog_is_the_committed_snapshot(conn: Conn) -> None:
    """The template is migrated through every shipped migration; its catalog renders to the committed file."""
    applied = render(catalog_snapshot(conn))
    committed = SNAPSHOT_FILE.read_text(encoding="utf-8")
    assert applied == committed, "regenerate with `make schema-snapshot`\n" + diff(committed, applied)


def test_0001_alone_has_the_counts_of_section_3_2(empty_db: Database, tmp_path: Path) -> None:
    with empty_db.connect() as conn:
        migrate(conn, only_0001(tmp_path))
        snapshot = catalog_snapshot(conn)
    assert snapshot["counts"] == COUNTS_OF_0001
    extensions = snapshot["extensions"]
    assert set(extensions) == {"plpgsql", "vector", "pg_stat_statements"}  # §3.2: 0001 creates two, plpgsql is built in
    assert extensions["vector"] == db_base_versions()[0]  # the pgvector the pinned image ships


def test_the_snapshot_pins_every_columns_type_default_and_nullability() -> None:
    snapshot = json.loads(SNAPSHOT_FILE.read_text(encoding="utf-8"))
    assert counts(snapshot) == snapshot["counts"]
    for name, table in {**snapshot["tables"], **snapshot["views"]}.items():
        assert table["columns"], name
        for column in table["columns"]:
            assert {"name", "type", "default", "not_null"} <= set(column), (name, column)
    jobs = {c["name"]: c for c in snapshot["tables"]["jobs"]["columns"]}
    assert jobs["max_attempts"] == {"name": "max_attempts", "type": "integer", "default": "8", "not_null": True}
    assert jobs["job_id"]["identity"] == "always"  # GENERATED ALWAYS AS IDENTITY
    tsv = {c["name"]: c for c in snapshot["tables"]["search_text"]["columns"]}["tsv"]
    assert tsv.get("compression") == "lz4"
    emb = {c["name"]: c for c in snapshot["tables"]["doc_embeddings"]["columns"]}["emb"]
    assert emb.get("storage") == "plain"  # SET STORAGE PLAIN


def test_an_edited_0001_fails_the_snapshot(empty_db: Database, tmp_path: Path) -> None:
    edited = only_0001(tmp_path, b"max_attempts integer NOT NULL DEFAULT 8=>max_attempts integer NOT NULL DEFAULT 9")
    with empty_db.connect() as conn:
        migrate(conn, edited)
        applied = render(catalog_snapshot(conn))
    committed = SNAPSHOT_FILE.read_text(encoding="utf-8")
    assert applied != committed
    changed = [line for line in diff(committed, applied).splitlines() if line.startswith(("-", "+"))]
    assert changed == [
        "--- committed",
        "+++ applied",
        '-    {"name": "max_attempts", "type": "integer", "default": "8", "not_null": true},',
        '+    {"name": "max_attempts", "type": "integer", "default": "9", "not_null": true},',
    ]


def test_a_dropped_nullability_or_type_change_fails_too(empty_db: Database, tmp_path: Path) -> None:
    edited = only_0001(tmp_path, b"name text NOT NULL, language text NOT NULL,=>name text, language varchar NOT NULL,")
    with empty_db.connect() as conn:
        migrate(conn, edited)
        outlets = {c["name"]: c for c in catalog_snapshot(conn)["tables"]["outlets"]["columns"]}
    assert outlets["name"]["not_null"] is False
    assert outlets["language"]["type"] == "character varying"
