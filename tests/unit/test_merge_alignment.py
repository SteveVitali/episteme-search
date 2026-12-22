"""Merge alignment (spec Part 08 §8.13; Part 11 §11.11.2; REQ-C6-33; M4b.2): the merge-key lint and the frozen key hash.

§8.13 keeps three things stable for the merge with Episteme: user state keyed by ``account_id``, the key-hash input of
§8.3, and the graduation map naming E-6 and E-7. The lint (``tests/lint/merge.py``, a row of the one harness) passes on
the tree and fails on each planted violation; the vector pins the hash.
"""

from __future__ import annotations

import shutil
import textwrap
from pathlib import Path

import pytest

from es.shell.keys import display_prefix, secret_sha256
from tests.lint import harness
from tests.lint.merge import GRADUATION_MAP, scan
from tests.lint.migrations import MIGRATIONS
from tests.support.pins import REPO_ROOT
from tests.unit.test_keys import VECTOR_HASH, VECTOR_KEY, VECTOR_PREFIX

_MAP = """\
## 11.11 Graduation map and first-month fold

**At the merge with Episteme:** E-6 (GitHub sign-in in Episteme) and E-7 (`esk_` keys imported).

## 11.12 Next
"""


def _tree(tmp_path: Path, sql: str, graduation: str = _MAP) -> Path:
    (tmp_path / MIGRATIONS).mkdir(parents=True)
    (tmp_path / MIGRATIONS / "0001_init.sql").write_text(textwrap.dedent(sql), encoding="utf-8")
    target = tmp_path / GRADUATION_MAP
    target.parent.mkdir(parents=True)
    target.write_text(graduation, encoding="utf-8")
    return tmp_path


_ACCOUNTS = "CREATE TABLE accounts (account_id uuid PRIMARY KEY, github_user_id bigint, github_login text);\n"


def test_the_rule_is_in_the_harness_and_the_tree_is_clean() -> None:
    assert "merge-keys" in [r.id for r in harness.RULES]
    assert scan(REPO_ROOT) == []


def test_a_clean_planted_tree_passes(tmp_path: Path) -> None:
    sql = (
        _ACCOUNTS
        + """\
    CREATE UNIQUE INDEX accounts_login ON accounts (lower(github_login));
    CREATE TABLE api_keys (key_id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES accounts (account_id));
    CREATE TABLE monitors (monitor_id uuid, account_id uuid REFERENCES accounts);
    -- a comment naming github_login on another table is not a statement
    CREATE TABLE notes (body text DEFAULT 'github_login');
    """
    )
    assert scan(_tree(tmp_path, sql)) == []


@pytest.mark.parametrize(
    ("sql", "needle"),
    [
        ("CREATE TABLE monitors (monitor_id uuid, github_login text);", "monitors names a GitHub identity column"),
        ("ALTER TABLE api_keys ADD COLUMN github_user_id bigint;", "api_keys names a GitHub identity column"),
        ("CREATE INDEX monitors_login ON monitors (github_login);", "an index on github_login outside accounts"),
        ("CREATE TABLE m (owner text REFERENCES accounts (github_login));", "a foreign key on github_login"),
        ("CREATE TABLE m (owner bigint REFERENCES accounts (github_user_id));", "not on account_id"),
    ],
)
def test_each_planted_violation_fails(tmp_path: Path, sql: str, needle: str) -> None:
    found = scan(_tree(tmp_path, _ACCOUNTS + sql + "\n"))
    assert any(needle in f.message for f in found), found
    assert {(f.path, f.line) for f in found} == {(f"{MIGRATIONS}/0001_init.sql", 2)}


@pytest.mark.parametrize("missing", ["E-6", "E-7"])
def test_a_graduation_map_without_e6_or_e7_fails(tmp_path: Path, missing: str) -> None:
    graduation = _MAP.replace(f"{missing} (", "the other item (")
    found = scan(_tree(tmp_path, _ACCOUNTS, graduation))
    assert [f.message for f in found] == [f"§11.11's graduation map does not name {missing} (§8.13)"]


def test_e6_or_e7_outside_section_11_11_does_not_count(tmp_path: Path) -> None:
    graduation = "## 11.10 Other\n\nE-6 (x) and E-7 (y).\n\n## 11.11 Graduation map\n\nNothing.\n"
    assert len(scan(_tree(tmp_path, _ACCOUNTS, graduation))) == 2


def test_a_missing_graduation_map_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path, _ACCOUNTS)
    shutil.rmtree(root / "docs")
    assert [f.message for f in scan(root)] == ["the graduation map (Part 11 §11.11) is missing"]


def test_the_key_hash_input_is_frozen() -> None:
    """§8.3's vector, the input E-7 imports byte for byte: SHA-256 of the whole key, prefix included, unnormalized."""
    key = VECTOR_KEY
    assert secret_sha256(key).hex() == VECTOR_HASH
    assert display_prefix(key) == VECTOR_PREFIX
    assert secret_sha256(key.lower()) != secret_sha256(key)  # never normalized
    assert secret_sha256(key.removeprefix("esk_")) != secret_sha256(key)  # the prefix is part of the input
