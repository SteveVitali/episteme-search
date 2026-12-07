"""The start check on the window (spec Part 03 §3.5.3; REQ-F2-17): ``migrate`` and the API refuse to start while
``search_window()`` is NULL, that is while ``policy_config`` has no ``window_days``.

``search_window()`` is the key's only reader (REQ-F2-16); this module only asks whether it returns a value. With the key
missing, reads show nothing and retention deletes nothing (0001's views and ``es.worker.retention``); refusing the start
makes the state loud instead of an empty service. ``migrate`` checks after its seed step, so a fresh database (seeded
90) starts and a database whose seed cannot supply the key does not (``es.ops.migrate_and_gate``); the API checks
before uvicorn forks and again when its pool opens (``es.api.__main__``, ``es.api.app.production_app``).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg

__all__ = ["WINDOW_SQL", "WindowUnsetError", "require_window", "require_window_sync"]

WINDOW_SQL = "SELECT search_window()"
_MESSAGE = (
    "search_window() is null: policy_config has no window_days; reads would show nothing and retention would delete "
    "nothing (Part 03 §3.5.3). Run migrate, which seeds it, or restore the operator's policy"
)


class WindowUnsetError(RuntimeError):
    """``search_window()`` returned NULL: the start is refused."""

    def __init__(self) -> None:
        super().__init__(_MESSAGE)


def _checked(row: tuple[Any, ...] | None) -> timedelta:
    if row is None or row[0] is None:
        raise WindowUnsetError
    window: timedelta = row[0]
    return window


def require_window_sync(conn: psycopg.Connection[Any]) -> timedelta:
    """The window, or ``WindowUnsetError`` when the key is missing."""
    return _checked(conn.execute(WINDOW_SQL).fetchone())


async def require_window(conn: psycopg.AsyncConnection[Any]) -> timedelta:
    """The window, or ``WindowUnsetError`` when the key is missing."""
    return _checked(await (await conn.execute(WINDOW_SQL)).fetchone())
