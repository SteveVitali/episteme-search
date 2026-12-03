"""Strict input (spec Part 01 §1.5.3; REQ-B1-12) and typed ids at the API boundary (§1.5.1; REQ-B1-11)."""

from __future__ import annotations

from uuid import UUID

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import Field

from es.api.problems import ProblemError
from es.api.strict import EndpointRequest, StrictModel, TypedId, parse_request
from es.ids import ID_PATTERN, IdPrefix, derived_uuid7, format_id
from tests.support.api import CreateRequest, DocRequest

DOC = "doc_01900000-0000-7000-8000-000000000000"


class Query(StrictModel):
    q: str = Field(min_length=1, max_length=5)
    first: int = Field(default=10, ge=1, le=25)
    sources: list[str] = Field(default_factory=list)
    since: TypedId(IdPrefix.DOCUMENT) | None = None  # type: ignore[valid-type]


class SearchRequest(EndpointRequest):
    query: Query


def _refusal(model: type[EndpointRequest], query: list[tuple[str, str]] = [], body: bytes = b"",  # noqa: B006
             path: dict[str, str] | None = None) -> ProblemError:  # fmt: skip
    with pytest.raises(ProblemError) as caught:
        parse_request(model, path_params=path or {}, query=query, body=body)
    return caught.value


def _params(error: ProblemError) -> dict[str, str]:
    assert error.spec.slug == "invalid-request" and error.status == 400
    return {p["name"]: p["reason"] for p in error.extensions["invalid_params"]}


def test_every_failing_parameter_is_listed_not_only_the_first() -> None:
    error = _refusal(SearchRequest, [("q", "x"), ("first", "many"), ("frist", "3"), ("since", "src_x")])
    params = _params(error)
    assert set(params) == {"first", "frist", "since"}
    assert params["frist"] == "unknown parameter"
    assert "integer" in params["first"]


@pytest.mark.parametrize(
    ("query", "name", "reason"),
    [
        ([("q", "a"), ("first", "26")], "first", "less than or equal to 25"),
        ([("q", "a"), ("first", "0")], "first", "greater than or equal to 1"),
        ([("q", "a"), ("q", "b")], "q", "repeated"),
        ([("q", "abcdef")], "q", "at most 5"),
        ([("q", "   ")], "q", "at least 1"),
        ([("q", "a\x07b")], "q", "control characters"),
        ([("q", "a"), ("sources", "a,,b")], "sources", "an empty list element"),
        ([("first", "3")], "q", "required"),
    ],
)
def test_each_rule_refuses_with_its_reason(query: list[tuple[str, str]], name: str, reason: str) -> None:
    assert reason in _params(_refusal(SearchRequest, query))[name]


def test_strings_are_trimmed_before_their_length_and_counted_in_code_points() -> None:
    parsed = parse_request(SearchRequest, path_params={}, query=[("q", "  ÉÉÉÉÉ  ")], body=b"")
    assert parsed.query.q == "ÉÉÉÉÉ"  # type: ignore[attr-defined]
    assert len("ÉÉÉÉÉ".encode()) == 10  # bytes would exceed 5; code points do not


def test_lists_drop_spaces_and_repeats_of_a_list_join() -> None:
    query = [("q", "a"), ("sources", " a.example , b.test"), ("sources", "c.test")]
    parsed = parse_request(SearchRequest, path_params={}, query=query, body=b"")
    assert parsed.query.sources == ["a.example", "b.test", "c.test"]  # type: ignore[attr-defined]


def test_a_body_member_failure_names_its_dotted_path_and_types_are_strict() -> None:
    body = b'{"name": "n", "query": {"q": 1}, "limit": "5", "extra": true}'
    params = _params(_refusal(CreateRequest, body=body))
    assert set(params) == {"limit", "extra"}
    nested = _params(_refusal(CreateRequest, body=b'{"name": "\\u0000", "query": {}}'))
    assert nested == {"name": "control characters are not allowed"}


class Nested(StrictModel):
    q: str = Field(max_length=3)


class Outer(StrictModel):
    query: Nested


class NestedRequest(EndpointRequest):
    body: Outer


def test_a_nested_body_member_is_named_as_a_dotted_path() -> None:
    assert _params(_refusal(NestedRequest, body=b'{"query": {"q": "abcd"}}')) == {
        "query.q": "String should have at most 3 characters"
    }


@pytest.mark.parametrize(
    ("body", "reason"),
    [(b"{not json", "not valid JSON"), (b"[1, 2]", "must be a JSON object"), (b"", "required")],
)
def test_a_body_that_is_not_a_json_object_is_refused(body: bytes, reason: str) -> None:
    assert _params(_refusal(CreateRequest, body=body)) == {"body": reason}


def test_an_endpoint_without_parameters_refuses_any() -> None:
    expected = {"x": "unknown parameter", "body": "this endpoint takes no request body"}
    assert _params(_refusal(EndpointRequest, [("x", "1")], b"{}")) == expected


@pytest.mark.parametrize("value", ["doc_nope", "src_01900000-0000-7000-8000-000000000000", DOC.upper(), DOC + " "])
def test_a_malformed_path_id_is_404_not_400(value: str) -> None:
    error = _refusal(DocRequest, path={"document_id": value})
    assert (error.spec.slug, error.status) == ("not-found", 404)


def test_a_malformed_id_in_a_query_is_400() -> None:
    assert "not a doc_ id" in _params(_refusal(SearchRequest, [("q", "a"), ("since", "doc_1")]))["since"]


@settings(deadline=None)  # each example builds a model class
@given(st.sampled_from(list(IdPrefix)), st.integers(0, (1 << 48) - 1), st.text(max_size=20))
def test_typed_ids_round_trip_through_the_api_type(prefix: IdPrefix, ms: int, name: str) -> None:
    value = derived_uuid7(ms, name)
    text = format_id(prefix, value)
    assert ID_PATTERN.fullmatch(text)

    class Holder(StrictModel):
        id: TypedId(prefix)  # type: ignore[valid-type]

    assert Holder.model_validate({"id": text}).id == value
    assert isinstance(Holder.model_validate({"id": text}).id, UUID)
