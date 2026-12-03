"""Strict input of Part 01 §1.5.3 (REQ-B1-12; invariant I-11): the request-model base every endpoint uses.

An endpoint's ``request_model`` subclasses ``EndpointRequest`` and declares up to three parts as fields: ``path``,
``query`` and ``body``, each a ``StrictModel``. ``parse_request`` validates all three and refuses with one 400
``invalid-request`` listing every failing parameter (``name`` = the query parameter, or the dotted body path), or with
404 ``not-found`` when a path parameter fails (one answer whether or not the object exists).

The rules: unknown parameters and members, wrong types, repeated scalar parameters and out-of-range values are refused;
strings are trimmed before their length is checked and lengths count code points; control characters are refused; a
comma-separated list (a ``list[...]`` query field) drops the spaces around its elements and refuses an empty one.
"""

from __future__ import annotations

import json
import types
import unicodedata
from collections.abc import Sequence
from typing import Annotated, Any, Union, get_args, get_origin
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    ValidationError,
    ValidationInfo,
    WithJsonSchema,
    field_validator,
)
from pydantic_core import ErrorDetails

from es.api.problems import InvalidParam, invalid_request, not_found
from es.ids import IdPrefix, InvalidIdError, parse_id

__all__ = ["EndpointRequest", "StrictModel", "TypedId", "parse_request", "part_model"]


def _no_control(value: str) -> str:
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        raise ValueError("control characters are not allowed")
    return value


class StrictModel(BaseModel):
    """Input: unknown members refused, strings trimmed before their length is checked, no control characters."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    @field_validator("*", mode="before")
    @classmethod
    def _refuse_control_characters(cls, value: Any, info: ValidationInfo) -> Any:
        """Before trimming, so a leading or trailing control character is refused, not trimmed away; a nested
        ``StrictModel`` checks its own members (and names them)."""
        annotation = cls.model_fields[info.field_name].annotation if info.field_name else None
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            return value
        return _check_strings(value)


def _check_strings(value: Any) -> Any:
    if isinstance(value, str):
        return _no_control(value)
    if isinstance(value, (list, tuple)):
        for item in value:
            _check_strings(item)
    if isinstance(value, dict):
        for key, item in value.items():
            _check_strings(key)
            _check_strings(item)
    return value


def TypedId(prefix: IdPrefix) -> Any:  # a type factory, read as a type at the use site
    """A typed id of §1.5.1 of kind ``prefix``, parsed to its UUID. In a path a failure is 404, elsewhere 400. The
    OpenAPI document shows the wire form, the prefix and a lowercase UUIDv7."""

    def parse(value: Any) -> UUID:
        if not isinstance(value, str):
            raise ValueError("an id is a string")
        try:
            return parse_id(value, prefix)
        except InvalidIdError:
            raise ValueError(f"not a {IdPrefix(prefix).value}_ id") from None

    wire = {"type": "string", "pattern": f"^{IdPrefix(prefix).value}_{_UUID7}$"}
    return Annotated[UUID, BeforeValidator(parse), WithJsonSchema(wire)]


_UUID7 = "[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"  # §1.5.1


class EndpointRequest(StrictModel):
    """The base of every ``request_model``. A subclass declares ``path``, ``query`` and ``body`` fields as needed;
    a part it does not declare must be empty in the request."""


def part_model(model: type[EndpointRequest], part: str) -> type[StrictModel] | None:
    """The model of ``part`` (``path``, ``query`` or ``body``) in a request model, or None when it declares none."""
    field = model.model_fields.get(part)
    if field is None:
        return None
    annotation = field.annotation
    if get_origin(annotation) in (Union, types.UnionType):
        annotation = next(a for a in get_args(annotation) if a is not type(None))
    if not (isinstance(annotation, type) and issubclass(annotation, StrictModel)):
        raise TypeError(f"{model.__name__}.{part} must be a StrictModel")
    return annotation


def _is_list(model: type[StrictModel], name: str) -> bool:
    field = model.model_fields.get(name)
    if field is None:
        return False
    annotation = field.annotation
    if get_origin(annotation) in (Union, types.UnionType):
        annotation = next((a for a in get_args(annotation) if a is not type(None)), annotation)
    return get_origin(annotation) in (list, tuple)


def _reason(error: ErrorDetails) -> str:
    kind = error["type"]
    if kind == "extra_forbidden":
        return "unknown parameter"
    if kind == "missing":
        return "required"
    message = error["msg"]  # pydantic's template; it never quotes the input
    return message.removeprefix("Value error, ")


def _failures(exc: ValidationError) -> list[InvalidParam]:
    return [InvalidParam(name=".".join(str(p) for p in e["loc"]), reason=_reason(e)) for e in exc.errors()]


def _query_input(
    model: type[StrictModel] | None, items: Sequence[tuple[str, str]]
) -> tuple[dict[str, Any], list[InvalidParam]]:
    """The query as a mapping, a ``list`` field's comma-separated values joined; repeats and empty elements refused."""
    values: dict[str, Any] = {}
    refused: dict[str, str] = {}
    for name, raw in items:
        if model is not None and _is_list(model, name):
            elements = [e.strip() for e in raw.split(",")]
            if "" in elements:
                refused.setdefault(name, "an empty list element")
            values.setdefault(name, []).extend(elements)
        elif name in values:
            refused.setdefault(name, "repeated")
        else:
            values[name] = raw
    for name in refused:  # reported once, for what made it fail, and not validated further
        values.pop(name)
    return values, [InvalidParam(name=name, reason=reason) for name, reason in refused.items()]


