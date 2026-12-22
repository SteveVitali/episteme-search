"""The two outbound seams of the monitor API (spec Part 07 §7.4, §7.6; Part 01 §1.12; REQ-C5-12, REQ-C5-13,
REQ-C5-14; I-16; ADR-061, ADR-063).

- **The URL guard** runs at each place §7.4 orders it: create with a webhook, a new ``webhook_url``, ``channel`` poll →
  webhook, and re-activation. It answers ``None`` (allowed) or a reason code of §7.6, which the API turns into 400
  ``invalid-request`` on ``webhook_url``. It is §7.6's guarded client (``es.monitors.guarded``): the static rules,
  then the one resolution, whose refusal is ``ssrf_refused``.
- **The ping** is the signed ``monitor.ping`` that re-activates a ``webhook_failing`` monitor (§7.4). The API calls it
  through ``PingPort`` before the transaction, with no row lock held. The api wires M4a.4's ``SignedPing``
  (``es.monitors.ping``: the guarded client, the signature header, the 10 s limit). ``NoPing`` remains the default of
  an application built without it (test worlds that never re-activate): it answers 503 ``service-unavailable`` and
  sends nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from es.api.problems import ProblemError
from es.monitors.guarded import GuardedClient

__all__ = ["MonitorPorts", "NoPing", "PingPort", "PingRequest", "PingResult", "UrlGuard"]


class UrlGuard(Protocol):
    async def check(self, url: str) -> str | None:
        """``None`` when ``url`` may be stored and sent to; otherwise §7.6's reason code (never an address)."""
        ...


@dataclass(frozen=True)
class PingRequest:
    """What the ping needs: the monitor, the URL to send to, the current secret's version (the port derives and signs),
    ``resume_seq``, the newest ``last_match_seq`` among the monitor's ``succeeded`` deliveries or ``None``, which the
    port encodes as EP-13's cursor (§7.7) for ``resume_after``, and the fresh ``delivery_id`` (M4a.4; the database's
    ``uuidv7()``)."""

    monitor_id: UUID
    webhook_url: str
    secret_version: int
    resume_seq: int | None
    delivery_id: UUID


@dataclass(frozen=True)
class PingResult:
    ok: bool  # a 2xx answer
    code: str | None = None  # otherwise the failure code of §7.5 (``timeout``, ``http_500``, ``ssrf_refused``, ...)


class PingPort(Protocol):
    async def ping(self, request: PingRequest) -> PingResult: ...


class NoPing:
    """The port of an application built without the ping (M4a.4 wires ``SignedPing`` in the api): re-activation is
    unavailable, and nothing is sent."""

    async def ping(self, request: PingRequest) -> PingResult:
        raise ProblemError("service-unavailable", "Re-activation is not available yet.", retry_after=60)


@dataclass
class MonitorPorts:
    """What the monitor endpoints need beyond the database: the webhook master (§9.8's member file, read once at
    start), the URL guard (§7.6's guarded client), the ping port and (M4a.2) ``cursor_key``, which seals EP-13's
    cursors (§7.7; None: EP-13 answers 503, as an application built without the master does for every monitor
    endpoint)."""

    master: bytes = field(repr=False)
    url_guard: UrlGuard = field(default_factory=GuardedClient)
    ping: PingPort = field(default_factory=NoPing)
    cursor_key: bytes | None = field(default=None, repr=False)
