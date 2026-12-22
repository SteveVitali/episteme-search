"""The single endpoint registry of Part 01 §1.2.3 and Part 08 §8.6 (REQ-B1-01, REQ-C6-22; invariant I-10).

Routes, the OpenAPI operations and their ``x-episteme-*`` members, the MCP tool map, the ledger's ``endpoint_id``,
class and units, and the registry-driven tests all read ``REGISTRY``. A ticket adds an endpoint by adding one entry
here with its models and handler (ADR-011). EP-01 to EP-18 are registered (M4a.1 added EP-08 to EP-12 and EP-14,
M4a.2 EP-13, M4a.5 EP-18 and ``MCP_TOOLS``).

``check_registry`` is §11.5.1 row 1: every entry has its route and its OpenAPI operation with the registry's
``x-episteme-*`` members; every ``/v1`` route and operation has its entry; every MCP tool maps to entries that name
it, and every entry that names a tool is in its map. The OpenAPI leg reads the application's post-processed document
(``es.api.openapi``, ADR-012). EP-18's route is the SDK's ASGI application, and the document leaves it out: its
JSON-RPC errors (400 ``-32020``, 404 ``-32601``) are not problems, which the document's error rule would require of
an operation, and MCP describes itself (``server/discover``, ``tools/list``; ADR-065).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from es.api.envelope import EnvelopeKind
from es.api.sse import EventStream
from es.api.strict import EndpointRequest

__all__ = [
    "IDEMPOTENT_POSTS",
    "MCP_TOOLS",
    "METERING_VARIANT",
    "OUTSIDE_OPENAPI",
    "PER_TOOL_SCOPE",
    "PUBLIC_ENDPOINTS",
    "REGISTRY",
    "UNITS",
    "EndpointClass",
    "EndpointEntry",
    "Metering",
    "Quota",
    "Scope",
    "check_registry",
    "entry_violations",
    "openapi_members",
    "registry_violations",
    "tools_in",
]


class Scope(StrEnum):
    """§1.3.2's closed list."""

    READ_DOCUMENTS = "read:documents"
    SUMMARIZE_DOCUMENTS = "summarize:documents"
    ASK_QUERY = "ask:query"
    READ_MONITORS = "read:monitors"
    WRITE_MONITORS = "write:monitors"
    READ_USAGE = "read:usage"


class Quota(StrEnum):
    """The daily quotas an entry may charge (Appendix D.2 "Quotas", §1.13)."""

    SEARCH_DAILY = "search_daily"
    READ_DAILY = "read_daily"
    SUMMARY_DAILY = "summary_daily"
    ASK_DAILY = "ask_daily"


class EndpointClass(StrEnum):
    CACHED_READ = "cached_read"
    LIVE_READ = "live_read"
    LIST_PAGE = "list_page"
    SYNTHESIS = "synthesis"
    UNMETERED = "unmetered"


# §8.6: "units follow the class".
UNITS: Mapping[EndpointClass, int] = {
    EndpointClass.CACHED_READ: 1,
    EndpointClass.LIVE_READ: 2,
    EndpointClass.LIST_PAGE: 2,
    EndpointClass.SYNTHESIS: 100,
    EndpointClass.UNMETERED: 0,
}
IDEMPOTENT_POSTS = frozenset({5, 6, 8, 14})  # §1.2.3, §1.8
PUBLIC_ENDPOINTS = frozenset({16, 17})  # §1.2.1: no key, no scope, no quota, no event
PER_TOOL_SCOPE = frozenset({18})  # §1.2.3: "EP-18 resolves it per tool"; authenticated, but no single scope
OUTSIDE_OPENAPI = frozenset({18})  # routed, but no OpenAPI operation: MCP describes itself (ADR-065)


# The ``ctx.extras`` key a handler of an entry with more than one metering variant sets to the variant that served the
# request (EP-01: ``first_page`` or ``later_page``), for step 13 to meter; M3.1's settlement reads it. Step 11 sets it
# first when the entry's ``variant_of`` names the variant from the parsed request.
METERING_VARIANT = "metering_variant"

# (the parsed request) -> the name of the metering variant step 11 charges (§1.2.3 "by variant"; ADR-044 §3).
VariantOf = Callable[[Any], str]


@dataclass(frozen=True)
class Metering:
    """One variant's quota, class and units (§1.2.3: "by variant: first page or later page; generated or cache hit")."""

    variant: str
    quota: Quota | None
    endpoint_class: EndpointClass

    @property
    def units(self) -> int:
        return UNITS[self.endpoint_class]


