"""Put-back: a lift after the purge re-reads one WARC record and mints the same id (spec Part 02 §2.8 "Lift and
put-back", Part 03 §3.3, §3.6.3, §3.8.1, Part 04 §4.11; REQ-C3-24, REQ-F2-08; M1.7b AC-4).

The record is the handoff fixture's one listed English page, served by the loopback archive and read by ``Range``
(S2), extracted in process (S4) and written by the batch (P1 to P6) as a single-record unit, as ``es_worker``. The
reader ages the observation as the pipeline tests' sources do (the fixtures' capture times are fixed; the database
clock is never moved). Synthetic pages (I-6).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest

from es import ids
from es.db.suppressions import (
    REINGEST_KIND,
    Location,
    Scope,
    Suppression,
    apply_suppression,
    lift_suppressions,
    putback_location,
)
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ingest.run import RecordReader, make_reingest_handler
from es.sources.ccnews.adapter import single_record_reader, unit_of
from es.sources.ccnews.client import CcNewsClient
from es.worker.kinds import REGISTRY
from es.worker.removal import purge_removed
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import (
    age_delta,
    aged,
    as_worker,
    ccnews_source,
    in_process_extract,
    job,
    load_fixture_registry,
    run,
    run_embeds,
    run_source,
    test_pipeline,
)
from tests.support.search import as_api
from tests.support.warcgen import FIXTURES, PIPELINE_FILES

HANDOFF = PIPELINE_FILES["handoff.warc.gz"]
DOC = """
SELECT d.document_id, d.url_key, d.status::text, f.path, d.origin_offset, d.origin_length, d.origin_record_id,
       d.body_sha256, d.crawled_at, d.first_seen_at, d.title
  FROM documents d JOIN ingest_files f ON f.file_id = d.origin_file_id
"""
_RUNS = iter(range(1, 10_000))


async def _rows(dsn: str, sql: str, params: Any = None) -> list[tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        return list(await (await conn.execute(sql, params)).fetchall())


def _reader(client: CcNewsClient, delta: timedelta) -> Callable[[Any], Awaitable[RecordReader]]:
    """The adapter's single-record reader over the fixture server, its observation aged like the source's."""
    inner = single_record_reader(client, in_process_extract)

    def read(path: str, offset: int, length: int) -> Any:
        got = inner(path, offset, length)
        if got is None:
            return None
        observation, checkpoint = got
        return aged(observation, delta), checkpoint

    async def factory(_conn: Any) -> RecordReader:
        return read

    return factory


async def _stored(dsn: str, client: CcNewsClient) -> tuple[timedelta, tuple[Any, ...]]:
    async with await connect(dsn) as conn:
        await load_fixture_registry(conn)
        delta = await age_delta(conn)
    await run_source(dsn, ccnews_source(client, delta=delta), unit_of(HANDOFF))
    await run_embeds(dsn, FakeVoyage())
    [doc] = await _rows(dsn, DOC)
    return delta, doc


async def _operator(dsn: str, request: Suppression) -> Any:
    async with await connect(as_api(dsn)) as conn:
        return await apply_suppression(conn, request)


async def _lift(dsn: str, suppression_id: UUID) -> Any:
    async with await connect(as_api(dsn)) as conn:
        return await lift_suppressions(conn, [suppression_id], actor="test-operator", reason="counter-notice")


async def _purge(dsn: str) -> None:
    async with job(as_worker(dsn), "purge_removed", f"purge_removed:{next(_RUNS)}") as ctx:
        await purge_removed(ctx)


async def _reingest(dsn: str, client: CcNewsClient, delta: timedelta, suppression_id: UUID) -> None:
    """The queued ``reingest_record`` job (natural key the suppression id), claimed and run as ``es_worker``."""
    handler = make_reingest_handler(_reader(client, delta), test_pipeline)
    async with job(as_worker(dsn), REINGEST_KIND, str(suppression_id)) as ctx:
        assert ctx.job.payload == {"suppression_id": str(suppression_id)}
        await handler(ctx)
    await run_embeds(dsn, FakeVoyage())


@pytest.fixture
def served(archive: FixtureServer) -> None:
    archive.put(HANDOFF, (FIXTURES / "warc" / "handoff.warc.gz").read_bytes())


@pytest.mark.parametrize("scope", ["document", "url_key"])
def test_a_lift_after_the_purge_puts_the_same_record_back_under_the_same_id(
    db: Database, client: CcNewsClient, served: None, scope: str
) -> None:
    """REQ-C3-24: remove, purge, lift; ``reingest_record`` reads the record at the row's pointer and stores it again
    with the same ``document_id``, the same pointer and the same body hash, live once embedded. The job's natural key
    is the suppression id, so a second lift's enqueue (or a redelivery) is one job."""

    async def body() -> tuple[tuple[Any, ...], tuple[Any, ...]]:
        delta, before = await _stored(db.dsn, client)
        document_id, url_key = before[0], before[1]
        target = Scope.document(document_id) if scope == "document" else Scope.url(url_key)
        applied = await _operator(db.dsn, Suppression(target, SuppressionEffect.REMOVE, SuppressionBasis.DMCA_NOTICE,
                                                      "test-operator"))  # fmt: skip
        assert applied.pointer
        await _purge(db.dsn)
        assert await _rows(db.dsn, "SELECT count(*) FROM documents") == [(0,)]
        async with await connect(db.dsn) as conn:
            location = await putback_location(conn, ids.url_key_hash(url_key))
        assert location == Location(before[3], before[4], before[5], False, document_id)  # the row names the id
        lifted = await _lift(db.dsn, applied.suppression_id)
        assert (lifted.restored, lifted.putback) == ((), (applied.suppression_id,))
        jobs = await _rows(db.dsn, "SELECT natural_key, state::text FROM jobs WHERE kind = %s", [REINGEST_KIND])
        assert jobs == [(str(applied.suppression_id), "queued")]
        await _reingest(db.dsn, client, delta, applied.suppression_id)
        [after] = await _rows(db.dsn, DOC)
        return before, after

    before, after = run(body())
    assert after[2] == "live"
    assert after[0] == before[0]  # the same id (§3.3)
    assert after[1:2] + after[3:9] == before[1:2] + before[3:9]  # key, pointer, record id, body hash, capture time
    assert after[10] == before[10]


