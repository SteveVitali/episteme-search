"""Shared helpers for the API tests: the Problem schema check, a fixture-only version table and fixture-only registry
entries (a POST with a body, a document-carrying GET), so the framework's rules can be driven before the endpoints that
need them exist. Fixture entries never enter ``es.api.registry.REGISTRY``.

``client()`` is §11.5.1 row 2: every response the API tests receive is validated against the application's own
OpenAPI document (JSON Schema 2020-12): a success against its operation's schema for that status, an error against the
shared Problem."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Any

import jsonschema
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

from es.api.app import create_app
from es.api.envelope import EnvelopeKind, Freshness, SingleEnvelope
from es.api.problems import PROBLEM_TYPE_PREFIX, PROBLEMS, Problem
from es.api.registry import REGISTRY, EndpointClass, EndpointEntry, Metering, Quota, Scope
from es.api.routes.versions import ENTRY as EP_16
from es.api.strict import EndpointRequest, StrictModel, TypedId
from es.api.versioning import VERSIONS, ApiVersion
from es.api.wire import NEVER, USER
from es.clock import FakeClock
from es.ids import IdPrefix
from es.shell.admission import AdmissionContext

PROBLEM_SCHEMA = Problem.model_json_schema()
NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)  # synthetic: after the real table's only version

# A fixture-only table (REQ-B1-06: "one fixture-only older version"): retired, deprecated N-1, current.
FIXTURE_VERSIONS = (
    ApiVersion("2025-01-10", date(2025, 1, 10), date(2025, 3, 1), date(2025, 9, 1), "Retired."),
    ApiVersion("2026-06-01", date(2026, 6, 1), date(2026, 11, 1), date(2027, 6, 1), "Deprecated."),
    ApiVersion("2026-11-20", date(2026, 11, 20), notes="Current."),
)


HEX32 = re.compile(r"^[0-9a-f]{32}$")


def data_headers_hold(entry: EndpointEntry, headers: Any) -> None:
    """§1.4.2 on a success: a minted id, a served version, the cache and vary rules, no CORS header."""
    assert HEX32.fullmatch(headers["episteme-request-id"])
    assert headers["episteme-api-version"] in {v.version for v in VERSIONS}
    public = entry.scope is None
    assert headers["cache-control"] == ("public, max-age=300" if public else "no-store")
    # A data response varies by key (§1.4.2); a cacheable public one by the version header it was served under.
    assert headers["vary"] == ("Episteme-Api-Version" if public else "Authorization")
    assert not [k for k in headers if k.lower().startswith("access-control-")]


def assert_problem(response: Any, slug: str, status: int | None = None) -> dict[str, Any]:
    """The test client's response is the slug's problem document, valid against the Problem schema (JSON Schema
    2020-12)."""
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    jsonschema.Draft202012Validator(PROBLEM_SCHEMA).validate(body)
    assert body["type"] == PROBLEM_TYPE_PREFIX + slug
    assert body["status"] == response.status_code == (status or PROBLEMS[slug].status)
    assert body["request_id"] == response.headers["episteme-request-id"]
    assert body["api_version"] == response.headers["episteme-api-version"]
    assert set(body) - set(Problem.model_fields) <= PROBLEMS[slug].extensions
    return body


class MonitorBody(StrictModel):
    name: str = Field(min_length=1, max_length=10)
    query: dict[str, Any]
    limit: int = Field(default=5, ge=1, le=25)


class MonitorQuery(StrictModel):
    sources: list[str] = Field(default_factory=list)
    first: int = Field(default=10, ge=1, le=25)


class CreateRequest(EndpointRequest):
    query: MonitorQuery = MonitorQuery()
    body: MonitorBody


class Created(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(json_schema_extra=USER)


async def _create(ctx: AdmissionContext) -> SingleEnvelope[Created]:
    ctx.response_headers["Location"] = "/v1/monitors/mon_01900000-0000-7000-8000-000000000000"
    ctx.notices.add("monitor-preview", "Preview.", details={"matched_last_24h": 1})
    ctx.notices.add("monitor-preview", "Preview.", details={"matched_last_24h": 2})
    parsed: Any = ctx.parsed
    return SingleEnvelope[Created](
        data=Created(name=parsed.body.name), read_model_watermark=7, notices=ctx.notices.as_list()
    )


class DocPath(StrictModel):
    document_id: TypedId(IdPrefix.DOCUMENT)  # type: ignore[valid-type]


class DocRequest(EndpointRequest):
    path: DocPath


class Doc(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(json_schema_extra=NEVER)


async def _doc(ctx: AdmissionContext) -> SingleEnvelope[Doc]:
    freshness = Freshness(ingested_through=NOW, window_start=NOW)
    parsed: Any = ctx.parsed
    doc = Doc(document_id=f"doc_{parsed.path.document_id}")
    return SingleEnvelope[Doc](data=doc, read_model_watermark=3, freshness=freshness, notices=[])


def fixture_entries() -> tuple[EndpointEntry, ...]:
    """EP-16, a POST with a body (shaped as EP-08) and a document read (shaped as EP-02): fixture-only."""
    create = EndpointEntry(
        8, "POST", "/v1/monitors", 201, Scope.WRITE_MONITORS,
        (Metering("default", Quota.READ_DAILY, EndpointClass.LIVE_READ),), None, True,
        CreateRequest, SingleEnvelope[Created], _create, EnvelopeKind.SINGLE,
    )  # fmt: skip
    read = EndpointEntry(
        2, "GET", "/v1/documents/{document_id}", 200, Scope.READ_DOCUMENTS,
        (Metering("default", Quota.READ_DAILY, EndpointClass.LIVE_READ),), None, False,
        DocRequest, SingleEnvelope[Doc], _doc, EnvelopeKind.SINGLE, carries_documents=True,
    )  # fmt: skip
    return (EP_16, create, read)


def fixture_app(**kwargs: Any) -> FastAPI:
    kwargs.setdefault("clock", FakeClock(NOW))
    kwargs.setdefault("registry", fixture_entries())
    return create_app(**kwargs)


def _every_error_is_a_problem(response: Any) -> None:
    """§11.5.1 row 2's error leg, on every response the API tests receive: a non-2xx body is a valid problem whose
    ``request_id`` is the response's id (a HEAD response has no body)."""
    if response.status_code < 400 or response.request.method == "HEAD":
        return
    response.read()
    body = response.json()
    jsonschema.Draft202012Validator(PROBLEM_SCHEMA).validate(body)
    assert body["request_id"] == response.headers["episteme-request-id"]


