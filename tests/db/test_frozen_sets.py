"""Frozen sets on a real database (spec Part 05 §5.7.1, Part 03 §3.4, §3.6.1; REQ-C1-23, REQ-C2-17, REQ-D2-10,
REQ-C2-10; M1.6b AC-1, AC-2): the write and lookup, ``expire_short``, hydration's skips, and the filter property test.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from es.api.app import create_app
from es.api.projection import read_display_policy
from es.api.routes.search import hydrate
from es.clock import FakeClock
from es.search.frozen import MAX_MEMBERS, expire_short, freeze, lookup, set_lifetime
from es.search.pipeline import RankedItem
from es.worker.kinds import REGISTRY
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, remove
from tests.db.test_search_pipeline import put
from tests.support.api import NOW, client, fixture_keys
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, record_opt_out, run
from tests.support.search import as_api, rows_of, scalar, search_services

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."
ACCOUNT = UUID("01900000-0000-7000-8000-0000000000a1")
OTHER = UUID("01900000-0000-7000-8000-0000000000a2")
HASH = bytes(range(32))


def _items(ids: list[UUID], now: datetime) -> list[RankedItem]:
    return [RankedItem(d, round(1 - i / 200, 4), now, None, None, i + 1) for i, d in enumerate(ids)]


async def _freeze(dsn: str, ids: list[UUID], at: datetime, account: UUID = ACCOUNT) -> Any:
    async with await connect(as_api(dsn)) as conn:
        return await freeze(
            conn, account_id=account, retrieval="hybrid", watermark=7, items=_items(ids, at),
            notices=[{"code": "rerank-skipped", "message": "m", "details": {"reason": "unavailable"}}],
            params_hash=HASH, now=at, lifetime=set_lifetime(),
        )  # fmt: skip


async def _lookup(dsn: str, set_id: UUID, account: UUID, at: datetime) -> Any:
    async with await connect(as_api(dsn)) as conn:
        return await lookup(conn, set_id, account, at)


def _corpus(db: Database, n: int = 6) -> tuple[list[UUID], datetime]:
    with db.connect() as conn:
        now: datetime = scalar(conn, "SELECT now()")
        o = outlet(conn, "frozen.example")
        ids = [put(conn, o, [Doc(f"Harbor ferry {i}", now - timedelta(hours=i + 1), BODY)])[0] for i in range(n)]
    return ids, now


# ---- the write and lookup ------------------------------------------------------------------------------------------


def test_a_set_is_written_once_and_read_back_by_its_account_until_it_expires(db: Database) -> None:
    ids, _ = _corpus(db, 3)
    frozen = run(_freeze(db.dsn, ids, NOW))
    assert frozen.expires_at - frozen.created_at == timedelta(minutes=30)  # config/quotas.toml (REQ-D2-10)
    back = run(_lookup(db.dsn, frozen.set_id, ACCOUNT, NOW + timedelta(minutes=29, seconds=59)))
    assert back == frozen
    assert run(_lookup(db.dsn, frozen.set_id, OTHER, NOW)) is None  # another account's set
    assert run(_lookup(db.dsn, frozen.set_id, ACCOUNT, NOW + timedelta(minutes=30))) is None  # expired at the instant
    with db.connect() as conn:
        persistence = conn.execute("SELECT relpersistence FROM pg_class WHERE relname = 'search_sets'").fetchone()
    assert persistence == ("u",)  # UNLOGGED (§3.4)


def test_a_set_holds_at_most_100_members_and_a_search_set_has_no_anchor(db: Database) -> None:
    many = [UUID(int=i) for i in range(MAX_MEMBERS + 1)]
    with pytest.raises(ValueError, match="at most 100"):
        run(_freeze(db.dsn, many, NOW))

    async def anchored() -> None:
        async with await connect(as_api(db.dsn)) as conn:
            await freeze(conn, account_id=ACCOUNT, retrieval="hybrid", watermark=1, items=[], notices=[],
                         params_hash=HASH, now=NOW, lifetime=set_lifetime(), anchor_id=UUID(int=1))  # fmt: skip

    with pytest.raises(ValueError, match="anchor"):
        run(anchored())


# ---- expire_short ---------------------------------------------------------------------------------------------------


def test_expire_short_runs_every_five_minutes_and_deletes_only_expired_sets(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    kind = REGISTRY.get("expire_short")
    assert kind is not None and kind.slot == "maintenance" and kind.schedule is not None
    assert kind.schedule.every == timedelta(minutes=5)
    old = run(_freeze(db.dsn, [], NOW - timedelta(minutes=31)))
    edge = run(_freeze(db.dsn, [], NOW - timedelta(minutes=30)))  # expires exactly now
    young = run(_freeze(db.dsn, [], NOW - timedelta(minutes=29)))
    caplog.set_level(logging.INFO)

    async def sweep(key: str) -> None:
        async with job(as_worker(db.dsn), "expire_short", key) as ctx:
            await expire_short(ctx, FakeClock(NOW))

    run(sweep("first"))
    with db.connect() as conn:
        left = {r[0] for r in conn.execute("SELECT set_id FROM search_sets").fetchall()}
    assert left == {young.set_id} and old.set_id not in left and edge.set_id not in left
    assert "expire_short: search_sets deleted=2" in caplog.text
    run(sweep("second"))  # idempotent
    assert "expire_short: search_sets deleted=0" in caplog.text


# ---- hydration -------------------------------------------------------------------------------------------------------


def test_hydration_skips_a_document_that_left_listable_and_keeps_the_original_ranks(db: Database) -> None:
    ids, _ = _corpus(db, 6)
    frozen = run(_freeze(db.dsn, ids, NOW))
    with db.connect() as conn:
        remove(conn, [ids[1], ids[4]])

    async def page(after: int, first: int) -> tuple[list[int], bool]:
        async with await connect(as_api(db.dsn)) as conn:
            hits, more = await hydrate(conn, frozen, after, first, await read_display_policy(conn))
        return [h.rank for h in hits], more

    assert run(page(0, 2)) == ([1, 3], True)  # rank 2 is a gap; the page fills from rank 3
    assert run(page(3, 2)) == ([4, 6], False)
    assert run(page(5, 5)) == ([6], False)
    assert run(page(6, 5)) == ([], False)
    assert run(page(3, 1)) == ([4], True)


# ---- AC-1: the filter and suppression property (REQ-C2-10) ----------------------------------------------------------

DOMAINS = ("north.example", "south.example", "east.example", "west.example")


@pytest.fixture
def corpus(db: Database) -> dict[str, Any]:
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        now: datetime = scalar(conn, "SELECT now()")
        outlets = {d: outlet(conn, d) for d in DOMAINS}
        for k, (domain, o) in enumerate(outlets.items()):
            put(conn, o, [Doc(f"Harbor ferry schedule {domain} {i}", now - timedelta(hours=7 * i + k + 1), BODY)
                          for i in range(12)])  # fmt: skip
    return {"now": now, "outlets": outlets}


def _eligible(db: Database) -> dict[UUID, tuple[UUID, datetime]]:
    with db.connect() as conn:
        rows = rows_of(conn, "SELECT document_id, outlet_id, published_at FROM listable_documents")
    return {r[0]: (r[1], r[2]) for r in rows}


_HOURS = st.none() | st.integers(0, 90)


@dataclass(frozen=True)
class Case:
    """One example: the request's filters and the suppressions applied before it (undone after it)."""

    sources: list[str] | None
    excluded: list[str] | None
    after_h: int | None  # published_after, hours before now
    before_h: int | None
    mode: str
    sort: str
    collapse: bool
    removals: list[int]  # documents removed, by index
    aged: list[int]  # documents moved out of the window (published 400 days ago), by index


