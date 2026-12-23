"""``GET /healthz`` (Part 09 §9.9 "/healthz"; Part 03 §3.11.2 "Serving"; REQ-D1-26).

Outside ``/v1`` and the OpenAPI document, like the console's routes (M1.1a's convention: an application route that
no registry entry names), with ``Cache-Control: no-store``. One statement on the api's pool reads, in the database's
own clock:

- the gate, ``instance_state.serving_gate`` (``{"state": "open" | "closed", …}``, written by ``migrate``'s restore gate
  of §3.11.2; M4c.5b). No row yet means the gate has not run on this database: ``starting``;
- ``worker_heartbeat_age_s``: seconds since the worker's scheduler last fired (``schedules.last_run_at``; two kinds
  fire every minute, so a live worker keeps it under a minute; ``null`` before its first firing);
- ``ingest_lag_s``: seconds since ``instance_state.ingested_through`` (``null`` before the first file completes).

200 only with the gate open and Postgres answering; otherwise 503 ``service-unavailable`` whose ``detail`` names the
state: ``starting`` (the process has not finished its start, or the gate has not run), ``gate closed``, ``database
unreachable``. A stale worker or a late ingest does not change the status: the ops check reads the two numbers
(M4c.3b). ``release`` is ``ES_RELEASE``, the app image digest ``compose.prod.yaml`` passes (``null`` locally), which
``es-deploy`` compares with the digest it deployed (M4c.4b). ``client_ip`` echoes the caller's own address through the
one helper (``es.shell.client_ip``), so probe check 7 needs no secret. The body holds nothing else.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

import psycopg

__all__ = ["DB_TIMEOUT_S", "HEALTH_PATH", "HealthCheck", "Reading"]

log = logging.getLogger("es.ops.health")

HEALTH_PATH = "/healthz"
DB_TIMEOUT_S = 2.0  # the whole read, pool wait included: an answer well within the uptime check's 10 s
GATE_CACHE_S = 1.0  # §3.11.2 "Serving": every route reads the gate through this, at most once a second
GATE_STALE_S = 10.0  # a database that does not answer keeps the last answer this long, then counts as closed

_READ = """
SELECT (SELECT value FROM instance_state WHERE key = 'serving_gate'),
       floor(extract(epoch FROM now() - (SELECT max(last_run_at) FROM schedules)))::bigint,
       floor(extract(epoch FROM now() - (SELECT (value #>> '{}')::timestamptz FROM instance_state
                                          WHERE key = 'ingested_through')))::bigint
"""

type Connect = Callable[..., AbstractAsyncContextManager[Any]]


@dataclass(frozen=True)
class Reading:
    """What one check found: ``state`` is ``ok`` or the 503's detail."""

    state: str
    worker_heartbeat_age_s: int | None = None
    ingest_lag_s: int | None = None

    @property
    def ok(self) -> bool:
        return self.state == "ok"


class HealthCheck:
    """The check over the api's pool. ``ready`` turns true once the application's start has opened the pool."""

    def __init__(self, connect: Connect | None, release: str | None) -> None:
        self._connect = connect
        self.release = release
        self.ready = False
        self._gate: tuple[float, bool] = (float("-inf"), False)  # the last answer the database gave, and when
        self._gate_read = asyncio.Lock()

    async def gate_open(self) -> bool:
        """§3.11.2 "Serving": the api answers 503 on every route unless ``serving_gate`` is open.

        Every answer the database gives, ``/healthz``'s included, is kept for ``GATE_CACHE_S``; past that, one read
        refreshes it while the requests behind it wait for its answer (a slow database is read once, not once per
        request). A read the database does not answer keeps the last answer for up to ``GATE_STALE_S``, then counts as
        closed; a process that has had no answer is closed. (A restore stops the stack and ``es-restore`` writes the
        gate closed, so no restored database is served on a kept answer.)"""
        if (cached := self._kept(GATE_CACHE_S)) is not None:
            return cached
        async with self._gate_read:
            if (cached := self._kept(GATE_CACHE_S)) is not None:
                return cached
            state = (await self.read()).state
            if state == "database unreachable":
                return bool(self._kept(GATE_STALE_S))
            return state == "ok"

    def _kept(self, seconds: float) -> bool | None:
        at, value = self._gate
        return value if time.monotonic() - at < seconds else None

    async def read(self) -> Reading:
        if self._connect is None or not self.ready:
            return Reading("starting")
        try:
            async with asyncio.timeout(DB_TIMEOUT_S), self._connect(timeout=DB_TIMEOUT_S) as conn:
                row = await (await conn.execute(_READ)).fetchone()
        except (psycopg.Error, TimeoutError) as exc:  # a pool timeout is an OperationalError; a hung server, a timeout
            log.warning("healthz: database unreachable (%s)", type(exc).__name__)
            return Reading("database unreachable")
        gate, heartbeat, lag = row
        is_open = isinstance(gate, dict) and gate.get("state") == "open"
        self._gate = (time.monotonic(), is_open)  # the database answered: the gate's reading for every route
        if gate is None:
            return Reading("starting", heartbeat, lag)
        return Reading("ok" if is_open else "gate closed", heartbeat, lag)

    def body(self, reading: Reading, client_ip: str | None) -> dict[str, Any]:
        """The 200 body of §9.9's table, in its order."""
        return {
            "status": "ok", "release": self.release, "worker_heartbeat_age_s": reading.worker_heartbeat_age_s,
            "ingest_lag_s": reading.ingest_lag_s, "client_ip": client_ip,
        }  # fmt: skip
