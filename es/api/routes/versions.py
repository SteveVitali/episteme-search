"""EP-16 ``GET /v1/versions`` (Part 01 §1.4.5): public, every dated version, ``public, max-age=300``."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from es.api.envelope import EnvelopeKind, PublicEnvelope
from es.api.registry import EndpointClass, EndpointEntry, Metering
from es.api.strict import EndpointRequest
from es.api.wire import NEVER, DateOnly
from es.shell.admission import AdmissionContext

__all__ = ["ENTRY", "VersionItem", "VersionsData", "VersionsRequest"]


class VersionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(json_schema_extra=NEVER)
    released_on: DateOnly = Field(json_schema_extra=NEVER)
    deprecated_on: DateOnly | None = Field(json_schema_extra=NEVER)
    sunset_on: DateOnly | None = Field(json_schema_extra=NEVER)
    notes: str = Field(json_schema_extra=NEVER)


class VersionsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current: str = Field(json_schema_extra=NEVER)
    versions: list[VersionItem] = Field(json_schema_extra=NEVER)


class VersionsRequest(EndpointRequest):
    """No parameters: any query parameter or body is refused."""


async def list_versions(ctx: AdmissionContext) -> PublicEnvelope[VersionsData]:
    versions = ctx.extras["versions"]
    items = [
        VersionItem(
            version=v.version,
            released_on=v.released_on.isoformat(),
            deprecated_on=v.deprecated_on.isoformat() if v.deprecated_on else None,
            sunset_on=v.sunset_on.isoformat() if v.sunset_on else None,
            notes=v.notes,
        )
        for v in versions
    ]
    return PublicEnvelope[VersionsData](data=VersionsData(current=versions[-1].version, versions=items))


ENTRY = EndpointEntry(
    endpoint_id=16,
    method="GET",
    path="/v1/versions",
    success_status=200,
    scope=None,
    metering=(Metering("default", None, EndpointClass.UNMETERED),),
    mcp_tool=None,
    idempotent_post=False,
    request_model=VersionsRequest,
    response_model=PublicEnvelope[VersionsData],
    handler=list_versions,
    envelope=EnvelopeKind.PUBLIC,
    summary="List the API's dated versions",
)
