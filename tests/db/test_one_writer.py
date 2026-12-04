"""The one writer of ``listable`` and the mirrored columns (M1.4 AC 6; REQ-C2-11, REQ-F2-03; spec Part 05 §5.1.2,
Part 03 §3.5.4).

Every M0 writer of a mirrored fact runs here under a test-only guard (``tests/support/mirror_guard.py``, installed on
every test database by ``tests/conftest.py``): deferred constraint triggers that, at each commit, compare every document
the transaction touched with its two search rows. A writer that changed a status, a right, a date, an outlet or a group
without ``sync_search_rows`` in the same transaction fails its own commit, and so does any other writer of a mirrored
column. The static half (no other statement writes them) is the ``mirror-writer`` lint row
(``tests/unit/test_read_lints.py``).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.domain.rights import Channel, RightsSignal
from es.ingest.signals import Kind
from es.registry import loader
from es.registry.flags import set_outlet_flag
from es.search.lexical import LexicalFilters, SqlLexicalRetriever
from tests.db.jobs import connect
from tests.db.search_rows import Doc, mirror_mismatches, outlet, remove, store
from tests.fakes.extract import CRAWLED_AT, observation
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.mirror_guard import install_mirror_guard
from tests.support.pipeline import load_fixture_registry, run
from tests.support.pipeline_docs import episteme_observation, feed, group_rows, syndicated_copies
from tests.support.registry import fixture_registry
from tests.support.warcgen import page

type Conn = psycopg.Connection[Any]

BODY = "Officials met on Monday and spoke with residents for about an hour."


def _search(db: Database, q: str, lo: datetime | None = None) -> list[UUID]:
    async def body() -> list[UUID]:
        async with await connect(db.dsn) as conn:
            start = lo
            if start is None:
                row = await (await conn.execute("SELECT now() - (SELECT search_window())")).fetchone()
                assert row is not None
                start = row[0]
            result = await SqlLexicalRetriever().retrieve(conn, q, LexicalFilters(window_start=start))
            return [h.document_id for h in result.hits]

    return list(run(body()))


GUARD_TRIGGERS = "SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'test_mirror_%'"


@pytest.fixture
def guarded(conn: Conn) -> Conn:
    """Every test database carries the guard already (``tests/conftest.py``); this names it where it is the subject."""
    assert conn.execute(GUARD_TRIGGERS).fetchone() == (3,)
    return conn


def test_every_test_database_carries_the_guard_and_reinstalling_it_is_harmless(conn: Conn) -> None:
    assert conn.execute(GUARD_TRIGGERS).fetchone() == (3,)  # not asked for: the autouse fixture put it there
    install_mirror_guard(conn)
    assert conn.execute(GUARD_TRIGGERS).fetchone() == (3,)


@pytest.mark.mirror_unguarded  # the subject: the opt-out itself
def test_a_marked_test_runs_without_the_guard(conn: Conn) -> None:
    assert conn.execute(GUARD_TRIGGERS).fetchone() == (0,)


# ---- the guard itself -----------------------------------------------------------------------------------------


def test_the_guard_rejects_a_planted_other_writer(guarded: Conn, db: Database) -> None:
    now = guarded.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    (doc,) = store(guarded, outlet(guarded, "planted.example"), [Doc("Planted writer", now, BODY)], live=False)
    # A second writer of listable: the pending document turned visible without its status.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="mirror differs"):
        guarded.execute("UPDATE search_docs SET listable = true WHERE document_id = %s", [doc])
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="mirror differs"):
        guarded.execute("UPDATE search_text SET published_at = published_at - interval '1 day'")
    # A writer of a mirrored fact that forgets the call.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="mirror differs"):
        guarded.execute("UPDATE documents SET published_at = published_at - interval '1 hour'")
    # The same change with the call, in the same transaction, commits.
    with guarded.transaction():
        guarded.execute("UPDATE documents SET published_at = published_at - interval '1 hour'")
        guarded.execute("SELECT sync_search_rows(ARRAY[%s]::uuid[])", [doc])
    # Publication without the call fails at its commit too.
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation), guarded.transaction():
        guarded.execute("UPDATE documents SET status = 'live', ingest_seq = 1 WHERE document_id = %s", [doc])
    assert mirror_mismatches(guarded) == []


# ---- every M0 writer, under the guard ------------------------------------------------------------------------------


def test_ingest_publication_recapture_and_dedup_keep_the_mirror(guarded: Conn, db: Database) -> None:
    """P5's insert, the dedup join and its election, publication (§3.5.1), a material recapture that moves the date,
    a recapture that tightens rights, and an older capture: each commits under the guard."""
    fake = FakeVoyage()
    story = page("writer-story", "https://gazette.example/news/writer-story")
    later = CRAWLED_AT + timedelta(hours=6)
    rewrite = page("writer-rewrite", story.url).body_text
    deny = RightsSignal(Kind.ROBOTS, "noai", Channel.META, later + timedelta(hours=1))

    async def body() -> None:
        async with await connect(db.dsn) as aconn:
            await load_fixture_registry(aconn)
        await feed(db.dsn, [observation(story, offset=1)], fake)
        await feed(db.dsn, syndicated_copies(), fake)  # rung 1 joins the two copies into one group
        dated = replace(
            observation(story, offset=2, body_text=rewrite),
            crawled_at=later,
            published_at=CRAWLED_AT - timedelta(days=1),
            published_at_basis="metadata",
        )
        await feed(db.dsn, [dated], fake)  # material: replaced text, a new date
        tightened = replace(
            observation(story, offset=3, body_text=rewrite, page_signals=(deny,)), crawled_at=later + timedelta(hours=2)
        )
        await feed(db.dsn, [tightened], fake)  # rights tighten on a cosmetic recapture

    run(body())
    states = guarded.execute("SELECT status::text, count(*) FROM documents GROUP BY 1").fetchall()
    assert dict(states) == {"live": 3}
    assert guarded.execute("SELECT count(*) FROM documents WHERE syndication_group_id IS NOT NULL").fetchone() == (2,)
    assert guarded.execute("SELECT count(*) FROM search_docs WHERE NOT ai_input").fetchone() == (1,)
    assert mirror_mismatches(guarded) == []


def test_the_merge_and_the_purge_heir_keep_the_mirror(guarded: Conn, db: Database) -> None:
    """§3.3's merge: the stored row purged (its group re-elects an heir through ``purge_documents``) and the
    survivor inserted and synced."""
    fake = FakeVoyage()

    async def body() -> None:
        async with await connect(db.dsn) as aconn:
            await load_fixture_registry(aconn)
        await feed(db.dsn, syndicated_copies(), fake)
        canonical, _member, found = await group_rows(db.dsn)
        url = next(r[1] for r in found if r[0] == canonical)
        await feed(db.dsn, [episteme_observation(url, "writer-merge")], fake, adapter_id=2)

    run(body())
    assert guarded.execute("SELECT count(*) FROM documents WHERE is_group_canonical").fetchone() == (1,)
    assert mirror_mismatches(guarded) == []


def test_registry_reload_and_outlet_flag_keep_the_mirror(guarded: Conn, db: Database) -> None:
    """``outlet flag`` and the registry load's tightening re-resolve stored documents; each step changes the mirrored
    ``ai_input``, so a step that skipped ``sync_search_rows`` would fail its commit."""
    from tests.db.test_registry_load import variant

    fake = FakeVoyage()
    story = page("writer-registry", "https://gazette.example/news/writer-registry")
    seen: list[Any] = []

    async def mirrored(aconn: psycopg.AsyncConnection[Any]) -> None:
        seen.append(await (await aconn.execute("SELECT ai_input FROM search_docs")).fetchall())

    async def body() -> None:
        async with await connect(db.dsn) as aconn:
            await load_fixture_registry(aconn)
        await feed(db.dsn, [observation(story, offset=1)], fake)
        async with await connect(db.dsn) as aconn:
            await mirrored(aconn)
            await set_outlet_flag(aconn, "gazette.example", "crawl_blocked", True, actor="t", reason="test")
            await mirrored(aconn)
            await set_outlet_flag(aconn, "gazette.example", "crawl_blocked", False, actor="t", reason="test")
            await mirrored(aconn)
            await loader.load_registry(aconn, variant(2, gazette_example={"rights_class": "metadata_only"}), actor="t")
            await mirrored(aconn)

    run(body())
    assert seen == [[(True,)], [(False,)], [(True,)], [(False,)]]
    assert fixture_registry().version == 1
    assert mirror_mismatches(guarded) == []


# ---- removal, then search; the window ----------------------------------------------------------------------------


def test_a_removed_document_leaves_the_next_search_and_hydration(guarded: Conn, db: Database) -> None:
    now = guarded.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    o = outlet(guarded, "remove.example")
    gone, kept = store(guarded, o, [Doc("Lantern parade", now - timedelta(hours=2), BODY),
                                    Doc("Lantern parade", now - timedelta(hours=1), BODY)])  # fmt: skip
    assert _search(db, "lantern parade") == [kept, gone]
    remove(guarded, [gone])  # its own transaction: status, removed_at, sync_search_rows
    assert _search(db, "lantern parade") == [kept]  # page 1 of the next search cannot rank it
    hydrated = guarded.execute(
        "SELECT document_id FROM listable_documents WHERE document_id = ANY (%s::uuid[])", [[gone, kept]]
    ).fetchall()
    assert hydrated == [(kept,)]  # and hydration's re-check skips it
    assert guarded.execute("SELECT listable FROM search_text WHERE document_id = %s", [gone]).fetchone() == (False,)
    assert mirror_mismatches(guarded) == []


def _row_versions(conn: Conn) -> dict[str, list[tuple[Any, ...]]]:
    """Each row's physical version (``ctid``, ``xmin``): a rewrite changes both."""
    return {
        table: conn.execute(f"SELECT document_id, ctid::text, xmin::text FROM {table} ORDER BY document_id").fetchall()  # noqa: S608
        for table in ("documents", "search_docs", "search_text")
    }


