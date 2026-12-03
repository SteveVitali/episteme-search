"""The `/v1` application end to end through ASGI (spec Part 01 §1.3.1, §1.4, §1.6, §1.7; Part 08 §8.6).

The ``registered()`` tests iterate the production registry, so every endpoint a later ticket registers inherits the
header, envelope and fuzz tests (M1.1b moves them under ``tests/contract/`` unchanged). The rest drive the framework's
rules on fixture-only entries (``tests.support.api``).
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import sys
from collections.abc import MutableMapping
from typing import Any

import jsonschema
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel, ConfigDict

from es.api.app import MAX_BODY_BYTES, MAX_URL_BYTES, create_app
from es.api.envelope import Freshness, envelope_violations
from es.api.registry import EndpointEntry
from es.api.versioning import VERSIONS
from es.clock import FakeClock
from tests.support.api import (
    FIXTURE_VERSIONS,
    NOW,
    PROBLEM_SCHEMA,
    assert_problem,
    client,
    fixture_app,
    fixture_entries,
    registered,
    url,
)

HEX32 = re.compile(r"^[0-9a-f]{32}$")
GOOD_BODY = b'{"name": "n", "query": {}}'
JSON = {"content-type": "application/json"}


def _data_headers_hold(entry: EndpointEntry, headers: Any) -> None:
    assert HEX32.fullmatch(headers["episteme-request-id"])
    assert headers["episteme-api-version"] in {v.version for v in VERSIONS}
    public = entry.scope is None
    assert headers["cache-control"] == ("public, max-age=300" if public else "no-store")
    # A data response varies by key (§1.4.2); a cacheable public one by the version header it was served under.
    assert headers["vary"] == ("Episteme-Api-Version" if public else "Authorization")
    assert not [k for k in headers if k.lower().startswith("access-control-")]


@pytest.mark.parametrize("entry", registered(), ids=lambda e: e.ep_id)
def test_headers_per_registered_endpoint(entry: EndpointEntry) -> None:
    response = client().request(entry.method, url(entry))
    assert response.status_code == entry.success_status
    _data_headers_hold(entry, response.headers)


@pytest.mark.parametrize("entry", registered(), ids=lambda e: e.ep_id)
def test_envelope_schema_per_registered_endpoint(entry: EndpointEntry) -> None:
    body = client().request(entry.method, url(entry)).json()
    assert entry.response_model is not None
    jsonschema.Draft202012Validator(entry.response_model.model_json_schema(mode="serialization")).validate(body)
    entry.response_model.model_validate(body)
    assert envelope_violations(entry.envelope, entry.carries_documents, body) == []


_NAMES = st.text(st.characters(codec="ascii", categories=["L", "N"]), min_size=1, max_size=12)
_VALUES = st.text(st.characters(codec="utf-8", exclude_categories=["Cs"]), max_size=40)


@pytest.mark.parametrize("entry", registered(), ids=lambda e: e.ep_id)
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.tuples(_NAMES, _VALUES), max_size=6))
def test_fuzzed_parameters_per_registered_endpoint(entry: EndpointEntry, params: list[tuple[str, Any]]) -> None:
    response = client().request(entry.method, url(entry), params=params)
    query = entry.request_model.model_fields.get("query")
    declared = set(getattr(query.annotation, "model_fields", {})) if query is not None else set()
    if response.status_code == entry.success_status:
        assert {name for name, _ in params} <= declared
        return
    body = assert_problem(response, "invalid-request")
    listed = {p["name"] for p in body["invalid_params"]}
    assert {name for name, _ in params} - declared <= listed  # every unknown parameter is named
    assert listed <= {name for name, _ in params} | declared


@pytest.mark.parametrize("entry", registered(), ids=lambda e: e.ep_id)
def test_a_preflight_gets_no_cors_headers(entry: EndpointEntry) -> None:
    response = client().options(
        url(entry), headers={"Origin": "https://evil.example", "Access-Control-Request-Method": entry.method}
    )
    assert "access-control-allow-origin" not in response.headers
    assert_problem(response, "method-not-allowed")
    assert entry.method in response.headers["allow"]


# Request ids (§1.4.3; REQ-B1-04)


def test_the_request_id_is_minted_never_derived_and_joins_header_problem_and_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    headers = {"traceparent": f"00-{trace}-00f067aa0ba902b7-01", "Episteme-Request-Id": "f" * 32}
    with caplog.at_level(logging.INFO, logger="es.api"):
        response = client().get("/v1/versions?bad=1", headers=headers)
    minted = response.headers["episteme-request-id"]
    assert HEX32.fullmatch(minted) and minted not in {trace, "f" * 32}
    assert assert_problem(response, "invalid-request")["request_id"] == minted
    lines = [r for r in caplog.records if r.name == "es.api" and "/v1/versions" in r.getMessage()]
    assert [r.request_id for r in lines] == [minted]  # type: ignore[attr-defined]
    assert "bad=1" not in lines[0].getMessage()  # the log line holds the path, never the query


def test_every_response_gets_its_own_id_problems_included() -> None:
    c = client()
    ids = [c.get(path).headers["episteme-request-id"] for path in ["/v1/versions", "/v1/nope", "/nope"] * 5]
    assert len(set(ids)) == len(ids)


# Versions (§1.4.4, §1.4.5; REQ-B1-06, REQ-A3-20)


def test_absent_current_and_unknown_on_the_real_version() -> None:
    c = client()
    assert c.get("/v1/versions").headers["episteme-api-version"] == VERSIONS[-1].version
    current = c.get("/v1/versions", headers={"Episteme-Api-Version": VERSIONS[-1].version})
    assert current.status_code == 200 and "deprecation" not in current.headers
    unknown = assert_problem(c.get("/v1/versions", headers={"Episteme-Api-Version": "1999-01-01"}),
                             "unsupported-api-version")  # fmt: skip
    assert unknown["supported_versions"] == [VERSIONS[-1].version]


def test_n_minus_1_deprecated_and_retired_on_the_fixture_version() -> None:
    c = client(fixture_app(versions=FIXTURE_VERSIONS))
    deprecated = c.get("/v1/versions", headers={"Episteme-Api-Version": "2026-06-01"})
    assert deprecated.status_code == 200
    assert deprecated.headers["episteme-api-version"] == "2026-06-01"
    assert deprecated.headers["deprecation"].startswith("@")
    assert deprecated.headers["sunset"].endswith("GMT") and 'rel="deprecation"' in deprecated.headers["link"]
    retired = c.get("/v1/versions", headers={"Episteme-Api-Version": "2025-01-10"})
    body = assert_problem(retired, "api-version-retired")
    assert body["supported_versions"] == ["2026-06-01", "2026-11-20"]
    assert retired.headers["episteme-api-version"] == "2026-11-20"  # failed before it resolved: the current one


def test_a_request_that_fails_before_its_version_resolves_is_answered_under_the_current_one() -> None:
    c = client(fixture_app(versions=FIXTURE_VERSIONS))
    response = c.get("/v1/nope", headers={"Episteme-Api-Version": "2026-06-01"})
    assert assert_problem(response, "not-found")["api_version"] == "2026-11-20"
    assert "deprecation" not in response.headers


@pytest.mark.parametrize("versions", [VERSIONS, FIXTURE_VERSIONS], ids=["real", "fixture"])
def test_ep_16_lists_every_version(versions: Any) -> None:
    body = client(create_app(clock=FakeClock(NOW), versions=versions)).get("/v1/versions").json()
    assert body["data"]["current"] == versions[-1].version
    assert [v["version"] for v in body["data"]["versions"]] == [v.version for v in versions]
    retired = body["data"]["versions"][0]
    assert set(retired) == {"version", "released_on", "deprecated_on", "sunset_on", "notes"}
    if versions is FIXTURE_VERSIONS:
        assert (retired["deprecated_on"], retired["sunset_on"]) == ("2025-03-01", "2025-09-01")


# The application's refusals of §1.3.1 (REQ-B1-12), with boundary tests


def _monitors_url(length: int) -> str:
    base = "/v1/monitors?sources="
    return base + "a" * (length - len(base))


def test_the_limits_are_section_1_3_1s() -> None:
    assert (MAX_URL_BYTES, MAX_BODY_BYTES) == (4096, 16384)  # the boundary tests below run at these values


def test_url_length_boundary() -> None:
    c = client(fixture_app())
    assert c.post(_monitors_url(MAX_URL_BYTES), content=GOOD_BODY, headers=JSON).status_code == 201
    over = c.post(_monitors_url(MAX_URL_BYTES + 1), content=GOOD_BODY, headers=JSON)
    assert assert_problem(over, "invalid-request")["invalid_params"] == []


def test_body_size_boundary() -> None:
    c = client(fixture_app())
    at_limit = GOOD_BODY + b" " * (MAX_BODY_BYTES - len(GOOD_BODY))
    assert c.post("/v1/monitors", content=at_limit, headers=JSON).status_code == 201
    assert_problem(c.post("/v1/monitors", content=at_limit + b" ", headers=JSON), "payload-too-large")


def _asgi(app: Any, headers: list[tuple[bytes, bytes]], chunks: list[bytes]) -> tuple[int, bytes]:
    scope = {
        "type": "http", "http_version": "1.1", "method": "POST", "path": "/v1/monitors", "raw_path": b"/v1/monitors",
        "query_string": b"", "headers": headers, "scheme": "http", "server": ("test", 80), "client": None,
    }  # fmt: skip
    pending = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1} for i, c in enumerate(chunks)]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return pending.pop(0) if pending else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


def test_a_declared_length_or_a_streamed_body_over_16_kib_is_413() -> None:
    app = fixture_app()
    status, _ = _asgi(app, [(b"content-type", b"application/json"), (b"content-length", b"99999")], [b"{}"])
    assert status == 413
    chunk = b" " * 8192
    status, body = _asgi(app, [(b"content-type", b"application/json")], [chunk, chunk, b"  "])
    assert status == 413 and b"payload-too-large" in body


@pytest.mark.parametrize(
    ("content_type", "body", "ok"),
    [
        ("application/json", GOOD_BODY, True),
        ("application/json; charset=utf-8", GOOD_BODY, True),
        ("Application/JSON; Charset=UTF-8", GOOD_BODY, True),
        ("text/plain", GOOD_BODY, False),
        ("application/json; charset=latin-1", GOOD_BODY, False),
        ("application/x-www-form-urlencoded", b"name=n", False),
        ("application/json", b'{"name": "\xff"}', False),
        (None, GOOD_BODY, False),
    ],
)
def test_media_type(content_type: str | None, body: bytes, ok: bool) -> None:
    headers = {"content-type": content_type} if content_type else {}
    response = client(fixture_app()).post("/v1/monitors", content=body, headers=headers)
    if ok:
        assert response.status_code == 201
    else:
        assert_problem(response, "unsupported-media-type")


@pytest.mark.parametrize("path", ["/v1/nope", "/v1/versions/", "/v1", "/v1/documents/doc_x/y"])
def test_an_unknown_v1_path_is_404(path: str) -> None:
    assert_problem(client(fixture_app()).get(path), "not-found")


@pytest.mark.parametrize("path", ["/", "/v2/versions", "/healthz"])
def test_paths_outside_v1_pass_to_their_routes_and_an_unknown_one_is_still_a_problem(path: str) -> None:
    app = fixture_app()

    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.add_api_route("/healthz", healthz, methods=["GET"], include_in_schema=False)
    response = client(app).get(path)
    assert HEX32.fullmatch(response.headers["episteme-request-id"])
    if path == "/healthz":  # a later non-/v1 route (Parts 08 and 09) is reachable through the middleware
        assert response.status_code == 200 and response.json() == {"status": "ok"}
        return
    assert response.status_code == 404
    body = response.json()
    jsonschema.Draft202012Validator(PROBLEM_SCHEMA).validate(body)
    assert body["request_id"] == response.headers["episteme-request-id"]
    assert "episteme-api-version" not in response.headers  # not a /v1 response


@pytest.mark.parametrize(("method", "path", "allow"), [("POST", "/v1/versions", "GET"), ("GET", "/v1/monitors", "POST"),
                                                       ("HEAD", "/v1/versions", "GET")])  # fmt: skip
def test_a_method_the_path_does_not_support_is_405_with_allow(method: str, path: str, allow: str) -> None:
    response = client(fixture_app()).request(method, path)
    assert response.status_code == 405 and response.headers["allow"] == allow
    if method != "HEAD":
        assert_problem(response, "method-not-allowed")


def test_a_path_id_that_is_malformed_is_404_and_a_good_one_is_served() -> None:
    c = client(fixture_app())
    assert_problem(c.get("/v1/documents/doc_nope"), "not-found")
    good = c.get("/v1/documents/doc_01900000-0000-7000-8000-000000000000")
    assert good.status_code == 200 and good.json()["freshness"]["window_start"] == "2026-12-03T12:00:00Z"
    _data_headers_hold(fixture_entries()[2], good.headers)


def test_a_data_response_merges_notices_and_answers_its_success_status() -> None:
    response = client(fixture_app()).post("/v1/monitors", content=GOOD_BODY, headers=JSON)
    assert response.status_code == 201
    assert response.json()["notices"] == [
        {"code": "monitor-preview", "message": "Preview.", "details": {"matched_last_24h": 3}}
    ]
    assert response.headers["location"] == "/v1/monitors/mon_01900000-0000-7000-8000-000000000000"  # §1.2.2
    _data_headers_hold(fixture_entries()[1], response.headers)


# The contract-violation withholding hook and the internal error (§1.7)


def _with_handler(index: int, handler: Any) -> Any:
    from dataclasses import replace

    entries = list(fixture_entries())
    entries[index] = replace(entries[index], handler=handler)
    return fixture_app(registry=tuple(entries))


def test_a_response_that_fails_its_schema_is_withheld_not_trimmed(caplog: pytest.LogCaptureFixture) -> None:
    from es.api.envelope import SingleEnvelope
    from tests.support.api import Doc

    class Leaky(Doc):
        model_config = ConfigDict(extra="allow")

    async def leaky(ctx: Any) -> Any:
        data = Leaky.model_validate({"document_id": "doc_x", "body": "CANARY-BODY-TEXT"})
        return SingleEnvelope[Leaky](data=data, read_model_watermark=1, notices=[])

    with caplog.at_level(logging.ERROR, logger="es.api"):
        response = client(_with_handler(2, leaky)).get("/v1/documents/doc_01900000-0000-7000-8000-000000000000")
    assert_problem(response, "contract-violation")
    assert "CANARY-BODY-TEXT" not in response.text and "doc_x" not in response.text
    assert not any("CANARY" in r.getMessage() for r in caplog.records)


def test_a_document_response_without_freshness_is_withheld() -> None:
    from es.api.envelope import SingleEnvelope
    from tests.support.api import Doc

    async def stale(ctx: Any) -> Any:
        return SingleEnvelope[Doc](data=Doc(document_id="doc_x"), read_model_watermark=1, notices=[])

    response = client(_with_handler(2, stale)).get("/v1/documents/doc_01900000-0000-7000-8000-000000000000")
    assert_problem(response, "contract-violation")


def test_an_installed_response_check_withholds() -> None:
    app = fixture_app()
    app.state.es.response_checks.append(
        lambda entry, body: ["verbatim class missing"] if entry.endpoint_id == 16 else []
    )
    assert_problem(client(app).get("/v1/versions"), "contract-violation")


def test_an_unexpected_error_is_the_internal_problem() -> None:
    async def broken(ctx: Any) -> Any:
        raise KeyError("secret-looking detail")

    response = client(_with_handler(0, broken)).get("/v1/versions")
    assert_problem(response, "internal")
    assert "secret-looking" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_the_api_service_entry_builds_the_app() -> None:
    code = "import es.api, fastapi; assert isinstance(es.api.app, fastapi.FastAPI); print('ok')"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60)
    assert out.stdout.strip() == "ok"


def test_a_model_that_would_trim_a_member_withholds_instead() -> None:
    from es.api.envelope import SingleEnvelope

    class Loose(BaseModel):  # no extra="forbid": validation alone would drop `body` and send the rest
        document_id: str

    class Wider(Loose):
        body: str

    async def wider(ctx: Any) -> Any:
        freshness = Freshness(ingested_through=NOW, window_start=NOW)
        return SingleEnvelope[Wider](data=Wider(document_id="doc_x", body="CANARY-BODY-TEXT"), read_model_watermark=1,
                                     freshness=freshness, notices=[])  # fmt: skip

    from dataclasses import replace

    entries = list(fixture_entries())
    entries[2] = replace(entries[2], handler=wider, response_model=SingleEnvelope[Loose])
    response = client(fixture_app(registry=tuple(entries))).get(
        "/v1/documents/doc_01900000-0000-7000-8000-000000000000"
    )
    assert_problem(response, "contract-violation")
    assert "CANARY" not in response.text


def test_the_log_line_holds_the_route_template_never_the_clients_path(caplog: pytest.LogCaptureFixture) -> None:
    c = client(fixture_app())
    with caplog.at_level(logging.INFO, logger="es.api"):
        c.get("/v1/x%0AERROR%20ops.alert%20forged")
        c.get("/v1/documents/doc_01900000-0000-7000-8000-000000000000?q=private")
    lines = [r.getMessage() for r in caplog.records if r.name == "es.api"]
    assert not any("forged" in line or "\n" in line or "private" in line for line in lines)
    assert lines[0].startswith("GET - 404 -")
    assert lines[1].startswith("GET /v1/documents/{document_id} 400 EP-02")  # `q` is unknown there: refused


def test_a_client_that_disconnects_mid_body_gets_no_answer_and_nothing_runs() -> None:
    import asyncio

    app = fixture_app()
    scope = {
        "type": "http", "http_version": "1.1", "method": "POST", "path": "/v1/monitors", "raw_path": b"/v1/monitors",
        "query_string": b"", "headers": [(b"content-type", b"application/json")], "scheme": "http",
        "server": ("test", 80), "client": None,
    }  # fmt: skip
    pending: list[dict[str, Any]] = [{"type": "http.request", "body": b'{"name":', "more_body": True},
                                     {"type": "http.disconnect"}]  # fmt: skip
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return pending.pop(0)

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(dict(message))

    asyncio.run(app(scope, receive, send))
    assert sent == []


def test_a_repeated_json_member_or_a_control_character_anywhere_is_400() -> None:
    c = client(fixture_app())
    twice = c.post("/v1/monitors", content=b'{"name": "a", "name": "b", "query": {}}', headers=JSON)
    assert assert_problem(twice, "invalid-request")["invalid_params"] == [
        {"name": "body", "reason": "a member appears twice"}
    ]
    for body in (b'{"name": "n", "query": {"q": "a\\u0007b"}}', b'{"name": "n\\n", "query": {}}'):
        params = assert_problem(c.post("/v1/monitors", content=body, headers=JSON), "invalid-request")["invalid_params"]
        assert [p["reason"] for p in params] == ["control characters are not allowed"]


def test_a_version_table_that_breaks_the_policy_does_not_start() -> None:
    from dataclasses import replace

    short = replace(FIXTURE_VERSIONS[1], sunset_on=FIXTURE_VERSIONS[1].released_on)
    with pytest.raises(RuntimeError, match="fewer than 180 days"):
        create_app(clock=FakeClock(NOW), versions=(short, FIXTURE_VERSIONS[2]))