def test_the_single_record_unit_leaves_the_files_counters_and_cursor_alone(
    db: Database, client: CcNewsClient, served: None
) -> None:
    async def body() -> None:
        delta, before = await _stored(db.dsn, client)
        file_before = await _rows(db.dsn, "SELECT counters, resume_offset, state::text FROM ingest_files")
        cursors = await _rows(db.dsn, "SELECT * FROM source_cursors")
        applied = await _operator(db.dsn, Suppression(Scope.document(before[0]), SuppressionEffect.REMOVE,
                                                      SuppressionBasis.PUBLISHER_REQUEST, "test-operator"))  # fmt: skip
        await _purge(db.dsn)
        await _lift(db.dsn, applied.suppression_id)
        await _reingest(db.dsn, client, delta, applied.suppression_id)
        assert await _rows(db.dsn, "SELECT counters, resume_offset, state::text FROM ingest_files") == file_before
        assert await _rows(db.dsn, "SELECT * FROM source_cursors") == cursors

    run(body())


def test_location_table_of_section_4_11(db: Database, client: CcNewsClient, served: None) -> None:
    """A stored document reads its own pointer; a removed and purged one the newest row that kept one; none after a
    privacy request (its pointer erased, Q-73) or for a key never stored."""

    async def body() -> None:
        _delta, doc = await _stored(db.dsn, client)
        key_hash = ids.url_key_hash(doc[1])
        async with await connect(db.dsn) as conn:
            assert await putback_location(conn, key_hash) == Location(doc[3], doc[4], doc[5], True, doc[0])
            assert await putback_location(conn, ids.url_key_hash("gazette.example/never")) is None
        await _operator(db.dsn, Suppression(Scope.document(doc[0]), SuppressionEffect.REMOVE,
                                            SuppressionBasis.DMCA_NOTICE, "test-operator"))  # fmt: skip
        await _purge(db.dsn)
        async with await connect(db.dsn) as conn:
            assert await putback_location(conn, key_hash) == Location(doc[3], doc[4], doc[5], False, doc[0])
        await _operator(db.dsn, Suppression(Scope.url(doc[1]), SuppressionEffect.REMOVE,
                                            SuppressionBasis.PRIVACY_REQUEST, "test-operator"))  # fmt: skip
        async with await connect(db.dsn) as conn:
            assert await putback_location(conn, key_hash) is None

    run(body())


