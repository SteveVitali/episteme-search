"""The weekly ``tls internal`` Compose test of the edge (spec Part 09 §9.5, §9.6, §11.6 ``nightly``; REQ-F1-15,
REQ-F1-16, REQ-F1-14, REQ-C1-30, REQ-D1-14; REQ-C6-16's proxy half; D-M4c.3b-3's certificate path).

``compose.prod.yaml``'s own ``proxy`` service, with ``ops/Caddyfile``, runs in its own Compose project with three
changes: ``ES_TLS_ISSUER=internal`` (no CA is reached, §9.3 "Tests"), a named volume for ``/data`` instead of the boot
disk's store, and 443 published on a loopback port. Its ``api`` is ``tests/images/edge_upstream.py`` on the Python base
image the app image is built on, at the same name and port. Then, through the proxy:

- the certificate is Caddy's local CA's, at the store path the ops check reads (``/data/caddy/certificates``);
- the read-header (10 s), body (15 s), body-idle (5 s) and idle (60 s) limits cut a connection on time; 413 above
  64 KiB, 431 above 16 KiB of headers, 405 off the method list, 421 when ``Host`` is not the SNI name, and an unknown
  SNI name gets no handshake;
- a 100 s event stream arrives unbuffered on HTTP/1.1 and on HTTP/2 (curl); a client disconnect closes the upstream
  stream (the stub's stand-in for the Ask turn and its model call; the application half, the FakeClaude call
  cancelled, is ``tests/db/test_ask_stream.py``'s), and a reader that stops reading is cut;
- spoofed forwarding headers are discarded and ``X-Forwarded-For`` is the TCP peer (sent from a container on the
  ``edge`` network, whose address is known); the application trusts it only from the proxy's address
  (``config/edge.toml``, ``tests/unit/test_compose.py``);
- compression per path (REQ-F1-16): JSON, problems, HTML and CSS on public paths; never an event stream, a type off
  the list or a cookie path;
- forced 502s get the static 503 problem, and with ``api`` stopped a request is held 30 s and then gets it, with
  ``Retry-After``; afterwards the proxy's log holds no ``QUERY`` or ``KEY`` canary, no URI and no health-checker
  line (REQ-F1-14).

The ``nightly`` workflow's weekly ``edge`` job runs it under the journald driver, as on the VM; Docker Desktop has no
journald, so there ``ES_COMPOSE_LOG_DRIVER=local``:
``ES_COMPOSE_LOG_DRIVER=local uv run pytest -m compose tests/images/test_edge_compose.py``. About seven minutes.
"""

from __future__ import annotations

import contextlib
import http.client
import itertools
import json
import os
import re
import socket
import ssl
import subprocess
import time
import tomllib
import urllib.parse
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.support.pins import REPO_ROOT

pytestmark = pytest.mark.compose

PROJECT = "es-edge-test"
BRAND = tomllib.loads((REPO_ROOT / "config/brand.toml").read_text(encoding="utf-8"))
HOST = str(urllib.parse.urlsplit(BRAND["public_base_url"]).hostname)
QUERY = "harborCANARYQUERY"
KEY = "esk_" + "CANARYKEY" * 4
PROXY_ADDRESS = "172.30.0.2"
STATIC_503 = (
    '{"type":"' + BRAND["problem_type_base"] + 'service-unavailable","title":"Service unavailable","status":503}'
)
SPOOFED = {
    "X-Forwarded-For": "203.0.113.7",
    "X-Forwarded-Host": "evil.example",
    "Forwarded": "for=203.0.113.7;proto=http",
    "X-Real-IP": "203.0.113.7",
    "True-Client-IP": "203.0.113.7",
    "X-Client-IP": "203.0.113.7",
    "CF-Connecting-IP": "203.0.113.7",
}
DROPPED = ("Forwarded", "X-Real-Ip", "True-Client-Ip", "X-Client-Ip", "Cf-Connecting-Ip")


