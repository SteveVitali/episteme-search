"""A suppression and an open ingest batch, two sessions on one database (spec Part 02 §2.8 "the rights lock", Part
03 §3.4; REQ-B2-18, REQ-B2-19's third check; M1.7b AC-1's two-session cases).

The batch runs the real pipeline (``run_unit`` as ``es_worker``) and pauses inside its transaction, after it took the
rights lock and read the outlets: its window reader (``Pipeline.window``, called there) waits on an event. The
suppression is written as ``es_api`` by ``apply_suppression``. Whichever commits first, the result is the same: no
listable document in the scope of a ``remove``, and no document left allowed under an ``ai_off``; the embeds that
publish a new document run afterwards and change neither (a removed document is never published). Real commits; the
database clock is never moved. Synthetic pages (I-6).
"""

from __future__ import annotations

import asyncio
import itertools
from dataclasses import dataclass, field
from typing import Any

import pytest

from es.config.dedup import DEDUP_1
from es.db.rights_lock import RIGHTS_LOCK_KEY, take_rights_lock
from es.db.suppressions import Scope, Suppression, apply_suppression, write_suppression
from es.domain.observation import Observation
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ingest.admission import WindowBounds, window_bounds
from es.ingest.run import register_units, run_unit
from es.ingest.write import Pipeline
from es.registry.hosts import psl_extractor
from es.sources.port import WorkUnit
from tests.db.dedup_rows import TEST_CANON
from tests.db.jobs import connect
from tests.fakes.extract import observation
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.pipeline import (
    Aged,
    ListSource,
    age_delta,
    as_worker,
    job,
    load_fixture_registry,
    run,
    run_embeds,
)
from tests.support.registry import RESERVED_SUFFIXES
from tests.support.warcgen import page

type AsyncConn = Any

GAZETTE = "gazette.example"
_UNITS = itertools.count(1)
WAIT_S = 10.0


@dataclass
class Pause:
    """The batch's window reader, held until ``go``: ``inside`` is set once the batch holds the rights lock."""

    inside: asyncio.Event = field(default_factory=asyncio.Event)
    go: asyncio.Event = field(default_factory=asyncio.Event)

    async def window(self, conn: AsyncConn) -> WindowBounds:
        self.inside.set()
        await asyncio.wait_for(self.go.wait(), WAIT_S)
        return await window_bounds(conn)


def _observation(key: str) -> Observation:
    return observation(page(key, f"https://{GAZETTE}/news/{key}"), offset=next(_UNITS))


async def _ingest(
    dsn: str, observations: list[Observation], window: Any = window_bounds, early: Pause | None = None
) -> Any:
    """One unit through the pipeline as ``es_worker``, with ``window`` as the window reader; ``early`` holds the batch
    inside its transaction before it takes the rights lock (at its first version lookup, which follows the fence)."""
    async with await connect(dsn) as conn:
        delta = await age_delta(conn)
    n = next(_UNITS)
    unit = WorkUnit(1, "", f"race:{n:04d}", {"month": "2026/01", "last_path": f"race:{n:04d}"}, None)
    worker = as_worker(dsn)
    async with await connect(worker) as conn:
        file_id = (await register_units(conn, [unit]))[unit.unit_key]
    pipeline = Pipeline(TEST_CANON, DEDUP_1, psl_extractor(RESERVED_SUFFIXES), window=window)
    if early is not None:
        lookup = pipeline.vid

        async def held(conn: AsyncConn, component: str, version: str) -> int:
            if not early.inside.is_set():
                early.inside.set()
                await asyncio.wait_for(early.go.wait(), WAIT_S)
            return await lookup(conn, component, version)

        setattr(pipeline, "vid", held)  # noqa: B010 -- an instance hook over the method
    async with job(worker, "ingest_file", f"{unit.unit_key}#1", {"file_id": file_id, "path": unit.unit_key}) as ctx:
        return await run_unit(ctx, Aged(ListSource([observations]), delta), pipeline, unit, file_id)


async def waiting_on_the_rights_lock(dsn: str) -> None:
    """Until another session of this database waits for the rights lock."""
    key = RIGHTS_LOCK_KEY & 0xFFFF_FFFF_FFFF_FFFF
    async with await connect(dsn) as conn:
        for _ in range(int(WAIT_S / 0.02)):
            row = await (
                await conn.execute(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                    "AND classid = %s::oid AND objid = %s::oid AND objsubid = 1",
                    [key >> 32, key & 0xFFFF_FFFF],
                )
            ).fetchone()
            if row and row[0]:
                return
            await asyncio.sleep(0.02)
    raise AssertionError("no session waited for the rights lock")


async def _state(dsn: str) -> list[tuple[Any, ...]]:
    """Every stored document after the queued embeds ran (which publish a new full-text document)."""
    await run_embeds(dsn, FakeVoyage())
    async with await connect(dsn) as conn:
        return list(
            await (
                await conn.execute(
                    "SELECT d.url_key, d.status::text, d.ai_input::text, d.ai_input_basis::text, s.listable, "
                    "       EXISTS (SELECT 1 FROM listable_documents l WHERE l.document_id = d.document_id) "
                    "  FROM documents d JOIN search_docs s USING (document_id) ORDER BY d.url_key"
                )
            ).fetchall()
        )


