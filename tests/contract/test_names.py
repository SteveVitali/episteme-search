"""REQ-B1-43: no path, scope, problem slug, header, id prefix or MCP tool name here reuses an Episteme `/v1` name with
a different meaning (Part 01 §1.15). The lists are read from §1.15's "Name lists" table in the spec, so the test and
the spec cannot drift. A name in the "Episteme only" column fails; a shared name passes. Tool names join at M4a (the
tool map is empty until M4a.5).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from es.api.app import create_app
from es.api.problems import PROBLEMS
from es.api.registry import MCP_TOOLS, REGISTRY, EndpointEntry, Scope
from es.ids import IdPrefix
from tests.support.api import fixture_entries

ROOT = Path(__file__).resolve().parents[2]
SPEC = (ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")
KINDS = ("Problem slugs", "Scopes", "Paths", "Headers", "Id prefixes", "MCP tools")


def name_lists() -> dict[str, tuple[list[str], list[str]]]:
    """§1.15's table: kind → (shared, Episteme only), each cell's backticked names."""
    start = SPEC.index("**Name lists for the lint of REQ-B1-43**")
    table = SPEC[start : SPEC.index("\n---", start)]
    lists: dict[str, tuple[list[str], list[str]]] = {}
    for line in table.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0] in KINDS:
            lists[cells[0]] = (re.findall(r"`([^`]+)`", cells[1]), re.findall(r"`([^`]+)`", cells[2]))
    return lists


def _pattern(name: str) -> re.Pattern[str]:
    """``…`` stands for anything after; ``{x}`` for any one segment (a literal or a template)."""
    parts = re.split(r"(\{[^}]+\}|…)", name)
    body = "".join({"…": ".*"}.get(p, "[^/]+" if p.startswith("{") else re.escape(p)) for p in parts)
    return re.compile(f"^{body}$")


def code_headers() -> set[str]:
    """Every ``Episteme-…`` header name written in the product code, so a header the code emits but the document does
    not declare is still checked (the standard headers it emits, such as ``Retry-After`` and ``Sunset``, are not
    Episteme's to reuse)."""
    pattern = re.compile(r"[\"']((?:Episteme|X-Episteme)-[A-Za-z-]+)[\"']")
    return {m for path in (ROOT / "es").rglob("*.py") for m in pattern.findall(path.read_text(encoding="utf-8"))}


def names_here(registry: Sequence[EndpointEntry], mcp_tools: Mapping[str, tuple[int, ...]]) -> dict[str, set[str]]:
    """The names this API uses, by kind: the registry's paths and scopes, the problem slugs, the headers of the OpenAPI
    document and of the code, the id prefixes and the MCP tools."""
    doc = create_app(registry=registry, mcp_tools=dict(mcp_tools)).openapi()
    headers = (
        set(doc["components"]["headers"])
        | code_headers()
        | {p["name"] for p in doc["components"]["parameters"].values() if p["in"] == "header"}
    )
    return {
        "Problem slugs": set(PROBLEMS),
        "Scopes": {s.value for s in Scope} | {e.scope.value for e in registry if e.scope is not None},
        "Paths": {e.path for e in registry},
        "Headers": headers,
        "Id prefixes": {f"{p.value}_" for p in IdPrefix},
        "MCP tools": set(mcp_tools) | {e.mcp_tool for e in registry if e.mcp_tool is not None},
    }


def name_violations(names: Mapping[str, set[str]]) -> list[str]:
    lists = name_lists()
    found = []
    for kind, used in names.items():
        _, episteme_only = lists[kind]
        found += [f"{kind}: {name} reuses Episteme's {other} (§1.15)" for name in sorted(used)
                  for other in episteme_only if _pattern(other).fullmatch(name)]  # fmt: skip
    return found


def test_the_lists_are_read_from_the_spec() -> None:
    lists = name_lists()
    assert set(lists) == set(KINDS)
    assert "not-entitled" in lists["Problem slugs"][1] and "invalid-request" in lists["Problem slugs"][0]
    assert "/v1/watchlists…" in lists["Paths"][1] and "search_stories" in lists["MCP tools"][1]


def test_no_name_here_overlaps_an_episteme_only_name() -> None:
    assert name_violations(names_here(REGISTRY, MCP_TOOLS)) == []


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("Problem slugs", "not-entitled"),
        ("Paths", "/v1/watchlists"),
        ("Paths", "/v1/stories/{story_id}/ask"),
        ("Paths", "/v1/sources/{source_id}"),
        ("Headers", "Episteme-Overage-Billed"),
        ("Id prefixes", "wl_"),
        ("MCP tools", "search_stories"),
        ("MCP tools", "ask"),
    ],
)
def test_a_planted_overlap_outside_the_shared_column_fails(kind: str, name: str) -> None:
    names = names_here(REGISTRY, MCP_TOOLS)
    names[kind] = names[kind] | {name}
    assert [v for v in name_violations(names) if f"{kind}: {name} reuses" in v]


def test_a_registry_entry_on_an_episteme_only_path_or_tool_fails() -> None:
    """Through the registry itself: a fixture entry on Episteme's watchlist path, and EP-02 (M2.1) naming its `ask`
    tool."""
    _, create, _read = fixture_entries()
    on_watchlists = replace(create, path="/v1/watchlists")
    names = names_here((*(e for e in REGISTRY if e.endpoint_id != create.endpoint_id), on_watchlists), MCP_TOOLS)
    assert "Paths: /v1/watchlists reuses Episteme's /v1/watchlists… (§1.15)" in name_violations(names)
    tool = replace(next(e for e in REGISTRY if e.endpoint_id == 2), mcp_tool="ask")
    tools = {name: tuple(i for i in ids if i != 2) for name, ids in MCP_TOOLS.items()}
    names = names_here((*(e for e in REGISTRY if e.endpoint_id != 2), tool), {**tools, "ask": (2,)})
    assert "MCP tools: ask reuses Episteme's ask (§1.15)" in name_violations(names)


# §1.12.5 and the shared-names table ("on webhooks"): the headers of an outbound delivery, which the OpenAPI document
# of the REST surface does not hold (M4a.4 writes them).
WEBHOOK_HEADERS = frozenset({"Episteme-Signature", "Episteme-Event", "Episteme-Delivery-Id"})


def test_the_code_s_episteme_headers_are_all_documented() -> None:
    """The headers the code writes are the ones the document declares, or §1.12.5's three on a webhook delivery:
    none is emitted undocumented."""
    doc = create_app().openapi()
    documented = set(doc["components"]["headers"]) | {
        p["name"] for p in doc["components"]["parameters"].values() if p["in"] == "header"
    }
    assert code_headers() and code_headers() <= documented | WEBHOOK_HEADERS
    assert not WEBHOOK_HEADERS & documented  # never a REST response's header


def test_shared_names_pass() -> None:
    names: dict[str, set[str]] = {kind: set() for kind in KINDS}
    names["Paths"] = {"/v1/sources", "/v1/versions", "/v1/openapi.json"}
    names["Headers"] = {"Episteme-Api-Version", "Episteme-Request-Id", "Idempotency-Key"}
    assert name_violations(names) == []
