"""The display projection's pure parts (spec Part 02 §2.1, §2.3; Part 01 §1.9; REQ-B1-16, REQ-B2-06; M1.3 AC-5):
§2.3's blurb function over the switch, the off switches, the directives and the cap; the response check that
withholds a blurb the request did not allow; and the models' one class per member."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from es.api.projection import (
    BLURB_CAP_MAX,
    ELLIPSIS,
    OFF,
    DisplayPolicy,
    Document,
    DocumentCard,
    _policy_read,
    blurb,
    display_check,
)
from es.api.wire import VERBATIM, Verbatim

ON = DisplayPolicy(display_publisher_description=True, blurb_cap_chars=300)
DESC = "The town council approved a plan to repair the old footbridge after a long public hearing on Tuesday evening."


def shown(description: str | None = DESC, *, cfg: DisplayPolicy = ON, **kw: Any) -> str | None:
    args = {"blurb_off": False, "blurb_allowed": True, "blurb_max_chars": None} | kw
    return blurb(description, cfg=cfg, **args)


def test_the_switch_off_shows_nothing_whatever_else_holds() -> None:
    assert shown(cfg=OFF) is None
    assert shown(cfg=DisplayPolicy(False, 300), blurb_max_chars=500) is None


@pytest.mark.parametrize(
    "kw",
    [
        {"blurb_off": True},  # the outlet's off switch
        {"blurb_allowed": False},  # a blurb_off suppression on the document
        {"blurb_max_chars": 0},  # nosnippet or max-snippet:0
    ],
)
def test_each_off_switch_and_nosnippet_shows_nothing_with_the_switch_on(kw: dict[str, Any]) -> None:
    assert shown(**kw) is None


def test_no_description_and_a_zero_cap_show_nothing() -> None:
    assert shown(None) is None and shown("   ") is None
    assert shown(cfg=DisplayPolicy(True, 0)) is None


def test_a_description_within_the_cap_is_shown_whole() -> None:
    assert shown() == DESC
    assert shown(blurb_max_chars=len(DESC)) == DESC


@pytest.mark.parametrize(
    ("cap", "snippet", "expected"),
    [
        (300, 40, "The town council approved a plan to…"),  # max-snippet:N wins below the cap
        (25, None, "The town council…"),  # the configured cap
        (300, 25, "The town council…"),
        (40, 300, "The town council approved a plan to…"),  # the smaller of the two
    ],
)
def test_the_cut_is_the_smaller_limit_at_a_word_boundary_with_the_ellipsis_inside(
    cap: int, snippet: int | None, expected: str
) -> None:
    text = shown(cfg=DisplayPolicy(True, cap), blurb_max_chars=snippet)
    assert text == expected
    assert len(text) <= min(cap, snippet or cap) and text.endswith(ELLIPSIS)


@pytest.mark.parametrize(
    ("cap", "expected"), [(8, "abc def…"), (9, "abc def…"), (10, "abc def…"), (12, "abc def ghi…")]
)
def test_a_cut_at_the_start_of_a_word_keeps_every_whole_word_before_it(cap: int, expected: str) -> None:
    """A larger cap never gives a shorter blurb: a cut that lands on a word's first letter drops only that word."""
    assert shown("abc def ghi jkl", cfg=DisplayPolicy(True, cap)) == expected


def test_a_cut_inside_the_first_word_leaves_nothing() -> None:
    assert shown("Supercalifragilistic expialidocious", cfg=DisplayPolicy(True, 6)) is None
    assert shown(DESC, cfg=DisplayPolicy(True, 1)) is None  # no room beside the ellipsis


def test_the_cap_never_exceeds_300() -> None:
    long = " ".join(["word"] * 120)
    text = shown(long, cfg=DisplayPolicy(True, 999))
    assert text is not None and len(text) <= BLURB_CAP_MAX


def _card(**changes: Any) -> dict[str, Any]:
    card = {
        "document_id": "doc_x", "title": "T", "publisher_blurb": None, "summary": None,
        "summary_status": "not_generated", "rights": {"ai_input": "allow"},
    }  # fmt: skip
    return card | changes


def _check(body: dict[str, Any], policy: DisplayPolicy | None) -> list[str]:
    token = _policy_read.set(policy)
    try:
        return display_check(None, body)
    finally:
        _policy_read.reset(token)


@pytest.mark.parametrize("policy", [None, OFF, DisplayPolicy(False, 300)])
def test_a_blurb_the_request_did_not_read_as_allowed_is_withheld(policy: DisplayPolicy | None) -> None:
    body = {"data": {"documents": [_card(), _card(publisher_blurb="A")]}}
    assert _check(body, policy) == ["display: .data.documents[1].publisher_blurb is set while the switch is off"]


def test_a_blurb_over_the_cap_read_is_withheld_and_one_within_passes() -> None:
    assert _check({"data": _card(publisher_blurb="abcdef")}, DisplayPolicy(True, 5)) == [
        "display: .data.publisher_blurb exceeds the cap"
    ]
    assert _check({"data": _card(publisher_blurb="abcde")}, DisplayPolicy(True, 5)) == []


def test_the_summary_members_follow_section_1_9_2() -> None:
    assert _check({"data": _card(summary={"text": "s"})}, OFF) == [
        "display: .data.summary does not match summary_status"
    ]
    denied = _card(rights={"ai_input": "deny"}, summary_status="not_generated")
    assert _check({"data": denied}, OFF) == ["display: .data: a document denying AI input is not ai_input_denied"]
    assert _check({"data": _card(rights={"ai_input": "deny"}, summary_status="ai_input_denied")}, OFF) == []


def test_a_schema_that_names_the_members_is_not_a_document() -> None:
    """EP-17's document holds ``publisher_blurb`` as a schema; only a card with a string ``document_id`` is checked."""
    schema = {"properties": {"document_id": {"type": "string"}, "publisher_blurb": {"type": "string"}}}
    assert _check({"components": {"schemas": {"DocumentCard": schema}}}, None) == []


def _members(model: type[BaseModel]) -> dict[str, Any]:
    return {name: (field.json_schema_extra or {}).get(VERBATIM) for name, field in model.model_fields.items()}  # type: ignore[union-attr]


@pytest.mark.parametrize("model", [DocumentCard, Document])
def test_every_member_declares_exactly_one_class_and_the_text_classes_are_the_catalog_s(
    model: type[BaseModel],
) -> None:
    classes = _members(model)
    assert all(c in {v.value for v in Verbatim} for c in classes.values()), classes
    assert {n for n, c in classes.items() if c == "metadata"} == {"title", "authors", "section"}
    assert {n for n, c in classes.items() if c == "publisher_blurb"} == {"publisher_blurb"}
    assert {n for n, c in classes.items() if c == "link"} == {"url"}
    assert model.model_fields["publisher_blurb"].is_required()  # null while off, never absent
