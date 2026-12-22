"""The merge-key lint (spec Part 08 §8.13; Part 11 §11.1's placement table, "M4b | REQ-C6-33 | the merge-key lint",
§11.11.2; REQ-C6-33; M4b.2): a row of the one harness (``tests/lint/harness.py``).

§8.13 keeps three things stable so that Episteme can move accounts and keys without re-issue. This lint checks the two
that the tree can show, over every migration's statements (read as the migration lint reads them, comments and
literals blanked):

- **user state keyed by ``account_id``**: only ``accounts`` has a ``github_login`` or ``github_user_id`` column; no
  index or foreign key names ``github_login`` outside ``accounts``; every foreign key to ``accounts`` names
  ``account_id`` (or its primary key, by default);
- **the graduation map names E-6 and E-7**: Part 11 §11.11 (``docs/spec_src/11_build-ladder.md``) holds both, as the
  work Episteme does at the merge.

The third, the frozen key-hash input (§8.3: prefix included, never normalized), is the test vector's
(``tests/unit/test_merge_alignment.py``), and the live schema's half of the first is ``tests/db/test_store_table.py``'s.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from tests.lint.migrations import MIGRATIONS, statements

__all__ = ["GRADUATION_MAP", "Finding", "scan"]

GRADUATION_MAP = "docs/spec_src/11_build-ladder.md"
_IDENT = r'"?([A-Za-z_][A-Za-z0-9_]*)"?'
_CREATE_TABLE = re.compile(rf"^CREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{_IDENT}", re.IGNORECASE)
_ALTER_TABLE = re.compile(rf"^ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?{_IDENT}", re.IGNORECASE)
_INDEX = re.compile(rf"^CREATE\s+(?:UNIQUE\s+)?INDEX\b.*?\bON\s+(?:ONLY\s+)?{_IDENT}\s*(?:USING\s+\w+\s*)?\((.*)",
                    re.IGNORECASE | re.DOTALL)  # fmt: skip
_REFERENCES = re.compile(rf"\bREFERENCES\s+{_IDENT}\s*(\(([^)]*)\))?", re.IGNORECASE)
_GITHUB_COLUMN = re.compile(r"\bgithub_(login|user_id)\b", re.IGNORECASE)
_LOGIN = re.compile(r"\bgithub_login\b", re.IGNORECASE)
_MERGE_ITEMS = ("E-6", "E-7")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    message: str


def _line(text: str, needle: str) -> int:
    at = text.find(needle)
    return text.count("\n", 0, at) + 1 if at >= 0 else 0


def _statement_findings(rel: str, line: int, statement: str) -> list[Finding]:
    """One statement, upper-cased with comments and literals blanked (``tests.lint.migrations.statements``)."""
    found: list[Finding] = []
    head = statement.lstrip()
    table_match = _CREATE_TABLE.match(head) or _ALTER_TABLE.match(head)
    table = table_match.group(1).lower() if table_match else None
    index = _INDEX.match(head)
    if index and index.group(1).lower() != "accounts" and _LOGIN.search(index.group(2)):
        found.append(Finding(rel, line, f"an index on github_login outside accounts ({index.group(1)}); §8.13"))
    if table is not None and table != "accounts" and _GITHUB_COLUMN.search(head):
        found.append(Finding(rel, line, f"{table} names a GitHub identity column: user state is keyed by account_id"))
    for ref in _REFERENCES.finditer(head):
        target, columns = ref.group(1).lower(), (ref.group(3) or "").strip().strip('"').lower()
        if _LOGIN.search(ref.group(0)):
            found.append(Finding(rel, line, "a foreign key on github_login; §8.13 keys user state by account_id"))
        elif target == "accounts" and columns not in ("", "account_id"):
            found.append(Finding(rel, line, f"a foreign key to accounts ({columns}) not on account_id; §8.13"))
    return found


def _map_findings(root: Path) -> list[Finding]:
    path = root / GRADUATION_MAP
    if not path.exists():
        return [Finding(GRADUATION_MAP, 0, "the graduation map (Part 11 §11.11) is missing")]
    text = path.read_text(encoding="utf-8")
    start = text.find("## 11.11 ")
    end = text.find("\n## ", start + 1) if start >= 0 else -1
    section = text[start : end if end >= 0 else None] if start >= 0 else ""
    return [
        Finding(GRADUATION_MAP, _line(text, "## 11.11 "), f"§11.11's graduation map does not name {item} (§8.13)")
        for item in _MERGE_ITEMS
        if not re.search(rf"\*\*{item}\*\*|\b{item}\b \(", section)
    ]


def scan(root: Path) -> list[Finding]:
    found: list[Finding] = []
    for path in sorted((root / MIGRATIONS).glob("*.sql")):
        rel = path.relative_to(root).as_posix()
        for line, statement in statements(path.read_text(encoding="utf-8")):
            found.extend(_statement_findings(rel, line, statement))
    return found + _map_findings(root)
