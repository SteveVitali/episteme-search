"""The MCP conformance suite (Part 07 §7.9, §7.10, §7.13; Part 01 §1.14; REQ-C5-19 to REQ-C5-23, REQ-C5-27,
REQ-C5-29, REQ-B1-38, REQ-B1-40, REQ-B1-42).

The SDK's client drives the application in process, in both eras, and raw probes send what a conforming client never
would. The outcome of each probe is pinned in ``mcp_probes.json``: an SDK upgrade that changes any of them fails here
(``make contract`` in CI's ``test`` job, §11.6's "Contract" row; ``make mcp-conformance`` alone, for an SDK bump). No
database: the tools that read one answer 503 as a tool error, which is still a result; the façade's database legs are
``tests/db/test_mcp_facade.py``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from mcp.shared.exceptions import MCPError

from es.api.problems import ProblemError
from es.api.registry import MCP_TOOLS, REGISTRY
from es.api.versioning import VERSIONS, current_version
from es.config.brand import BRAND
from es.mcp.catalog import TOOL_SPECS, Catalog, catalog_violations
from es.mcp.transport import INSTRUCTIONS, SERVER_NAME, TOOLS_LIST_TTL_MS
from es.shell.admission import AdmissionContext
from es.shell.keys import ALL_SCOPES
from tests.support.api import FIXTURE_KEY, FixtureKeyStore, client, fixture_app, fixture_key, fixture_keys
from tests.support.documents import FIXTURE_DOCUMENT
from tests.support.mcp import CURRENT, MCP_ACCEPT, envelope, mcp_http, mcp_session, probe, tool_result

SNAPSHOT = Path(__file__).with_name("mcp_probes.json")
DESCRIPTORS = Path(__file__).with_name("mcp_tools.json")
SHALLOW = Path(__file__).with_name("mcp_output_schemas.json")  # the listed (shallow) outputSchema per tool, ADR-066
ORDER = list(MCP_TOOLS)


def _app(**kwargs: Any) -> Any:
    kwargs.setdefault("registry", REGISTRY)
    kwargs.setdefault("keys", fixture_keys())
    return fixture_app(**kwargs)


def _drive(body: Callable[[], Awaitable[Any]]) -> Any:
    return anyio.run(body)


# ---- the SDK client, both eras ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_tools_list_is_the_catalog_in_order_with_its_cache_hint_in_both_eras(mode: str) -> None:
    async def body() -> None:
        async with mcp_session(_app(), FIXTURE_KEY, mode=mode) as client:
            listed = await client.list_tools()
            assert [t.name for t in listed.tools] == ORDER
            again = await client.list_tools()
            assert [t.model_dump() for t in again.tools] == [t.model_dump() for t in listed.tools]  # stable
            if mode == "auto":
                assert client.protocol_version == CURRENT
            else:
                assert client.protocol_version != CURRENT  # a handshake revision, served statelessly

    _drive(body)


def test_server_discover_names_the_server_its_version_instructions_tools_and_resources_only() -> None:
    async def body() -> None:
        async with mcp_http(_app(), FIXTURE_KEY) as http:
            response = await probe(http, envelope("server/discover"))
            assert response.status_code == 200, response.text
            result = tool_result(response)["result"]
            info = result["_meta"]["io.modelcontextprotocol/serverInfo"]
            assert info == {"name": SERVER_NAME, "version": current_version(VERSIONS).version}  # the dated version
            assert result["supportedVersions"] == [CURRENT]
            assert result["instructions"] == INSTRUCTIONS
            assert result["capabilities"]["tools"] == {"listChanged": False}
            assert result["capabilities"]["resources"] == {"subscribe": False, "listChanged": False}  # §7.9, M4a.6
            assert set(result["capabilities"]) == {"tools", "resources"}
            assert "subscriptions" not in json.dumps(result["capabilities"])
            listed = tool_result(await probe(http, envelope("tools/list")))["result"]
            assert (listed["ttlMs"], listed["cacheScope"]) == (TOOLS_LIST_TTL_MS, "private")

    _drive(body)


def test_tools_list_is_filtered_by_the_keys_scopes_and_a_hidden_tool_still_answers_insufficient_scope() -> None:
    store = FixtureKeyStore()
    key = fixture_key(2)
    store.add(key, scopes=frozenset({"read:usage"}))

    async def body() -> None:
        async with mcp_session(_app(keys=store), key) as client:
            assert [t.name for t in (await client.list_tools()).tools] == ["get_usage"]
            hidden = await client.call_tool("search_news", {"query": "harbor"})
            assert hidden.is_error and hidden.structured_content is not None
            assert hidden.structured_content["required_scope"] == "read:documents"
            assert hidden.content[0].text.startswith("Error 403 insufficient-scope: ")  # type: ignore[union-attr]

    _drive(body)


def test_the_template_is_listed_to_a_key_that_reads_documents_and_a_hidden_read_is_insufficient_scope() -> None:
    """REQ-B1-41 (M4a.6): the template reads EP-02, so a key without ``read:documents`` lists none; its read still
    answers, as the JSON-RPC error ``-32602`` with the 403 problem in ``data`` (§7.10 "Resources")."""
    store = FixtureKeyStore()
    key = fixture_key(4)
    store.add(key, scopes=frozenset({"read:usage"}))

    async def body() -> None:
        async with mcp_session(_app(), FIXTURE_KEY) as client:
            [template] = (await client.list_resource_templates()).resource_templates
            assert template.uri_template == "episteme://v1/documents/{document_id}"
        async with mcp_session(_app(keys=store), key) as client:
            assert (await client.list_resource_templates()).resource_templates == []
            with pytest.raises(MCPError) as refused:
                await client.read_resource(f"episteme://v1/documents/doc_{FIXTURE_DOCUMENT}")
        assert refused.value.code == -32602
        assert refused.value.error.data["type"].endswith("/insufficient-scope")

    _drive(body)


def test_the_llm_tools_descriptions_carry_the_short_accuracy_notice() -> None:
    """REQ-B2-33's tool-description leg (Part 02 §2.13; the late clause M4a.6 discharges), read from M4a.5's pinned
    descriptor snapshot: the two tools that return AI output end with the notice, and no other tool does."""
    notice = "Do not rely on AI output without checking its accuracy."
    pinned = {d["name"]: d["description"] for d in json.loads(DESCRIPTORS.read_text(encoding="utf-8"))}
    assert {name for name, text in pinned.items() if notice in text} == {"summarize_document", "ask_news"}
    assert all(pinned[name].endswith(notice) for name in ("summarize_document", "ask_news"))


def test_every_scope_lists_exactly_its_tools() -> None:
    """The scope matrix's MCP leg (REQ-B1-03): a key holding one scope lists the tools whose twin needs it."""
    for scope in ALL_SCOPES:
        store = FixtureKeyStore()
        key = fixture_key(3)
        store.add(key, scopes=frozenset({scope}))
        expected = [
            n for n, ids in MCP_TOOLS.items() if next(e for e in REGISTRY if e.endpoint_id == ids[0]).scope == scope
        ]

        async def body(store: FixtureKeyStore = store, key: str = key, expected: list[str] = expected) -> None:
            async with mcp_session(_app(keys=store), key) as client:
                assert [t.name for t in (await client.list_tools()).tools] == expected

        _drive(body)


