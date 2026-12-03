"""The migration lint (spec §9.9 "Migration safety", §11.7; REQ-D1-20, REQ-E1-18): a row of the one harness.

It fails an unannotated destructive statement, passes one under a ``contract-after`` header naming a commit already in
the history, passes 0001, and refuses transaction control; keywords inside comments, literals and function bodies are
not statements.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.lint.harness import RULES, check_migration_files, run
from tests.lint.migrations import contract_after, lint_file, statements
from tests.support.pins import REPO_ROOT

MIGRATIONS = Path("es/db/migrations")
FIRST = "CREATE TABLE t (id integer PRIMARY KEY, c text, d text);\n"


def tree(tmp_path: Path, second: str, *, git: bool = False) -> Path:
    """A repository with 0001 (a table) and a second migration, optionally a git checkout with one commit."""
    directory = tmp_path / MIGRATIONS
    directory.mkdir(parents=True)
    (directory / "0001_init.sql").write_text(FIRST, encoding="utf-8")
    if git:
        env = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
        subprocess.run(["git", *env, "-C", str(tmp_path), "add", "."], check=True)
        subprocess.run(["git", *env, "-C", str(tmp_path), "commit", "--quiet", "-m", "release"], check=True)
    (directory / "0002_change.sql").write_text(second, encoding="utf-8")
    return tmp_path


def head(root: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def messages(root: Path) -> list[str]:
    return [f"{v.path}:{v.line}: {v.message}" for v in check_migration_files(root)]


def test_the_rule_is_a_row_of_the_one_harness() -> None:
    assert "migration" in {rule.id for rule in RULES}


def test_the_shipped_migrations_pass() -> None:
    """0001 passes as it is (it has no destructive statement), and so does every later file."""
    assert check_migration_files(REPO_ROOT) == []
    assert lint_file(REPO_ROOT, REPO_ROOT / MIGRATIONS / "0001_init.sql") == []


def test_an_unannotated_drop_column_fails(tmp_path: Path) -> None:
    root = tree(tmp_path, "-- drops a column\nALTER TABLE t DROP COLUMN c;\n")
    assert messages(root) == [
        f"{MIGRATIONS}/0002_change.sql:2: destructive statement (DROP) without a `-- contract-after: <release>` "
        "header (§9.9)"
    ]
    assert [v.rule for v in run(root, [r for r in RULES if r.id == "migration"])] == ["migration"]


def test_a_contract_after_header_naming_an_applied_release_passes(tmp_path: Path) -> None:
    root = tree(tmp_path, "", git=True)
    (root / MIGRATIONS / "0002_change.sql").write_text(
        f"-- Contract: c has had no reader since the named release.\n-- contract-after: {head(root)[:12]}\n"
        "ALTER TABLE t DROP COLUMN c;\n",
        encoding="utf-8",
    )
    assert messages(root) == []


def test_a_header_naming_an_unknown_commit_or_no_release_fails(tmp_path: Path) -> None:
    root = tree(tmp_path, "", git=True)
    path = root / MIGRATIONS / "0002_change.sql"
    path.write_text("-- contract-after: 0123456789abcdef\nALTER TABLE t DROP COLUMN c;\n", encoding="utf-8")
    assert messages(root) == [
        f"{MIGRATIONS}/0002_change.sql:1: contract-after names 0123456789abcdef, which is not a commit already in "
        "this history"
    ]
    path.write_text("-- contract-after: next-release\nALTER TABLE t DROP COLUMN c;\n", encoding="utf-8")
    assert messages(root) == [
        f"{MIGRATIONS}/0002_change.sql:1: contract-after names 'next-release', not a release (a git commit, 7-40 hex)"
    ]


def test_a_header_after_the_first_statement_does_not_count(tmp_path: Path) -> None:
    root = tree(tmp_path, "ALTER TABLE t DROP COLUMN c;\n-- contract-after: 0123456\n")
    assert len(messages(root)) == 1


@pytest.mark.parametrize(
    ("sql", "kind"),
    [
        ("DROP TABLE t;", "DROP"),
        ("DROP INDEX IF EXISTS t_c;", "DROP"),
        ("ALTER TABLE t ALTER COLUMN c DROP DEFAULT;", "DROP"),
        ("ALTER TABLE t DROP CONSTRAINT t_pkey;", "DROP"),
        ("ALTER TABLE t RENAME COLUMN c TO e;", "RENAME"),
        ("ALTER TABLE t RENAME TO u;", "RENAME"),
        ("ALTER TABLE t ALTER COLUMN c TYPE varchar(10);", "ALTER … TYPE"),
        ("alter table t alter c type integer using c::integer;", "ALTER … TYPE"),
        ("ALTER TABLE t ALTER COLUMN c SET DATA TYPE bigint;", "ALTER … TYPE"),
        ("ALTER TABLE t ALTER COLUMN c SET NOT NULL;", "SET NOT NULL"),
        ("ALTER TABLE t\n  ALTER COLUMN c\n  SET   NOT\n  NULL;", "SET NOT NULL"),
        ("ALTER TABLE t ADD CONSTRAINT t_c_nn NOT NULL c;", "SET NOT NULL"),
        # A required column without a default: it fails on rows, and the previous release's inserts fail.
        ("ALTER TABLE t ADD COLUMN e text NOT NULL;", "SET NOT NULL"),
        ("ALTER TABLE t ADD e numeric(10, 2) NOT NULL;", "SET NOT NULL"),
        ("ALTER TABLE t ADD COLUMN IF NOT EXISTS e integer CHECK (e IS NOT NULL);", "SET NOT NULL"),
        ("ALTER TABLE t ADD COLUMN f text DEFAULT 'x', ADD COLUMN e text NOT NULL;", "SET NOT NULL"),
        # A DO block runs during the migration: what it executes counts, whichever way its body is quoted.
        ("DO $$ BEGIN EXECUTE 'ALTER TABLE t DROP COLUMN c'; END $$;", "DROP"),
        ("DO 'BEGIN EXECUTE ''DROP TABLE t''; END';", "DROP"),
        # A word ending in e before a quote is not an E'' string: the literal ends at its quote.
        ("SELECT date'2020\\'; DROP TABLE t; --';", "DROP"),
    ],
)
def test_each_destructive_statement_of_section_9_9_fails(tmp_path: Path, sql: str, kind: str) -> None:
    found = messages(tree(tmp_path, sql + "\n"))
    assert found and all(f"destructive statement ({kind})" in m for m in found), found


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TYPE doc_status ADD VALUE 'archived';",  # additive
        "ALTER TABLE t ADD COLUMN e text;",
        "ALTER TABLE t ALTER COLUMN c SET DEFAULT 'x';",
        "ALTER TABLE t ALTER COLUMN c SET STORAGE PLAIN;",
        "ALTER TABLE t ALTER COLUMN c SET COMPRESSION lz4;",
        "CREATE INDEX t_dropped ON t (c);",  # DROP only as part of an identifier
        "-- DROP TABLE t;\nCOMMENT ON TABLE t IS 'we never DROP or RENAME anything';",
        "/* DROP TABLE t; /* nested */ RENAME */ SELECT 1;",
        'CREATE TABLE "DROP" (id integer);',
        "CREATE FUNCTION f() RETURNS void LANGUAGE plpgsql AS $body$ BEGIN DROP TABLE t; COMMIT; END $body$;",
        "DO $$ BEGIN RAISE NOTICE 'x'; END $$;",
        "SELECT E'it\\'s DROP';",
        "ALTER TABLE t ADD COLUMN e text NOT NULL DEFAULT 'x';",  # old inserts get the default
        "ALTER TABLE t ADD COLUMN e bigint NOT NULL GENERATED ALWAYS AS IDENTITY;",
        "ALTER TABLE t ADD COLUMN e text, ADD CONSTRAINT t_e_check CHECK (e <> '');",
        "CREATE TABLE u (id integer NOT NULL, e text NOT NULL);",  # a new table has no rows and no old writer
    ],
)
def test_additive_statements_and_quoted_keywords_pass(tmp_path: Path, sql: str) -> None:
    assert messages(tree(tmp_path, sql + "\n")) == []


def test_a_begin_atomic_body_is_one_statement_with_its_function(tmp_path: Path) -> None:
    """The ``;`` inside a SQL-standard body separate its statements, not the file's: its ``END`` is no transaction
    control, and the statement after it is read on its own line."""
    function = (
        "CREATE FUNCTION f(x integer) RETURNS integer LANGUAGE sql\nBEGIN ATOMIC\n  SELECT CASE WHEN x > 0 THEN 1"
        " ELSE 0 END;\n  SELECT x;\nEND;\n"
    )
    assert messages(tree(tmp_path / "a", function)) == []
    assert messages(tree(tmp_path / "b", function + "DROP TABLE t;\n")) == [
        f"{MIGRATIONS}/0002_change.sql:6: destructive statement (DROP) without a `-- contract-after: <release>` "
        "header (§9.9)"
    ]


@pytest.mark.parametrize("sql", ["BEGIN;", "START TRANSACTION;", "COMMIT;", "ROLLBACK;", "END;", "SAVEPOINT s;"])
def test_transaction_control_fails(tmp_path: Path, sql: str) -> None:
    found = messages(tree(tmp_path, f"{sql}\nCREATE TABLE u (id integer);\n"))
    assert found == [
        f"{MIGRATIONS}/0002_change.sql:1: transaction control: the runner wraps each file in one transaction (§3.2.2)"
    ]


def test_file_name_and_gap_rules_come_from_the_runner(tmp_path: Path) -> None:
    root = tree(tmp_path, "SELECT 1;\n")
    (root / MIGRATIONS / "0002_change.sql").rename(root / MIGRATIONS / "0003_change.sql")
    assert messages(root) == [f"{MIGRATIONS}:0: a gap in the migration numbers: missing 0002"]


def test_statement_lines_and_the_header_reader() -> None:
    text = "-- contract-after: abc1234\n\n/* note */\nCREATE TABLE a (x int);\n\nDROP\n  TABLE b;\n"
    assert statements(text) == [(4, "CREATE TABLE A (X INT)"), (6, "DROP TABLE B")]
    assert contract_after(text) == (1, "abc1234")
    assert contract_after("SELECT 1;\n-- contract-after: abc1234\n") is None
