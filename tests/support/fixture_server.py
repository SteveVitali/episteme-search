"""The loopback fixture server of spec §11.4.1's pipeline layer (M0.5 owns it): every pipeline test reads "the archive"
from it, never from the network (I-5).

It serves byte resources by path with ``HEAD``, ``Range`` (``bytes=a-`` and ``bytes=a-b``), ``If-Range``, ``ETag``,
``Last-Modified`` and conditional ``GET`` (``If-None-Match``, ``If-Modified-Since`` → 304). Faults are queued per path
and consumed one per request: a status (503, 429, 500, ...), a delay longer than the client's read timeout, or a kill
point that sends the headers and the first ``n`` body bytes and then drops the connection. Every request is logged
with the time of an optional injected clock (the test clock), so tests check the rate on that clock.

Bound to 127.0.0.1 on an ephemeral port; ``with FixtureServer() as server`` starts and stops it.
"""

from __future__ import annotations

import hashlib
import socket
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self

__all__ = ["Fault", "FixtureServer", "Request", "Resource"]


@dataclass
class Resource:
    body: bytes
    etag: str
    last_modified: str | None = None
    content_type: str = "application/octet-stream"


@dataclass(frozen=True)
class Fault:
    """One injected answer: ``status`` (with an empty body), ``delay_s`` before answering, ``kill_after`` body bytes,
    ``close_delimited`` (no ``Content-Length``: the body ends when the connection closes) or ``omit`` (response headers
    left out, such as ``ETag``). ``Fault.none()`` lets one request through, so a later request can be the faulty one."""

    status: int | None = None
    delay_s: float = 0.0
    kill_after: int | None = None
    close_delimited: bool = False
    omit: tuple[str, ...] = ()

    @classmethod
    def none(cls) -> Fault:
        return cls()


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    headers: dict[str, str]
    at: datetime | None
    status: int


@dataclass
class _State:
    resources: dict[str, Resource] = field(default_factory=dict)
    faults: dict[str, deque[Fault]] = field(default_factory=lambda: defaultdict(deque))
    log: list[Request] = field(default_factory=list)
    clock: Callable[[], datetime] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


def _parse_range(header: str, size: int) -> tuple[int, int] | None:
    """``bytes=a-`` or ``bytes=a-b`` → (first, last), clamped; None when unsatisfiable or not one simple range."""
    unit, _, spec = header.partition("=")
    if unit.strip() != "bytes" or "," in spec:
        return None
    first_s, _, last_s = spec.strip().partition("-")
    if not first_s.isdigit():
        return None
    first = int(first_s)
    last = int(last_s) if last_s.isdigit() else size - 1
    if first >= size or last < first:
        return None
    return first, min(last, size - 1)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _Server

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_HEAD(self) -> None:
        self._serve(head=True)

    def do_GET(self) -> None:
        self._serve(head=False)

    def _record(self, status: int) -> None:
        state = self.server.state
        with state.lock:
            at = state.clock() if state.clock else None
            state.log.append(Request(self.command, self.path.lstrip("/"), dict(self.headers.items()), at, status))

    def _send(self, status: int, headers: dict[str, str], body: bytes, fault: Fault | None = None) -> None:
        fault = fault or Fault.none()
        self.send_response(status)
        for name, value in headers.items():
            if name not in fault.omit:
                self.send_header(name, value)
        if fault.close_delimited:
            self.send_header("Connection", "close")
            self.close_connection = True
        else:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if (kill_after := fault.kill_after) is not None:
            self.wfile.write(body[:kill_after])
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_RDWR)
            self.close_connection = True
            return
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve(self, *, head: bool) -> None:
        state = self.server.state
        path = self.path.lstrip("/")
        with state.lock:
            queue = state.faults.get(path)
            fault = queue.popleft() if queue else Fault.none()
            resource = state.resources.get(path)
        if fault.delay_s:
            time.sleep(fault.delay_s)
        if fault.status is not None:
            self._record(fault.status)
            self._send(fault.status, {}, b"")
            return
        if resource is None:
            self._record(404)
            self._send(404, {}, b"")
            return
        base = {"ETag": resource.etag, "Accept-Ranges": "bytes", "Content-Type": resource.content_type}
        if resource.last_modified:
            base["Last-Modified"] = resource.last_modified
        body = resource.body
        if not head:
            if self.headers.get("If-None-Match") == resource.etag or (
                resource.last_modified and self.headers.get("If-Modified-Since") == resource.last_modified
            ):
                self._record(304)
                self._send(304, base, b"")
                return
            range_header = self.headers.get("Range")
            if_range = self.headers.get("If-Range")
            if range_header and (if_range is None or if_range == resource.etag):
                span = _parse_range(range_header, len(body))
                if span is None:
                    self._record(416)
                    self._send(416, {**base, "Content-Range": f"bytes */{len(body)}"}, b"")
                    return
                first, last = span
                self._record(206)
                headers = {**base, "Content-Range": f"bytes {first}-{last}/{len(body)}"}
                self._send(206, headers, body[first : last + 1], fault)
                return
        self._record(200)
        if head:
            self.send_response(200)
            for name, value in base.items():
                if name not in fault.omit:
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return
        self._send(200, base, body, fault)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, state: _State) -> None:
        self.state = state
        super().__init__(("127.0.0.1", 0), _Handler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass  # a client that hung up on a delayed or killed answer is part of the test


class FixtureServer:
    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._state = _State(clock=clock)
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> Self:
        self._server = _Server(self._state)
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, name="fixture-server", daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        assert self._server is not None and self._thread is not None
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host!s}:{port}"

    def put(self, path: str, body: bytes, *, etag: str | None = None, last_modified: str | None = None) -> Resource:
        resource = Resource(body, etag or f'"{hashlib.sha256(body).hexdigest()[:16]}"', last_modified)
        with self._state.lock:
            self._state.resources[path] = resource
        return resource

    def resource(self, path: str) -> Resource:
        with self._state.lock:
            return self._state.resources[path]

    def inject(self, path: str, *faults: Fault) -> None:
        with self._state.lock:
            self._state.faults[path].extend(faults)

    def requests(self, path: str | None = None, method: str | None = None) -> list[Request]:
        with self._state.lock:
            return [
                r
                for r in self._state.log
                if (path is None or r.path == path) and (method is None or r.method == method)
            ]
