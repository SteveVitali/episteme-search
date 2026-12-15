"""EP-04 ``GET /v1/documents/{document_id}/similar`` through the application (M2.1 AC6, AC7; REQ-B1-24, REQ-C2-18).

The corpus is ``tests.support.document_world``'s; every test ends by checking that FakeVoyage recorded no embedding
and no rerank call (I-13: the similar path reaches no Voyage client and no model).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

import es.search.similar as similar_module
from es.api.cursors import FrozenCursor, KeysetCursor
from es.search.dense import scan_sql
from es.search.lexical import LexicalFilters
from es.search.similar import similar_predicates
from tests.db.search_rows import remove
from tests.support.api import assert_problem
from tests.support.document_world import World, world_of
from tests.support.documents import alias, uuid_of, wire
from tests.support.search import scalar

UNKNOWN = UUID("01900000-0000-7000-8000-0000000000fe")


@pytest.fixture
def world(db: Any) -> Iterator[World]:
    world = world_of(db)
    yield world
    assert world.vendor_calls() == 0  # REQ-B1-24: zero Voyage calls across every EP-04 test


def similar(world: World, key: str | UUID, **params: Any) -> Any:
    document_id = world.docs[key] if isinstance(key, str) else key
    return world.get(f"/v1/documents/{wire(document_id)}/similar", **params)


def ids(response: Any) -> list[UUID]:
    assert response.status_code == 200, response.text
    return [uuid_of(e["node"]) for e in response.json()["edges"]]


def notice(body: dict[str, Any], code: str) -> dict[str, Any] | None:
    return next((n for n in body["notices"] if n["code"] == code), None)


# ---- AC6: §1.10.4's shape and its refusals (REQ-B1-24) ------------------------------------------------------------


def test_the_shape_is_section_1_10_4_s(world: World) -> None:
    response = similar(world, "a0", first="5")
    body = response.json()
    assert len(body["edges"]) == 5
    assert [e["node"]["rank"] for e in body["edges"]] == [1, 2, 3, 4, 5]
    assert body["similar"]["document_id"] == wire(world.docs["a0"])
    assert 5 < body["similar"]["total_results"] <= 100
    assert body["page_info"]["has_next_page"] is True and body["page_info"]["has_previous_page"] is False
    assert body["freshness"]["window_start"] is not None and body["read_model_watermark"] >= 1
    assert all("summary_status" in e["node"] and "provenance" in e["node"] for e in body["edges"])


def test_unknown_removed_and_unlisted_anchors_are_404(world: World) -> None:
    with world.db.connect() as conn:
        remove(conn, [world.docs["a9"]])
    for anchor in (UNKNOWN, world.docs["a9"], world.docs["d_pending"]):
        assert_problem(similar(world, anchor), "not-found")
    assert_problem(world.get("/v1/documents/doc_x/similar"), "not-found")


def test_an_anchor_without_a_vector_is_409_no_embedding(world: World) -> None:
    body = assert_problem(similar(world, "g_bare"), "similar-not-available")
    assert body["reason"] == "no_embedding" and "retry_after" not in body


def test_an_unknown_parameter_is_refused_collapse_syndicated_included(world: World) -> None:
    for params in ({"collapse_syndicated": "false"}, {"q": "harbor"}, {"retrieval": "lexical"}, {"sort": "newest"}):
        body = assert_problem(similar(world, "a0", **params), "invalid-request")
        assert [p["name"] for p in body["invalid_params"]] == list(params), params


def test_paging_parameters_follow_ep01_s_rules(world: World) -> None:
    for first in ("0", "26", "x"):
        assert_problem(similar(world, "a0", first=first), "invalid-request")
    later = similar(world, "a0", published_after="2026-01-02", published_before="2026-01-01")
    assert_problem(later, "invalid-request")


def test_cursor_misuse_is_invalid_cursor(world: World) -> None:
    page1 = similar(world, "a0", first="3").json()
    cursor = page1["page_info"]["end_cursor"]
    decoded = FrozenCursor.decode(cursor)
    misuse = {
        "malformed": similar(world, "a0", first="3", after="not-a-cursor"),
        "tampered hash": similar(world, "a0", after=FrozenCursor(decoded.set_id, 3, bytes(32)).encode()),
        "other anchor": similar(world, "a1", first="3", after=cursor),
        "other filter": similar(world, "a0", first="3", after=cursor, sources="alpha.example"),
        "past the set": similar(world, "a0", after=FrozenCursor(decoded.set_id, 101, decoded.params_hash).encode()),
        "keyset": similar(world, "a0", after=KeysetCursor(4, ("x",), decoded.params_hash).encode()),
        "a search cursor": similar(world, "a0", after=_search_cursor(world)),
    }
    for name, response in misuse.items():
        assert response.status_code == 400, (name, response.text)
        assert_problem(response, "invalid-cursor")
    assert similar(world, "a0", first="2", after=cursor).status_code == 200  # first is not part of the hash


def _search_cursor(world: World) -> str:
    """An EP-01 cursor (another kind of set) on the same account."""
    cursor: str = world.get("/v1/search", q="harbor ferry", first="3", retrieval="lexical").json()["page_info"][
        "end_cursor"
    ]
    return cursor


def test_a_cursor_works_at_29_minutes_and_is_invalid_at_31(world: World) -> None:
    cursor = similar(world, "a0", first="3").json()["page_info"]["end_cursor"]
    world.clock.advance(timedelta(minutes=29))
    assert similar(world, "a0", first="3", after=cursor).status_code == 200
    world.clock.advance(timedelta(minutes=2))
    assert_problem(similar(world, "a0", first="3", after=cursor), "invalid-cursor")


# ---- AC7: §5.8's rules (REQ-C2-18) --------------------------------------------------------------------------------


def test_the_anchors_group_never_appears_and_other_groups_show_one_representative(world: World) -> None:
    found = ids(similar(world, "g0", first="25"))
    assert world.docs["g0"] not in found and world.docs["b0"] not in found  # the anchor and its group's copies
    assert world.docs["b1"] in found and world.docs["g1"] not in found  # another group: its canonical stands for it
    found = ids(similar(world, "b0", first="25"))
    assert world.docs["b0"] not in found and world.docs["g0"] not in found


def test_an_ungrouped_anchor_finds_ungrouped_documents_and_never_itself(world: World) -> None:
    found = ids(similar(world, "a0", first="25"))
    assert world.docs["a0"] not in found
    assert {world.docs[f"a{i}"] for i in range(1, 12)} <= set(found)
    assert len(found) == len(set(found))


def test_score_is_the_cosine_to_4_places_within_0_and_1(world: World) -> None:
    edges = similar(world, "a0", first="25").json()["edges"]
    scores = [e["node"]["score"] for e in edges]
    assert all(0 < s <= 1 and round(s, 4) == s for s in scores)
    assert scores == sorted(scores, reverse=True)
    with world.db.connect() as conn:
        for edge in edges:
            hit = uuid_of(edge["node"])
            if hit in (world.docs["b0"], world.docs["b1"]):
                continue  # a group's score is its best member's cosine
            row = conn.execute(
                "SELECT 1 - (a.emb <=> b.emb) FROM doc_embeddings a, doc_embeddings b "
                "WHERE a.document_id = %s AND b.document_id = %s",
                [world.docs["a0"], hit],
            ).fetchone()
            assert row is not None and abs(float(row[0]) - edge["node"]["score"]) <= 0.00005, hit  # type: ignore[arg-type]


def test_filters_and_the_window_hold_before_the_top_k_cut(world: World) -> None:
    """I-2: a filter narrows the scan, so a document ranked past the cut without it still comes back."""
    only_beta = ids(similar(world, "a0", sources="beta.example", first="25"))
    assert set(only_beta) == {world.docs["b0"], world.docs["b1"], world.docs["b_old"]}
    unfiltered = ids(similar(world, "a0", first="25"))
    no_alpha = ids(similar(world, "a0", exclude_sources="alpha.example", first="25"))
    assert not {world.docs[f"a{i}"] for i in range(12)} & set(no_alpha)
    assert set(no_alpha) == set(unfiltered) - {world.docs[f"a{i}"] for i in range(12)}
    after = (world.now - timedelta(days=5)).date().isoformat()
    assert world.docs["b_old"] not in ids(similar(world, "a0", published_after=after, first="25"))
    body = similar(world, "a0", sources="nowhere.example").json()
    assert notice(body, "unknown-source") is not None and body["edges"] == []


def test_later_pages_read_the_frozen_set_and_re_apply_removals(world: World) -> None:
    page1 = similar(world, "a0", first="4").json()
    with world.db.connect() as conn:
        frozen: list[UUID] = scalar(conn, "SELECT document_ids FROM search_sets")
        kind, anchor = conn.execute("SELECT kind, anchor_id FROM search_sets").fetchone()  # type: ignore[misc]
    assert (kind, anchor) == ("similar", world.docs["a0"])
    assert ids_of(page1) == frozen[:4]
    with world.db.connect() as conn:
        remove(conn, [frozen[4]])
    page2 = similar(world, "a0", first="4", after=page1["page_info"]["end_cursor"]).json()
    assert ids_of(page2) == frozen[5:9]
    assert [e["node"]["rank"] for e in page2["edges"]] == [6, 7, 8, 9]  # rank 5 is a gap; the page fills
    with world.db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM search_sets").fetchone() == (1,)  # no second set: no scan


def test_a_later_page_runs_no_scan(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-C2-18: steps 1 to 3 run once, on the first page; a later page only reads the frozen set."""
    page1 = similar(world, "a0", first="3").json()

    async def no_scan(*_: Any, **__: Any) -> Any:
        raise AssertionError("a later page ran §5.8's scan")

    monkeypatch.setattr(similar_module.SimilarDocuments, "find", no_scan)
    monkeypatch.setattr(similar_module, "scan_sql", no_scan)
    page2 = similar(world, "a0", first="3", after=page1["page_info"]["end_cursor"])
    assert page2.status_code == 200 and [e["node"]["rank"] for e in page2.json()["edges"]] == [4, 5, 6]


