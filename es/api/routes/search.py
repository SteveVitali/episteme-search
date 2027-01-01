"""EP-01 ``GET /v1/search`` (spec Part 01 §1.10.1, §1.6; Part 05 §5.1.3 steps 10 and 11, §5.4, §5.7; REQ-B1-20,
REQ-B1-08, REQ-C2-10, REQ-C2-17, REQ-C1-23; I-1, I-2, I-9).

**A first page** resolves ``sources`` and ``exclude_sources`` (a ``src_`` id or a registrable domain each; an unknown
value matches nothing and is reported as ``unknown-source``; when ``sources`` resolves to nothing the result is empty,
never unfiltered), runs M1.6a's pipeline (steps 2 to 9), then step 10 in one ``READ COMMITTED`` transaction: the
frozen set is written (``es.search.frozen``; ``sort=newest`` stores the members by ``published_at`` descending, then
``document_id``) and page 1 is hydrated through ``listable_documents`` with ``copy_count``. Step 11 meters the Voyage
calls; a metering failure never fails the search. ``window-clamped`` is added when a date bound fell before the
window start read in the snapshot (a ``published_before`` at or before it gives an empty result).

**A later page** (``after``) decodes the frozen-set cursor, finds the set of this account that has not expired,
compares the parameter hash, then hydrates the ids after the cursor's rank through ``listable_documents``: a document
that fails is skipped and leaves a gap in ``rank``, the page fills from later ranks, and nothing is re-ranked, embedded
or sent to a model (§5.7.1). It answers with the set's watermark and notices. Any decoding failure or mismatch, another
account's set, and an expired or vanished one are the one 400 ``invalid-cursor``.

A database error in a leg, in freezing or in hydration is 503 ``service-unavailable`` (§5.11.3); zero results is 200.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol
from uuid import UUID

import psycopg
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationInfo, WithJsonSchema, field_validator

from es.api.cursors import FrozenCursor, InvalidCursorError, invalid_cursor, params_hash, same_hash
from es.api.envelope import Connection, Edge, EnvelopeKind, Freshness, Notices, PageInfo
from es.api.problems import ProblemError
from es.api.projection import DisplayPolicy, DocumentCard, load_cards, read_display_policy
from es.api.registry import METERING_VARIANT, EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.services import ApiServices, services, unavailable
from es.api.strict import EndpointRequest, StrictModel
from es.api.summaries import cached_summaries
from es.api.wire import NEVER, ServiceTime
from es.db.summaries import SummaryVersions
from es.ids import IdPrefix, InvalidIdError, parse_id
from es.search.frozen import FrozenSet, freeze, lookup, newest_order
from es.search.pipeline import SearchRequest, SearchResult, stored_instant
from es.search.query_embedding import Caller, RetrievalUnavailableError
from es.shell.admission import AdmissionContext

if TYPE_CHECKING:
    from es.shell.keys import KeyRecord

__all__ = [
    "ENDPOINT_ID",
    "ENTRY",
    "SearchHit",
    "SearchPage",
    "SearchQuery",
    "SearchRequestModel",
    "account_of",
    "caller_of",
    "freshness",
    "freshness_of",
    "frozen_page",
    "hydrate",
    "later_than_after",
    "notice_dicts",
    "page_variant",
    "parameter_notices",
    "registrable_domain",
    "resolve_sources",
]

log = logging.getLogger("es.api")


def _unavailable(step: str, exc: BaseException) -> ProblemError:
    """§5.11.3's 503 for a database failure in ``step``, logged by the failure's class and never its text (Q-28), so a
    503 says why (M4c.7b, ADR-093): the psycopg class behind a ``RetrievalUnavailableError`` (``QueryCanceled`` for a
    statement timeout, ``PoolTimeout`` for a pool that had no connection), else the error's own class. The line reads
    as ``es.api.app``'s for a failure that reaches the edge (``database unavailable on EP-01``), plus the step."""
    cause = exc.__cause__ if isinstance(exc, RetrievalUnavailableError) and exc.__cause__ is not None else exc
    log.error("database unavailable on %s %s: %s", ENTRY.ep_id, step, type(cause).__name__)
    return unavailable()


ENDPOINT_ID = 1
# §1.2.3's variants: a first page runs the pipeline (search_daily, live_read); a later page reads its frozen set.
FIRST_PAGE = Metering("first_page", Quota.SEARCH_DAILY, EndpointClass.LIVE_READ)
LATER_PAGE = Metering("later_page", Quota.READ_DAILY, EndpointClass.LIST_PAGE)
MAX_SOURCES = 25  # §1.10.1


