"""The OpenAPI 3.1 document of Part 01 §1.4.6, served by EP-17 (REQ-B1-14, REQ-B1-10, REQ-C2-21; invariant I-10).

``build_document`` generates the document from the application's routes (one per registry entry) with FastAPI's
generator, then ``postprocess`` completes it from the registry: the operation members ``x-episteme-scope``,
``-quota`` and ``-endpoint-class``; the parameters and request body from the entry's ``request_model``; the shared
``Problem`` schema as ``application/problem+json`` on every error; the HTTP bearer scheme; the request id and version
headers. ``x-episteme-verbatim``, ``x-episteme-clock`` and ``x-episteme-open-set`` come from the models' own
declarations (``es.api.wire``), so a member that declares nothing is visible to the lint.

``document_violations`` is the lint the application runs at start-up and the contract suite runs in CI (§11.5.1): a
structural validator, the extension and registry-coverage lint, the verbatim-class rule (row 4's declaration half),
the timestamp rules of §1.5.2, the error rule, the ``sections`` rule of §5.10 and the display rules of Part 02 §2.1
(row 4's content half: no member fed from the body, no float array, no image URL, nothing outside §2.1's table;
``es.api.projection``).
"""

from __future__ import annotations

import copy
import functools
import json
import re
from collections.abc import Callable, Iterator, Sequence
from typing import Any

from fastapi.openapi.utils import get_openapi
from jsonschema import Draft202012Validator
from pydantic import BaseModel
from pydantic.json_schema import JsonSchemaMode

from es.api.problems import PROBLEM_MEDIA_TYPE, Problem
from es.api.projection import display_schema_violations
from es.api.registry import OUTSIDE_OPENAPI, EndpointEntry, openapi_members
from es.api.sse import DONE, ERROR, EVENT_STREAM
from es.api.strict import part_model
from es.api.wire import (
    CLOCK,
    DATE_PATTERN,
    NAMED_CLOCKS,
    NEVER,
    OPEN_SET,
    TIMESTAMP_EXCEPTIONS,
    TIMESTAMP_PATTERN,
    VERBATIM,
    Verbatim,
    WireClock,
)
from es.config.brand import BRAND, Brand

__all__ = [
    "BEARER",
    "SERVER_URL",
    "build_document",
    "document_violations",
    "postprocess",
    "response_fields",
    "response_schema_nodes",
    "sections_violations",
    "structural_violations",
]

SERVER_URL = BRAND.public_base_url  # §1.2.1's base URL (config/brand.toml); the paths carry `/v1`
BEARER = "bearer"
REF = "#/components/schemas/{model}"
_PROBLEM_REF = {"$ref": "#/components/responses/Problem"}
_META = Draft202012Validator(Draft202012Validator.META_SCHEMA)


@functools.lru_cache(maxsize=4096)
def _schema_errors(text: str) -> tuple[str, ...]:
    """The meta-schema's errors for one schema (as canonical JSON). Checking is slow (tens of milliseconds a schema),
    and every application built in one process holds mostly the same schemas, so each is checked once."""
    return tuple(e.message for e in _META.iter_errors(json.loads(text)))


_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_HEADERS = {
    "Episteme-Request-Id": {
        "description": "The id minted for this response (Part 01 §1.4.3).",
        "required": True,
        "schema": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
    },
    "Episteme-Api-Version": {
        "description": "The dated version the response was served under (Part 01 §1.4.4).",
        "required": True,
        "schema": {"type": "string", "pattern": DATE_PATTERN},
    },
}
# Headers of some responses only: every metered one (Part 01 §1.13.3) and a replayed POST (§1.8); and the request
# header of the POSTs that honour Idempotency-Key (§1.4.1).
_METERED_HEADERS = {
    "Episteme-Quota": {
        "description": "An RFC 9651 List of the quotas the request touched, each with limit, remaining and reset "
                       "(seconds) (Part 01 §1.13.3).",
        "required": False,
        "schema": {"type": "string"},
    },
}  # fmt: skip
_REPLAYED_HEADER = {
    "Idempotent-Replayed": {
        "description": "Present (true) on a replayed response (Part 01 §1.8).",
        "required": False,
        "schema": {"type": "string", "enum": ["true"]},
    },
}
_IDEMPOTENCY_PARAMETER = {
    "name": "Idempotency-Key",
    "in": "header",
    "required": False,
    "description": "1 to 255 visible ASCII characters; a retry with the same key and request is replayed for 24 hours "
                   "(Part 01 §1.8).",
    "schema": {"type": "string", "minLength": 1, "maxLength": 255, "pattern": "^[!-~]+$"},
}  # fmt: skip
_VERSION_PARAMETER = {
    "name": "Episteme-Api-Version",
    "in": "header",
    "required": False,
    "description": "A dated version, YYYY-MM-DD; absent means the current version (Part 01 §1.4.4).",
    "schema": {"type": "string", "pattern": DATE_PATTERN},
}


