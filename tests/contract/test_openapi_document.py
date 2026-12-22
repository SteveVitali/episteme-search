"""The OpenAPI document of Part 01 §1.4.6 served by EP-17, and its lint (REQ-B1-14, REQ-B1-10; §11.5.1).

The production document, fetched from ``/v1/openapi.json``, passes the structural validator, the extension and
registry-coverage lint and the timestamp rules; each rule fails on a planted break of a copy of it. The planted copies
are built from the fixture registry too, whose document-carrying entry has ``freshness`` (two timestamps).
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field, create_model

from es.api.app import create_app
from es.api.envelope import SingleEnvelope
from es.api.openapi import document_violations, structural_violations
from es.api.registry import REGISTRY
from es.api.wire import NEVER, CrawlTime, DateOnly, ServiceTime
from tests.support.api import client, fixture_app, fixture_entries, rest_registered

Doc = dict[str, Any]


def _served() -> Doc:
    response = client().get("/v1/openapi.json")
    assert response.status_code == 200
    body: Doc = response.json()
    return body


def test_the_served_document_is_the_contract() -> None:
    doc = _served()
    assert doc == create_app().openapi()
    assert doc["openapi"].startswith("3.1.") and doc["info"]["version"] == create_app().version
    assert structural_violations(doc) == []
    assert document_violations(doc, REGISTRY) == []
    # a model's docstring is for the code's readers: no component schema publishes one
    assert not [n for n, s in doc["components"]["schemas"].items() if "description" in s]


def test_every_operation_carries_the_registry_members_bearer_and_problem_errors() -> None:
    doc = create_app().openapi()
    assert doc["components"]["securitySchemes"]["bearer"] == {
        "type": "http", "scheme": "bearer", "description": "An esk_ API key.",
    }  # fmt: skip
    for entry in rest_registered():
        operation = doc["paths"][entry.path][entry.method.lower()]
        assert operation["security"] == ([] if entry.public else [{"bearer": []}])
        problem_ref = {"$ref": "#/components/responses/Problem"}
        assert operation["responses"]["4XX"] == operation["responses"]["5XX"] == problem_ref
    problem = doc["components"]["responses"]["Problem"]["content"]
    assert problem == {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}}


def test_the_ask_stream_is_a_list_of_its_named_events() -> None:
    """§1.11.3, M3.6: each event with the schema of its ``data``; ``done`` holds the JSON answer and ``error`` a
    problem. An entry without a stream answers in JSON alone."""
    doc = create_app().openapi()
    schemas = doc["components"]["schemas"]
    for entry in rest_registered():
        operation = doc["paths"][entry.path][entry.method.lower()]
        success = operation["responses"][str(entry.success_status)].get("content", {})  # a 204 has none (EP-12)
        assert ("text/event-stream" in success) is (entry.endpoint_id == 6), entry.ep_id
    content = doc["paths"]["/v1/ask"]["post"]["responses"]["200"]["content"]
    listed = content["text/event-stream"]["schema"]["items"]["oneOf"]
    events = {}
    for ref in listed:
        event = schemas[ref["$ref"].rsplit("/", 1)[-1]]
        assert event["required"] == ["id", "event", "data"] and event["additionalProperties"] is False
        events[event["properties"]["event"]["const"]] = event["properties"]["data"]["$ref"].rsplit("/", 1)[-1]
    assert events == {
        "turn": "AskTurnEvent", "documents": "AskDocumentsEvent", "sentence": "AskSentenceEvent",
        "refusal": "AskRefusal", "done": content["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1],
        "error": "Problem",
    }  # fmt: skip


def _fixture_doc() -> Doc:
    return copy.deepcopy(fixture_app().openapi())


def _freshness(doc: Doc) -> Doc:
    members: Doc = doc["components"]["schemas"]["Freshness"]["properties"]
    return members


def _drop(key: str) -> Callable[[Doc], None]:
    return lambda d: d["paths"]["/v1/versions"]["get"].pop(key)


PLANTED: list[tuple[str, Callable[[Doc], None], str]] = [
    ("structure: an unresolvable reference", lambda d: d["paths"]["/v1/versions"]["get"]["responses"]["200"]
     ["content"]["application/json"].update(schema={"$ref": "#/components/schemas/Nowhere"}), "unresolvable $ref"),
    ("structure: a schema that is not JSON Schema", lambda d: d["components"]["schemas"]["VersionItem"]
     .update(type=5), "not a JSON Schema 2020-12 schema"),
    ("structure: a duplicate operation id", lambda d: d["paths"]["/v1/monitors"]["post"]
     .update(operationId="ep_16"), "operationId ep_16 is used twice"),
    ("structure: no responses", lambda d: d["paths"]["/v1/versions"]["get"].update(responses={}), "no responses"),
    ("structure: openapi 3.0", lambda d: d.update(openapi="3.0.3"), "not 3.1.x"),
    ("extension: no scope", _drop("x-episteme-scope"), "x-episteme-scope is None"),
    ("extension: no quota", _drop("x-episteme-quota"), "x-episteme-quota is None"),
    ("extension: another class", lambda d: d["paths"]["/v1/versions"]["get"]
     .update({"x-episteme-endpoint-class": "live_read"}), "x-episteme-endpoint-class is 'live_read'"),
    ("extension: no security", _drop("security"), "security is not none (public)"),
    ("coverage: an entry without its operation", lambda d: d["paths"].pop("/v1/monitors"),
     "EP-08: no operation POST /v1/monitors"),
    ("coverage: an operation outside the registry", lambda d: d["paths"].update(
        {"/v1/rogue": copy.deepcopy(d["paths"]["/v1/versions"])}), "GET /v1/rogue: an operation outside the registry"),
    ("errors: an error that is not a problem", lambda d: d["paths"]["/v1/versions"]["get"]["responses"]
     .update({"404": {"description": "x", "content": {"application/json": {"schema": {}}}}}),
     "404: an error that is not the shared Problem"),
    ("errors: none declared", lambda d: d["paths"]["/v1/versions"]["get"]["responses"].pop("4XX"),
     "errors (4XX, 5XX) are not declared"),
    ("verbatim: a member without a class", lambda d: _freshness(d)["window_start"].pop("x-episteme-verbatim"),
     "Freshness.window_start: no x-episteme-verbatim"),
    ("timestamp: a date-time without a clock", lambda d: _freshness(d)["ingested_through"].pop("x-episteme-clock"),
     "Freshness.ingested_through: a date-time without x-episteme-clock"),
    ("timestamp: a name outside *_at and the exceptions", lambda d: _freshness(d).update(
        window_begins=_freshness(d).pop("window_start")), "window_begins: a timestamp named outside *_at"),
    ("timestamp: an *_at that is not a date-time", lambda d: _freshness(d).update(
        checked_at={"type": "string", "x-episteme-verbatim": "never"}), "checked_at: named as a timestamp"),
    ("timestamp: a clock §1.5.2 does not give the name", lambda d: _freshness(d)["window_start"].update(
        {"x-episteme-clock": "service"}), "window_start: clock 'service', but §1.5.2 gives ['window']"),
    ("timestamp: an unknown clock", lambda d: _freshness(d)["window_start"].update(
        {"x-episteme-clock": "wall"}), "is not a clock of §1.5.2"),
    ("timestamp: not the Z form", lambda d: _freshness(d)["window_start"].pop("pattern"), "not in §1.5.2's form"),
    ("timestamp: a clock on a member that is no date-time", lambda d: _freshness(d).update(
        note={"type": "string", "x-episteme-verbatim": "never", "x-episteme-clock": "service"}),
     "Freshness.note: x-episteme-clock on a member that is not a date-time"),
    ("open set: on a member that is no enum", lambda d: _freshness(d)["window_start"].update(
        {"x-episteme-open-set": True}), "x-episteme-open-set is `true` on an enum only"),
]  # fmt: skip


@pytest.mark.parametrize(("change", "expected"), [(c, e) for _, c, e in PLANTED], ids=[n for n, _, _ in PLANTED])
def test_each_rule_fails_on_its_planted_break(change: Callable[[Doc], None], expected: str) -> None:
    doc = _fixture_doc()
    assert document_violations(doc, fixture_entries()) == []
    change(doc)
    found = document_violations(doc, fixture_entries())
    assert any(expected in line for line in found), found


def _with_model(model: type[BaseModel]) -> tuple[Any, ...]:
    """The fixture registry with the document read (EP-02's shape) answering ``model`` as its data."""
    entries = list(fixture_entries())
    entries[2] = replace(entries[2], response_model=SingleEnvelope[model])  # type: ignore[valid-type]
    return tuple(entries)


@pytest.mark.parametrize(
    ("annotation", "name", "expected"),
    [
        (datetime, "created_at", "created_at: a date-time without x-episteme-clock"),
        (ServiceTime, "created", "created: a timestamp named outside *_at and the five exceptions"),
        (str, "created_at", "created_at: named as a timestamp but not a date-time"),
        (DateOnly, "created", "created: date-only members, and only they, are named *_on"),
        (ServiceTime, "created_at", None),
        (ServiceTime, "grace_until", None),
        (DateOnly, "created_on", None),
        (list[datetime], "sightings", "Stamped.sightings[]: a date-time without x-episteme-clock"),
        (dict[str, datetime], "stamps", "Stamped.stamps{}: a date-time without x-episteme-clock"),
        (list[datetime] | None, "sightings", "Stamped.sightings[]: a date-time without x-episteme-clock"),
        (list[ServiceTime], "sightings", None),
        (CrawlTime, "last_used_at", "last_used_at: clock 'crawl', but §1.5.2 gives ['service']"),
        (ServiceTime, "last_used_at", None),
    ],
)
def test_a_model_breaking_the_timestamp_rules_does_not_start(annotation: Any, name: str, expected: str | None) -> None:
    """REQ-B1-10 at the model: a plain ``datetime`` has no clock and not the ``Z`` form, at any depth (a list's items, a
    map's values); a clocked timestamp is named ``*_at`` or one of the five exceptions, and ``last_*_at`` is the service
    clock; a date-only member is ``*_on``."""
    fields: Any = {
        "document_id": (str, Field(json_schema_extra=NEVER)),
        name: (annotation, Field(json_schema_extra=NEVER)),
    }
    model = create_model("Stamped", __config__=ConfigDict(extra="forbid"), **fields)
    if expected is None:
        fixture_app(registry=_with_model(model))
        return
    with pytest.raises(RuntimeError, match="the OpenAPI document breaks its rules") as raised:
        fixture_app(registry=_with_model(model))
    assert expected in str(raised.value)


def test_a_response_model_member_without_a_class_does_not_start() -> None:
    """§11.5.1 row 4 at start-up: the application refuses a response model whose member declares no class."""

    class Undeclared(BaseModel):
        model_config = ConfigDict(extra="forbid")
        document_id: str

    with pytest.raises(RuntimeError, match=r"Undeclared\.document_id: no x-episteme-verbatim"):
        fixture_app(registry=_with_model(Undeclared))