def page_variant(parsed: Any) -> str:
    """Step 11's choice for EP-01 and EP-04 (``EndpointEntry.variant_of``): a request without ``after`` is a first
    page."""
    return FIRST_PAGE.variant if parsed.query.after is None else LATER_PAGE.variant


FIRST_DEFAULT, FIRST_MAX = 10, 25  # §1.6.4, frozen sets

# ---- the request (§1.10.1) -------------------------------------------------------------------------------------

_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d{1,6})?([Zz]|[+-]\d{2}:\d{2})$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DOMAIN = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


def _bound(value: Any) -> datetime:
    """An RFC 3339 date-time (with its offset) or ``YYYY-MM-DD``, which means ``T00:00:00Z``; held in UTC."""
    if not isinstance(value, str):
        raise ValueError("a date-time or a date")
    if _DATE.fullmatch(value):
        return datetime.combine(date.fromisoformat(value), time(0), tzinfo=UTC)
    if not _RFC3339.fullmatch(value):
        raise ValueError("an RFC 3339 date-time with its offset, or YYYY-MM-DD")
    return datetime.fromisoformat(value.upper()).astimezone(UTC)


def _source(value: Any) -> str:
    """A ``src_`` id or a registrable domain, compared lowercase; a malformed id or domain is refused (§1.5.3)."""
    if not isinstance(value, str):
        raise ValueError("a src_ id or a registrable domain")
    if value.startswith(f"{IdPrefix.SOURCE.value}_"):
        try:
            parse_id(value, IdPrefix.SOURCE)
        except InvalidIdError:
            raise ValueError("not a src_ id") from None
        return value
    return registrable_domain(value)


def registrable_domain(value: Any) -> str:
    """A registrable domain, lowercase (the form ``outlets.domain`` stores); anything else is refused (§1.5.3)."""
    lowered = value.lower() if isinstance(value, str) else ""
    if not _DOMAIN.fullmatch(lowered):
        raise ValueError("not a registrable domain")
    return lowered


def _flag(value: Any) -> bool:
    if value in ("true", True):
        return True
    if value in ("false", False):
        return False
    raise ValueError("true or false")


Bound = Annotated[
    datetime,
    BeforeValidator(_bound),
    WithJsonSchema({"type": "string", "description": "RFC 3339 date-time, or YYYY-MM-DD (T00:00:00Z)"}),
]
SourceValue = Annotated[str, BeforeValidator(_source)]
Flag = Annotated[bool, BeforeValidator(_flag), WithJsonSchema({"type": "boolean"})]


def later_than_after(value: datetime | None, info: ValidationInfo) -> datetime | None:
    """``published_before``'s rule in every request model that has the two bounds (EP-01, EP-04, EP-06)."""
    after = info.data.get("published_after")
    if value is not None and after is not None and value <= after:
        raise ValueError("must be later than published_after")
    return value


class SearchQuery(StrictModel):
    q: str = Field(min_length=1, max_length=500)
    retrieval: Literal["hybrid", "lexical", "semantic"] = "hybrid"
    published_after: Bound | None = None
    published_before: Bound | None = None
    sources: list[SourceValue] | None = Field(default=None, max_length=MAX_SOURCES)
    exclude_sources: list[SourceValue] | None = Field(default=None, max_length=MAX_SOURCES)
    sort: Literal["relevance", "newest"] = "relevance"
    collapse_syndicated: Flag = True
    first: int = Field(default=FIRST_DEFAULT, ge=1, le=FIRST_MAX)
    after: str | None = Field(default=None, min_length=1, max_length=1024)

    @field_validator("published_before")
    @classmethod
    def _later(cls, value: datetime | None, info: ValidationInfo) -> datetime | None:
        return later_than_after(value, info)


class SearchRequestModel(EndpointRequest):
    query: SearchQuery


# ---- the response (§1.9.1 SearchHit, §1.10.1) ------------------------------------------------------------------


class SearchHit(DocumentCard):
    """``DocumentCard & {rank, score}``: rank is 1-based in the frozen set, with gaps; score compares only within it."""

    rank: int = Field(ge=1, json_schema_extra=NEVER)
    score: float = Field(gt=0, le=1, json_schema_extra=NEVER)


class SearchMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retrieval: Literal["hybrid", "lexical", "semantic"] = Field(json_schema_extra=NEVER)  # the mode served
    sort: Literal["relevance", "newest"] = Field(json_schema_extra=NEVER)
    total_results: int = Field(ge=0, le=100, json_schema_extra=NEVER)  # the frozen set's size
    expires_at: ServiceTime = Field(json_schema_extra=NEVER)  # when its cursors stop working


