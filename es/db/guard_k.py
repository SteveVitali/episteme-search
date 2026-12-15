"""The verbatim guard's k in force (spec Part 02 §2.2, §2.3; REQ-B2-04, REQ-B2-05): ``verbatim_guard_k`` of
``policy_config``, read by the Ask gate, the summary gate, the summary cache's versions and the start of the ``api``.

An absent or malformed k reads as the seed, because no change of it is valid without a ruling (§2.3).
"""

from __future__ import annotations

from typing import Any

import psycopg

from es.guard import K

__all__ = ["guard_k", "guard_k_sync"]

_SQL = "SELECT value FROM policy_config WHERE key = 'verbatim_guard_k'"


def _in_force(row: tuple[Any, ...] | None) -> int:
    k = row[0] if row is not None else K
    return k if isinstance(k, int) and not isinstance(k, bool) and k >= 1 else K


async def guard_k(conn: psycopg.AsyncConnection[Any]) -> int:
    return _in_force(await (await conn.execute(_SQL)).fetchone())


def guard_k_sync(conn: psycopg.Connection[Any]) -> int:
    return _in_force(conn.execute(_SQL).fetchone())
