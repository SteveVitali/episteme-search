"""What the database-backed endpoints share (EP-01 and EP-07 from M1.6b; EP-02 to EP-04 from M2.1).

``ApiServices`` is built once per application and reaches a handler as ``ctx.extras["services"]``: the connections (the
API's pool in production, ``es.search.pipeline.PoolConnections``), the search pipeline of M1.6a, the process's Voyage
spend writer (step 11 of Part 05 §5.1.3), the frozen-set lifetime (Part 10 §10.5), the clock (I-12), the reader of the
versions a summary is valid for (``es.llm.summary_cache``), the LLM suspension provider EP-15 reads
(``es.llm.suspension``; the default answers ``available``, production reads its Claude client's), and the process's one
Claude client (``es.llm.client``; None in an application built without one, so EP-05 and EP-06 have no model to call),
with the limits and leases of a generation (``es.llm.limits``, ``es.llm.leases``) and what a cancelled request still
owes (``es.shell.closing``). An application built without them (one built only for its OpenAPI document, or a framework
test) answers a database-backed endpoint with 503 ``service-unavailable``, never a response.

``production_services`` wires the API's pool to the real Voyage client behind the real-client rule, the opt-out gate
shared by the query encoder and the reranker, and one ``SpendLedger`` whose lost-write rule closes both Voyage stages
(§5.11.2).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from psycopg_pool import AsyncConnectionPool

from es.api.problems import ProblemError
from es.clock import SYSTEM_CLOCK, Clock
from es.config.settings import Settings
from es.llm.leases import Leases
from es.llm.limits import GenerationLimits, load_limits
from es.llm.summary_cache import InForce
from es.llm.suspension import AlwaysAvailable, LlmSuspension
from es.search.budget import SpendLedger, VoyageCall
from es.search.frozen import set_lifetime
from es.search.pipeline import Connections, PoolConnections, SearchPipeline
from es.search.query_embedding import QueryEmbedder
from es.search.rerank import Reranker
from es.shell.admission import DB_UNAVAILABLE_RETRY_AFTER_S, AdmissionContext
from es.shell.closing import Closing
from es.vendors.voyage import OptOutGate, voyage_client

if TYPE_CHECKING:
    from es.llm.client import Claude
    from es.monitors.ports import MonitorPorts

__all__ = ["SERVICES", "ApiServices", "production_services", "services", "unavailable"]

log = logging.getLogger("es.api")

SERVICES = "services"  # the ctx.extras key


@dataclass
class ApiServices:
    connections: Connections
    pipeline: SearchPipeline
    spend: SpendLedger | None = None
    lifetime: timedelta = field(default_factory=set_lifetime)
    clock: Clock = SYSTEM_CLOCK
    summary_versions: InForce = field(default_factory=InForce)
    llm_suspension: LlmSuspension = field(default_factory=AlwaysAvailable)  # EP-15's llm_features
    claude: Claude | None = None  # the one client to Claude (EP-05 and EP-06 call it)
    limits: GenerationLimits = field(default_factory=load_limits)
    closing: Closing = field(default_factory=Closing)
    monitors: MonitorPorts | None = None  # the webhook master, URL guard and ping (EP-08 to EP-14; None: 503)

    @property
    def leases(self) -> Leases:
        return Leases(self.connections.connection, self.limits, self.closing)

    async def aclose(self) -> None:
        """Let cut requests finish what they owe, then stop the spend writers: the Voyage retry, and Claude's
        settlements in flight, then its client."""
        await self.closing.drain()
        if self.spend is not None:
            await self.spend.aclose()
        if self.claude is not None:
            await self.claude.aclose()

    async def meter(self, calls: Sequence[VoyageCall]) -> None:
        """Step 11's Voyage leg: a metering failure is logged and never fails the search; a lost row closes the
        Voyage line in this process (the ledger's rule, §5.11.2)."""
        if not calls or self.spend is None:
            return
        try:
            await self.spend.record(self.connections.connection, calls)
        except Exception as exc:  # the ledger keeps the row and alerts on a database error; anything else is logged
            log.error("voyage metering failed: %s", type(exc).__name__)


def unavailable() -> ProblemError:
    """503 ``service-unavailable``: a leg, freezing or hydration failed on the database (§5.11.3)."""
    return ProblemError(
        "service-unavailable", "The service is briefly unavailable.", retry_after=DB_UNAVAILABLE_RETRY_AFTER_S
    )


def services(ctx: AdmissionContext) -> ApiServices:
    found = ctx.extras.get(SERVICES)
    if not isinstance(found, ApiServices):
        log.error("%s needs the database services, which this application was built without", ctx.path)
        raise unavailable()
    return found


def production_services(
    pool: AsyncConnectionPool[Any], settings: Settings, monitors: MonitorPorts | None = None
) -> ApiServices:
    """The API process's services on its pool. The Voyage and Claude clients are built lazily, at the first call that
    needs one, behind the real-client rule (``voyage_client``, ``claude_sdk``), so none exists in test or drill
    modes."""

    gate = OptOutGate()
    spend = SpendLedger()
    connections = PoolConnections(pool)
    pipeline = SearchPipeline(
        connections,
        QueryEmbedder(lambda: voyage_client(settings, gate), gate=gate),
        Reranker(lambda: voyage_client(settings, gate), gate=gate),
        line_closed=lambda: spend.closed,
    )
    from es.llm.client import Claude, claude_sdk  # noqa: PLC0415 -- the worker's registry imports this module, not the SDK

    claude = Claude(connections.connection, lambda: claude_sdk(settings))
    return ApiServices(connections, pipeline, spend, llm_suspension=claude.suspension, claude=claude, monitors=monitors)