def build_document(
    routes: Sequence[Any], registry: Sequence[EndpointEntry], version: str, brand: Brand = BRAND
) -> dict[str, Any]:
    """The document of ``version``: FastAPI's, over the application's routes, then post-processed. ``brand`` is
    ``config/brand.toml``'s public names (the title, the description and the server URL)."""
    generated = get_openapi(title=brand.api_title, version=version, openapi_version="3.1.0", routes=list(routes))
    return postprocess(generated, registry, version, brand)


def _add_schema(schemas: dict[str, Any], name: str, schema: dict[str, Any]) -> None:
    schema.pop("description", None)  # a model's docstring is for the code's readers, not the published contract
    if name in schemas and schemas[name] != schema:
        raise RuntimeError(f"two models named {name} have different schemas; rename one")
    schemas[name] = schema


def _model_schema(schemas: dict[str, Any], model: type[BaseModel], mode: JsonSchemaMode) -> dict[str, Any]:
    """``model``'s schema with its nested models moved to ``components.schemas`` (refs point there)."""
    schema: dict[str, Any] = model.model_json_schema(mode=mode, ref_template=REF)
    for name, nested in schema.pop("$defs", {}).items():
        _add_schema(schemas, name, nested)
    return schema


def _parameters(entry: EndpointEntry, schemas: dict[str, Any]) -> list[dict[str, Any]]:
    """Path and query parameters from the request model (§1.5.3): a list is comma-separated (``explode: false``)."""
    found: list[dict[str, Any]] = []
    for part in ("path", "query"):
        model = part_model(entry.request_model, part)
        if model is None:
            continue
        schema = _model_schema(schemas, model, "validation")
        required = set(schema.get("required", ()))
        for name, member in schema.get("properties", {}).items():
            parameter = {"name": name, "in": part, "required": part == "path" or name in required, "schema": member}
            if member.get("type") == "array":
                parameter.update(style="form", explode=False)
            found.append(parameter)
    return [*found, {"$ref": "#/components/parameters/Episteme-Api-Version"}]


def _request_body(entry: EndpointEntry, schemas: dict[str, Any]) -> dict[str, Any] | None:
    model = part_model(entry.request_model, "body")
    if model is None:
        return None
    _add_schema(schemas, model.__name__, _model_schema(schemas, model, "validation"))
    field = entry.request_model.model_fields["body"]
    content = {"application/json": {"schema": {"$ref": REF.format(model=model.__name__)}}}
    return {"required": field.is_required(), "content": content}


def _event_stream(entry: EndpointEntry, schemas: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """The ``text/event-stream`` answer of an entry with events (§1.11.3): the list of its events, each with the schema
    of its ``data``, named as the generic models are. ``body`` is the JSON answer's schema, which is ``done``'s.
    OpenAPI 3.1 has no form of its own for a stream; 3.2 reads a sequential media type as this list."""
    data = {}
    for name, model in entry.events.items():
        _add_schema(schemas, model.__name__, _model_schema(schemas, model, "serialization"))
        data[name] = {"$ref": REF.format(model=model.__name__)}
    data |= {DONE: body, ERROR: {"$ref": REF.format(model="Problem")}}
    events = []
    for name, schema in data.items():
        wrapped = f"Event_{schema['$ref'].rsplit('/', 1)[-1]}_"
        _add_schema(schemas, wrapped, {
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "event", "data"],
            "properties": {
                "id": {"type": "integer", "minimum": 1, **NEVER},
                "event": {"type": "string", "const": name, **NEVER},
                "data": {**schema, **NEVER},
            },
        })  # fmt: skip
        events.append({"$ref": REF.format(model=wrapped)})
    return {"schema": {"type": "array", "items": {"oneOf": events}}}


