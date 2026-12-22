"""MCP test clients (M4a.5): the SDK's client over the application in process, and raw JSON-RPC probes.

``mcp_session`` runs the application's lifespan (which runs the MCP session manager, Part 07 §7.9) and opens the SDK's
``Client`` on ``/v1/mcp`` through an ASGI transport, in either era (``mode="auto"`` negotiates 2026-07-28; ``"legacy"``
the handshake revisions). ``probe`` posts one raw request, so a test can send what a conforming client never would (a
header mismatch, an unsupported revision, a foreign ``Origin``).
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx2
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from tests.support.sse import Streamed

__all__ = [
    "BASE",
    "CURRENT",
    "MCP_ACCEPT",
    "call_tool",
    "envelope",
    "mcp_http",
    "mcp_session",
    "mcp_stream",
    "probe",
    "result_violations",
    "sse_messages",
    "tool_result",
]

BASE = "http://testserver"
CURRENT = "2026-07-28"  # the revision §7.9 serves
MCP_ACCEPT = "application/json, text/event-stream"


@asynccontextmanager
async def mcp_http(app: FastAPI, key: str | None) -> AsyncIterator[httpx2.AsyncClient]:
    """An HTTP client of ``app`` with its lifespan running, sending ``key`` as its Bearer credential."""
    headers = {"Authorization": f"Bearer {key}"} if key is not None else {}
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=BASE, headers=headers, timeout=30) as http,
    ):
        yield http


@asynccontextmanager
async def mcp_session(app: FastAPI, key: str | None, *, mode: str = "auto") -> AsyncIterator[Client]:
    """The SDK's client on ``app``. Every tool result it receives is checked against the tool's full output schema
    (or, for an error, the problem schema; an Ask refusal is a turn): REQ-B1-39's "schema validation of every tool
    result in the suite" (M4a.6). The SDK's own check covers the listed, shallow schema."""
    async with (
        mcp_http(app, key) as http,
        Client(streamable_http_client(f"{BASE}/v1/mcp", http_client=http), mode=mode) as client,
    ):
        call = client.call_tool

        async def checked(name: str, arguments: dict[str, Any] | None = None, *args: Any, **kwargs: Any) -> Any:
            result = await call(name, arguments, *args, **kwargs)
            result_violations(app, name, result)
            return result

        client.call_tool = checked  # type: ignore[method-assign]
        yield client


def result_violations(app: FastAPI, tool: str, result: Any) -> None:
    """Raise when ``result`` is not what §7.10 and §7.11 allow: one text block; ``structuredContent`` valid against
    the tool's full output schema, or the problem schema for an error (an Ask refusal is a turn)."""
    from jsonschema import Draft202012Validator

    from es.mcp.catalog import Catalog

    document = app.openapi()
    found = Catalog.build(app.state.es.registry, document).get(tool)
    if found is None:
        return  # an unknown tool is a JSON-RPC error, never a result
    assert [c.type for c in result.content] == ["text"], result.content  # one block; no resource_link
    body = result.structured_content
    assert body is not None, tool
    if not result.is_error or "data" in body:
        Draft202012Validator(found.full_output_schema).validate(body)
    else:
        problem = {"$ref": "#/components/schemas/Problem", "components": document["components"]}
        Draft202012Validator(problem).validate(body)


def envelope(method: str, params: Mapping[str, Any] | None = None, *, request_id: int | None = 1) -> dict[str, Any]:
    """A 2026-07-28 request: the protocol version and client capabilities ride in ``_meta`` (no handshake)."""
    meta = {"io.modelcontextprotocol/protocolVersion": CURRENT, "io.modelcontextprotocol/clientCapabilities": {}}
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": {**(params or {}), "_meta": meta}}
    if request_id is not None:
        body["id"] = request_id
    return body