class SearchPage(Connection[SearchHit]):
    search: SearchMeta = Field(json_schema_extra=NEVER)


# ---- sources -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Resolved:
    """``sources`` (None: no filter; an empty tuple: present and fully unknown, which matches nothing) and
    ``exclude_sources``, as outlet ids, with the values that matched no outlet."""

    sources: tuple[UUID, ...] | None
    exclude: tuple[UUID, ...]
    unknown_sources: tuple[str, ...]
    unknown_excluded: tuple[str, ...]


async def resolve_sources(
    conn: psycopg.AsyncConnection[Any], sources: Sequence[str] | None, excluded: Sequence[str] | None
) -> Resolved:
    """Each value to its outlet: a ``src_`` id by id, a domain by the registry's registrable domain. Only EP-07's
    sources count (in scope, current registry version); any other value is unknown and reported."""
    values = [*(sources or ()), *(excluded or ())]
    ids = [parse_id(v, IdPrefix.SOURCE) for v in values if v.startswith("src_")]
    domains = [v for v in values if not v.startswith("src_")]
    found: dict[str, UUID] = {}
    if values:
        rows = await (
            await conn.execute(
                "SELECT outlet_id, domain FROM outlets WHERE (outlet_id = ANY (%s::uuid[]) OR domain = ANY (%s)) "
                "AND in_scope AND registry_version = (SELECT max(registry_version) FROM outlet_registry_versions)",
                [ids, domains],
            )
        ).fetchall()
        for outlet_id, domain in rows:
            found[f"src_{outlet_id}"] = outlet_id
            found[domain] = outlet_id

    def ids_of(given: Sequence[str] | None) -> tuple[tuple[UUID, ...], tuple[str, ...]]:
        known = tuple(dict.fromkeys(found[v] for v in given or () if v in found))
        return known, tuple(dict.fromkeys(v for v in given or () if v not in found))

    kept, unknown = ids_of(sources)
    dropped, unknown_ex = ids_of(excluded)
    return Resolved(kept if sources is not None else None, dropped, unknown, unknown_ex)


# ---- hydration (Part 05 §5.4 "Re-check", §5.7.1 steps 2 and 3) ------------------------------------------------


_LISTABLE = "SELECT document_id FROM listable_documents WHERE document_id = ANY (%s::uuid[])"


@dataclass(frozen=True, slots=True)
class Hit:
    rank: int
    score: float
    card: DocumentCard


async def hydrate(
    conn: psycopg.AsyncConnection[Any],
    frozen: FrozenSet,
    after_rank: int,
    first: int,
    policy: DisplayPolicy,
    *,
    versions: SummaryVersions | None = None,
) -> tuple[list[Hit], bool]:
    """The first ``first`` listable documents after ``after_rank``, in the set's order, with their original ranks, and
    whether a listable document follows them. An id-only probe through ``listable_documents`` over the rest of the set
    (at most 100 ids) picks them; only those get cards (M1.3's projection, through the view again). A document that
    fails is skipped (a gap in ``rank``) and the page fills from later ranks; nothing is re-ranked. Each card's summary
    comes from the one validity read (``es.api.summaries``, M2.1) at ``versions``."""
    rest = list(enumerate(frozen.document_ids, start=1))[after_rank:]
    rows = await (await conn.execute(_LISTABLE, [[document_id for _, document_id in rest]])).fetchall()
    listable = {row[0] for row in rows}
    chosen = [(rank, document_id) for rank, document_id in rest if document_id in listable][: first + 1]
    page = chosen[:first]
    ids = [d for _, d in page]
    summaries = await cached_summaries(conn, ids, versions)
    cards = {card.document_id: card for card in await load_cards(conn, ids, policy, summaries)}
    hits: list[Hit] = []
    for rank, document_id in page:
        card = cards.get(f"{IdPrefix.DOCUMENT.value}_{document_id}")
        if card is not None:  # it left the view between the two statements: skipped like any other
            hits.append(Hit(rank, round(frozen.scores[rank - 1], 4), card))
    return hits, len(chosen) > first


async def freshness_of(conn: psycopg.AsyncConnection[Any]) -> Freshness:
    """A later page's freshness, read with the clock in its own statement (§1.6.2)."""
    row = await (
        await conn.execute(
            "SELECT now(), now() - (SELECT search_window()), "
            "(SELECT value FROM instance_state WHERE key = 'ingested_through')"
        )
    ).fetchone()
    if row is None:  # a SELECT without FROM returns one row
        raise psycopg.DataError("the freshness read returned no row")
    return freshness(row[1], stored_instant(row[2]), row[0])


