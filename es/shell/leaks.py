"""Credential-in-URL and plain-HTTP leaks (spec Part 08 §8.4 "URL keys", Part 09 §9.6 "Plain HTTP", Part 01 §1.3.1;
Q-49; REQ-C6-15, REQ-F1-12).

**Detection (admission step 2, first; no database).** ``LeakGuard.detect`` runs before the routing checks, so a leaked
key is caught even on a request they would refuse (404, 405, 413, a URL over 4 KiB). In order:

1. **Plain HTTP.** A request from a global address (M1.2a's ``client_ip``) whose scheme is not ``https`` reached the
   application (a later listener or a proxy mistake): 403 ``invalid-request``. Its header values, query and body (read
   here, at most 16 KiB) are scanned for keys. Health checks and the deploy smoke test come from private addresses,
   which ``client_ip`` does not treat as clients, so they pass.
2. **A credential in the URL** (``/v1`` only, as step 2 of §8.6): a key in any query name or value or in the path,
   or any credential-named query parameter (``api_key``, ``apikey``, ``access_token``, ``token``, ``key``): 400
   ``invalid-request``.

A key is a match of the scanner regex, without its word boundaries, whose checksum holds (§8.4 "match … by the regex,
checksum and ``secret_sha256``"). At most ``MAX_LEAKED_KEYS`` distinct keys are taken from one request, so one request
costs at most three revocation transactions; the rest are logged as skipped. Detection only records the leak and
refuses; the refusal is held while step 3 runs.

**Revocation (step 3, after the per-IP layer admits).** ``LeakGuard.revoke`` runs the revocation function on each
key found, with reason ``leak_url`` or ``leak_http``, then answers the 400 or 403. Because it runs after L1b and L2, a
flood of such requests still reaches no SQL (§8.4, O1). The ``detail`` claims a revocation only when one happened: an
unknown, dead or malformed key, or a database failure (logged as ``leak-revocation-failed``), gets the refusal alone.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, unquote

import psycopg
from psycopg_pool import AsyncConnectionPool

from es.api.problems import invalid_request
from es.shell.admission import AdmissionContext
from es.shell.client_ip import ClientAddress
from es.shell.keys import secret_sha256, well_formed
from es.shell.revoke import RevokedKey, revoke_key
from es.shell.safety import SafetyRecordError

__all__ = [
    "CREDENTIAL_PARAMS",
    "LEAK",
    "LEAK_ACTOR",
    "Leak",
    "LeakGuard",
    "PgRevoker",
    "Revoker",
    "keys_in",
    "plain_http",
    "url_leak",
]

log = logging.getLogger("es.shell.leaks")

LEAK = "leak"  # the ctx.extras key of a detected leak
LEAK_ACTOR = "system:api"  # the audit actor of a revocation the API makes itself
CREDENTIAL_PARAMS = frozenset({"api_key", "apikey", "access_token", "token", "key"})  # §1.3.1, §8.4
MAX_SCANNED_BODY = 16 * 1024  # the API's body limit (§1.3.1); a plain-HTTP body is scanned up to it
MAX_LEAKED_KEYS = 3  # keys revoked for one request: each is a transaction, and well-formed keys cost nothing to forge
# §8.3's scanner regex without its word boundaries: a key glued to other text (``Bearer%20esk_…``, ``esk_…_x``) counts.
_EMBEDDED_KEY = re.compile(r"esk_[0-9A-Za-z]{49}")


def keys_in(text: str) -> list[str]:
    """The keys in ``text``: candidate matches whose checksum holds."""
    return [m.group() for m in _EMBEDDED_KEY.finditer(text) if well_formed(m.group())]


@dataclass
class Leak:
    """A detected leak: its kind (``url`` or ``http``) and each well-formed key found, by hash, with where it was."""

    kind: str
    found: dict[bytes, str] = field(default_factory=dict)  # secret_sha256 → position (header | query | body | path)
    skipped: int = 0  # distinct keys past MAX_LEAKED_KEYS: not revoked

    def add(self, position: str, text: str) -> None:
        for key in keys_in(text):
            digest = secret_sha256(key)
            if digest in self.found:
                continue
            if len(self.found) >= MAX_LEAKED_KEYS:
                self.skipped += 1
                continue
            self.found[digest] = position


def plain_http(ctx: AdmissionContext) -> bool:
    """§9.6: a global client address and a scheme other than ``https``."""
    return isinstance(ctx.extras.get("client_ip"), ClientAddress) and ctx.extras.get("scheme") != "https"


def _query_pairs(raw_query: bytes) -> list[tuple[str, str]]:
    return parse_qsl(raw_query.decode("latin-1"), keep_blank_values=True)


def url_leak(ctx: AdmissionContext) -> Leak | None:
    """Step 2's URL check: a key anywhere in the query or path, or a credential-named parameter (keys or not)."""
    leak = Leak("url")
    named = False
    raw_query = ctx.raw_query.decode("latin-1")
    for name, value in _query_pairs(ctx.raw_query):
        named = named or name.strip().lower() in CREDENTIAL_PARAMS
        leak.add("query", name)
        leak.add("query", value)
    leak.add("query", raw_query)
    leak.add("query", unquote(raw_query))
    raw_path = ctx.extras.get("raw_path", b"")
    path = raw_path.decode("latin-1") if isinstance(raw_path, bytes) else ctx.path
    leak.add("path", path)
    leak.add("path", unquote(path))
    return leak if named or leak.found else None


