"""The adapter contract suite of REQ-C1-20 (spec Part 03 §3.12, Part 04 §4.2; REQ-A3-29; M0 exit (3)), run on both
adapters: the CC-NEWS adapter over a synthetic WARC on the fixture server, and the Episteme adapter over the fake
change feed, which delivers at least once and in any order.

- equal observations give identical rows (two empty databases);
- redelivery changes nothing;
- the cursor commits with its unit;
- a source sequence already applied is dropped.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from es import ids
from es.sources.ccnews.adapter import unit_of
from es.sources.ccnews.client import CcNewsClient
from es.sources.episteme.adapter import EpistemeSource
from es.sources.port import DocumentSource, Item, WorkUnit
from tests.db.jobs import connect
from tests.fakes.episteme_feed import FakeEpistemeFeed, version_fields
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import (
    Aged,
    KilledError,
    age_delta,
    ccnews_source,
    load_fixture_registry,
    run,
    run_embeds,
    run_source,
)
from tests.support.warcgen import FIXTURES, PIPELINE_FILES, english_paragraphs

SCOPE = "01a22ee6-b000-7000-8000-00000000e5e5"  # the fake feed's source id, mapped to gazette.example (E-4)
_ROWS = """
SELECT document_id, url_key, adapter_id, status::text, content_class::text, ai_input::text, body_sha256, simhash64,
       origin_offset, origin_version, crawled_at, first_seen_at, syndication_group_id, word_count, title
  FROM documents ORDER BY url_key
"""


def _feed() -> FakeEpistemeFeed:
    feed = FakeEpistemeFeed(redeliver=True, shuffle=True)
    for i, slug in enumerate(("harbor-dock", "school-board", "bridge-vote")):
        doc = ids.derived_uuid7(1_796_083_200_000 + i, f"episteme:{slug}")
        body = "\n\n".join(english_paragraphs(f"episteme-{slug}", 140))
        fields = version_fields(
            f"https://gazette.example/news/{slug}", f"Gazette {slug}", body, fetch_time="2026-01-31T12:00:00+00:00"
        )
        feed.publish(SCOPE, doc, 1, fields)
        if i == 0:  # a second, newer version of the first document
            feed.publish(SCOPE, doc, 2, fields | {"fetchTime": "2026-01-31T18:00:00+00:00", "dek": "Updated."})
    return feed


@dataclass
class Adapter:
    """One adapter under the suite: its source in a database (aged), and its units."""

    make: Callable[[timedelta], DocumentSource]
    units: Callable[[DocumentSource], list[WorkUnit]]


@pytest.fixture(params=["ccnews", "episteme"])
def adapter(request: pytest.FixtureRequest, archive: FixtureServer, client: CcNewsClient) -> Adapter:
    if request.param == "ccnews":
        path = PIPELINE_FILES["pipeline.warc.gz"]
        archive.put(path, (FIXTURES / "warc" / "pipeline.warc.gz").read_bytes())
        return Adapter(lambda delta: ccnews_source(client, delta=delta), lambda _source: [unit_of(path)])
    feed = _feed()

    def units(source: DocumentSource) -> list[WorkUnit]:
        return source.discover(SCOPE, None, 10).units

    return Adapter(lambda delta: Aged(EpistemeSource(feed, [SCOPE], page=2), delta), units)


async def _prepare(dsn: str) -> timedelta:
    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        await conn.execute("UPDATE outlets SET episteme_source_id = %s WHERE domain = 'gazette.example'", [SCOPE])
        return await age_delta(conn)


async def _rows(dsn: str, sql: str = _ROWS) -> list[tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        return list(await (await conn.execute(sql)).fetchall())


async def _ingest(dsn: str, adapter: Adapter, source: DocumentSource | None = None) -> DocumentSource:
    delta = await _prepare(dsn)
    source = source or adapter.make(delta)
    for unit in adapter.units(source):
        await run_source(dsn, source, unit)
    await run_embeds(dsn, FakeVoyage())  # P6: every admitted document embedded and published
    return source


def test_equal_observations_give_identical_rows(adapter: Adapter, db: Database, db2: Database) -> None:
    async def body() -> None:
        await _ingest(db.dsn, adapter)
        await _ingest(db2.dsn, adapter)
        rows = await _rows(db.dsn)
        assert rows and rows == await _rows(db2.dsn) and {r[3] for r in rows} == {"live"}

    run(body())


def test_redelivery_changes_nothing(adapter: Adapter, db: Database) -> None:
    async def body() -> None:
        source = await _ingest(db.dsn, adapter)
        before = await _rows(db.dsn)
        async with await connect(db.dsn) as conn:  # every unit delivered again from its start
            await conn.execute("UPDATE ingest_files SET state = 'listed', resume_offset = 0")
        for unit in adapter.units(source):
            await run_source(db.dsn, source, unit)
        assert await _rows(db.dsn) == before

    run(body())


def test_the_cursor_commits_with_its_unit(adapter: Adapter, db: Database) -> None:
    async def body() -> None:
        delta = await _prepare(db.dsn)
        killed = adapter.make(delta)
        units = adapter.units(killed)
        with pytest.raises(KilledError):  # killed before its first batch commits: no rows, no cursor
            await run_source(db.dsn, Aged(killed, timedelta(0), fail_after=0), units[0])
        assert await _rows(db.dsn, "SELECT * FROM source_cursors") == []
        assert await _rows(db.dsn) == []
        for unit in units:
            await run_source(db.dsn, adapter.make(delta), unit)
            cursor = await _rows(db.dsn, "SELECT adapter_id, scope, cursor FROM source_cursors")
            assert cursor == [(unit.adapter_id, unit.scope, unit.cursor_after)]

    run(body())


@dataclass
class _Replaying:
    """A source that ignores the resume token and delivers the whole unit again (at least once)."""

    source: DocumentSource

    @property
    def adapter_id(self) -> int:
        return self.source.adapter_id

    def scopes(self) -> list[str]:
        return self.source.scopes()

    def discover(self, scope: str, cursor: dict[str, Any] | None, limit: int) -> Any:
        return self.source.discover(scope, cursor, limit)

    def read(self, unit: WorkUnit) -> Iterator[Item]:
        return self.source.read(replace(unit, resume_token=None))


def test_a_source_sequence_already_applied_is_dropped(adapter: Adapter, db: Database) -> None:
    async def body() -> None:
        source = await _ingest(db.dsn, adapter)
        before = await _rows(db.dsn)
        counters = await _rows(db.dsn, "SELECT path, counters FROM ingest_files ORDER BY path")
        async with await connect(db.dsn) as conn:  # the unit not finished, its committed resume point kept
            await conn.execute("UPDATE ingest_files SET state = 'processing'")
        dropped = 0
        for unit in adapter.units(source):
            _file, unit_run = await run_source(db.dsn, _Replaying(source), unit)
            dropped += unit_run.dropped
        assert dropped >= len(before) > 0
        assert await _rows(db.dsn) == before
        after = await _rows(db.dsn, "SELECT path, counters FROM ingest_files ORDER BY path")
        assert after == counters  # a batch delivered again whole is neither applied nor counted again

    run(body())


def test_the_episteme_feed_really_redelivers_and_reorders() -> None:
    feed = _feed()
    page = feed.read_scope(SCOPE, 0, 10)
    seqs = [e.change_seq for e in page]
    assert len(seqs) > len(set(seqs)) and seqs != sorted(seqs)
    assert isinstance(page[0].document_id, UUID)
    assert datetime.fromisoformat(feed.versions[(page[0].document_id, page[0].version)]["fetchTime"]).tzinfo == UTC
