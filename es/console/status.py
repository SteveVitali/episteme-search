"""The status line on every console page (spec Part 08 §8.8's channel table: "Status line: on every console page";
M4b.3 owns its content, ADR-069).

It says how far ingest is complete (``ingested_through``, Part 01 §1.6.2) and whether Ask and summaries are available
or paused by the budgets (Part 06 §6.10, the provider EP-15 reads). ``StatusLine.text`` reads both at most once a
minute per process; ``ApiMiddleware`` sets ``CURRENT`` before a page outside ``/v1`` runs, and ``base.html`` prints
it. A failed read says the status is unavailable; it never fails the page.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg

from es.clock import Clock
from es.llm.suspension import LlmSuspension

__all__ = ["CACHE_S", "CURRENT", "UNKNOWN", "StatusLine", "current"]

log = logging.getLogger("es.console.status")

CACHE_S: Final = 60.0
UNKNOWN: Final = "Status: unavailable."
CURRENT: ContextVar[str] = ContextVar("es_status_line", default=UNKNOWN)
_SQL: Final = "SELECT value FROM instance_state WHERE key = 'ingested_through'"

type Connect = Callable[[], AbstractAsyncContextManager[psycopg.AsyncConnection[Any]]]


def current() -> str:
    """The line for the page being rendered (a Jinja global)."""
    return CURRENT.get()


def _when(value: object) -> str:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return "unknown"
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return "not yet"


class StatusLine:
    def __init__(self, connect: Connect, clock: Clock, llm: LlmSuspension, ttl_s: float = CACHE_S) -> None:
        self._connect, self._clock, self._llm, self._ttl = connect, clock, llm, timedelta(seconds=ttl_s)
        self._text: str = UNKNOWN
        self._read_at: datetime | None = None
        self._lock = asyncio.Lock()

    async def text(self) -> str:
        if self._read_at is not None and self._clock.now() - self._read_at < self._ttl:
            return self._text
        async with self._lock:
            if self._read_at is None or self._clock.now() - self._read_at >= self._ttl:
                self._text = await self._read()
                self._read_at = self._clock.now()
        return self._text

    async def _read(self) -> str:
        try:
            async with self._connect() as conn:
                row = await (await conn.execute(_SQL)).fetchone()
            ask = (await self._llm.state("ask")).status
            summary = (await self._llm.state("summary")).status
        except Exception as exc:  # the line never fails a page (it runs for every path outside /v1)
            log.warning("status line: read failed (%s)", type(exc).__name__)
            return UNKNOWN
        through = _when(None if row is None else row[0])
        word = {"available": "available", "suspended": "paused"}
        return (f"Status: ingest complete through {through} · Ask {word.get(ask, ask)} · "
                f"Summaries {word.get(summary, summary)}.")  # fmt: skip
