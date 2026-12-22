"""EP-18 ``POST /v1/mcp`` (Part 01 §1.2.1, §1.14; Part 07 §7.9 to §7.13): the registry's entry for the MCP endpoint.

The entry gives the endpoint what every catalog row has: its id (the usage ledger's ``endpoint_id`` 18 for the
unmetered MCP methods, §8.6), its method and path (step 2's routing: 404, 405 with ``Allow: POST``, 413, 415), no
single scope (each tool's scope is its REST twin's, checked per call) and the ``unmetered`` class. Its route is not
``es.api.app``'s ``_endpoint``: it is the SDK's ASGI application behind ``es.mcp.transport.McpEndpoint``, which runs
steps 4 to 6 before the SDK. The JSON-RPC body is described by MCP's own discovery (``server/discover``,
``tools/list``), not by the OpenAPI document, which leaves EP-18 out (ADR-065).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from es.api.envelope import EnvelopeKind
from es.api.registry import EndpointClass, EndpointEntry, Metering
from es.api.strict import EndpointRequest
from es.shell.admission import AdmissionContext

__all__ = ["ENDPOINT_ID", "ENTRY", "JsonRpcAnswer", "McpRequest"]

ENDPOINT_ID = 18


class McpRequest(EndpointRequest):
    """No path, query or body model of the REST kind: the body is one JSON-RPC request, which the SDK parses."""


class JsonRpcAnswer(BaseModel):
    """The success body's shape for the registry's rules (a 200 has a body); the SDK writes it, never ``_render``."""

    model_config = ConfigDict(extra="allow")

    jsonrpc: str


async def _not_routed(ctx: AdmissionContext) -> Any:
    raise RuntimeError("EP-18 is served by es.mcp.transport, never by the REST route")


ENTRY = EndpointEntry(
    endpoint_id=ENDPOINT_ID,
    method="POST",
    path="/v1/mcp",
    success_status=200,
    scope=None,
    metering=(Metering("unmetered", None, EndpointClass.UNMETERED),),
    mcp_tool=None,
    idempotent_post=False,
    request_model=McpRequest,
    response_model=JsonRpcAnswer,
    handler=_not_routed,
    envelope=EnvelopeKind.SINGLE,
    summary="The MCP server (Streamable HTTP, stateless)",
)
