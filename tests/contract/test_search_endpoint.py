"""EP-01 ``GET /v1/search`` through the application (M1.6b AC-2, AC-3, AC-5, AC-8, AC-9; REQ-B1-20, REQ-B1-08,
REQ-C1-23, REQ-C2-17, REQ-D2-10; and, discharged for earlier owners, REQ-A3-04, REQ-C2-11, REQ-A3-24, REQ-B1-22).

Every request runs as an authenticated client through the whole admission chain and is checked against the
application's own OpenAPI document (``tests.support.api.client``). The corpus is synthetic news on a test database
(``tests.db.search_rows``), embedded with FakeVoyage's projection; the frozen-set clock is a ``FakeClock``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.api.app import create_app
from es.api.cursors import FrozenCursor, KeysetCursor
from es.api.registry import METERING_VARIANT, EndpointClass, Quota
from es.api.routes import search as search_route
from es.api.routes.search import ENTRY as SEARCH_ENTRY
from es.clock import FakeClock
from es.search.frozen import expire
from es.search.pipeline import SearchResult
from es.shell.admission import AdmissionChain, AdmissionContext, Step
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, remove
from tests.db.test_search_pipeline import group, put
from tests.fakes.voyage import FakeVoyage
from tests.support.api import NOW, FixtureKeyStore, assert_problem, client, fixture_key, fixture_keys
from tests.support.database import Database
from tests.support.pipeline import record_opt_out, run
from tests.support.search import rows_of, scalar, search_services

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."


@dataclass
class World:
    db: Database
    clock: FakeClock
    embed: FakeVoyage
    rerank: FakeVoyage
    app: Any
    now: datetime
    alpha: UUID
    beta: UUID
    gamma: UUID
    docs: dict[str, UUID]

    def client(self, key: str | None = None) -> Any:
        return client(self.app) if key is None else client(self.app, key=key)

    def get(self, **params: Any) -> Any:
        return self.client().get("/v1/search", params=params)


def _doc_id(card: dict[str, Any]) -> UUID:
    return UUID(card["node"]["document_id"].removeprefix("doc_"))


def ids(body: dict[str, Any]) -> list[UUID]:
    return [_doc_id(e) for e in body["edges"]]


def notice(body: dict[str, Any], code: str) -> dict[str, Any] | None:
    return next((n for n in body["notices"] if n["code"] == code), None)


@pytest.fixture
def world(db: Database) -> World:
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        now: datetime = scalar(conn, "SELECT now()")
        alpha, beta, gamma = outlet(conn, "alpha.example"), outlet(conn, "beta.example"), outlet(conn, "gamma.example")
        docs: dict[str, UUID] = {}
        for i in range(14):  # alpha: 14 harbor ferry stories, one an hour
            [docs[f"a{i}"]] = put(
                conn, alpha, [Doc(f"Harbor ferry schedule report {i}", now - timedelta(hours=i + 1), BODY)]
            )
        [docs["b0"]] = put(
            conn, beta, [Doc("Harbor ferry schedule harbor ferry exact", now - timedelta(hours=3), BODY)]
        )
        [docs["b_old"]] = put(conn, beta, [Doc("Harbor ferry schedule archive", now - timedelta(days=20), BODY)])
        [docs["g0"]] = put(conn, gamma, [Doc("Harbor ferry schedule copy", now - timedelta(hours=2), BODY)])
        [docs["g_other"]] = put(conn, gamma, [Doc("Mountain rail timetable", now - timedelta(hours=2), BODY)])
        group(conn, [docs["b0"], docs["g0"]], docs["b0"])  # a syndication group: b0 canonical, g0 its copy
    clock, embed, rerank = FakeClock(NOW), FakeVoyage(), FakeVoyage()
    app = create_app(
        clock=FakeClock(NOW),
        keys=fixture_keys(),
        services=search_services(db.dsn, clock=clock, embed=embed, rerank=rerank),
    )
    return World(db, clock, embed, rerank, app, now, alpha, beta, gamma, docs)


# ---- AC-3: one test per parameter (REQ-B1-20) ---------------------------------------------------------------


def test_q_is_required_and_holds_1_to_500_characters(world: World) -> None:
    for params in ({}, {"q": ""}, {"q": "   "}, {"q": "x" * 501}):
        body = assert_problem(world.get(**params), "invalid-request")
        assert [p["name"] for p in body["invalid_params"]] == ["q"]
    assert world.get(q="x" * 500).status_code == 200
    body = world.get(q="harbor ferry").json()
    assert len(body["edges"]) == 10 and body["search"]["total_results"] >= 16


def test_retrieval_serves_each_mode_and_lexical_makes_no_voyage_call(world: World) -> None:
    for mode in ("hybrid", "lexical", "semantic"):
        embeds, reranks = len(world.embed.calls_to("embed")), len(world.rerank.calls_to("rerank"))
        body = world.get(q="harbor ferry schedule", retrieval=mode).json()
        assert body["search"]["retrieval"] == mode and body["edges"], mode
        if mode == "lexical":
            assert len(world.embed.calls_to("embed")) == embeds and len(world.rerank.calls_to("rerank")) == reranks
    assert_problem(world.get(q="harbor", retrieval="dense"), "invalid-request")


def test_published_after_is_inclusive_takes_a_date_and_is_clamped_to_the_window(world: World) -> None:
    cut = world.now - timedelta(hours=5)
    body = world.get(q="harbor ferry", published_after=cut.isoformat(), first=25).json()
    got = ids(body)
    assert got and all(d in got for d in (world.docs["a0"], world.docs["a3"])) and world.docs["a5"] not in got
    assert world.docs["b_old"] not in got and notice(body, "window-clamped") is None
    day = (world.now - timedelta(days=30)).date().isoformat()
    assert world.get(q="harbor ferry", published_after=day).status_code == 200
    long_ago = (world.now - timedelta(days=400)).date().isoformat()
    clamped = world.get(q="harbor ferry archive", published_after=long_ago, first=25).json()
    assert notice(clamped, "window-clamped") == {
        "code": "window-clamped", "message": "A date bound fell before window_start and was clamped to it.",
        "path": "published_after",
    }  # fmt: skip
    assert world.docs["b_old"] in ids(clamped)  # clamped, not refused: the window still holds it
    for bad in ("yesterday", "2026-13-01", "2026-12-01T10:00:00", "2026-12-01 10:00:00Z"):
        body = assert_problem(world.get(q="harbor", published_after=bad), "invalid-request")
        assert [p["name"] for p in body["invalid_params"]] == ["published_after"]


def test_published_before_is_exclusive_later_than_after_and_empty_at_the_window_start(world: World) -> None:
    a2 = world.now - timedelta(hours=3)  # a2 was published exactly here
    body = world.get(q="harbor ferry", published_before=a2.isoformat(), first=25).json()
    got = ids(body)
    assert world.docs["a2"] not in got and world.docs["a3"] in got and world.docs["a0"] not in got
    refused = world.get(q="harbor", published_after=a2.isoformat(), published_before=a2.isoformat())
    assert [p["name"] for p in assert_problem(refused, "invalid-request")["invalid_params"]] == ["published_before"]
    early = (world.now - timedelta(days=400)).date().isoformat()
    empty = world.get(q="harbor ferry", published_before=early)
    assert empty.status_code == 200
    assert empty.json()["edges"] == [] and notice(empty.json(), "window-clamped")["path"] == "published_before"  # type: ignore[index]


def test_sources_take_ids_and_domains_report_unknown_values_and_never_widen(world: World) -> None:
    by_id = world.get(q="harbor ferry", sources=f"src_{world.beta}", first=25).json()
    assert set(ids(by_id)) == {world.docs["b0"], world.docs["b_old"]}
    assert {_outlet(e) for e in by_id["edges"]} == {f"src_{world.beta}"}
    by_domain = world.get(q="harbor ferry", sources="Beta.Example, unknown.example", first=25).json()
    assert ids(by_domain) == ids(by_id)
    assert notice(by_domain, "unknown-source") == {
        "code": "unknown-source", "message": "A source value matched no source.", "path": "sources",
        "details": {"values": ["unknown.example"]},
    }  # fmt: skip
    none_known = world.get(q="harbor ferry", sources="unknown.example,other.example").json()
    assert none_known["edges"] == [] and none_known["search"]["total_results"] == 0  # empty, never unfiltered
    assert notice(none_known, "unknown-source")["details"] == {"values": ["unknown.example", "other.example"]}  # type: ignore[index]
    for bad in (",".join(f"s{i}.example" for i in range(26)), "src_nope", "not a domain", "beta.example,"):
        body = assert_problem(world.get(q="harbor", sources=bad), "invalid-request")
        assert {p["name"] for p in body["invalid_params"]} <= {"sources", "sources.25"} | {
            f"sources.{i}" for i in range(26)
        }


def _outlet(edge: dict[str, Any]) -> str:
    return str(edge["node"]["source"]["source_id"])


def test_exclude_sources_drops_an_outlet_even_its_best_match_and_reports_unknown_values(world: World) -> None:
    best = world.get(q="harbor ferry schedule harbor ferry exact", retrieval="lexical").json()
    assert ids(best)[0] == world.docs["b0"]  # beta's story ranks first
    body = world.get(
        q="harbor ferry schedule harbor ferry exact", retrieval="lexical", exclude_sources="beta.example,nobody.example"
    ).json()
    assert world.docs["b0"] not in ids(body) and f"src_{world.beta}" not in {_outlet(e) for e in body["edges"]}
    assert notice(body, "unknown-source")["path"] == "exclude_sources"  # type: ignore[index]
    assert notice(body, "unknown-source")["details"] == {"values": ["nobody.example"]}  # type: ignore[index]


def test_a_filtered_out_document_never_appears_even_when_it_would_rank_first(world: World) -> None:
    q = "harbor ferry schedule harbor ferry exact"
    assert ids(world.get(q=q, retrieval="lexical").json())[0] == world.docs["b0"]
    for params in (
        {"sources": "alpha.example"},
        {"published_before": (world.now - timedelta(hours=4)).isoformat()},
        {"published_after": (world.now - timedelta(hours=2, minutes=30)).isoformat()},
    ):
        for mode in ("hybrid", "lexical", "semantic"):
            got = ids(world.get(q=q, retrieval=mode, first=25, **params).json())
            assert world.docs["b0"] not in got, (params, mode)


def test_sort_newest_reorders_the_frozen_relevance_set_by_date(world: World) -> None:
    relevance = world.get(q="harbor ferry schedule", first=25).json()
    newest = world.get(q="harbor ferry schedule", sort="newest", first=25).json()
    assert newest["search"]["sort"] == "newest" and set(ids(newest)) == set(ids(relevance))
    dates = [e["node"]["published_at"] for e in newest["edges"]]
    assert dates == sorted(dates, reverse=True)
    assert [e["node"]["rank"] for e in newest["edges"]] == list(range(1, len(dates) + 1))
    scores = {_doc_id(e): e["node"]["score"] for e in relevance["edges"]}
    assert all(e["node"]["score"] == scores[_doc_id(e)] for e in newest["edges"])  # each keeps its relevance score


def test_collapse_syndicated_shows_one_representative_or_every_copy(world: World) -> None:
    collapsed = world.get(q="harbor ferry schedule", first=25).json()
    got = ids(collapsed)
    assert world.docs["b0"] in got and world.docs["g0"] not in got
    card = next(e["node"] for e in collapsed["edges"] if _doc_id(e) == world.docs["b0"])
    assert card["syndication"]["copy_count"] == 2
    every = ids(world.get(q="harbor ferry schedule", collapse_syndicated="false", first=25).json())
    assert world.docs["b0"] in every and world.docs["g0"] in every
    assert [p["name"] for p in assert_problem(world.get(q="x", collapse_syndicated="yes"), "invalid-request")[
        "invalid_params"]] == ["collapse_syndicated"]  # fmt: skip


def test_first_defaults_to_10_and_holds_1_to_25(world: World) -> None:
    assert len(world.get(q="harbor ferry").json()["edges"]) == 10
    assert len(world.get(q="harbor ferry", first=1).json()["edges"]) == 1
    every = world.get(q="harbor ferry", first=25, retrieval="lexical").json()  # 14 + b0 (g0 collapsed) + b_old
    assert len(every["edges"]) == 16 and every["search"]["total_results"] == 16
    for bad in (0, 26, "ten"):
        assert_problem(world.get(q="harbor ferry", first=bad), "invalid-request")


def test_after_pages_forward_with_the_original_ranks_and_first_may_change(world: World) -> None:
    page1 = world.get(q="harbor ferry", first=5).json()
    assert page1["page_info"] == {
        "has_next_page": True, "has_previous_page": False,
        "start_cursor": page1["edges"][0]["cursor"], "end_cursor": page1["edges"][-1]["cursor"],
    }  # fmt: skip
    page2 = world.get(q="harbor ferry", first=8, after=page1["page_info"]["end_cursor"]).json()
    assert [e["node"]["rank"] for e in page2["edges"]] == list(range(6, 14))
    assert page2["page_info"]["has_previous_page"] is True
    assert page2["read_model_watermark"] == page1["read_model_watermark"]
    assert page2["search"] == page1["search"]
    last = world.get(q="harbor ferry", first=25, after=page2["page_info"]["end_cursor"]).json()
    total = page1["search"]["total_results"]
    assert [e["node"]["rank"] for e in last["edges"]] == list(range(14, total + 1)) and total >= 16
    assert last["page_info"]["has_next_page"] is False
    ranked = [*page1["edges"], *page2["edges"], *last["edges"]]
    scores = [e["node"]["score"] for e in ranked]
    assert scores == sorted(scores, reverse=True) and all(0 < s <= 1 for s in scores)


def test_zero_results_is_200_with_an_empty_frozen_set(world: World) -> None:
    response = world.get(q="zeppelin quarantine", retrieval="lexical")
    assert response.status_code == 200
    body = response.json()
    assert body["edges"] == [] and body["search"]["total_results"] == 0
    assert body["page_info"] == {"has_next_page": False, "has_previous_page": False, "start_cursor": None,
                                 "end_cursor": None}  # fmt: skip
    with world.db.connect() as conn:
        assert conn.execute("SELECT cardinality(document_ids) FROM search_sets").fetchall() == [(0,)]


def test_the_response_carries_freshness_the_watermark_and_the_set_lifetime(world: World) -> None:
    body = world.get(q="harbor ferry").json()
    with world.db.connect() as conn:
        seq = scalar(conn, "SELECT seq FROM ingest_clock")
        [row] = rows_of(conn, "SELECT created_at, expires_at, watermark, retrieval::text FROM search_sets")
    assert body["read_model_watermark"] == seq == row[2]
    assert row[1] - row[0] == timedelta(minutes=30)  # search_set_lifetime_s = 1800
    assert body["search"]["expires_at"] == (NOW + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert set(body["freshness"]) == {"ingested_through", "window_start"}
    assert body["search"]["retrieval"] == row[3]


# ---- AC-2, AC-5: cursors (REQ-C1-23, REQ-C2-17, REQ-D2-10, REQ-B1-08) ---------------------------------------


def _page2(world: World, cursor: str, **params: Any) -> Any:
    return world.get(**{"q": "harbor ferry", "first": 5, "after": cursor, **params})


def test_a_cursor_works_at_29_minutes_and_is_invalid_at_31(world: World) -> None:
    cursor = world.get(q="harbor ferry", first=5).json()["page_info"]["end_cursor"]
    world.clock.advance(timedelta(minutes=29))
    assert _page2(world, cursor).status_code == 200
    world.clock.advance(timedelta(minutes=2))
    assert_problem(_page2(world, cursor), "invalid-cursor")


def test_cursor_misuse_is_invalid_cursor(world: World) -> None:
    """REQ-B1-08 on EP-01: malformed, tampered, mismatched parameters, another account's, vanished, past the set, and
    a keyset cursor."""
    page1 = world.get(q="harbor ferry", first=5).json()
    cursor = page1["page_info"]["end_cursor"]
    decoded = FrozenCursor.decode(cursor)
    other_store = FixtureKeyStore()
    other_store.add(fixture_key(2), account_id=UUID("01900000-0000-7000-8000-00000000b002"))
    stranger = client(
        create_app(clock=FakeClock(NOW), keys=other_store, services=world.app.state.es.services), key=fixture_key(2)
    )
    misuse = {
        "malformed": _page2(world, "not-a-cursor"),
        "padded": _page2(world, cursor + "="),
        "truncated": _page2(world, cursor[:-4]),
        "tampered hash": _page2(world, FrozenCursor(decoded.set_id, 5, bytes(32)).encode()),
        "other q": _page2(world, cursor, q="harbor"),
        "other sort": _page2(world, cursor, sort="newest"),
        "other filter": _page2(world, cursor, sources="alpha.example"),
        "other account": stranger.get("/v1/search", params={"q": "harbor ferry", "first": 5, "after": cursor}),
        "past the set": _page2(world, FrozenCursor(decoded.set_id, 101, decoded.params_hash).encode()),
        "unknown set": _page2(world, FrozenCursor(UUID(int=decoded.set_id.int ^ 1), 5, decoded.params_hash).encode()),
        "keyset": _page2(world, KeysetCursor(1, ("x", "y"), decoded.params_hash).encode()),
    }
    for name, response in misuse.items():
        assert response.status_code == 400 and response.json()["type"].endswith("/invalid-cursor"), name
    assert _page2(world, cursor, first=2).status_code == 200  # first is not part of the hash
    run(_expire_all(world.db, world.clock.now() + timedelta(hours=1)))  # vanished (expire_short)
    assert_problem(_page2(world, cursor), "invalid-cursor")


async def _expire_all(db: Database, at: datetime) -> int:
    async with await connect(db.dsn_as("es_worker")) as conn:
        return await expire(conn, at)


def test_page_2_re_applies_a_later_removal_and_makes_no_voyage_call(world: World) -> None:
    """REQ-C2-17, REQ-C1-23; REQ-C2-11's page 2 of an earlier set and REQ-A3-04's cached hit that becomes a miss
    (discharged for M1.4): the frozen set is the cache; a removal after page 1 is a miss on page 2, a gap in rank."""
    page1 = world.get(q="harbor ferry", first=5).json()
    assert [e["node"]["rank"] for e in page1["edges"]] == [1, 2, 3, 4, 5]
    calls = len(world.embed.calls) + len(world.rerank.calls)
    with world.db.connect() as conn:
        frozen: list[UUID] = scalar(conn, "SELECT document_ids FROM search_sets")
    sixth, seventh = frozen[5], frozen[6]
    with world.db.connect() as conn:
        remove(conn, [sixth])
    page2 = world.get(q="harbor ferry", first=5, after=page1["page_info"]["end_cursor"]).json()
    assert sixth not in ids(page2) and ids(page2)[0] == seventh
    assert [e["node"]["rank"] for e in page2["edges"]] == [7, 8, 9, 10, 11]  # rank 6 is a gap; the page fills
    assert len(world.embed.calls) + len(world.rerank.calls) == calls  # zero Voyage calls on a later page


def test_a_removal_injected_after_retrieval_is_absent_from_pages_1_and_2(world: World, monkeypatch: Any) -> None:
    """REQ-C2-10, REQ-C1-07: a removal committed after the pipeline ranked (before step 10's hydration) leaves page 1;
    one after page 1 leaves page 2."""
    services = world.app.state.es.services
    original = services.pipeline.search
    removed: list[UUID] = []

    async def then_remove(request: Any) -> SearchResult:
        result = await original(request)
        removed.append(result.ids[0])
        async with await connect(world.db.dsn) as conn, conn.transaction():
            await conn.execute("UPDATE documents SET status = 'removed', removed_at = now() WHERE document_id = %s",
                               [result.ids[0]])  # fmt: skip
            await conn.execute("SELECT sync_search_rows(ARRAY[%s]::uuid[])", [result.ids[0]])
        return result  # type: ignore[no-any-return]

    monkeypatch.setattr(services.pipeline, "search", then_remove)
    page1 = world.get(q="harbor ferry", first=5).json()
    assert removed and removed[0] not in ids(page1) and page1["edges"][0]["node"]["rank"] == 2
    second = ids(page1)[-1]
    later = [d for d in world.docs.values() if d not in ids(page1) and d != removed[0]]
    with world.db.connect() as conn:
        remove(conn, later[:3])
    page2 = world.get(q="harbor ferry", first=5, after=page1["page_info"]["end_cursor"]).json()
    assert removed[0] not in ids(page2) and not set(later[:3]) & set(ids(page2)) and second not in ids(page2)


# ---- AC-9: REQ-A3-24's rerank and EP-01 notices, REQ-B1-22's EP-01 cases (discharged for M1.5) ---------------


@pytest.mark.parametrize("fault", ["timeout", "429", "5xx"])
def test_req_a3_24_and_req_b1_22_an_embedding_fault_serves_lexical_with_retrieval_degraded(
    world: World, fault: str
) -> None:
    world.embed.fail_next(fault)
    body = world.get(q="harbor ferry", sources="alpha.example").json()
    assert body["search"]["retrieval"] == "lexical"
    assert notice(body, "retrieval-degraded")["details"] == {"served": "lexical"}  # type: ignore[index]
    assert {_outlet(e) for e in body["edges"]} == {f"src_{world.alpha}"}  # filters never degrade


@pytest.mark.parametrize("fault", ["timeout", "5xx"])
def test_req_a3_24_and_req_b1_22_a_rerank_fault_serves_fused_order_with_rerank_skipped(
    world: World, fault: str
) -> None:
    world.rerank.fail_next(fault)
    body = world.get(q="harbor ferry", exclude_sources="beta.example").json()
    assert body["search"]["retrieval"] == "hybrid"
    assert notice(body, "rerank-skipped")["details"] == {"reason": "unavailable"}  # type: ignore[index]
    assert f"src_{world.beta}" not in {_outlet(e) for e in body["edges"]}
    page2 = world.get(q="harbor ferry", exclude_sources="beta.example", after=body["page_info"]["end_cursor"]).json()
    assert notice(page2, "rerank-skipped") == notice(body, "rerank-skipped")  # later pages repeat the set's notices


def test_req_b1_22_an_exhausted_budget_degrades_and_is_disclosed(world: World) -> None:
    world.get(q="harbor ferry")  # the first request creates today's budget rows (§5.11.1)
    embeds = len(world.embed.calls_to("embed"))
    with world.db.connect() as conn:  # no room left today: both Voyage stages yield
        conn.execute("UPDATE spend_budgets SET committed_micro_usd = cap_micro_usd WHERE budget = 'voyage_day'")
    body = world.get(q="harbor ferry report", sources="alpha.example").json()  # not in the query-embedding cache
    assert body["search"]["retrieval"] == "lexical"
    assert notice(body, "retrieval-degraded")["details"] == {"served": "lexical"}  # type: ignore[index]
    assert len(world.embed.calls_to("embed")) == embeds and {_outlet(e) for e in body["edges"]} == {
        f"src_{world.alpha}"
    }


def test_req_b1_22_no_mode_possible_is_503(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """The 503 logs its cause's class and step, never its text (M4c.7b: 51 statement timeouts had left no api line)."""

    async def broken(request: Any) -> SearchResult:
        from es.search.query_embedding import RetrievalUnavailableError

        raise RetrievalUnavailableError("OperationalError") from psycopg.errors.QueryCanceled("harbor ferry text")

    world.app.state.es.services.pipeline.search = broken
    with caplog.at_level(logging.ERROR, logger="es.api"):
        body = assert_problem(world.get(q="harbor ferry"), "service-unavailable")
    assert body["retry_after"] == 1
    lines = [r.getMessage() for r in caplog.records if r.name == "es.api"]
    assert lines == ["database unavailable on EP-01 retrieval: QueryCanceled"]
    assert "harbor" not in caplog.text


def test_the_voyage_calls_of_a_first_page_are_metered(world: World) -> None:
    world.get(q="harbor ferry")
    with world.db.connect() as conn:
        rows = conn.execute("SELECT feature::text, state::text FROM spend_calls ORDER BY feature").fetchall()
    assert rows == [("embed_query", "settled"), ("rerank", "settled")]


def test_step_13_sees_which_metering_variant_served_the_request(world: World) -> None:
    """§1.2.3: a first page is metered as ``search_daily``/``live_read``, a later page as ``read_daily``/``list_page``;
    the handler names the variant for step 13 (whose metering is M3.1's)."""
    seen: list[tuple[str, int]] = []

    async def settlement(ctx: AdmissionContext) -> None:
        seen.append((ctx.extras[METERING_VARIANT], ctx.extras["status"]))

    chain = AdmissionChain()
    chain.install(Step.SETTLEMENT, settlement)
    app = create_app(clock=FakeClock(NOW), keys=fixture_keys(), chain=chain, services=world.app.state.es.services)
    c = client(app)
    page1 = c.get("/v1/search", params={"q": "harbor ferry", "first": 5}).json()
    c.get("/v1/search", params={"q": "harbor ferry", "first": 5, "after": page1["page_info"]["end_cursor"]})
    assert seen == [("first_page", 200), ("later_page", 200)]
    rows = {m.variant: (m.quota, m.endpoint_class) for m in SEARCH_ENTRY.metering}
    assert rows == {"first_page": (Quota.SEARCH_DAILY, EndpointClass.LIVE_READ),
                    "later_page": (Quota.READ_DAILY, EndpointClass.LIST_PAGE)}  # fmt: skip


def _spent(world: World) -> list[tuple[str, str]]:
    with world.db.connect() as conn:
        return [tuple(r) for r in rows_of(conn, "SELECT feature::text, state::text FROM spend_calls ORDER BY feature")]


def test_the_voyage_calls_are_metered_when_step_10_fails(world: World, monkeypatch: Any) -> None:
    """The calls were billed before freezing: a database error in step 10 (503) still writes their spend rows."""

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise psycopg.OperationalError("statement timeout")

    monkeypatch.setattr(search_route, "freeze", broken)
    assert_problem(world.get(q="harbor ferry"), "service-unavailable")
    assert _spent(world) == [("embed_query", "settled"), ("rerank", "settled")]


@pytest.mark.parametrize("step", ["sources", "freeze", "later page"])
def test_each_503_of_the_route_logs_its_step_and_class_never_its_text(
    world: World, monkeypatch: Any, caplog: pytest.LogCaptureFixture, step: str
) -> None:
    """M4c.7b (ADR-093): the route's other three 503 paths log as the retrieval one does."""
    page1 = world.get(q="harbor ferry", first=2).json() if step == "later page" else None

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise psycopg.errors.QueryCanceled("harbor ferry text")

    target = {"sources": "resolve_sources", "freeze": "freeze", "later page": "lookup"}[step]
    monkeypatch.setattr(search_route, target, broken)
    params: dict[str, Any] = {"q": "harbor ferry"}
    if page1 is not None:
        params |= {"first": 2, "after": page1["page_info"]["end_cursor"]}
    with caplog.at_level(logging.ERROR, logger="es.api"):
        assert_problem(world.get(**params), "service-unavailable")
    lines = [r.getMessage() for r in caplog.records if r.name == "es.api"]
    assert lines == [f"database unavailable on EP-01 {step}: QueryCanceled"]
    assert "harbor" not in caplog.text


def test_the_query_embedding_is_metered_when_a_leg_fails_after_it(world: World, monkeypatch: Any) -> None:
    pipeline = world.app.state.es.services.pipeline

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise psycopg.OperationalError("leg failed")

    monkeypatch.setattr(pipeline, "_retrieve", broken)
    assert_problem(world.get(q="harbor ferry"), "service-unavailable")
    assert world.embed.calls_to("embed") and _spent(world) == [("embed_query", "settled")]


def test_an_out_of_scope_or_superseded_outlet_is_an_unknown_source(world: World) -> None:
    with world.db.connect() as conn:
        conn.execute("UPDATE outlets SET in_scope = false WHERE outlet_id = %s", [world.gamma])
    body = world.get(q="harbor ferry", sources=f"src_{world.gamma},beta.example").json()
    assert notice(body, "unknown-source")["details"] == {"values": [f"src_{world.gamma}"]}  # type: ignore[index]
    assert {_outlet(e) for e in body["edges"]} == {f"src_{world.beta}"}
