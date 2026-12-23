"""GitHub secret scanning's partner endpoint (spec Part 08 §8.4 "Secret-scanning verification"; REQ-C6-13; M4b.4).

``POST /internal/github/secret-scanning`` is mounted outside ``/v1`` and the OpenAPI document. ``policy_config``'s
``secret_scanning_enabled`` is read on every request, before the body: while it is not ``true`` the answer is the same
404 problem as a path that does not exist. The flag stays ``false`` until HUMAN-H17's enrolment.

1. The body is at most ``MAX_BODY`` (the proxy's 64 KiB, Part 09 §9.5); a longer one is refused (413).
2. ``Github-Public-Key-Identifier`` and ``Github-Public-Key-Signature`` are read; a missing one is 401. The public keys
   come from GitHub's ``/meta/public_keys/secret_scanning`` through M4b.1's host-pinned client (I-16), cached
   ``CACHE_S`` (24 h). An unknown identifier refetches once, at most once a ``REFETCH_MIN_S`` (an unsigned request
   cannot make every request a fetch); still unknown after it is 401.
3. ECDSA P-256 with SHA-256 over the raw body (the signature is base64 of its DER form). Invalid: 401, no key touched.
   The key list cannot be fetched: 503, so GitHub retries.
4. Each array item's ``token`` is matched by the regex and checksum (``well_formed``) and by ``secret_sha256``; a live
   key is revoked with reason ``leak_github``, ``audit_log`` recording ``url`` and ``source`` (``revoke_key``), and the
   console shows the leak banner (``es.console.banners``). The rest are ignored, a revoked key included, so a repeated
   delivery is a no-op. The answer is 200 with ``[]``. A database or safety-record failure answers 503 and rolls the
   revocation back, so GitHub retries (§8.4 "Upload failure").

Every 401 is logged as ``secret-scanning-signature-failure`` and counted (``SIGNATURE_FAILURES``): §8.12's alert at
more than 10 an hour is M4c.3b's wiring.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Final

import psycopg
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from es.clock import Clock
from es.obs.metrics import METRICS
from es.obs.ops_alert import WindowCount
from es.shell.keys import secret_sha256, well_formed
from es.shell.revoke import revoke_key
from es.shell.safety import SafetyRecordError
from es.vendors.factory import RealClientRefusedError
from es.vendors.github import GitHubError

__all__ = [
    "ACTOR",
    "CACHE_S",
    "MAX_BODY",
    "PATH",
    "SIGNATURE_FAILURES",
    "KeysUnavailableError",
    "PublicKeys",
    "secret_scanning_route",
]

log = logging.getLogger("es.shell.secret_scanning")

PATH: Final = "/internal/github/secret-scanning"
FLAG: Final = "secret_scanning_enabled"
ACTOR: Final = "system:github-secret-scanning"
MAX_BODY: Final = 64 * 1024  # Part 09 §9.5: the proxy's limit
CACHE_S: Final = 24 * 3600.0
REFETCH_MIN_S: Final = 60.0
ID_HEADER: Final = "github-public-key-identifier"
SIGNATURE_HEADER: Final = "github-public-key-signature"
SIGNATURE_FAILURES: Final = "secret_scanning_signature_failures_total"
METRICS.declare(SIGNATURE_FAILURES, "Secret-scanning deliveries refused 401 (Part 08 §8.4, §8.12)")
SIGNATURE_FAILURES_ALERT: Final = 10  # §8.12 (assumed): more than 10 in an hour, counted per process (ADR-075)
_FAILURES_HOUR = WindowCount(timedelta(hours=1))


class KeysUnavailableError(RuntimeError):
    """GitHub's key list could not be fetched (503)."""


class PublicKeys:
    """The cached key list: ``key_identifier`` → P-256 public key. Every fetch attempt, failed or not, starts the
    ``REFETCH_MIN_S`` throttle, so no request pattern makes more than one fetch a minute; a failed refresh of a stale
    list keeps the stale keys (GitHub's keys rotate rarely) and answers 503 only when no key is known."""

    def __init__(self, fetch: Callable[[], Awaitable[dict[str, str]]], clock: Clock) -> None:
        self._fetch, self._clock = fetch, clock
        self._keys: dict[str, ec.EllipticCurvePublicKey] = {}
        self._fetched_at: datetime | None = None
        self._attempted_at: datetime | None = None
        self._lock = asyncio.Lock()

    async def _refresh(self) -> None:
        self._attempted_at = self._clock.now()
        try:
            raw = await self._fetch()
        except (GitHubError, RealClientRefusedError, ValueError) as exc:  # no client in test/drill or no OAuth file
            raise KeysUnavailableError(f"{type(exc).__name__}: {exc}") from None
        keys = {}
        for identifier, pem in raw.items():
            try:
                key = serialization.load_pem_public_key(pem.encode("ascii"))
            except ValueError, UnicodeEncodeError:
                continue
            if isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1):
                keys[identifier] = key
        if not keys:
            raise KeysUnavailableError("no P-256 key in GitHub's list")
        self._keys, self._fetched_at = keys, self._clock.now()

    def _ago(self, at: datetime | None, seconds: float) -> bool:
        return at is None or self._clock.now() - at >= timedelta(seconds=seconds)

    async def get(self, identifier: str) -> ec.EllipticCurvePublicKey | None:
        """The key, fetching when the list is empty or 24 h old, and refetching when ``identifier`` is unknown, at most
        once a ``REFETCH_MIN_S``. ``KeysUnavailableError`` when the key cannot be known because a fetch failed."""
        async with self._lock:
            stale = self._ago(self._fetched_at, CACHE_S)
            if (stale or identifier not in self._keys) and self._ago(self._attempted_at, REFETCH_MIN_S):
                try:
                    await self._refresh()
                except KeysUnavailableError:
                    if identifier not in self._keys:
                        raise
                    log.error("secret-scanning: key list refresh failed; the cached keys stand")
            elif not self._keys:
                raise KeysUnavailableError("the last key fetch failed under a minute ago")
            return self._keys.get(identifier)


