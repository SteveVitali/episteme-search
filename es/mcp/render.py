"""The ``content`` text of a tool result: one block rendered from the ``/v1`` body (Part 07 §7.11).

``RENDERERS`` maps a tool to its renderer; a tool without one gets ``compact_json``, the body as deterministic compact
JSON (sorted members, no spaces). M4a.6 owns the per-tool grammars of §7.11, the notice lines and the footprint budgets
and adds them here: this ticket fixes only the dispatch (ADR-065), so a renderer joins without touching the façade.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

__all__ = ["RENDERERS", "Renderer", "compact_json", "render"]

Renderer = Callable[[str, Mapping[str, Any]], str]


def compact_json(_tool: str, body: Mapping[str, Any]) -> str:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


RENDERERS: dict[str, Renderer] = {}


def render(tool: str, body: Mapping[str, Any]) -> str:
    """The text block of ``tool``'s successful result."""
    return RENDERERS.get(tool, compact_json)(tool, body)
