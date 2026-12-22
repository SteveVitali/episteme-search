"""EP-08 to EP-12 and EP-14: the monitor endpoints (spec Part 01 §1.12.1 to §1.12.4, §1.9.1 ``Monitor``; Part 07 §7.1
to §7.5; REQ-B1-30, REQ-C5-05, REQ-C5-07, REQ-C5-08, REQ-C5-16; I-8, I-9, I-11, I-16; ADR-061).

- **EP-08** ``POST /v1/monitors`` (201, ``Location``): §7.4's create guards in order: the URL guard, ``query_tsq``,
  the query embedding (one call), the dry run, then the three limits under the account lock; the row is inserted
  ``active`` with ``watch_from`` = the clock and, on a webhook, secret version 1. With an ``Idempotency-Key`` the
  record's completion is the transaction's last statement (§3.9.5); the stored body holds no secret.
- **EP-09** lists the caller's monitors by ``created_at``, then ``monitor_id`` (keyset). **EP-10** reads one.
  **EP-12** deletes one (204): its matches and deliveries cascade.
- **EP-11** ``PATCH``: merge semantics over ``name``, ``query`` (replaced whole), ``channel``, ``webhook_url`` and
  ``status``. The plan (``es.monitors.lifecycle.plan_patch``, so a 404 or a plan's 400 spends no Voyage call) and the
  network work (URL guard, Voyage, then, for a re-activation, both caps and the ping) come first, with no lock held;
  one transaction then re-checks the state the plan started from, and the caps under the account lock, and applies
  it. A state that changed in between makes the request plan again once, then answer 503. An EP-11 without a
  ``query`` on a non-lexical monitor carries ``retrieval-degraded`` while its leg is off or pending (§7.1).
- **EP-13** ``GET …/matches`` (M4a.2; §7.7): the monitor's matches in ``match_seq`` order after the signed cursor
  (``es.monitors.cursor``), joined to ``listable_documents`` before the limit, so a removed document's match or one
  that left the window is hidden; matches, cards, ``monitor_eval_through`` and the clock are read in one snapshot.
  ``resume_after`` is ``end_cursor`` when the page has items, else the cursor at max(given, ``monitor_eval_through``).
  It carries ``monitor-match-cap-reached`` from the day counters and, for a non-lexical monitor whose leg is off or
  pending, ``retrieval-degraded``.
- **EP-14** ``POST …/rotate-secret`` mints the next secret version; the old one signs for 24 h more. On
  ``secret_reset_required`` it re-activates the monitor (both caps) with no overlap. A poll monitor is 400.

Another account's monitor is 404, as an unknown one. ``webhook_secret`` appears only in EP-08, EP-14 and an EP-11 that
changes ``channel`` to ``webhook``. Sources are resolved as EP-01's (``src_`` ids or registrable domains) and stored as
outlet ids; a ``sources`` list none of whose values matches a source is refused on ``query.sources`` rather than stored
as no filter.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Final, Literal
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from es.api.cursors import InvalidCursorError, KeysetCursor, invalid_cursor, params_hash, same_hash
from es.api.envelope import Connection, Edge, EnvelopeKind, Notices, PageInfo, SingleEnvelope
from es.api.problems import InvalidParam, ProblemError, invalid_request, not_found
from es.api.projection import load_cards, read_display_policy
from es.api.registry import EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.routes.search import MAX_SOURCES, SourceValue, account_of, caller_of, freshness, resolve_sources
from es.api.services import ApiServices, services, unavailable
from es.api.strict import EndpointRequest, StrictModel, TypedId
from es.api.summaries import cached_summaries
from es.api.wire import NEVER, USER, ServiceTime, open_set
from es.config.quotas import Quotas, load_quotas
from es.ids import IdPrefix, format_id
from es.monitors import caps, lifecycle, limits, rules
from es.monitors.cursor import MatchCursor
from es.monitors.embedding import IN_ACTIVE_SPACE, active_theta, embed_monitor_query
from es.monitors.ports import MonitorPorts, PingRequest
from es.monitors.secrets import secret_for, secret_prefix
from es.monitors.webhook import MonitorMatch  # §1.9.1's item, shared with WH-1's body (M4a.4)
from es.search.pipeline import snapshot
from es.search.query_embedding import RetrievalUnavailableError
from es.shell.admission import AdmissionContext

__all__ = ["ENTRIES", "MatchConnection", "Monitor", "MonitorCreated", "MonitorMatch", "Rotation"]

READ: Final = Metering("default", Quota.READ_DAILY, EndpointClass.LIVE_READ)
LIST: Final = Metering("default", Quota.READ_DAILY, EndpointClass.LIST_PAGE)
FIRST_DEFAULT, FIRST_MAX = 25, 100  # §1.6.4, keyset lists
OVERLAP: Final = "interval '24 hours'"  # §7.3 "Secret overlap"
_REASONS = ("webhook_failing", "secret_reset_required", "account_suspended")
_FAILURES = ("timeout", "connect", "tls", "redirect", "ssrf_refused", "http_410")  # §7.5; any http_<status>, open

MonitorId = TypedId(IdPrefix.MONITOR)
Retrieval = Literal["hybrid", "lexical", "semantic"]


# ---- requests -------------------------------------------------------------------------------------------------


class MonitorPath(StrictModel):
    monitor_id: MonitorId  # type: ignore[valid-type]


class QueryIn(StrictModel):
    q: str = Field(min_length=1, max_length=500)
    retrieval: Retrieval = "hybrid"
    sources: list[SourceValue] | None = Field(default=None, max_length=MAX_SOURCES)
    exclude_sources: list[SourceValue] | None = Field(default=None, max_length=MAX_SOURCES)
    collapse_syndicated: bool = True


class CreateBody(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    query: QueryIn
    channel: Literal["webhook", "poll"]
    webhook_url: str | None = Field(default=None, min_length=1)  # §7.6's rules are the URL guard's


class PatchBody(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    query: QueryIn | None = None
    channel: Literal["webhook", "poll"] | None = None
    webhook_url: str | None = Field(default=None, min_length=1)
    status: Literal["active", "paused"] | None = None


class ListQuery(StrictModel):
    first: int = Field(default=FIRST_DEFAULT, ge=1, le=FIRST_MAX)
    after: str | None = Field(default=None, min_length=1, max_length=1024)


class NoBody(StrictModel):
    """``{}``."""


class CreateRequest(EndpointRequest):
    body: CreateBody


class ListRequest(EndpointRequest):
    query: ListQuery = ListQuery()


class MonitorRequest(EndpointRequest):
    path: MonitorPath


class PatchRequest(EndpointRequest):
    path: MonitorPath
    body: PatchBody


class RotateRequest(EndpointRequest):
    path: MonitorPath
    body: NoBody | None = None


# ---- responses ------------------------------------------------------------------------------------------------


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MonitorQuery(_Wire):
    q: str = Field(json_schema_extra=USER)
    retrieval: Retrieval = Field(json_schema_extra=NEVER)
    sources: list[str] = Field(json_schema_extra=NEVER)
    exclude_sources: list[str] = Field(json_schema_extra=NEVER)
    collapse_syndicated: bool = Field(json_schema_extra=NEVER)


class MonitorDelivery(_Wire):
    last_success_at: ServiceTime | None = Field(json_schema_extra=NEVER)
    consecutive_failures: int = Field(ge=0, json_schema_extra=NEVER)
    last_failure_reason: Annotated[str, open_set(_FAILURES)] | None = Field(json_schema_extra=NEVER)


class Monitor(_Wire):
    monitor_id: str = Field(json_schema_extra=NEVER)
    name: str = Field(json_schema_extra=USER)
    status: Literal["active", "paused", "suspended"] = Field(json_schema_extra=NEVER)
    status_reason: Annotated[str, open_set(_REASONS)] | None = Field(json_schema_extra=NEVER)
    query: MonitorQuery = Field(json_schema_extra=NEVER)
    channel: Literal["webhook", "poll"] = Field(json_schema_extra=NEVER)
    webhook_url: str | None = Field(json_schema_extra=USER)
    webhook_secret_prefix: str | None = Field(json_schema_extra=NEVER)
    created_at: ServiceTime = Field(json_schema_extra=NEVER)
    updated_at: ServiceTime = Field(json_schema_extra=NEVER)
    last_evaluated_at: ServiceTime | None = Field(json_schema_extra=NEVER)
    evaluated_through: int = Field(ge=0, json_schema_extra=NEVER)
    last_match_at: ServiceTime | None = Field(json_schema_extra=NEVER)
    delivery: MonitorDelivery | None = Field(json_schema_extra=NEVER)


class MonitorCreated(Monitor):
    webhook_secret: str | None = Field(json_schema_extra=NEVER)  # EP-08: null for a poll monitor


def _absent(value: object) -> bool:
    return value is None


class MonitorPatched(Monitor):
    webhook_secret: str | None = Field(default=None, exclude_if=_absent, json_schema_extra=NEVER)  # channel → webhook


class MatchConnection(Connection[MonitorMatch]):
    """EP-13's response: the list envelope and ``resume_after``, the cursor for the next poll (§1.12.4)."""

    resume_after: str = Field(json_schema_extra=NEVER)