# (AdmissionContext) -> the response model instance, or the stream whose ``done`` event carries it (EP-06; ADR-052)
Handler = Callable[[Any], Awaitable[BaseModel | EventStream]]


@dataclass(frozen=True)
class EndpointEntry:
    """One catalog row (§1.2.3's members), plus what the application needs to mount and render it."""

    endpoint_id: int
    method: str
    path: str
    success_status: int
    scope: Scope | None
    metering: tuple[Metering, ...]
    mcp_tool: str | None
    idempotent_post: bool
    request_model: type[EndpointRequest]
    response_model: type[BaseModel] | None  # None only for a 204
    handler: Handler
    envelope: EnvelopeKind
    carries_documents: bool = False
    summary: str = ""
    # For an entry with more than one variant, how step 11 picks the one it charges before the handler runs (EP-01 and
    # EP-04: a first page or a later one). None with several variants: the handler chooses its quota inside step 12
    # (EP-05, EP-06; Part 08 §8.6) and charges it through ``es.shell.metering``.
    variant_of: VariantOf | None = None
    # An entry that can stream (EP-06): its events' data by name, in the order of §1.11.3, without ``done`` (the
    # response model) and ``error`` (``Problem``).
    events: Mapping[str, type[BaseModel]] = field(default_factory=dict)

    @property
    def public(self) -> bool:
        """EP-16 and EP-17: no credential; the authenticated admission steps are skipped (§8.6)."""
        return self.endpoint_id in PUBLIC_ENDPOINTS

    @property
    def operation_id(self) -> str:
        return f"ep_{self.endpoint_id:02d}"

    @property
    def ep_id(self) -> str:
        return f"EP-{self.endpoint_id:02d}"


_PARAM = re.compile(r"\{([^}]*)\}")
_SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")
_KEBAB = re.compile(r"^[a-z][a-z0-9-]*(\.json)?$")  # kebab-case; EP-17 serves a file name


def _shape_violations(entry: EndpointEntry) -> list[str]:
    e, found = entry.ep_id, []
    if not 1 <= entry.endpoint_id <= 18:
        found.append(f"{e}: endpoint ids are 1 to 18 (§1.2.1)")
    if entry.method not in {"GET", "POST", "PATCH", "DELETE"}:
        found.append(f"{e}: method {entry.method}")
    if not entry.path.startswith("/v1/"):
        found.append(f"{e}: path outside /v1")
    for segment in entry.path.removeprefix("/v1/").split("/"):
        param = _PARAM.fullmatch(segment)
        if (param is None and _KEBAB.fullmatch(segment) is None) or (param and not _SNAKE.fullmatch(param[1])):
            found.append(f"{e}: segment {segment!r} breaks §1.2.2's naming")
    if entry.success_status not in {200, 201, 204} or (entry.method == "DELETE") != (entry.success_status == 204):
        found.append(f"{e}: success status {entry.success_status} (deletes answer 204, §1.2.2)")
    if (entry.success_status == 204) != (entry.response_model is None):
        found.append(f"{e}: a response model exactly when the success has a body")
    template = set(_PARAM.findall(entry.path))
    path_field = entry.request_model.model_fields.get("path")
    declared = set(getattr(path_field.annotation, "model_fields", {})) if path_field is not None else set()
    if template != declared:
        found.append(f"{e}: path parameters {sorted(template)} differ from the request model's {sorted(declared)}")
    return found


def _access_violations(entry: EndpointEntry) -> list[str]:
    e, found = entry.ep_id, []
    public = entry.public
    if (entry.scope is None) != (public or entry.endpoint_id in PER_TOOL_SCOPE):
        found.append(f"{e}: no scope only for EP-16 and EP-17 (public) and EP-18 (per tool)")
    if public != (entry.envelope is EnvelopeKind.PUBLIC):
        found.append(f"{e}: the public envelope is EP-16's and EP-17's")
    if entry.idempotent_post != (entry.endpoint_id in IDEMPOTENT_POSTS):
        found.append(f"{e}: idempotent_post is true for EP-05, EP-06, EP-08 and EP-14 only")
    if not entry.metering:
        found.append(f"{e}: no metering variant")
    if public and any(m.quota is not None or m.endpoint_class is not EndpointClass.UNMETERED for m in entry.metering):
        found.append(f"{e}: a public endpoint is unmetered with no quota")
    if any(m.endpoint_class is EndpointClass.CACHED_READ for m in entry.metering):
        found.append(f"{e}: no v1 endpoint uses cached_read (§8.6)")
    if len({m.variant for m in entry.metering}) != len(entry.metering):
        found.append(f"{e}: a metering variant is named twice")
    if entry.variant_of is not None and len(entry.metering) < 2:
        found.append(f"{e}: variant_of chooses among several variants only")
    return found


