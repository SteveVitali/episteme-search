"""MCP test clients (M4a.5): the SDK's client over the application in process, and raw JSON-RPC probes.

``mcp_session`` runs the application's lifespan (which runs the MCP session manager, Part 07 §7.9) and opens the SDK's
``Client`` on ``/v1/mcp`` through an ASGI transport, in either era (``mode="auto"`` negotiates 2026-07-28; ``"legacy"``
the handshake revisions). ``probe`` posts one raw request, so a test can send what a conforming client never would (a
header mismatch, an unsupported revision, a foreign ``Origin``).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx2
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

__all__ = ["BASE", "CURRENT", "MCP_ACCEPT", "call_tool", "envelope", "mcp_http", "mcp_session", "probe", "tool_result"]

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
    async with (
        mcp_http(app, key) as http,
        Client(streamable_http_client(f"{BASE}/v1/mcp", http_client=http), mode=mode) as client,
    ):
        yield client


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