def test_lowering_window_days_hides_documents_with_no_row_rewritten(guarded: Conn, db: Database) -> None:
    """17_F2 A4's check: at 90, cohorts of 59, 61 and 89 days show; at 60 the 61- and 89-day rows are hidden on the
    lexical leg and through the views in the next transaction, and no row of the three tables is rewritten. Back at
    90 they show again."""
    now = guarded.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    o = outlet(guarded, "window.example")
    d59, d61, d89 = store(guarded, o, [Doc("Orchard frost", now - timedelta(days=d), BODY) for d in (59, 61, 89)])
    assert set(_search(db, "orchard frost")) == {d59, d61, d89}
    before = _row_versions(guarded)
    guarded.execute("UPDATE policy_config SET value = '60' WHERE key = 'window_days'")
    assert _search(db, "orchard frost") == [d59]
    assert guarded.execute("SELECT document_id FROM listable_documents").fetchall() == [(d59,)]
    assert _row_versions(guarded) == before  # no flag written, nothing rewritten
    # listable did not change: only the request's bound, read per request, hides them.
    assert set(_search(db, "orchard frost", lo=now - timedelta(days=90))) == {d59, d61, d89}
    guarded.execute("UPDATE policy_config SET value = '90' WHERE key = 'window_days'")
    assert set(_search(db, "orchard frost")) == {d59, d61, d89}
    assert _row_versions(guarded) == before
