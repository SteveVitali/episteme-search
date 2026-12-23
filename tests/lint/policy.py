"""Lint rows of M1.3 (rows of the one harness, ``tests/lint/harness.py``):

- ``policy-writer`` (spec §11.5.3, Part 02 §2.3; REQ-E1-17; I-15): no statement writes ``policy_config`` (INSERT,
  UPDATE, DELETE, TRUNCATE, COPY, MERGE, or a composed statement naming the table as an identifier) outside the audited
  command path (``es/ops/policy.py``), the seed (``es/config/policy.py``) and ``es-restore``
  (``ops/vm/lib/es_host/userstate.py``, M4c.5b: the host script's load, ADR-079). Product code, its SQL and its scripts
  are scanned: ``es/``, ``eval/``, ``ops/``, ``docker/`` and ``config/``; tests set up their fixtures directly and are
  not scanned.
- ``blurb-default`` (REQ-B1-16, REQ-B2-06; Q-22): the shipped ``config/policy_defaults.toml`` seeds
  ``display_publisher_description = false``.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from tests.lint.harness import Violation, _rel, _walk

__all__ = ["POLICY_WRITERS", "check_blurb_default", "check_policy_writer"]

# The writers §11.5.3 allows, by path.
POLICY_WRITERS = {
    "es/ops/policy.py": "the audited command path",
    "es/config/policy.py": "the seed",
    "ops/vm/lib/es_host/userstate.py": "es-restore (M4c.5b)",
}
_SCANNED = ("es/", "eval/", "ops/", "docker/", "config/")
_SUFFIXES = frozenset({".py", ".sql", ".sh", ".toml", ".yaml", ".yml"})
_WRITE = re.compile(
    r"\b(insert\s+into|update|delete\s+from|truncate(\s+table)?|copy|merge\s+into)\s+(only\s+)?"
    r"(\"?public\"?\.)?\"?policy_config\b",
    re.IGNORECASE,
)
# A composed statement: the table named as an identifier (schema-qualified or not) or a bare literal, so the verb is out
# of the regex's reach.
_IDENTIFIER = re.compile(
    r"Identifier\(\s*(['\"]public['\"]\s*,\s*)?['\"]policy_config['\"]|^\s*['\"]policy_config['\"]\s*[,)]", re.MULTILINE
)


def check_policy_writer(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for path in _walk(root):
        rel = _rel(root, path)
        if not rel.startswith(_SCANNED) or path.suffix not in _SUFFIXES or rel in POLICY_WRITERS:
            continue
        # The whole text, so a statement whose verb and table sit on different lines is found too.
        text = path.read_text(encoding="utf-8", errors="replace")
        starts = sorted({m.start() for pattern in (_WRITE, _IDENTIFIER) for m in pattern.finditer(text)})
        found += [
            Violation(
                rel,
                text.count("\n", 0, at) + 1,
                "policy-writer",
                "writes policy_config outside the audited path and seed",
            )
            for at in starts
        ]
    return found


def check_blurb_default(root: Path) -> list[Violation]:
    rel = "config/policy_defaults.toml"
    try:
        defaults = tomllib.loads((root / rel).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [Violation(rel, 0, "blurb-default", f"unreadable: {exc}")]
    if defaults.get("display_publisher_description") is not False:
        return [Violation(rel, 0, "blurb-default", "display_publisher_description must ship false (Q-22, Q-40)")]
    return []
