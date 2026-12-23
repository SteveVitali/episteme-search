"""``es-capper``'s calls and imports (Part 09 §9.2; REQ-D1-03 "never touches billing"; I-5, I-16): over a recording
transport, a run at the stop ratio makes the token read, the instance get, the stop and the object write, and nothing
else; another host is refused; the function imports no billing client; the Functions Framework serves the entry."""

from __future__ import annotations

import ast
import http.server
import json
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import pytest
from es_capper import gcp as rest
from es_capper.core import ENV, Outcome, Target, handle
from es_capper.gcp import GcpRest

from es.clock import FakeClock
from tests.lint.harness import clock_violations
from tests.support.budget_messages import BUDGET, NOW, TARGET, message
from tests.support.pins import REPO_ROOT

CAPPER = REPO_ROOT / "ops" / "capper"
INSTANCE = "https://compute.googleapis.com/compute/v1/projects/es-mock-project/zones/us-central1-a/instances/es-vm"
METADATA_GRANT = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
UPLOAD = (
    "https://storage.googleapis.com/upload/storage/v1/b/es-mock-project-es-control/o"
    "?uploadType=media&name=control%2Fgcp-budget.json"
)


class Transport:
    """Records every request; answers as the metadata server and the two APIs would."""

    def __init__(self, status: str = "RUNNING") -> None:
        self.status = status
        self.requests: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def __call__(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> bytes:
        self.requests.append((method, url, dict(headers), body))
        if url == METADATA_GRANT:
            return json.dumps({"access_token": "synthetic-token", "expires_in": 3599}).encode()
        if url.endswith("?fields=status"):
            return json.dumps({"status": self.status}).encode()
        return b"{}"


def test_a_run_at_the_stop_ratio_makes_exactly_the_token_get_stop_and_write() -> None:
    t = Transport()
    gcp = GcpRest.from_metadata(t)
    assert handle(message(BUDGET * 2), gcp, FakeClock(NOW), TARGET, lambda *a, **k: None) is Outcome.STOPPED
    assert [(m, u) for m, u, _, _ in t.requests] == [
        ("GET", METADATA_GRANT),
        ("POST", UPLOAD),
        ("GET", INSTANCE + "?fields=status"),
        ("POST", INSTANCE + "/stop"),
    ]
    assert t.requests[0][2] == {"Metadata-Flavor": "Google"}
    assert all(h["Authorization"] == "Bearer synthetic-token" for _, _, h, _ in t.requests[1:])
    _, _, headers, body = t.requests[1]
    assert headers == {"Authorization": "Bearer synthetic-token", "Content-Type": "application/json"}
    assert json.loads(body or b"") == {"month": "2027-03", "ratio": 2.0, "written_at": "2027-03-14T09:30:00Z"}
    assert not [u for _, u, _, _ in t.requests if "billing" in u or "start" in u.rsplit("/", 1)[-1]]


def test_below_the_stop_ratio_only_the_object_is_written_and_a_stopped_vm_is_only_read() -> None:
    t = Transport()
    handle(message(BUDGET), GcpRest.from_metadata(t), FakeClock(NOW), TARGET, lambda *a, **k: None)
    assert [(m, u) for m, u, _, _ in t.requests] == [("GET", METADATA_GRANT), ("POST", UPLOAD)]
    stopped = Transport(status="TERMINATED")
    handle(message(BUDGET * 2), GcpRest.from_metadata(stopped), FakeClock(NOW), TARGET, lambda *a, **k: None)
    assert [m for m, _, _, _ in stopped.requests] == ["GET", "POST", "GET"]


def test_the_token_is_read_once_and_an_ignored_message_costs_no_request() -> None:
    t = Transport()
    handle(message(BUDGET * 2, start="2027-02-01T08:00:00Z"), GcpRest.from_metadata(t), FakeClock(NOW), TARGET,
           lambda *a, **k: None)  # fmt: skip
    handle({"message": {}}, GcpRest.from_metadata(t), FakeClock(NOW), TARGET, lambda *a, **k: None)
    assert t.requests == []
    gcp = GcpRest.from_metadata(t)
    for _ in range(2):
        handle(message(BUDGET * 2), gcp, FakeClock(NOW), TARGET, lambda *a, **k: None)
    assert [u for _, u, _, _ in t.requests].count(METADATA_GRANT) == 1


def test_another_host_is_refused_before_any_request() -> None:
    t = Transport()
    elsewhere = Target("es-mock-project", "us-central1-a", "es-vm", "b", TARGET.stop_ratio)
    gcp = GcpRest("synthetic-token", t)
    with pytest.raises(ValueError, match="host not allowed"):
        gcp._call(t, "GET", "https://cloudbilling.googleapis.com/v1/projects/p/billingInfo", {})
    with pytest.raises(ValueError, match="host not allowed"):
        gcp._call(t, "GET", "https://compute.googleapis.com.example/compute/v1/x", {})
    assert t.requests == []
    gcp.instance_status(elsewhere)  # names are quoted into the pinned prefix
    assert t.requests[0][1].startswith(rest.COMPUTE)


def test_the_transport_returns_a_body_never_follows_a_redirect_and_ignores_a_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real transport against a loopback server (the socket guard admits loopback): a 302 to another path is
    refused, not followed, and the environment's proxy is never used, so neither can be handed the token."""
    seen: list[str] = []
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # nothing listens there: a proxied request fails
    monkeypatch.setattr(rest, "_OPENER", rest._opener())  # built under that environment, as at import

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.path)
            if self.path == "/moved":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{server.server_port}/elsewhere")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status": "RUNNING"}')

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        with pytest.raises(urllib.error.URLError):
            urllib.request.build_opener().open(base + "/ok", timeout=5)  # urllib's default goes through the proxy
        assert rest._fetch("GET", base + "/ok", {}, None) == b'{"status": "RUNNING"}'
        with pytest.raises(urllib.error.HTTPError) as caught:
            rest._fetch("GET", base + "/moved", {"Authorization": "Bearer synthetic-token"}, None)
        assert caught.value.code == 302
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert seen == ["/ok", "/moved"]


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
    return found


