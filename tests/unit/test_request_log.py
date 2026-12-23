"""The request line (Part 09 §9.11 "Request log"; REQ-D1-24, REQ-B1-45; M4c.3a).

One JSON object per request on ``es.request``: ids, numbers and the route template only; ``q`` on EP-01 and EP-06
alone; 2xx lines sampled at 10% (with ``sample_rate``) while the control file is in force; the production handler
writes the line alone and the root handlers leave it out.
"""

from __future__ import annotations

import io
import json
import logging
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from es.api.versioning import VERSIONS
from es.clock import FakeClock
from es.shell.admission import AdmissionContext
from es.shell.request_log import (
    QUERY_FIELDS,
    REQUEST_LOGGER,
    SAMPLE_RATE,
    UNITS_KEY,
    RequestLog,
    Units,
    install_request_handler,
    units_of,
)
from tests.support.api import FIXTURE_ACCOUNT, FIXTURE_KEY, NOW, client, fixture_app

FIELDS = [
    "request_id", "account_id", "key_id", "endpoint_id", "surface", "api_version", "status", "latency_ms", "units",
    "client_ip", "route",
]  # fmt: skip


def parsed(endpoint: int, text: str) -> SimpleNamespace:
    """A step-8 request model's shape: ``part.field`` (EP-01's ``query.q``, EP-06's ``body.question``)."""
    part, name = QUERY_FIELDS[endpoint]
    return SimpleNamespace(**{part: SimpleNamespace(**{name: text})})


def ctx(endpoint: int | None, parsed: object = None) -> AdmissionContext:
    entry = SimpleNamespace(endpoint_id=endpoint) if endpoint is not None else None
    return AdmissionContext("r" * 32, "GET", "/v1/x", b"", {}, entry=entry, parsed=parsed)


def control(tmp_path: Path, ratio: float, month: str | None = None) -> Path:
    path = tmp_path / "gcp-budget.json"
    body = {"month": month or NOW.strftime("%Y-%m"), "ratio": ratio, "written_at": NOW.isoformat()}
    path.write_text(json.dumps(body))
    return path


def lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [
        json.loads(r.getMessage()) for r in caplog.records if r.name == REQUEST_LOGGER and r.levelno == logging.INFO
    ]


