"""``/coverage`` (spec Part 08 §8.9 items 1 to 5; Part 04 §4.1; Part 02 §2.14 "Credits"; REQ-C6-25; M4b.3).

The page reads the in-scope outlets through EP-07's query (``es.api.routes.sources.LIST_SQL``, unfiltered, every page
at once), so its counts are EP-07's ``document_count`` and ``newest_published_at`` from ``outlet_window_stats``; the
outlets with live documents are listed, with the totals above the table. Item 3's counts (registry rows, in scope,
``ccbot_disallowed`` rows and how many of them are in scope) and the date the registry was read
(``robots_checked_at``) are rendered from the registry rows, never typed. The window named is ``search_window()``'s
length in days (the policy key, through its one reader);
``ingested_through`` is Part 01 §1.6.2's. The rendered page is kept 10 minutes per process (and sent with
``max-age=600``), so the page costs at most one read of the registry per process every 10 minutes.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg
from psycopg.rows import dict_row
from starlette.requests import Request
from starlette.responses import Response

from es.api.routes.sources import LIST_SQL
from es.console.pages import error_page, page

__all__ = ["CACHE_S", "Coverage", "coverage", "read_coverage"]

log = logging.getLogger("es.console.coverage")

CACHE_S: Final = 600.0
_ALL: Final = 1_000_000  # one page holds every in-scope outlet (426 in the frozen registry)
_REGISTRY = """
SELECT count(*) AS rows, count(*) FILTER (WHERE in_scope) AS in_scope,
       count(*) FILTER (WHERE ccbot_disallowed = 'yes') AS blocked,
       count(*) FILTER (WHERE ccbot_disallowed = 'yes' AND in_scope) AS blocked_in_scope,
       max(robots_checked_at) FILTER (WHERE ccbot_disallowed = 'yes') AS read_at,
       (SELECT (extract(epoch FROM (SELECT search_window())) / 86400)::int) AS days,
       (SELECT value #>> '{}' FROM instance_state WHERE key = 'ingested_through') AS ingested_through
  FROM outlets WHERE registry_version = (SELECT max(registry_version) FROM outlet_registry_versions)
"""
_BLOCKED = """
SELECT name, domain, in_scope FROM outlets
 WHERE ccbot_disallowed = 'yes' AND registry_version = (SELECT max(registry_version) FROM outlet_registry_versions)
 ORDER BY lower(name) COLLATE "C", domain
"""


def _minute(value: datetime | None) -> str:
    return "not yet" if value is None else value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


@dataclass(frozen=True)
class Coverage:
    days: int | None  # the window, read through search_window() (REQ-F2-16)
    ingested_through: str
    outlets: list[dict[str, Any]]  # in scope, with live documents, in EP-07's order
    total_outlets: int
    total_documents: int
    registry: dict[str, Any]
    blocked: list[dict[str, Any]]


async def read_coverage(conn: psycopg.AsyncConnection[Any]) -> Coverage:
    params = {"q": None, "domain": None, "after_name": None, "after_id": None, "limit": _ALL}
    async with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        rows = await (await cur.execute(LIST_SQL, params)).fetchall()
        registry = await (await cur.execute(_REGISTRY)).fetchone() or {}
        blocked = await (await cur.execute(_BLOCKED)).fetchall()
    live = [{"name": r["name"], "domain": r["domain"], "scope": r["scope"], "documents": int(r["document_count"]),
             "newest": _minute(r["newest_published_at"]), "ai": not r["denies"]}
            for r in rows if r["document_count"] > 0]  # fmt: skip
    through = registry.get("ingested_through")
    return Coverage(
        days=registry.get("days"),
        ingested_through=_minute(datetime.fromisoformat(through)) if through else "not yet",
        outlets=live, total_outlets=len(live), total_documents=sum(o["documents"] for o in live),
        registry={**registry, "read_at": None if registry.get("read_at") is None else
                  registry["read_at"].astimezone(UTC).date().isoformat()},
        blocked=[dict(b) for b in blocked],
    )  # fmt: skip


class _Cache:
    def __init__(self) -> None:
        self.value: Coverage | None = None
        self.read_at: datetime | None = None
        self.lock = asyncio.Lock()


async def coverage(request: Request) -> Response:
    state = request.app.state
    console = getattr(state.es, "console", None)  # the console's connection: the API's pool, as es_api
    if console is None:
        return error_page(503, "Coverage is unavailable", "This page cannot be served right now; try again later.")
    cache: _Cache = getattr(state, "es_coverage", None) or _Cache()
    state.es_coverage = cache
    clock, ttl = state.es.clock, timedelta(seconds=CACHE_S)

    def stale() -> bool:
        return cache.value is None or cache.read_at is None or clock.now() - cache.read_at >= ttl

    if stale():
        async with cache.lock:
            if stale():
                try:
                    async with console.connection() as conn:
                        cache.value = await read_coverage(conn)
                except psycopg.Error as exc:  # the last page stands (or none); the next read waits out the period
                    log.warning("coverage: read failed (%s)", type(exc).__name__)
                cache.read_at = clock.now()
    if cache.value is None:
        return error_page(503, "Coverage is unavailable", "The corpus could not be read; try again later.")
    return page("coverage.html", title="Coverage", c=cache.value, headers={"Cache-Control": "public, max-age=600"})
