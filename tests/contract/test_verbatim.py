"""§11.5.1 row 4, its declaration half (Part 01 §1.9.3; REQ-E1-07): every response field declares exactly one verbatim
class. The body, float-array and image-URL cases of the row are M1.3's, with the display projection
(``test_display.py``).
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from es.api.app import create_app
from es.api.openapi import document_violations, response_fields
from es.api.wire import VERBATIM, Verbatim
from tests.support.api import fixture_app, fixture_entries


@pytest.mark.parametrize("app", [create_app, fixture_app], ids=["production", "fixture"])
def test_every_response_field_declares_exactly_one_class(app: Any) -> None:
    fields = list(response_fields(app().openapi()))
    assert fields  # the walk reaches the members (envelopes, problems, data)
    classes = {member.get(VERBATIM) for _, _, member in fields}
    assert classes <= {v.value for v in Verbatim}


def test_the_walk_covers_success_and_problem_members_once() -> None:
    owners = {(owner, name) for owner, name, _ in response_fields(create_app().openapi())}
    assert ("Problem", "instance") in owners and ("InvalidParam", "name") in owners
    assert ("VersionItem", "released_on") in owners and ("OpenApiDocument", "paths") in owners
    listed = [(owner, name) for owner, name, _ in response_fields(create_app().openapi())]
    assert len(listed) == len(set(listed))


def test_the_classes_follow_the_field_catalog() -> None:
    """§1.9.4: problem text and server members are ``never``; text the caller sent back (the request path, an unknown
    parameter's name) is ``user``."""
    by_member = {(o, n): m[VERBATIM] for o, n, m in response_fields(create_app().openapi())}
    assert by_member[("Problem", "detail")] == by_member[("Problem", "type")] == "never"
    assert by_member[("Problem", "instance")] == by_member[("InvalidParam", "name")] == "user"
    assert by_member[("InvalidParam", "reason")] == "never"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "no x-episteme-verbatim"),
        (["never", "metadata"], "must be exactly one class"),
        ("verbatim", "is not a class of §1.9.3"),
    ],
)
def test_a_field_without_exactly_one_class_fails(value: Any, expected: str) -> None:
    doc = copy.deepcopy(fixture_app().openapi())
    member = doc["components"]["schemas"]["Doc"]["properties"]["document_id"]
    if value is None:
        member.pop(VERBATIM)
    else:
        member[VERBATIM] = value
    found = document_violations(doc, fixture_entries())
    assert any(f.startswith("Doc.document_id") and expected in f for f in found), found