class Rotation(_Wire):
    monitor_id: str = Field(json_schema_extra=NEVER)
    webhook_secret: str = Field(json_schema_extra=NEVER)
    webhook_secret_prefix: str = Field(json_schema_extra=NEVER)
    previous_secret_valid_until: ServiceTime | None = Field(json_schema_extra=NEVER)


# ---- reads ----------------------------------------------------------------------------------------------------

_COLUMNS = f"""m.monitor_id, m.name, m.status::text AS status, m.status_reason, m.q, m.retrieval::text AS retrieval,
  m.sources, m.exclude_sources, m.collapse_syndicated, m.channel::text AS channel, m.webhook_url, m.secret_prefix,
  m.secret_version, m.created_at, m.updated_at, m.last_match_at, m.last_success_at, m.consecutive_failures,
  m.last_failure_reason, {lifecycle.API_FIELDS}, (SELECT seq FROM ingest_clock) AS watermark"""  # noqa: S608 -- constants only
_ONE = f"""SELECT {_COLUMNS} FROM monitors m JOIN accounts a USING (account_id)
WHERE m.monitor_id = %(id)s AND m.account_id = %(account)s"""  # noqa: S608 -- constants only
_LIST = f"""SELECT {_COLUMNS} FROM monitors m JOIN accounts a USING (account_id)
WHERE m.account_id = %(account)s
  AND (%(after_at)s::timestamptz IS NULL OR (m.created_at, m.monitor_id) > (%(after_at)s, %(after_id)s::uuid))
ORDER BY m.created_at, m.monitor_id LIMIT %(limit)s"""  # noqa: S608 -- constants only
_WATERMARK = "SELECT seq FROM ingest_clock"


