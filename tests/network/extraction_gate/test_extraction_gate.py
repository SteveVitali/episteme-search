"""The extraction gate (spec Part 04 §4.6 "Gate", §11.6; REQ-A3-28, REQ-C3-07; M0.6 AC 4).

Selected only by the `extraction-gate` job, which fetches the benchmark at setup (the job's one network step) and
passes its directory in ``ES_EXTRACTION_BENCH``. The test then puts the socket guard back on: the gate runs offline.
It runs the ported ``benchmark_gate.py`` unchanged, in process, with ``--committed``: exit 0 only when every declared
parameter set passes the floors of ``gate.json`` and the committed result records the same measurement.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tests.support.extraction_gate import COMMITTED_DIR, GATE_APP, GATE_DIR

pytestmark = pytest.mark.network
GATE_BUDGET_SECONDS = 240  # §11.6: the gate runs in at most 4 minutes (the fetch at setup aside)


def test_gate_passes_and_matches_the_committed_result(
    socket_guard: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = os.environ.get("ES_EXTRACTION_BENCH", "")
    if not bench or not Path(bench, "ground-truth.json").is_file():
        pytest.fail("ES_EXTRACTION_BENCH names no fetched benchmark: the extraction-gate job fetches it at setup")
    socket_guard.lifted = False  # fetched at setup; the gate itself makes no network call
    monkeypatch.setenv("APP_DIR", str(GATE_APP))
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("benchmark_gate", GATE_DIR / "benchmark_gate.py")
    assert spec is not None and spec.loader is not None
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    started = time.monotonic()
    code = gate.main(["--bench", bench, "--out", str(tmp_path), "--committed", str(COMMITTED_DIR)])
    elapsed = time.monotonic() - started
    assert code == 0, "extraction-gate failed: see the lines above (a floor, or the committed result differs)"
    assert elapsed <= GATE_BUDGET_SECONDS, f"the gate took {elapsed:.0f} s; §11.6 gives it at most 4 minutes"