def _python_base() -> str:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    return str(re.findall(r"^FROM (python:\S+@sha256:[0-9a-f]{64})", dockerfile, re.M)[-1])


class Edge:
    def __init__(self, run_dir: Path) -> None:
        driver = os.environ.get("ES_COMPOSE_LOG_DRIVER", "journald")
        stub = REPO_ROOT / "tests/images/edge_upstream.py"
        # Compose's merge tags: !override replaces a list (the published 443, the boot disk's store), !reset empties
        # what the real api carries (its secrets, mounts, environment and dependencies).
        text = f"""\
services:
  proxy:
    environment:
      ES_TLS_ISSUER: internal
    ports: !override ["127.0.0.1::443"]
    volumes: !override ["caddydata:/data", "./ops/Caddyfile:/etc/caddy/Caddyfile:ro"]
    logging: {{driver: {driver}}}
  api:
    image: {_python_base()}
    command: ["python", "-u", "/stub.py"]
    environment: !reset {{}}
    secrets: !reset []
    volumes: !override ["{stub}:/stub.py:ro"]
    depends_on: !reset {{}}
    logging: {{driver: {driver}}}
volumes:
  caddydata: {{}}
"""
        (run_dir / "override.yaml").write_text(text)
        self.run_dir = run_dir
        self.env = {**os.environ, "ES_REGISTRY": "local.invalid/es", "ES_APP_DIGEST": "sha256:" + "0" * 64,
                    "ES_DB_DIGEST": "sha256:" + "0" * 64, "ES_RUN_DIR": str(run_dir),
                    "ES_BACKUP_BUCKET": "local-es-backup"}  # fmt: skip
        self.port = 0
        self.context = ssl.create_default_context()

    def compose(self, *args: str, check: bool = True, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        command = ["docker", "compose", "--project-name", PROJECT, "--project-directory", str(REPO_ROOT),
                   "--file", str(REPO_ROOT / "compose.prod.yaml"), "--file", str(self.run_dir / "override.yaml"),
                   *args]  # fmt: skip
        done = subprocess.run(command, env=self.env, capture_output=True, input=stdin, check=False, timeout=600)
        if check and done.returncode:
            pytest.fail(f"docker compose {args[0]}: exit {done.returncode}: {done.stderr.decode()[-3000:]}")
        return done

    def start(self) -> None:
        self.compose("up", "--detach", "--no-deps", "--quiet-pull", "proxy", "api")
        self.port = int(self.compose("port", "proxy", "443").stdout.decode().strip().rsplit(":", 1)[1])
        deadline = time.monotonic() + 90
        while True:
            root = self.compose("exec", "-T", "proxy", "cat", "/data/caddy/pki/authorities/local/root.crt", check=False)
            if root.returncode == 0:
                break
            if time.monotonic() > deadline:
                pytest.fail("the proxy's local CA never appeared: " + self.logs()[-3000:])
            time.sleep(1)
        self.context = ssl.create_default_context(cadata=root.stdout.decode())
        while self.request("GET", "/healthz")[0] != 200:
            if time.monotonic() > deadline:
                pytest.fail("the proxy never reached the stub: " + self.logs()[-3000:])
            time.sleep(1)

    def logs(self) -> str:
        return self.compose("logs", "--no-color", "--no-log-prefix", "proxy").stdout.decode()

    def tls(self, sni: str = HOST, alpn: str = "http/1.1", verify: bool = True) -> ssl.SSLSocket:
        context = self.context if verify else ssl._create_unverified_context()  # noqa: S323 -- the refused-SNI probe
        context.set_alpn_protocols([alpn])
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=120)
        return context.wrap_socket(raw, server_hostname=sni)

    def request(self, method: str, path: str, headers: dict[str, str] | None = None, body: bytes | None = None,
                timeout: float = 60) -> tuple[int, http.client.HTTPMessage, bytes]:  # fmt: skip
        sock = self.tls()
        sock.settimeout(timeout)
        connection = http.client.HTTPConnection(HOST, self.port, timeout=timeout)
        connection.sock = sock
        connection.request(method, path, body=body, headers={"Host": HOST, **(headers or {})})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, response.headers, data


