"""The stub `api` of the weekly `tls internal` Compose test (tests/images/test_edge_compose.py; spec §9.5, REQ-F1-15).

Standard library only: it runs as `python -u /stub.py` in the Python base image the app image is built on, on the
`edge` network under the name `api`, port 8000, where `ops/Caddyfile` proxies. Every route answers whatever path
prefix it is under (`/account/ct` as `/ct`), so one route serves a public path and a cookie path alike.

- ``/healthz``: 200, the proxy's active health check.
- ``/echo``: the request's headers, method, body length and TCP peer as JSON.
- ``/ct?type=<content type>&n=<bytes>``: a compressible body of that type.
- ``/stream?id=<id>&interval=<s>&count=<n>``: ``text/event-stream``, one event every ``interval`` seconds (each
  carrying the upstream's send time), ``count`` of them. It stands in for an Ask stream and its model call (the
  FakeClaude call of tests/db/test_ask_stream.py): a write that fails marks ``id`` ``cancelled``, the end ``done``.
- ``/state?id=<id>``: that stream's state.
- ``/big?mb=<n>``: ``n`` MiB of octets, for the slow reader.
- ``/close``: closes the connection without a response, so the proxy answers 502 (the forced-502 log scan).
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

STATES: dict[str, str] = {}
LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # the proxy keeps its upstream connections alive

    def log_message(self, format: str, *args: object) -> None:
        pass  # the scan reads the proxy's lines; the stub's own would only add noise

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":  # a body after a HEAD would corrupt the proxy's kept-alive connection
            self.wfile.write(body)

    def _route(self) -> None:
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        route = "/" + url.path.rstrip("/").rsplit("/", 1)[-1]
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if route == "/healthz":
            self._send(200, b'{"status":"ok"}', "application/json")
        elif route == "/echo":
            echo = {"method": self.command, "peer": self.client_address[0], "body": len(body),
                    "headers": [[k, v] for k, v in self.headers.items()]}  # fmt: skip
            self._send(200, json.dumps(echo).encode(), "application/json")
        elif route == "/ct":
            text = ('{"filler": "' + "episteme " * int(query.get("n", "4096")) + '"}').encode()
            self._send(200, text, query.get("type", "application/json"))
        elif route == "/stream":
            self._stream(query.get("id", "-"), float(query.get("interval", "1")), int(query.get("count", "5")))
        elif route == "/state":
            with LOCK:
                state = STATES.get(query.get("id", "-"), "unknown")
            self._send(200, json.dumps({"state": state}).encode(), "application/json")
        elif route == "/big":
            size = int(query.get("mb", "64")) << 20
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.end_headers()
            chunk = b"\0" * (1 << 16)
            try:
                for _ in range(size // len(chunk)):
                    self.wfile.write(chunk)
            except OSError:
                self.close_connection = True
        elif route == "/close":
            self.close_connection = True  # no status line: the proxy's upstream read fails
        else:
            self._send(404, b"{}", "application/json")

    def _stream(self, stream_id: str, interval: float, count: int) -> None:
        with LOCK:
            STATES[stream_id] = "streaming"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for n in range(count):
                event = f"data: {n} {time.time():.3f}\n\n".encode()
                self.wfile.write(b"%x\r\n%s\r\n" % (len(event), event))
                self.wfile.flush()
                time.sleep(interval)
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            state = "done"
        except OSError:
            state = "cancelled"
            self.close_connection = True
        with LOCK:
            STATES[stream_id] = state

    do_GET = do_POST = do_HEAD = do_PATCH = do_DELETE = do_OPTIONS = _route


if __name__ == "__main__":
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()  # noqa: S104 -- the stub's container network
