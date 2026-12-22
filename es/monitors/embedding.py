"""A monitor's query embedding (spec Part 07 §7.1; Part 05 §5.3.4, §5.3.6 step 5, §5.11; REQ-C5-07; I-4, I-13).

**At create and query change** (``embed_monitor_query``): one call through the search pipeline's ``QueryEmbedder``
(``input_type=query``, its deadline, budget, opt-out gate and cache), in every mode (a ``lexical`` monitor uses it for
``score`` only). A fault, a closed budget or a space change leaves no vector: the leg is pending while θ is set. The
calls are returned for step 11 to meter. The dry run reads the vector made here and makes no call.

**``monitor_embed``** (§3.8.1, hourly in the embed slot): every monitor whose ``query_embedding`` is NULL while a
space is active is embedded again, oldest first, at most ``BATCH`` a run; the vector is written with its space only if
``q`` is unchanged, the column still empty and its space still the active one. ``watch_from``, ``updated_at`` and
the sweep cursor are not touched, so documents already swept are not read again. The calls are metered to the
monitor's account.

**Space switch** (§7.1 "Space migration", §5.3.6 step 5): before the switch the migration stages every monitor's
vector in the new space (``stage_space_vectors``); its one switching transaction calls ``switch_space`` with them,
which writes ``query_space_id`` and ``query_embedding`` together, or nulls both for a monitor with no staged vector
(it becomes pending). The staging calls are made in the new space while the old one is still active. The switching
transaction itself is not built yet (ADR-061, DEFERRALS D-M4a.1-4).

**A vector is stored only in the active space** (``IN_ACTIVE_SPACE``): EP-08, EP-11 and ``monitor_embed`` write
``query_space_id`` and ``query_embedding`` only while the vector's space is the active one when the statement runs, and
null both otherwise (the leg is pending and ``monitor_embed`` fills it), so a switch between the call and the write
cannot leave a vector of a superseded space.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from uuid import UUID

import psycopg

from es.clock import SYSTEM_CLOCK
from es.search.budget import BudgetConfig, SpendLedger
from es.search.query_embedding import Caller, QueryEmbedder, QueryEmbedding, QueryVector, prepare

if TYPE_CHECKING:
    from es.api.services import ApiServices
    from es.worker.worker import JobContext

__all__ = [
    "BATCH",
    "IN_ACTIVE_SPACE",
    "active_theta",
    "embed_monitor_query",
    "make_monitor_embed",
    "stage_space_vectors",
    "switch_space",
]

log = logging.getLogger("es.monitors")

type AsyncConn = psycopg.AsyncConnection[Any]

BATCH = 100  # monitors per monitor_embed run (assumed; O1)

_THETA = "SELECT monitor_theta FROM embedding_spaces WHERE status = 'active'"
IN_ACTIVE_SPACE = "%(space)s::smallint = (SELECT space_id FROM embedding_spaces WHERE status = 'active')"
"""True only while the bound ``space`` (a vector's) is the active space; NULL for no vector."""
_PENDING = """SELECT monitor_id, account_id, q FROM monitors
WHERE query_embedding IS NULL AND EXISTS (SELECT FROM embedding_spaces WHERE status = 'active')
ORDER BY created_at, monitor_id LIMIT %s"""
_FILL = f"""UPDATE monitors SET query_space_id = %(space)s, query_embedding = %(emb)s::halfvec
WHERE monitor_id = %(id)s AND q = %(q)s AND query_embedding IS NULL AND {IN_ACTIVE_SPACE}"""  # noqa: S608
_SWITCH = """UPDATE monitors m SET query_space_id = CASE WHEN s.emb IS NULL THEN NULL ELSE %(space)s::smallint END,
  query_embedding = s.emb::halfvec
FROM (SELECT x.monitor_id, u.emb FROM monitors x
        LEFT JOIN unnest(%(ids)s::uuid[], %(embs)s::text[]) AS u(monitor_id, emb) USING (monitor_id)) s
WHERE m.monitor_id = s.monitor_id"""


async def active_theta(conn: AsyncConn) -> float | None:
    """θ of the active space; None while the leg is off (no θ, or no active space)."""
    row = await (await conn.execute(_THETA)).fetchone()
    return None if row is None or row[0] is None else float(row[0])


async def embed_monitor_query(svc: ApiServices, q: str, caller: Caller) -> QueryEmbedding:
    """The one query-embedding call of a create or query change; never raises for a Voyage fault (it degrades).
    Raises ``RetrievalUnavailableError`` when the preparation fails on the database."""
    pipeline = svc.pipeline
    async with svc.connections.connection() as conn:
        prep = await prepare(conn, pipeline.budget, svc.clock, line_closed=pipeline.line_closed())
    return await pipeline.embedder.embed(q, prep, caller)


def make_monitor_embed(
    embedder: Callable[[], QueryEmbedder],
    ledger: SpendLedger,
    budget: Callable[[], BudgetConfig] = BudgetConfig.from_quotas,
) -> Callable[[JobContext], Any]:
    """The ``monitor_embed`` handler on the worker's encoder (built at the first run) and spend ledger."""
    made: list[QueryEmbedder] = []

    async def monitor_embed(ctx: JobContext) -> None:
        if not made:
            made.append(embedder())
        encoder = made[0]
        async with ctx.pool.connection() as conn:
            pending = await (await conn.execute(_PENDING, [BATCH])).fetchall()
            config = budget()
            for monitor_id, account_id, q in pending:
                prep = await prepare(conn, config, SYSTEM_CLOCK, line_closed=ledger.closed)
                found = await encoder.embed(q, prep, Caller(account_id=account_id))
                await ledger.record(ctx.pool.connection, found.calls)
                if found.vector is not None:
                    await conn.execute(_FILL, _fill(monitor_id, q, found.vector))

    return monitor_embed


def _fill(monitor_id: UUID, q: str, vector: QueryVector) -> dict[str, Any]:
    return {"id": monitor_id, "q": q, "space": vector.space_id, "emb": vector.literal()}


async def stage_space_vectors(conn: AsyncConn, encoder: QueryEmbedder, config: BudgetConfig) -> dict[UUID, QueryVector]:
    """Before the switch: every monitor's ``q`` embedded in the encoder's (new) space; a monitor whose call fails is
    left out, and the switch makes it pending."""
    staged: dict[UUID, QueryVector] = {}
    rows = await (await conn.execute("SELECT monitor_id, account_id, q FROM monitors ORDER BY monitor_id")).fetchall()
    for monitor_id, account_id, q in rows:
        prep = replace(await prepare(conn, config, SYSTEM_CLOCK), space_id=encoder.space_id)  # not yet active
        found = await encoder.embed(q, prep, Caller(account_id=account_id))
        if found.vector is not None:
            staged[monitor_id] = found.vector
    return staged


async def switch_space(conn: AsyncConn, space_id: int, staged: Mapping[UUID, QueryVector]) -> None:
    """In the switching transaction: every monitor gets its staged vector with ``space_id``, or both columns null."""
    if any(v.space_id != space_id for v in staged.values()):
        raise ValueError("a staged vector of another space")
    ids = list(staged)
    params = {"space": space_id, "ids": ids, "embs": [staged[i].literal() for i in ids]}
    await conn.execute(_SWITCH, params)
