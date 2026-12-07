"""The product's body extractor as the ported gate calls it (spec Part 04 §4.6 "Gate"; REQ-A3-28, REQ-C3-07).

``benchmark_gate.py`` is a ported file, kept byte-identical to its pin: it imports a module named ``extractor`` from
``APP_DIR`` and calls ``extract({html, url, config_id})``. This module answers through the same code the ``extract``
service runs: the page is parsed by ``es.sources.ccnews.page.parse_page`` and its body extracted by
``es.sources.ccnews.extraction.extract_body`` with the declared parameter set. The head parser, not trafilatura,
supplies metadata in this service (§4.6), so ``title``, ``author`` and ``date`` are null (the gate's field-agreement
diagnostic is never gating).
"""

from __future__ import annotations

import time
from importlib.metadata import version
from typing import Any

from es.sources.ccnews.extraction import CONFIGS, extract_body
from es.sources.ccnews.page import parse_page

EXTRACTOR = "trafilatura"
EXTRACTOR_VERSION = f"{EXTRACTOR}:{version(EXTRACTOR)}"


class ContractError(ValueError):
    """A request outside the gate's contract."""


def extract(request: dict[str, Any]) -> dict[str, Any]:
    html, url, config_id = request.get("html"), request.get("url"), request.get("config_id")
    if not isinstance(html, str) or not html.strip():
        raise ContractError("html must be a non-empty string")
    if not isinstance(config_id, str) or config_id not in CONFIGS:
        raise ContractError(f"unknown config_id {config_id!r}")
    started = time.perf_counter()
    page = parse_page(html)
    text = extract_body(page.tree, url if isinstance(url, str) else None, config_id) if page is not None else None
    return {
        "extractor": EXTRACTOR,
        "extractor_version": EXTRACTOR_VERSION,
        "config_id": config_id,
        "status": "ok" if text else "empty",
        "text": text,
        "title": None,
        "author": None,
        "date": None,
        "sitename": None,
        "categories": [],
        "tags": [],
        "duration_ms": round((time.perf_counter() - started) * 1000),
    }