def _verified(key: ec.EllipticCurvePublicKey, body: bytes, signature: str) -> bool:
    try:
        key.verify(base64.b64decode(signature, validate=True), body, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature, binascii.Error, ValueError:
        return False
    return True


def _json(status: int, value: Any) -> Response:
    return Response(json.dumps(value), status, media_type="application/json")


def _refused(reason: str) -> Response:
    METRICS.add(SIGNATURE_FAILURES)
    log.warning("secret-scanning-signature-failure: %s", reason)
    if (count := _FAILURES_HOUR.add()) > SIGNATURE_FAILURES_ALERT:
        log.error("ALERT secret-scanning-signature-failures: %d in an hour", count, extra={"alert": {"count": count}})
    return _json(401, {"message": "signature verification failed"})


async def _enabled(connect: Any) -> bool:
    async with connect() as conn:
        row = await (await conn.execute("SELECT value FROM policy_config WHERE key = %s", [FLAG])).fetchone()
    return row is not None and row[0] is True


async def _body(request: Request) -> bytes | None:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    return body


async def _revoke_all(console: Any, items: list[Any]) -> int:
    revoked = 0
    for item in items:
        token = item.get("token") if isinstance(item, dict) else None
        if not isinstance(token, str) or not well_formed(token):
            continue
        details = {"url": str(item.get("url", ""))[:2048], "source": str(item.get("source", ""))[:64]}
        async with console.connection() as conn:
            done = await revoke_key(conn, reason="leak_github", actor=ACTOR, secret_hash=secret_sha256(token),
                                    details=details, safety=console.safety)  # fmt: skip
        if done is not None:
            revoked += 1
            log.warning("key %s revoked: leak_github", done.display_prefix)
    return revoked


async def secret_scanning(request: Request) -> Response:  # noqa: PLR0911 -- one return per step of §8.4
    console = getattr(request.app.state.es, "console", None)
    try:
        if console is None or not await _enabled(console.connection):
            raise HTTPException(404)
    except psycopg.Error:
        return _json(503, {"message": "unavailable"})
    if request.method != "POST":
        raise HTTPException(405, headers={"Allow": "POST"})
    body = await _body(request)
    if body is None:
        return _json(413, {"message": "body over 64 KiB"})
    identifier, signature = request.headers.get(ID_HEADER), request.headers.get(SIGNATURE_HEADER)
    if not identifier or not signature:
        return _refused("missing header")
    keys: PublicKeys | None = getattr(request.app.state, "es_scanning_keys", None)
    if keys is None:
        keys = request.app.state.es_scanning_keys = PublicKeys(
            lambda: console.github_client().secret_scanning_keys(), console.clock
        )
    try:
        key = await keys.get(identifier)
    except KeysUnavailableError as exc:
        log.error("secret-scanning: key list unavailable (%s)", exc)
        return _json(503, {"message": "key list unavailable"})
    if key is None:
        return _refused("unknown key identifier")
    if not _verified(key, body, signature):
        return _refused("invalid signature")
    try:
        items = json.loads(body)
    except ValueError:
        items = None
    if not isinstance(items, list):
        return _json(400, {"message": "the body is a JSON array"})
    try:
        await _revoke_all(console, items)
    except (psycopg.Error, SafetyRecordError) as exc:
        log.error("leak-revocation-failed: secret scanning (%s)", type(exc).__name__)
        return _json(503, {"message": "unavailable"})
    return _json(200, [])


def secret_scanning_route() -> Route:
    """Every method is routed, so that with the flag off any request answers the unrouted 404 (a 405 naming ``POST``
    would show the path exists); with it on, a method other than ``POST`` is 405."""
    return Route(PATH, secret_scanning, methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