def _status(sock: ssl.SSLSocket) -> int:
    head = b""
    while b"\r\n" not in head:
        chunk = sock.recv(4096)
        if not chunk:
            break
        head += chunk
    return int(head.split(b" ", 2)[1]) if head.startswith(b"HTTP/1.1 ") else 0


def _answered_after(sock: ssl.SSLSocket, start: float) -> float:
    """Seconds from ``start`` until the proxy sends anything or closes."""
    with contextlib.suppress(OSError, ssl.SSLError):
        sock.recv(1)
    return time.monotonic() - start


@pytest.fixture(scope="module")
def edge(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Edge]:
    stack = Edge(tmp_path_factory.mktemp("edge"))
    stack.compose("down", "--volumes", "--remove-orphans", check=False)
    try:
        stack.start()
        yield stack
    finally:
        stack.compose("down", "--volumes", "--remove-orphans", check=False)


# ---- certificate and TLS ------------------------------------------------------------------------------------------


def test_the_certificate_is_the_local_ca_s_at_the_store_the_ops_check_reads(edge: Edge) -> None:
    path = f"/data/caddy/certificates/local/{HOST}/{HOST}.crt"
    assert edge.compose("exec", "-T", "proxy", "test", "-s", path, check=False).returncode == 0
    with edge.tls() as sock:  # verified against the local CA's root, for the brand's host
        assert sock.version() in ("TLSv1.2", "TLSv1.3")
        assert sock.selected_alpn_protocol() == "http/1.1"
    with edge.tls(alpn="h2") as sock:
        assert sock.selected_alpn_protocol() == "h2"
    with pytest.raises(ssl.SSLError, match="NO_APPLICATION_PROTOCOL"):  # no HTTP/3 (§9.5): only h1 and h2
        edge.tls(alpn="h3")


def test_an_unknown_sni_name_gets_no_handshake(edge: Edge) -> None:
    with pytest.raises(ssl.SSLError):
        edge.tls(sni="other.invalid", verify=False)


def test_a_host_header_that_is_not_the_sni_name_gets_421(edge: Edge) -> None:
    with edge.tls() as sock:
        sock.sendall(b"GET /healthz HTTP/1.1\r\nHost: other.invalid\r\nConnection: close\r\n\r\n")
        assert _status(sock) == 421


@pytest.mark.parametrize("method", ["PUT", "TRACE", "CONNECTX"])
def test_a_method_off_the_list_gets_405(edge: Edge, method: str) -> None:
    assert edge.request(method, "/echo")[0] == 405


def test_the_allowed_methods_reach_the_api_and_hsts_is_set(edge: Edge) -> None:
    for method in ("GET", "HEAD", "POST", "PATCH", "DELETE", "OPTIONS"):
        status, headers, _ = edge.request(method, "/echo")
        assert status == 200, method
        assert headers["Strict-Transport-Security"] == "max-age=15552000"


# ---- size and time limits -----------------------------------------------------------------------------------------


def test_a_body_above_64_kib_gets_413_and_one_at_it_passes(edge: Edge) -> None:
    status, _, data = edge.request("POST", "/echo", body=b"x" * (64 << 10), headers={"Content-Type": "text/plain"})
    assert status == 200 and json.loads(data)["body"] == 64 << 10
    assert edge.request("POST", "/echo", body=b"x" * (100 << 10), headers={"Content-Type": "text/plain"})[0] == 413


def test_headers_above_16_kib_get_431(edge: Edge) -> None:
    assert edge.request("GET", "/echo", headers={"X-Pad": "a" * (12 << 10)})[0] == 200
    with edge.tls() as sock:
        sock.sendall(f"GET /echo HTTP/1.1\r\nHost: {HOST}\r\nX-Pad: {'a' * (24 << 10)}\r\n\r\n".encode())
        assert _status(sock) == 431