async def _bounded_body(ctx: AdmissionContext) -> bytes:
    """The body as far as ``MAX_SCANNED_BODY`` (the rest is never read: the answer is a refusal)."""
    receive = ctx.extras.get("receive")
    if receive is None:
        return ctx.body
    chunks: list[bytes] = []
    size = 0
    while size <= MAX_SCANNED_BODY:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunk = message.get("body", b"")
        chunks.append(chunk)
        size += len(chunk)
        if not message.get("more_body", False):
            break
    ctx.extras["body_consumed"] = True
    return b"".join(chunks)[:MAX_SCANNED_BODY]


Revoker = Callable[[bytes, str, Mapping[str, Any]], Awaitable[RevokedKey | None]]


class PgRevoker:
    """The revocation function on the API's pool, as the API's own actor."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self.pool = pool

    async def __call__(self, secret_hash: bytes, reason: str, details: Mapping[str, Any]) -> RevokedKey | None:
        async with self.pool.connection() as conn:
            return await revoke_key(conn, reason=reason, actor=LEAK_ACTOR, secret_hash=secret_hash, details=details)


_HTTPS_ONLY = "This service answers HTTPS only."
_URL = "A credential was found in the URL; send an API key only in the Authorization header."
_REVOKED = " The key was live and has been revoked; create a new one."


class LeakGuard:
    """Step 2's detection and step 3's revocation. Without a revoker (an application built without a database) a leak
    is still refused, and no revocation is claimed."""

    def __init__(self, revoker: Revoker | None = None) -> None:
        self.revoker = revoker

    async def detect_plain_http(self, ctx: AdmissionContext) -> None:
        if not plain_http(ctx):
            return
        leak = Leak("http")
        for value in ctx.headers.values():
            leak.add("header", value)
        query = ctx.raw_query.decode("latin-1")
        leak.add("query", query)
        leak.add("query", unquote(query))
        for name, value in _query_pairs(ctx.raw_query):
            leak.add("query", name)
            leak.add("query", value)
        leak.add("body", (await _bounded_body(ctx)).decode("latin-1"))
        ctx.extras[LEAK] = leak
        raise invalid_request(_HTTPS_ONLY, status=403)

    async def detect(self, ctx: AdmissionContext) -> None:
        """Step 2, first: plain HTTP, then a credential in the URL. Records the leak and raises the held refusal."""
        await self.detect_plain_http(ctx)
        leak = url_leak(ctx)
        if leak is not None:
            ctx.extras[LEAK] = leak
            raise invalid_request(_URL)

    async def revoke(self, ctx: AdmissionContext) -> None:
        """Step 3, after the per-IP layer: revoke each live key found, then answer the leak's refusal."""
        leak = ctx.extras.get(LEAK)
        if not isinstance(leak, Leak):
            return
        revoked = await self._revoke_all(leak)
        if leak.kind == "http":
            raise invalid_request(_HTTPS_ONLY + (_REVOKED if revoked else ""), status=403)
        raise invalid_request(_URL + (_REVOKED if revoked else ""))

    async def _revoke_all(self, leak: Leak) -> bool:
        if self.revoker is None or not leak.found:
            return False
        reason = "leak_http" if leak.kind == "http" else "leak_url"
        if leak.skipped:
            log.warning("leak-keys-skipped: %d beyond the first %d", leak.skipped, MAX_LEAKED_KEYS)
        revoked = False
        for secret_hash, position in leak.found.items():
            try:
                done = await self.revoker(secret_hash, reason, {"source": leak.kind, "position": position})
            except (psycopg.Error, SafetyRecordError) as exc:  # the refusal still goes out, claiming none (§8.4)
                log.error("leak-revocation-failed", extra={"error_class": type(exc).__name__})
                if isinstance(exc, SafetyRecordError):  # §8.4 "Upload failure": rolled back; the function alerted
                    log.error("leak-revocation-rolled-back: the leaked key is still live")
                continue
            if done is not None:
                revoked = True
                log.warning("leak revoked: %s (%s)", done.display_prefix, reason)
        return revoked