def _parse_query(model: type[StrictModel] | None, query: Sequence[tuple[str, str]]) -> tuple[Any, list[InvalidParam]]:
    values, failures = _query_input(model, query)
    if model is None:
        return None, failures + [InvalidParam(name=name, reason="unknown parameter") for name in values]
    try:
        return model.model_validate(values), failures
    except ValidationError as exc:  # a refused parameter is reported once, for what made it fail
        refused = {f.name for f in failures}
        return None, failures + [f for f in _failures(exc) if f.name not in refused]


class _RepeatedMemberError(Exception):
    pass


def _unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object whose member names are unique: a repeated member would otherwise be silently overwritten."""
    members = dict(pairs)
    if len(members) != len(pairs):
        raise _RepeatedMemberError
    return members


def _json_object(body: bytes) -> InvalidParam | None:
    """Why ``body`` is not one JSON object with unique member names, or None when it is."""
    try:
        document = json.loads(body, object_pairs_hook=_unique_members)
    except _RepeatedMemberError:
        return InvalidParam(name="body", reason="a member appears twice")
    except ValueError:
        return InvalidParam(name="body", reason="not valid JSON")
    return None if isinstance(document, dict) else InvalidParam(name="body", reason="must be a JSON object")


def _parse_body(model: type[StrictModel] | None, required: bool, body: bytes) -> tuple[Any, list[InvalidParam]]:
    if not body:
        return None, [InvalidParam(name="body", reason="required")] if required else []
    if model is None:
        return None, [InvalidParam(name="body", reason="this endpoint takes no request body")]
    malformed = _json_object(body)
    if malformed is not None:
        return None, [malformed]
    try:  # JSON mode: strict types, with JSON's own forms for dates and ids
        return model.model_validate_json(body, strict=True), []
    except ValidationError as exc:
        return None, _failures(exc)


def parse_request(
    model: type[EndpointRequest],
    *,
    path_params: dict[str, str],
    query: Sequence[tuple[str, str]],
    body: bytes,
) -> EndpointRequest:
    """Validate a request against ``model``; raise the §1.5.3 refusal listing every failure (404 for a path)."""
    parts: dict[str, Any] = {}
    path_model = part_model(model, "path")
    if path_params:
        if path_model is None:
            raise not_found()
        try:
            parts["path"] = path_model.model_validate(path_params)
        except ValidationError:
            raise not_found() from None
    parts["query"], failures = _parse_query(part_model(model, "query"), query)
    body_field = model.model_fields.get("body")
    parts["body"], body_failures = _parse_body(
        part_model(model, "body"), body_field is not None and body_field.is_required(), body
    )
    failures += body_failures
    if failures:
        raise invalid_request("The request has invalid parameters.", failures)
    return model.model_validate({k: v for k, v in parts.items() if v is not None})
