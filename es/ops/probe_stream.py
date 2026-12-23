"""``GET /internal/probe/stream``: the probe's token-guarded stream (Part 09 §9.9 "Probe stream", check 6; REQ-D1-16).

With ``Authorization: Bearer <probe_key>`` (``es-app-keys.probe_key``, read through the one secret-file reader) it sends
``text/event-stream`` for ``DURATION_S`` (100 s): an opening comment at once, ``: keep-alive`` every ``KEEP_ALIVE_S``
(10 s, assumed), then one ``done`` event, so the probe can tell a stream that ran its course from one that was cut.
Every other request there (another method, no token, a wrong one, or an api started without the key) gets exactly
the 404 of an unknown path, so the route does not show that it exists.

Like ``/healthz`` it sits outside ``/v1`` and the OpenAPI document (M1.1a's convention: an application route that no
registry entry names), so no quota, usage ledger or ``ask_deadline_s`` applies; the proxy's ``write`` (130 s) and
``write_idle`` (20 s) bound it from outside (§9.5).
"""

from __future__ import annotations

import asyncio
import hmac
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Final

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route

__all__ = ["DONE", "DURATION_S", "KEEP_ALIVE_S", "OPENING", "PROBE_KEY_FILE", "PROBE_PATH", "probe_route"]

PROBE_PATH: Final = "/internal/probe/stream"
PROBE_KEY_FILE: Final = "es-app-keys.probe_key"
DURATION_S: Final = 100
KEEP_ALIVE_S: Final = 10
OPENING: Final = b": probe\n\n"
KEEP_ALIVE: Final = b": keep-alive\n\n"
DONE: Final = b'event: done\ndata: {"duration_s":100}\n\n'
HEADERS: Final = {"Content-Type": "text/event-stream", "Cache-Control": "no-store, no-transform",
                  "X-Accel-Buffering": "no"}  # fmt: skip
_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


def _authorized(request: Request, key: bytes | None) -> bool:
    if key is None or request.method != "GET":
        return False
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(token.strip().encode("utf-8"), key)


def probe_route(key: bytes | None, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> Route:
    """The route. Every method is routed, so any refusal is the unrouted 404 (a 405 would show the path exists)."""

    async def frames() -> AsyncIterator[bytes]:
        yield OPENING
        for _ in range(DURATION_S // KEEP_ALIVE_S):
            await sleep(KEEP_ALIVE_S)
            yield KEEP_ALIVE
        yield DONE

    async def probe_stream(request: Request) -> Response:
        if not _authorized(request, key):
            raise HTTPException(404)
        return StreamingResponse(frames(), 200, HEADERS)

    return Route(PROBE_PATH, probe_stream, methods=_METHODS)
