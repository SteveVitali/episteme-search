"""The two outbound seams of the monitor API (spec Part 07 §7.4, §7.6; Part 01 §1.12; REQ-C5-12, REQ-C5-13; I-16;
ADR-061).

- **The URL guard** runs at each place §7.4 orders it: create with a webhook, a new ``webhook_url``, ``channel`` poll →
  webhook, and re-activation. It answers ``None`` (allowed) or a reason code of §7.6, which the API turns into 400
  ``invalid-request`` on ``webhook_url``. Until M4a.3 installs §7.6's static rules and resolution, the guard is
  ``StrictInputOnly``: the request model's strict input is the whole check.
- **The ping** is the signed ``monitor.ping`` that re-activates a ``webhook_failing`` monitor (§7.4). The API calls it
  through ``PingPort`` before the transaction, with no row lock held. M4a.4 supplies the real port (the guarded client,
  the signature header, the 10 s limit). Until then ``NoPing`` answers 503 ``service-unavailable``: nothing is ever
  sent to a stored URL by this ticket's code, and no monitor can be ``webhook_failing`` before M4a.4's deliveries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from es.api.problems import ProblemError

__all__ = ["MonitorPorts", "NoPing", "PingPort", "PingRequest", "PingResult", "StrictInputOnly", "UrlGuard"]


class UrlGuard(Protocol):
    async def check(self, url: str) -> str | None:
        """``None`` when ``url`` may be stored and sent to; otherwise §7.6's reason code (never an address)."""
        ...


class StrictInputOnly:
    """The guard until M4a.3: strict input (the request model) is the whole check."""

    async def check(self, url: str) -> str | None:
        return None


@dataclass(frozen=True)
class PingRequest:
    """What the ping needs: the monitor, the URL to send to, the current secret's version (the port derives and signs),
    and ``resume_seq``, the newest ``last_match_seq`` among the monitor's ``succeeded`` deliveries or ``None``, which
    the port encodes as EP-13's cursor (§7.7) for ``resume_after``."""

    monitor_id: UUID
    webhook_url: str
    secret_version: int
    resume_seq: int | None


@dataclass(frozen=True)
class PingResult:
    ok: bool  # a 2xx answer
    code: str | None = None  # otherwise the failure code of §7.5 (``timeout``, ``http_500``, ``ssrf_refused``, ...)


class PingPort(Protocol):
    async def ping(self, request: PingRequest) -> PingResult: ...


class NoPing:
    """The port until M4a.4 wires the real ping: re-activation is briefly unavailable, and nothing is sent."""

    async def ping(self, request: PingRequest) -> PingResult:
        raise ProblemError("service-unavailable", "Re-activation is not available yet.", retry_after=60)


@dataclass
class MonitorPorts:
    """What the monitor endpoints need beyond the database: the webhook master (§9.8's member file, read once at
    start), the URL guard, the ping port and (M4a.2) ``cursor_key``, which seals EP-13's cursors (§7.7; None: EP-13
    answers 503, as an application built without the master does for every monitor endpoint)."""

    master: bytes = field(repr=False)
    url_guard: UrlGuard = field(default_factory=StrictInputOnly)
    ping: PingPort = field(default_factory=NoPing)
    cursor_key: bytes | None = field(default=None, repr=False)
