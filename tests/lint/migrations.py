"""The migration lint (spec Part 09 §9.9 "Migration safety", Part 11 §11.7; REQ-D1-20, REQ-E1-18): a row of the one
harness (``tests/lint/harness.py``), run in ``test`` from M0.2, before the second migration exists.

- Migrations expand, then contract: a destructive statement (``DROP``, ``RENAME``, ``ALTER … TYPE``, ``SET NOT NULL``)
  needs a ``-- contract-after: <release>`` header naming a release already applied. ``ALTER TABLE … ADD [COLUMN] c …
  NOT NULL`` without a ``DEFAULT`` (or ``GENERATED``) counts with ``SET NOT NULL``: it fails on a table with rows, and
  the previous release's inserts fail on an empty one. A release is a git commit (§9.9:
  ``es-deploy <app> <db> <git_sha>``), so the header names a commit that this checkout already holds as an ancestor;
  whether that release reached the VM is ``es-deploy``'s record (M4c.4b).
- The files contain no transaction control: the runner wraps each in one transaction (Part 03 §3.2.2).
- Files are ``NNNN_<name>.sql`` without gaps (the runner's own ``discover`` decides).

Statements are read after comments, string literals, quoted identifiers and dollar-quoted bodies are blanked, so a
function's PL/pgSQL ``BEGIN … END`` or a ``DROP`` inside a comment is not a statement. A ``DO`` block's body (dollar- or
single-quoted) runs during the migration, so it is kept and read whole, its literals included (``EXECUTE 'DROP …'``
counts); a SQL-standard
``BEGIN ATOMIC … END`` body is one statement with its function.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

__all__ = ["MIGRATIONS", "Finding", "contract_after", "lint_file", "lint_tree", "statements"]

MIGRATIONS = "es/db/migrations"
_HEADER = re.compile(r"^--\s*contract-after:\s*(?P<release>\S*)\s*$", re.IGNORECASE)
_RELEASE = re.compile(r"^[0-9a-f]{7,40}$")
_DOLLAR = re.compile(r"\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$")
_IDENT_CHAR = re.compile(r"[A-Za-z0-9_$]")
_DO = re.compile(r"^DO\b")
_WORD = re.compile(r"\b(BEGIN\s+ATOMIC|CASE|END)\b")

DESTRUCTIVE: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("DROP", re.compile(r"\bDROP\b")),
    ("RENAME", re.compile(r"\bRENAME\b")),
    ("ALTER … TYPE", re.compile(r"\bALTER\s+(?:COLUMN\s+)?(?!TYPE\b)\S+\s+(?:SET\s+DATA\s+)?TYPE\b")),
    ("SET NOT NULL", re.compile(r"\bSET\s+NOT\s+NULL\b|\bADD\s+(?:CONSTRAINT\s+\S+\s+)?NOT\s+NULL\b")),
)
# ALTER TABLE … ADD [COLUMN] [IF NOT EXISTS] <column> … NOT NULL, one action of the statement's comma-separated list.
_ALTER_TABLE = re.compile(r"^ALTER\s+TABLE\b")
_ADD_COLUMN = re.compile(
    r"^ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?!(?:CONSTRAINT|PRIMARY|UNIQUE|CHECK|FOREIGN|EXCLUDE)\b)\S"
)
_NOT_NULL = re.compile(r"\bNOT\s+NULL\b")
_FILLED = re.compile(r"\b(?:DEFAULT|GENERATED)\b")
_TRANSACTION = re.compile(
    r"^(?:BEGIN|START\s+TRANSACTION|COMMIT|END|ROLLBACK|ABORT|SAVEPOINT|RELEASE|PREPARE\s+TRANSACTION)\b"
)


@dataclass(frozen=True)
class Finding:
    line: int
    message: str


def _block_comment_end(text: str, i: int) -> int:
    depth, i = 1, i + 2
    while i < len(text) and depth:
        if text.startswith("/*", i):
            depth, i = depth + 1, i + 2
        elif text.startswith("*/", i):
            depth, i = depth - 1, i + 2
        else:
            i += 1
    return i


def _quoted_end(text: str, i: int) -> int:
    """The index after the literal or quoted identifier opening at ``i`` (doubled quotes; backslashes in E'')."""
    quote = text[i]
    # An E'' literal: the E stands alone (`date'…'` or `ESCAPE'…'` is a word followed by an ordinary literal).
    escapes = quote == "'" and i > 0 and text[i - 1] in "eE" and not (i > 1 and _IDENT_CHAR.match(text[i - 2]))
    j = i + 1
    while j < len(text):
        if (escapes and text[j] == "\\") or text.startswith(quote * 2, j):
            j += 2
        elif text[j] == quote:
            return j + 1
        else:
            j += 1
    return len(text)


def _opaque(text: str, i: int) -> tuple[int, str | None] | None:
    """A comment, literal, quoted identifier or dollar-quoted body at ``i``: its end and its placeholder (None for a
    comment); None when ordinary SQL starts at ``i``."""
    if text.startswith("--", i):
        end = text.find("\n", i)
        return (len(text) if end < 0 else end), None
    if text.startswith("/*", i):
        return _block_comment_end(text, i), None
    # A `$` inside an identifier (`a$b`) opens no quote.
    dollar = _DOLLAR.match(text, i) if text[i] == "$" and not (i and _IDENT_CHAR.match(text[i - 1])) else None
    if dollar:
        end = text.find(dollar.group(0), dollar.end())
        return (len(text) if end < 0 else end + len(dollar.group(0))), " $$ "
    if text[i] in "'\"":
        return _quoted_end(text, i), (" '' " if text[i] == "'" else ' "x" ')
    return None


def _collapsed(buf: list[str]) -> str:
    return " ".join("".join(buf).split()).upper()


def _open_atomic(statement: str) -> bool:
    """Whether a ``BEGIN ATOMIC`` body is still open: its ``;`` separate the body's statements, not this one."""
    depth = 0
    for match in _WORD.finditer(statement):
        depth += -1 if match.group(1) == "END" else 1 if depth or match.group(1) != "CASE" else 0
    return depth > 0


