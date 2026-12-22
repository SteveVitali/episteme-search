"""EP-02 ``GET /v1/documents/{document_id}`` and EP-03 ``GET /v1/documents`` (spec Part 01 §1.10.2, §1.10.3, §1.5.1,
§1.6.3, §1.9; Part 03 §3.3, §3.5.4, §3.10; Part 04 §4.8; Part 06 §6.8; REQ-B1-23, REQ-B1-19, REQ-A3-30, REQ-C3-11;
I-1, I-2, I-11).

Each request reads in one ``REPEATABLE READ`` snapshot (``es.search.pipeline.snapshot``): the watermark, the window
start and ``ingested_through``; the display policy; the requested ids followed through ``document_aliases``
(``es.api.merged.resolve_merged``, which adds ``document-merged`` with the ids as requested); the valid cache rows of
the one validity read (``es.api.summaries``); and the documents through M1.3's projection, which reads only
``listable_documents``. Nothing here generates a summary or calls a model or Voyage.

- **EP-02**: the ``Document``; an unknown, removed, expired or pending document (one that is not listable, a merged id
  whose survivor is not listable included) is the one 404 ``not-found`` an id never stored gets.
- **EP-03**: exactly one of ``url`` or ``ids`` (neither or both: 400 naming both). ``url`` is an absolute http(s) URL
  of at most 2,048 characters, canonicalized by ingest's own function (``es.ingest.canon.canonicalize``,
  ``url_canon/1``) and matched on ``url_key_hash`` in ``listable_documents``: 0 or 1 nodes. ``ids`` holds at most 25
  ``doc_`` ids without repeats: nodes in request order, one per document, merged ids resolved, the ids that matched
  nothing listed in ``ids-not-found``. ``first`` and ``after`` are unknown parameters, so refused; it never lists the
  corpus. Each edge's cursor is an opaque keyset cursor of its position; the list never has a next page (ADR-043 §4).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from pydantic import Field, field_validator

from es.api.cursors import KeysetCursor, params_hash
from es.api.envelope import Connection, Edge, EnvelopeKind, PageInfo, SingleEnvelope
from es.api.merged import resolve_merged
from es.api.problems import InvalidParam, invalid_request, not_found
from es.api.projection import Document, DocumentCard, load_cards, load_document, read_display_policy
from es.api.registry import EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.routes.search import freshness
from es.api.services import services, unavailable
from es.api.strict import EndpointRequest, StrictModel, TypedId
from es.api.summaries import cached_summaries
from es.db.aliases import BY_URL_SQL
from es.ids import IdPrefix, format_id, url_key_hash
from es.ingest.canon import canonicalize
from es.search.pipeline import snapshot
from es.shell.admission import AdmissionContext

__all__ = ["DOCUMENTS_ENTRY", "DOCUMENT_ENTRY", "DocumentsPage", "DocumentsQuery"]

URL_MAX, IDS_MAX = 2048, 25  # §1.10.3
NOT_FOUND_MESSAGE = "Some requested ids matched no document."
ONE_OF = "exactly one of url or ids is required"

DocumentId = TypedId(IdPrefix.DOCUMENT)

# ---- EP-02 ---------------------------------------------------------------------------------------------------


class DocumentPath(StrictModel):
    document_id: DocumentId  # type: ignore[valid-type]


class DocumentRequest(EndpointRequest):
    path: DocumentPath


async def read_document(ctx: AdmissionContext) -> SingleEnvelope[Document]:
    requested: UUID = ctx.parsed.path.document_id  # type: ignore[union-attr]
    svc = services(ctx)
    try:
        async with svc.connections.connection() as conn, snapshot(conn) as view:
            policy = await read_display_policy(conn)
            [document_id] = await resolve_merged(conn, [requested], ctx.notices, parameter="document_id")
            summaries = await cached_summaries(conn, [document_id], await svc.summary_versions.read(conn))
            document = await load_document(conn, document_id, policy, summaries.get(document_id))
    except psycopg.Error as exc:
        raise unavailable() from exc
    if document is None:
        raise not_found()
    return SingleEnvelope[Document](
        data=document, read_model_watermark=view.watermark,
        freshness=freshness(view.window_start, view.ingested_through, svc.clock.now()), notices=ctx.notices.as_list(),
    )  # fmt: skip


# ---- EP-03 ---------------------------------------------------------------------------------------------------


class DocumentsQuery(StrictModel):
    url: str | None = Field(default=None, min_length=1, max_length=URL_MAX)
    ids: list[DocumentId] | None = Field(default=None, min_length=1, max_length=IDS_MAX)  # type: ignore[valid-type]

    @field_validator("url")
    @classmethod
    def _absolute_http(cls, value: str | None) -> str | None:
        """An absolute http(s) URL that ``url_canon/1`` accepts (§4.8)."""
        if value is not None:
            try:
                canonicalize(value)
            except ValueError:
                raise ValueError("an absolute http(s) URL") from None
        return value

    @field_validator("ids")
    @classmethod
    def _no_repeats(cls, value: list[UUID] | None) -> list[UUID] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("an id is repeated")
        return value


class DocumentsRequest(EndpointRequest):
    query: DocumentsQuery


class DocumentsPage(Connection[DocumentCard]):
    """A connection of ``DocumentCard`` nodes that never has a next page (§1.10.3)."""


async def list_documents(ctx: AdmissionContext) -> DocumentsPage:
    query: DocumentsQuery = ctx.parsed.query  # type: ignore[union-attr]
    if (query.url is None) == (query.ids is None):
        reason = ONE_OF if query.url is None else f"{ONE_OF}, not both"
        raise invalid_request("The request has invalid parameters.", [InvalidParam(name=n, reason=reason)
                                                                       for n in ("url", "ids")])  # fmt: skip
    svc = services(ctx)
    try:
        async with svc.connections.connection() as conn, snapshot(conn) as view:
            policy = await read_display_policy(conn)
            if query.url is not None:
                key = url_key_hash(canonicalize(query.url).url_key)
                found = await (await conn.execute(BY_URL_SQL, {"hash": key})).fetchone()
                requested, parameter = ([found[0]] if found else []), "url"
            else:
                requested, parameter = list(query.ids or ()), "ids"
            resolved = await resolve_merged(conn, requested, ctx.notices, parameter=parameter)
            wanted = list(dict.fromkeys(resolved))
            summaries = await cached_summaries(conn, wanted, await svc.summary_versions.read(conn))
            cards = await load_cards(conn, wanted, policy, summaries)
    except psycopg.Error as exc:
        raise unavailable() from exc
    shown = {UUID(c.document_id.removeprefix("doc_")) for c in cards}
    missing = [format_id(IdPrefix.DOCUMENT, r) for r, s in zip(requested, resolved, strict=True) if s not in shown]
    if query.ids is not None and missing:
        ctx.notices.add("ids-not-found", NOT_FOUND_MESSAGE, path="ids", details={"ids": missing})
    digest = params_hash(DOCUMENTS_ENTRY.endpoint_id, query.model_dump(mode="python"))
    edges = [
        Edge[DocumentCard](node=card, cursor=KeysetCursor(DOCUMENTS_ENTRY.endpoint_id, (n,), digest).encode())
        for n, card in enumerate(cards, start=1)
    ]
    return DocumentsPage(
        edges=edges,
        page_info=PageInfo(
            has_next_page=False,
            has_previous_page=False,
            start_cursor=edges[0].cursor if edges else None,
            end_cursor=edges[-1].cursor if edges else None,
        ),
        read_model_watermark=view.watermark,
        freshness=freshness(view.window_start, view.ingested_through, svc.clock.now()),
        notices=ctx.notices.as_list(),
    )


def _entry(**members: Any) -> EndpointEntry:
    return EndpointEntry(
        method="GET", success_status=200, scope=Scope.READ_DOCUMENTS, mcp_tool="get_document", idempotent_post=False,
        carries_documents=True, **members,
    )  # fmt: skip


DOCUMENT_ENTRY = _entry(
    endpoint_id=2,
    path="/v1/documents/{document_id}",
    metering=(Metering("default", Quota.READ_DAILY, EndpointClass.LIVE_READ),),
    request_model=DocumentRequest,
    response_model=SingleEnvelope[Document],
    handler=read_document,
    envelope=EnvelopeKind.SINGLE,
    summary="Read one document",
)
DOCUMENTS_ENTRY = _entry(
    endpoint_id=3,
    path="/v1/documents",
    metering=(Metering("default", Quota.READ_DAILY, EndpointClass.LIST_PAGE),),
    request_model=DocumentsRequest,
    response_model=DocumentsPage,
    handler=list_documents,
    envelope=EnvelopeKind.LIST,
    summary="Look documents up by URL or by ids",
)
