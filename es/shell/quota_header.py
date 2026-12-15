"""``Episteme-Quota`` (spec Part 01 §1.13.3, §1.4.2; Part 08 §8.7; REQ-B1-35, REQ-C6-23; ADR-045).

An RFC 9651 List: one Token per quota, each with the Integer parameters ``limit``, ``remaining`` and ``reset``
(seconds). It names ``rate_minute`` and each daily quota the request touched, and ``rerank_daily`` only when it bit.

- ``rate_minute`` comes from step 9's reading (``es.shell.limits.RateReading``: the ``tat`` the GCRA statement returned
  and that statement's own database clock): ``remaining = max(0, floor((tau - (tat - now)) / T) + 1)``,
  ``reset = ceil(max(0, tat - now))``, ``limit`` the plan's sustained rate.
- a daily quota comes from step 11's ``used`` (``MeterState.used``: the counter after the request's admission, the
  limit on a refusal): ``remaining = max(0, limit - used)``, ``reset`` the seconds from the request's clock reading
  to the next 00:00Z. A refunded call therefore shows the counter after its admission, not after its refund (O1).

The header is present on every response whose request reached step 9 (served, refused at step 9 or later, or failed
later): that is every metered response, 429s included. An SSE response reflects the state when the stream opened:
``snapshot_at_stream_open``, which ``es.api.app`` calls just before a stream starts, freezes the value the middleware
sends.
"""

from __future__ import annotations

import math
from datetime import timedelta

from es.shell.admission import AdmissionContext
from es.shell.limits import RATE_READING, RateReading
from es.shell.metering import METER, RERANK_DAILY, MeterState

__all__ = ["HEADER", "QUOTA_AT_OPEN", "episteme_quota", "member", "snapshot_at_stream_open"]

HEADER = "Episteme-Quota"
QUOTA_AT_OPEN = "quota_at_open"  # the ctx.extras key of the value frozen when a stream opened


def member(name: str, limit: int, remaining: int, reset: int) -> str:
    """One List member: a Token with three Integer parameters (RFC 9651 §3.1, §3.1.2)."""
    return f"{name};limit={int(limit)};remaining={int(remaining)};reset={int(reset)}"


def _daily(state: MeterState) -> list[str]:
    if state.called_at is None or state.window_start is None:
        return []
    reset = max(0, math.ceil((state.window_start + timedelta(days=1) - state.called_at).total_seconds()))
    found = []
    for name, used in state.used.items():
        limit = state.plan.integer(name)
        found.append(member(name, limit, max(0, limit - used), reset))
    if state.rerank_bit:
        found.append(member(RERANK_DAILY, state.plan.integer(RERANK_DAILY), 0, reset))
    return found


def episteme_quota(ctx: AdmissionContext) -> str | None:
    """The header's value for the request, or None when it did not reach step 9 (nothing metered it)."""
    frozen = ctx.extras.get(QUOTA_AT_OPEN)
    if isinstance(frozen, str):
        return frozen
    reading = ctx.extras.get(RATE_READING)
    if not isinstance(reading, RateReading):
        return None
    members = [member("rate_minute", reading.rate_minute, reading.remaining(), reading.reset())]
    state = ctx.extras.get(METER)
    if isinstance(state, MeterState):
        members += _daily(state)
    return ", ".join(members)


def snapshot_at_stream_open(ctx: AdmissionContext) -> str | None:
    """Freeze the header at a stream's open (§1.13.3): a charge taken later in the turn does not change what was
    sent. ``es.api.app`` calls it before it starts a stream."""
    value = episteme_quota(ctx)
    if value is not None:
        ctx.extras[QUOTA_AT_OPEN] = value
    return value