async def probe(
    http: httpx2.AsyncClient,
    body: Any,
    *,
    method: str = "POST",
    headers: Mapping[str, str | None] | None = None,
    raw: bytes | None = None,
) -> httpx2.Response:
    """One request to ``/v1/mcp``. Modern-era headers (``MCP-Protocol-Version``, ``Mcp-Method``, ``Mcp-Name``) are
    derived from ``body`` unless ``headers`` sets them (``None`` as a value leaves one out)."""
    sent: dict[str, str | None] = {"accept": MCP_ACCEPT, "content-type": "application/json"}
    if isinstance(body, dict) and "method" in body:
        sent["mcp-protocol-version"] = CURRENT
        sent["mcp-method"] = body["method"]
        name = body.get("params", {}).get("name")
        if name is not None:
            sent["mcp-name"] = name
    sent.update(headers or {})
    content = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
    final = {k: v for k, v in sent.items() if v is not None}
    return await http.request(method, "/v1/mcp", content=content if method == "POST" else None, headers=final)


def tool_result(response: httpx2.Response) -> dict[str, Any]:
    """The JSON-RPC ``result`` of a response, in JSON or as its SSE stream's last event."""
    text = response.text
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
        text = data[-1]
    message: dict[str, Any] = json.loads(text)
    return message


def call_tool(app: FastAPI, key: str | None, name: str, arguments: Mapping[str, Any], *, mode: str = "auto") -> Any:
    """One ``tools/call`` through the SDK's client, from synchronous code (its own event loop and lifespan)."""

    async def body() -> Any:
        async with mcp_session(app, key, mode=mode) as client:
            return await client.call_tool(name, dict(arguments))

    return anyio.run(body)


async def mcp_stream(
    app: FastAPI, key: str, body: Mapping[str, Any], *, leave: asyncio.Event | None = None, give_up_s: float = 30.0
) -> Streamed:
    """One 2026-07-28 POST to ``/v1/mcp`` driven as an ASGI server does, with the application's lifespan running: what
    it sent, chunk by chunk with times (``tests.support.sse.Streamed``). The client leaves (``http.disconnect``) when
    ``leave`` is set; what is sent after that goes nowhere."""
    seen, gone, raw = Streamed(), leave or asyncio.Event(), json.dumps(body).encode()
    asked = False

    async def receive() -> dict[str, Any]:
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: Mapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            seen.status = message["status"]
            seen.headers = {k.decode(): v.decode() for k, v in message["headers"]}
            return
        if message["type"] != "http.response.body" or gone.is_set():
            return
        seen.sent.append((time.monotonic() - seen.started, message.get("body", b"").decode()))
        seen.complete = not message.get("more_body", False)

    headers = {
        "host": "testserver", "accept": MCP_ACCEPT, "content-type": "application/json",
        "content-length": str(len(raw)), "authorization": f"Bearer {key}", "mcp-protocol-version": CURRENT,
        "mcp-method": str(body["method"]),
    }  # fmt: skip
    name = (body.get("params") or {}).get("name")
    if name is not None:
        headers["mcp-name"] = str(name)
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": "/v1/mcp", "raw_path": b"/v1/mcp", "query_string": b"", "root_path": "",
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
        "client": ("testclient", 50000), "server": ("testserver", 80),
    }  # fmt: skip
    async with app.router.lifespan_context(app), asyncio.timeout(give_up_s):
        await app(scope, receive, send)
    seen.returned_at = time.monotonic() - seen.started
    return seen


def sse_messages(text: str) -> tuple[list[dict[str, Any]], int]:
    """The JSON-RPC messages of an MCP SSE response, in order, and the number of keep-alive comments."""
    messages, pings = [], 0
    for frame in text.replace("\r\n", "\n").split("\n\n"):
        lines = [line for line in frame.split("\n") if line]
        if lines and all(line.startswith(":") for line in lines):
            pings += 1
            continue
        data = [line[5:].strip() for line in lines if line.startswith("data:")]
        if data:
            messages.append(json.loads("".join(data)))
    return messages, pings
