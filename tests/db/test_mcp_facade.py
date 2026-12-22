"""The MCP façade against Postgres (Part 07 §7.10, §7.13; REQ-A3-22, REQ-B1-38, REQ-C5-24, REQ-C6-22's MCP twin;
M4a.5).

The application is built as ``production_app`` builds it (``tests/db/test_metering.py``'s world: keys minted by the
product, steps 9, 11 and 13 on ``es_api`` connections). Each tool's ``structuredContent`` is its REST twin's body, and
its ledger row is the twin's with ``surface = mcp``. ``rate_minute`` is one budget across REST and MCP. Every row of
§7.10's error table that needs the database has its test here; the rest are in ``test_mcp_conformance.py``.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import pytest

from es.mcp.facade import refusal_error
from es.mcp.render import RENDERERS, render
from tests.db.test_metering import World, events, metered_app, world
from tests.support.api import client
from tests.support.ask import QUESTION, ask_world, reply
from tests.support.database import Database
from tests.support.documents import FIXTURE_DOCUMENT
from tests.support.mcp import call_tool, envelope, mcp_http, mcp_session, probe, tool_result
from tests.support.shell import quotas_with

_ = world

# What differs between two identical requests: a set's id and cursors, the request's id and clock readings, the
# times a turn or a summary was made.
_VOLATILE = re.compile(r"(set|cursor|request|expires_at|window_start|ingested_through|turn_id|generated_at|resets)")


def _normalised(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "<volatile>" if _VOLATILE.search(k) and isinstance(v, str) else _normalised(v)
                for k, v in value.items()}  # fmt: skip
    if isinstance(value, list):
        return [_normalised(v) for v in value]
    return value


def _twin_rows(db: Database) -> list[dict[str, Any]]:
    return [e for e in events(db) if e["endpoint_id"] != 18]


_LEDGER = ("endpoint_id", "endpoint_class", "units", "quota", "status", "account_id", "key_id")


def _parity(w: World, tool: str, arguments: dict[str, Any], method: str, path: str, **request: Any) -> None:
    """One REST call and the same through MCP: equal bodies (less ``_VOLATILE``), and equal ledger rows but for
    ``surface``."""
    rest = client(w.app, key=w.keys[0]).request(method, path, **request)
    before = len(_twin_rows(w.db))
    result = call_tool(w.app, w.keys[0], tool, arguments)
    if rest.status_code == 200:
        assert not result.is_error, result.content
        assert _normalised(result.structured_content) == _normalised(rest.json()), tool
        # §7.11 (REQ-C5-25's parity, M4a.6): the text is the grammar's rendering of that same body
        assert result.content[0].text == render(tool, result.structured_content), tool
    else:
        assert result.is_error and result.structured_content is not None, result
        problem = {k: v for k, v in rest.json().items() if k not in ("instance", "request_id")}
        assert {k: v for k, v in result.structured_content.items() if k in problem} == problem, tool
        assert result.structured_content["instance"] == "/v1/mcp"
    rows = _twin_rows(w.db)
    if rest.status_code != 200:
        assert len(rows) == before, tool  # a refusal writes no row, over either surface
        return
    assert len(rows) == before + 1, tool
    by_rest, by_mcp = rows[before - 1], rows[before]
    assert (by_rest["surface"], by_mcp["surface"]) == ("rest", "mcp"), tool
    assert {k: by_mcp[k] for k in _LEDGER} == {k: by_rest[k] for k in _LEDGER}, tool


def _roomy(w: World, tmp_path: Path) -> World:
    """The world with room for a burst: each MCP session also sends ``server/discover``, which counts."""
    app, _ = metered_app(w.db, quotas=quotas_with(tmp_path, rate_minute=600, rate_burst=200), rerank=w.rerank)
    return replace(w, app=app)


def test_each_tool_answers_its_rest_twins_body_and_writes_its_ledger_row(world: World, tmp_path: Path) -> None:
    w = _roomy(world, tmp_path)
    a0 = f"doc_{w.docs['a0']}"
    _parity(w, "search_news", {"query": "harbor ferry schedule"}, "GET", "/v1/search",
            params={"q": "harbor ferry schedule", "first": 10})  # fmt: skip
    _parity(w, "get_document", {"document_id": a0}, "GET", f"/v1/documents/{a0}")
    url = client(w.app, key=w.keys[0]).get(f"/v1/documents/{a0}").json()["data"]["url"]
    _parity(w, "get_document", {"url": url}, "GET", "/v1/documents", params={"url": url})
    _parity(w, "find_similar_documents", {"document_id": a0}, "GET", f"/v1/documents/{a0}/similar",
            params={"first": 10})  # fmt: skip
    _parity(w, "list_sources", {"query": "alpha"}, "GET", "/v1/sources", params={"q": "alpha", "first": 10})
    _parity(w, "list_monitors", {}, "GET", "/v1/monitors", params={"first": 10})
    unknown = f"mon_{FIXTURE_DOCUMENT}"
    _parity(w, "list_monitor_matches", {"monitor_id": unknown}, "GET", f"/v1/monitors/{unknown}/matches",
            params={"first": 10})  # fmt: skip
    _parity(w, "get_usage", {}, "GET", "/v1/usage")


def test_ask_news_and_summarize_document_are_their_twins(db: Database) -> None:
    a = ask_world(db)
    a.claude.replies += [reply("It adds 14 trips. [D1]"), reply("It adds 14 trips. [D1]")]
    rest = a.ask(max_documents=2)
    assert rest.status_code == 200, rest.text
    result = call_tool(a.app, a.key, "ask_news", {"question": QUESTION, "max_documents": 2})
    assert not result.is_error, result.content
    assert _normalised(result.structured_content) == _normalised(rest.json())
    assert result.content[0].text == render("ask_news", result.structured_content)
    assert a.summarize("d1").status_code == 200  # generated
    summary = a.summarize("d1")  # then cached, as the tool's call will be
    assert summary.status_code == 200, summary.text
    cached = call_tool(a.app, a.key, "summarize_document", {"document_id": a.wire("d1")})
    assert not cached.is_error and _normalised(cached.structured_content) == _normalised(summary.json())
    rows = [e for e in events(db) if e["endpoint_id"] in (5, 6)]
    assert [(r["endpoint_id"], r["surface"]) for r in rows] == [(6, "rest"), (6, "mcp"), (5, "rest"), (5, "rest"),
                                                                 (5, "mcp")]  # fmt: skip
    for by_rest, by_mcp in ((rows[0], rows[1]), (rows[3], rows[4])):
        assert {k: by_mcp[k] for k in _LEDGER} == {k: by_rest[k] for k in _LEDGER}


def test_an_ask_refusal_is_a_tool_error_unless_it_is_a_partial_answer(db: Database) -> None:
    a = ask_world(db)
    result = call_tool(a.app, a.key, "ask_news", {"question": "zebra quantum lighthouse sonnet"})  # nothing retrieved
    assert result.is_error and result.structured_content is not None
    refusal = result.structured_content["data"]["refusal"]
    first, label, *notices = result.content[0].text.split("\n")
    assert first == f"Refused ({refusal['reason']})." + (f" {refusal['redirect']}" if refusal["redirect"] else "")
    assert label == "No AI model was called; nothing here is AI-generated."  # REQ-C4-32: a turn without a call
    assert notices == [f"Notice [{n['code']}]: {n['message']}" for n in result.structured_content["notices"]]
    partial = {"data": {"refusal": {"reason": "low_confidence_partial", "branch": "epistemic", "redirect": None}}}
    assert refusal_error(partial) is None
    assert refusal_error({"data": {"refusal": None}}) is None


def test_discovery_and_the_handshake_settle_as_endpoint_18_unmetered(world: World) -> None:
    async def body() -> None:
        async with mcp_session(world.app, world.keys[0]) as session:
            await session.list_tools()
        async with mcp_session(world.app, world.keys[0], mode="legacy") as session:
            await session.list_tools()

    anyio.run(body)
    rows = [e for e in events(world.db) if e["endpoint_id"] == 18]
    assert rows, "no endpoint-18 row"
    assert {(r["endpoint_class"], r["units"], r["quota"], r["surface"], r["status"]) for r in rows} == {
        ("unmetered", 0, None, "mcp", 200)
    }
    assert not [e for e in events(world.db) if e["endpoint_id"] != 18]  # nothing else was charged


def test_the_errors_of_the_engine_are_tool_errors_with_the_problem(world: World, tmp_path: Path) -> None:
    w = _roomy(world, tmp_path)
    missing = call_tool(w.app, w.keys[0], "get_document", {"document_id": f"doc_{FIXTURE_DOCUMENT}"})
    assert missing.is_error and missing.structured_content is not None
    assert missing.structured_content["status"] == 404
    assert missing.content[0].text.startswith("Error 404 not-found: ")
    bad_cursor = call_tool(w.app, w.keys[0], "search_news", {"query": "harbor", "cursor": "nope"})
    assert bad_cursor.is_error and bad_cursor.structured_content is not None
    assert bad_cursor.structured_content["type"].endswith("/invalid-cursor")
    assert bad_cursor.content[0].text == (
        "Error 400 invalid-cursor: The cursor is malformed, expired, or was issued for other parameters."
    )
    w.app.state.es.response_checks.append(lambda _entry, _body: ["planted"])
    withheld = call_tool(w.app, w.keys[0], "get_document", {"document_id": f"doc_{w.docs['a1']}"})
    assert withheld.is_error and withheld.structured_content is not None
    assert withheld.structured_content["type"].endswith("/contract-violation")
    app, _ = metered_app(w.db, quotas=quotas_with(tmp_path, read_daily=0))
    spent = call_tool(app, w.other_key, "get_document", {"document_id": f"doc_{w.docs['a1']}"})
    assert spent.is_error and spent.structured_content is not None
    assert spent.structured_content["type"].endswith("/quota-exceeded")
    text = spent.content[0].text
    assert re.fullmatch(r"Error 429 quota-exceeded: .+ Retry after \d+ s\.", text), text


@pytest.mark.parametrize("first", ["rest", "mcp"])
def test_rate_minute_is_one_budget_across_rest_and_mcp(db: Database, tmp_path: Path, first: str) -> None:
    """``rate_minute`` at 3: three calls over one surface leave none for the other. A ``tools/call`` refused at the
    rate step is a tool error; ``tools/list`` refused by the transport is HTTP 429."""
    from tests.support.shell import make_keys

    _, [key] = make_keys(db, 3201)
    app, _ = metered_app(db, quotas=quotas_with(tmp_path, rate_minute=3, rate_burst=3))
    usage = envelope("tools/call", {"name": "get_usage", "arguments": {}})

    async def body() -> None:
        async with mcp_http(app, key) as http:
            for _ in range(3):
                if first == "rest":
                    assert (await http.get("/v1/usage")).status_code == 200
                else:
                    answered = await probe(http, usage)
                    assert not tool_result(answered)["result"].get("isError")
                    assert answered.headers["episteme-quota"].startswith("rate_minute;")  # the twin's reading
            refused_rest = await http.get("/v1/usage")
            assert refused_rest.status_code == 429
            result = tool_result(await probe(http, usage))["result"]
            assert result["isError"] and result["structuredContent"]["type"].endswith("/rate-limited")
            assert "Retry after" in result["content"][0]["text"]
            listed = await probe(http, envelope("tools/list"))
            assert listed.status_code == 429 and listed.headers["content-type"] == "application/problem+json"
            hello = envelope("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}}, request_id=None)
            assert (await probe(http, hello)).status_code == 202  # a notification: no row, no rate unit

    anyio.run(body)
    rows = events(db)
    assert not [r for r in rows if r["endpoint_id"] == 18]  # a tools/call is its twin's row only; a 429 writes none
    assert [(r["endpoint_id"], r["surface"]) for r in rows] == [(15, first)] * 3


def test_a_renderer_failure_settles_as_the_500_the_client_sees(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Step 13 runs after the rendering: a renderer that raises is a 500 tool error, which §8.6 refunds with no row;
    never a 200 row behind an error."""

    def broken(_tool: str, _body: Any) -> str:
        raise RuntimeError("renderer")

    monkeypatch.setitem(RENDERERS, "get_usage", broken)
    result = call_tool(world.app, world.keys[0], "get_usage", {})
    assert result.is_error and result.structured_content is not None
    assert result.structured_content["status"] == 500
    assert _twin_rows(world.db) == []
