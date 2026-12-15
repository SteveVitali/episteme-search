"""The ``pipeline_versions`` registration helper (spec Part 03 §3.2.1 "Versions"; ADR-005).

``pipeline_versions`` holds one row per ``(component, version)``; documents and dedup rows carry its ``smallint`` ids.
Code inserts a missing pair on start and never edits one: ``ensure_version`` inserts or finds, and nothing here updates
or deletes. ``rights_vid`` (component ``rights``) is its first user (M0.4); ``url_canon_vid``, ``extraction_vid`` and
``dedup_vid`` register through it too.
"""

from __future__ import annotations

from typing import Any

import psycopg

__all__ = ["ensure_version", "ensure_version_sync", "find_version"]

# Look the pair up first and insert only when it is missing: an INSERT … ON CONFLICT draws an identity value even when
# it conflicts, and ``version_id`` is a smallint, so an insert per call would exhaust it over many process starts. A
# concurrent insert of the same pair is absorbed by the unique key and the second SELECT reads whichever row won. The
# row is never updated (no ON CONFLICT DO UPDATE).
_INSERT = (
    "INSERT INTO pipeline_versions (component, version) VALUES (%(component)s, %(version)s) "
    "ON CONFLICT (component, version) DO NOTHING RETURNING version_id"
)
_SELECT = "SELECT version_id FROM pipeline_versions WHERE component = %(component)s AND version = %(version)s"


def _check(component: str, version: str) -> dict[str, str]:
    if not component or not version or component.strip() != component or version.strip() != version:
        raise ValueError(f"pipeline_versions needs a trimmed component and version: {component!r} {version!r}")
    return {"component": component, "version": version}


async def find_version(conn: psycopg.AsyncConnection[Any], component: str, version: str) -> int | None:
    """The id of ``(component, version)``, or None: for a reader, which writes nothing."""
    row = await (await conn.execute(_SELECT, _check(component, version))).fetchone()
    return None if row is None else int(row[0])


async def ensure_version(conn: psycopg.AsyncConnection[Any], component: str, version: str) -> int:
    """The id of ``(component, version)``, inserting the pair if it is missing."""
    params = _check(component, version)
    row = await (await conn.execute(_SELECT, params)).fetchone()
    if row is None:
        row = await (await conn.execute(_INSERT, params)).fetchone()
    if row is None:
        row = await (await conn.execute(_SELECT, params)).fetchone()
    if row is None:  # pragma: no cover - the unique key makes this unreachable
        raise RuntimeError(f"pipeline_versions row {component}/{version} vanished")
    return int(row[0])


def ensure_version_sync(conn: psycopg.Connection[Any], component: str, version: str) -> int:
    """``ensure_version`` for a synchronous connection (``es-admin`` commands, the startup registration)."""
    params = _check(component, version)
    row = conn.execute(_SELECT, params).fetchone()
    if row is None:
        row = conn.execute(_INSERT, params).fetchone()
    if row is None:
        row = conn.execute(_SELECT, params).fetchone()
    if row is None:  # pragma: no cover
        raise RuntimeError(f"pipeline_versions row {component}/{version} vanished")
    return int(row[0])
