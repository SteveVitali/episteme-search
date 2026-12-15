"""Reading a server-sent event stream as a client would (M3.6).

``parsed`` reads a finished stream's text strictly: only whole frames of ``id``, ``event`` and ``data``, and keep-alive
comments. ``post_stream`` sends one request to an application as an ASGI server does and keeps what it sent with its
times, so a test sees when each event left and can leave, or stop reading, in the middle: the test client returns a
response only once it is complete."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["KEEP_ALIVE", "Streamed", "parsed", "post_stream"]

KEEP_ALIVE = ": keep-alive\n\n"
_GIVE_UP_S = 30.0
_FRAME = re.compile(r"id: ([1-9][0-9]*)\nevent: ([a-z]+)\ndata: ([^\r\n]*)\n\n")


def parsed(text: str) -> tuple[list[dict[str, Any]], int]:
    """The events in order, as ``{id, event, data}``, and the number of keep-alives."""
    events, at, alive = [], 0, 0
    while at < len(text):
        if text.startswith(KEEP_ALIVE, at):
            at, alive = at + len(KEEP_ALIVE), alive + 1
            continue
        frame = _FRAME.match(text, at)
        assert frame is not None, f"not a frame: {text[at : at + 80]!r}"
        assert len(frame[3].splitlines()) == 1, "data a client may split"
        events.append({"id": int(frame[1]), "event": frame[2], "data": json.loads(frame[3])})
        at = frame.end()
    return events, alive


@dataclass
class Streamed:
    """What the application sent. ``sent`` is each body chunk with the seconds since the request."""

    status: int = 0
    headers: dict[str, str] = field(default_factory=dict)
    sent: list[tuple[float, str]] = field(default_factory=list)
    complete: bool = False  # the last chunk was sent
    returned_at: float = 0.0  # when the application was done with the request
    started: float = field(default_factory=time.monotonic)

    @property
    def text(self) -> str:
        return "".join(chunk for _, chunk in self.sent)

    @property
    def events(self) -> list[dict[str, Any]]:
        return parsed(self.text)[0]

    @property
    def names(self) -> list[str]:
        return [e["event"] for e in self.events]

    def all(self, name: str) -> list[dict[str, Any]]:
        return [e["data"] for e in self.events if e["event"] == name]

    def one(self, name: str) -> dict[str, Any]:
        [data] = self.all(name)
        return data

    def at(self, name: str) -> float:
        """When the first event ``name`` was sent."""
        return next(t for t, chunk in self.sent if f"\nevent: {name}\n" in chunk)


async def post_stream(
    app: Any, key: str, path: str, body: Mapping[str, Any], *, headers: Mapping[str, str] | None = None,
    leave_when: Callable[[Streamed], bool] | None = None, leave: asyncio.Event | None = None,
    stop_reading_at: int | None = None, before_send: Callable[[Streamed], None] | None = None,
) -> Streamed:  # fmt: skip
    """POST ``body`` with ``Accept: text/event-stream``. ``before_send`` runs before each send, the headers' included.
    The client leaves once ``leave_when`` holds after a send, or when ``leave`` is set; from chunk ``stop_reading_at``
    on it reads nothing, so a send never returns. The application has ``_GIVE_UP_S`` to be done."""
    seen, gone, raw = Streamed(), leave or asyncio.Event(), json.dumps(body).encode()
    asked = False

    async def receive() -> dict[str, Any]:
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: Mapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            seen.status = message["status"]
            seen.headers = {k.decode(): v.decode() for k, v in message["headers"]}
            if before_send is not None:
                before_send(seen)
            return
        if stop_reading_at is not None and len(seen.sent) >= stop_reading_at:
            await asyncio.Event().wait()
        if gone.is_set():  # as uvicorn: what is sent to a client that left goes nowhere
            return
        if before_send is not None:
            before_send(seen)
        seen.sent.append((time.monotonic() - seen.started, message["body"].decode()))
        seen.complete = not message.get("more_body", False)
        if leave_when is not None and leave_when(seen):
            gone.set()

    sent_headers = {"accept": "text/event-stream", "authorization": f"Bearer {key}", "content-type": "application/json",
                    "content-length": str(len(raw)),
                    **{name.lower(): value for name, value in (headers or {}).items()}}  # fmt: skip
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "headers": [(k.encode(), v.encode()) for k, v in sent_headers.items()],
        "client": ("testclient", 50000), "server": ("testserver", 80),
    }  # fmt: skip
    async with asyncio.timeout(_GIVE_UP_S):
        await app(scope, receive, send)
    seen.returned_at = time.monotonic() - seen.started
    return seen
