"""EP-07 ``GET /v1/sources`` (spec Part 01 §1.10.5, §1.9.1 ``Source``, §1.9.2, §1.6.4; REQ-B1-29, REQ-B1-08).

The in-scope outlets of the current registry version (Part 02 §2.4), ordered by ``name``, then ``source_id``: the
case-folded name, then the name, then the id, each in the ``C`` collation, so the order and the keyset comparison agree
on every server. Filtered by ``q`` (a case-insensitive substring of the name) and ``domain`` (an exact registrable
domain), combined with AND. Keyset pagination: the cursor binds the endpoint, the sort key of its item and the hash of
the other parameters; a malformed cursor, or one sent with different parameters, is 400 ``invalid-cursor``.
``document_count`` and ``newest_published_at`` come from ``outlet_window_stats`` (Part 03 §3.5);
``home_jurisdiction.level`` from the registry scope; ``rights.ai_input`` is the outlet default (deny for a
``metadata_only``, ``crawl_blocked`` or ``summary_disabled`` outlet, Part 02 §2.5). There is no
``/v1/sources/{source_id}`` route: that path is left to Episteme's Source profile (§1.15).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from es.api.cursors import InvalidCursorError, KeysetCursor, invalid_cursor, params_hash, same_hash
from es.api.envelope import Connection, Edge, EnvelopeKind, PageInfo
from es.api.projection import Provenance, Rights
from es.api.registry import EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.routes.search import registrable_domain
from es.api.services import services, unavailable
from es.api.strict import EndpointRequest, StrictModel
from es.api.wire import METADATA, NEVER, PublisherTime
from es.ids import IdPrefix, format_id
from es.shell.admission import AdmissionContext

__all__ = ["ENDPOINT_ID", "ENTRY", "LEVELS", "LIST_SQL", "Source", "SourcesQuery"]

ENDPOINT_ID = 7
FIRST_DEFAULT, FIRST_MAX = 25, 100  # §1.6.4, keyset lists
LEVELS = {"national": "federal", "government": "federal", "wire": "federal", "state": "state", "local": "local"}


class SourcesQuery(StrictModel):
    q: str | None = Field(default=None, min_length=1, max_length=100)
    domain: Annotated[str, BeforeValidator(registrable_domain)] | None = None
    first: int = Field(default=FIRST_DEFAULT, ge=1, le=FIRST_MAX)
    after: str | None = Field(default=None, min_length=1, max_length=1024)


class SourcesRequest(EndpointRequest):
    query: SourcesQuery = SourcesQuery()


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Jurisdiction(_Wire):
    country: Literal["US"] = Field(json_schema_extra=NEVER)
    level: Literal["federal", "state", "local"] = Field(json_schema_extra=NEVER)
    subdivision: None = Field(json_schema_extra=NEVER)


class Source(_Wire):
    source_id: str = Field(json_schema_extra=NEVER)
    source_key: str = Field(json_schema_extra=NEVER)  # "domain:<registrable domain>", Episteme's form
    name: str = Field(json_schema_extra=METADATA)
    domain: str = Field(json_schema_extra=NEVER)
    home_jurisdiction: Jurisdiction = Field(json_schema_extra=NEVER)
    language: list[str] = Field(json_schema_extra=NEVER)
    document_count: int = Field(ge=0, json_schema_extra=NEVER)  # listable documents now
    newest_published_at: PublisherTime | None = Field(json_schema_extra=NEVER)
    rights: Rights = Field(json_schema_extra=NEVER)  # the outlet default
    provenance: Provenance = Field(json_schema_extra=NEVER)


# EP-07's query; the coverage page reads through it too (Part 08 §8.9; es.console.coverage).
LIST_SQL = """
SELECT o.outlet_id, o.source_key, o.name, o.domain, o.scope::text AS scope, o.language,
       coalesce(s.document_count, 0) AS document_count, s.newest_published_at,
       (o.rights_class = 'metadata_only' OR o.crawl_blocked OR o.summary_disabled) AS denies,
       (SELECT seq FROM ingest_clock) AS watermark
  FROM outlets o LEFT JOIN outlet_window_stats s USING (outlet_id)
 WHERE o.in_scope AND o.registry_version = (SELECT max(registry_version) FROM outlet_registry_versions)
   AND (%(q)s::text IS NULL OR strpos(lower(o.name), lower(%(q)s::text)) > 0)
   AND (%(domain)s::text IS NULL OR o.domain = %(domain)s::text)
   AND (%(after_name)s::text IS NULL
        OR (lower(o.name) COLLATE "C", o.name COLLATE "C", o.outlet_id)
           > (lower(%(after_name)s::text) COLLATE "C", %(after_name)s::text COLLATE "C", %(after_id)s::uuid))
 ORDER BY lower(o.name) COLLATE "C", o.name COLLATE "C", o.outlet_id
 LIMIT %(limit)s