def test_a_handshake_client_initializes_then_calls_a_tool() -> None:
    async def body() -> None:
        async with mcp_session(_app(), FIXTURE_KEY, mode="legacy") as client:
            result = await client.call_tool("get_usage", {})
            assert result.is_error  # no database here: 503, as a tool error with the problem
            assert result.structured_content is not None
            assert result.structured_content["status"] == 503

    _drive(body)


def test_an_unknown_tool_is_invalid_params_and_bad_arguments_are_a_tool_error_naming_each() -> None:
    async def body() -> None:
        async with mcp_session(_app(), FIXTURE_KEY) as client:
            with pytest.raises(Exception, match="Unknown tool") as raised:
                await client.call_tool("search_stories", {})
            assert getattr(raised.value, "code", None) == -32602
            result = await client.call_tool("search_news", {"limit": 26, "sort": "oldest", "lang": "en"})
            assert result.is_error and result.structured_content is not None
            problem = result.structured_content
            assert problem["type"].endswith("/invalid-request") and problem["status"] == 400
            assert problem["instance"] == "/v1/mcp"
            assert {(p["name"], p["reason"]) for p in problem["invalid_params"]} == {
                ("query", "required"), ("limit", "at most 25"), ("sort", "one of relevance, newest"),
                ("lang", "unknown parameter"),
            }  # fmt: skip
            text = result.content[0].text  # type: ignore[union-attr]
            assert text.startswith("Error 400 invalid-request: ") and "limit (at most 25)" in text
            document = f"doc_{FIXTURE_DOCUMENT}"
            both = await client.call_tool("get_document", {"document_id": document, "url": "https://a.example/"})
            assert both.is_error and both.structured_content is not None
            assert both.structured_content["invalid_params"] == [
                {"name": "document_id|url", "reason": "exactly one of document_id or url"}
            ]
            item = await client.call_tool("search_news", {"query": "x", "sources": ["not a domain!"]})
            assert item.structured_content is not None  # step 8's refusal, renamed to the tool's argument
            assert item.structured_content["invalid_params"] == [
                {"name": "sources.0", "reason": "not a registrable domain"}
            ]
            neither = await client.call_tool("get_document", {})
            assert neither.structured_content is not None
            assert neither.structured_content["invalid_params"] == both.structured_content["invalid_params"]

    _drive(body)