def test_the_header_body_and_body_idle_limits_cut_on_time(edge: Edge) -> None:
    def header() -> float:
        with edge.tls() as sock:
            start = time.monotonic()
            sock.sendall(f"GET /echo HTTP/1.1\r\nHost: {HOST}\r\n".encode())  # never finished
            return _answered_after(sock, start)

    def body() -> float:  # a byte every 3 s: never idle for 5 s, cut at 15 s from the headers
        with edge.tls() as sock:
            start = time.monotonic()
            sock.sendall(f"POST /echo HTTP/1.1\r\nHost: {HOST}\r\nContent-Length: 64\r\n\r\n".encode())
            sock.settimeout(3)
            for _ in range(10):
                try:
                    if sock.recv(1) is not None:
                        return time.monotonic() - start
                except TimeoutError:
                    pass
                except OSError, ssl.SSLError:
                    return time.monotonic() - start
                sock.sendall(b"x")
            return time.monotonic() - start

    def body_idle() -> float:
        with edge.tls() as sock:
            sock.sendall(f"POST /echo HTTP/1.1\r\nHost: {HOST}\r\nContent-Length: 64\r\n\r\nxx".encode())
            return _answered_after(sock, time.monotonic())

    with ThreadPoolExecutor(3) as pool:
        cut = {name: pool.submit(fn) for name, fn in (("header", header), ("body", body), ("idle", body_idle))}
        took = {name: future.result() for name, future in cut.items()}
    assert 9 <= took["header"] <= 13, took
    assert 14 <= took["body"] <= 19, took
    assert 4.5 <= took["idle"] <= 8, took


def test_an_idle_keep_alive_connection_is_closed_at_60_s(edge: Edge) -> None:
    with edge.tls() as sock:
        sock.sendall(f"GET /healthz HTTP/1.1\r\nHost: {HOST}\r\n\r\n".encode())
        received = b""
        while not received.endswith(b'{"status":"ok"}'):
            received += sock.recv(4096)
        took = _answered_after(sock, time.monotonic())
    assert 58 <= took <= 66, took


def test_a_reader_that_stops_reading_is_cut(edge: Edge) -> None:
    size = 512 << 20
    with edge.tls() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 16)
        sock.sendall(f"GET /big?mb={size >> 20} HTTP/1.1\r\nHost: {HOST}\r\nConnection: close\r\n\r\n".encode())
        assert sock.recv(4096).startswith(b"HTTP/1.1 200")
        time.sleep(45)  # past write_idle (20 s): the proxy's blocked write gives up
        sock.settimeout(30)
        received = 0
        try:
            while chunk := sock.recv(1 << 20):
                received += len(chunk)
        except OSError, ssl.SSLError:
            pass
    assert received < size, "the whole body arrived: the stalled reader was not cut"


# ---- streams ------------------------------------------------------------------------------------------------------


def _h1_stream(edge: Edge, stream_id: str, interval: float, count: int) -> list[float]:
    arrivals: list[float] = []
    with edge.tls() as sock:
        start = time.monotonic()
        sock.sendall(f"GET /x/stream?id={stream_id}&interval={interval}&count={count} HTTP/1.1\r\nHost: {HOST}\r\n"
                     "Accept-Encoding: zstd, gzip\r\nConnection: close\r\n\r\n".encode())  # fmt: skip
        buffered = b""
        while chunk := sock.recv(65536):
            buffered += chunk
            for _ in range(buffered.count(b"data: ") - len(arrivals)):
                arrivals.append(time.monotonic() - start)
        assert b"Content-Encoding" not in buffered.split(b"\r\n\r\n", 1)[0]
    return arrivals