@pytest.mark.parametrize("scope", ["document", "url_key"])
def test_put_back_keeps_the_stored_id_when_the_record_read_again_would_derive_another(
    db: Database, client: CcNewsClient, served: None, scope: str
) -> None:
    """The id is the one the row names, not one derived from the record read again: a later capture can move the
    pointer to a record whose own time derives a different id (§3.3; here the re-read record is aged a day later)."""

    async def body() -> tuple[UUID, list[tuple[Any, ...]]]:
        delta, doc = await _stored(db.dsn, client)
        target = Scope.document(doc[0]) if scope == "document" else Scope.url(doc[1])
        applied = await _operator(db.dsn, Suppression(target, SuppressionEffect.REMOVE,
                                                      SuppressionBasis.PUBLISHER_REQUEST, "test-operator"))  # fmt: skip
        await _purge(db.dsn)
        await _lift(db.dsn, applied.suppression_id)
        await _reingest(db.dsn, client, delta + timedelta(days=1), applied.suppression_id)
        return doc[0], await _rows(db.dsn, "SELECT document_id, url_key, status::text FROM documents")

    document_id, rows = run(body())
    assert [r[0] for r in rows] == [document_id] and rows[0][2] == "live"


def test_a_lifted_row_whose_pointer_a_privacy_request_erased_is_not_put_back(
    db: Database, client: CcNewsClient, served: None
) -> None:
    """Q-73: the privacy request erases the earlier row's pointer; lifting both queues no put-back (the request's own
    row never holds a pointer), and the page stays out."""

    async def body() -> None:
        _delta, doc = await _stored(db.dsn, client)
        dmca = await _operator(db.dsn, Suppression(Scope.document(doc[0]), SuppressionEffect.REMOVE,
                                                   SuppressionBasis.DMCA_NOTICE, "test-operator"))  # fmt: skip
        assert dmca.pointer
        await _purge(db.dsn)
        privacy = await _operator(db.dsn, Suppression(Scope.url(doc[1]), SuppressionEffect.REMOVE,
                                                      SuppressionBasis.PRIVACY_REQUEST, "test-operator"))  # fmt: skip
        assert privacy.erased == (dmca.suppression_id,)
        assert (await _lift(db.dsn, privacy.suppression_id)).putback == ()
        assert (await _lift(db.dsn, dmca.suppression_id)).putback == ()  # it would queue one with its pointer
        assert await _rows(db.dsn, "SELECT count(*) FROM jobs WHERE kind = %s", [REINGEST_KIND]) == [(0,)]
        assert await _rows(db.dsn, "SELECT count(*) FROM documents") == [(0,)]

    run(body())


def test_put_back_of_a_record_whose_outlet_left_the_registry_is_refused(
    db: Database, client: CcNewsClient, served: None, caplog: pytest.LogCaptureFixture
) -> None:
    """Q-51: no late admission. The record read again runs admission in full; its outlet is no longer listed."""

    async def body() -> None:
        delta, doc = await _stored(db.dsn, client)
        dmca = await _operator(db.dsn, Suppression(Scope.document(doc[0]), SuppressionEffect.REMOVE,
                                                   SuppressionBasis.DMCA_NOTICE, "test-operator"))  # fmt: skip
        await _purge(db.dsn)
        async with await connect(db.dsn) as conn:  # the outlet leaves the registry's scope
            await conn.execute("UPDATE outlets SET in_scope = false WHERE domain = %s", [doc[1].split("/", 1)[0]])
        caplog.set_level(logging.INFO, logger="es.ingest.run")
        assert (await _lift(db.dsn, dmca.suppression_id)).putback == (dmca.suppression_id,)
        await _reingest(db.dsn, client, delta, dmca.suppression_id)
        assert await _rows(db.dsn, "SELECT count(*) FROM documents") == [(0,)]
        assert f"reingest_record {dmca.suppression_id}: " in caplog.text
        assert "unlisted=1" in caplog.text or "denylisted=1" in caplog.text

    run(body())


def test_reingest_record_is_an_ingest_slot_kind() -> None:
    kind = {k.name: k for k in REGISTRY}[REINGEST_KIND]
    assert kind.slot == "ingest" and kind.schedule is None