def _monitor(row: dict[str, Any], model: type[Monitor] = Monitor, **more: Any) -> Any:
    webhook = row["channel"] == "webhook"
    return model(
        monitor_id=format_id(IdPrefix.MONITOR, row["monitor_id"]), name=row["name"], status=row["status"],
        status_reason=row["status_reason"],
        query=MonitorQuery(
            q=row["q"], retrieval=row["retrieval"], collapse_syndicated=row["collapse_syndicated"],
            sources=[format_id(IdPrefix.SOURCE, s) for s in row["sources"]],
            exclude_sources=[format_id(IdPrefix.SOURCE, s) for s in row["exclude_sources"]],
        ),
        channel=row["channel"], webhook_url=row["webhook_url"], webhook_secret_prefix=row["secret_prefix"],
        created_at=row["created_at"], updated_at=row["updated_at"], last_evaluated_at=row["last_evaluated_at"],
        evaluated_through=int(row["evaluated_through"]), last_match_at=row["last_match_at"],
        delivery=MonitorDelivery(
            last_success_at=row["last_success_at"], consecutive_failures=row["consecutive_failures"],
            last_failure_reason=row["last_failure_reason"],
        ) if webhook else None,
        **more,
    )  # fmt: skip


async def _one(conn: psycopg.AsyncConnection[Any], monitor_id: UUID, account: UUID) -> dict[str, Any]:
    async with conn.cursor(row_factory=dict_row) as cur:
        row = await (await cur.execute(_ONE, {"id": monitor_id, "account": account})).fetchone()
    if row is None:
        raise not_found()
    return row


def _ports(svc: ApiServices) -> MonitorPorts:
    if svc.monitors is None:  # an application built without the webhook master
        raise unavailable()
    return svc.monitors


def _quotas(ctx: AdmissionContext) -> Quotas:
    from es.shell.metering import METERING, QuotaMeter  # noqa: PLC0415 -- the shell imports the registry

    metering = ctx.extras.get(METERING)
    return metering.quotas if isinstance(metering, QuotaMeter) else load_quotas()


def _single[T: BaseModel](data: T, row: dict[str, Any], notices: Notices) -> SingleEnvelope[T]:
    return SingleEnvelope[T](data=data, read_model_watermark=int(row["watermark"]), notices=notices.as_list())


def _bad(name: str, reason: str, detail: str = "The request is not valid.") -> ProblemError:
    return invalid_request(detail, [InvalidParam(name=name, reason=reason)])


# ---- shared steps ---------------------------------------------------------------------------------------------


async def _guard(ports: MonitorPorts, url: str) -> None:
    """§7.6's call point: a refusal is 400 on ``webhook_url`` with its reason code, never an address."""
    code = await ports.url_guard.check(url)
    if code is not None:
        raise _bad("webhook_url", code, "The webhook URL is not allowed.")


@dataclass(frozen=True, slots=True)
class Prepared:
    """A query after its guards: the stored form, and its vector (``halfvec`` text, or None while pending)."""

    spec: rules.QuerySpec
    space_id: int | None
    vector: str | None


_TSQ = "SELECT numnode(websearch_to_tsquery('english', %s))"