def _h2_stream(edge: Edge, stream_id: str, interval: float, count: int) -> tuple[list[float], str]:
    url = f"https://{HOST}:{edge.port}/x/stream?id={stream_id}&interval={interval}&count={count}"
    curl = ["curl", "--silent", "--show-error", "--no-buffer", "--http2", "--insecure", "--resolve",
            f"{HOST}:{edge.port}:127.0.0.1", "--write-out", "\nversion=%{http_version}\n", url]  # fmt: skip
    start = time.monotonic()
    arrivals, version = [], ""
    with subprocess.Popen(curl, stdout=subprocess.PIPE, text=True) as process:
        assert process.stdout is not None
        for line in process.stdout:
            if line.startswith("data: "):
                arrivals.append(time.monotonic() - start)
            elif line.startswith("version="):
                version = line.strip().split("=", 1)[1]
    assert process.returncode == 0
    return arrivals, version


def test_a_100_s_event_stream_arrives_unbuffered_on_http_1_1_and_http_2(edge: Edge) -> None:
    interval, count = 10.0, 11  # 100 s from the first event to the last; a keep-alive every 10 s (≤ 15 s)
    with ThreadPoolExecutor(2) as pool:
        h1 = pool.submit(_h1_stream, edge, "long-h1", interval, count)
        h2 = pool.submit(_h2_stream, edge, "long-h2", interval, count)
        arrivals_h1, (arrivals_h2, version) = h1.result(), h2.result()
    assert version == "2"
    for arrivals in (arrivals_h1, arrivals_h2):
        assert len(arrivals) == count
        assert arrivals[0] < 3  # the first event is not held for a buffer to fill
        assert arrivals[-1] - arrivals[0] >= 99
        for before, after in itertools.pairwise(arrivals):
            assert interval - 2 <= after - before <= interval + 2  # one at a time, as written
    for stream_id in ("long-h1", "long-h2"):
        assert json.loads(edge.request("GET", f"/state?id={stream_id}")[2])["state"] == "done"


def test_a_client_disconnect_closes_the_upstream_stream(edge: Edge) -> None:
    with edge.tls() as sock:
        sock.sendall(f"GET /x/stream?id=gone&interval=0.5&count=600 HTTP/1.1\r\nHost: {HOST}\r\n\r\n".encode())
        assert b"data: " in sock.recv(65536) + sock.recv(65536)
    deadline = time.monotonic() + 10
    while (state := json.loads(edge.request("GET", "/state?id=gone")[2])["state"]) == "streaming":
        assert time.monotonic() < deadline, "the upstream stream outlived its client"
        time.sleep(0.5)
    assert state == "cancelled"


# ---- forwarding headers -------------------------------------------------------------------------------------------


def test_spoofed_forwarding_headers_are_discarded_and_x_forwarded_for_is_the_tcp_peer(edge: Edge) -> None:
    """From the stub's container on the ``edge`` network: its socket's address there is the peer the proxy sees."""
    probe = (
        "import json, socket, ssl, sys\n"
        "ctx = ssl._create_unverified_context()\n"
        "s = ctx.wrap_socket(socket.create_connection(('proxy', 443), timeout=20), server_hostname=sys.argv[1])\n"
        "own = s.getsockname()[0]\n"
        "head = ''.join(f'{k}: {v}\\r\\n' for k, v in json.loads(sys.argv[2]).items())\n"
        "s.sendall(f'GET /echo HTTP/1.1\\r\\nHost: {sys.argv[1]}\\r\\n{head}Connection: close\\r\\n\\r\\n'.encode())\n"
        "data = b''\n"
        "while chunk := s.recv(65536): data += chunk\n"
        "print(json.dumps({'own': own, 'echo': json.loads(data.split(b'\\r\\n\\r\\n', 1)[1])}))\n"
    )
    done = edge.compose("exec", "-T", "api", "python", "-c", probe, HOST, json.dumps(SPOOFED))
    seen = json.loads(done.stdout)
    headers: dict[str, list[str]] = {}
    for name, value in seen["echo"]["headers"]:
        headers.setdefault(name.title(), []).append(value)
    assert seen["echo"]["peer"] == PROXY_ADDRESS  # the application sees the proxy, the one trusted address
    assert headers["X-Forwarded-For"] == [seen["own"]], headers  # the TCP peer, not the client's claim
    assert headers["X-Forwarded-Proto"] == ["https"]
    assert headers.get("X-Forwarded-Host", [HOST]) == [HOST]
    for name in DROPPED:
        assert name not in headers, name
    assert "203.0.113.7" not in json.dumps(seen["echo"])


