"""The sweep's fixtures (M4a.2): synthetic documents published on the real ingest clock, chosen vectors, monitors
planted with any query, and one ``monitors_eval`` job run as the worker runs it.

Documents follow §3.5.1: inserted unlisted with their search rows (``tests.db.search_rows.store``), then published in
one transaction that takes clock values (``UPDATE ingest_clock SET seq = seq + n``, §3.4), so the sweep's window and
the clock agree. Vectors are set directly: ``unit(cos)`` is a 1,024-dimension vector whose cosine with ``unit(1.0)``
is ``cos``, for the θ boundary cases. Synthetic text only (I-6).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg

from es.config.quotas import Quotas
from es.ids import derived_uuid7
from es.monitors.sweep import make_monitors_eval
from tests.db.search_rows import Doc, outlet, store
from tests.support.database import Database
from tests.support.monitors import insert_monitor
from tests.support.pipeline import as_worker, job, run

__all__ = [
    "Doc",
    "bump",
    "eval_through",
    "matches",
    "plant_monitor",
    "publish_now",
    "set_theta",
    "set_vector",
    "source",
    "sweep",
    "unit",
]

type Conn = psycopg.Connection[Any]

_KEYS = itertools.count(1)
_SWEEPS = itertools.count(1)


def source(conn: Conn, name: str = "") -> UUID:
    return outlet(conn, f"{name or 'wire'}-{next(_KEYS)}.example")


def unit(cos: float) -> str:
    """A ``halfvec`` literal with cosine ``cos`` to ``unit(1.0)``: (cos, sin, 0, …)."""
    rest = ",".join(["0"] * 1022)
    return f"[{cos:.6f},{math.sqrt(max(0.0, 1 - cos * cos)):.6f},{rest}]"


def set_vector(conn: Conn, document_id: UUID, literal: str) -> None:
    conn.execute(
        "INSERT INTO doc_embeddings (document_id, space_id, emb, input_tokens, source_sha256, source_simhash64) "
        "VALUES (%s, 1, %s::halfvec(1024), 10, '\\x00', 0) ON CONFLICT (document_id) DO UPDATE SET emb = excluded.emb",
        [document_id, literal],
    )


def publish_now(conn: Conn, outlet_id: UUID, docs: Sequence[Doc], vectors: Sequence[str | None] = ()) -> list[UUID]:
    """Store ``docs`` unlisted, set their vectors (``vectors[i]``, None for none), then publish them in one transaction
    on the ingest clock: ``ingest_seq`` in insertion order."""
    ids = store(conn, outlet_id, docs, live=False)
    for document_id, literal in zip(ids, vectors, strict=False):
        if literal is not None:
            set_vector(conn, document_id, literal)
    with conn.transaction():
        row = conn.execute("UPDATE ingest_clock SET seq = seq + %s RETURNING seq", [len(ids)]).fetchone()
        assert row is not None
        top = int(row[0])
        conn.execute(
            "UPDATE documents d SET status = 'live', indexed_at = now(), ingest_seq = v.seq "
            "FROM unnest(%s::uuid[], %s::bigint[]) AS v (id, seq) WHERE d.document_id = v.id",
            [ids, list(range(top - len(ids) + 1, top + 1))],
        )
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [ids])
    return ids


def bump(conn: Conn, document_id: UUID) -> int:
    """A late vector's publication (§3.5.1 "the vector arrives late"): a new ``ingest_seq`` on the clock."""
    with conn.transaction():
        row = conn.execute("UPDATE ingest_clock SET seq = seq + 1 RETURNING seq").fetchone()
        assert row is not None
        conn.execute("UPDATE documents SET ingest_seq = %s WHERE document_id = %s", [row[0], document_id])
    return int(row[0])


_MONITORS = itertools.count(1)


def plant_monitor(conn: Conn, account: UUID, q: str, **values: Any) -> UUID:
    """A poll monitor of ``account`` on ``q`` (``watch_from`` the clock now); ``values`` sets ``retrieval``,
    ``status``, ``status_reason`` or any other column (``query_embedding`` as a literal, with ``query_space_id`` 1)."""
    monitor = derived_uuid7(1_765_000_000_000 + next(_MONITORS), f"mon:sweep:{q}")
    insert_monitor(conn, monitor, account, channel="poll", q=q, retrieval=values.pop("retrieval", "hybrid"),
                   status=values.pop("status", "active"), reason=values.pop("status_reason", None))  # fmt: skip
    if "query_embedding" in values:
        values["query_space_id"] = None if values["query_embedding"] is None else 1
    if values:  # one statement: the space and the vector are both set or both null (0001's CHECK)
        cast = {"query_embedding": "::halfvec(1024)", "sources": "::uuid[]", "exclude_sources": "::uuid[]"}
        sets = ", ".join(f"{column} = %s{cast.get(column, '')}" for column in values)
        conn.execute(f"UPDATE monitors SET {sets} WHERE monitor_id = %s", [*values.values(), monitor])  # noqa: S608
    return monitor


def set_theta(conn: Conn, theta: float | None) -> None:
    conn.execute("UPDATE embedding_spaces SET monitor_theta = %s WHERE status = 'active'", [theta])


def sweep(db: Database, quotas: Quotas | None = None) -> None:
    """One ``monitors_eval`` job, claimed and run as the worker (``es_worker``) runs it."""

    async def body() -> None:
        async with job(as_worker(db.dsn), "monitors_eval", f"monitors_eval:test-{next(_SWEEPS)}") as ctx:
            await make_monitors_eval(quotas=quotas)(ctx)

    run(body())


def matches(conn: Conn, monitor: UUID) -> list[tuple[Any, ...]]:
    """(document, match_seq, score, basis) of a monitor, in match order."""
    return list(conn.execute(
        "SELECT document_id, match_seq, score, match_basis::text FROM monitor_matches WHERE monitor_id = %s "
        "ORDER BY match_seq", [monitor],
    ).fetchall())  # fmt: skip


def eval_through(conn: Conn) -> int:
    row = conn.execute("SELECT (value #>> '{}')::bigint FROM instance_state WHERE key = 'monitor_eval_through'")
    return int(row.fetchone()[0])  # type: ignore[index]


def ago(hours: float) -> timedelta:
    return timedelta(hours=hours)
