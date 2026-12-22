"""§11.5.1 row 2 (REQ-E1-07): every response the API tests receive is validated against the application's own OpenAPI
document (JSON Schema 2020-12): a success against its operation's schema for that status, an error against the shared
Problem. ``tests.support.api.client()`` runs the check on every response; these tests drive every registered endpoint
through it and show that each kind of break fails it.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import pytest

from es.api.app import create_app
from es.api.registry import EndpointEntry
from tests.support.api import client, contract_violations, db_app, rest_registered, url, valid_body, valid_params
from tests.support.database import Database


@pytest.mark.parametrize("entry", rest_registered(), ids=lambda e: e.ep_id)
def test_every_registered_endpoint_answers_inside_its_contract(entry: EndpointEntry, db: Database) -> None:
    c = client(db_app(db.dsn))  # the response hook validates each response against the document
    params, body = valid_params(entry), valid_body(entry)
    assert c.request(entry.method, url(entry), params=params, json=body).status_code == entry.success_status
    assert c.request(entry.method, url(entry), params={**params, "unknown": "1"}, json=body).status_code == 400
    assert c.request(entry.method, url(entry), params=params, json=body,
                     headers={"Episteme-Api-Version": "1999-01-01"}).status_code == 400  # fmt: skip


def _versions_body() -> dict[str, Any]:
    body: dict[str, Any] = client().get("/v1/versions").json()
    return body


def _item(body: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = body["data"]["versions"][0]
    return item


BREAKS: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("an undeclared field", lambda b: _item(b).update(body="text"), "Additional properties are not allowed"),
    ("a missing field", lambda b: _item(b).pop("notes"), "'notes' is a required property"),
    ("a retyped field", lambda b: _item(b).update(notes=7), "7 is not of type 'string'"),
    ("a null where none is allowed", lambda b: _item(b).update(released_on=None), "None is not of type 'string'"),
    ("a date not in its form", lambda b: _item(b).update(released_on="3 Dec 2026"), "does not match"),
]


@pytest.mark.parametrize(("change", "expected"), [(c, e) for _, c, e in BREAKS], ids=[n for n, _, _ in BREAKS])
def test_a_response_that_breaks_its_schema_fails(change: Callable[[dict[str, Any]], None], expected: str) -> None:
    doc = create_app().openapi()
    body = _versions_body()
    assert contract_violations(doc, "GET", "/v1/versions", status=200, media="application/json", body=body) == []
    broken = copy.deepcopy(body)
    change(broken)
    found = contract_violations(doc, "GET", "/v1/versions", status=200, media="application/json", body=broken)
    assert any(expected in line for line in found), found


def test_an_undeclared_status_or_media_type_and_a_bad_problem_fail() -> None:
    doc = create_app().openapi()
    body = _versions_body()
    assert contract_violations(doc, "GET", "/v1/versions", status=201, media="application/json", body=body) == [
        "GET /v1/versions: status 201 is not declared"
    ]
    assert contract_violations(doc, "GET", "/v1/versions", status=200, media="text/html", body=body) == [
        "GET /v1/versions 200: media type 'text/html' is not declared"
    ]
    problem = client().get("/v1/versions", params={"x": "1"}).json()
    media = "application/problem+json"
    assert contract_violations(doc, "GET", "/v1/versions", status=400, media=media, body=problem) == []
    assert contract_violations(doc, "GET", "/v1/versions", status=400, media="application/json", body=problem)
    extra = {**problem, "stack": "trace"}  # a problem carries only §1.7's members
    assert contract_violations(doc, "GET", "/v1/versions", status=400, media=media, body=extra)
    assert contract_violations(doc, "GET", "/v1/nowhere", status=200, media=media, body={}) == [
        "no operation GET /v1/nowhere"
    ]


def test_every_problem_extension_is_declared_with_its_slug_s_members() -> None:
    """The Problem schema declares each slug's extension members (§1.7), so row 2 catches an undeclared one."""
    from es.api.problems import PROBLEMS

    schema = create_app().openapi()["components"]["schemas"]["Problem"]
    declared = set(schema["properties"]) - {
        "type",
        "title",
        "status",
        "detail",
        "instance",
        "request_id",
        "api_version",
    }
    assert declared == set().union(*(p.extensions for p in PROBLEMS.values()))
    assert set(schema["required"]) == {"type", "title", "status", "detail", "instance", "request_id", "api_version"}
    assert schema["additionalProperties"] is False
    assert schema["properties"]["quota_reset"]["x-episteme-clock"] == "service"
    assert schema["properties"]["reason"]["x-episteme-open-set"] is True


def test_the_client_hook_fails_a_response_its_document_does_not_describe() -> None:
    """Row 2 is live on every test client: a document that no longer declares a member the app sends fails the test
    that receives the response."""
    app = create_app()
    doc = copy.deepcopy(app.openapi())
    doc["components"]["schemas"]["VersionItem"]["properties"].pop("notes")
    doc["components"]["schemas"]["VersionItem"]["required"].remove("notes")
    app.openapi_schema = doc
    with pytest.raises(AssertionError, match="Additional properties are not allowed"):
        client(app).get("/v1/versions")