async def _prepare_query(ctx: AdmissionContext, svc: ApiServices, query: QueryIn) -> Prepared:
    """§7.4's query guards in order (sources, ``query_tsq``, the embedding, the dry run); notices into ``ctx``."""
    async with svc.connections.connection() as conn:
        resolved = await resolve_sources(conn, query.sources, query.exclude_sources)
        theta = await active_theta(conn)
        tsq_nodes = (await (await conn.execute(_TSQ, [query.q])).fetchone() or (0,))[0]
    if query.sources and not resolved.sources:
        raise _bad("query.sources", "no value matched a source")
    for path, unknown in (("query.sources", resolved.unknown_sources),
                          ("query.exclude_sources", resolved.unknown_excluded)):  # fmt: skip
        if unknown:
            ctx.notices.add("unknown-source", "A source value matched no source.", path=path,
                            details={"values": list(unknown)})  # fmt: skip
    empty = tsq_nodes == 0
    if query.retrieval == "semantic" and theta is None:
        raise _bad("query.retrieval", "semantic monitors are not available until the semantic threshold is set")
    if empty and (query.retrieval == "lexical" or (query.retrieval == "hybrid" and theta is None)):
        raise _bad("query.q", "the query has no searchable words")
    embedding = await embed_monitor_query(svc, query.q, caller_of(ctx))
    await svc.meter(embedding.calls)
    vector = embedding.vector
    leg = rules.leg_state(theta, vector is not None)
    if empty and query.retrieval == "hybrid" and leg is not rules.Leg.ON:
        raise _bad("query.q", "the query has no searchable words")
    spec = rules.QuerySpec(
        query.q, query.retrieval, resolved.sources or (), resolved.exclude, query.collapse_syndicated
    )
    literal = vector.literal() if vector is not None else None
    async with svc.connections.connection() as conn:
        matched = await rules.dry_run(conn, spec, literal, theta)
    rules.preview(matched, ctx.notices)
    if query.retrieval != "lexical" and leg is not rules.Leg.ON:
        ctx.notices.add(rules.DEGRADED[0], rules.DEGRADED[1], details={"served": "lexical"})
    return Prepared(spec, vector.space_id if vector is not None else None, literal)


def _query_params(prepared: Prepared) -> dict[str, Any]:
    s = prepared.spec
    return {"q": s.q, "retrieval": s.retrieval, "sources": list(s.sources), "exclude": list(s.exclude_sources),
            "collapse": s.collapse_syndicated, "space": prepared.space_id, "emb": prepared.vector}  # fmt: skip


_SPACE = f"CASE WHEN {IN_ACTIVE_SPACE} THEN %(space)s::smallint END"  # both or neither, in the active space only
_EMB = f"CASE WHEN {IN_ACTIVE_SPACE} THEN %(emb)s::halfvec END"
_QUERY_SETS = {
    "q": "%(q)s", "retrieval": "%(retrieval)s::retrieval_mode", "sources": "%(sources)s::uuid[]",
    "exclude_sources": "%(exclude)s::uuid[]", "collapse_syndicated": "%(collapse)s",
    "query_tsq": "websearch_to_tsquery('english', %(q)s)", "query_space_id": _SPACE, "query_embedding": _EMB,
    "watch_from": lifecycle.CLOCK,
}  # fmt: skip


async def _complete(ctx: AdmissionContext, conn: Any, payload: BaseModel, version: int | None,
                    location: str | None = None) -> None:  # fmt: skip
    """§3.9.5: the idempotency record completed as the transaction's last statement, its secret version kept."""
    from es.shell.idempotency import IDEMPOTENCY, Claim  # noqa: PLC0415 -- the shell imports the registry

    claim = ctx.extras.get(IDEMPOTENCY)
    if isinstance(claim, Claim):
        claim.secret_version = version
        await claim.complete_in(conn, payload, location=location)


# ---- EP-08 ----------------------------------------------------------------------------------------------------

_INSERT = f"""INSERT INTO monitors (monitor_id, account_id, name, channel, webhook_url, secret_version, secret_prefix,
  watch_from, q, retrieval, sources, exclude_sources, collapse_syndicated, query_tsq, query_space_id, query_embedding)
VALUES (%(id)s, %(account)s, %(name)s, %(channel)s::monitor_channel, %(url)s, %(version)s, %(prefix)s,
  {lifecycle.CLOCK}, %(q)s, %(retrieval)s::retrieval_mode, %(sources)s::uuid[], %(exclude)s::uuid[], %(collapse)s,
  websearch_to_tsquery('english', %(q)s), {_SPACE}, {_EMB})"""  # noqa: S608 -- constants only


async def create_monitor(ctx: AdmissionContext) -> SingleEnvelope[MonitorCreated]:
    body: CreateBody = ctx.parsed.body  # type: ignore[union-attr]
    svc = services(ctx)
    ports, account = _ports(svc), account_of(ctx)
    webhook = body.channel == "webhook"
    if webhook != (body.webhook_url is not None):
        raise _bad("webhook_url", "required exactly when channel is webhook")
    try:
        if body.webhook_url is not None:
            await _guard(ports, body.webhook_url)
        prepared = await _prepare_query(ctx, svc, body.query)
        async with svc.connections.connection() as conn, conn.transaction():
            await limits.check(conn, account, _quotas(ctx), creating=True)
            minted = await (await conn.execute("SELECT uuidv7()")).fetchone()
            monitor_id: UUID = minted[0] if minted is not None else None  # type: ignore[assignment]
            secret = secret_for(ports.master, monitor_id, 1) if webhook else None
            await conn.execute(_INSERT, {
                **_query_params(prepared), "id": monitor_id, "account": account, "name": body.name,
                "channel": body.channel, "url": body.webhook_url, "version": 1 if webhook else None,
                "prefix": secret_prefix(secret) if secret else None,
            })  # fmt: skip
            row = await _one(conn, monitor_id, account)
            payload = _single(_monitor(row, MonitorCreated, webhook_secret=secret), row, ctx.notices)
            location = f"/v1/monitors/{format_id(IdPrefix.MONITOR, monitor_id)}"
            await _complete(ctx, conn, payload, 1 if webhook else None, location)
    except RetrievalUnavailableError as exc:
        raise exc.problem() from exc
    except psycopg.Error as exc:
        raise unavailable() from exc
    ctx.response_headers["Location"] = location
    return payload


