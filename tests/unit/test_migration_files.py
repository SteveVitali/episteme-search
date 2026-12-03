"""Migration 0001 is `docs/design/schema/0001_init.sql` byte for byte (spec §3.2.2 step 1, §11.3 "Migration 0001",
§11.7; REQ-C1-03, REQ-E1-18, REQ-F2-01), and the runner's file rules (§3.2.2 step 3), without a database.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from es.db.migrate import FILE_NAME, MIGRATIONS_DIR, MigrationError, discover
from tests.support.pins import REPO_ROOT

DESIGN_0001 = REPO_ROOT / "docs" / "design" / "schema" / "0001_init.sql"
SPEC = (REPO_ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stated_digest() -> str:
    """The digest §3.2 states for 0001, read from the spec."""
    section = SPEC.split("## 3.2 The schema by reference, migrations and roles", 1)[1].split("### 3.2.1", 1)[0]
    match = re.search(r"SHA-256 of the file[^`]*`([0-9a-f]{64})`", section)
    assert match, "§3.2 states 0001's SHA-256"
    return match.group(1)


def test_0001_is_the_design_file_byte_for_byte() -> None:
    assert sha256(MIGRATIONS_DIR / "0001_init.sql") == sha256(DESIGN_0001)


def test_0001_has_the_digest_section_3_2_states() -> None:
    assert sha256(MIGRATIONS_DIR / "0001_init.sql") == stated_digest()
    assert sha256(DESIGN_0001) == stated_digest()


def test_the_shipped_migrations_start_at_0001_without_gaps() -> None:
    migrations = discover()
    assert [m.version for m in migrations] == list(range(1, len(migrations) + 1))
    assert migrations[0].name == "0001_init.sql"
    assert all(m.checksum == hashlib.sha256(m.path.read_bytes()).digest() for m in migrations)
    assert all(p.suffix == ".sql" for p in MIGRATIONS_DIR.iterdir() if p.is_file())  # nothing else in there


def _write(directory: Path, *names: str) -> Path:
    directory.mkdir(exist_ok=True)
    for name in names:
        (directory / name).write_text(f"-- {name}\nSELECT 1;\n", encoding="utf-8")
    return directory


def test_discover_orders_by_number(tmp_path: Path) -> None:
    found = discover(_write(tmp_path / "m", "0002_b.sql", "0001_a.sql", "0003_c.sql"))
    assert [m.name for m in found] == ["0001_a.sql", "0002_b.sql", "0003_c.sql"]


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (("0001_a.sql", "0003_c.sql"), "a gap in the migration numbers: missing 0002"),
        (("0002_b.sql",), "missing 0001"),
        (("0001_a.sql", "0001_b.sql"), "version 0001 is taken"),
        (("0001_a.sql", "1_b.sql"), "NNNN_<lowercase_name>.sql"),
        (("0001_a.sql", "0002_Bad-Name.sql"), "NNNN_<lowercase_name>.sql"),
    ],
)
def test_discover_refuses_gaps_duplicates_and_bad_names(tmp_path: Path, names: tuple[str, ...], message: str) -> None:
    with pytest.raises(MigrationError, match=re.escape(message)):
        discover(_write(tmp_path / "m", *names))


def test_an_empty_directory_has_no_migrations(tmp_path: Path) -> None:
    assert discover(_write(tmp_path / "m")) == []


def test_the_file_name_rule() -> None:
    assert FILE_NAME.match("0002_roles_and_grants.sql")
    for bad in ("0002_roles.SQL", "02_roles.sql", "0002-roles.sql", "0002_.sql", "0002_Roles.sql"):
        assert not FILE_NAME.match(bad), bad
