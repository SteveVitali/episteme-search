"""The vendor record gate (spec Part 10 §10.15; REQ-F3-16, REQ-D3-07; M1.8a AC-4; M1.8c AC-5, AC-6). Tier 1: no
network, no key.

The committed record's verdicts are the operator's (HUMAN-H4, HUMAN-H6 and each release's re-read), so the gate's tests
run on a passing stand-in record (``tests/support/eval_record.py``) and variants of it. The committed record is read
only for invariants that hold at every commit: what a recorded read says, and which records a verdict needs first.
"""

from __future__ import annotations

import copy
import re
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
    [("openai", "gpt-6-luna"), ("openai", "gpt-6.1-terra"), ("openai", "gpt-6.2-sol"), ("openai", "gpt-6.2-astra")],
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


@pytest.mark.parametrize(("provider", "model"), [("xai", "grok-5"), ("google", "gemini-x"), ("google", "any-model")])
def test_xai_and_google_are_never_called_whatever_the_record_says(
    record: dict[str, Any], provider: str, model: str
) -> None:
    """§10.15: xAI's contract was unread; Google left evaluation (Q-104). A forged pass changes nothing."""
    passed = {"verdict": "pass", "prices_read": "x", "input": 1.0, "output": 1.0, "batch_discount": 0.5}
    entry = {"statement": "s", "statement_read": "x", "verdict": "pass", "billing": "billed", "models": {model: passed}}
    forged = _with(record, {provider: entry})
    with pytest.raises(VendorRefusedError, match="never called"):
        require_pass(forged, provider, model)


def test_the_gate_exports_no_gemini_symbol() -> None:
    assert frozenset({"xai", "google"}) == vendors.NEVER_CALLED
    assert not [name for name in (*vendors.__all__, *vars(vendors)) if "gemini" in name.lower() or "billed" in
                name.lower()]  # fmt: skip


def test_the_committed_record_holds_the_structure_the_gate_reads() -> None:
    """Every provider and model carries a verdict and the dates of its reads. Verdict values are the operator's: only
    their vocabulary is checked here."""
    record = vendors.load_record()
    for provider, entry in record.items():
        assert entry["verdict"] in ("pass", "pending", "fail", "not-called"), provider
        assert entry["statement"] and entry["statement_read"], provider
        for model, model_entry in entry.get("models", {}).items():
            assert model_entry["verdict"] in ("pass", "pending", "fail"), model
            assert model_entry["prices_read"], model
    assert record["xai"]["verdict"] == "not-called"


REPO = Path(__file__).resolve().parents[2]
ASTRA = ("openai", "gpt-6.2-astra")
ASTRA_READ = "2026-12-08T07:43:13Z"  # M1.8c's read of Astra's prices (run ledger docs/build/runs/M1.8c.md)


def _deferral_row(row_id: str) -> str:
    """A DEFERRALS row, read from the committed ledger of owed work."""
    for line in (REPO / "docs/tickets/DEFERRALS.md").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"| {row_id} |"):
            return line
    raise AssertionError(f"{row_id} is not in DEFERRALS.md")


def _deferral_status(row_id: str) -> str:
    """The status cell of a DEFERRALS row (its last cell)."""
    return _deferral_row(row_id).rstrip(" |").rsplit("|", 1)[-1].strip()


def test_the_committed_record_carries_the_h4_pass_and_astras_read_under_their_conditions() -> None:
    """M1.8c AC-6, as invariants of the record (BM-TEST-01: no verdict is pinned, since each is the operator's):

    - Google is not called (Q-104): ``not-called``, no model table, refused by the gate; xAI likewise;
    - OpenAI's pass recorded at HUMAN-H4 names the readout's hash and the operator's confirmation, on the stated
      conditions; a model passed under it is passed by the gate;
    - Astra's recorded read holds the prices that read found; Astra is passed only once the operator has confirmed it
      (D-M1.8c-1 DONE), and until then the gate refuses it;
    - the Anthropic evaluation key's pass waits for HUMAN-H6's signed readout."""
    record = vendors.load_record()
    assert record["google"]["verdict"] == "not-called" and "models" not in record["google"]
    assert "billing" not in record["google"] and "Q-104" in record["google"]["conditions"]
    for provider, model in (("google", "gemini-4-carbon"), ("xai", "grok-4.7")):
        with pytest.raises(VendorRefusedError, match="never called"):
            require_pass(record, provider, model)

    openai = record["openai"]
    h4_signed = re.search(
        r"^Status: SIGNED", (REPO / "docs/build/readouts/HUMAN-H4.md").read_text(encoding="utf-8"), re.M
    )
    if h4_signed:  # the operator gave OpenAI's verdict at HUMAN-H4: it is never pending again, only re-read
        assert openai["verdict"] in ("pass", "fail") and re.search(r"\d{4}-\d{2}-\d{2}", openai["statement_read"])
        assert "store: false" in openai["conditions"] and "deleted" in openai["conditions"]
    if "HUMAN-H4" in openai["statement_read"]:
        assert "d14c17d2770c" in openai["statement_read"] and "2026-12-08T06:39:39Z" in openai["statement_read"]
        assert openai["verdict"] == "pass"
    for model in ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"):
        entry = openai["models"][model]
        if h4_signed:
            assert entry["verdict"] in ("pass", "fail") and re.search(r"\d{4}-\d{2}-\d{2}", entry["prices_read"])
        if openai["verdict"] == "pass" and entry["verdict"] == "pass":
            require_pass(record, "openai", model)

    astra = openai["models"]["gpt-6.2-astra"]
    if astra["prices_read"].startswith(ASTRA_READ):
        assert (astra["input"], astra["output"], astra["batch_discount"]) == (8.0, 40.0, 0.5)
    row = _deferral_row("D-M1.8c-1")
    assert "owner: operator" in row and "trigger: HUMAN-H6" in row and "withholds:" in row  # DEFERRALS rule 5
    confirmed = _deferral_status("D-M1.8c-1").startswith("DONE")
    if confirmed:
        assert astra["verdict"] in ("pass", "fail")
    else:
        assert astra["verdict"] == "pending"
        with pytest.raises(VendorRefusedError, match=r"gpt-6\.2-astra: no recorded pass"):
            require_pass(record, *ASTRA)

    h6 = REPO / "docs/build/readouts/HUMAN-H6.md"
    signed = h6.exists() and re.search(r"^Status: SIGNED", h6.read_text(encoding="utf-8"), re.MULTILINE)
    if not signed:
        assert record["anthropic"]["verdict"] != "pass"