def entry_violations(entry: EndpointEntry) -> list[str]:
    """The rules of §1.2 one entry breaks: ids, naming, statuses, path parameters, scope and metering."""
    return _shape_violations(entry) + _access_violations(entry)


def openapi_members(entry: EndpointEntry) -> dict[str, Any]:
    """The operation-level ``x-episteme-*`` members of §1.4.6, read from the entry (REQ-C6-22)."""

    def one(values: list[str]) -> str | dict[str, str]:
        return (
            values[0]
            if len(entry.metering) == 1
            else dict(zip((m.variant for m in entry.metering), values, strict=True))
        )

    return {
        "x-episteme-scope": entry.scope.value if entry.scope else ("public" if entry.public else "per-tool"),
        "x-episteme-quota": one([m.quota.value if m.quota is not None else "none" for m in entry.metering]),
        "x-episteme-endpoint-class": one([m.endpoint_class.value for m in entry.metering]),
    }


def _routes(app: Any) -> Iterable[tuple[str, str, str | None]]:
    """Every route's (method, path, operation id); a mount or websocket route, which has no methods, is ``*``."""
    for route in app.routes:
        methods = getattr(route, "methods", None) or ("*",)
        for method in sorted(methods):
            yield method, getattr(route, "path", ""), getattr(route, "operation_id", None)


def _surface_violations(app: Any, keyed: Mapping[tuple[str, str], EndpointEntry]) -> list[str]:
    """Registry ↔ route ↔ OpenAPI operation, with the operation's ``x-episteme-*`` members (REQ-C6-22)."""
    found: list[str] = []
    routes = {(method, path): op for method, path, op in _routes(app) if path == "/v1" or path.startswith("/v1/")}
    operations = {
        (method.upper(), path): operation
        for path, item in app.openapi().get("paths", {}).items()
        if path == "/v1" or path.startswith("/v1/")
        for method, operation in item.items()
    }
    for key, entry in keyed.items():
        if entry.endpoint_id in OUTSIDE_OPENAPI:  # an ASGI route (no operation id), and no operation (ADR-065)
            if key not in routes:
                found.append(f"{entry.ep_id}: no route {key[0]} {key[1]}")
            if key in operations:
                found.append(f"{entry.ep_id}: an OpenAPI operation at {key[0]} {key[1]}, which the document leaves out")
            continue
        if routes.get(key, "absent") != entry.operation_id:
            found.append(f"{entry.ep_id}: no route {key[0]} {key[1]} with operation id {entry.operation_id}")
        operation = operations.get(key)
        if operation is None or operation.get("operationId") != entry.operation_id:
            found.append(f"{entry.ep_id}: no OpenAPI operation {entry.operation_id} at {key[0]} {key[1]}")
        elif any(operation.get(k) != v for k, v in openapi_members(entry).items()):
            found.append(f"{entry.ep_id}: the OpenAPI x-episteme members differ from the registry")
    found += [f"a /v1 route outside the registry: {m} {p}" for m, p in sorted(routes.keys() - keyed.keys())]
    found += [
        f"an OpenAPI operation outside the registry: {m} {p}" for m, p in sorted(operations.keys() - keyed.keys())
    ]
    return found


def _mcp_violations(entries: list[EndpointEntry], mcp_tools: Mapping[str, tuple[int, ...]]) -> list[str]:
    """Tool ↔ entries (REQ-C6-22 extended to tool names, REQ-C5-23): each tool maps to one or more entries, each of
    which names it (``get_document``: EP-02, and EP-03 when called with ``url``; Part 07 §7.10); each entry that names
    a tool is among that tool's entries; a tool's first entry is its twin by default."""
    by_id = {entry.endpoint_id: entry for entry in entries}
    found: list[str] = []
    for tool, endpoint_ids in mcp_tools.items():
        if not endpoint_ids:
            found.append(f"MCP tool {tool} maps to no endpoint")
        for endpoint_id in endpoint_ids:
            if endpoint_id not in by_id:
                found.append(f"MCP tool {tool} maps to EP-{endpoint_id:02d}, which is not in the registry")
            elif by_id[endpoint_id].mcp_tool != tool:
                found.append(f"MCP tool {tool} maps to {by_id[endpoint_id].ep_id}, whose entry names another tool")
    found += [
        f"{entry.ep_id}: its MCP tool {entry.mcp_tool} is not in the tool map"
        for entry in entries
        if entry.mcp_tool is not None and entry.endpoint_id not in mcp_tools.get(entry.mcp_tool, ())
    ]
    return found


