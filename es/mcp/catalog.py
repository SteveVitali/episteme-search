"""The tool catalog of Part 07 §7.10, generated from the endpoint registry (REQ-C5-23, REQ-B1-38; I-10).

``es.api.registry.MCP_TOOLS`` names the tools, their order and the endpoints behind each; the entries name their tool
back (``check_registry``). This module adds what the registry does not hold: each tool's description (§7.10's table,
verbatim, at most 300 characters), its four hints, and its arguments, each the name of one member of the twin's
request model. Everything else is derived from the entries in the application's registry:

- ``inputSchema``: JSON Schema Draft 2020-12 with ``additionalProperties: false``, each property the twin's own
  member schema (its value rules), renamed (``query`` → ``q``, ``limit`` → ``first``, ``cursor`` → ``after``), with
  ``limit`` narrowed to 1 to 25, default 10 (stricter than REST is allowed, looser never is). ``get_document`` takes
  exactly one of ``document_id`` (EP-02) and ``url`` (EP-03): ``oneOf`` with a ``required`` per branch. ``get_usage``
  takes nothing: ``{"type": "object", "additionalProperties": false}``.
- ``outputSchema``: the *shallow* form of the twin's OpenAPI response schema (§7.10's switch; ADR-066): the response
  object's members, each typed by its JSON type alone, with the root's ``required`` and ``additionalProperties``;
  ``get_document``'s is ``oneOf`` EP-02's and EP-03's. The full form (``output_schema``: self-contained, its
  components under ``$defs``, without ``x-episteme-*`` members and descriptions; ADR-065) costs about 17,000 o200k
  tokens over the nine tools against REQ-C5-26's 6,500 for the whole ``tools/list``, so it is kept on each tool
  (``CatalogTool.full_output_schema``) for the suite's validation of every result, and listed nowhere.

A tool whose endpoints are not all in the application's registry is not in its catalog. ``Catalog.call_for`` maps a
call's arguments to the REST request the façade validates and runs (``es.mcp.facade``): path parameters, query pairs
(a list joined with commas, as REST reads it) and a JSON body.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import mcp_types as types

from es.api.registry import MCP_TOOLS, EndpointEntry
from es.api.strict import part_model

__all__ = [
    "LIMIT_DEFAULT",
    "LIMIT_MAX",
    "TOOL_SPECS",
    "Argument",
    "Catalog",
    "CatalogTool",
    "RestCall",
    "ToolSpec",
    "catalog_violations",
    "output_schema",
    "shallow_output_schema",
]

LIMIT_MAX = 25  # §7.10 and §7.13: `limit` is 1 to 25, default 10, on every list tool
LIMIT_DEFAULT = 10
DESCRIPTION_MAX = 300

Part = Literal["path", "query", "body"]


@dataclass(frozen=True)
class Argument:
    """One argument: its name in the tool, the twin's member it maps to, where that member lives, and the endpoint it
    selects when it is not the tool's first (``get_document``'s ``url``: EP-03)."""

    name: str
    member: str
    part: Part
    endpoint_id: int | None = None


def _a(name: str, part: Part = "query", member: str | None = None, endpoint_id: int | None = None) -> Argument:
    return Argument(name, member or name, part, endpoint_id)


_FILTERS = (_a("published_after"), _a("published_before"), _a("sources"), _a("exclude_sources"))
_PAGE = (_a("limit", member="first"), _a("cursor", member="after"))
_DOCUMENT = _a("document_id", "path")


@dataclass(frozen=True)
class ToolSpec:
    """§7.10's row for one tool: its launch tier, description, hints (read-only, destructive, idempotent, open-world:
    always all four, because their defaults differ), arguments in the table's order, and the arguments of which a call
    takes exactly one (``get_document``'s ``oneOf``)."""

    launch: Literal["required", "recommended"]
    description: str
    hints: tuple[bool, bool, bool, bool]
    arguments: tuple[Argument, ...]
    one_of: tuple[str, ...] = ()


_READ = (True, False, True, False)
_SEE = "Covers US outlets in Common Crawl's news crawl; see list_sources."
_US = "(US outlets in Common Crawl's news crawl; see list_sources)"
_PAGES = "The first page uses one search_daily unit, later pages one read_daily."
_CHECK = "Do not rely on AI output without checking its accuracy."

TOOL_SPECS: Mapping[str, ToolSpec] = {
    "search_news": ToolSpec("required", (
        f"Search recent US news {_US}. Returns titles, links and metadata, never article text. {_PAGES}"
    ), _READ, (_a("query", member="q"), *_FILTERS, _a("sort"), _a("retrieval"), *_PAGE)),
    "get_document": ToolSpec("required", (
        "Get one document's metadata, links and any cached AI summary, by document_id or url. Covers US outlets in "
        "Common Crawl's news crawl; see list_sources. Uses one read_daily unit."
    ), _READ, (_DOCUMENT, _a("url", endpoint_id=3)), one_of=("document_id", "url")),
    "find_similar_documents": ToolSpec("required", (
        f"Find documents similar to a given one {_US}. {_PAGES}"
    ), _READ, (_DOCUMENT, *_FILTERS, *_PAGE)),
    "summarize_document": ToolSpec("required", (
        f"Get an AI-generated summary of one document {_US}. Uses one summary_daily unit, or one read_daily if "
        f"cached. {_CHECK}"
    ), _READ, (_DOCUMENT,)),
    "ask_news": ToolSpec("required", (
        f"Answer a question from recent US news with cited sources {_US}. Takes up to 90 s. Uses one search_daily "
        f"unit, plus one ask_daily if AI is called. {_CHECK}"
    ), (True, False, False, False), (
        _a("question", "body"), *(_a(f.name, "body") for f in _FILTERS), _a("max_documents", "body"),
    )),
    "list_sources": ToolSpec("required", (
        "List the covered outlets: US outlets in Common Crawl's news crawl. Uses one read_daily unit."
    ), _READ, (_a("query", member="q"), _a("domain"), *_PAGE)),
    "get_usage": ToolSpec("recommended", "Show this account's quotas, use and reset times. Uses no daily quota.",
                          _READ, ()),
    "list_monitors": ToolSpec("recommended", (
        f"List this account's news monitors and their status. {_SEE} Uses one read_daily unit."
    ), _READ, _PAGE),
    "list_monitor_matches": ToolSpec("recommended", (
        "List one monitor's matches, oldest first; pass resume_after back as cursor to continue. "
        f"{_SEE} Uses one read_daily unit."
    ), _READ, (_a("monitor_id", "path"), _a("cursor", member="after"), _a("limit", member="first"))),
}  # fmt: skip


# ---- schemas ----------------------------------------------------------------------------------------------------


def _non_null(schema: dict[str, Any]) -> dict[str, Any]:
    """An optional member's schema without its ``null`` branch: an argument is absent, never null."""
    branches = schema.get("anyOf")
    if isinstance(branches, list):
        kept = [b for b in branches if b != {"type": "null"}]
        if len(kept) == 1:
            merged = {k: v for k, v in schema.items() if k != "anyOf"}
            return {**kept[0], **merged}
    return schema


def _member_schema(entry: EndpointEntry, argument: Argument) -> tuple[dict[str, Any], bool]:
    """The twin's own schema of ``argument``'s member (its value rules), and whether the twin requires it."""
    model = part_model(entry.request_model, argument.part)
    if model is None:
        raise RuntimeError(f"{entry.ep_id} has no {argument.part} for the argument {argument.name}")
    schema = model.model_json_schema(mode="validation")
    if schema.get("$defs"):
        raise RuntimeError(f"{entry.ep_id}'s {argument.part} model nests models; an argument takes a flat member")
    member = schema.get("properties", {}).get(argument.member)
    if member is None:
        raise RuntimeError(f"{entry.ep_id} has no {argument.part} member {argument.member}")
    member = _non_null(copy.deepcopy(member))
    member.pop("title", None)
    if member.get("default", ...) is None:
        del member["default"]
    return member, argument.part == "path" or argument.member in schema.get("required", ())


def _limit(member: dict[str, Any]) -> dict[str, Any]:
    if member.get("type") != "integer" or member.get("maximum", LIMIT_MAX) < LIMIT_MAX:
        raise RuntimeError("limit narrows an integer member whose maximum is at least 25")
    return {**member, "minimum": 1, "maximum": LIMIT_MAX, "default": LIMIT_DEFAULT}


def _input_schema(spec: ToolSpec, entries: Mapping[int, EndpointEntry], twin: int) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []
    branches: list[dict[str, Any]] = []
    for argument in spec.arguments:
        member, needed = _member_schema(entries[argument.endpoint_id or twin], argument)
        properties[argument.name] = _limit(member) if argument.name == "limit" else member
        if argument.name in spec.one_of:
            branches.append({"required": [argument.name]})  # exactly one, each selecting its endpoint
        elif needed:
            required.append(argument.name)
    schema: dict[str, Any] = {"type": "object"}
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = required
    schema["additionalProperties"] = False
    if branches:
        schema["oneOf"] = branches
    return schema


_ANNOTATION_KEYWORDS = ("description",)
_SCHEMA_MAPS = ("properties", "patternProperties", "$defs", "dependentSchemas")
_SCHEMA_LISTS = ("allOf", "anyOf", "oneOf", "prefixItems")
_SCHEMA_ONE = ("items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames")


def _bare(schema: Any) -> Any:
    """A schema without ``x-episteme-*`` members and descriptions, its refs pointed at ``$defs``. A property *named*
    ``description`` stays: only keywords are dropped."""
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key.startswith("x-episteme-") or key in _ANNOTATION_KEYWORDS:
            continue
        if key == "$ref" and isinstance(value, str):
            out[key] = value.replace("#/components/schemas/", "#/$defs/")
        elif key in _SCHEMA_MAPS and isinstance(value, dict):
            out[key] = {name: _bare(sub) for name, sub in value.items()}
        elif key in _SCHEMA_LISTS and isinstance(value, list):
            out[key] = [_bare(sub) for sub in value]
        elif key in _SCHEMA_ONE:
            out[key] = _bare(value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            yield ref.rsplit("/", 1)[-1]
        for value in node.values():
            yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def _response_schema(document: Mapping[str, Any], entry: EndpointEntry) -> dict[str, Any]:
    operation = document["paths"][entry.path][entry.method.lower()]
    return dict(operation["responses"][str(entry.success_status)]["content"]["application/json"]["schema"])


def output_schema(document: Mapping[str, Any], entries: Sequence[EndpointEntry]) -> dict[str, Any]:
    """The tool's ``outputSchema``: its endpoints' OpenAPI response schemas (one, or ``oneOf`` several), with every
    component they reach under ``$defs``, bare (``_bare``). The root is ``type: object``, which the handshake revisions
    require of an output schema."""
    components = document.get("components", {}).get("schemas", {})
    roots = [_response_schema(document, entry) for entry in entries]
    needed: dict[str, Any] = {}
    pending = [name for root in roots for name in _refs(root)]
    while pending:
        name = pending.pop()
        if name in needed:
            continue
        needed[name] = components[name]
        pending.extend(_refs(components[name]))
    schema: dict[str, Any] = {"type": "object"}
    schema |= {"oneOf": [_bare(r) for r in roots]} if len(roots) > 1 else _bare(roots[0])
    if needed:
        schema["$defs"] = {name: _bare(needed[name]) for name in sorted(needed)}
    return schema


def _json_types(schema: Mapping[str, Any], components: Mapping[str, Any]) -> list[str]:
    """The JSON types a member's schema admits: through a ``$ref``, the branches of ``anyOf``/``oneOf``, a ``type``,
    or the values of a ``const``/``enum``."""
    ref = schema.get("$ref")
    if isinstance(ref, str):
        return _json_types(components[ref.rsplit("/", 1)[-1]], components)
    found: list[str] = []
    for key in ("anyOf", "oneOf"):
        for branch in schema.get(key, ()):
            found += [t for t in _json_types(branch, components) if t not in found]
    declared = schema.get("type")
    if isinstance(declared, str):
        found += [declared] if declared not in found else []
    elif isinstance(declared, list):
        found += [t for t in declared if t not in found]
    values = [schema["const"]] if "const" in schema else list(schema.get("enum", ()))
    for value in values:
        kind = _VALUE_TYPES.get(type(value), "object")
        found += [kind] if kind not in found else []
    if not found:
        raise RuntimeError(f"a response member's schema names no JSON type: {sorted(schema)}")
    return found


_VALUE_TYPES = {str: "string", bool: "boolean", int: "integer", float: "number", type(None): "null", list: "array"}


def _shallow(root: Mapping[str, Any], components: Mapping[str, Any]) -> dict[str, Any]:
    ref = root.get("$ref")
    if isinstance(ref, str):
        root = components[ref.rsplit("/", 1)[-1]]
    if root.get("type") != "object" or not isinstance(root.get("properties"), dict):
        raise RuntimeError("a shallow output schema needs an object response")
    properties: dict[str, Any] = {}
    for name, member in root["properties"].items():
        types_ = _json_types(member, components)
        properties[name] = {"type": types_[0] if len(types_) == 1 else types_}
    shallow: dict[str, Any] = {"type": "object", "properties": properties}
    if root.get("required"):
        shallow["required"] = list(root["required"])
    if root.get("additionalProperties") is False:
        shallow["additionalProperties"] = False
    return shallow


def shallow_output_schema(document: Mapping[str, Any], entries: Sequence[EndpointEntry]) -> dict[str, Any]:
    """The tool's listed ``outputSchema``: each endpoint's response object one level deep (members and their JSON
    types), ``oneOf`` when there are several. Every body the full schema admits, this one admits."""
    components = document.get("components", {}).get("schemas", {})
    roots = [_shallow(_response_schema(document, entry), components) for entry in entries]
    return roots[0] if len(roots) == 1 else {"type": "object", "oneOf": roots}


# ---- the catalog ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RestCall:
    """The REST request a call stands for: its entry, path parameters, query pairs and body."""

    entry: EndpointEntry
    path_params: dict[str, str]
    query: list[tuple[str, str]]
    body: bytes

    @property
    def raw_query(self) -> bytes:
        from urllib.parse import urlencode  # noqa: PLC0415

        return urlencode(self.query).encode("ascii")


def _query_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():  # Draft 2020-12 admits 5.0 as an integer; REST reads 5
        return str(int(value))
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    return str(value)


@dataclass(frozen=True)
class CatalogTool:
    name: str
    spec: ToolSpec
    entries: tuple[EndpointEntry, ...]  # the twin first
    tool: types.Tool
    full_output_schema: dict[str, Any] = field(default_factory=dict, compare=False)  # ADR-065's form; listed nowhere

    @property
    def twin(self) -> EndpointEntry:
        return self.entries[0]

    @property
    def scope(self) -> str:
        scope = self.twin.scope
        if scope is None:
            raise RuntimeError(f"{self.name}'s twin {self.twin.ep_id} names no scope")
        return scope.value

    def tool_name_of(self, member: str) -> str:
        """The argument a REST member came from (a refusal names the tool's argument, not the REST one)."""
        return next((a.name for a in self.spec.arguments if a.member == member), member)

    def call_for(self, arguments: Mapping[str, Any]) -> RestCall:
        """The REST request for ``arguments``, which ``inputSchema`` has already admitted."""
        chosen = next((a.endpoint_id for a in self.spec.arguments if a.endpoint_id and a.name in arguments), None)
        entry = next((e for e in self.entries if e.endpoint_id == chosen), self.twin)
        path: dict[str, str] = {}
        query: list[tuple[str, str]] = []
        body: dict[str, Any] = {}
        for argument in self.spec.arguments:
            if (argument.endpoint_id or self.twin.endpoint_id) != entry.endpoint_id:
                continue
            value = arguments.get(argument.name, LIMIT_DEFAULT if argument.name == "limit" else None)
            if value is None:
                continue
            if argument.part == "path":
                path[argument.member] = str(value)
            elif argument.part == "query":
                query.append((argument.member, _query_value(value)))
            else:
                body[argument.member] = value
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8") if body else b""
        return RestCall(entry, path, query, raw)


@dataclass
class Catalog:
    """The application's tools, in §7.10's order: those whose endpoints are all in its registry."""

    tools: dict[str, CatalogTool] = field(default_factory=dict)

    @classmethod
    def build(
        cls, registry: Sequence[EndpointEntry], document: Mapping[str, Any],
        tool_map: Mapping[str, tuple[int, ...]] = MCP_TOOLS,
    ) -> Catalog:  # fmt: skip
        by_id = {entry.endpoint_id: entry for entry in registry}
        tools: dict[str, CatalogTool] = {}
        for name, endpoint_ids in tool_map.items():
            if not all(i in by_id for i in endpoint_ids):
                continue
            spec = TOOL_SPECS[name]
            entries = tuple(by_id[i] for i in endpoint_ids)
            read_only, destructive, idempotent, open_world = spec.hints
            tool = types.Tool(
                name=name, description=spec.description,
                input_schema=_input_schema(spec, by_id, endpoint_ids[0]),
                output_schema=shallow_output_schema(document, entries),
                annotations=types.ToolAnnotations(
                    read_only_hint=read_only, destructive_hint=destructive, idempotent_hint=idempotent,
                    open_world_hint=open_world,
                ),
            )  # fmt: skip
            tools[name] = CatalogTool(name, spec, entries, tool, output_schema(document, entries))
        return cls(tools)

    def get(self, name: str) -> CatalogTool | None:
        return self.tools.get(name)

    def listed(self, scopes: frozenset[str]) -> list[types.Tool]:
        """``tools/list`` for a key: the tools its scopes reach, in order (a hidden tool still answers when called)."""
        return [t.tool for t in self.tools.values() if t.scope in scopes]

    def input_schema(self, name: str) -> dict[str, Any] | None:
        found = self.tools.get(name)
        return None if found is None else found.tool.input_schema


def catalog_violations(catalog: Catalog, tool_map: Mapping[str, tuple[int, ...]] = MCP_TOOLS) -> list[str]:
    """The rules of §7.10 the catalog breaks: the specs and the map name the same tools in the same order, a
    description is at most 300 characters (the two LLM tools end with the accuracy notice), every input schema is
    closed, ``limit`` is at most 25, no tool takes ``sections``."""
    found: list[str] = []
    if list(TOOL_SPECS) != list(tool_map):
        found.append("the tool specs and the registry's tool map differ in names or order")
    for name, spec in TOOL_SPECS.items():
        if len(spec.description) > DESCRIPTION_MAX:
            found.append(f"{name}: its description is over {DESCRIPTION_MAX} characters")
        if (name in ("summarize_document", "ask_news")) != spec.description.endswith(_CHECK):
            found.append(f"{name}: the accuracy notice ends exactly the two LLM tools' descriptions")
    for name, tool in catalog.tools.items():
        schema = tool.tool.input_schema
        if schema.get("additionalProperties") is not False:
            found.append(f"{name}: its input schema is open")
        limit = schema.get("properties", {}).get("limit")
        if limit is not None and limit.get("maximum") != LIMIT_MAX:
            found.append(f"{name}: limit is not at most {LIMIT_MAX}")
        if "sections" in schema.get("properties", {}):
            found.append(f"{name}: takes sections")
    return found
