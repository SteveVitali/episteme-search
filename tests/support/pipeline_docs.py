"""Documents through the pipeline itself, for database tests (M0.8's merge tests; M1.1a's id tests): a list source
over authored observations, aged, then the queued embeds on FakeVoyage. Never hand-written rows."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from es import ids
from es.domain.observation import Observation
from es.sources.episteme.adapter import ChangeEntry, observation_of
from es.sources.port import WorkUnit
from tests.db.jobs import connect
from tests.fakes.episteme_feed import version_fields
from tests.fakes.extract import CRAWLED_AT, observation
from tests.fakes.voyage import FakeVoyage
from tests.support.pipeline import Aged, ListSource, age_delta, run_embeds, run_source
from tests.support.warcgen import page

__all__ = ["episteme_observation", "feed", "group_rows", "rows", "syndicated_copies"]

_UNITS = iter(range(1, 10_000))


async def feed(
    dsn: str, observations: list[Observation], fake: FakeVoyage, *, adapter_id: int = 1, embed: bool = True
) -> None:
    """``observations`` as one unit of ``adapter_id`` through P1 to P5, then (``embed``) every queued embed job."""
    async with await connect(dsn) as conn:
        delta = await age_delta(conn)
    n = next(_UNITS)
    if adapter_id == 1:
        unit = WorkUnit(1, "", f"list:{n:04d}", {"month": "2026/01", "last_path": f"list:{n:04d}"}, None)
    else:
        unit = WorkUnit(2, "corpus", f"episteme:corpus:{n}:{n}", {"change_seq": n}, None)
    await run_source(dsn, Aged(ListSource([observations], adapter_id), delta), unit)
    if embed:
        await run_embeds(dsn, fake)


async def rows(dsn: str, sql: str, params: Any = None) -> list[tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        return list(await (await conn.execute(sql, params)).fetchall())


def episteme_observation(url: str, key: str, *, version: int = 1, ai_input: str = "allow") -> Observation:
    doc = ids.derived_uuid7(1_796_083_200_000, f"episteme:{key}")
    body = page(key, url).body_text
    fields = version_fields(
        url, f"Episteme {key}", body, fetch_time=(CRAWLED_AT + timedelta(hours=version)).isoformat()
    )
    obs = observation_of(ChangeEntry(version, "document", doc, version), fields | {"rights": {"aiInput": ai_input}})
    assert isinstance(obs, Observation)
    return obs


def syndicated_copies() -> list[Observation]:
    """One story on two outlets, the same body: rung 1 links them into one group."""
    a = page("merge-story", "https://gazette.example/news/merge-story")
    b = page("merge-copy", "https://tribune.test/news/merge-copy")
    return [observation(a, offset=1), observation(b, offset=2, body_text=a.body_text)]


async def group_rows(dsn: str) -> tuple[UUID, UUID, list[tuple[Any, ...]]]:
    found = await rows(
        dsn,
        "SELECT document_id, url, is_group_canonical, syndication_group_id, adapter_id FROM documents "
        "WHERE syndication_group_id IS NOT NULL ORDER BY is_group_canonical DESC, url",
    )
    return found[0][0], found[1][0], found
