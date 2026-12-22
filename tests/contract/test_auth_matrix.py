"""Registry-driven scope and suspension matrices (spec Part 01 §1.3.2 to §1.3.4, Part 08 §8.6; REQ-B1-03, REQ-B1-44;
M1.2a AC-5, AC-6).

Both matrices iterate the production registry (``registered()``), so every endpoint a later ticket registers inherits
them with no edit here; at M1.2a the registry holds EP-16 and EP-17, both public (M1.6b adds EP-01 and EP-07, both
``read:documents``; an admitted row reaches their handlers, which read a test database). The same generator runs over
the
fixture entries (a ``write:monitors`` POST shaped as EP-08 and a ``read:documents`` GET shaped as EP-02), which is how
the authenticated rows are exercised before their real endpoints exist. Every response is checked against the
application's OpenAPI document by the test client (§11.5.1 row 2), so the 401 and 403 problems validate. MCP tools
and monitors join the matrices at M4a.1 and M4a.5 (§11.1 "Clauses that close later").
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import pytest

from es.api.registry import PER_TOOL_SCOPE, EndpointEntry, Scope
from es.shell.admission import AdmissionChain, AdmissionContext, Step
from es.shell.keys import ALL_SCOPES
from tests.support.api import (
    FIXTURE_ACCOUNT,
    FixtureKeyStore,
    assert_problem,
    client,
    fixture_app,
    fixture_entries,
    fixture_key,
    registered,
    url,
    valid_params,
)
from tests.support.ask import asking
from tests.support.database import Database


@dataclass(frozen=True)
class Row:
    entry: EndpointEntry
    scopes: frozenset[str]
    admitted: bool  # steps 4 to 7 let the request through

    @property
    def id(self) -> str:
        held = "all" if len(self.scopes) == len(ALL_SCOPES) else ",".join(sorted(self.scopes)) or "none"
        return f"{self.entry.ep_id}[{held}]"


def scope_matrix(entries: Sequence[EndpointEntry]) -> Iterator[Row]:
    """For every authenticated entry with a single scope: a key holding only that scope (admitted), a key holding every
    other scope but it (refused), a key holding each other scope alone (refused) and a key with all six (admitted).
    A public entry: a key with no scope at all is admitted (and so is no key; below)."""
    for entry in entries:
        if entry.public:
            yield Row(entry, frozenset(), True)
            continue
        if entry.endpoint_id in PER_TOOL_SCOPE:  # EP-18 checks per tool (M4a.5)
            continue
        assert entry.scope is not None
        required = entry.scope.value
        yield Row(entry, frozenset(ALL_SCOPES), True)
        yield Row(entry, frozenset({required}), True)
        yield Row(entry, frozenset(ALL_SCOPES) - {required}, False)
        for other in ALL_SCOPES:
            if other != required:
                yield Row(entry, frozenset({other}), False)


def _call(
    entry: EndpointEntry,
    key: str | None,
    store: FixtureKeyStore,
    registry: Sequence[EndpointEntry],
    dsn: str | None = None,
) -> tuple[Any, bool]:
    """(the response, whether the request reached step 8): a hook at the head of step 8 records that steps 4 to 7 let
    it through, whatever the entry's own validation then makes of the (empty) request."""
    reached: list[bool] = []

    async def at_validation(_: AdmissionContext) -> None:
        reached.append(True)

    chain = AdmissionChain()
    chain.install(Step.VALIDATION, at_validation)
    wired = asking(dsn, FIXTURE_ACCOUNT) if dsn is not None else {}  # what the handlers need: a database, Claude
    app = fixture_app(keys=store, registry=tuple(registry), chain=chain, **wired)
    response = client(app, key=key).request(
        entry.method, url(entry), params=valid_params(entry), json={} if entry.method == "POST" else None
    )
    return response, bool(reached)


def _run(rows: Sequence[Row], registry: Sequence[EndpointEntry], dsn: str | None = None) -> None:
    for row in rows:
        store = FixtureKeyStore()
        key = fixture_key(1)
        store.add(key, scopes=row.scopes)
        response, admitted = _call(row.entry, key, store, registry, dsn)
        assert admitted is row.admitted, (row.id, response.status_code, response.text)
        if row.admitted:
            assert response.status_code < 500, (row.id, response.text)
        else:
            body = assert_problem(response, "insufficient-scope")
            assert body["required_scope"] == row.entry.scope.value, row.id  # type: ignore[union-attr]


