"""EP-07 ``GET /v1/sources`` through the application (M1.6b AC-4, AC-5; REQ-B1-29, REQ-B1-08).

Every request runs as an authenticated client through the admission chain and is checked against the application's
OpenAPI document (``tests.support.api.client``). The outlets are synthetic (``tests.db.rows.outlet``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from es.api.app import create_app
from es.api.cursors import FrozenCursor, KeysetCursor
from es.clock import FakeClock
from tests.db import rows
from tests.db.search_rows import Doc
from tests.db.test_search_pipeline import put
from tests.support.api import NOW, assert_problem, client, fixture_keys
from tests.support.database import Database
from tests.support.search import scalar, search_services

BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."

# (domain, scope, name): one outlet per scope; the names sort in the C collation (upper case before lower case).
OUTLETS = [
    ("capitol.example", "national", "Capitol Ledger"),
    ("agency.example", "government", "Agency Notices"),
    ("wire.example", "wire", "Bulletin Wire"),
    ("state.example", "state", "Delta State Courier"),
    ("town.example", "local", "town crier"),
]


@dataclass
class World:
    db: Database
    app: Any
    now: datetime
    outlets: dict[str, UUID]

    def get(self, **params: Any) -> Any:
        return client(self.app).get("/v1/sources", params=params)


def names(body: dict[str, Any]) -> list[str]:
    return [e["node"]["name"] for e in body["edges"]]


@pytest.fixture
def world(db: Database) -> World:
    with db.connect() as conn:
        now: datetime = scalar(conn, "SELECT now()")
        outlets: dict[str, UUID] = {}
        for domain, scope, name in OUTLETS:
            outlets[domain] = rows.outlet(conn, domain, scope)
            conn.execute("UPDATE outlets SET name = %s WHERE outlet_id = %s", [name, outlets[domain]])
        for i in range(3):
            put(conn, outlets["capitol.example"], [Doc(f"Harbor ferry report {i}", now - timedelta(days=i + 1), BODY)])
        # Not listed: out of scope, and an outlet left in an earlier registry version.
        outlets["gone.example"] = rows.outlet(conn, "gone.example")
        conn.execute("UPDATE outlets SET in_scope = false, name = 'Archive Gone' WHERE domain = 'gone.example'")
        outlets["stale.example"] = rows.outlet(conn, "stale.example")
        rows.registry_version(conn, 2)
        conn.execute("UPDATE outlets SET registry_version = 2 WHERE domain <> 'stale.example'")
        conn.execute("UPDATE outlets SET name = 'Aardvark Stale' WHERE domain = 'stale.example'")
        conn.execute("REFRESH MATERIALIZED VIEW outlet_window_stats")
    app = create_app(clock=FakeClock(NOW), keys=fixture_keys(), services=search_services(db.dsn))
    return World(db, app, now, outlets)


def test_the_list_holds_the_in_scope_outlets_of_the_current_registry_in_name_order(world: World) -> None:
    body = world.get().json()
    assert names(body) == ["Agency Notices", "Bulletin Wire", "Capitol Ledger", "Delta State Courier", "town crier"]
    assert body["page_info"]["has_next_page"] is False and body["page_info"]["has_previous_page"] is False
    with world.db.connect() as conn:
        assert body["read_model_watermark"] == conn.execute("SELECT seq FROM ingest_clock").fetchone()[0]  # type: ignore[index]


def test_a_source_carries_its_jurisdiction_counts_rights_and_provenance(world: World) -> None:
    nodes = {e["node"]["domain"]: e["node"] for e in world.get().json()["edges"]}
    capitol = world.outlets["capitol.example"]
    assert nodes["capitol.example"] == {
        "source_id": f"src_{capitol}", "source_key": "domain:capitol.example", "name": "Capitol Ledger",
        "domain": "capitol.example", "home_jurisdiction": {"country": "US", "level": "federal", "subdivision": None},
        "language": ["en"], "document_count": 3,
        "newest_published_at": nodes["capitol.example"]["newest_published_at"],
        "rights": {"ai_input": "allow"},
        "provenance": {"source_id": f"src_{capitol}", "source_version": None, "retrieved_at": None,
                       "derivation": "resolved", "method_kind": "human", "derived_from": [], "citation_verdict": None},
    }  # fmt: skip
    newest = datetime.fromisoformat(nodes["capitol.example"]["newest_published_at"])
    assert abs(newest - (world.now - timedelta(days=1))) < timedelta(seconds=1)
    levels = {d: n["home_jurisdiction"]["level"] for d, n in nodes.items()}
    assert levels == {"capitol.example": "federal", "agency.example": "federal", "wire.example": "federal",
                      "state.example": "state", "town.example": "local"}  # fmt: skip
    assert nodes["town.example"]["document_count"] == 0 and nodes["town.example"]["newest_published_at"] is None


@pytest.mark.parametrize(
    "change", ["rights_class = 'metadata_only'", "crawl_blocked = true", "summary_disabled = true"]
)
def test_ai_input_is_the_outlet_default(world: World, change: str) -> None:
    with world.db.connect() as conn:
        conn.execute(f"UPDATE outlets SET {change} WHERE domain = 'wire.example'")  # noqa: S608 -- test constants
    nodes = {e["node"]["domain"]: e["node"] for e in world.get().json()["edges"]}
    assert nodes["wire.example"]["rights"] == {"ai_input": "deny"}
    assert {d for d, n in nodes.items() if n["rights"]["ai_input"] == "deny"} == {"wire.example"}


def test_q_is_a_case_insensitive_substring_of_the_name_and_domain_is_exact(world: World) -> None:
    assert names(world.get(q="CRIER").json()) == ["town crier"]
    assert names(world.get(q="e").json()) == ["Agency Notices", "Bulletin Wire", "Capitol Ledger",
                                              "Delta State Courier", "town crier"]  # fmt: skip
    assert names(world.get(domain="Wire.Example").json()) == ["Bulletin Wire"]
    assert names(world.get(domain="apitol.example").json()) == []  # exact, never a suffix
    assert names(world.get(q="wire", domain="wire.example").json()) == ["Bulletin Wire"]
    assert names(world.get(q="ledger", domain="wire.example").json()) == []  # AND
    assert names(world.get(q="archive").json()) == [] and names(world.get(domain="stale.example").json()) == []


def test_invalid_parameters_are_refused(world: World) -> None:
    cases = {"q": ["", "x" * 101], "domain": ["not a domain", "-bad.example", "example"], "first": ["0", "101", "many"]}
    for name, values in cases.items():
        for value in values:
            body = assert_problem(world.get(**{name: value}), "invalid-request")
            assert [p["name"] for p in body["invalid_params"]] == [name], (name, value)
    assert_problem(world.get(source_id="src_x"), "invalid-request")


def test_keyset_pages_walk_the_list_once_and_first_may_change(world: World) -> None:
    seen: list[str] = []
    after: str | None = None
    for first in (2, 1, 2):
        params: dict[str, Any] = {"first": first} if after is None else {"first": first, "after": after}
        body = world.get(**params).json()
        assert len(body["edges"]) == first and body["page_info"]["has_previous_page"] is (after is not None)
        seen += names(body)
        after = body["page_info"]["end_cursor"]
    assert body["page_info"]["has_next_page"] is False
    assert seen == names(world.get().json())
    assert len(world.get(first=100).json()["edges"]) == 5


def test_a_page_is_consistent_with_an_insert_before_the_cursor(world: World) -> None:
    page1 = world.get(first=2).json()
    with world.db.connect() as conn:  # sorts before the cursor: the next page never repeats or skips
        rows.outlet(conn, "early.example")
        conn.execute("UPDATE outlets SET name = 'AAA Early', registry_version = 2 WHERE domain = 'early.example'")
    page2 = world.get(first=10, after=page1["page_info"]["end_cursor"]).json()
    assert names(page2) == ["Capitol Ledger", "Delta State Courier", "town crier"]


def test_cursor_misuse_is_invalid_cursor(world: World) -> None:
    """REQ-B1-08 on EP-07, and AC-5: a frozen cursor here, and this endpoint's cursor on EP-01, are refused."""
    page = world.get(first=2, q="e").json()
    cursor = page["page_info"]["end_cursor"]
    decoded = KeysetCursor.decode(cursor, endpoint_id=7, key_types=(str, str))
    misuse = {
        "malformed": world.get(first=2, q="e", after="garbage"),
        "truncated": world.get(first=2, q="e", after=cursor[:-3]),
        "other q": world.get(first=2, q="a", after=cursor),
        "other domain": world.get(first=2, q="e", domain="wire.example", after=cursor),
        "tampered hash": world.get(first=2, q="e", after=KeysetCursor(7, decoded.key, bytes(32)).encode()),
        "another endpoint": world.get(first=2, q="e", after=KeysetCursor(1, decoded.key, decoded.params_hash).encode()),
        "wrong key shape": world.get(first=2, q="e", after=KeysetCursor(7, ("x",), decoded.params_hash).encode()),
        "not a uuid": world.get(first=2, q="e", after=KeysetCursor(7, ("x", "y"), decoded.params_hash).encode()),
        "frozen": world.get(first=2, q="e", after=FrozenCursor(UUID(int=1), 2, decoded.params_hash).encode()),
        "on EP-01": client(world.app).get("/v1/search", params={"q": "harbor", "after": cursor}),
    }
    for name, response in misuse.items():
        assert response.status_code == 400 and response.json()["type"].endswith("/invalid-cursor"), name
    assert world.get(first=1, q="e", after=cursor).status_code == 200  # first is not bound


