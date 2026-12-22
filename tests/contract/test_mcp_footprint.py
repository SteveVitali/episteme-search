"""The MCP footprint budgets of Part 07 §7.11 on the committed fixture, with the o200k proxy (REQ-C5-26; M4a.6,
ADR-066).

The proxy is tiktoken's ``o200k_base``, loaded offline from ``data/tokenizers/o200k_base``
(``tests.support.footprint``): a relative budget, never Claude's own count. Two budgets:

- the ``content`` of a 10-hit ``search_news`` page, rendered by ``es.mcp.render`` from each of the fixture's 40 pages:
  mean ≤ 1,500 and p95 (nearest rank) ≤ 1,800;
- ``tools/list`` for a key that sees every tool, as the SDK's client receives it: ≤ 6,500.

The fixture is synthetic and deterministic; its committed copy must equal a rebuild, and every page must be a body
EP-01 could send (its full schema). The measured figures go to ``build/footprint/report.json`` (git-ignored) for the
stage's exit report.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import jsonschema

from es.api.registry import MCP_TOOLS, REGISTRY
from es.mcp.catalog import Catalog
from es.mcp.render import render
from tests.support.api import FIXTURE_KEY, fixture_app, fixture_keys
from tests.support.footprint import FIXTURE, build_fixture, fixture_text, mean_and_p95, read_fixture, tokens
from tests.support.mcp import mcp_session

CONTENT_MEAN_MAX = 1_500  # §7.11's table, "Budget on the committed fixture"
CONTENT_P95_MAX = 1_800
TOOLS_LIST_MAX = 6_500
REPORT = Path(__file__).resolve().parents[2] / "build" / "footprint" / "report.json"


def _report(**figures: Any) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    found = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    REPORT.write_text(json.dumps({**found, **figures}, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_the_committed_fixture_is_its_generators_output() -> None:
    assert FIXTURE.read_text(encoding="utf-8") == fixture_text(build_fixture()), (
        "rebuild with `uv run --no-sync python -m tests.support.footprint`"
    )


def test_the_proxy_counts_as_o200k_does() -> None:
    """The committed encoding is o200k_base: a few strings whose counts are known."""
    assert tokens("") == 0
    assert tokens("hello world") == 2
    assert tokens("Metadata and links only; article text is never returned. Cite by URL.") == 15


def test_search_news_content_is_within_its_budgets_on_the_fixture() -> None:
    pages = read_fixture()
    app = fixture_app(registry=REGISTRY, keys=fixture_keys())
    full = Catalog.build(REGISTRY, app.openapi()).tools["search_news"].full_output_schema
    validator = jsonschema.Draft202012Validator(full)
    counts = []
    for page in pages:
        validator.validate(page)
        assert len(page["edges"]) == 10
        counts.append(tokens(render("search_news", page)))
    mean, p95 = mean_and_p95(counts)
    _report(search_news_content={"pages": len(counts), "mean": round(mean, 1), "p95": p95, "max": max(counts),
                                 "budget_mean": CONTENT_MEAN_MAX, "budget_p95": CONTENT_P95_MAX})  # fmt: skip
    assert mean <= CONTENT_MEAN_MAX, mean
    assert p95 <= CONTENT_P95_MAX, p95


def test_tools_list_is_within_its_budget() -> None:
    async def listed() -> dict[str, Any]:
        async with mcp_session(fixture_app(registry=REGISTRY, keys=fixture_keys()), FIXTURE_KEY) as client:
            result = await client.list_tools()
            return result.model_dump(mode="json", by_alias=True, exclude_none=True)

    result = anyio.run(listed)
    assert [t["name"] for t in result["tools"]] == list(MCP_TOOLS)  # every tool: the key holds every scope
    count = tokens(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    # The same list with §7.10's full schemas, measured for D-M4a.6-1 and the exit report; not a budget (ADR-066).
    full = Catalog.build(REGISTRY, fixture_app(registry=REGISTRY, keys=fixture_keys()).openapi()).tools
    with_full = {
        **result,
        "tools": [{**t, "outputSchema": full[t["name"]].full_output_schema} for t in result["tools"]],
    }
    full_count = tokens(json.dumps(with_full, ensure_ascii=False, separators=(",", ":")))
    _report(tools_list={"tokens": count, "budget": TOOLS_LIST_MAX, "tools": len(result["tools"]),
                        "tokens_with_full_output_schemas": full_count})  # fmt: skip
    assert count <= TOOLS_LIST_MAX, count
    assert full_count > count  # the listed schemas are the shallow ones
