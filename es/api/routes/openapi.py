"""EP-17 ``GET /v1/openapi.json`` (Part 01 §1.4.6): public, the OpenAPI 3.1 document, ``public, max-age=300``.

The body is the document itself, not an envelope: it describes the shapes the running application serves (one set,
under every served version; a version's committed snapshot is ``docs/api/openapi-<version>.json``). It is generated
once per application and holds nothing specific to a caller.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from es.api.envelope import EnvelopeKind
from es.api.registry import EndpointClass, EndpointEntry, Metering
from es.api.strict import EndpointRequest
from es.api.wire import NEVER
from es.shell.admission import AdmissionContext

__all__ = ["ENTRY", "OpenApiDocument", "OpenApiRequest"]


class OpenApiDocument(BaseModel):
    """An OpenAPI 3.1 document: its top-level members; their content is the OpenAPI Specification's."""

    model_config = ConfigDict(extra="forbid")

    openapi: str = Field(json_schema_extra=NEVER)
    info: dict[str, Any] = Field(json_schema_extra=NEVER)
    servers: list[dict[str, Any]] = Field(json_schema_extra=NEVER)
    paths: dict[str, Any] = Field(json_schema_extra=NEVER)
    components: dict[str, Any] = Field(json_schema_extra=NEVER)


class OpenApiRequest(EndpointRequest):
    """No parameters: any query parameter or body is refused."""


async def openapi_document(ctx: AdmissionContext) -> OpenApiDocument:
    return OpenApiDocument.model_validate(ctx.extras["openapi"]())


ENTRY = EndpointEntry(
    endpoint_id=17,
    method="GET",
    path="/v1/openapi.json",
    success_status=200,
    scope=None,
    metering=(Metering("default", None, EndpointClass.UNMETERED),),
    mcp_tool=None,
    idempotent_post=False,
    request_model=OpenApiRequest,
    response_model=OpenApiDocument,
    handler=openapi_document,
    envelope=EnvelopeKind.PUBLIC,
    summary="The OpenAPI 3.1 document of this API",
)
