"""The four API notice codes of Part 08 §8.8 on success envelopes (REQ-C6-30; Part 01 §1.6.3; M4b.3, ADR-069).

| Code | Sent when | ``details`` |
|---|---|---|
| ``credential-rotating`` | the calling key is ``rotating`` (in its grace) | ``grace_until``, ``successor_prefix`` |
| ``credential-expiring`` | the calling key has ``expires_at`` within 7 days | ``expires_at`` |
| ``terms-update`` | a Terms ``next`` is published, not accepted | ``version``, ``effective_at``, ``url`` |
| ``service-notice`` | ``console_banner`` is not null; ``message`` carries its text | — |

``AccountNotices.step`` is a hook of admission step 7, after the scope check, so it runs once for every authenticated
request that reached it: REST before the handler, and EP-18 once per tool call and resource read in the façade (whose
twin context carries the key), so MCP passes the codes through its notice lines (Part 07 §7.11). The handler copies
``ctx.notices`` into the success envelope; a refusal carries none. ``Notices`` keeps each code once.

The key codes read the key row step 5 already joined (``KeyRecord``). The other two read ``terms_version`` and
``console_banner`` through ``PolicyCache``: one statement on the API's pool, kept for 60 seconds (assumed), so a
published version or a banner reaches the API within a minute without a read per request. A failed read keeps the
last value (or none) and is logged; a notice never fails a request.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg

from es.clock import Clock
from es.config.brand import BRAND, Brand
from es.shell.admission import AdmissionContext
from es.shell.auth import outcome
from es.shell.terms import TERMS_DOC, Versions, accepted

__all__ = ["CACHE_S", "EXPIRING_DAYS", "AccountNotices", "PolicyCache", "PolicyValues"]

log = logging.getLogger("es.shell.notices")

CACHE_S: Final = 60.0
EXPIRING_DAYS: Final = 7
_KEYS: Final = ("terms_version", "console_banner")
_SQL: Final = "SELECT key, value FROM policy_config WHERE key = ANY(%s)"


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True, slots=True)
class PolicyValues:
    terms: Versions | None = None
    banner: str | None = None

    @classmethod
    def of(cls, values: Mapping[str, Any]) -> PolicyValues:
        banner = values.get("console_banner")
        message = banner.get("message") if isinstance(banner, dict) else None
        text = message.strip() if isinstance(message, str) and message.strip() else None
        return cls(Versions.parse(values.get("terms_version")), text)


type Connect = Callable[[], AbstractAsyncContextManager[psycopg.AsyncConnection[Any]]]


class PolicyCache:
    """``terms_version`` and ``console_banner`` read at most once a ``CACHE_S`` per process."""

    def __init__(self, connect: Connect, clock: Clock, ttl_s: float = CACHE_S) -> None:
        self._connect, self._clock, self._ttl = connect, clock, timedelta(seconds=ttl_s)
        self._values = PolicyValues()
        self._read_at: datetime | None = None
        self._lock = asyncio.Lock()

    async def values(self) -> PolicyValues:
        if self._read_at is not None and self._clock.now() - self._read_at < self._ttl:
            return self._values
        async with self._lock:
            if self._read_at is None or self._clock.now() - self._read_at >= self._ttl:
                try:
                    async with self._connect() as conn:
                        rows = await (await conn.execute(_SQL, [list(_KEYS)])).fetchall()
                    self._values = PolicyValues.of(dict(rows))
                except psycopg.Error as exc:
                    log.warning("notices: policy read failed (%s); the last values stand", type(exc).__name__)
                self._read_at = self._clock.now()
        return self._values


class AccountNotices:
    """Step 7's notice hook. ``policy`` is ``None`` in an application without a database: the key codes only."""

    def __init__(self, clock: Clock, policy: PolicyCache | None = None, brand: Brand = BRAND) -> None:
        self.clock, self.policy, self.brand = clock, policy, brand

    async def step(self, ctx: AdmissionContext) -> None:
        key = outcome(ctx).key
        if key is None:
            return
        now = self.clock.now()
        if key.status == "rotating" and key.grace_until is not None:
            ctx.notices.add(
                "credential-rotating", f"This API key stops working at {_stamp(key.grace_until)}: use its successor.",
                details={"grace_until": _stamp(key.grace_until), "successor_prefix": key.successor_prefix},
            )  # fmt: skip
        if key.expires_at is not None and key.expires_at - now <= timedelta(days=EXPIRING_DAYS):
            ctx.notices.add("credential-expiring", f"This API key expires at {_stamp(key.expires_at)}.",
                            details={"expires_at": _stamp(key.expires_at)})  # fmt: skip
        if self.policy is None:
            return
        values = await self.policy.values()
        terms = None if values.terms is None else values.terms.at(now)
        pending = terms is not None and terms.next is not None and terms.next_effective_at is not None
        if (
            pending
            and terms
            and terms.next
            and terms.next_effective_at
            and not accepted(key.tos_version, Versions(terms.next, terms.next, None, None), now)
        ):
            url = f"{self.brand.public_base_url}/legal/{TERMS_DOC}/{terms.next}"
            ctx.notices.add(
                "terms-update", f"New Terms of Service take effect at {_stamp(terms.next_effective_at)}: {url}",
                details={"version": terms.next, "effective_at": _stamp(terms.next_effective_at), "url": url},
            )  # fmt: skip
        if values.banner is not None:
            ctx.notices.add("service-notice", values.banner)
