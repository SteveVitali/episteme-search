"""MCP resources (Part 07 §7.10 "Resources", Part 01 §1.14; REQ-C5-31, REQ-B1-41, REQ-B1-39; M4a.6).

One template, ``episteme://v1/documents/{document_id}`` (``application/json``), read through EP-02 with endpoint 2,
``read_daily`` and ``surface = mcp``; ``resources/list`` is empty; a problem on ``resources/read`` is a JSON-RPC error
with the problem in ``data``, ``-32602`` for a 400, 403 or 404 and ``-32603`` otherwise. The world is
``tests/db/test_metering.py``'s (keys minted by the product, the ledger on ``es_api`` connections).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import mcp_types as types
import pytest
from mcp.shared.exceptions import MCPError

from es.mcp.facade import DOCUMENT_TEMPLATE
from tests.db.test_mcp_facade import _LEDGER, _normalised, _roomy, _twin_rows
from tests.db.test_metering import World, events, world
from tests.support.api import client
from tests.support.documents import FIXTURE_DOCUMENT
from tests.support.mcp import mcp_session

_ = world


def _uri(document_id: str) -> str:
    return DOCUMENT_TEMPLATE.replace("{document_id}", document_id)


async def _read(app: Any, key: str, uri: str, mode: str = "auto") -> types.ReadResourceResult | MCPError:
    async with mcp_session(app, key, mode=mode) as session:
        try:
            return await session.read_resource(uri)
        except MCPError as refused:  # caught here, not through the session's task group
            return refused


def _refused(app: Any, key: str, uri: str) -> MCPError:
    refused = anyio.run(_read, app, key, uri)
    assert isinstance(refused, MCPError), refused
    return refused


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_the_one_template_is_listed_and_no_resource(world: World, mode: str) -> None:
    async def body() -> tuple[Any, Any, Any]:
        async with mcp_session(world.app, world.keys[0], mode=mode) as session:
            return await session.list_resource_templates(), await session.list_resources(), session

    templates, resources, _session = anyio.run(body)
    [template] = templates.resource_templates
    assert (template.uri_template, template.mime_type) == ("episteme://v1/documents/{document_id}", "application/json")
    assert resources.resources == []


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_a_read_is_ep02s_body_and_its_ledger_row(world: World, tmp_path: Path, mode: str) -> None:
    """REQ-B1-41: the read is EP-02's body, as ``application/json``; its ledger row is EP-02's, ``surface = mcp``."""
    w = _roomy(world, tmp_path)
    a0 = f"doc_{w.docs['a0']}"
    rest = client(w.app, key=w.keys[0]).get(f"/v1/documents/{a0}")
    before = len(_twin_rows(w.db))
    result = anyio.run(_read, w.app, w.keys[0], _uri(a0), mode)
    assert isinstance(result, types.ReadResourceResult), result
    [contents] = result.contents
    assert isinstance(contents, types.TextResourceContents)
    assert (contents.uri, contents.mime_type) == (_uri(a0), "application/json")
    assert _normalised(json.loads(contents.text)) == _normalised(rest.json())
    rows = _twin_rows(w.db)
    assert len(rows) == before + 1
    by_rest, by_mcp = rows[before - 1], rows[before]
    assert (by_mcp["endpoint_id"], by_mcp["quota"], by_mcp["surface"]) == (2, "read_daily", "mcp")
    assert {k: by_mcp[k] for k in _LEDGER} == {k: by_rest[k] for k in _LEDGER}


def test_a_problem_is_a_json_rpc_error_with_the_problem_in_data(world: World, tmp_path: Path) -> None:
    """§7.10 (O1): ``-32602`` for a 400, 403 or 404, ``-32603`` otherwise; nothing is charged for a refusal."""
    w = _roomy(world, tmp_path)
    before = len(_twin_rows(w.db))
    missing = _refused(w.app, w.keys[0], _uri(f"doc_{FIXTURE_DOCUMENT}"))
    assert missing.code == types.INVALID_PARAMS
    assert missing.error.data["status"] == 404 and missing.error.data["instance"] == "/v1/mcp"
    assert missing.error.message.startswith("Error 404 not-found: ")
    malformed = _refused(w.app, w.keys[0], _uri("not-an-id"))  # EP-02's 404 for an id it cannot parse
    assert malformed.code == types.INVALID_PARAMS and malformed.error.data["status"] == 404
    foreign = _refused(w.app, w.keys[0], "episteme://v1/sources/src_x")
    assert foreign.code == types.INVALID_PARAMS and foreign.error.data["invalid_params"] == [
        {"name": "uri", "reason": "unknown resource"}
    ]
    w.app.state.es.response_checks.append(lambda _entry, _body: ["planted"])
    withheld = _refused(w.app, w.keys[0], _uri(f"doc_{w.docs['a1']}"))
    assert withheld.code == types.INTERNAL_ERROR and withheld.error.data["type"].endswith("/contract-violation")
    assert len(_twin_rows(w.db)) == before  # a refusal writes no row


def test_the_resource_lists_settle_as_endpoint_18_unmetered(world: World) -> None:
    async def body() -> None:
        async with mcp_session(world.app, world.keys[0]) as session:
            await session.list_resource_templates()
            await session.list_resources()

    anyio.run(body)
    rows = [e for e in events(world.db) if e["endpoint_id"] == 18]
    assert len(rows) >= 2
    assert {(r["endpoint_class"], r["units"], r["quota"], r["surface"]) for r in rows} == {
        ("unmetered", 0, None, "mcp")
    }
