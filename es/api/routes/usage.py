"""EP-15 ``GET /v1/usage`` (spec Part 01 §1.13.2, Part 08 §8.7; REQ-B1-33, REQ-C6-23; ADR-045 §6).

The calling key's row (from step 5's lookup; no GitHub identity), the account's plan, ``quotas[]`` and
``llm_features``. ``quotas[]`` lists the four daily quotas from today's ``quota_counters`` (0 when absent; the rows step
11 charges and the header reports), each with its limit from ``config/quotas.toml`` by ``accounts.plan`` (the loader
the meter uses), ``remaining = max(0, limit - used)`` and ``resets_at`` the next 00:00Z, then ``monitors_active`` from a
count of the account's active monitors (``window: "none"``). ``rate_minute`` and ``rerank_daily`` appear only in
``Episteme-Quota`` (S-13). Today, the counters, the monitor count and the watermark come from one statement on the
database clock. ``llm_features`` reads the suspension provider (``es.llm.suspension``; M3.4 implements Part 06
§6.10's test). It shows no dollar figure. EP-15 charges only ``rate_minute`` and settles as an ``unmetered`` event.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field

from es.api.envelope import EnvelopeKind, SingleEnvelope
from es.api.registry import EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.services import services, unavailable
from es.api.strict import EndpointRequest
from es.api.wire import NEVER, USER, ServiceTime
from es.config.quotas import load_quotas
from es.ids import IdPrefix, format_id
from es.shell.admission import AdmissionContext

__all__ = ["ENDPOINT_ID", "ENTRY", "EXAMPLE", "Usage", "UsageRequest"]

ENDPOINT_ID = 15
DAILY = (Quota.SEARCH_DAILY, Quota.READ_DAILY, Quota.SUMMARY_DAILY, Quota.ASK_DAILY)  # §1.13.2's order
MONITORS_ACTIVE = "monitors_active"

# The OpenAPI example (§1.13.2's, REQ-F3-02: Ask 3 and summaries 10 a day). Synthetic ids and times.
EXAMPLE: dict[str, Any] = {
    "data": {
        "account_id": "acc_01937b2e-5a00-7c1e-8f00-000000000001", "plan": "free",
        "key": {"key_id": "key_01937b2e-5a00-7c1e-8f00-000000000002", "display_prefix": "esk_7Hq2LmXw",
                "name": "laptop", "scopes": ["read:documents", "read:usage"], "status": "active",
                "created_at": "2026-12-01T09:00:00Z", "last_used_at": "2026-12-01T09:30:00Z", "expires_at": None},
        "quotas": [
            {"quota": "search_daily", "limit": 500, "used": 12, "remaining": 488, "window": "day",
             "resets_at": "2026-12-02T00:00:00Z"},
            {"quota": "read_daily", "limit": 5000, "used": 40, "remaining": 4960, "window": "day",
             "resets_at": "2026-12-02T00:00:00Z"},
            {"quota": "summary_daily", "limit": 10, "used": 0, "remaining": 10, "window": "day",
             "resets_at": "2026-12-02T00:00:00Z"},
            {"quota": "ask_daily", "limit": 3, "used": 1, "remaining": 2, "window": "day",
             "resets_at": "2026-12-02T00:00:00Z"},
            {"quota": "monitors_active", "limit": 3, "used": 0, "remaining": 3, "window": "none", "resets_at": None},
        ],
        "llm_features": {"ask": {"status": "available", "resumes_at": None},
                         "summary": {"status": "available", "resumes_at": None}},
    },
    "read_model_watermark": 1042, "notices": [],
}  # fmt: skip


class UsageRequest(EndpointRequest):
    """No parameters: any query parameter or body is refused."""


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UsageKey(_Wire):
    key_id: str = Field(json_schema_extra=NEVER)
    display_prefix: str = Field(json_schema_extra=NEVER)
    name: str = Field(json_schema_extra=USER)
    scopes: list[str] = Field(json_schema_extra=NEVER)
    status: Literal["active", "rotating"] = Field(json_schema_extra=NEVER)
    created_at: ServiceTime = Field(json_schema_extra=NEVER)
    last_used_at: ServiceTime | None = Field(json_schema_extra=NEVER)
    expires_at: ServiceTime | None = Field(json_schema_extra=NEVER)


class QuotaUse(_Wire):
    quota: str = Field(json_schema_extra=NEVER)
    limit: int = Field(ge=0, json_schema_extra=NEVER)
    used: int = Field(ge=0, json_schema_extra=NEVER)
    remaining: int = Field(ge=0, json_schema_extra=NEVER)
    window: Literal["day", "none"] = Field(json_schema_extra=NEVER)
    resets_at: ServiceTime | None = Field(json_schema_extra=NEVER)


class FeatureState(_Wire):
    status: Literal["available", "suspended"] = Field(json_schema_extra=NEVER)
    resumes_at: ServiceTime | None = Field(json_schema_extra=NEVER)


class LlmFeatures(_Wire):
    ask: FeatureState = Field(json_schema_extra=NEVER)
    summary: FeatureState = Field(json_schema_extra=NEVER)


class Usage(_Wire):
    account_id: str = Field(json_schema_extra=NEVER)
    plan: str = Field(json_schema_extra=NEVER)
    key: UsageKey = Field(json_schema_extra=NEVER)
    quotas: list[QuotaUse] = Field(json_schema_extra=NEVER)
    llm_features: LlmFeatures = Field(json_schema_extra=NEVER)


class UsageEnvelope(SingleEnvelope[Usage]):
    model_config = ConfigDict(json_schema_extra={"examples": [EXAMPLE]})


# Today (the database clock's UTC day), the day's counters, the active monitors and the watermark, in one statement.
_READ = """SELECT date_trunc('day', now(), 'UTC'),
  (SELECT coalesce(jsonb_object_agg(quota::text, used), '{}'::jsonb) FROM quota_counters
    WHERE account_id = %(account)s AND window_start = date_trunc('day', now(), 'UTC')),
  (SELECT count(*) FROM monitors WHERE account_id = %(account)s AND status = 'active'),
  (SELECT seq FROM ingest_clock)"""


async def usage(ctx: AdmissionContext) -> UsageEnvelope:
    # The shell's modules import the registry, which imports this module: they are imported here (as EP-01's are).
    from es.shell.auth import outcome  # noqa: PLC0415
    from es.shell.keys import ALL_SCOPES  # noqa: PLC0415
    from es.shell.metering import METERING, Outcome, QuotaMeter, meter_state  # noqa: PLC0415

    key = outcome(ctx).key
    if key is None:
        raise RuntimeError("EP-15 ran without an authenticated key")
    metering = ctx.extras.get(METERING)
    plan = (metering.quotas if isinstance(metering, QuotaMeter) else load_quotas()).plan(key.plan)
    svc = services(ctx)
    try:
        async with svc.connections.connection() as conn:
            row = await (await conn.execute(_READ, {"account": key.account_id})).fetchone()
    except psycopg.Error as exc:
        raise unavailable() from exc
    assert row is not None  # noqa: S101 -- a SELECT without FROM returns its row
    day, used, monitors, watermark = row
    resets = day + timedelta(days=1)
    quotas = [
        QuotaUse(quota=q.value, limit=(n := plan.integer(q.value)), used=(u := int(used.get(q.value, 0))),
                 remaining=max(0, n - u), window="day", resets_at=resets)
        for q in DAILY
    ]  # fmt: skip
    cap = plan.integer(MONITORS_ACTIVE)
    quotas.append(QuotaUse(quota=MONITORS_ACTIVE, limit=cap, used=int(monitors),
                           remaining=max(0, cap - int(monitors)), window="none", resets_at=None))  # fmt: skip
    features = {f: await svc.llm_suspension.state(f) for f in ("ask", "summary")}
    state = meter_state(ctx)
    if state is not None:
        state.select(Outcome.UNMETERED)
    data = Usage(
        account_id=format_id(IdPrefix.ACCOUNT, key.account_id), plan=key.plan,
        key=UsageKey(key_id=format_id(IdPrefix.KEY, key.key_id), display_prefix=key.display_prefix, name=key.name,
                     scopes=[x for x in ALL_SCOPES if x in key.scopes], status=key.status,  # type: ignore[arg-type]
                     created_at=key.created_at, last_used_at=key.last_used_at, expires_at=key.expires_at),
        quotas=quotas,
        llm_features=LlmFeatures(**{
            f: FeatureState(status=s.status, resumes_at=s.resumes_at) for f, s in features.items()
        }),
    )  # fmt: skip
    return UsageEnvelope(data=data, read_model_watermark=int(watermark), notices=ctx.notices.as_list())


ENTRY = EndpointEntry(
    endpoint_id=ENDPOINT_ID,
    method="GET",
    path="/v1/usage",
    success_status=200,
    scope=Scope.READ_USAGE,
    metering=(Metering("default", None, EndpointClass.UNMETERED),),
    mcp_tool=None,
    idempotent_post=False,
    request_model=UsageRequest,
    response_model=UsageEnvelope,
    handler=usage,
    envelope=EnvelopeKind.SINGLE,
    summary="Show the calling key's usage and quotas",
)
