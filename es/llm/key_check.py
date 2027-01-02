"""The Anthropic key check (spec Part 09 §9.11's ``anthropic-key-refused``; Q-120; ADR-098).

The api, which holds the key (§9.8; the worker holds none, REQ-D1-15), checks it about once an hour with the builder's
fixed ``count_tokens`` request, free at the vendor (``es.llm.client.Claude.check_key``). Every ``TRY_EVERY_S`` each api
process tries ``CLAIM_SQL``, an upsert of the one ``instance_state`` row ``anthropic_key_check`` under its own random
owner id, which wins when the row is absent, when the process owns it and it is ``RECHECK_AFTER`` old, or when it is
``OWNER_GONE_AFTER`` old (an owner gone). Only the winner calls. A refused key (401, 403) logs
``ALERT anthropic-key-refused: status <code>``, which the api's bridge turns into the ``ops.alert`` line A2 matches,
throttled by ADR-096's doubling; anything else is quiet. Only status codes are read: never the key, provider text or
an exception's text (I-1, §6.11). It runs in the api's lifespan only where the real-client rule allows the Claude
client (``may_check``). No migration: ``es_api`` already writes ``instance_state`` (0002).
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import timedelta
from typing import Any, Final, Protocol

import psycopg

from es.config.secrets import SecretFiles
from es.config.settings import Settings
from es.llm.builder import CountRequest
from es.llm.client import CLAUDE, KeyCheckResult
from es.vendors.factory import RealClientRefusedError, require_real_client

__all__ = [
    "CHECK",
    "CLAIM_SQL",
    "OWNER_GONE_AFTER",
    "RECHECK_AFTER",
    "STATE_KEY",
    "TRY_EVERY_S",
    "KeyCheck",
    "may_check",
]

log = logging.getLogger(__name__)

type Connect = Callable[[], AbstractAsyncContextManager[psycopg.AsyncConnection[Any]]]

CHECK: Final = "anthropic-key-refused"  # §9.11's row (Q-120)
STATE_KEY: Final = "anthropic_key_check"
TRY_EVERY_S = 300.0  # every 5 minutes each process tries to claim the check
RECHECK_AFTER = timedelta(minutes=55)  # the owner checks again
OWNER_GONE_AFTER = timedelta(minutes=70)  # any process takes the check over

CLAIM_SQL = """
INSERT INTO instance_state (key, value, updated_at)
VALUES (%(key)s, jsonb_build_object('owner', %(owner)s::text), now())
ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
 WHERE (instance_state.value->>'owner' = %(owner)s AND instance_state.updated_at <= now() - %(recheck)s::interval)
    OR instance_state.updated_at <= now() - %(gone)s::interval
RETURNING key"""
STATE_SQL = """
UPDATE instance_state SET value = value || jsonb_build_object('state', %(state)s::text)
 WHERE key = %(key)s AND value->>'owner' = %(owner)s"""


class KeyChecker(Protocol):
    async def check_key(self, request: CountRequest) -> KeyCheckResult: ...  # es.llm.client.Claude's


def may_check(settings: Settings) -> bool:
    """The real-client rule for the Claude client (``es.vendors.factory``): production mode and the key file."""
    try:
        path = SecretFiles.from_settings(settings).path(CLAUDE.secret)
        require_real_client(settings, service=CLAUDE.service, secret_file=path)
    except RealClientRefusedError:
        return False
    return True


class KeyCheck:
    """One api process's side of the check: ``tick`` claims the row and, when it won, checks; ``run`` ticks every
    ``every_s`` until cancelled."""

    def __init__(
        self, connect: Connect, claude: KeyChecker, request: CountRequest, *, owner: str | None = None,
        every_s: float = TRY_EVERY_S,
    ) -> None:  # fmt: skip
        self._connect = connect
        self._claude = claude
        self._request = request
        self.owner = owner or secrets.token_hex(8)
        self._every_s = every_s

    async def claim(self) -> bool:
        """Whether this process checks now (``CLAIM_SQL``)."""
        params = {"key": STATE_KEY, "owner": self.owner, "recheck": RECHECK_AFTER, "gone": OWNER_GONE_AFTER}
        async with self._connect() as conn:
            row = await (await conn.execute(CLAIM_SQL, params)).fetchone()
        return row is not None

    async def tick(self) -> KeyCheckResult | None:
        """One try: None when another process owns the check or it is not yet due; else the check's result."""
        if not await self.claim():
            return None
        result = await self._claude.check_key(self._request)
        if result.state == "refused":
            log.error("ALERT anthropic-key-refused: status %d", result.status or 0)
        else:
            log.info("anthropic key check: %s", result.state)
        async with self._connect() as conn:
            await conn.execute(STATE_SQL, {"key": STATE_KEY, "owner": self.owner, "state": result.state})
        return result

    async def run(self) -> None:
        """Tick until cancelled. A failed tick (the database, the secret file) is a warning with its class only."""
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("anthropic key check not run (%s)", type(exc).__name__)
            await asyncio.sleep(self._every_s)
