"""Ingest and suppressions end to end (spec Part 02 §2.8 "Automatic rows", Part 04 §4.2 "Tombstones", §4.5 check 5;
REQ-B2-18, REQ-B2-20, REQ-C1-14; M1.7b AC-1's "re-ingest is refused", AC-3's re-ingest of the same WARC record; closes
D-M0.8-1).

The real pipeline (P1 to P6, as ``es_worker``) over the CC-NEWS fixture server, authored observations and the fake
Episteme feed; suppressions are written by the one writer, by an operator (as ``es_api``) or by ingest itself (actor
``system:ingest``). Synthetic pages over the test registry's reserved names (I-6); the database clock is never moved.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID

from es import ids
from es.db.suppressions import SYSTEM_INGEST, Scope, Suppression, apply_suppression, lift_suppressions
from es.domain.observation import Observation
from es.domain.rights import Channel, RightsSignal, SuppressionBasis, SuppressionEffect
from es.ingest.signals import Kind
from es.ingest.write import TOMBSTONE_METRIC
from es.obs.metrics import METRICS
from es.sources.ccnews.adapter import unit_of
from es.sources.ccnews.client import CcNewsClient
from es.sources.episteme.adapter import EpistemeSource
from es.sources.port import WorkUnit
from es.worker.removal import purge_removed
from tests.db.jobs import connect
from tests.fakes.episteme_feed import FakeEpistemeFeed, version_fields
from tests.fakes.extract import CRAWLED_AT, observation
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import (
    Aged,
    ListSource,
    age_delta,
    as_worker,
    ccnews_source,
    job,
    load_fixture_registry,
    run,
    run_embeds,
    run_source,
)
from tests.support.search import as_api
from tests.support.warcgen import FIXTURES, PIPELINE_FILES, english_paragraphs, page

SCOPE = "01a22ee6-b000-7000-8000-00000000e5e5"  # the fake feed's source id, mapped to gazette.example (E-4)
HANDOFF = PIPELINE_FILES["handoff.warc.gz"]
_UNITS = iter(range(1, 10_000))


async def _rows(dsn: str, sql: str, params: Any = None) -> list[tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        return list(await (await conn.execute(sql, params)).fetchall())


async def _registry(dsn: str) -> timedelta:
    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        await conn.execute("UPDATE outlets SET episteme_source_id = %s WHERE domain = 'gazette.example'", [SCOPE])
        return await age_delta(conn)


async def _purge(dsn: str) -> None:
    async with job(as_worker(dsn), "purge_removed", f"purge_removed:{next(_UNITS)}") as ctx:
        await purge_removed(ctx)


async def _operator(dsn: str, request: Suppression) -> Any:
    async with await connect(as_api(dsn)) as conn:
        return await apply_suppression(conn, request)


SUPPRESSIONS = """
SELECT scope::text, effect::text, basis::text, actor, reason, scope_document_id, scope_hash, origin_path IS NOT NULL
  FROM suppressions ORDER BY effective_at, suppression_id
