"""EP-04 ``GET /v1/documents/{document_id}/similar`` (spec Part 01 §1.10.4, §1.6.4; Part 05 §5.7, §5.8; REQ-B1-24,
REQ-C2-18, REQ-B1-19; I-2, I-13).

Parameters are EP-01's filters and paging with EP-01's rules (``published_after``, ``published_before``, ``sources``,
``exclude_sources``, ``first``, ``after``); collapse is always on, so there is no ``collapse_syndicated``. Quota, class
and units are EP-01's two variants.

**A first page** resolves the sources as EP-01 does, runs §5.8 steps 1 to 3 (``es.search.similar``: the anchor, a
merged id followed to its survivor with ``document-merged``, the scan on its stored vector, collapse), then step 4 in
one ``READ COMMITTED`` transaction: the frozen set (``kind`` ``similar``, the resolved anchor, ``retrieval``
``semantic``) and page 1 hydrated through ``listable_documents`` (M1.6b's ``hydrate``). Not listable: 404
``not-found``; no vector in the active space: 409 ``similar-not-available``, ``reason: "no_embedding"``.

**A later page** checks the cursor's parameter hash, finds the set of this account that has not expired, compares its
kind and its anchor with the path's id as resolved now, and hydrates the ids after the cursor's rank: removals are
re-applied, nothing is scanned, embedded or sent to a model. Any mismatch is the one 400 ``invalid-cursor``. No Voyage
or model client is reachable from this module.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

import psycopg
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from es.api.cursors import FrozenCursor, InvalidCursorError, invalid_cursor, params_hash, same_hash
from es.api.envelope import Connection, EnvelopeKind, Freshness, Notices
from es.api.merged import add_merged_notice
from es.api.problems import ProblemError, not_found
from es.api.projection import read_display_policy
from es.api.registry import METERING_VARIANT, EndpointEntry, Scope
from es.api.routes.documents import DocumentId
from es.api.routes.search import (
    FIRST_DEFAULT,
    FIRST_MAX,
    FIRST_PAGE,
    LATER_PAGE,
    MAX_SOURCES,
    Bound,
    Hit,
    SearchHit,
    SourceValue,
    account_of,
    freshness,
    freshness_of,
    frozen_page,
    hydrate,
    page_variant,
    parameter_notices,
    resolve_sources,
)
from es.api.services import ApiServices, services, unavailable
from es.api.strict import EndpointRequest, StrictModel
from es.api.wire import NEVER, ServiceTime
from es.db.aliases import survivors_of
from es.ids import IdPrefix, format_id
from es.search.frozen import FrozenSet, freeze, lookup
from es.search.similar import AnchorNotFoundError, NoEmbeddingError, SimilarDocuments, SimilarRequest
from es.shell.admission import AdmissionContext

__all__ = ["ENDPOINT_ID", "ENTRY", "SimilarPage", "SimilarQuery"]

ENDPOINT_ID = 4


class SimilarPath(StrictModel):
    document_id: DocumentId  # type: ignore[valid-type]


class SimilarQuery(StrictModel):
    published_after: Bound | None = None
    published_before: Bound | None = None
    sources: list[SourceValue] | None = Field(default=None, max_length=MAX_SOURCES)
    exclude_sources: list[SourceValue] | None = Field(default=None, max_length=MAX_SOURCES)
    first: int = Field(default=FIRST_DEFAULT, ge=1, le=FIRST_MAX)
    after: str | None = Field(default=None, min_length=1, max_length=1024)

    @field_validator("published_before")
    @classmethod
    def _later(cls, value: datetime | None, info: ValidationInfo) -> datetime | None:
        after = info.data.get("published_after")
        if value is not None and after is not None and value <= after:
            raise ValueError("must be later than published_after")
        return value


class SimilarRequestModel(EndpointRequest):
    path: SimilarPath
    query: SimilarQuery


class SimilarMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(json_schema_extra=NEVER)  # the anchor served (the survivor of a merged id)
    total_results: int = Field(ge=0, le=100, json_schema_extra=NEVER)  # the frozen set's size
    expires_at: ServiceTime = Field(json_schema_extra=NEVER)  # when its cursors stop working


class SimilarPage(Connection[SearchHit]):
    similar: SimilarMeta = Field(json_schema_extra=NEVER)


def _hash(requested: UUID, query: SimilarQuery) -> bytes:
    return params_hash(ENDPOINT_ID, {"document_id": str(requested), **query.model_dump(mode="python")})


def _no_embedding() -> ProblemError:
    return ProblemError(
        "similar-not-available", "The document's embedding is pending; try again later.",
        extensions={"reason": "no_embedding"},
    )  # fmt: skip


def _page(
    ctx: AdmissionContext, frozen: FrozenSet, hits: list[Hit], *, after: bool, more: bool, fresh: Freshness
) -> SimilarPage:
    edges, info = frozen_page(ctx, frozen, hits, after_given=after, more=more)
    if frozen.anchor_id is None:  # a similar set always has its anchor (es.search.frozen)
        raise invalid_cursor()
    meta = SimilarMeta(
        document_id=format_id(IdPrefix.DOCUMENT, frozen.anchor_id), total_results=len(frozen.document_ids),
        expires_at=frozen.expires_at,
    )  # fmt: skip
    return SimilarPage(
        edges=edges, page_info=info, similar=meta, read_model_watermark=frozen.watermark, freshness=fresh,
        notices=ctx.notices.as_list(),
    )  # fmt: skip


async def _first_page(ctx: AdmissionContext, svc: ApiServices, requested: UUID, query: SimilarQuery) -> SimilarPage:
    try:
        async with svc.connections.connection() as conn:
            resolved = await resolve_sources(conn, query.sources, query.exclude_sources)
        request = SimilarRequest(
            requested, query.published_after, query.published_before, resolved.sources, resolved.exclude
        )
        result = await SimilarDocuments(svc.connections, svc.pipeline.settings.dense).find(request)  # steps 1 to 3
    except AnchorNotFoundError:
        raise not_found() from None
    except NoEmbeddingError:
        raise _no_embedding() from None
    except psycopg.Error as exc:
        raise unavailable() from exc
    notices = parameter_notices(query, resolved, result.window_start)
    add_merged_notice(notices, [requested] if result.merged else [], parameter="document_id")
    now = svc.clock.now()
    try:
        async with svc.connections.connection() as conn, conn.transaction():  # step 4, READ COMMITTED
            policy = await read_display_policy(conn)
            frozen = await freeze(
                conn, account_id=account_of(ctx), retrieval="semantic", watermark=result.watermark, items=result.items,
                notices=_dicts(notices), params_hash=_hash(requested, query), now=now, lifetime=svc.lifetime,
                kind="similar", anchor_id=result.anchor,
            )  # fmt: skip
            hits, more = await hydrate(conn, frozen, 0, query.first, policy, versions=svc.summary_versions)
    except psycopg.Error as exc:
        raise unavailable() from exc
    fresh = freshness(result.window_start, result.ingested_through, now)
    return _page(ctx, frozen, hits, after=False, more=more, fresh=fresh)


def _dicts(notices: Notices) -> list[dict[str, object]]:
    return [n.model_dump(mode="json", exclude_none=True) for n in notices.as_list()]


async def _later_page(ctx: AdmissionContext, svc: ApiServices, requested: UUID, query: SimilarQuery) -> SimilarPage:
    try:
        cursor = FrozenCursor.decode(query.after or "")
    except InvalidCursorError:
        raise invalid_cursor() from None
    digest = _hash(requested, query)
    if not same_hash(cursor.params_hash, digest):
        raise invalid_cursor()
    try:
        async with svc.connections.connection() as conn, conn.transaction():
            anchor = (await survivors_of(conn, [requested])).get(requested, requested)
            frozen = await lookup(conn, cursor.set_id, account_of(ctx), svc.clock.now())
            if (
                frozen is None or frozen.kind != "similar" or frozen.anchor_id != anchor
                or not same_hash(frozen.params_hash, digest) or cursor.rank > len(frozen.document_ids)
            ):  # fmt: skip
                raise invalid_cursor()
            policy = await read_display_policy(conn)
            hits, more = await hydrate(conn, frozen, cursor.rank, query.first, policy, versions=svc.summary_versions)
            fresh = await freshness_of(conn)
    except psycopg.Error as exc:
        raise unavailable() from exc
    return _page(ctx, frozen, hits, after=True, more=more, fresh=fresh)


async def similar(ctx: AdmissionContext) -> SimilarPage:
    parsed = ctx.parsed
    requested: UUID = parsed.path.document_id  # type: ignore[union-attr]
    query: SimilarQuery = parsed.query  # type: ignore[union-attr]
    svc = services(ctx)
    if query.after is None:
        ctx.extras[METERING_VARIANT] = FIRST_PAGE.variant
        return await _first_page(ctx, svc, requested, query)
    ctx.extras[METERING_VARIANT] = LATER_PAGE.variant
    return await _later_page(ctx, svc, requested, query)


ENTRY = EndpointEntry(
    endpoint_id=ENDPOINT_ID,
    method="GET",
    path="/v1/documents/{document_id}/similar",
    success_status=200,
    scope=Scope.READ_DOCUMENTS,
    metering=(FIRST_PAGE, LATER_PAGE),  # "as EP-01" (§1.2.1)
    mcp_tool=None,  # the tool map is M4a.5's (Part 07 §7.10)
    idempotent_post=False,
    request_model=SimilarRequestModel,
    response_model=SimilarPage,
    handler=similar,
    envelope=EnvelopeKind.LIST,
    carries_documents=True,
    summary="Documents similar to one document",
    variant_of=page_variant,
)
