"""Step 10 at the service layer (M3.2 AC4, AC5, AC6, AC8): fixture-only entries shaped as EP-06 (a vendor-call route,
completed after its call in its own transaction) and EP-08 (a creating route, completed as the last statement of its
transaction), over the admission chain as ``production_app`` builds it. The entries never enter ``REGISTRY``; their
handlers are scripted (a counted "vendor call", a gate that holds the call open, cited documents, a kill between the
effect and the completion, a returned webhook secret).
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from es.api.app import create_app
from es.api.envelope import EnvelopeKind, SingleEnvelope
from es.api.problems import ProblemError
from es.api.registry import METERING_VARIANT, REGISTRY, EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.strict import EndpointRequest, StrictModel
from es.api.wire import GENERATED, NEVER, USER
from es.clock import FakeClock
from es.config.quotas import Quotas
from es.ids import derived_uuid7
from es.shell.admission import AdmissionContext
from es.shell.auth import outcome
from es.shell.idempotency import IDEMPOTENCY, Claim, IdempotencyStore, SecretRederiver
from es.shell.keys import PgKeyStore
from es.shell.leaks import PgRevoker
from es.shell.limits import ApiRate
from es.shell.metering import METERING, QuotaMeter
from tests.support.database import Database
from tests.support.search import DsnConnections, as_api, search_services
from tests.support.shell import IP_KEY, db_now, owner

__all__ = ["ASK", "MONITORS", "Killed", "Scripted", "effects", "idem_app", "make_effects_table", "records"]

ASK = "/v1/ask"
MONITORS = "/v1/monitors"
EFFECTS = "chaos_effects"  # a fixture-only table: one row per committed creation


class Killed(BaseException):
    """The process dies between the effect's statement and the record's completion: no handler catches it, so no
    refund, no settlement and no release run (a ``BaseException`` passes ``except Exception``)."""


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AskBody(StrictModel):
    question: str = Field(min_length=1, max_length=2000)


class AskRequest(EndpointRequest):
    body: AskBody


class Answer(_Wire):
    text: str = Field(json_schema_extra=GENERATED)
    document_ids: list[str] = Field(json_schema_extra=NEVER)


class MonitorBody(StrictModel):
    name: str = Field(min_length=1, max_length=80)


class MonitorRequest(EndpointRequest):
    body: MonitorBody


class Created(_Wire):
    monitor_id: str = Field(json_schema_extra=NEVER)
    name: str = Field(max_length=80, json_schema_extra=USER)
    webhook_secret: str | None = Field(json_schema_extra=NEVER)


@dataclass
class Scripted:
    """The handlers' script and what they did."""

    connect: Callable[[], AbstractAsyncContextManager[Any]] | None = None
    vendor_calls: int = 0
    gate: threading.Event | None = None  # while set and not released, the Ask "call" is held open
    entered: threading.Event = field(default_factory=threading.Event)
    cite: list[UUID] = field(default_factory=list)
    fail: ProblemError | None = None  # raised after the vendor call
    kill: bool = False
    kill_after_call: bool = False
    violate: bool = False  # the creation's response fails its own checks (a contract-violation)
    secret: str | None = None
    secret_version: int | None = None
    created: int = 0

    async def ask(self, ctx: AdmissionContext) -> SingleEnvelope[Answer]:
        """EP-06's order (§8.6, Part 06 §6.10): ``search_daily``, then ``ask_daily`` before the call."""
        meter = ctx.extras[METERING]
        await meter.charge(ctx, Quota.SEARCH_DAILY)
        ctx.extras[METERING_VARIANT] = "called"
        await meter.charge(ctx, Quota.ASK_DAILY)
        self.entered.set()
        while self.gate is not None and not self.gate.is_set():
            await asyncio.sleep(0.01)
        self.vendor_calls += 1
        if self.kill_after_call:  # the process dies after the paid call, before the record's completion
            raise Killed
        if self.fail is not None:
            raise self.fail
        question = ctx.parsed.body.question  # type: ignore[union-attr]
        answer = Answer(text=f"An answer about {question}.", document_ids=[f"doc_{d}" for d in self.cite])
        return SingleEnvelope[Answer](data=answer, read_model_watermark=1, notices=[])

    async def create(self, ctx: AdmissionContext) -> SingleEnvelope[Created]:
        key = outcome(ctx).key
        assert key is not None and self.connect is not None
        self.created += 1
        monitor = derived_uuid7(1_765_000_000_000, f"mon:{self.created}")
        name = ctx.parsed.body.name  # type: ignore[union-attr]
        if self.violate:  # past the response model's bound: the schema check withholds it
            name = "x" * 81
        data = Created.model_construct(monitor_id=f"mon_{monitor}", name=name, webhook_secret=self.secret)
        payload = SingleEnvelope[Created](data=data, read_model_watermark=1, notices=[])
        claim = ctx.extras.get(IDEMPOTENCY)
        async with self.connect() as conn, conn.transaction():
            await conn.execute(f"INSERT INTO {EFFECTS} (account_id) VALUES (%s)", [key.account_id])  # noqa: S608
            if self.kill:
                raise Killed
            if isinstance(claim, Claim):
                claim.secret_version = self.secret_version
                await claim.complete_in(conn, payload)
        return payload

    def registry(self) -> tuple[EndpointEntry, ...]:
        ask = EndpointEntry(
            6, "POST", ASK, 200, Scope.ASK_QUERY,
            (Metering("called", Quota.ASK_DAILY, EndpointClass.SYNTHESIS),
             Metering("no_call", Quota.SEARCH_DAILY, EndpointClass.SYNTHESIS)),
            None, True, AskRequest, SingleEnvelope[Answer], self.ask, EnvelopeKind.SINGLE,
        )  # fmt: skip
        create = EndpointEntry(
            8, "POST", MONITORS, 201, Scope.WRITE_MONITORS,
            (Metering("default", Quota.READ_DAILY, EndpointClass.LIVE_READ),), None, True, MonitorRequest,
            SingleEnvelope[Created], self.create, EnvelopeKind.SINGLE,
        )  # fmt: skip
        return (ask, create, *(e for e in REGISTRY if e.endpoint_id in (7, 15, 16)))