"""


# ---- AC-3: the same WARC record again ------------------------------------------------------------------------------


def test_re_ingesting_the_same_warc_record_after_the_purge_is_refused(
    db: Database, archive: FixtureServer, client: CcNewsClient
) -> None:
    """A document removed by an operator and purged: the file read again from its start reads the same record again,
    and admission's check 5 refuses it on the row's ``scope_hash`` (counted ``suppressed``); nothing is stored."""
    archive.put(HANDOFF, (FIXTURES / "warc" / "handoff.warc.gz").read_bytes())

    async def body() -> None:
        delta = await _registry(db.dsn)
        file_id, _ = await run_source(db.dsn, ccnews_source(client, delta=delta), unit_of(HANDOFF))
        await run_embeds(db.dsn, FakeVoyage())
        [(document_id, url_key, offset)] = await _rows(
            db.dsn, "SELECT document_id, url_key, origin_offset FROM documents"
        )
        applied = await _operator(db.dsn, Suppression(Scope.document(document_id), SuppressionEffect.REMOVE,
                                                      SuppressionBasis.DMCA_NOTICE, "test-operator"))  # fmt: skip
        assert applied.pointer
        await _purge(db.dsn)
        assert await _rows(db.dsn, "SELECT count(*) FROM documents") == [(0,)]
        async with await connect(db.dsn) as conn:  # reset as es-admin's retry resets a failed file
            await conn.execute("UPDATE ingest_files SET state = 'listed', state_reason = NULL, resume_offset = 0, "
                               "counters = '{}' WHERE file_id = %s", [file_id])  # fmt: skip
        _file, again = await run_source(db.dsn, ccnews_source(client, delta=delta), unit_of(HANDOFF))
        assert again.counts.as_json().get("suppressed") == 1
        assert again.counts.as_json().get("admitted", 0) == 0
        assert await _rows(db.dsn, "SELECT count(*) FROM documents") == [(0,)]
        [row] = await _rows(db.dsn, SUPPRESSIONS)
        assert row[6] == ids.url_key_hash(url_key) and row[7] is True  # the row remains, with its pointer
        assert offset is not None

    run(body())


# ---- D-M0.8-1: a page's own search=no on a capture of a stored document --------------------------------------------


def _capture(key: str, offset: int, *, search_no: bool = False, words: int = 140) -> Observation:
    signals = (RightsSignal(Kind.CONTENT_SIGNAL, "search=no", Channel.META, CRAWLED_AT),) if search_no else ()
    url = f"https://gazette.example/news/{key}"
    return observation(page(key, url, words=words), offset=offset, page_signals=signals)


async def _feed(dsn: str, observations: list[Observation]) -> Any:
    async with await connect(dsn) as conn:
        delta = await age_delta(conn)
    n = next(_UNITS)
    unit = WorkUnit(1, "", f"list:{n:04d}", {"month": "2026/01", "last_path": f"list:{n:04d}"}, None)
    _file, done = await run_source(dsn, Aged(ListSource([observations]), delta), unit)
    await run_embeds(dsn, FakeVoyage())
    return done


def test_a_capture_whose_page_now_says_search_no_removes_the_stored_document(db: Database) -> None:
    """§2.8 "Automatic rows": the stored document gets a ``remove``, basis ``signal_optout``, actor ``system:ingest``,
    in the batch's own transaction (it holds the rights lock exclusively for it); the purge deletes it; a later
    capture without the signal is refused while the row is active. A page never stored that says ``search=no`` is
    only refused (counted ``index_no``), with no row."""

    async def body() -> None:
        await _registry(db.dsn)
        await _feed(db.dsn, [_capture("optout-story", 1), _capture("other-story", 2)])
        stored = dict(await _rows(db.dsn, "SELECT url_key, document_id FROM documents WHERE status = 'live'"))
        target = stored["gazette.example/news/optout-story"]
        done = await _feed(db.dsn, [_capture("optout-story", 3, search_no=True),
                                    _capture("never-stored", 4, search_no=True)])  # fmt: skip
        assert done.counts.as_json().get("index_no") == 2
        assert await _rows(db.dsn, SUPPRESSIONS) == [
            ("document", "remove", "signal_optout", SYSTEM_INGEST, "Content-Signal search=no or index=no on a capture",
             target, ids.url_key_hash("gazette.example/news/optout-story"), True),
        ]  # fmt: skip  # a stored document's own row keeps its pointer (§2.7: only privacy and legal bases drop it)
        states = dict(await _rows(db.dsn, "SELECT url_key, status::text FROM documents"))
        assert states == {"gazette.example/news/optout-story": "removed", "gazette.example/news/other-story": "live"}
        await _purge(db.dsn)
        again = await _feed(db.dsn, [_capture("optout-story", 5)])
        assert again.counts.as_json().get("suppressed") == 1
        assert [r[0] for r in await _rows(db.dsn, "SELECT url_key FROM documents")] == [
            "gazette.example/news/other-story"
        ]

    run(body())


def test_a_capture_that_fails_an_earlier_check_still_carries_its_pages_opt_out_to_the_stored_document(
    db: Database,
) -> None:
    """REQ-B2-12 counts from the signal's observation: a re-capture of a stored document that is now a short stub
    (counted ``too_short``, check 3, before check 6) but says ``search=no`` still removes the stored document."""

    async def body() -> None:
        await _registry(db.dsn)
        await _feed(db.dsn, [_capture("stub-story", 1)])
        done = await _feed(db.dsn, [_capture("stub-story", 2, search_no=True, words=20)])
        assert done.counts.as_json().get("too_short") == 1
        assert [r[:4] for r in await _rows(db.dsn, SUPPRESSIONS)] == [
            ("document", "remove", "signal_optout", SYSTEM_INGEST)
        ]
        assert await _rows(db.dsn, "SELECT status::text FROM documents") == [("removed",)]
        again = await _feed(db.dsn, [_capture("stub-story", 3, search_no=True, words=20)])
        assert again.counts.as_json().get("too_short") == 1
        assert len(await _rows(db.dsn, SUPPRESSIONS)) == 1  # covered already: no second row

    run(body())


def test_a_capture_of_a_document_whose_outlet_opted_out_is_refused_after_the_load_removed_it(db: Database) -> None:
    """D-M0.8-1's outlet half: the registry load that gave the outlet ``search=no`` removed its stored documents with
    a host row (``tests/db/test_registry_optout.py``); a later capture is refused by that row, so no stored document
    is left under an outlet opt-out."""
    import dataclasses

    from es.registry import loader
    from es.registry.data import RegistryFile
    from tests.support.registry import fixture_registry

    async def body() -> None:
        await _registry(db.dsn)
        await _feed(db.dsn, [_capture("outlet-story", 1)])
        base = fixture_registry()
        signal = base.by_domain()["index-optout.example"].content_signal
        rows = tuple(dataclasses.replace(r, content_signal=signal) if r.domain == "gazette.example" else r
                     for r in base.rows)  # fmt: skip
        async with await connect(db.dsn) as conn:
            result = await loader.load_registry(conn, RegistryFile(2, b"\x02" * 32, rows), actor="test")
        assert result.documents_removed == 1
        done = await _feed(db.dsn, [_capture("outlet-story", 2), _capture("outlet-new", 3)])
        counts = done.counts.as_json()
        assert counts.get("suppressed") == 2 and counts.get("admitted", 0) == 0
        assert await _rows(db.dsn, "SELECT status::text FROM documents") == [("removed",)]

    run(body())


# ---- D-M0.8-1: source tombstones (§4.2) -----------------------------------------------------------------------------


def _story(slug: str, i: int) -> tuple[UUID, dict[str, Any]]:
    doc = ids.derived_uuid7(1_796_083_200_000 + i, f"episteme:{slug}")
    body = "\n\n".join(english_paragraphs(f"episteme-{slug}", 140))
    return doc, version_fields(f"https://gazette.example/news/{slug}", f"Gazette {slug}", body,
                               fetch_time="2026-01-31T12:00:00+00:00")  # fmt: skip


async def _episteme(dsn: str, feed: FakeEpistemeFeed, since: int) -> int:
    """Every unit of the feed after ``since`` through the pipeline; returns the last change_seq read."""
    async with await connect(dsn) as conn:
        delta = await age_delta(conn)
    source = EpistemeSource(feed, [SCOPE], page=10)
    last = since
    for unit in source.discover(SCOPE, {"change_seq": since}, 10).units:
        await run_source(dsn, Aged(source, delta), unit)
        last = int(unit.cursor_after["change_seq"])
    await run_embeds(dsn, FakeVoyage())
    return last


def test_a_source_tombstone_becomes_a_remove_with_the_sources_basis(db: Database) -> None:
    """A tombstone of a stored Episteme document: a ``document`` row, Episteme's basis, actor ``system:ingest``, no
    pointer (an Episteme document has no WARC record); of an unknown document with its ``urlKey``: a ``url_key`` row
    that refuses a later version; a reason that is not one of 0001's bases is recorded as ``policy``; a tombstone
    delivered again writes nothing."""
    feed = FakeEpistemeFeed()
    kept, kept_fields = _story("harbor-dock", 0)
    gone, gone_fields = _story("school-board", 1)
    never, never_fields = _story("bridge-vote", 2)
    feed.publish(SCOPE, kept, 1, kept_fields)
    feed.publish(SCOPE, gone, 1, gone_fields)

    async def body() -> None:
        await _registry(db.dsn)
        since = await _episteme(db.dsn, feed, 0)
        assert len(await _rows(db.dsn, "SELECT 1 FROM documents WHERE status = 'live'")) == 2
        before = METRICS.snapshot().get(TOMBSTONE_METRIC, 0)
        feed.publish(SCOPE, gone, 2, {"tombstone": "publisher_request"})
        feed.publish(SCOPE, never, 1, {"tombstone": "Takedown", "urlKey": "gazette.example/news/bridge-vote"})
        feed.publish(SCOPE, gone, 3, {"tombstone": "publisher_request"})  # delivered again, a later version
        since = await _episteme(db.dsn, feed, since)
        assert METRICS.snapshot().get(TOMBSTONE_METRIC, 0) - before == 2
        rows = await _rows(db.dsn, SUPPRESSIONS)
        assert rows == [
            ("document", "remove", "publisher_request", SYSTEM_INGEST, "source tombstone", gone,
             ids.url_key_hash("gazette.example/news/school-board"), False),
            ("url_key", "remove", "policy", SYSTEM_INGEST, "source tombstone", None,
             ids.url_key_hash("gazette.example/news/bridge-vote"), False),
        ]  # fmt: skip
        states = dict(await _rows(db.dsn, "SELECT document_id, status::text FROM documents"))
        assert states == {kept: "live", gone: "removed"}
        feed.publish(SCOPE, never, 2, never_fields)  # a version after the tombstone: refused
        await _episteme(db.dsn, feed, since)
        assert never not in dict(await _rows(db.dsn, "SELECT document_id, status::text FROM documents"))
        await _purge(db.dsn)
        assert [r[0] for r in await _rows(db.dsn, "SELECT document_id FROM documents")] == [kept]

    asyncio.run(body())


def test_a_tombstone_under_another_remove_still_writes_the_sources_row(db: Database) -> None:
    """A host row already covers the document when the tombstone arrives: the source's own row is written anyway, so
    lifting the host row does not bring the tombstoned document back."""
    feed = FakeEpistemeFeed()
    doc, fields = _story("harbor-dock", 0)
    feed.publish(SCOPE, doc, 1, fields)

    async def body() -> None:
        await _registry(db.dsn)
        since = await _episteme(db.dsn, feed, 0)
        host = await _operator(db.dsn, Suppression(Scope.host("gazette.example"), SuppressionEffect.REMOVE,
                                                   SuppressionBasis.POLICY, "test-operator"))  # fmt: skip
        assert host.documents == (doc,)
        feed.publish(SCOPE, doc, 2, {"tombstone": "dmca_notice"})
        await _episteme(db.dsn, feed, since)
        rows = await _rows(db.dsn, SUPPRESSIONS)
        assert [r[:4] for r in rows] == [
            ("host", "remove", "policy", "test-operator"),
            ("document", "remove", "dmca_notice", SYSTEM_INGEST),
        ]
        async with await connect(as_api(db.dsn)) as conn:
            lifted = await lift_suppressions(conn, [host.suppression_id], actor="test-operator")
        assert lifted.restored == ()
        assert await _rows(db.dsn, "SELECT status::text FROM documents") == [("removed",)]

    asyncio.run(body())