def test_the_scope_list_is_closed_and_has_no_wildcard() -> None:
    assert list(ALL_SCOPES) == [s.value for s in Scope] == [
        "read:documents", "summarize:documents", "ask:query", "read:monitors", "write:monitors", "read:usage",
    ]  # fmt: skip
    assert not any("*" in s for s in ALL_SCOPES)


def test_the_scope_matrix_over_every_registered_entry(db: Database) -> None:
    rows = list(scope_matrix(registered()))
    assert {r.entry.endpoint_id for r in rows} >= {e.endpoint_id for e in registered() if e.endpoint_id != 18}
    _run(rows, registered(), db.dsn)


def test_the_scope_matrix_over_the_fixture_entries() -> None:
    entries = fixture_entries()
    rows = list(scope_matrix(entries))
    assert sum(not r.admitted for r in rows) == 2 * 6  # per scoped entry: all-but-it, and each of the five others
    _run(rows, entries)


@pytest.mark.parametrize("entries", [registered(), fixture_entries()], ids=["registry", "fixture"])
def test_a_suspended_account_is_refused_on_every_authenticated_entry_and_the_public_ones_stay_public(
    entries: Sequence[EndpointEntry],
) -> None:
    for entry in entries:
        store = FixtureKeyStore()
        key = fixture_key(1)
        store.add(key, account_status="suspended")
        response, admitted = _call(entry, key, store, entries)
        assert admitted is entry.public, entry.ep_id
        if entry.public:
            assert response.status_code == entry.success_status, entry.ep_id
            assert store.lookups == 0
        else:
            assert_problem(response, "account-suspended")
            assert store.lookups == 1


@pytest.mark.parametrize("entries", [registered(), fixture_entries()], ids=["registry", "fixture"])
def test_every_authenticated_entry_needs_a_key(entries: Sequence[EndpointEntry]) -> None:
    for entry in entries:
        response, admitted = _call(entry, None, FixtureKeyStore(), entries)
        assert admitted is entry.public, entry.ep_id
        if entry.public:
            assert response.status_code == entry.success_status, entry.ep_id
        else:
            assert_problem(response, "unauthenticated")
            assert response.headers["www-authenticate"] == 'Bearer realm="episteme-search"'


def test_the_scope_matrix_over_every_mcp_tool() -> None:
    """REQ-B1-03's MCP leg (M4a.5): each tool checks its twin's scope per call (§7.10), whatever ``tools/list``
    showed. A key holding only that scope passes step 7 (no database here, so the twin then answers 503); one holding
    every other scope is refused ``insufficient-scope`` as a tool error naming the scope."""
    from es.api.registry import MCP_TOOLS, REGISTRY
    from tests.support.mcp import call_tool

    arguments = {"search_news": {"query": "harbor"}, "get_document": {"url": "https://a.example/story"},
                 "find_similar_documents": {"document_id": f"doc_{FIXTURE_ACCOUNT}"},
                 "summarize_document": {"document_id": f"doc_{FIXTURE_ACCOUNT}"}, "ask_news": {"question": "harbor"},
                 "list_monitor_matches": {"monitor_id": f"mon_{FIXTURE_ACCOUNT}"}}  # fmt: skip
    for tool, ids in MCP_TOOLS.items():
        scope = next(e for e in REGISTRY if e.endpoint_id == ids[0]).scope
        assert scope is not None
        for held, admitted in ((frozenset({scope.value}), True), (frozenset(ALL_SCOPES) - {scope.value}, False)):
            store = FixtureKeyStore()
            key = fixture_key(1)
            store.add(key, scopes=held)
            result = call_tool(fixture_app(keys=store, registry=registered()), key, tool, arguments.get(tool, {}))
            assert result.is_error and result.structured_content is not None, tool
            slug = result.structured_content["type"].rsplit("/", 1)[-1]
            assert slug == ("service-unavailable" if admitted else "insufficient-scope"), (tool, slug)
            if not admitted:
                assert result.structured_content["required_scope"] == scope.value
