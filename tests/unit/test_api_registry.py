"""The single endpoint registry and its check (spec Part 01 §1.2.3, §11.5.1 row 1; REQ-B1-01, REQ-C6-22)."""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from es.api.app import create_app
from es.api.envelope import EnvelopeKind
from es.api.registry import (
    MCP_TOOLS,
    REGISTRY,
    EndpointClass,
    EndpointEntry,
    Metering,
    Quota,
    Scope,
    check_registry,
    entry_violations,
    openapi_members,
)
from es.api.routes.versions import ENTRY as EP_16
from tests.support.api import fixture_app, fixture_entries


def test_the_production_registry_is_consistent_three_ways() -> None:
    app = create_app()
    assert check_registry(app, REGISTRY, MCP_TOOLS) == []
    # Every entry: one route and one OpenAPI operation, both under the registry's operation id and members.
    operations = app.openapi()["paths"]
    for entry in REGISTRY:
        operation = operations[entry.path][entry.method.lower()]
        assert operation["operationId"] == entry.operation_id
        assert {k: operation[k] for k in openapi_members(entry)} == openapi_members(entry)


def test_ep_16_is_registered_as_the_catalog_row() -> None:
    # The registry grows ticket by ticket (ADR-011): EP-16 is one of its entries, and ids are unique and ascending.
    assert EP_16 in REGISTRY
    assert [e.endpoint_id for e in REGISTRY] == sorted({e.endpoint_id for e in REGISTRY})
    assert (EP_16.method, EP_16.path, EP_16.scope, EP_16.operation_id) == ("GET", "/v1/versions", None, "ep_16")
    assert [(m.quota, m.endpoint_class, m.units) for m in EP_16.metering] == [(None, EndpointClass.UNMETERED, 0)]


def test_a_catalog_entry_without_a_route_or_operation_fails() -> None:
    app = create_app()
    _, create, _read = fixture_entries()
    found = check_registry(app, (*REGISTRY, create), MCP_TOOLS)
    assert "EP-08: no route POST /v1/monitors with operation id ep_08" in found
    assert "EP-08: no OpenAPI operation ep_08 at POST /v1/monitors" in found


def test_a_v1_route_outside_the_registry_fails() -> None:
    app = create_app()

    async def rogue() -> dict[str, Any]:
        return {}

    app.add_api_route("/v1/rogue", rogue, methods=["GET"], operation_id="rogue")
    app.openapi_schema = None
    found = check_registry(app, REGISTRY, MCP_TOOLS)
    assert "a /v1 route outside the registry: GET /v1/rogue" in found
    assert "an OpenAPI operation outside the registry: GET /v1/rogue" in found


def test_an_mcp_tool_mapped_outside_the_catalog_fails() -> None:
    found = check_registry(create_app(), REGISTRY, {"search_news": 1})
    assert found == ["MCP tool search_news maps to EP-01, which is not in the registry"]
    named = replace(EP_16, mcp_tool="list_versions")  # an entry naming a tool the map lacks
    assert "EP-16: its MCP tool list_versions is not in the tool map" in check_registry(create_app(), (named,), {})


def test_the_operations_x_episteme_members_must_match_the_registry() -> None:
    app = create_app()
    schema = copy.deepcopy(app.openapi())
    schema["paths"]["/v1/versions"]["get"]["x-episteme-endpoint-class"] = "live_read"
    app.openapi_schema = schema
    assert check_registry(app, REGISTRY, MCP_TOOLS) == [
        "EP-16: the OpenAPI x-episteme members differ from the registry"
    ]


def test_a_registry_that_fails_its_check_does_not_start() -> None:
    with pytest.raises(RuntimeError, match="registered twice"):
        create_app(registry=(EP_16, EP_16))


def _entry(**changes: Any) -> EndpointEntry:
    _, create, _ = fixture_entries()
    return replace(create, **changes)