# ---- before JSON-RPC: problems ---------------------------------------------------------------------------------------


def _problem(response: httpx2.Response, slug: str, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert body["type"].endswith("/" + slug)
    return body


def test_get_and_delete_are_405_with_allow_post_in_both_eras() -> None:
    async def body() -> None:
        async with mcp_http(_app(), FIXTURE_KEY) as http:
            for method in ("GET", "DELETE"):
                for era in ({"mcp-protocol-version": CURRENT}, {}):
                    response = await probe(http, None, method=method, headers=era)
                    _problem(response, "method-not-allowed", 405)
                    assert response.headers["allow"] == "POST"

    _drive(body)


def test_a_body_over_16_kib_is_413_and_one_at_the_limit_reaches_json_rpc() -> None:
    async def body() -> None:
        async with mcp_http(_app(), FIXTURE_KEY) as http:
            filler = envelope("tools/list")
            base = len(json.dumps({**filler, "pad": ""}).encode())
            at_limit = json.dumps({**filler, "pad": "x" * (16_384 - base)}).encode()
            assert len(at_limit) == 16_384
            assert (await probe(http, filler, raw=at_limit)).status_code == 200
            over = json.dumps({**filler, "pad": "x" * (16_385 - base)}).encode()
            _problem(await probe(http, filler, raw=over), "payload-too-large", 413)

    _drive(body)


def test_a_foreign_origin_or_host_is_refused_and_no_origin_is_allowed() -> None:
    async def body() -> None:
        async with mcp_http(_app(), FIXTURE_KEY) as http:
            listed = envelope("tools/list")
            assert (await probe(http, listed, headers={"origin": BRAND.public_origin})).status_code == 200
            _problem(await probe(http, listed, headers={"origin": "https://evil.example"}), "invalid-request", 403)
            _problem(await probe(http, listed, headers={"host": "evil.example"}), "invalid-request", 403)

    _drive(body)


def test_the_key_table_of_req_b1_02_and_suspension_run_on_v1_mcp_before_json_rpc() -> None:
    """REQ-B1-02's cases (REQ-C5-22, REQ-B1-42) and REQ-B1-44's suspension, on ``/v1/mcp``: problems before JSON-RPC,
    a 401 with ``WWW-Authenticate``; a malformed key reads no store. The live key in the URL, refused and revoked, is
    ``tests/db/test_leaks.py``'s."""
    from datetime import timedelta

    from tests.support.api import NOW

    store = FixtureKeyStore()
    suspended, revoked, expired, unknown = fixture_key(4), fixture_key(5), fixture_key(6), fixture_key(7)
    store.add(suspended, account_status="suspended")
    store.add(revoked, status="revoked")
    store.add(expired, expires_at=NOW - timedelta(days=1))
    cases = (
        (None, "unauthenticated", 401, 0), ("esk_nope", "invalid-credential", 401, 0),
        (unknown, "invalid-credential", 401, 1), (revoked, "invalid-credential", 401, 1),
        (expired, "invalid-credential", 401, 1), (suspended, "account-suspended", 403, 1),
    )  # fmt: skip

    async def body() -> None:
        app = _app(keys=store)
        for key, slug, status, reads in cases:
            before = store.lookups
            async with mcp_http(app, key) as http:
                response = await probe(http, envelope("tools/list"))
                _problem(response, slug, status)
                if status == 401:
                    assert response.headers["www-authenticate"] == 'Bearer realm="episteme-search"'
            assert store.lookups - before == reads, (slug, key)

    _drive(body)


def test_a_client_that_accepts_no_event_stream_is_406() -> None:
    async def body() -> None:
        async with mcp_http(_app(), FIXTURE_KEY) as http:
            response = await probe(http, envelope("tools/list"), headers={"accept": "application/json"})
            _problem(response, "not-acceptable", 406)

    _drive(body)


def test_a_rate_refusal_on_tools_list_is_http_429() -> None:
    async def refuse(_: AdmissionContext) -> None:
        raise ProblemError("rate-limited", "Too fast.", retry_after=7, extensions={"quota": "rate_minute"})

    async def body() -> None:
        async with mcp_http(_app(api_rate=refuse), FIXTURE_KEY) as http:
            response = await probe(http, envelope("tools/list"))
            assert _problem(response, "rate-limited", 429)["retry_after"] == 7
            notification = await probe(http, envelope("tools/list", request_id=None))  # no id: counts nothing
            assert notification.status_code == 202, notification.text
            hello = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}
            handshake = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": hello}
            initialize = await probe(  # the handshake counts nothing
                http, None, raw=json.dumps(handshake).encode(), headers={"mcp-protocol-version": None}
            )
            assert initialize.status_code == 200, initialize.text

    _drive(body)


