"""WH-1 on the wire (spec Part 01 §1.12.5; Part 07 §7.5 "Secrets and signatures"; REQ-B1-32, REQ-C5-09, REQ-C5-10;
I-1, I-8, I-9; ADR-064).

- **Bodies.** ``monitor.matches``: ``{type, delivery_id, monitor_id, created_at, matches, resume_after, notices}``
  with 1 to 25 ``MonitorMatch`` items (§1.9.1, EP-13's model, so the document is the one projection's card, §2.1);
  ``monitor.ping``: ``{type, delivery_id, monitor_id, created_at, resume_after}``. Neither model has a member that
  could hold the monitor's ``q`` or ``name``. A body is the model's compact JSON, the exact bytes that are signed and
  sent.
- **The signature.** ``Episteme-Signature: t=<unix>,v1=<hex>[,v1=<hex>]``: one ``v1`` for each signing secret, the
  current one first (``es.monitors.secrets.signing_secrets``), each over ``"<t>.<raw body>"``.
- **The headers** are exactly §1.12.5's: ``Content-Type``, ``User-Agent`` (``BRAND.webhook_user_agent``),
  ``Episteme-Event``, ``Episteme-Delivery-Id`` and ``Episteme-Signature``; the guarded client adds only ``Host`` and
  ``Content-Length``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from es.api.envelope import Notice
from es.api.projection import DocumentCard
from es.api.wire import NEVER, ServiceTime
from es.config.brand import BRAND
from es.monitors.secrets import signature_v1

__all__ = [
    "MATCHES",
    "MAX_MATCHES",
    "PING",
    "MatchesBody",
    "MonitorMatch",
    "PingBody",
    "encode",
    "request_headers",
    "signature_header",
    "unix_seconds",
]

MATCHES: Final = "monitor.matches"
PING: Final = "monitor.ping"
MAX_MATCHES: Final = 25  # §1.12.5: 1 to 25 matches a delivery


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MonitorMatch(_Body):
    """§1.9.1 ``MonitorMatch``: EP-13's item and WH-1's (one model, so a delivery's ``matches`` are EP-13's)."""

    match_id: str = Field(json_schema_extra=NEVER)
    monitor_id: str = Field(json_schema_extra=NEVER)
    matched_at: ServiceTime = Field(json_schema_extra=NEVER)
    score: float | None = Field(json_schema_extra=NEVER)  # cosine, or null when no vector took part
    match_basis: Literal["lexical", "semantic", "both"] = Field(json_schema_extra=NEVER)
    document: DocumentCard = Field(json_schema_extra=NEVER)


class MatchesBody(_Body):
    """``monitor.matches``: ``resume_after`` is the cursor EP-13 gives after the delivery's last match."""

    type: Literal["monitor.matches"] = Field(default=MATCHES, json_schema_extra=NEVER)
    delivery_id: str = Field(json_schema_extra=NEVER)
    monitor_id: str = Field(json_schema_extra=NEVER)
    created_at: ServiceTime = Field(json_schema_extra=NEVER)
    matches: list[MonitorMatch] = Field(min_length=1, max_length=MAX_MATCHES, json_schema_extra=NEVER)
    resume_after: str = Field(json_schema_extra=NEVER)
    notices: list[Notice] = Field(json_schema_extra=NEVER)


class PingBody(_Body):
    """``monitor.ping``: ``resume_after`` is the last delivered cursor, or null."""

    type: Literal["monitor.ping"] = Field(default=PING, json_schema_extra=NEVER)
    delivery_id: str = Field(json_schema_extra=NEVER)
    monitor_id: str = Field(json_schema_extra=NEVER)
    created_at: ServiceTime = Field(json_schema_extra=NEVER)
    resume_after: str | None = Field(json_schema_extra=NEVER)


def encode(body: MatchesBody | PingBody) -> bytes:
    """The raw body: the model's compact JSON (no whitespace), the bytes signed and sent."""
    return body.model_dump_json().encode("utf-8")


def signature_header(secrets: Sequence[str], t: int, body: bytes) -> str:
    """``t=<t>,v1=…``, one ``v1`` per secret in the order given (the current secret first)."""
    if not secrets:
        raise ValueError("a delivery is signed by at least one secret")
    return f"t={t}," + ",".join(f"v1={signature_v1(secret, t, body)}" for secret in secrets)


def request_headers(event: str, delivery_id: str, signature: str) -> dict[str, str]:
    """Exactly §1.12.5's header set, nothing the caller controls."""
    return {
        "Content-Type": "application/json",
        "User-Agent": BRAND.webhook_user_agent,
        "Episteme-Event": event,
        "Episteme-Delivery-Id": delivery_id,
        "Episteme-Signature": signature,
    }


def unix_seconds(instant: datetime) -> int:
    """``t``: the attempt's send time in whole Unix seconds."""
    return int(instant.timestamp())
