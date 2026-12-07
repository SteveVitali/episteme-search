"""The extractor and its recorded version (spec Part 04 §4.6 "Extractor" and "Gate"; REQ-A3-28, REQ-C3-07; M0.6
AC 3 and 4).

A trafilatura version or a parameter change without a new ``extraction_vid`` fails here: the vid names the installed
version, the parameter set is the ported, immutable ``configs.json``, and the committed gate result of the vid in use
records that version and those parameters. The ported gate files are byte for byte the pinned files.
"""

from __future__ import annotations

import hashlib
import json
from importlib.metadata import version
from typing import Any

import pytest

from es.sources.ccnews import extraction
from es.sources.ccnews.extraction import CONFIG_ID, CONFIGS, EXTRACTION_VID, TRAFILATURA_VERSION
from es.sources.ccnews.observe import observe
from es.sources.ccnews.page import parse_page
from tests.support.extraction_gate import COMMITTED_DIR, COMMITTED_RESULT, PORTED_SHA256
from tests.support.pins import REPO_ROOT
from tests.support.s4records import s4_records

DEFAULT_V1 = {"include_comments": False, "include_tables": True, "favor_precision": False, "favor_recall": False}


def test_the_vid_names_the_installed_trafilatura_and_the_parameter_set() -> None:
    assert version("trafilatura") == TRAFILATURA_VERSION  # a lock change to another version needs a new vid
    assert EXTRACTION_VID == f"trafilatura-{version('trafilatura')}/{CONFIG_ID}" == "trafilatura-2.0.0/default-v1"
    extraction.check_installed()


def test_check_installed_refuses_another_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extraction, "version", lambda name: "2.4.0")
    with pytest.raises(RuntimeError, match=r"needs 2\.0\.0"):
        extraction.check_installed()


def test_default_v1_is_the_spec_call_and_never_changes() -> None:
    assert CONFIGS[CONFIG_ID] == DEFAULT_V1


def test_extract_body_calls_trafilatura_with_default_v1_and_metadata_off(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    real = extraction.bare_extraction  # type: ignore[attr-defined]

    def recording(tree: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return real(tree, **kwargs)

    monkeypatch.setattr(extraction, "bare_extraction", recording)
    record = s4_records()["guard-article"]
    page = parse_page(record.payload)
    assert page is not None
    assert extraction.extract_body(page.tree, record.target_uri)
    assert calls == [{"url": record.target_uri, "with_metadata": False, **DEFAULT_V1}]


@pytest.mark.parametrize("key", ["guard-article", "date-jsonld", "guard-menu-video"])
def test_every_observation_carries_the_vid(key: str) -> None:
    result = observe(s4_records()[key])
    assert getattr(result, "extraction_vid", None) == EXTRACTION_VID


@pytest.mark.parametrize("path", sorted(PORTED_SHA256))
def test_ported_files_are_unchanged(path: str) -> None:
    """benchmark_gate.py, gate.json, fetch_benchmark.sh and configs.json byte-identical to their pins (§4.6: ported
    with logic and outputs unchanged; a parameter set is never edited)."""
    assert hashlib.sha256((REPO_ROOT / path).read_bytes()).hexdigest() == PORTED_SHA256[path]


def test_a_committed_gate_result_records_the_vid_in_use() -> None:
    """One committed PASS per parameter set of the installed version, recording that version and those parameters:
    a changed parameter or version without a new committed result fails here (and in extraction-gate)."""
    results = sorted(COMMITTED_DIR.glob("*.json"))
    assert [p.name for p in results] == [f"{c}.json" for c in sorted(CONFIGS)]
    committed = json.loads(COMMITTED_RESULT.read_text(encoding="utf-8"))
    notes = json.loads(committed["notes"])
    assert committed["parameter_id"] == CONFIG_ID
    assert committed["model_version_under_test"] == f"trafilatura:{TRAFILATURA_VERSION}"
    assert committed["verdict"] == "PASS"
    assert notes["config_params"] == CONFIGS[CONFIG_ID]
    assert notes["config_params_sha256"] == hashlib.sha256(json.dumps(DEFAULT_V1, sort_keys=True).encode()).hexdigest()
    gate = json.loads((REPO_ROOT / "ops/ci/extraction_gate/gate.json").read_text(encoding="utf-8"))
    assert committed["value"] >= gate["mean_f1_floor"]
    assert notes["share_below_page_floor"] <= gate["max_share_below_page_floor"]
    assert notes["benchmark"] == f"{gate['benchmark']['repo']}@{gate['benchmark']['commit']}"