# ---- EP-09, EP-10, EP-12 --------------------------------------------------------------------------------------


async def list_monitors(ctx: AdmissionContext) -> Connection[Monitor]:
    query: ListQuery = ctx.parsed.query  # type: ignore[union-attr]
    digest = params_hash(9, query.model_dump(mode="python"))
    after_at: str | None = None
    after_id: str | None = None
    if query.after is not None:
        try:
            cursor = KeysetCursor.decode(query.after, endpoint_id=9, key_types=(str, str))
            after_at, after_id = str(cursor.key[0]), str(UUID(str(cursor.key[1])))
            datetime.fromisoformat(after_at)
        except InvalidCursorError, ValueError:
            raise invalid_cursor() from None
        if not same_hash(cursor.params_hash, digest):
            raise invalid_cursor()
    svc = services(ctx)
    params = {"account": account_of(ctx), "after_at": after_at, "after_id": after_id, "limit": query.first + 1}
    try:
        async with svc.connections.connection() as conn, conn.transaction():
            async with conn.cursor(row_factory=dict_row) as cur:
                rows = await (await cur.execute(_LIST, params)).fetchall()
            watermark = rows[0]["watermark"] if rows else (await (await conn.execute(_WATERMARK)).fetchone() or (0,))[0]
    except psycopg.Error as exc:
        raise unavailable() from exc
    edges = [
        Edge[Monitor](
            node=_monitor(r),
            cursor=KeysetCursor(9, (r["created_at"].isoformat(), str(r["monitor_id"])), digest).encode(),
        )
        for r in rows[: query.first]
    ]
    return Connection[Monitor](
        edges=edges,
        page_info=PageInfo(
            has_next_page=len(rows) > query.first,
            has_previous_page=query.after is not None,
            start_cursor=edges[0].cursor if edges else None,
            end_cursor=edges[-1].cursor if edges else None,
        ),
        read_model_watermark=int(watermark),
        notices=ctx.notices.as_list(),
    )


async def read_monitor(ctx: AdmissionContext) -> SingleEnvelope[Monitor]:
    monitor_id: UUID = ctx.parsed.path.monitor_id  # type: ignore[union-attr]
    svc = services(ctx)
    try:
        async with svc.connections.connection() as conn:
            row = await _one(conn, monitor_id, account_of(ctx))
    except psycopg.Error as exc:
        raise unavailable() from exc
    return _single(_monitor(row), row, ctx.notices)


async def delete_monitor(ctx: AdmissionContext) -> None:
    monitor_id: UUID = ctx.parsed.path.monitor_id  # type: ignore[union-attr]
    svc = services(ctx)
    try:
        async with svc.connections.connection() as conn:
            cur = await conn.execute(
                "DELETE FROM monitors WHERE monitor_id = %s AND account_id = %s", [monitor_id, account_of(ctx)]
            )
    except psycopg.Error as exc:
        raise unavailable() from exc
    if cur.rowcount == 0:
        raise not_found()


# ---- EP-11 ----------------------------------------------------------------------------------------------------

_LOCK = """SELECT m.monitor_id, m.status::text, m.status_reason, m.channel::text, m.webhook_url, m.secret_version
FROM monitors m WHERE m.monitor_id = %s AND m.account_id = %s"""
# The ping's resume point (§7.4: the newest last_match_seq among succeeded deliveries) and its fresh delivery_id.
_PING_INPUTS = """SELECT uuidv7(),
  (SELECT max(last_match_seq) FROM webhook_deliveries WHERE monitor_id = %s AND state = 'succeeded')"""
_NOT_NULL = ("name", "query", "channel", "status")
_PLANS = 2  # a state changed under the plan: plan once more, then 503


async def _row(conn: psycopg.AsyncConnection[Any], monitor_id: UUID, account: UUID, *, lock: bool) -> lifecycle.Row:
    found = await (await conn.execute(_LOCK + (" FOR NO KEY UPDATE" if lock else ""), [monitor_id, account])).fetchone()
    if found is None:
        raise not_found()
    return lifecycle.Row(*found)


