"""Where the extraction gate's files live (spec Part 04 §4.6 "Gate"; ADR-007).

- ``ops/ci/extraction_gate/``: ``benchmark_gate.py``, ``gate.json`` and ``fetch_benchmark.sh``, ported unchanged from
  Episteme-r2's ``sidecar/extraction/`` at the commit HUMAN-H21 pins (``PORTED_SHA256``), and ``app/extractor.py``, the
  product extractor as the gate calls it.
- ``eval/results/extraction-gate/trafilatura-<version>/<config_id>.json``: the committed gate result of each
  ``extraction_vid`` in use, one file per parameter set (the gate reads every file of the version's directory).
"""

from __future__ import annotations

from es.sources.ccnews.extraction import CONFIG_ID, TRAFILATURA_VERSION
from tests.support.pins import REPO_ROOT

GATE_DIR = REPO_ROOT / "ops" / "ci" / "extraction_gate"
GATE_APP = GATE_DIR / "app"
COMMITTED_ROOT = REPO_ROOT / "eval" / "results" / "extraction-gate"
COMMITTED_DIR = COMMITTED_ROOT / f"trafilatura-{TRAFILATURA_VERSION}"
COMMITTED_RESULT = COMMITTED_DIR / f"{CONFIG_ID}.json"

# SHA-256 of the files ported unchanged (read at the pin 7f69402d120c8fddb40e2c7ac20112b30aee2550).
PORTED_SHA256 = {
    "ops/ci/extraction_gate/benchmark_gate.py": "07e3d322378971aa27c91c4c6db49c885dcc57d516d1e86581d2f8b5c10443b7",
    "ops/ci/extraction_gate/gate.json": "c86464529f6bc91568e92dade2374d83167d90c4e447f687038f5191ada194e4",
    "ops/ci/extraction_gate/fetch_benchmark.sh": "697d2c5e2cefc7a1bfda50ba2c1598f2d01d7988c6b621655419b347afb93566",
    "es/sources/ccnews/configs.json": "235fa7790ba8c8bfb34b367b29e6ace476c8ad61a4cbfd15649dd2b210af1277",
}