def freshness(window_start: datetime | None, ingested_through: datetime | None, now: datetime) -> Freshness:
    """§1.6.2's members. With ``window_days`` unset the window is empty and starts now; with no file finished yet
    (``ingested_through`` absent) ingest is reported complete through the window start, which no document precedes
    (ADR-019 §5)."""
    start = window_start if window_start is not None else now
    return Freshness(ingested_through=ingested_through if ingested_through is not None else start, window_start=start)


# ---- the handler -------------------------------------------------------------------------------------------------


def _key(ctx: AdmissionContext) -> KeyRecord | None:
    """Step 5's key. Imported here: ``es.shell.keys`` imports the registry, which imports this module."""
    from es.shell.auth import outcome  # noqa: PLC0415

    return outcome(ctx).key


def account_of(ctx: AdmissionContext) -> UUID:
    """The calling key's account (a frozen set belongs to it)."""
    key = _key(ctx)
    if key is None:  # steps 4 to 7 admitted the request, so step 5 found the key
        raise RuntimeError("EP-01 reached without an authenticated key")
    return key.account_id


def caller_of(ctx: AdmissionContext) -> Caller:
    key = _key(ctx)
    return Caller(key.account_id if key else None, key.key_id if key else None, UUID(hex=ctx.request_id))


def notice_dicts(result: SearchResult, extra: Notices) -> list[dict[str, Any]]:
    notices = Notices()
    for n in result.notices:
        notices.add(n.code, n.message, details=dict(n.details))
    for notice in extra.as_list():
        notices.add(notice.code, notice.message, path=notice.path, details=notice.details)
    return [n.model_dump(mode="json", exclude_none=True) for n in notices.as_list()]


class DateBounds(Protocol):
    """A request's two date bounds (EP-01's and EP-04's queries)."""

    @property
    def published_after(self) -> datetime | None: ...
    @property
    def published_before(self) -> datetime | None: ...


def parameter_notices(query: DateBounds, resolved: Resolved, window_start: datetime | None) -> Notices:
    """``unknown-source`` and ``window-clamped`` for EP-01's filters (EP-04 shares them, M2.1)."""
    notices = Notices()
    for path, unknown in (("sources", resolved.unknown_sources), ("exclude_sources", resolved.unknown_excluded)):
        if unknown:
            notices.add(
                "unknown-source", "A source value matched no source.", path=path, details={"values": list(unknown)}
            )
    if window_start is not None:
        for path, bound in (("published_after", query.published_after), ("published_before", query.published_before)):
            clamped = bound is not None and (
                bound < window_start if path == "published_after" else bound <= window_start
            )
            if clamped:
                notices.add("window-clamped", "A date bound fell before window_start and was clamped to it.", path=path)
    return notices


def frozen_page(
    ctx: AdmissionContext, frozen: FrozenSet, hits: list[Hit], *, after_given: bool, more: bool
) -> tuple[list[Edge[SearchHit]], PageInfo]:
    """A frozen-set page's edges (each hit's cursor names the set, its rank and the hash) and page info; the set's
    notices are repeated into the request's (§5.7.1 step 3). EP-01 and EP-04 share it."""
    edges = [
        Edge[SearchHit](
            node=SearchHit(**dict(h.card), rank=h.rank, score=h.score),
            cursor=FrozenCursor(frozen.set_id, h.rank, frozen.params_hash).encode(),
        )
        for h in hits
    ]
    for n in frozen.notices:
        ctx.notices.add(n["code"], n["message"], path=n.get("path"), details=n.get("details"))
    info = PageInfo(
        has_next_page=more,
        has_previous_page=after_given,
        start_cursor=edges[0].cursor if edges else None,
        end_cursor=edges[-1].cursor if edges else None,
    )
    return edges, info


def _page(
    ctx: AdmissionContext, query: SearchQuery, frozen: FrozenSet, hits: list[Hit], *, more: bool, fresh: Freshness
) -> SearchPage:
    edges, info = frozen_page(ctx, frozen, hits, after_given=query.after is not None, more=more)
    return SearchPage(
        edges=edges,
        page_info=info,
        search=SearchMeta(
            retrieval=frozen.retrieval,  # type: ignore[arg-type]  # a retrieval_mode value, read back from the row
            sort=query.sort,
            total_results=len(frozen.document_ids),
            expires_at=frozen.expires_at,
        ),
        read_model_watermark=frozen.watermark,
        freshness=fresh,
        notices=ctx.notices.as_list(),
    )