async def _ping(conn: psycopg.AsyncConnection[Any], ports: MonitorPorts, row: lifecycle.Row, url: str) -> None:
    """The re-activation ping, before the transaction: anything but a 2xx is 400 on ``webhook_url``."""
    found = await (await conn.execute(_PING_INPUTS, [row.monitor_id])).fetchone()
    if found is None:  # pragma: no cover - a SELECT without FROM has its one row
        raise unavailable()
    delivery_id, seq = found
    result = await ports.ping.ping(PingRequest(row.monitor_id, url, row.secret_version or 1, seq, delivery_id))
    if not result.ok:
        raise _bad("webhook_url", result.code or "ping_failed", "The webhook did not answer the ping with a 2xx.")


async def patch_monitor(ctx: AdmissionContext) -> SingleEnvelope[MonitorPatched]:
    monitor_id: UUID = ctx.parsed.path.monitor_id  # type: ignore[union-attr]
    body: PatchBody = ctx.parsed.body  # type: ignore[union-attr]
    present = {k: getattr(body, k) for k in body.model_fields_set}
    for name in _NOT_NULL:
        if name in present and present[name] is None:
            raise _bad(name, "may not be null")
    svc = services(ctx)
    ports, account = _ports(svc), account_of(ctx)
    try:
        if body.query is not None:  # the 404 and the plan's 400s before any Voyage call is spent
            async with svc.connections.connection() as conn:
                lifecycle.plan_patch(await _row(conn, monitor_id, account, lock=False), present)
        prepared = await _prepare_query(ctx, svc, body.query) if body.query is not None else None
        for _ in range(_PLANS):
            async with svc.connections.connection() as conn:
                row = await _row(conn, monitor_id, account, lock=False)
                plan = lifecycle.plan_patch(row, present)
                if plan.guard_url is not None:
                    await _guard(ports, plan.guard_url)
                if plan.reactivate:  # §7.4's order: URL guard, both caps, then the ping; the caps again under the lock
                    async with conn.transaction():
                        await limits.check(conn, account, _quotas(ctx), creating=False)
                    await _ping(conn, ports, row, plan.guard_url or "")
            done = await _apply(ctx, conn_source=svc, ports=ports, account=account, plan=plan, body=body,
                                prepared=prepared, monitor_id=monitor_id)  # fmt: skip
            if done is not None:
                return done
    except RetrievalUnavailableError as exc:
        raise exc.problem() from exc
    except psycopg.Error as exc:
        raise unavailable() from exc
    raise ProblemError("service-unavailable", "The monitor changed during the request; retry it.", retry_after=1)


async def _apply(ctx: AdmissionContext, *, conn_source: ApiServices, ports: MonitorPorts, account: UUID,
                 plan: lifecycle.Plan, body: PatchBody, prepared: Prepared | None,
                 monitor_id: UUID) -> SingleEnvelope[MonitorPatched] | None:  # fmt: skip
    """The one EP-11 transaction; None when the state the plan started from changed."""
    async with conn_source.connections.connection() as conn, conn.transaction():
        if plan.activates:  # the account lock first, as EP-08 and EP-14 take it
            await limits.check(conn, account, _quotas(ctx), creating=False)
        row = await _row(conn, monitor_id, account, lock=True)
        if row.started != plan.started:
            return None
        sets = lifecycle.patch_assignments(plan)
        params: dict[str, Any] = {"id": monitor_id, "url": plan.new_url}
        secret: str | None = None
        if plan.to_webhook:
            params["version"] = (row.secret_version or 0) + 1
            secret = secret_for(ports.master, monitor_id, params["version"])
            params["prefix"] = secret_prefix(secret)
        if prepared is not None:
            sets |= _QUERY_SETS
            params |= _query_params(prepared)
        if body.name is not None:
            sets["name"] = "%(name)s"
            params["name"] = body.name
        if sets:
            sets["updated_at"] = "now()"
            update = f"UPDATE monitors m SET {lifecycle.assignments(sets)} WHERE m.monitor_id = %(id)s"  # noqa: S608
            await conn.execute(update, params)
        if plan.to_poll:
            await lifecycle.cancel_open(conn, [monitor_id])
        if prepared is None:  # §7.1: every EP-11 on a non-lexical monitor says so while its leg is off or pending
            await _degraded_notice(conn, monitor_id, ctx)
        found = await _one(conn, monitor_id, account)
    return _single(_monitor(found, MonitorPatched, webhook_secret=secret), found, ctx.notices)


_LEG = """SELECT m.retrieval::text, m.query_embedding IS NOT NULL,
  (SELECT monitor_theta FROM embedding_spaces WHERE status = 'active') FROM monitors m WHERE m.monitor_id = %s"""


async def _degraded_notice(conn: psycopg.AsyncConnection[Any], monitor_id: UUID, ctx: AdmissionContext) -> None:
    retrieval, embedded, theta = await (await conn.execute(_LEG, [monitor_id])).fetchone() or ("lexical", False, None)
    if retrieval != "lexical" and rules.leg_state(theta, embedded) is not rules.Leg.ON:
        ctx.notices.add(rules.DEGRADED[0], rules.DEGRADED[1], details={"served": "lexical"})


