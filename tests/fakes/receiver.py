"""The webhook fakes of spec §11.4.5 ("Receiver, resolver"; M4a.3 owns them, M4a.4 adds answers; ADR-063): a scripted
resolver, a rebinding resolver, trustme certificates and a loopback TLS receiver. Each records its inputs (ADR-009).

- ``FakeResolver`` answers names from a table (``default`` for any other name, else a lookup failure).
- ``RebindingResolver`` answers a name with each of its lists in turn, the last one for good: a name that is public
  when it is checked and points elsewhere when it is used.
- ``Receiver`` is an HTTPS server on 127.0.0.1 with a certificate for ``names`` from a trustme CA. It answers each
  ``POST`` with the next scripted ``Answer`` (200 when none is left) and counts TCP connections and the SNI names
  presented. ``trust()`` is the client context that trusts its CA (``LoopbackSeam``'s ``trust``).
"""

from __future__ import annotations

import socket
import ssl
import threading
import time
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from typing import Any, Self

import trustme

from es.monitors.ssrf import Address
from tests.fakes.recording import Recording

__all__ = ["METADATA_REDIRECT", "Answer", "FakeResolver", "RebindingResolver", "Receiver"]

METADATA_REDIRECT = "http://169.254.169.254/latest/meta-data/"


class FakeResolver(Recording):
    def __init__(self, table: Mapping[str, Sequence[str]] | None = None, default: Sequence[str] | None = None) -> None:
        super().__init__()
        self.table = dict(table or {})
        self.default = default

    def answer(self, host: str) -> Sequence[str]:
        found = self.table.get(host, self.default)
        if found is None:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return found

    async def resolve(self, host: str, port: int) -> Sequence[Address]:
        self.record("resolve", host=host, port=port)
        return [ip_address(a) for a in self.answer(host)]


class RebindingResolver(FakeResolver):
    def __init__(self, host: str, *answers: Sequence[str]) -> None:
        super().__init__()
        self.host, self.answers = host, deque(answers)

    def answer(self, host: str) -> Sequence[str]:
        if host != self.host:
            return super().answer(host)
        return self.answers.popleft() if len(self.answers) > 1 else self.answers[0]


@dataclass(frozen=True)
class Answer:
    """One scripted answer: ``status``, ``headers``, ``body``; ``endless`` sends a chunked body until the client goes;
    ``hold_s`` waits before answering."""

    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""
    endless: bool = False
    hold_s: float = 0.0


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _Server

    def do_POST(self) -> None:
        receiver = self.server.receiver
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        receiver.record("deliver", path=self.path, headers=list(self.headers.items()), body=body)
        answer = receiver.next_answer()
        time.sleep(answer.hold_s)
        self.send_response(answer.status)
        for name, value in answer.headers.items():
            self.send_header(name, value)
        if answer.endless:
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            chunk = b"x" * 16384
            while True:  # until the client closes the connection
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
        self.send_header("Content-Length", str(len(answer.body)))
        self.end_headers()
        self.wfile.write(answer.body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False  # teardown never waits on a handler (an endless answer ends when its client goes)

    def __init__(self, receiver: Receiver) -> None:
        self.receiver = receiver
        super().__init__(("127.0.0.1", 0), _Handler)

    def get_request(self) -> tuple[socket.socket, Any]:
        sock, address = self.socket.accept()
        with self.receiver.lock:
            self.receiver.connections += 1
        return sock, address

    def finish_request(self, request: Any, client_address: Any) -> None:
        request.settimeout(5)  # a client that stops reading or writing ends its handler, never the run
        try:
            tls = self.receiver.server_context.wrap_socket(request, server_side=True)
        except OSError:  # the client refused the certificate, or left
            return
        try:
            _Handler(tls, client_address, self)
        except OSError:  # the client closed the connection: after a capped read, or between requests
            pass
        finally:
            tls.close()


class Receiver(Recording):
    def __init__(self, names: Iterable[str] = ("hooks.test",), ca: trustme.CA | None = None) -> None:
        super().__init__()
        self.ca = ca or trustme.CA()
        self.server_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.ca.issue_cert(*names).configure_cert(self.server_context)
        self.server_context.sni_callback = self._sni
        self.answers: deque[Answer] = deque()
        self.connections = 0
        self.sni: list[str | None] = []
        self.lock = threading.Lock()
        self._server = _Server(self)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _sni(self, _socket: Any, name: str | None, _context: Any) -> None:
        with self.lock:
            self.sni.append(name)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def trust(self) -> ssl.SSLContext:
        context = ssl.create_default_context()
        self.ca.configure_trust(context)
        return context

    def script(self, *answers: Answer) -> None:
        self.answers.extend(answers)

    def next_answer(self) -> Answer:
        with self.lock:
            return self.answers.popleft() if self.answers else Answer()

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(5)
