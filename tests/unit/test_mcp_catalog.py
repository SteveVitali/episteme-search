"""The MCP catalog and the façade's pure parts (Part 07 §7.10; REQ-C5-23, REQ-C5-24, REQ-C5-27; M4a.5): the input
schemas generated from the twins' request models, the mapping of a call to its REST request, the output-schema walk,
the schema check's value-free reasons and the error text forms."""

from __future__ import annotations

from typing import Any

from es.api.app import create_app
from es.api.problems import InvalidParam, ProblemError, invalid_request
from es.api.registry import REGISTRY
from es.mcp.catalog import LIMIT_DEFAULT, Catalog, _bare
from es.mcp.errors import problem_text, refusal_text
from es.mcp.facade import _renamed, argument_failures
from es.mcp.transport import McpTransport

CATALOG = Catalog.build(REGISTRY, create_app().openapi())


def _schema(tool: str) -> dict[str, Any]:
    return CATALOG.tools[tool].tool.input_schema


def test_the_input_schemas_are_closed_and_take_the_twins_value_rules() -> None:
    assert _schema("get_usage") == {"type": "object", "additionalProperties": False}
    search = _schema("search_news")
    assert search["required"] == ["query"] and search["additionalProperties"] is False
    assert list(search["properties"]) == [
        "query", "published_after", "published_before", "sources", "exclude_sources", "sort", "retrieval", "limit",
        "cursor",
    ]  # fmt: skip
    assert search["properties"]["query"]["maxLength"] == 500  # EP-01's own rule for q
    assert search["properties"]["limit"] == {"type": "integer", "minimum": 1, "maximum": 25, "default": 10}
    for name, tool in CATALOG.tools.items():  # every list tool: 1 to 25, default 10; no `sections` anywhere
        props = tool.tool.input_schema.get("properties", {})
        assert "sections" not in props, name
        if "limit" in props:
            assert (props["limit"]["maximum"], props["limit"]["default"]) == (25, 10), name
        assert not any(p.get("default", "x") is None or "title" in p for p in props.values()), name
    document = _schema("get_document")
    assert document["oneOf"] == [{"required": ["document_id"]}, {"required": ["url"]}]
    assert "required" not in document


def test_a_call_maps_to_its_rest_request() -> None:
    search = CATALOG.tools["search_news"].call_for(
        {"query": "harbor", "sources": ["a.example", "b.example"], "limit": 5, "cursor": "c1"}
    )
    assert (search.entry.endpoint_id, search.path_params, search.body) == (1, {}, b"")
    assert search.query == [("q", "harbor"), ("sources", "a.example,b.example"), ("first", "5"), ("after", "c1")]
    monitors = CATALOG.tools["list_monitors"].call_for({})
    assert monitors.query == [("first", str(LIMIT_DEFAULT))]  # REST's default of 25 never applies
    integral = CATALOG.tools["list_monitors"].call_for({"limit": 5.0})  # Draft 2020-12 admits 5.0 as an integer
    assert integral.query == [("first", "5")]
    by_url = CATALOG.tools["get_document"].call_for({"url": "https://a.example/x"})
    assert (by_url.entry.endpoint_id, by_url.query) == (3, [("url", "https://a.example/x")])
    by_id = CATALOG.tools["get_document"].call_for({"document_id": "doc_1"})
    assert (by_id.entry.endpoint_id, by_id.path_params, by_id.query) == (2, {"document_id": "doc_1"}, [])
    ask = CATALOG.tools["ask_news"].call_for({"question": "why?", "max_documents": 3})
    assert (ask.entry.endpoint_id, ask.body) == (6, b'{"question":"why?","max_documents":3}')
    matches = CATALOG.tools["list_monitor_matches"].call_for({"monitor_id": "mon_1"})
    assert (matches.path_params, matches.query) == ({"monitor_id": "mon_1"}, [("first", "10")])


def test_the_output_walk_drops_annotations_but_keeps_a_property_named_description() -> None:
    schema = {
        "description": "drop", "x-episteme-verbatim": "drop", "type": "object",
        "properties": {
            "description": {"type": "string", "description": "drop"}, "a": {"$ref": "#/components/schemas/A"},
        },
    }  # fmt: skip
    assert _bare(schema) == {
        "type": "object", "properties": {"description": {"type": "string"}, "a": {"$ref": "#/$defs/A"}}
    }  # fmt: skip


def test_the_schema_checks_reasons_name_the_argument_never_its_value() -> None:
    marker = "zz-value-zz"
    found = argument_failures(_schema("search_news"), {"query": marker * 60, "limit": 0, "lang": marker, "sort": 7})
    assert [(p.name, p.reason) for p in found] == [
        ("lang", "unknown parameter"),
        ("limit", "at least 1"), ("query", "at most 500 characters"), ("sort", "one of relevance, newest"),
        ("sort", "must be a string"),
    ]  # fmt: skip
    assert not any(marker in p.reason for p in found)
    non_object = argument_failures(_schema("get_usage"), [])
    assert [(p.name, p.reason) for p in non_object] == [("arguments", "must be an object")]


def test_the_error_text_forms() -> None:
    problem = {"type": "https://x/problems/rate-limited", "status": 429, "detail": "Too fast.", "retry_after": 7}
    assert problem_text(problem) == "Error 429 rate-limited: Too fast. Retry after 7 s."
    params = [{"name": "limit", "reason": "at most 25"}, {"name": "query", "reason": "required"}]
    invalid = {"type": "https://x/problems/invalid-request", "status": 400, "detail": "Bad.", "invalid_params": params}
    assert problem_text(invalid) == "Error 400 invalid-request: Bad. Invalid: limit (at most 25); query (required)."
    assert refusal_text("normative_question", None) == "Refused (normative_question)."
    assert refusal_text("ungrounded_no_context", "Try a narrower question.") == (
        "Refused (ungrounded_no_context). Try a narrower question."
    )


def test_the_server_carries_no_tracing_middleware() -> None:
    """I-8: the SDK's default middleware opens a span with the call's arguments; the server runs without it."""
    app = create_app()
    assert McpTransport(app.state.es).server().middleware == []


def test_a_refusal_after_the_schema_check_names_the_tools_arguments_and_keeps_an_item_path() -> None:
    refused = invalid_request("Bad.", [InvalidParam(name="q", reason="r"), InvalidParam(name="after.2", reason="s")])
    renamed = _renamed(refused, CATALOG.tools["search_news"])
    assert renamed.extensions["invalid_params"] == [
        {"name": "query", "reason": "r"}, {"name": "cursor.2", "reason": "s"}
    ]  # fmt: skip
    other = ProblemError("not-found", "Gone.")
    assert _renamed(other, CATALOG.tools["search_news"]) is other