_INDEXES = st.lists(st.integers(0, 47), max_size=3, unique=True)
CASES = st.builds(
    Case,
    sources=st.none() | st.lists(st.sampled_from(DOMAINS), min_size=1, max_size=3, unique=True),
    excluded=st.none() | st.lists(st.sampled_from(DOMAINS), min_size=1, max_size=2, unique=True),
    after_h=_HOURS,
    before_h=_HOURS,
    mode=st.sampled_from(["hybrid", "lexical", "semantic"]),
    sort=st.sampled_from(["relevance", "newest"]),
    collapse=st.booleans(),
    removals=_INDEXES,
    aged=_INDEXES,
)
PLAIN = Case(None, None, None, None, "hybrid", "relevance", True, [0, 1], [2])  # suppressions, no filter


def _suppress(db: Database, case: Case) -> list[tuple[UUID, datetime]]:
    """Apply the case's removals and ageing (with ``sync_search_rows``); return what to restore."""
    with db.connect() as conn, conn.transaction():
        docs = rows_of(conn, "SELECT document_id, published_at FROM documents ORDER BY document_id")
        touched = [docs[i] for i in {*case.removals, *case.aged}]
        conn.execute("UPDATE documents SET status = 'removed', removed_at = now() WHERE document_id = ANY (%s)",
                     [[docs[i][0] for i in case.removals]])  # fmt: skip
        conn.execute("UPDATE documents SET published_at = now() - interval '400 days' WHERE document_id = ANY (%s)",
                     [[docs[i][0] for i in case.aged]])  # fmt: skip
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[d for d, _ in touched]])
    return touched