def test_a_per_address_throttle_is_http_429_before_json_rpc() -> None:
    """§7.10's first error row, its last case: the per-IP layer (step 3) answers before the transport runs."""
    c = client(_app(), key=None, address="81.2.69.160", scheme="https")
    headers = {"accept": MCP_ACCEPT, "content-type": "application/json", "mcp-protocol-version": CURRENT}
    responses = [c.post("/v1/mcp", json=envelope("tools/list"), headers=headers) for _ in range(61)]
    assert {r.status_code for r in responses[:-1]} == {401}  # step 4 until the layer's sixty are spent
    refused = responses[-1]
    assert refused.status_code == 429 and refused.headers["content-type"] == "application/problem+json"
    body = refused.json()
    assert body["type"].endswith("/rate-limited") and body["retry_after"] == int(refused.headers["retry-after"])


def test_no_oauth_metadata_is_published() -> None:
    from fastapi.testclient import TestClient

    response = TestClient(_app()).get("/.well-known/oauth-protected-resource")
    assert response.status_code == 404 and response.headers["content-type"] == "application/problem+json"


# ---- the probes' pinned outcomes -------------------------------------------------------------------------------------


def _outcome(response: httpx2.Response) -> dict[str, Any]:
    media = response.headers.get("content-type", "").split(";")[0]
    found: dict[str, Any] = {"status": response.status_code, "media": media}
    if media in ("application/json", "text/event-stream") and response.text:
        message = tool_result(response)
        if "error" in message:
            found["code"] = message["error"]["code"]
    elif media == "application/problem+json":
        found["slug"] = response.json()["type"].rsplit("/", 1)[-1]
    return found


def _revision(body: dict[str, Any], revision: str) -> dict[str, Any]:
    meta = {**body["params"]["_meta"], "io.modelcontextprotocol/protocolVersion": revision}
    return {**body, "params": {**body["params"], "_meta": meta}}


async def _probes(http: httpx2.AsyncClient) -> dict[str, dict[str, Any]]:
    listed = envelope("tools/list")
    return {
        "server/discover": _outcome(await probe(http, envelope("server/discover"))),
        "tools/list": _outcome(await probe(http, listed)),
        "header mismatch (-32020)": _outcome(await probe(http, listed, headers={"mcp-method": "tools/call"})),
        "unsupported revision (-32022)": _outcome(
            await probe(http, _revision(listed, "2099-01-01"), headers={"mcp-protocol-version": "2099-01-01"})
        ),
        "unknown method (-32601)": _outcome(await probe(http, envelope("tools/nope"))),
        "unknown tool (-32602)": _outcome(await probe(http, envelope("tools/call", {"name": "nope", "arguments": {}}))),
        "notification": _outcome(await probe(http, envelope("notifications/initialized", request_id=None))),
        "not json": _outcome(await probe(http, listed, raw=b"{")),
        "GET": _outcome(await probe(http, None, method="GET")),
        "DELETE (legacy)": _outcome(await probe(http, None, method="DELETE", headers={"mcp-protocol-version": None})),
        "413": _outcome(await probe(http, listed, raw=b" " * 16_385)),
        "bad Origin": _outcome(await probe(http, listed, headers={"origin": "https://evil.example"})),
        "foreign Host": _outcome(await probe(http, listed, headers={"host": "evil.example"})),
    }


