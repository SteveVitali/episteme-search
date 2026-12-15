"""EP-02 ``GET /v1/documents/{document_id}`` and EP-03 ``GET /v1/documents`` through the application (M2.1 AC2 to AC5,
AC8; REQ-B1-23, REQ-A3-30, REQ-B1-19; and, discharged for earlier owners, REQ-C3-11, REQ-B1-03, REQ-B1-44, REQ-B2-02,
REQ-B2-07, REQ-B2-19, REQ-F3-03).

Every request runs as an authenticated client through the whole admission chain and is checked against the
application's own OpenAPI document (``tests.support.api.client``); the corpus is ``tests.support.document_world``'s.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from es.api.app import create_app
from es.db.suppressions import Scope, Suppression, apply_suppression, lift_suppressions
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ingest.canon import canonicalize
from tests.db.jobs import connect
from tests.db.search_rows import Doc, remove
from tests.support.api import FixtureKeyStore, assert_problem, client, fixture_key
from tests.support.canary import set_policy_values
from tests.support.document_world import World, world_of
from tests.support.documents import FIXTURE_VERSIONS, alias, plant_summary, uuid_of, wire
from tests.support.pipeline import run
from tests.support.search import as_api, scalar

UNKNOWN = UUID("01900000-0000-7000-8000-0000000000ff")


@pytest.fixture
def world(db: Any) -> World:
    return world_of(db)


def notice(body: dict[str, Any], code: str) -> dict[str, Any] | None:
    return next((n for n in body["notices"] if n["code"] == code), None)


def nodes(response: Any) -> list[UUID]:
    assert response.status_code == 200, response.text
    return [uuid_of(e["node"]) for e in response.json()["edges"]]


def by_ids(world: World, *ids: UUID) -> Any:
    return world.get("/v1/documents", ids=",".join(wire(i) for i in ids))


# ---- AC2: §1.10.2 and §1.10.3 (REQ-B1-23) -------------------------------------------------------------------


def test_ep02_answers_the_document_with_the_watermark_and_freshness(world: World) -> None:
    response = world.get(f"/v1/documents/{wire(world.docs['a0'])}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"]["document_id"] == wire(world.docs["a0"])
    assert body["data"]["title"] == "Harbor ferry timetable change 0"
    assert body["read_model_watermark"] >= 1 and body["freshness"]["window_start"] is not None
    assert body["notices"] == []
    assert_problem(world.get(f"/v1/documents/{wire(UNKNOWN)}"), "not-found")
    assert_problem(world.get("/v1/documents/not-an-id"), "not-found")


def test_ep03_needs_exactly_one_of_url_and_ids(world: World) -> None:
    for params in ({}, {"url": "https://alpha.example/x", "ids": wire(world.docs["a0"])}):
        body = assert_problem(world.get("/v1/documents", **params), "invalid-request")
        assert {p["name"] for p in body["invalid_params"]} == {"url", "ids"}, params


def test_ep03_ids_hold_1_to_25_without_repeats(world: World) -> None:
    ids = [wire(UUID(int=UNKNOWN.int + n)) for n in range(26)]
    assert world.get("/v1/documents", ids=",".join(ids[:25])).status_code == 200
    for value in (",".join(ids), "", f"{ids[0]},{ids[0]}", "src_01900000-0000-7000-8000-000000000001"):
        body = assert_problem(world.get("/v1/documents", ids=value), "invalid-request")
        assert {p["name"].split(".")[0] for p in body["invalid_params"]} == {"ids"}, value  # ids, or ids.<n>


def test_ep03_answers_in_request_order_and_lists_ids_that_matched_nothing(world: World) -> None:
    a0, a3, pending = world.docs["a0"], world.docs["a3"], world.docs["d_pending"]
    response = by_ids(world, a3, UNKNOWN, a0, pending)
    assert nodes(response) == [a3, a0]
    body = response.json()
    found = notice(body, "ids-not-found")
    assert found is not None and found["path"] == "ids"
    assert found["details"] == {"ids": [wire(UNKNOWN), wire(pending)]}
    assert body["page_info"]["has_next_page"] is False and body["page_info"]["has_previous_page"] is False
    assert body["page_info"]["end_cursor"] == body["edges"][-1]["cursor"]
    assert notice(by_ids(world, a0).json(), "ids-not-found") is None


def test_ep03_refuses_paging_and_never_lists_the_corpus(world: World) -> None:
    ids = wire(world.docs["a0"])
    for params in ({"ids": ids, "first": "5"}, {"ids": ids, "after": "x"}, {"q": "harbor"}):
        body = assert_problem(world.get("/v1/documents", **params), "invalid-request")
        assert {p["name"] for p in body["invalid_params"]} >= set(params) - {"ids"}, params


def test_ep03_url_refuses_what_is_not_an_absolute_http_url(world: World) -> None:
    for value in ("alpha.example/x", "ftp://alpha.example/x", "https://", "https://a.example/" + "x" * 2048):
        body = assert_problem(world.get("/v1/documents", url=value), "invalid-request")
        assert [p["name"] for p in body["invalid_params"]] == ["url"], value


def test_req_c3_11_a_url_with_tracking_parameters_resolves_to_the_canonical_document(world: World) -> None:
    """REQ-C3-11's EP-03 clause (discharged): the request URL goes through ingest's own ``url_canon/1``."""
    canonical = canonicalize("https://harbor.example/news/ferry?id=4").url_key
    with world.db.connect() as conn:
        from tests.db.test_search_pipeline import put

        [doc] = put(conn, world.outlets["alpha"], [Doc("Harbor ferry", world.now, url_key=canonical)])
    tracked = "https://harbor.example/news/ferry?utm_source=feed&id=4&utm_medium=social#top"
    assert nodes(world.get("/v1/documents", url=tracked)) == [doc]
    assert nodes(world.get("/v1/documents", url="https://harbor.example/news/ferry?id=5")) == []
    response = world.get("/v1/documents", url="https://harbor.example/news/ferry?id=5")
    assert notice(response.json(), "ids-not-found") is None  # the notice is the ids form's


# ---- AC3: aliases ---------------------------------------------------------------------------------------------


def test_a_merged_id_resolves_to_its_survivor_with_document_merged_on_ep02_and_ep03(world: World) -> None:
    merged, survivor, other = UUID(int=UNKNOWN.int + 100), world.docs["a1"], world.docs["a2"]
    with world.db.connect() as conn:
        alias(conn, merged, survivor)
    one = world.get(f"/v1/documents/{wire(merged)}")
    assert one.status_code == 200 and one.json()["data"]["document_id"] == wire(survivor)
    found = notice(one.json(), "document-merged")
    assert found is not None and found["details"] == {"ids": [wire(merged)]} and found["path"] == "document_id"
    many = by_ids(world, merged, other, survivor)
    assert nodes(many) == [survivor, other]  # one node per document
    found = notice(many.json(), "document-merged")
    assert found is not None and found["details"] == {"ids": [wire(merged)]} and found["path"] == "ids"
    assert notice(many.json(), "ids-not-found") is None


def test_after_the_survivor_is_deleted_the_alias_cascades_and_the_old_id_is_404(world: World) -> None:
    merged, survivor = UUID(int=UNKNOWN.int + 101), world.docs["a4"]
    with world.db.connect() as conn:
        alias(conn, merged, survivor)
        remove(conn, [survivor])  # not listable: the alias is not followed
    gone = world.get(f"/v1/documents/{wire(merged)}")
    assert_problem(gone, "not-found")
    assert _shape(gone) == _shape(world.get(f"/v1/documents/{wire(UNKNOWN)}"))
    body = by_ids(world, merged).json()  # nothing tells it apart from an unknown id: no document-merged notice
    assert body["edges"] == [] and notice(body, "document-merged") is None
    assert notice(body, "ids-not-found")["details"] == {"ids": [wire(merged)]}  # type: ignore[index]
    with world.db.connect() as conn:
        conn.execute("DELETE FROM documents WHERE document_id = %s", [survivor])
        assert conn.execute("SELECT count(*) FROM document_aliases WHERE alias_id = %s", [merged]).fetchone() == (0,)
    assert_problem(world.get(f"/v1/documents/{wire(merged)}"), "not-found")
    body = by_ids(world, merged).json()
    assert body["edges"] == [] and notice(body, "document-merged") is None
    assert notice(body, "ids-not-found")["details"] == {"ids": [wire(merged)]}  # type: ignore[index]


# ---- AC4: provenance and the summary cache (REQ-A3-30) ----------------------------------------------------------


def _summary(world: World, key: str) -> tuple[Any, str]:
    data = world.get(f"/v1/documents/{wire(world.docs[key])}").json()["data"]
    [card] = [e["node"] for e in by_ids(world, world.docs[key]).json()["edges"]]
    assert (card["summary"], card["summary_status"]) == (data["summary"], data["summary_status"])
    return data["summary"], data["summary_status"]


def test_provenance_is_section_1_9_1_s_on_both_reads(world: World) -> None:
    data = world.get(f"/v1/documents/{wire(world.docs['a0'])}").json()["data"]
    [card] = [e["node"] for e in by_ids(world, world.docs["a0"]).json()["edges"]]
    for shown in (data, card):
        provenance = shown["provenance"]
        assert set(provenance) == {"source_id", "source_version", "retrieved_at", "derivation", "method_kind",
                                   "derived_from", "citation_verdict"}  # fmt: skip
        assert provenance["source_id"] == shown["source"]["source_id"]
        assert provenance["derivation"] == "extracted" and provenance["method_kind"] == "deterministic"
        assert provenance["source_version"] is None and provenance["derived_from"] == []
        assert provenance["citation_verdict"] is None
    assert data["provenance"]["retrieved_at"] == data["crawled_at"]  # the crawl clock (§1.5.2)


def test_a_valid_ready_row_renders_as_a_generated_llm_summary(world: World) -> None:
    with world.db.connect() as conn:
        plant_summary(conn, world.docs["a0"], text="Officials changed the ferry timetable.")
    summary, status = _summary(world, "a0")
    assert status == "available"
    assert summary["text"] == "Officials changed the ferry timetable." and summary["ai_generated"] is True
    assert summary["model"] == FIXTURE_VERSIONS.model
    provenance = summary["provenance"]
    assert provenance["derivation"] == "generated" and provenance["method_kind"] == "llm"
    assert provenance["derived_from"] == [{"logical_id": wire(world.docs["a0"])}]
    assert provenance["source_id"] is None
    similar = world.get(f"/v1/documents/{wire(world.docs['a1'])}/similar", first="25").json()["edges"]
    [hit] = [e["node"] for e in similar if uuid_of(e["node"]) == world.docs["a0"]]
    assert (hit["summary"], hit["summary_status"]) == (summary, "available")  # EP-04's cards read the same cache
    assert world.vendor_calls() == 0


@pytest.mark.parametrize(
    "row",
    [
        {},  # no row at all
        {"state": "unsummarizable"},
        {"state": "failed"},
        {"state": "generating"},
        {"versions": replace(FIXTURE_VERSIONS, model="older-model")},
        {"versions": replace(FIXTURE_VERSIONS, prompt_version=0)},
        {"versions": replace(FIXTURE_VERSIONS, guard_version=0)},
        {"source_sha256": b"\x00" * 32},
    ],
    ids=["none", "unsummarizable", "failed", "generating", "model", "prompt", "guard", "source"],
)
def test_without_a_valid_ready_row_the_summary_is_null_and_its_status_is_set(world: World, row: Any) -> None:
    if row:
        with world.db.connect() as conn:
            plant_summary(conn, world.docs["a0"], **row)
    assert _summary(world, "a0") == (None, "not_generated")


def test_no_read_calls_voyage_or_a_model(world: World) -> None:
    with world.db.connect() as conn:
        plant_summary(conn, world.docs["a0"])
    world.get(f"/v1/documents/{wire(world.docs['a0'])}")
    by_ids(world, *[world.docs[f"a{i}"] for i in range(5)])
    world.get("/v1/documents", url="https://search.example/1")
    assert world.vendor_calls() == 0


# ---- AC5 and AC8: suppression, pending, the window --------------------------------------------------------------


def _shape(response: Any) -> tuple[int, dict[str, Any], set[str]]:
    body = {k: v for k, v in response.json().items() if k not in {"request_id", "instance"}}
    return response.status_code, body, set(response.headers) - {"content-length"}


async def _suppress(dsn: str, document_id: UUID) -> UUID:
    request = Suppression(
        Scope.document(document_id), SuppressionEffect.REMOVE, SuppressionBasis.DMCA_NOTICE, "test-operator"
    )
    async with await connect(as_api(dsn)) as conn:
        return (await apply_suppression(conn, request)).suppression_id


async def _lift(dsn: str, suppression_id: UUID) -> None:
    async with await connect(as_api(dsn)) as conn:
        await lift_suppressions(conn, [suppression_id], actor="test-operator", reason="counter-notice")


def test_req_b2_19_a_suppressed_document_is_404_and_a_lift_brings_it_back(world: World) -> None:
    """REQ-B2-19 over HTTP (discharged; closes D-M1.7b-1): a ``remove`` suppression written by the audited writer makes
    the by-id read 404 like an id never stored, with nothing in the response that tells them apart; the lift brings it
    back with 200."""
    doc = world.docs["a5"]
    assert world.get(f"/v1/documents/{wire(doc)}").status_code == 200
    suppression = run(_suppress(world.db.dsn, doc))
    suppressed, unknown = world.get(f"/v1/documents/{wire(doc)}"), world.get(f"/v1/documents/{wire(UNKNOWN)}")
    assert_problem(suppressed, "not-found")
    assert _shape(suppressed) == _shape(unknown)
    similar = (world.get(f"/v1/documents/{wire(doc)}/similar"), world.get(f"/v1/documents/{wire(UNKNOWN)}/similar"))
    assert _shape(similar[0]) == _shape(similar[1])
    listed, never = by_ids(world, doc), by_ids(world, UNKNOWN)
    assert listed.json()["edges"] == never.json()["edges"] == []
    run(_lift(world.db.dsn, suppression))
    assert world.get(f"/v1/documents/{wire(doc)}").status_code == 200
    assert nodes(by_ids(world, doc)) == [doc]


@settings(max_examples=6, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(chosen=st.sets(st.integers(min_value=0, max_value=7), max_size=4))
def test_req_b2_19_property_no_document_read_shows_a_suppressed_document(world: World, chosen: set[int]) -> None:
    """REQ-B2-19's property over the document and similar paths: for any set of suppressed documents, EP-02 and an
    EP-04 anchored on one answer 404, EP-03 lists none of them, and EP-04 from a live anchor returns none of them."""
    docs = [world.docs[f"a{i}"] for i in range(8)]
    lifts = [run(_suppress(world.db.dsn, docs[i])) for i in sorted(chosen)]
    try:
        gone = {docs[i] for i in chosen}
        for doc in docs:
            status = world.get(f"/v1/documents/{wire(doc)}").status_code
            similar = world.get(f"/v1/documents/{wire(doc)}/similar").status_code
            assert (status, similar) == ((404, 404) if doc in gone else (200, 200)), doc
        assert set(nodes(by_ids(world, *docs))) == set(docs) - gone
        similar = world.get(f"/v1/documents/{wire(world.docs['a11'])}/similar", first="25")
        assert gone.isdisjoint(nodes(similar))
    finally:
        for suppression in lifts:
            run(_lift(world.db.dsn, suppression))


def test_req_b2_07_a_pending_document_answers_like_an_unknown_id(world: World) -> None:
    """REQ-B2-07 (discharged): stored but never published, the document is 404 on EP-02 and EP-04 and missing from
    EP-03 exactly as an id never stored."""
    pending = world.docs["d_pending"]
    for path in ("/v1/documents/{}", "/v1/documents/{}/similar"):
        assert _shape(world.get(path.format(wire(pending)))) == _shape(world.get(path.format(wire(UNKNOWN))))
    shown = by_ids(world, pending).json()
    assert shown["edges"] == [] and notice(shown, "ids-not-found")["details"] == {"ids": [wire(pending)]}  # type: ignore[index]


def test_req_f3_03_at_window_days_60_59_days_is_readable_and_61_is_not(world: World) -> None:
    """REQ-F3-03 (discharged) on EP-02, EP-03 and EP-04."""
    from tests.db.test_search_pipeline import put

    with world.db.connect() as conn:
        inside, outside = put(conn, world.outlets["alpha"], [
            Doc("Harbor ferry timetable change inside", world.now - timedelta(days=59)),
            Doc("Harbor ferry timetable change outside", world.now - timedelta(days=61)),
        ])  # fmt: skip
    run(set_policy_values(world.db.dsn, {"window_days": 60}))
    assert world.get(f"/v1/documents/{wire(inside)}").status_code == 200
    assert world.get(f"/v1/documents/{wire(inside)}/similar").status_code == 200
    assert_problem(world.get(f"/v1/documents/{wire(outside)}"), "not-found")
    assert_problem(world.get(f"/v1/documents/{wire(outside)}/similar"), "not-found")
    assert nodes(by_ids(world, inside, outside)) == [inside]
    similar = nodes(world.get(f"/v1/documents/{wire(world.docs['a0'])}/similar", first="25"))
    assert inside in similar and outside not in similar


def test_req_b1_19_a_document_removed_after_page_1_is_absent_from_page_2_and_ep02_is_404(world: World) -> None:
    """REQ-B1-19's M2 clause: EP-04's page 2 re-applies a removal made after page 1; EP-02 answers 404 for it."""
    anchor = wire(world.docs["a0"])
    page1 = world.get(f"/v1/documents/{anchor}/similar", first="3").json()
    with world.db.connect() as conn:
        frozen: list[UUID] = scalar(conn, "SELECT document_ids FROM search_sets")
        remove(conn, [frozen[3]])
    page2 = world.get(f"/v1/documents/{anchor}/similar", first="3", after=page1["page_info"]["end_cursor"])
    assert frozen[3] not in nodes(page2) and nodes(page2)[0] == frozen[4]
    assert_problem(world.get(f"/v1/documents/{wire(frozen[3])}"), "not-found")


# ---- AC8: scope, suspension, the BODY canary ---------------------------------------------------------------------

PATHS = ("/v1/documents/{}", "/v1/documents?ids={}", "/v1/documents/{}/similar")


@pytest.mark.parametrize("path", PATHS, ids=["EP-02", "EP-03", "EP-04"])
def test_req_b1_03_and_req_b1_44_scope_and_suspension_are_refused(world: World, path: str) -> None:
    """REQ-B1-03's scope rows and REQ-B1-44's suspended account (discharged) on each document endpoint."""
    target = path.format(wire(world.docs["a0"]))
    store = FixtureKeyStore()
    store.add(fixture_key(1), scopes=frozenset({"ask:query", "read:usage"}))
    store.add(fixture_key(2), account_status="suspended")
    store.add(fixture_key(3), scopes=frozenset({"read:documents"}))
    app = create_app(clock=world.clock, keys=store, services=world.app.state.es.services)
    body = assert_problem(client(app, key=fixture_key(1)).get(target), "insufficient-scope")
    assert body["required_scope"] == "read:documents"
    assert_problem(client(app, key=fixture_key(2)).get(target), "account-suspended")
    assert client(app, key=fixture_key(3)).get(target).status_code == 200


def test_req_b2_02_the_body_canary_is_in_no_response_or_log(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """REQ-B2-02 (discharged) on EP-02, EP-03 and EP-04: a document whose body holds a canary word."""
    from tests.db.test_search_pipeline import put

    caplog.set_level(logging.DEBUG)
    word = "zqxcanarybodyword"
    body = f"Officials met on Monday about the harbor ferry timetable {word} and residents spoke for an hour."
    with world.db.connect() as conn:
        [doc] = put(conn, world.outlets["alpha"], [Doc("Harbor ferry timetable change canary", world.now, body)])
    responses = [world.get(p.split("?")[0].format(wire(doc)), **({"ids": wire(doc)} if "?" in p else {}))
                 for p in PATHS]  # fmt: skip
    assert [r.status_code for r in responses] == [200, 200, 200]
    for response in responses:
        assert word not in response.text and word not in " ".join(response.headers.values())
    assert word not in caplog.text
