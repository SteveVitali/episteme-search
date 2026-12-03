"""EP-16 ``GET /v1/versions`` (Part 01 §1.4.5): public, every dated version, ``public, max-age=300``."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from es.api.envelope import EnvelopeKind, PublicEnvelope
from es.api.registry import EndpointClass, EndpointEntry, Metering
from es.api.strict import EndpointRequest
from es.shell.admission import AdmissionContext

__all__ = ["ENTRY", "VersionItem", "VersionsData", "VersionsRequest"]


class VersionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    released_on: str
    deprecated_on: str | None
    sunset_on: str | None
    notes: str


class VersionsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current: str
    versions: list[VersionItem]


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