def test_the_probe_outcomes_are_pinned() -> None:
    """REQ-C5-20: an SDK bump fails if any probe changes. Rewrite with ``ES_WRITE_MCP_PROBES=1`` after a reviewed
    change."""
    import os

    async def body() -> dict[str, dict[str, Any]]:
        async with mcp_http(_app(), FIXTURE_KEY) as http:
            return await _probes(http)

    found = _drive(body)
    if os.environ.get("ES_WRITE_MCP_PROBES") == "1":
        SNAPSHOT.write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")
    assert found == json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert found["header mismatch (-32020)"] == {"status": 400, "media": "application/json", "code": -32020}
    assert found["unsupported revision (-32022)"]["code"] == -32022
    assert found["unknown method (-32601)"] == {"status": 404, "media": "application/json", "code": -32601}


# ---- the catalog ----------------------------------------------------------------------------------------------------


def test_the_descriptors_are_pinned_and_their_output_schemas_are_shallow_and_full() -> None:
    """§7.10's wordings and input schemas, pinned (a snapshot test, 10_C5 D13). Each listed ``outputSchema`` is the
    shallow form (ADR-066): the response's members and their JSON types, one level, no reference. Each tool's full form
    is self-contained and bare (ADR-065). That they admit the real bodies is checked where they exist: the SDK's
    client validates every successful result against the listed one, and ``tests/support/mcp.py`` every result against
    the full one. The listed forms are pinned too. Rewrite with ``ES_WRITE_MCP_PROBES=1``."""
    import os

    app = _app()
    doc = app.openapi()
    catalog = Catalog.build(REGISTRY, doc)
    assert catalog_violations(catalog) == []
    descriptors = [
        t.tool.model_dump(by_alias=True, exclude_none=True, mode="json", exclude={"output_schema"})
        for t in catalog.tools.values()
    ]
    if os.environ.get("ES_WRITE_MCP_PROBES") == "1":
        DESCRIPTORS.write_text(json.dumps(descriptors, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert descriptors == json.loads(DESCRIPTORS.read_text(encoding="utf-8"))
    shallow = {name: tool.tool.output_schema for name, tool in catalog.tools.items()}
    if os.environ.get("ES_WRITE_MCP_PROBES") == "1":
        SHALLOW.write_text(json.dumps(shallow, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert shallow == json.loads(SHALLOW.read_text(encoding="utf-8"))
    for name, tool in catalog.tools.items():
        listed = tool.tool.output_schema
        assert listed is not None and listed["type"] == "object", name
        for branch in listed.get("oneOf", [listed]):
            assert branch["additionalProperties"] is False and branch["required"], name
            assert all(set(member) == {"type"} for member in branch["properties"].values()), name  # one level
        assert "$ref" not in json.dumps(listed) and "$defs" not in listed, name
        schema = tool.full_output_schema
        assert schema["type"] == "object", name
        refs = set(re.findall(r'"\$ref": "([^"]+)"', json.dumps(schema)))
        assert refs == {f"#/$defs/{n}" for n in schema.get("$defs", {})}, name  # self-contained, nothing unused
        assert not list(_annotations(schema)), name
        assert TOOL_SPECS[name].description == tool.tool.description
    either = catalog.tools["get_document"]
    assert len(either.full_output_schema["oneOf"]) == 2  # EP-02's and EP-03's (O1, ADR-065)
    assert either.tool.output_schema is not None and len(either.tool.output_schema["oneOf"]) == 2


def _annotations(node: Any) -> Any:
    """Every ``x-episteme-*`` member and ``description`` keyword left in a schema (a property named ``description``
    is a schema, not a string, and stays)."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key.startswith("x-episteme-") or (key == "description" and isinstance(value, str)):
                yield key
            yield from _annotations(value)
    elif isinstance(node, list):
        for value in node:
            yield from _annotations(value)