def _request(effect: SuppressionEffect, scope: Scope | None = None) -> Suppression:
    return Suppression(scope or Scope.host(GAZETTE), effect, SuppressionBasis.PUBLISHER_REQUEST, "test-operator")


@pytest.fixture
def registry(db: Database) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)

    run(body())


EXPECTED = {
    SuppressionEffect.REMOVE: ("removed", "allow", "default", False, False),
    SuppressionEffect.AI_OFF: ("live", "deny", "suppression", True, True),
}


@pytest.mark.parametrize("effect", list(EXPECTED))
def test_a_suppression_written_while_a_batch_is_open_waits_and_then_covers_what_the_batch_stored(
    db: Database, registry: None, effect: SuppressionEffect
) -> None:
    """The batch holds the rights lock shared; the writer waits for it exclusively, and when the batch commits it
    finds the new documents in its scope."""

    async def body() -> list[tuple[Any, ...]]:
        pause = Pause()
        batch = asyncio.create_task(_ingest(db.dsn, [_observation("race-open-1"), _observation("race-open-2")],
                                            pause.window))  # fmt: skip
        await asyncio.wait_for(pause.inside.wait(), WAIT_S)

        async def write() -> Any:
            async with await connect(db.dsn_as("es_api")) as conn:
                return await apply_suppression(conn, _request(effect))

        writer = asyncio.create_task(write())
        await waiting_on_the_rights_lock(db.dsn)
        assert not writer.done()
        pause.go.set()
        await batch
        applied = await writer
        assert len(applied.documents) == 2
        return await _state(db.dsn)

    state = run(body())
    assert [r[0] for r in state] == [f"{GAZETTE}/news/race-open-1", f"{GAZETTE}/news/race-open-2"]
    assert {r[1:] for r in state} == {EXPECTED[effect]}


@pytest.mark.parametrize("effect", list(EXPECTED))
def test_a_batch_that_starts_while_a_suppression_is_uncommitted_waits_and_then_obeys_it(
    db: Database, registry: None, effect: SuppressionEffect
) -> None:
    """The writer holds the rights lock exclusively and has not committed; the batch waits for the lock shared, then
    re-reads the active rows under it: a ``remove`` refuses the key, an ``ai_off`` stores it denied."""

    async def body() -> tuple[Any, list[tuple[Any, ...]]]:
        async with await connect(db.dsn_as("es_api")) as conn:
            async with conn.transaction():
                await take_rights_lock(conn, exclusive=True)
                await write_suppression(conn, _request(effect))
                batch = asyncio.create_task(_ingest(db.dsn, [_observation("race-held-1")]))
                await waiting_on_the_rights_lock(db.dsn)
                assert not batch.done()
            done = await batch
        return done, await _state(db.dsn)

    done, state = run(body())
    if effect is SuppressionEffect.REMOVE:
        assert state == []  # refused at admission: never stored
        assert done.counts["suppressed"] == 1
    else:
        assert state == [(f"{GAZETTE}/news/race-held-1", "live", "deny", "suppression", True, True)]


@pytest.mark.parametrize("effect", list(EXPECTED))
def test_a_suppression_committed_before_the_batch_is_obeyed(
    db: Database, registry: None, effect: SuppressionEffect
) -> None:
    async def body() -> tuple[Any, list[tuple[Any, ...]]]:
        async with await connect(db.dsn_as("es_api")) as conn:
            await apply_suppression(conn, _request(effect, Scope.host_prefix(GAZETTE, "/news")))
        done = await _ingest(db.dsn, [_observation("race-before-1")])
        return done, await _state(db.dsn)

    done, state = run(body())
    if effect is SuppressionEffect.REMOVE:
        assert state == [] and done.counts["suppressed"] == 1
    else:
        assert state == [(f"{GAZETTE}/news/race-before-1", "live", "deny", "suppression", True, True)]


@pytest.mark.parametrize("effect", list(EXPECTED))
def test_a_suppression_committed_after_the_batch_began_but_before_its_lock_is_obeyed(
    db: Database, registry: None, effect: SuppressionEffect
) -> None:
    """The batch's transaction is open (its fence ran) when the writer commits, before the batch takes the rights
    lock: the row is in effect for the batch's re-read under the lock, although the batch's transaction began
    earlier than the row's ``effective_at`` (§2.8 "active" compares with the statement's start)."""

    async def body() -> tuple[Any, list[tuple[Any, ...]]]:
        early = Pause()
        batch = asyncio.create_task(_ingest(db.dsn, [_observation("race-early-1")], early=early))
        await asyncio.wait_for(early.inside.wait(), WAIT_S)
        async with await connect(db.dsn_as("es_api")) as conn:
            applied = await apply_suppression(conn, _request(effect))
        assert applied.documents == ()  # nothing stored yet
        early.go.set()
        done = await batch
        return done, await _state(db.dsn)

    done, state = run(body())
    if effect is SuppressionEffect.REMOVE:
        assert state == [] and done.counts["suppressed"] == 1
    else:
        assert state == [(f"{GAZETTE}/news/race-early-1", "live", "deny", "suppression", True, True)]
