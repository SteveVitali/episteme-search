"""A streamed answer as server-sent events (spec Part 01 §1.8, §1.11.3; Part 08 §8.6; Part 09 §9.5; REQ-B1-27,
REQ-C4-09, REQ-D1-13; ADR-052).

A handler that streams returns an ``EventStream``: the rest of its request as ``run``, which emits events and returns
what the JSON answer would have been. ``EventStreamResponse`` sends it. It knows nothing of Ask.

**Order.** The events ``run`` emits, then exactly one ``done``, whose data is the JSON response body, or one ``error``,
whose data is the problem document; then the stream closes. Ids rise by one from 1. Each event's data passes its checks
before it is queued.

**The turn never waits for the client.** It writes to a queue, and a second task sends. A slow client delays its own
events and nothing else, and one that never reads is let go at ``closes_at``. A third task listens for the client's
departure, which cancels the turn at once.

**Silence.** ``: keep-alive`` goes out whenever ``keep_alive_s`` passes without an event.

**The close** runs once and to its end, however the stream ended: the turn is stopped, what it held is freed, the
idempotency claim is released unless the answer was stored, and the request settles.

| Ended by | Claim | Settles as |
|---|---|---|
| ``done`` | stored, before ``done`` is sent: a client that loses it can ask again | 200 |
| ``error`` | released | the problem's status: refunded |
| the client, or its deadline with the answer still unsent | released | 200: it counts |
| the server, with no outcome | released | 503: refunded |

``done`` waits at most ``STORE_WAIT_S`` for the store, which then ends by itself: a slow database costs a replay, not
the answer.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol

from pydantic import BaseModel
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from es.api.problems import ProblemError
from es.shell.closing import Closing

if TYPE_CHECKING:
    from es.shell.idempotency import StreamRecord

__all__ = ["DONE", "ERROR", "EVENT_STREAM", "SSE_HEADERS", "Emit", "EventStream", "EventStreamResponse"]

log = logging.getLogger("es.api")

EVENT_STREAM: Final = "text/event-stream"
# §1.11.3; the application adds ``Cache-Control``. The type is set as a header, or Starlette would add a charset to it.
SSE_HEADERS: Final = {"Content-Type": EVENT_STREAM, "X-Accel-Buffering": "no"}
DONE: Final = "done"
ERROR: Final = "error"
STORE_WAIT_S: Final = 0.5  # what ``done`` waits for the answer to be stored; a slow store goes on by itself
_KEEP_ALIVE: Final = b": keep-alive\n\n"
# Line ends to ``str.splitlines``, with which some clients split a stream; JSON leaves them unescaped.
_LINE_ENDS: Final = {code: f"\\u{code:04x}" for code in (0x85, 0x2028, 0x2029)}


class Emit(Protocol):
    """Queue one event; never waits."""

    def __call__(self, event: str, payload: BaseModel) -> None: ...


@dataclass(frozen=True)
class EventStream:
    """What a handler returns to stream. ``close`` frees what the request holds if ``run`` did not get to; calling it
    again does nothing. ``closes_at`` is the last moment of the stream (``time.monotonic``)."""

    run: Callable[[Emit], Awaitable[BaseModel]]
    close: Callable[[], Awaitable[None]]
    closes_at: float
    keep_alive_s: float
    closing: Closing


@dataclass(frozen=True)
class StreamHooks:
    """What the application does for a stream: check and serialise an event's data (``DONE`` is the response body),
    turn a failure into its problem and document, settle the request."""

    render: Callable[[str, BaseModel], bytes]
    problem: Callable[[Exception], tuple[ProblemError, bytes]]
    settle: Callable[[int], Awaitable[None]]


class EventStreamResponse(Response):
    def __init__(
        self, stream: EventStream, hooks: StreamHooks, record: StreamRecord | None, headers: Mapping[str, str]
    ) -> None:
        self.status_code = 200
        self.background = None
        self.init_headers({**headers, **SSE_HEADERS})
        self._stream = stream
        self._hooks = hooks
        self._record = record
        self._queue: asyncio.Queue[tuple[str, bool]] = asyncio.Queue()  # (a frame, whether it is the last)
        self._frames = 0
        self._answered = False
        self._failure: ProblemError | None = None
        self._sent_last = False
        self._client_left = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        tasks: list[asyncio.Task[None]] = []
        try:
            async with asyncio.timeout(max(0.0, self._stream.closes_at - time.monotonic())):
                await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
                tasks += [asyncio.create_task(work) for work in (self._turn(), self._write(send), _departure(receive))]
                await asyncio.wait(tasks[1:], return_when=asyncio.FIRST_COMPLETED)
                self._client_left = not self._sent_last
        except TimeoutError:
            log.warning("a stream reached its deadline")
        finally:
            await self._stream.closing.run(self._close(tasks))

    async def _turn(self) -> None:
        try:
            body = self._hooks.render(DONE, await self._stream.run(self._emit))
        except Exception as exc:
            self._failure, document = self._hooks.problem(exc)
            self._put(ERROR, document, last=True)
        else:
            self._answered = True
            self._put(DONE, body, last=True)

    def _emit(self, event: str, payload: BaseModel) -> None:
        self._put(event, self._hooks.render(event, payload))

    def _put(self, event: str, data: bytes, *, last: bool = False) -> None:
        self._frames += 1
        text = data.decode().translate(_LINE_ENDS)
        self._queue.put_nowait((f"id: {self._frames}\nevent: {event}\ndata: {text}\n\n", last))

    async def _write(self, send: Send) -> None:
        last = False
        while not last:
            try:
                async with asyncio.timeout(self._stream.keep_alive_s):
                    frame, last = await self._queue.get()
            except TimeoutError:
                await send({"type": "http.response.body", "body": _KEEP_ALIVE, "more_body": True})
                continue
            if self._record is not None:
                self._record.add(frame)
                if last and self._answered:
                    await self._stream.closing.within(STORE_WAIT_S, self._record.done())
            await send({"type": "http.response.body", "body": frame.encode(), "more_body": not last})
        self._sent_last = True

    def _status(self) -> int:
        if self._failure is not None:
            return self._failure.status
        return 200 if self._answered or self._client_left else 503

    async def _close(self, tasks: list[asyncio.Task[None]]) -> None:
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, Exception):  # the server's own: sending to a client that left, or a fault here
                log.warning("a stream's task failed: %s", type(result).__name__)
        await self._stream.close()
        if self._record is not None:
            await self._record.release()  # does nothing once the answer was stored
        status = self._status()
        await self._hooks.settle(status)
        ending = self._failure.spec.slug if self._failure else "done" if self._sent_last else "cut"
        log.info("stream closed: %s after %d events, settled as %d", ending, self._frames, status)


async def _departure(receive: Receive) -> None:
    while (await receive())["type"] != "http.disconnect":
        pass
