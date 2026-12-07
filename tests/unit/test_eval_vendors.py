"""The vendor record gate (spec Part 10 §10.15; REQ-F3-16, REQ-D3-07; M1.8a AC-4). Tier 1: no network, no key.

The committed record's verdicts are the operator's (HUMAN-H4), so these tests gate a passing stand-in record
(``tests/support/eval_record.py``) and variants of it, never the committed verdicts.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from es_eval import vendors
from es_eval.vendors import VendorRefusedError, require_pass

from tests.support.eval_record import write_passing_record


@pytest.fixture
def record(tmp_path: Path) -> dict[str, Any]:
    return vendors.load_record(write_passing_record(tmp_path))


def _with(record: dict[str, Any], change: dict[str, Any]) -> dict[str, Any]:
    changed = copy.deepcopy(record)
    for path, value in change.items():
        *parents, last = path.split("/")
        node = changed
        for part in parents:
            node = node[part]
        node[last] = value
    return changed


@pytest.mark.parametrize(
    ("provider", "model"),
    [("openai", "gpt-6-luna"), ("openai", "gpt-6.1-terra"), ("openai", "gpt-6.2-sol"), ("google", "gemini-4-carbon")],
)
def test_a_recorded_pass_lets_the_call_through(record: dict[str, Any], provider: str, model: str) -> None:
    require_pass(record, provider, model)


@pytest.mark.parametrize(
    ("change", "provider", "model", "why"),
    [
        ({}, "mistral", "large-3", "mistral: no recorded pass"),  # a vendor the record does not hold
        ({}, "openai", "gpt-7", "openai/gpt-7: no recorded pass"),  # a model it does not hold
        ({"openai/verdict": "pending"}, "openai", "gpt-6-luna", "openai: no recorded pass"),
        ({"openai/models/gpt-6-luna/verdict": "fail"}, "openai", "gpt-6-luna", "no recorded pass"),
        ({"openai/statement_read": ""}, "openai", "gpt-6-luna", "no statement_read date"),
        ({"openai/models/gpt-6-luna/prices_read": " "}, "openai", "gpt-6-luna", "no prices_read date"),
    ],
)
def test_no_recorded_pass_no_call(
    record: dict[str, Any], change: dict[str, Any], provider: str, model: str, why: str
) -> None:
    with pytest.raises(VendorRefusedError, match=why):
        require_pass(_with(record, change), provider, model)


def test_gemini_calls_only_gemini_4_carbon_even_when_the_record_passes_another(record: dict[str, Any]) -> None:
    other = _with(record, {"google/models/gemini-4-pro": dict(record["google"]["models"]["gemini-4-carbon"])})
    require_pass(other, "google", "gemini-4-carbon")
    with pytest.raises(VendorRefusedError, match="Gemini calls only gemini-4-carbon"):
        require_pass(other, "google", "gemini-4-pro")


@pytest.mark.parametrize(
    "change",
    [{"google/billing": "unrecorded"}, {"google/billing": "free"}, {"google/billing_read": ""}],
)
def test_gemini_is_refused_without_a_recorded_billed_project(record: dict[str, Any], change: dict[str, Any]) -> None:
    """No free-tier or Contributor call can succeed: the client checks the recorded billing state (§10.15)."""
    with pytest.raises(VendorRefusedError, match="billing"):
        require_pass(_with(record, change), "google", "gemini-4-carbon")


def test_xai_is_never_called_whatever_the_record_says(record: dict[str, Any]) -> None:
    forged = _with(record, {"xai/verdict": "pass", "xai/models": {"grok-5": {"verdict": "pass", "prices_read": "x"}}})
    with pytest.raises(VendorRefusedError, match="never called"):
        require_pass(forged, "xai", "grok-5")


def test_the_committed_record_holds_the_structure_the_gate_reads() -> None:
    """Every provider and model carries a verdict and the dates of its reads; Gemini its billing fields. Verdict
    values are the operator's: only their vocabulary is checked."""
    record = vendors.load_record()
    for provider, entry in record.items():
        assert entry["verdict"] in ("pass", "pending", "fail", "not-called"), provider
        assert entry["statement"] and entry["statement_read"], provider
        for model, model_entry in entry.get("models", {}).items():
            assert model_entry["verdict"] in ("pass", "pending", "fail"), model
            assert model_entry["prices_read"], model
    assert {"billing", "billing_read"} <= set(record["google"])
    assert record["xai"]["verdict"] == "not-called"