def test_the_similar_predicates_sit_inside_the_scan_before_its_limit() -> None:
    """I-2: the anchor, its group and every request filter are predicates of the inner query, before ``LIMIT C``."""
    filters = LexicalFilters(datetime(2026, 1, 1, tzinfo=UTC), sources=(UNKNOWN,), exclude_sources=(UNKNOWN,))
    for grouped in (True, False):
        sql = scan_sql(filters, similar_predicates(grouped))
        inner_limit = sql.index("LIMIT %(c)s")
        for predicate in ("document_id <> %(self)s", "outlet_id = ANY (%(src)s", "published_at >= %(lo)s"):
            assert -1 < sql.index(predicate) < inner_limit, (grouped, predicate)
        group = sql.find("syndication_group_id IS DISTINCT FROM %(group)s")
        assert (-1 < group < inner_limit) if grouped else group == -1


def test_ep04_uses_the_services_dense_settings(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    real = similar_module.SimilarDocuments.__init__

    def spy(self: Any, connections: Any, settings: Any = None) -> None:
        seen.append(settings)
        real(self, connections, settings)

    monkeypatch.setattr(similar_module.SimilarDocuments, "__init__", spy)
    assert similar(world, "a0").status_code == 200
    assert seen == [world.app.state.es.services.pipeline.settings.dense]


def ids_of(body: dict[str, Any]) -> list[UUID]:
    return [uuid_of(e["node"]) for e in body["edges"]]


def test_a_merged_anchor_resolves_to_its_survivor_with_document_merged(world: World) -> None:
    merged = UUID(int=UNKNOWN.int + 7)
    with world.db.connect() as conn:
        alias(conn, merged, world.docs["a0"])
    first = similar(world, merged, first="3")
    body = first.json()
    assert body["similar"]["document_id"] == wire(world.docs["a0"])
    found = notice(body, "document-merged")
    assert found is not None and found["details"] == {"ids": [wire(merged)]} and found["path"] == "document_id"
    assert ids(first) == ids(similar(world, "a0", first="3"))
    page2 = similar(world, merged, first="3", after=body["page_info"]["end_cursor"])
    assert page2.status_code == 200 and world.docs["a0"] not in ids(page2)
    assert_problem(similar(world, "a0", first="3", after=body["page_info"]["end_cursor"]), "invalid-cursor")