# ---- EP-14 ----------------------------------------------------------------------------------------------------

_ROTATE = f"""UPDATE monitors m SET secret_version = %(version)s, secret_prefix = %(prefix)s, updated_at = now(),
  prev_secret_valid_until = CASE WHEN %(reset)s THEN NULL ELSE now() + {OVERLAP} END,
  status = CASE WHEN %(reset)s THEN 'active' ELSE m.status END,
  status_reason = CASE WHEN %(reset)s THEN NULL ELSE m.status_reason END,
  watch_from = CASE WHEN %(reset)s THEN {lifecycle.CLOCK} ELSE m.watch_from END,
  outbox_through = CASE WHEN %(reset)s THEN {lifecycle.NEWEST_MATCH} ELSE m.outbox_through END
WHERE m.monitor_id = %(id)s RETURNING m.prev_secret_valid_until, (SELECT seq FROM ingest_clock)"""  # noqa: S608 -- constants only


async def rotate_secret(ctx: AdmissionContext) -> SingleEnvelope[Rotation]:
    monitor_id: UUID = ctx.parsed.path.monitor_id  # type: ignore[union-attr]
    svc = services(ctx)
    ports, account = _ports(svc), account_of(ctx)
    try:
        async with svc.connections.connection() as conn, conn.transaction():
            await conn.execute("SELECT FROM accounts WHERE account_id = %s FOR NO KEY UPDATE", [account])
            row = await _row(conn, monitor_id, account, lock=True)
            if row.channel != "webhook":
                raise invalid_request("A poll monitor has no webhook secret.")
            reset = row.reason == lifecycle.SECRET_RESET
            if reset:  # the account lock is held already; check re-reads it, and its status
                await limits.check(conn, account, _quotas(ctx), creating=False)
            version = (row.secret_version or 0) + 1
            secret = secret_for(ports.master, monitor_id, version)
            params = {"id": monitor_id, "version": version, "prefix": secret_prefix(secret), "reset": reset}
            until, watermark = await (await conn.execute(_ROTATE, params)).fetchone() or (None, 0)
            payload = SingleEnvelope[Rotation](
                data=Rotation(monitor_id=format_id(IdPrefix.MONITOR, monitor_id), webhook_secret=secret,
                              webhook_secret_prefix=secret_prefix(secret), previous_secret_valid_until=until),
                read_model_watermark=int(watermark), notices=ctx.notices.as_list(),
            )  # fmt: skip
            await _complete(ctx, conn, payload, version)
    except psycopg.Error as exc:
        raise unavailable() from exc
    return payload


# ---- EP-13 ----------------------------------------------------------------------------------------------------


class MatchesQuery(StrictModel):
    first: int = Field(default=FIRST_DEFAULT, ge=1, le=FIRST_MAX)
    after: str | None = Field(default=None, min_length=1, max_length=1024)


class MatchesRequest(EndpointRequest):
    path: MonitorPath
    query: MatchesQuery = MatchesQuery()


# In the snapshot: the monitor (404 when another account's), its day counters and leg, the sweep's cursor and the
# clock in Unix seconds (the cursor's issued_at and its 30-day check, I-12).
_MATCH_MONITOR = f"""SELECT m.retrieval::text, m.query_embedding IS NOT NULL,
  (SELECT monitor_theta FROM embedding_spaces WHERE status = 'active'), m.day_match_date, m.day_match_count,
  m.day_matches_dropped, {lifecycle.EVAL_THROUGH}, extract(epoch FROM now())::bigint
FROM monitors m WHERE m.monitor_id = %(id)s AND m.account_id = %(account)s"""  # noqa: S608 -- constants only
# §7.7 "Page" and "Hidden": the join filters before the limit (I-2); a removed document, or one past the window, is
# not in the view.
_MATCH_PAGE = """SELECT x.match_seq, x.match_id, x.matched_at, x.score, x.match_basis::text, x.document_id
FROM monitor_matches x JOIN listable_documents d USING (document_id)
WHERE x.monitor_id = %(id)s AND x.match_seq > %(after)s
ORDER BY x.match_seq LIMIT %(limit)s"""