def postprocess(
    generated: dict[str, Any], registry: Sequence[EndpointEntry], version: str, brand: Brand = BRAND
) -> dict[str, Any]:
    """Complete FastAPI's document from the registry (§1.4.6). Paths outside ``/v1`` are left out (§1.2.1: health,
    console and legal routes are outside the document). An operation without an entry is left as generated, so the
    registry check reports it."""
    doc = copy.deepcopy(generated)
    doc["info"] = {
        "title": brand.api_title,
        "version": version,
        "description": brand.api_description,
    }
    doc["servers"] = [{"url": brand.public_base_url}]
    doc["paths"] = {p: item for p, item in doc.get("paths", {}).items() if p == "/v1" or p.startswith("/v1/")}
    components = doc.setdefault("components", {})
    schemas = components.setdefault("schemas", {})
    for schema in schemas.values():  # FastAPI's components: a model's docstring is not part of the contract
        schema.pop("description", None)
    _add_schema(schemas, "Problem", _model_schema(schemas, Problem, "serialization"))
    components["securitySchemes"] = {BEARER: {"type": "http", "scheme": "bearer", "description": "An esk_ API key."}}
    components["headers"] = copy.deepcopy({**_HEADERS, **_METERED_HEADERS, **_REPLAYED_HEADER})
    components["parameters"] = {"Episteme-Api-Version": dict(_VERSION_PARAMETER)}
    if any(entry.idempotent_post for entry in registry):
        components["parameters"]["Idempotency-Key"] = dict(_IDEMPOTENCY_PARAMETER)
    response_headers = {name: {"$ref": f"#/components/headers/{name}"} for name in _HEADERS}
    components["responses"] = {
        "Problem": {
            "description": "A problem document (Part 01 §1.7).",
            # A refusal at step 9 or later carries Episteme-Quota too (429s included, §1.13.3); earlier ones do not.
            "headers": {**response_headers, **{n: {"$ref": f"#/components/headers/{n}"} for n in _METERED_HEADERS}},
            "content": {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": REF.format(model="Problem")}}},
        }
    }
    for entry in registry:
        operation = doc["paths"].get(entry.path, {}).get(entry.method.lower())
        if operation is None:
            continue
        operation.update(openapi_members(entry))
        operation["security"] = [] if entry.public else [{BEARER: []}]
        operation["parameters"] = _parameters(entry, schemas)
        if entry.idempotent_post:
            version_ref = {"$ref": "#/components/parameters/Episteme-Api-Version"}
            at = operation["parameters"].index(version_ref)  # the request header sits beside the version header
            operation["parameters"].insert(at, {"$ref": "#/components/parameters/Idempotency-Key"})
        if entry.events:
            content = operation["responses"][str(entry.success_status)]["content"]
            content[EVENT_STREAM] = _event_stream(entry, schemas, content["application/json"]["schema"])
        body = _request_body(entry, schemas)
        if body is not None:
            operation["requestBody"] = body
        extra = {} if entry.public else {**_METERED_HEADERS, **(_REPLAYED_HEADER if entry.idempotent_post else {})}
        for response in operation.get("responses", {}).values():
            response["headers"] = {**response_headers, **{n: {"$ref": f"#/components/headers/{n}"} for n in extra}}
        operation["responses"].update({"4XX": dict(_PROBLEM_REF), "5XX": dict(_PROBLEM_REF)})
    return doc


# ---- the lint --------------------------------------------------------------------------------------------------


def _resolve(doc: dict[str, Any], node: Any) -> Any:
    """Follow local ``$ref``s; an unresolvable one yields ``None`` (the structural validator reports it)."""
    seen: set[str] = set()
    while isinstance(node, dict) and isinstance(node.get("$ref"), str):
        ref = node["$ref"]
        if ref in seen or not ref.startswith("#/"):
            return None
        seen.add(ref)
        target: Any = doc
        for raw in ref[2:].split("/"):
            token = raw.replace("~1", "/").replace("~0", "~")
            target = target.get(token) if isinstance(target, dict) else None
        node = target
    return node


def _operations(doc: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, item in doc.get("paths", {}).items():
        if isinstance(item, dict):
            for method in _METHODS:
                if isinstance(item.get(method), dict):
                    yield method.upper(), path, item[method]


def _schemas_in(doc: dict[str, Any]) -> Iterator[tuple[str, Any]]:
    """Every schema object the document places: components, parameters, headers and media types."""
    for name, schema in doc.get("components", {}).get("schemas", {}).items():
        yield f"components.schemas.{name}", schema
    for kind in ("parameters", "headers"):
        for name, item in doc.get("components", {}).get(kind, {}).items():
            yield f"components.{kind}.{name}", item.get("schema", {}) if isinstance(item, dict) else item
    for method, path, operation in _operations(doc):
        for parameter in operation.get("parameters", []):
            if isinstance(parameter, dict) and "schema" in parameter:
                yield f"{method} {path} parameter {parameter.get('name')}", parameter["schema"]
        for media, content in (operation.get("requestBody", {}).get("content") or {}).items():
            yield f"{method} {path} request {media}", content.get("schema", {})


def _refs(node: Any, where: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref":
                yield where, value
            else:
                yield from _refs(value, f"{where}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _refs(value, f"{where}/{i}")


def _responses_structure(doc: dict[str, Any], op: str, responses: Any) -> list[str]:
    if not isinstance(responses, dict) or not responses:
        return [f"{op}: no responses"]
    found = []
    for status, response in responses.items():
        if not re.fullmatch(r"default|[1-5](\d\d|XX)", str(status)):
            found.append(f"{op}: response key {status!r}")
        resolved = _resolve(doc, response)
        if not isinstance(resolved, dict) or not isinstance(resolved.get("description"), str):
            found.append(f"{op} {status}: a response needs a description")
            continue
        for media, content in (resolved.get("content") or {}).items():
            if not isinstance(content, dict) or not isinstance(content.get("schema"), dict):
                found.append(f"{op} {status} {media}: no schema")
    return found


def _parameters_structure(doc: dict[str, Any], op: str, path: str, parameters: list[Any]) -> list[str]:
    found: list[str] = []
    seen: set[tuple[str, str]] = set()
    path_params: set[str] = set()
    for raw in parameters:
        parameter = _resolve(doc, raw)
        if not isinstance(parameter, dict) or not isinstance(parameter.get("name"), str):
            found.append(f"{op}: a parameter without a name")
            continue
        key = (parameter["name"], parameter.get("in", ""))
        if key[1] not in {"query", "header", "path", "cookie"} or "schema" not in parameter:
            found.append(f"{op}: parameter {key[0]} needs a valid `in` and a schema")
        if key in seen:
            found.append(f"{op}: parameter {key[0]} declared twice")
        seen.add(key)
        if key[1] == "path":
            path_params.add(key[0])
            if parameter.get("required") is not True:
                found.append(f"{op}: path parameter {key[0]} must be required")
    if path_params != set(re.findall(r"\{([^}]+)\}", path)):
        found.append(f"{op}: path parameters {sorted(path_params)} differ from the template")
    return found


def _operation_structure(doc: dict[str, Any], method: str, path: str, operation: dict[str, Any]) -> list[str]:
    op = f"{method} {path}"
    found = _responses_structure(doc, op, operation.get("responses"))
    found += _parameters_structure(doc, op, path, operation.get("parameters", []))
    body = operation.get("requestBody")
    if body is not None and not (isinstance(body, dict) and isinstance(body.get("content"), dict) and body["content"]):
        found.append(f"{op}: a request body needs content")
    for requirement in operation.get("security", []):
        undefined = set(requirement) - set(doc.get("components", {}).get("securitySchemes", {}))
        if undefined:
            found.append(f"{op}: security names undefined schemes {sorted(undefined)}")
    return found


def _paths_structure(doc: dict[str, Any]) -> list[str]:
    found = []
    for path, item in doc["paths"].items():
        if not path.startswith("/") or not isinstance(item, dict):
            found.append(f"path {path!r} is not a path item")
        elif extra := set(item) - {*_METHODS, "summary", "description", "servers", "parameters"}:
            found.append(f"{path}: unknown members {sorted(extra)}")
    operation_ids: list[str] = []
    for method, path, operation in _operations(doc):
        operation_ids.append(str(operation.get("operationId")))
        found += _operation_structure(doc, method, path, operation)
    twice = sorted({o for o in operation_ids if operation_ids.count(o) > 1})
    return found + [f"operationId {o} is used twice" for o in twice]


def structural_violations(doc: dict[str, Any]) -> list[str]:
    """The structure of an OpenAPI 3.1 document, for the parts this API uses: version, info, paths, operations,
    responses, parameters, request bodies, security, unique operation ids, resolvable local references, component
    names, and every schema a valid JSON Schema 2020-12 schema."""
    try:
        json.dumps(doc, allow_nan=False)
    except (TypeError, ValueError) as exc:
        return [f"the document is not JSON: {exc}"]
    found: list[str] = []
    if not re.fullmatch(r"3\.1\.\d+", str(doc.get("openapi", ""))):
        found.append(f"openapi is {doc.get('openapi')!r}, not 3.1.x")
    info = doc.get("info")
    if not (isinstance(info, dict) and isinstance(info.get("title"), str) and isinstance(info.get("version"), str)):
        found.append("info needs a title and a version")
    if not isinstance(doc.get("paths"), dict):
        return [*found, "paths is not an object"]
    found += _paths_structure(doc)
    for kind, members in doc.get("components", {}).items():
        found += [f"components.{kind}: bad name {name!r}" for name in members if not re.fullmatch(r"[\w.-]+", name)]
    for scheme, value in doc.get("components", {}).get("securitySchemes", {}).items():
        if value.get("type") != "http" or not isinstance(value.get("scheme"), str):
            found.append(f"securitySchemes.{scheme}: not an http scheme")
    for where, ref in _refs(doc):
        if not isinstance(ref, str) or not ref.startswith("#/") or _resolve(doc, {"$ref": ref}) is None:
            found.append(f"{where}: unresolvable $ref {ref!r}")
    for where, schema in _schemas_in(doc):
        errors = _schema_errors(json.dumps(schema, sort_keys=True))
        found += [f"{where}: not a JSON Schema 2020-12 schema ({message})" for message in errors]
    return found


def response_fields(doc: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Every member of every response schema, once: ``(owner, member, member schema)``. The owner is the component
    that declares it, or the response that holds an inline schema."""
    walked: set[str] = set()

    def walk(node: Any, owner: str) -> Iterator[tuple[str, str, dict[str, Any]]]:
        if not isinstance(node, dict):
            return
        ref = node.get("$ref")
        if isinstance(ref, str):
            if ref not in walked:
                walked.add(ref)
                yield from walk(_resolve(doc, {"$ref": ref}), ref.rsplit("/", 1)[-1])
            return
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            for branch in node.get(key, []):
                yield from walk(branch, owner)
        for key in ("items", "additionalProperties"):
            yield from walk(node.get(key), owner)
        for name, member in node.get("properties", {}).items():
            yield owner, name, member
            yield from walk(member, f"{owner}.{name}")

    for method, path, operation in _operations(doc):
        for status, response in operation.get("responses", {}).items():
            for content in ((_resolve(doc, response) or {}).get("content") or {}).values():
                yield from walk(content.get("schema"), f"{method} {path} {status}")


def _effective(member: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """The member's non-null schema and whether it admits null."""
    branches = member.get("anyOf")
    if isinstance(branches, list):
        rest = [b for b in branches if b.get("type") != "null"]
        if len(rest) == 1:
            return {**member, **rest[0]}, len(rest) != len(branches)
    nullable = member.get("type") == "null" or (isinstance(member.get("type"), list) and "null" in member["type"])
    return member, nullable


def _verbatim(owner: str, name: str, member: dict[str, Any]) -> list[str]:
    value = member.get(VERBATIM)
    if value is None:
        return [f"{owner}.{name}: no x-episteme-verbatim (§1.9.3)"]
    if not isinstance(value, str):
        return [f"{owner}.{name}: x-episteme-verbatim must be exactly one class, not {value!r}"]
    if value not in {v.value for v in Verbatim}:
        return [f"{owner}.{name}: x-episteme-verbatim {value!r} is not a class of §1.9.3"]
    return []


def response_schema_nodes(doc: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every schema node under every response, at any depth (members, array items, map values, union branches), each
    component once: ``(where, node)``, where ``where`` reads ``Component.member[]{}``."""
    walked: set[str] = set()

    def walk(node: Any, where: str) -> Iterator[tuple[str, dict[str, Any]]]:
        if not isinstance(node, dict):
            return
        ref = node.get("$ref")
        if isinstance(ref, str):
            if ref not in walked:
                walked.add(ref)
                yield from walk(_resolve(doc, {"$ref": ref}), ref.rsplit("/", 1)[-1])
            return
        yield where, node
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            for branch in node.get(key, []):
                yield from walk(branch, where)
        yield from walk(node.get("items"), f"{where}[]")
        yield from walk(node.get("additionalProperties"), f"{where}{{}}")
        for name, member in node.get("properties", {}).items():
            yield from walk(member, f"{where}.{name}")

    for method, path, operation in _operations(doc):
        for status, response in operation.get("responses", {}).items():
            for content in ((_resolve(doc, response) or {}).get("content") or {}).values():
                yield from walk(content.get("schema"), f"{method} {path} {status}")


def _clock(where: str, node: dict[str, Any]) -> list[str]:
    """§1.5.2 on every node: a date-time, wherever it sits, declares a clock of §1.5.2 and has the ``Z`` form; a clock
    sits only on a date-time."""
    is_time, clock, found = node.get("format") == "date-time", node.get(CLOCK), []
    if is_time and clock is None:
        found.append(f"{where}: a date-time without x-episteme-clock")
    if clock is not None and not is_time:
        found.append(f"{where}: x-episteme-clock on a member that is not a date-time")
    if clock is not None and clock not in {c.value for c in WireClock}:
        found.append(f"{where}: x-episteme-clock {clock!r} is not a clock of §1.5.2")
    if is_time and node.get("pattern") != TIMESTAMP_PATTERN:
        found.append(f"{where}: a date-time not in §1.5.2's form (RFC 3339, UTC, Z, seconds)")
    return found


def _named_clocks(name: str) -> frozenset[WireClock] | None:
    if name in NAMED_CLOCKS:
        return NAMED_CLOCKS[name]
    if name.startswith("last_") and name.endswith("_at"):  # §1.5.2: `last_*_at` is the service clock
        return frozenset({WireClock.SERVICE})
    return None


def _timestamp(owner: str, name: str, member: dict[str, Any]) -> list[str]:
    """§1.5.2 on a member's name: a timestamp is named ``*_at`` or one of five exceptions, and such a name is a
    timestamp carrying the clock §1.5.2 gives it; date-only members, and only they, are ``*_on``."""
    schema, _ = _effective(member)
    where, found = f"{owner}.{name}", []
    is_time, is_date = schema.get("format") == "date-time", schema.get("format") == "date"
    timestamp_name = name.endswith("_at") or name in TIMESTAMP_EXCEPTIONS
    clock, expected = schema.get(CLOCK), _named_clocks(name)
    if is_time and expected is not None and clock in {c.value for c in WireClock} and WireClock(clock) not in expected:
        found.append(f"{where}: clock {clock!r}, but §1.5.2 gives {sorted(c.value for c in expected)}")
    if is_time and not timestamp_name:
        found.append(f"{where}: a timestamp named outside *_at and the five exceptions")
    if timestamp_name and not is_time:
        found.append(f"{where}: named as a timestamp but not a date-time")
    if is_date != name.endswith("_on"):
        found.append(f"{where}: date-only members, and only they, are named *_on")
    return found


def _operation_lint(doc: dict[str, Any], registry: Sequence[EndpointEntry]) -> list[str]:
    """Coverage (every entry has its operation, but EP-18, which has none: ADR-065; every ``/v1`` operation its
    entry), the operation members, the security scheme and the error rule (every non-2xx response is the shared
    Problem)."""
    found: list[str] = []
    by_key = {(e.method, e.path): e for e in registry if e.endpoint_id not in OUTSIDE_OPENAPI}
    operations = {(m, p): op for m, p, op in _operations(doc)}
    found += [f"{e.ep_id}: no operation {e.method} {e.path}" for k, e in by_key.items() if k not in operations]
    problem = {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": REF.format(model="Problem")}}}
    for (method, path), operation in operations.items():
        op, entry = f"{method} {path}", by_key.get((method, path))
        if entry is None:
            found.append(f"{op}: an operation outside the registry")
            continue
        if operation.get("operationId") != entry.operation_id:
            found.append(f"{op}: operationId is not {entry.operation_id}")
        for key, value in openapi_members(entry).items():
            if operation.get(key) != value:
                found.append(f"{op}: {key} is {operation.get(key)!r}, the registry says {value!r}")
        if operation.get("security") != ([] if entry.public else [{BEARER: []}]):
            found.append(f"{op}: security is not {'none (public)' if entry.public else 'HTTP bearer'}")
        responses = operation.get("responses", {})
        if not {"4XX", "5XX"} <= set(responses):
            found.append(f"{op}: errors (4XX, 5XX) are not declared as problems")
        for status, response in responses.items():
            content = (_resolve(doc, response) or {}).get("content")
            if str(status)[0] in "45" and content != problem:
                found.append(f"{op} {status}: an error that is not the shared Problem")
            if str(status)[0] not in "45" and status != str(entry.success_status):
                found.append(f"{op} {status}: a success status the registry does not give")
    return found


def _input_members(doc: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """Every parameter name and every request-body member name, at any depth: ``(operation, name)``."""
    walked: set[str] = set()

    def walk(node: Any, op: str) -> Iterator[tuple[str, str]]:
        if not isinstance(node, dict):
            return
        if isinstance(node.get("$ref"), str):
            if node["$ref"] not in walked:
                walked.add(node["$ref"])
                yield from walk(_resolve(doc, node), op)
            return
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            for branch in node.get(key, []):
                yield from walk(branch, op)
        for key in ("items", "additionalProperties"):
            yield from walk(node.get(key), op)
        for name, member in node.get("properties", {}).items():
            yield op, name
            yield from walk(member, op)

    for method, path, operation in _operations(doc):
        op = f"{method} {path}"
        for raw in operation.get("parameters", []):
            parameter = _resolve(doc, raw) or {}
            yield op, str(parameter.get("name"))
            yield from walk(parameter.get("schema"), op)
        for content in (operation.get("requestBody", {}).get("content") or {}).values():
            walked.clear()
            yield from walk(content.get("schema"), op)


def sections_violations(doc: dict[str, Any]) -> list[str]:
    """§5.10 (REQ-C2-21): no parameter or request member is ``sections``; a response ``section`` stays a nullable
    metadata member."""
    found = [f"{op}: a `sections` parameter or member (§5.10)" for op, n in _input_members(doc) if n == "sections"]
    for owner, name, member in response_fields(doc):
        if name == "section":
            schema, nullable = _effective(member)
            if not nullable or schema.get("type") != "string" or member.get(VERBATIM) != Verbatim.METADATA.value:
                found.append(f"{owner}.section: must stay a nullable string of class metadata (§5.10)")
    return found


def _open_sets(node: Any, where: str = "") -> Iterator[str]:
    if isinstance(node, dict):
        if OPEN_SET in node and (node[OPEN_SET] is not True or not isinstance(node.get("enum"), list)):
            yield f"{where}: x-episteme-open-set is `true` on an enum only"
        for key, value in node.items():
            yield from _open_sets(value, f"{where}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _open_sets(value, f"{where}/{i}")


def document_violations(doc: dict[str, Any], registry: Sequence[EndpointEntry]) -> list[str]:
    """Every rule of §1.4.6, §1.5.2, §5.10 and §2.1 the document breaks; empty when it is the contract."""
    found = structural_violations(doc) + _operation_lint(doc, registry)
    checks: tuple[Callable[[str, str, dict[str, Any]], list[str]], ...] = (_verbatim, _timestamp)
    for owner, name, member in response_fields(doc):
        for check in checks:
            found += check(owner, name, member)
    for where, node in response_schema_nodes(doc):
        found += _clock(where, node)
    found += display_schema_violations(response_fields(doc), response_schema_nodes(doc))  # §11.5.1 row 4, §2.1
    return found + list(_open_sets(doc)) + sections_violations(doc)
