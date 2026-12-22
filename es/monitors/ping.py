"""The signed re-activation ping (spec Part 07 §7.4, the ping bullet; Part 01 §1.12.5 ``monitor.ping``; REQ-C5-12,
REQ-B1-32; I-8, I-16; ADR-064). It replaces M4a.1's ``NoPing`` in the api.

The API process sends it synchronously, before EP-11's transaction and with no row lock held, through §7.6's guarded
client: 10 s in all (the client's limit, the lookup within it). The body is ``{type, delivery_id, monitor_id,
created_at, resume_after}``: ``delivery_id`` is fresh (the database's ``uuidv7()``, read by the route), ``created_at``
and the signature's ``t`` are the send time, and ``resume_after`` is EP-13's cursor at the newest ``last_match_seq``
among the monitor's ``succeeded`` deliveries, or null. It is signed by the current secret alone. It is not an outbox
row, is never retried and changes no failure state; anything but a 2xx comes back with §7.5's code, which EP-11
answers as 400 on ``webhook_url``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from es.clock import SYSTEM_CLOCK, Clock
from es.ids import IdPrefix, format_id
from es.monitors.cursor import MatchCursor
from es.monitors.guarded import GuardedClient
from es.monitors.ports import PingRequest, PingResult
from es.monitors.secrets import secret_for
from es.monitors.webhook import PING, PingBody, encode, request_headers, signature_header, unix_seconds

__all__ = ["SignedPing"]


@dataclass
class SignedPing:
    """The ``PingPort`` of production: the master and ``cursor_key`` of the api, and its one guarded client."""

    master: bytes = field(repr=False)
    cursor_key: bytes = field(repr=False)
    client: GuardedClient
    clock: Clock = SYSTEM_CLOCK

    async def ping(self, request: PingRequest) -> PingResult:
        sent_at = self.clock.now()
        t = unix_seconds(sent_at)
        resume = (
            None
            if request.resume_seq is None
            else MatchCursor(request.monitor_id, request.resume_seq, t).encode(self.cursor_key)
        )
        delivery = format_id(IdPrefix.DELIVERY, request.delivery_id)
        body = encode(PingBody(delivery_id=delivery, monitor_id=format_id(IdPrefix.MONITOR, request.monitor_id),
                               created_at=sent_at, resume_after=resume))  # fmt: skip
        secret = secret_for(self.master, request.monitor_id, request.secret_version)
        result = await self.client.send(
            request.webhook_url, body, request_headers(PING, delivery, signature_header([secret], t, body))
        )
        return PingResult(ok=result.ok, code=result.code)