def registry_violations(entries: Iterable[EndpointEntry]) -> list[str]:
    """The rules the entries break on their own: each entry's, and no id, or method and path, twice."""
    entries = list(entries)
    found = [v for entry in entries for v in entry_violations(entry)]
    if len({entry.endpoint_id for entry in entries}) != len(entries):
        found.append("an endpoint id is registered twice")
    if len({(entry.method, entry.path) for entry in entries}) != len(entries):
        found.append("a method and path are registered twice")
    return found


def check_registry(app: Any, entries: Iterable[EndpointEntry], mcp_tools: Mapping[str, tuple[int, ...]]) -> list[str]:
    """§11.5.1 row 1 and REQ-C6-22: registry ↔ route ↔ OpenAPI operation ↔ MCP tool. Empty when consistent."""
    entries = list(entries)
    keyed = {(entry.method, entry.path): entry for entry in entries}
    return registry_violations(entries) + _surface_violations(app, keyed) + _mcp_violations(entries, mcp_tools)


# The tool map of Part 07 §7.10, in its order (``tools/list``'s): tool name → the endpoints behind it, its twin first.
# The six "required" tools, then the three "recommended" ones. ``es.mcp.catalog`` adds each tool's description, hints
# and argument names; the schemas come from these entries' models.
MCP_TOOLS: Mapping[str, tuple[int, ...]] = {
    "search_news": (1,),
    "get_document": (2, 3),
    "find_similar_documents": (4,),
    "summarize_document": (5,),
    "ask_news": (6,),
    "list_sources": (7,),
    "get_usage": (15,),
    "list_monitors": (9,),
    "list_monitor_matches": (13,),
}


def tools_in(
    entries: Iterable[EndpointEntry], tool_map: Mapping[str, tuple[int, ...]] = MCP_TOOLS
) -> dict[str, tuple[int, ...]]:
    """The tool map an application of ``entries`` without EP-18 checks (one built on part of the registry, as tests
    build): each tool's endpoints among them that name it, and the tools with none left out. An application that
    serves EP-18 checks the whole map (``es.api.app.create_app``); ``es.mcp.catalog`` lists only a tool whose every
    endpoint is present."""
    by_id = {entry.endpoint_id: entry for entry in entries}
    kept = {tool: tuple(i for i in ids if i in by_id and by_id[i].mcp_tool == tool) for tool, ids in tool_map.items()}
    return {tool: ids for tool, ids in kept.items() if ids}


def _build() -> tuple[EndpointEntry, ...]:
    # The routes import this module's types, so they are imported here, once the types exist.
    from es.api.routes.ask import ENTRY as EP_06  # noqa: PLC0415
    from es.api.routes.documents import DOCUMENT_ENTRY as EP_02  # noqa: PLC0415
    from es.api.routes.documents import DOCUMENTS_ENTRY as EP_03  # noqa: PLC0415
    from es.api.routes.mcp import ENTRY as EP_18  # noqa: PLC0415
    from es.api.routes.monitors import ENTRIES as MONITORS  # noqa: PLC0415
    from es.api.routes.openapi import ENTRY as EP_17  # noqa: PLC0415
    from es.api.routes.search import ENTRY as EP_01  # noqa: PLC0415
    from es.api.routes.similar import ENTRY as EP_04  # noqa: PLC0415
    from es.api.routes.sources import ENTRY as EP_07  # noqa: PLC0415
    from es.api.routes.summary import ENTRY as EP_05  # noqa: PLC0415
    from es.api.routes.usage import ENTRY as EP_15  # noqa: PLC0415
    from es.api.routes.versions import ENTRY as EP_16  # noqa: PLC0415

    return (EP_01, EP_02, EP_03, EP_04, EP_05, EP_06, EP_07, *MONITORS, EP_15, EP_16, EP_17, EP_18)


REGISTRY: tuple[EndpointEntry, ...] = _build()