async def list_matches(ctx: AdmissionContext) -> MatchConnection:
    monitor_id: UUID = ctx.parsed.path.monitor_id  # type: ignore[union-attr]
    query: MatchesQuery = ctx.parsed.query  # type: ignore[union-attr]
    svc = services(ctx)
    key = _ports(svc).cursor_key
    if key is None:
        raise unavailable()
    try:
        async with svc.connections.connection() as conn, snapshot(conn) as view:
            params: dict[str, Any] = {"id": monitor_id, "account": account_of(ctx)}
            found = await (await conn.execute(_MATCH_MONITOR, params)).fetchone()
            if found is None:
                raise not_found()
            retrieval, embedded, theta, day, count, dropped, through, now = found
            after = 0
            if query.after is not None:
                try:
                    after = MatchCursor.decode(key, query.after, monitor_id=monitor_id, now=int(now)).match_seq
                except InvalidCursorError:
                    raise invalid_cursor() from None
            params |= {"after": after, "limit": query.first + 1}
            page = await (await conn.execute(_MATCH_PAGE, params)).fetchall()
            rows = page[: query.first]
            ids = [r[5] for r in rows]
            summaries = await cached_summaries(conn, ids, await svc.summary_versions.read(conn))
            cards = await load_cards(conn, ids, await read_display_policy(conn), summaries)
    except psycopg.Error as exc:
        raise unavailable() from exc
    by_id = {card.document_id: card for card in cards}
    wire_monitor = format_id(IdPrefix.MONITOR, monitor_id)
    edges = [
        Edge[MonitorMatch](
            node=MonitorMatch(
                match_id=format_id(IdPrefix.MATCH, r[1]), monitor_id=wire_monitor, matched_at=r[2],
                score=None if r[3] is None else round(float(r[3]), 4), match_basis=r[4],
                document=by_id[format_id(IdPrefix.DOCUMENT, r[5])],
            ),
            cursor=MatchCursor(monitor_id, int(r[0]), int(now)).encode(key),
        )
        for r in rows
        if format_id(IdPrefix.DOCUMENT, r[5]) in by_id  # the same snapshot read both: never absent
    ]  # fmt: skip
    caps.cap_notice(caps.DayCounters(day, int(count), int(dropped)), ctx.notices)
    if retrieval != "lexical" and rules.leg_state(theta, embedded) is not rules.Leg.ON:
        ctx.notices.add(rules.DEGRADED[0], rules.DEGRADED[1], details={"served": "lexical"})
    resume = edges[-1].cursor if edges else MatchCursor(monitor_id, max(after, int(through)), int(now)).encode(key)
    return MatchConnection(
        edges=edges,
        page_info=PageInfo(
            has_next_page=len(page) > query.first, has_previous_page=query.after is not None,
            start_cursor=edges[0].cursor if edges else None, end_cursor=edges[-1].cursor if edges else None,
        ),
        resume_after=resume, read_model_watermark=view.watermark,
        freshness=freshness(view.window_start, view.ingested_through, svc.clock.now()), notices=ctx.notices.as_list(),
    )  # fmt: skip


# ---- the registry entries -------------------------------------------------------------------------------------


_ONE_PATH = "/v1/monitors/{monitor_id}"
# (id, method, path, status, scope, request, response, handler, envelope, summary)
_ROWS: tuple[tuple[Any, ...], ...] = (
    (8, "POST", "/v1/monitors", 201, Scope.WRITE_MONITORS, CreateRequest, SingleEnvelope[MonitorCreated],
     create_monitor, EnvelopeKind.SINGLE, "Create a monitor"),
    (9, "GET", "/v1/monitors", 200, Scope.READ_MONITORS, ListRequest, Connection[Monitor], list_monitors,
     EnvelopeKind.LIST, "List the monitors"),
    (10, "GET", _ONE_PATH, 200, Scope.READ_MONITORS, MonitorRequest, SingleEnvelope[Monitor], read_monitor,
     EnvelopeKind.SINGLE, "Read a monitor"),
    (11, "PATCH", _ONE_PATH, 200, Scope.WRITE_MONITORS, PatchRequest, SingleEnvelope[MonitorPatched], patch_monitor,
     EnvelopeKind.SINGLE, "Change a monitor"),
    (12, "DELETE", _ONE_PATH, 204, Scope.WRITE_MONITORS, MonitorRequest, None, delete_monitor, EnvelopeKind.SINGLE,
     "Delete a monitor"),
    (13, "GET", f"{_ONE_PATH}/matches", 200, Scope.READ_MONITORS, MatchesRequest, MatchConnection, list_matches,
     EnvelopeKind.LIST, "List a monitor's matches"),
    (14, "POST", f"{_ONE_PATH}/rotate-secret", 200, Scope.WRITE_MONITORS, RotateRequest, SingleEnvelope[Rotation],
     rotate_secret, EnvelopeKind.SINGLE, "Rotate a monitor's webhook secret"),
)  # fmt: skip
_TOOLS = {9: "list_monitors", 13: "list_monitor_matches"}  # Part 07 §7.10: reads only; writes stay in REST (§1.14)
ENTRIES = tuple(
    EndpointEntry(
        endpoint_id=n, method=method, path=path, success_status=status, scope=scope,
        metering=(LIST if n in (9, 13) else READ,), mcp_tool=_TOOLS.get(n), idempotent_post=n in (8, 14),
        request_model=request,
        response_model=response, handler=handler, envelope=envelope, summary=summary, carries_documents=n == 13,
    )
    for n, method, path, status, scope, request, response, handler, envelope, summary in _ROWS
)  # fmt: skip
