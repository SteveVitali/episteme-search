"""§11.5.1 row 1: registry ↔ route ↔ OpenAPI operation ↔ MCP tool on the production registry (spec Part 01 §1.2.3;
REQ-B1-01, REQ-C6-22), on the post-processed document. Moved here from M1.1a's ``tests/unit/test_api_registry.py``;
the planted breaks of the check stay there.
"""

from __future__ import annotations

from es.api.app import create_app
from es.api.registry import MCP_TOOLS, OUTSIDE_OPENAPI, REGISTRY, EndpointClass, check_registry, openapi_members
from es.api.routes.openapi import ENTRY as EP_17


def test_the_production_registry_is_consistent_three_ways() -> None:
    app = create_app()
    assert check_registry(app, REGISTRY, MCP_TOOLS) == []
    # Every entry: one route and one OpenAPI operation, both under the registry's operation id and members; EP-18 has
    # its route and no operation (ADR-065).
    operations = app.openapi()["paths"]
    assert [e.endpoint_id for e in REGISTRY if e.path not in operations] == sorted(OUTSIDE_OPENAPI)
    for entry in (e for e in REGISTRY if e.endpoint_id not in OUTSIDE_OPENAPI):
        operation = operations[entry.path][entry.method.lower()]
        assert operation["operationId"] == entry.operation_id
        assert {k: operation[k] for k in openapi_members(entry)} == openapi_members(entry)


def test_ep_17_is_registered_as_the_catalog_row() -> None:
    assert EP_17 in REGISTRY
    assert (EP_17.method, EP_17.path, EP_17.scope, EP_17.operation_id) == ("GET", "/v1/openapi.json", None, "ep_17")
    assert EP_17.public and not EP_17.idempotent_post and EP_17.mcp_tool is None
    assert [(m.quota, m.endpoint_class, m.units) for m in EP_17.metering] == [(None, EndpointClass.UNMETERED, 0)]