"""
_WATERMARK = "SELECT seq FROM ingest_clock"


def _source(row: dict[str, Any]) -> Source:
    source_id = format_id(IdPrefix.SOURCE, row["outlet_id"])
    return Source(
        source_id=source_id, source_key=row["source_key"], name=row["name"], domain=row["domain"],
        home_jurisdiction=Jurisdiction(country="US", level=LEVELS[row["scope"]], subdivision=None),  # type: ignore[arg-type]
        language=[row["language"]], document_count=row["document_count"],
        newest_published_at=row["newest_published_at"],
        rights=Rights(ai_input="deny" if row["denies"] else "allow"),
        provenance=Provenance(
            source_id=source_id, source_version=None, retrieved_at=None, derivation="resolved", method_kind="human",
            derived_from=[], citation_verdict=None,
        ),
    )  # fmt: skip


async def list_sources(ctx: AdmissionContext) -> Connection[Source]:
    query: SourcesQuery = ctx.parsed.query  # type: ignore[union-attr]
    digest = params_hash(ENDPOINT_ID, query.model_dump(mode="python"))
    after_name: str | None = None
    after_id: UUID | None = None
    if query.after is not None:
        try:
            cursor = KeysetCursor.decode(query.after, endpoint_id=ENDPOINT_ID, key_types=(str, str))
            after_id = UUID(str(cursor.key[1]))
        except InvalidCursorError, ValueError:
            raise invalid_cursor() from None
        if not same_hash(cursor.params_hash, digest):
            raise invalid_cursor()
        after_name = str(cursor.key[0])
    svc = services(ctx)
    params = {"q": query.q, "domain": query.domain, "after_name": after_name, "after_id": after_id,
              "limit": query.first + 1}  # fmt: skip
    try:
        async with svc.connections.connection() as conn, conn.transaction():
            async with conn.cursor(row_factory=dict_row) as cur:
                rows = await (await cur.execute(LIST_SQL, params)).fetchall()
            watermark = rows[0]["watermark"] if rows else (await (await conn.execute(_WATERMARK)).fetchone() or (0,))[0]
    except psycopg.Error as exc:
        raise unavailable() from exc
    more = len(rows) > query.first
    edges = [
        Edge[Source](
            node=_source(r),
            cursor=KeysetCursor(ENDPOINT_ID, (r["name"], str(r["outlet_id"])), digest).encode(),
        )
        for r in rows[: query.first]
    ]
    return Connection[Source](
        edges=edges,
        page_info=PageInfo(
            has_next_page=more,
            has_previous_page=query.after is not None,
            start_cursor=edges[0].cursor if edges else None,
            end_cursor=edges[-1].cursor if edges else None,
        ),
        read_model_watermark=int(watermark),
        notices=ctx.notices.as_list(),
    )


ENTRY = EndpointEntry(
    endpoint_id=ENDPOINT_ID,
    method="GET",
    path="/v1/sources",
    success_status=200,
    scope=Scope.READ_DOCUMENTS,
    metering=(Metering("default", Quota.READ_DAILY, EndpointClass.LIST_PAGE),),
    mcp_tool="list_sources",
    idempotent_post=False,
    request_model=SourcesRequest,
    response_model=Connection[Source],
    handler=list_sources,
    envelope=EnvelopeKind.LIST,
    summary="List the in-scope sources",
)