# ---- compression --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("content_type", ["application/json", "application/problem+json", "text/html; charset=utf-8",
                                          "text/css"])  # fmt: skip
def test_listed_types_are_compressed_on_public_paths(edge: Edge, content_type: str) -> None:
    query = urllib.parse.urlencode({"type": content_type})
    _, headers, _ = edge.request("GET", f"/v1/ct?{query}", headers={"Accept-Encoding": "zstd, gzip"})
    assert headers["Content-Encoding"] == "zstd"
    _, headers, _ = edge.request("GET", f"/v1/ct?{query}", headers={"Accept-Encoding": "gzip"})
    assert headers["Content-Encoding"] == "gzip"


@pytest.mark.parametrize("prefix", ["/account", "/auth/github", "/keys", "/signin", "/signup"])
def test_cookie_paths_are_never_compressed(edge: Edge, prefix: str) -> None:
    for content_type in ("application/json", "text/html; charset=utf-8"):
        query = urllib.parse.urlencode({"type": content_type})
        status, headers, _ = edge.request("GET", f"{prefix}/ct?{query}", headers={"Accept-Encoding": "zstd, gzip"})
        assert status == 200 and "Content-Encoding" not in headers, (prefix, content_type)


def test_event_streams_and_unlisted_types_are_never_compressed(edge: Edge) -> None:
    for content_type in ("text/plain", "application/octet-stream"):
        query = urllib.parse.urlencode({"type": content_type})
        _, headers, _ = edge.request("GET", f"/v1/ct?{query}", headers={"Accept-Encoding": "zstd, gzip"})
        assert "Content-Encoding" not in headers, content_type
    assert len(_h1_stream(edge, "short", 0.1, 3)) == 3  # its header check: no Content-Encoding on the stream


# ---- failures and the log -----------------------------------------------------------------------------------------


def test_forced_502s_get_the_static_problem(edge: Edge) -> None:
    for _ in range(3):
        status, headers, body = edge.request(
            "GET", f"/v1/close?q={QUERY}", headers={"Authorization": f"Bearer {KEY}", "X-Api-Key": KEY}
        )
        assert status == 503
        assert headers["Content-Type"] == "application/problem+json"
        assert headers["Retry-After"] == "30"
        assert body.decode() == STATIC_503


def test_with_api_stopped_a_request_is_held_30_s_then_gets_the_static_503(edge: Edge) -> None:
    edge.compose("stop", "api")
    start = time.monotonic()
    status, headers, body = edge.request("GET", f"/v1/echo?q={QUERY}", headers={"Authorization": f"Bearer {KEY}"})
    took = time.monotonic() - start
    assert 29 <= took <= 36, took
    assert (status, headers["Retry-After"], body.decode()) == (503, "30", STATIC_503)
    time.sleep(6)  # three more failed health checks, for the log scan's exclusion


def test_the_proxy_log_holds_no_canary_uri_header_or_health_checker_line(edge: Edge) -> None:
    """Measured on the pinned image: at the default level Caddy writes no line for a handled 502 or 503, and a
    stopped ``api`` makes the active health checker write one every 2 s unless excluded (removing the exclusion
    fails this test). The filter that deletes ``uri`` and ``headers`` from any request line Caddy does write is the
    adapt lint's (tests/unit/test_caddy_lint.py)."""
    text = edge.logs()
    lines = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    assert any(line.get("msg") == "serving initial configuration" for line in lines), "the scan read nothing"
    assert QUERY not in text and KEY not in text and "CANARY" not in text
    assert not [line for line in lines if "health_checker" in str(line.get("logger"))]
    assert not [line for line in lines if str(line.get("logger")).startswith("http.log.access")]  # access logs off
    assert not [line for line in lines if "uri" in line.get("request", {}) or "headers" in line.get("request", {})]