def test_the_line_has_the_spec_fields_and_nothing_else(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    c = client(fixture_app(request_log=RequestLog(FakeClock(NOW), tmp_path / "absent")))
    with caplog.at_level(logging.INFO, logger=REQUEST_LOGGER):
        response = c.get("/v1/documents/doc_01900000-0000-7000-8000-000000000000")
    (line,) = lines(caplog)
    assert list(line) == FIELDS
    assert line["request_id"] == response.headers["episteme-request-id"]
    assert line["account_id"] == str(FIXTURE_ACCOUNT) and isinstance(line["key_id"], str)
    route = "/v1/documents/{document_id}"  # the template, never the id the client sent
    assert (line["endpoint_id"], line["surface"], line["status"], line["route"]) == (2, "rest", 200, route)
    assert line["api_version"] == VERSIONS[-1].version and line["units"] == 0
    assert isinstance(line["latency_ms"], int)
    assert line["client_ip"] is None  # Starlette's test peer is no address


def test_an_anonymous_request_logs_no_ids_and_its_address(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    c = client(fixture_app(request_log=RequestLog(FakeClock(NOW), tmp_path / "absent")), key=None, address="8.8.8.8",
               scheme="https")  # fmt: skip
    with caplog.at_level(logging.INFO, logger=REQUEST_LOGGER):
        c.get("/v1/nope")
    (line,) = lines(caplog)
    assert (line["account_id"], line["key_id"], line["endpoint_id"], line["surface"]) == (None, None, None, None)
    assert (line["status"], line["route"], line["client_ip"]) == (404, "-", "8.8.8.8")


@pytest.mark.parametrize("endpoint", sorted(QUERY_FIELDS))
def test_query_text_is_on_search_and_ask_only(endpoint: int) -> None:
    log = RequestLog(FakeClock(NOW), Path("/nonexistent"))
    text = "harbor tides"
    assert log.fields(ctx(endpoint, parsed(endpoint, text)), 200, 1.0, "/v1/x")["q"] == text
    assert "q" not in log.fields(ctx(endpoint), 400, 1.0, "/v1/x")  # refused before step 8 parsed it
    both = SimpleNamespace(query=SimpleNamespace(q=text), body=SimpleNamespace(question=text))
    for other in (2, 4, 5, 18):  # EP-04 similar, EP-05 summary: their inputs are ids, not query text; EP-18 MCP
        assert "q" not in log.fields(ctx(other, both), 200, 1.0, "/v1/x")


def test_mcp_is_its_own_surface_and_a_tool_calls_units_reach_the_http_requests_line() -> None:
    """The middleware's ``Units`` holder is carried into the twin context a tool call settles on (metering adds to
    the twin's), so the MCP request's line logs the call's units."""
    from es.api.registry import REGISTRY
    from es.mcp.facade import twin_context

    log = RequestLog(FakeClock(NOW), Path("/nonexistent"))
    request = ctx(18)
    request.extras[UNITS_KEY] = Units()
    twin = twin_context(request, next(e for e in REGISTRY if e.endpoint_id == 1))
    units_of(twin).value += 3  # what es.shell.metering does at settlement
    line = log.fields(request, 200, 0.4, "/mcp")
    assert (line["surface"], line["units"], line["latency_ms"]) == ("mcp", 3, 0)


def test_a_redacted_query_keeps_the_line_one_json_object() -> None:
    """§8.4's whole-message filter would cut the JSON at ``cookie:``; the line redacts ``q`` itself instead."""
    log = RequestLog(FakeClock(NOW), Path("/nonexistent"))
    line = log.fields(ctx(1, parsed(1, f"best cookie: recipes {FIXTURE_KEY}")), 200, 1.0, "/v1/search")
    assert line["q"].startswith("best cookie: ") and FIXTURE_KEY not in line["q"]
    assert list(line)[-1] == "q" and json.loads(json.dumps(line)) == line


def test_2xx_lines_are_sampled_while_the_control_file_is_in_force(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    log = RequestLog(FakeClock(NOW), control(tmp_path, 1.0), random.Random(7))  # noqa: S311 -- a seeded sample, as the product's
    with caplog.at_level(logging.INFO, logger=REQUEST_LOGGER):
        for _ in range(2000):
            log.write(ctx(1), 200, 0.0, "/v1/search")
        for status in (304, 400, 429, 500, 503, None):
            log.write(ctx(1), status, 0.0, "/v1/search")
    kept = lines(caplog)
    sampled = [line for line in kept if line["status"] == 200]
    assert 150 <= len(sampled) <= 250  # 10% of 2000, give or take
    assert all(line["sample_rate"] == SAMPLE_RATE for line in sampled)
    others = [line for line in kept if line["status"] != 200]
    assert [line["status"] for line in others] == [304, 400, 429, 500, 503, None]
    assert all("sample_rate" not in line for line in others)


@pytest.mark.parametrize(
    "state", ["absent", "under", "last month", "malformed"], ids=["absent", "under-1.0", "stale", "malformed"]
)
def test_every_line_is_kept_unless_the_file_is_in_force(
    state: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = {
        "absent": tmp_path / "absent",
        "under": control(tmp_path, 0.99),
        "last month": control(tmp_path, 2.0, month="2000-01"),
        "malformed": tmp_path / "bad.json",
    }[state]
    if state == "malformed":
        path.write_text("{not json")
    log = RequestLog(FakeClock(NOW), path, random.Random(7))  # noqa: S311 -- a seeded sample, as the product's
    with caplog.at_level(logging.INFO, logger=REQUEST_LOGGER):
        for _ in range(50):
            log.write(ctx(1), 200, 0.0, "/v1/search")
    assert len(lines(caplog)) == 50 and all("sample_rate" not in line for line in lines(caplog))
    if state == "malformed":  # the warning names the error's type, never the file's content
        (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert "not json" not in warning.getMessage()


def test_the_production_handler_writes_the_line_alone_and_the_root_handlers_skip_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, request = logging.getLogger(), logging.getLogger(REQUEST_LOGGER)
    text = io.StringIO()
    root_handler = logging.StreamHandler(text)
    root_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    monkeypatch.setattr(root, "handlers", [root_handler])
    monkeypatch.setattr(request, "handlers", [])
    monkeypatch.setattr(request, "level", logging.NOTSET)
    out = io.StringIO()
    install_request_handler(out)
    log = RequestLog(FakeClock(NOW), tmp_path / "absent")
    log.write(ctx(1, parsed(1, "harbor")), 200, 0.0, "/v1/search")
    logging.getLogger("es.api").warning("an ordinary line")
    (only,) = out.getvalue().splitlines()
    assert json.loads(only)["q"] == "harbor"  # pure JSON: the Ops Agent's parse_json reads it as is
    assert text.getvalue().splitlines() == ["WARNING es.api an ordinary line"]
    handler = install_request_handler()
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stdout  # priority 6 in the journal: not an error in Cloud Logging


def test_the_query_fields_are_where_the_registry_models_hold_them() -> None:
    """Against the production request models, so a renamed field cannot silently drop ``q`` from the line."""
    from es.api.routes.ask import AskRequestModel
    from es.api.routes.search import SearchRequestModel
    from es.api.strict import part_model

    for endpoint, model in ((1, SearchRequestModel), (6, AskRequestModel)):
        part, name = QUERY_FIELDS[endpoint]
        held = part_model(model, part)
        assert held is not None and held.model_fields[name].annotation is str


def test_the_production_handler_redacts_a_key_sent_as_query_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The canary case of the request line's handler (``tests/canary/coverage.py``): a key pasted into a search is
    query text the line keeps, and the handler's redaction filter (§8.4) removes it before it leaves the process."""
    request = logging.getLogger(REQUEST_LOGGER)
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(request, "handlers", [])
    monkeypatch.setattr(request, "level", logging.NOTSET)
    out = io.StringIO()
    install_request_handler(out)
    RequestLog(FakeClock(NOW), tmp_path / "absent").write(ctx(1, parsed(1, f"harbor {FIXTURE_KEY}")), 200, 0.0, "/")
    (line,) = out.getvalue().splitlines()
    assert FIXTURE_KEY not in line and json.loads(line)["q"].startswith("harbor ")