def test_the_function_imports_no_billing_client_and_nothing_beyond_its_framework() -> None:
    files = sorted(p for p in CAPPER.rglob("*.py") if "__pycache__" not in p.parts)
    assert {p.relative_to(CAPPER).as_posix() for p in files} == {
        "main.py", "es_capper/__init__.py", "es_capper/core.py", "es_capper/gcp.py",
    }  # fmt: skip
    imported = set().union(*(_imports(p) for p in files))
    third_party = {m for m in imported if m.split(".")[0] not in sys.stdlib_module_names}
    assert third_party == {"functions_framework", "cloudevents.http.event", "es.clock", "es_capper.core",
                           "es_capper.gcp"}  # fmt: skip
    assert not [m for m in imported if "billing" in m or m.startswith(("google", "googleapiclient"))]
    text = "\n".join(p.read_text(encoding="utf-8") for p in files)
    assert "cloudbilling" not in text and "billingInfo" not in text
    # I-12: the clock lint's own check over the function, which reads the time only through es.clock.
    assert [v for p in files for v in clock_violations(ast.parse(p.read_text(encoding="utf-8")), p.name)] == []


def test_the_functions_framework_serves_the_entry_with_a_pubsub_cloud_event(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The deployed entry, end to end in process: Eventarc's binary-mode CloudEvent, the environment the program sets,
    the metadata server and the clock replaced by fakes (no network), and the production log line policy A2 matches
    (§9.11: ``capper.stopped``)."""
    import functions_framework

    import es.clock

    t = Transport()
    monkeypatch.setattr(es.clock, "SYSTEM_CLOCK", FakeClock(NOW))
    made: list[GcpRest] = []

    def client(cls: type[GcpRest]) -> GcpRest:
        made.append(cls(None, t))
        return made[-1]

    monkeypatch.setattr(GcpRest, "from_metadata", classmethod(client))
    values = ("es-mock-project", "us-central1-a", "es-vm", "es-mock-project-es-control", "1.2")
    env = dict(zip(ENV, values, strict=True))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delitem(sys.modules, "main", raising=False)
    app = functions_framework.create_app(target="es_capper", source=str(CAPPER / "main.py"))  # type: ignore[no-untyped-call]
    headers = {
        "ce-id": "1", "ce-specversion": "1.0", "ce-source": "//pubsub.googleapis.com/projects/p/topics/es-budget-topic",
        "ce-type": "google.cloud.pubsub.topic.v1.messagePublished", "Content-Type": "application/json",
    }  # fmt: skip
    capsys.readouterr()
    reply = app.test_client().post("/", headers=headers, data=json.dumps(message(BUDGET * Decimal("1.2"))))
    assert reply.status_code == 200
    assert [(m, u) for m, u, _, _ in t.requests] == [("GET", METADATA_GRANT), ("POST", UPLOAD),
                                                     ("GET", INSTANCE + "?fields=status"),
                                                     ("POST", INSTANCE + "/stop")]  # fmt: skip
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(e["event"], e["severity"]) for e in lines] == [("capper.written", "INFO"), ("capper.stopped", "ALERT")]
    assert lines[1] == {"event": "capper.stopped", "message": "capper.stopped", "severity": "ALERT",
                        "instance": "es-vm", "month": "2027-03", "ratio": 1.2}  # fmt: skip
    assert "synthetic-token" not in json.dumps(lines)
    monkeypatch.delenv("ES_CAPPER_BUCKET")
    failed = app.test_client().post("/", headers=headers, data=json.dumps(message(BUDGET * 2)))
    assert failed.status_code == 500  # a misconfigured function fails, so the trigger retries the event
    assert (len(made), len(t.requests)) == (1, 4)  # the target is read before any client is made