def _restore(db: Database, touched: list[tuple[UUID, datetime]]) -> None:
    with db.connect() as conn, conn.transaction():
        for document_id, published in touched:
            conn.execute("UPDATE documents SET status = 'live', removed_at = NULL, published_at = %s "
                         "WHERE document_id = %s", [published, document_id])  # fmt: skip
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[d for d, _ in touched]])
        conn.execute("TRUNCATE search_sets")


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(case=CASES)
@example(case=PLAIN)
def test_no_ineligible_document_holds_a_rank(db: Database, corpus: dict[str, Any], case: Case) -> None:
    """Random filters and suppressions (removals, documents aged out of the window): every ranked document of the
    frozen set, and every document served from it, is listable and inside every filter; without a filter the result is
    not empty (the property is not vacuous)."""
    now, outlets = corpus["now"], corpus["outlets"]
    after_h, before_h = case.after_h, case.before_h
    if after_h is not None and before_h is not None and before_h >= after_h:
        before_h = None  # published_before must be later than published_after
    touched = _suppress(db, case)
    try:
        _check(db, case, now=now, outlets=outlets, after_h=after_h, before_h=before_h,
               suppressed={d for d, _ in touched})  # fmt: skip
    finally:
        _restore(db, touched)


def _check(
    db: Database, case: Case, *, now: datetime, outlets: dict[str, UUID], after_h: int | None, before_h: int | None,
    suppressed: set[UUID],
) -> None:  # fmt: skip
    params: dict[str, Any] = {"q": "harbor ferry schedule", "retrieval": case.mode, "sort": case.sort, "first": 25,
                              "collapse_syndicated": str(case.collapse).lower()}  # fmt: skip
    if case.sources:
        params["sources"] = ",".join(case.sources)
    if case.excluded:
        params["exclude_sources"] = ",".join(case.excluded)
    after = now - timedelta(hours=after_h) if after_h is not None else None
    before = now - timedelta(hours=before_h) if before_h is not None else None
    if after is not None:
        params["published_after"] = after.isoformat()
    if before is not None:
        params["published_before"] = before.isoformat()
    app = create_app(clock=FakeClock(NOW), keys=fixture_keys(), services=search_services(db.dsn))
    c = client(app)
    body = c.get("/v1/search", params=params).json()
    pages = [body]
    while body["page_info"]["has_next_page"]:
        body = c.get("/v1/search", params={**params, "after": body["page_info"]["end_cursor"]}).json()
        pages.append(body)
    eligible = _eligible(db)
    allowed = {outlets[d] for d in (case.sources or DOMAINS)} - {outlets[d] for d in (case.excluded or ())}

    def inside(document_id: UUID) -> bool:
        if document_id not in eligible:
            return False
        outlet_id, published = eligible[document_id]
        return (outlet_id in allowed and (after is None or published >= after)
                and (before is None or published < before))  # fmt: skip

    with db.connect() as conn:
        ranked: list[UUID] | None = scalar(
            conn, "SELECT document_ids FROM search_sets ORDER BY created_at DESC, set_id DESC"
        )
    assert ranked is not None
    assert not suppressed & set(ranked) and not suppressed & set(eligible)  # the suppressions took effect
    assert all(inside(d) for d in ranked), "an ineligible document holds a rank"
    served = [UUID(e["node"]["document_id"].removeprefix("doc_")) for p in pages for e in p["edges"]]
    assert all(inside(d) for d in served) and len(served) == len(set(served)) == len(ranked)
    if case == PLAIN:
        assert len(served) == 48 - 3  # every story but the three suppressed