def test_there_is_no_source_profile_route(world: World) -> None:
    source_id = f"src_{world.outlets['capitol.example']}"
    response = client(world.app).get(f"/v1/sources/{source_id}")
    assert response.status_code == 404


def test_names_sort_without_regard_to_case_and_a_long_non_ascii_name_pages(world: World) -> None:
    with world.db.connect() as conn:
        rows.outlet(conn, "bay.example")
        long_name = "Échos " + "é" * 250
        rows.outlet(conn, "echos.example")
        conn.execute("UPDATE outlets SET name = 'bay Herald', registry_version = 2 WHERE domain = 'bay.example'")
        conn.execute("UPDATE outlets SET name = %s, registry_version = 2 WHERE domain = 'echos.example'", [long_name])
    every = names(world.get().json())
    assert every[:3] == ["Agency Notices", "bay Herald", "Bulletin Wire"]  # not every capital before any lower case
    walked: list[str] = []
    after: str | None = None
    while True:
        body = world.get(first=1, **({"after": after} if after else {})).json()
        walked += names(body)
        if not body["page_info"]["has_next_page"]:
            break
        after = body["page_info"]["end_cursor"]
        assert after is not None and len(after) <= 1024
    assert walked == every and long_name in walked
    long_edge = next(e for e in world.get(first=100).json()["edges"] if e["node"]["name"] == long_name)
    assert len(long_edge["cursor"]) <= 1024  # the cursor after the long name is accepted, wherever it sorts
    assert world.get(first=5, after=long_edge["cursor"]).status_code == 200