@pytest.mark.parametrize(
    ("changes", "violation"),
    [
        ({"endpoint_id": 19}, "endpoint ids are 1 to 18"),
        ({"path": "/v2/monitors"}, "path outside /v1"),
        ({"path": "/v1/rotateSecret"}, "breaks §1.2.2's naming"),
        ({"path": "/v1/monitors/{monitorId}"}, "breaks §1.2.2's naming"),
        ({"method": "DELETE"}, "deletes answer 204"),
        ({"success_status": 204}, "a response model exactly when"),
        ({"scope": None}, "no scope only for EP-16 and EP-17 (public) and EP-18 (per tool)"),
        ({"path": "/v1/monitors.json"}, None),
        ({"idempotent_post": False}, "idempotent_post is true for EP-05"),
        ({"metering": ()}, "no metering variant"),
        (
            {"metering": (Metering("x", Quota.READ_DAILY, EndpointClass.CACHED_READ),)},
            "no v1 endpoint uses cached_read",
        ),
        ({"path": "/v1/monitors/{monitor_id}"}, "path parameters ['monitor_id'] differ"),
    ],
)
def test_entry_rules(changes: dict[str, Any], violation: str | None) -> None:
    found = entry_violations(_entry(**changes))
    assert any(violation in v for v in found) if violation else found == []


@pytest.mark.parametrize("endpoint_id", range(1, 19))
def test_idempotent_post_is_exactly_section_1_2_3s_four(endpoint_id: int) -> None:
    expected = endpoint_id in (5, 6, 8, 14)  # §1.2.3, §1.8: EP-05, EP-06, EP-08, EP-14
    flagged = [v for v in entry_violations(_entry(endpoint_id=endpoint_id, idempotent_post=not expected))
               if "idempotent_post" in v]  # fmt: skip
    assert flagged, f"EP-{endpoint_id:02d} with idempotent_post={not expected} passed"


def test_a_public_entry_is_unmetered_without_scope_or_quota() -> None:
    priced = replace(EP_16, metering=(Metering("default", Quota.READ_DAILY, EndpointClass.LIVE_READ),))
    assert any("unmetered with no quota" in v for v in entry_violations(priced))
    scoped = replace(EP_16, scope=Scope.READ_DOCUMENTS, envelope=EnvelopeKind.SINGLE)
    assert any("no scope only for EP-16" in v for v in entry_violations(scoped))
    assert any(
        "the public envelope is EP-16's" in v for v in entry_violations(replace(EP_16, envelope=EnvelopeKind.SINGLE))
    )


def test_ep_17_and_ep_18_can_be_registered_and_ep_18_is_authenticated() -> None:
    ep_17 = replace(EP_16, endpoint_id=17, path="/v1/openapi.json")
    assert entry_violations(ep_17) == [] and ep_17.public
    _, create, _ = fixture_entries()
    ep_18 = replace(create, endpoint_id=18, path="/v1/mcp", scope=None, idempotent_post=False)
    assert entry_violations(ep_18) == []
    assert not ep_18.public  # no single scope, but every admission step runs (§1.2.3, §8.6 "MCP")
    assert openapi_members(ep_18)["x-episteme-scope"] == "per-tool"


def test_a_mount_under_v1_is_outside_the_registry() -> None:
    from starlette.applications import Starlette

    app = create_app()
    app.mount("/v1/hidden", Starlette())
    assert "a /v1 route outside the registry: * /v1/hidden" in check_registry(app, REGISTRY, MCP_TOOLS)


def test_variants_appear_in_the_operation_members() -> None:
    entry = _entry(metering=(Metering("first_page", Quota.SEARCH_DAILY, EndpointClass.LIVE_READ),
                             Metering("later_page", Quota.READ_DAILY, EndpointClass.LIST_PAGE)))  # fmt: skip
    assert openapi_members(entry) == {
        "x-episteme-scope": "write:monitors",
        "x-episteme-quota": {"first_page": "search_daily", "later_page": "read_daily"},
        "x-episteme-endpoint-class": {"first_page": "live_read", "later_page": "list_page"},
    }
    assert [m.units for m in entry.metering] == [2, 2]


def test_only_registry_entries_are_mounted_under_v1() -> None:
    app: FastAPI = fixture_app()
    paths = [(getattr(r, "path", ""), getattr(r, "methods", None) or ()) for r in app.routes]
    mounted = {(m, path) for path, methods in paths for m in methods if path.startswith("/v1")}
    assert mounted == {(e.method, e.path) for e in fixture_entries()}
    # FastAPI's own document routes are off: EP-17 serves OpenAPI (M1.1b).
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert TestClient(app).get(path).status_code == 404
