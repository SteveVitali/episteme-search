"""The body extractor of S4 (spec Part 04 §4.6 "Extractor"; REQ-A3-28, REQ-C3-07).

``trafilatura==2.0.0`` (hash-locked in ``uv.lock``) called with the immutable parameter set ``default-v1``:
``bare_extraction(tree, url, with_metadata=False, include_comments=False, include_tables=True, favor_precision=False,
favor_recall=False)``. The parameter sets are ``configs.json``, ported unchanged from Episteme-r2's
``sidecar/extraction/configs.json`` at the commit HUMAN-H21 pins; a set is never edited. A new trafilatura version,
a changed parameter or a per-host ``prune_xpath`` profile is a new ``extraction_vid`` (a new ``config_id`` or a new
version), shipped only with a committed PASS of ``extraction-gate`` (``eval/results/extraction-gate/``).
Field values come from the head parser (``es.sources.ccnews.metadata``), so trafilatura's metadata stays off.
"""

from __future__ import annotations

import json
import re
from importlib.metadata import version
from pathlib import Path
from typing import Any

from lxml.html import HtmlElement
from trafilatura.core import bare_extraction

__all__ = [
    "CONFIGS",
    "CONFIG_ID",
    "EXTRACTION_VID",
    "TRAFILATURA_VERSION",
    "check_installed",
    "extract_body",
    "extraction_vid",
    "load_configs",
]

TRAFILATURA_VERSION = "2.0.0"
CONFIG_ID = "default-v1"
PARAMS = frozenset(("include_comments", "include_tables", "favor_precision", "favor_recall", "prune_xpath"))
_CONFIG_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")


def extraction_vid(trafilatura_version: str, config_id: str) -> str:
    """The recorded version of one extractor and parameter set: ``trafilatura-<version>/<config_id>``."""
    return f"trafilatura-{trafilatura_version}/{config_id}"


EXTRACTION_VID = extraction_vid(TRAFILATURA_VERSION, CONFIG_ID)


def load_configs(path: Path) -> dict[str, dict[str, Any]]:
    """The declared parameter sets, refusing an unknown parameter or a malformed ``config_id``."""
    configs: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    for config_id, params in configs.items():
        if not _CONFIG_ID.fullmatch(config_id) or not isinstance(params, dict) or set(params) - PARAMS:
            raise ValueError(f"configs.json: bad config {config_id!r}")
    return configs


CONFIGS = load_configs(Path(__file__).with_name("configs.json"))


def check_installed() -> None:
    """Refuse to run with a trafilatura other than the one the vid names (a version change needs a new vid)."""
    installed = version("trafilatura")
    if installed != TRAFILATURA_VERSION:
        raise RuntimeError(f"trafilatura {installed} is installed; {EXTRACTION_VID} needs {TRAFILATURA_VERSION}")


def extract_body(tree: HtmlElement, url: str | None, config_id: str = CONFIG_ID) -> str | None:
    """The extracted body of a parsed page, or None when nothing was extracted. The tree is the head parser's own
    parse (``trafilatura.utils.load_html``), read by that parser before this call; trafilatura cleans a copy."""
    document = bare_extraction(tree, url=url, with_metadata=False, **CONFIGS[config_id])
    text = getattr(document, "text", None) if document is not None else None
    return text if isinstance(text, str) and text.strip() else None