def make_effects_table(db: Database) -> None:
    owner(db, f"CREATE TABLE IF NOT EXISTS {EFFECTS} (n bigserial PRIMARY KEY, account_id uuid NOT NULL)")


def idem_app(
    db: Database, scripted: Scripted, *, rederive: SecretRederiver | None = None, quotas: Quotas | None = None
) -> Any:
    """The application with step 10 installed, over fresh ``es_api`` autocommit connections."""
    conns = DsnConnections(as_api(db.dsn))
    pool = cast(Any, conns)
    scripted.connect = conns.connection
    now = db_now(db)
    return create_app(
        clock=FakeClock(now), registry=scripted.registry(), keys=PgKeyStore(pool), ip_key=IP_KEY,
        revoker=PgRevoker(pool), api_rate=ApiRate(pool, IP_KEY, quotas), metering=QuotaMeter(conns.connection, quotas),
        idempotency=IdempotencyStore(conns.connection, rederive),
        services=search_services(db.dsn, clock=FakeClock(now)),
    )  # fmt: skip


def effects(db: Database) -> int:
    return int(owner(db, f"SELECT count(*) FROM {EFFECTS}")[0][0])  # noqa: S608


def records(db: Database) -> list[dict[str, Any]]:
    """Every idempotency record, the response decoded."""
    rows = owner(db, "SELECT created_at, expires_at, status_code, response, fingerprint, scope_hash "
                     "FROM idempotency_records ORDER BY created_at")  # fmt: skip
    names = ("created_at", "expires_at", "status_code", "response", "fingerprint", "scope_hash")
    found = [dict(zip(names, r, strict=True)) for r in rows]
    for r in found:
        r["response"] = None if r["response"] is None else json.loads(bytes(r["response"]))
    return found