def _hash(query: SearchQuery) -> bytes:
    return params_hash(ENDPOINT_ID, query.model_dump(mode="python"))


async def _first_page(ctx: AdmissionContext, svc: ApiServices, query: SearchQuery) -> SearchPage:
    try:
        async with svc.connections.connection() as conn:
            resolved = await resolve_sources(conn, query.sources, query.exclude_sources)
    except psycopg.Error as exc:
        raise _unavailable("sources", exc) from exc
    # Imported here: es.shell.metering reads the key store's types, which import the registry, which imports this
    # module.
    from es.shell.metering import rerank_allowance  # noqa: PLC0415

    request = SearchRequest(
        query.q, query.retrieval, query.published_after, query.published_before, resolved.sources, resolved.exclude,
        collapse=query.collapse_syndicated, sort=query.sort, caller=caller_of(ctx),
        allowance=rerank_allowance(ctx),
    )  # fmt: skip
    try:
        result = await svc.pipeline.search(request)  # steps 2 to 9
    except RetrievalUnavailableError as exc:
        await svc.meter(exc.calls)  # a call made before the failure was billed (step 11)
        raise _unavailable("retrieval", exc) from exc
    items = newest_order(result.items) if query.sort == "newest" else result.items
    notices = notice_dicts(result, parameter_notices(query, resolved, result.window_start))
    now = svc.clock.now()
    try:
        async with svc.connections.connection() as conn, conn.transaction():  # step 10, READ COMMITTED
            policy = await read_display_policy(conn)
            frozen = await freeze(
                conn, account_id=account_of(ctx), retrieval=result.served, watermark=result.watermark, items=items,
                notices=notices, params_hash=_hash(query), now=now, lifetime=svc.lifetime,
            )  # fmt: skip
            versions = await svc.summary_versions.read(conn)
            hits, more = await hydrate(conn, frozen, 0, query.first, policy, versions=versions)
    except psycopg.Error as exc:
        raise _unavailable("freeze", exc) from exc
    finally:
        await svc.meter(result.calls)  # step 11: the calls were billed whether or not step 10 succeeded
    fresh = freshness(result.window_start, result.ingested_through, now)
    return _page(ctx, query, frozen, hits, more=more, fresh=fresh)


async def _later_page(ctx: AdmissionContext, svc: ApiServices, query: SearchQuery, after: str) -> SearchPage:
    try:
        cursor = FrozenCursor.decode(after)
    except InvalidCursorError:
        raise invalid_cursor() from None
    digest = _hash(query)
    if not same_hash(cursor.params_hash, digest):
        raise invalid_cursor()
    try:
        async with svc.connections.connection() as conn, conn.transaction():
            frozen = await lookup(conn, cursor.set_id, account_of(ctx), svc.clock.now())
            if (
                frozen is None or frozen.kind != "search" or frozen.anchor_id is not None
                or not same_hash(frozen.params_hash, digest) or cursor.rank > len(frozen.document_ids)
            ):  # fmt: skip
                raise invalid_cursor()
            policy = await read_display_policy(conn)
            versions = await svc.summary_versions.read(conn)
            hits, more = await hydrate(conn, frozen, cursor.rank, query.first, policy, versions=versions)
            fresh = await freshness_of(conn)
    except psycopg.Error as exc:
        raise _unavailable("later page", exc) from exc
    return _page(ctx, query, frozen, hits, more=more, fresh=fresh)


async def search(ctx: AdmissionContext) -> SearchPage:
    query: SearchQuery = ctx.parsed.query  # type: ignore[union-attr]
    svc = services(ctx)
    if query.after is None:
        ctx.extras[METERING_VARIANT] = FIRST_PAGE.variant
        return await _first_page(ctx, svc, query)
    ctx.extras[METERING_VARIANT] = LATER_PAGE.variant
    return await _later_page(ctx, svc, query, query.after)


ENTRY = EndpointEntry(
    endpoint_id=ENDPOINT_ID,
    method="GET",
    path="/v1/search",
    success_status=200,
    scope=Scope.READ_DOCUMENTS,
    metering=(FIRST_PAGE, LATER_PAGE),
    mcp_tool="search_news",  # Part 07 §7.10
    idempotent_post=False,
    request_model=SearchRequestModel,
    response_model=SearchPage,
    handler=search,
    envelope=EnvelopeKind.LIST,
    carries_documents=True,
    summary="Search news documents",
    variant_of=page_variant,
)