def _top_level_actions(statement: str) -> list[str]:
    """The statement split at the commas outside parentheses (an ``ALTER TABLE``'s action list)."""
    parts: list[str] = []
    depth = start = 0
    for i, ch in enumerate(statement):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(statement[start:i].strip())
            start = i + 1
    parts.append(statement[start:].strip())
    return parts


def _adds_a_required_column(statement: str) -> bool:
    """``ALTER TABLE … ADD [COLUMN] c … NOT NULL`` with neither ``DEFAULT`` nor ``GENERATED`` in that action."""
    if not _ALTER_TABLE.match(statement):
        return False
    actions = _top_level_actions(statement)
    first = re.search(r"\bADD\b", actions[0])  # the first action follows the table name
    actions[0] = actions[0][first.start() :] if first else ""
    return any(_ADD_COLUMN.match(a) and _NOT_NULL.search(a) and not _FILLED.search(a) for a in actions)


def _destructive(statement: str) -> list[str]:
    kinds = [name for name, pattern in DESTRUCTIVE if pattern.search(statement)]
    if "SET NOT NULL" not in kinds and _adds_a_required_column(statement):
        kinds.append("SET NOT NULL")
    return kinds


def statements(text: str) -> list[tuple[int, str]]:
    """Each statement with its first line, upper-cased with whitespace collapsed; comments dropped and the contents of
    literals, quoted identifiers and dollar-quoted bodies blanked (a ``DO`` block's body is kept whole)."""
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    line, start, i = 1, 1, 0
    while i < len(text):
        opaque = _opaque(text, i)
        if opaque is not None:
            end, placeholder = opaque
            if placeholder is not None:
                start = start if buf else line
                keep = placeholder in (" $$ ", " '' ") and _DO.match(_collapsed(buf))
                buf.append(f" {text[i:end]} " if keep else placeholder)
            elif buf:
                buf.append(" ")
            line += text.count("\n", i, end)
            i = end
            continue
        ch = text[i]
        if ch == ";" and not _open_atomic(_collapsed(buf)):
            statement = _collapsed(buf)
            if statement:
                out.append((start, statement))
            buf.clear()
        elif buf or not ch.isspace():
            start = start if buf else line  # a statement's line is that of its first non-blank character
            buf.append(ch)
        line += ch == "\n"
        i += 1
    statement = _collapsed(buf)
    if statement:
        out.append((start, statement))
    return out


def contract_after(text: str) -> tuple[int, str] | None:
    """The ``-- contract-after:`` header (line, release) from the comment block that opens the file, if any."""
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped:
            continue
        if not stripped.startswith("--"):
            return None
        match = _HEADER.match(stripped)
        if match:
            return number, match.group("release")
    return None


def _is_ancestor(root: Path, release: str) -> bool | None:
    """Whether ``release`` is a commit this checkout holds as an ancestor of HEAD; None outside a git checkout."""
    if not (root / ".git").exists():
        return None
    try:
        verify = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", release + "^{commit}"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if verify.returncode != 0:
            return False
        ancestor = subprocess.run(
            ["git", "merge-base", "--is-ancestor", verify.stdout.strip(), "HEAD"], cwd=root, check=False
        )
    except OSError:
        return None
    return ancestor.returncode == 0


def lint_file(root: Path, path: Path) -> list[Finding]:
    text = path.read_text(encoding="utf-8")
    found: list[Finding] = []
    header = contract_after(text)
    destructive: list[tuple[int, str]] = []
    for line, statement in statements(text):
        if _TRANSACTION.match(statement):
            found.append(Finding(line, "transaction control: the runner wraps each file in one transaction (§3.2.2)"))
        destructive.extend((line, name) for name in _destructive(statement))
    if not destructive:
        return found
    if header is None:
        found.extend(
            Finding(line, f"destructive statement ({name}) without a `-- contract-after: <release>` header (§9.9)")
            for line, name in destructive
        )
        return found
    header_line, release = header
    if not _RELEASE.match(release):
        found.append(Finding(header_line, f"contract-after names {release!r}, not a release (a git commit, 7-40 hex)"))
    elif _is_ancestor(root, release) is False:
        found.append(
            Finding(header_line, f"contract-after names {release}, which is not a commit already in this history")
        )
    return found


def lint_tree(root: Path) -> list[tuple[str, Finding]]:
    """Every finding under ``es/db/migrations``, as (relative path, finding)."""
    from es.db.migrate import MigrationError, discover

    directory = root / MIGRATIONS
    if not directory.is_dir():
        return []
    try:
        migrations = discover(directory)
    except MigrationError as exc:
        return [(MIGRATIONS, Finding(0, str(exc)))]
    return [
        (path.relative_to(root).as_posix(), finding)
        for path in (m.path for m in migrations)
        for finding in lint_file(root, path)
    ]