def contract_violations(
    document: dict[str, Any], method: str, path: str, *, status: int, media: str, body: Any
) -> list[str]:
    """§11.5.1 row 2: how a response breaks the document. ``path`` is the operation's template. A status the operation
    does not declare (exactly or as ``4XX``/``5XX``), a media type it does not list, and a body that fails the schema
    (an undeclared, missing or retyped member) are each a violation."""
    operation = document.get("paths", {}).get(path, {}).get(method.lower())
    if operation is None:
        return [f"no operation {method} {path}"]
    responses = operation["responses"]
    response = responses.get(str(status)) or responses.get(f"{str(status)[0]}XX") or responses.get("default")
    if response is None:
        return [f"{method} {path}: status {status} is not declared"]
    while "$ref" in response:
        response = document["components"]["responses"][response["$ref"].rsplit("/", 1)[-1]]
    content = response.get("content", {})
    if media not in content:
        return [f"{method} {path} {status}: media type {media!r} is not declared"]
    root = {**content[media]["schema"], "components": document["components"]}
    validator = jsonschema.Draft202012Validator(root)
    return [f"{method} {path} {status}: {e.message} at {list(e.absolute_path)}" for e in validator.iter_errors(body)]


def _against_the_contract(app: FastAPI) -> Any:
    """Row 2 on every ``/v1`` response the client receives for a registered operation."""
    state = app.state.es

    def check(response: Any) -> None:
        request = response.request
        if request.method == "HEAD" or response.status_code == 204:
            return
        matched = next((e for p, e in state.matchers if p.match(request.url.path) and e.method == request.method), None)
        if matched is None:
            return  # an unknown path or method: the problem leg (above) covers it
        response.read()
        media = response.headers.get("content-type", "").split(";")[0].strip()
        found = contract_violations(app.openapi(), request.method, matched.path, status=response.status_code,
                                    media=media, body=response.json())  # fmt: skip
        assert found == [], found

    return check


def client(app: FastAPI | None = None) -> TestClient:
    app = app or create_app(clock=FakeClock(NOW))
    c = TestClient(app, raise_server_exceptions=False)
    c.event_hooks = {"request": [], "response": [_every_error_is_a_problem, _against_the_contract(app)]}
    return c


def registered() -> tuple[EndpointEntry, ...]:
    """The production registry, as the registry-driven tests iterate it (later entries inherit the tests)."""
    return REGISTRY


def url(entry: EndpointEntry) -> str:
    """A concrete URL for ``entry``: each path parameter filled with a well-formed id of its kind."""
    path = entry.path
    for name, prefix in (("document_id", "doc"), ("monitor_id", "mon")):
        path = path.replace("{" + name + "}", f"{prefix}_01900000-0000-7000-8000-000000000000")
    return path
