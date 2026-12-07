"""The evaluation spend ledger, the estimator and the stop rule (spec Part 10 §10.14 "The rule"; REQ-D3-26).
Tier 1: no network, no vendor, no key."""

from __future__ import annotations

import json
import tempfile
import tomllib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from es_eval import spend
from es_eval.spend import CAP_USD, HELD_RESERVE_USD, PlannedCall, SpendLedger, SpendRefusedError, authorize

from es.clock import FakeClock
from tests.support.eval_record import write_passing_record


def _passing_prices() -> dict[tuple[str, str], spend.Price]:
    """Prices of a passing stand-in record (§10.14's list prices): the committed verdicts are the operator's."""
    with tempfile.TemporaryDirectory() as directory:
        return spend.read_prices(write_passing_record(Path(directory)))


PRICES = _passing_prices()
CLOCK = FakeClock(datetime(2026, 9, 25, 12, 0, tzinfo=UTC))


def _ledger(tmp_path: Path, usd: str) -> SpendLedger:
    """A ledger holding one row of ``usd`` (written as a past call's row would be)."""
    ledger = SpendLedger(tmp_path / "ledger.jsonl")
    row = spend.LedgerRow("run-0", "4", "openai", "gpt-6.1-terra", "gpt-6.1-terra", "faith-v1", 1, 1, False, usd,
                          "2026-09-25T12:00:00Z", "gpt-6.1-terra")  # fmt: skip
    ledger.path.write_text(json.dumps(row.__dict__) + "\n", encoding="utf-8")
    return ledger


def _plan_costing(usd: Decimal) -> list[PlannedCall]:
    """A plan whose worst case is exactly ``usd``: gpt-6.1-terra output tokens at $5 a million."""
    tokens = int(usd * 1_000_000 / 5)
    assert Decimal(tokens) * 5 / 1_000_000 == usd
    return [PlannedCall("5", "openai", "gpt-6.1-terra", 0, tokens)]


def test_a_run_at_the_boundary_is_accepted_and_one_micro_dollar_over_is_refused(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, "10.00")
    room = CAP_USD - Decimal("10.00") - HELD_RESERVE_USD  # $6.25
    figures = authorize(_plan_costing(room), PRICES, ledger)
    assert figures["total"] == CAP_USD == Decimal("19.50")
    with pytest.raises(SpendRefusedError, match=r"> \$19.50"):
        authorize(_plan_costing(room + Decimal("0.000005")), PRICES, ledger)


def test_the_held_reserve_counts_until_a_run_draws_on_it(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, "15.00")
    plan = _plan_costing(Decimal("2.00"))  # 15 + 2 + 3.25 = 20.25 > 19.50
    with pytest.raises(SpendRefusedError):
        authorize(plan, PRICES, ledger)
    assert authorize(plan, PRICES, ledger, hold_reserve=False)["total"] == Decimal("17.00")
    assert Decimal("3.25") == HELD_RESERVE_USD


def test_the_estimate_is_the_worst_case_at_list_price_with_batch_at_half() -> None:
    plan = [
        PlannedCall("2", "openai", "gpt-6-luna", 2_000, 400, count=1_000, batch=True),  # (0.2 + 0.2) / 2 = $0.20
        PlannedCall("11", "google", "gemini-4-carbon", 5_500, 3_000, count=10),  # (0.022 + 0.06) x 10 = $0.82
    ]
    assert spend.estimate(plan, PRICES) == Decimal("1.02")


def test_a_model_without_a_recorded_pass_cannot_be_estimated() -> None:
    with pytest.raises(SpendRefusedError, match="no recorded pass"):
        spend.estimate([PlannedCall("7", "xai", "grok-4.7", 1, 1)], PRICES)
    with pytest.raises(ValueError, match="not one of"):
        spend.estimate([PlannedCall("99", "openai", "gpt-6-luna", 1, 1)], PRICES)


def test_each_paid_call_appends_its_row(tmp_path: Path) -> None:
    ledger = SpendLedger(tmp_path / "ledger.jsonl")
    row = ledger.record(
        PRICES, CLOCK, run_id="r1", line="7", provider="anthropic", model_requested="claude-opus-5-5",
        model_returned="claude-opus-5-5", prompt_version="ask-v1", input_tokens=6_000, output_tokens=700,
    )  # fmt: skip
    ledger.record(
        PRICES, CLOCK, run_id="r1", line="11", provider="openai", model_requested="gpt-6.2-sol",
        model_returned="gpt-6.2-sol", prompt_version="lab-v1", input_tokens=5_500, output_tokens=3_000, batch=True,
    )  # fmt: skip
    assert row.usd == "0.038000" and row.at == "2026-09-25T12:00:00Z"
    rows = [json.loads(line) for line in ledger.path.read_text(encoding="utf-8").splitlines()]
    assert set(rows[0]) == {
        "run_id", "line", "provider", "model_requested", "model_returned", "prompt_version", "input_tokens",
        "output_tokens", "batch", "usd", "at", "priced_as",
    }  # fmt: skip
    assert ledger.spent() == Decimal("0.038") + Decimal("0.0205")
    with pytest.raises(ValueError, match="names its run"):
        ledger.record(
            PRICES, CLOCK, run_id="", line="7", provider="anthropic", model_requested="m",
            model_returned="claude-opus-5-5", prompt_version="v", input_tokens=1, output_tokens=1,
        )  # fmt: skip


def test_a_paid_call_under_an_unpriced_returned_name_is_still_recorded(tmp_path: Path) -> None:
    """The vendor answered under a dated name the record has no price for: the call is paid, so its row is written,
    priced at the requested model, and every later authorize counts it."""
    ledger = SpendLedger(tmp_path / "ledger.jsonl")
    row = ledger.record(
        PRICES, CLOCK, run_id="r1", line="2", provider="openai", model_requested="gpt-6-luna",
        model_returned="gpt-6-luna-2026-11-01", prompt_version="lab-v1", input_tokens=10_000, output_tokens=2_000,
    )  # fmt: skip
    assert (row.priced_as, row.usd) == ("gpt-6-luna", "0.002000")
    assert ledger.spent() == Decimal("0.002")


def test_the_estimate_sums_exactly_then_rounds_up() -> None:
    """A batch call of one input token costs $0.00000005: rounded per call it would vanish; the worst case keeps it."""
    assert spend.estimate([PlannedCall("2", "openai", "gpt-6-luna", 1, 0, batch=True)], PRICES) == Decimal("0.000001")
    plan = [PlannedCall("2", "openai", "gpt-6-luna", 2_001, 401, count=9_100, batch=True)]
    assert spend.estimate(plan, PRICES) == Decimal("1.822730")  # (2001 x 0.10 + 401 x 0.50) / 2e6 x 9100, exactly


def test_the_lines_and_the_cut_order_are_section_10_14s() -> None:
    mandatory = sum(line.usd for line in spend.LINES if line.mandatory)
    assert mandatory == Decimal("15.76")
    assert mandatory + HELD_RESERVE_USD == Decimal("19.01") <= CAP_USD
    assert [line.id for line in spend.LINES if not line.mandatory] == ["B", "C"]
    assert spend.CUT_ORDER == ("C", "B", "12", "reserve")
    assert all(cut in spend.LINE_IDS or cut == "reserve" for cut in spend.CUT_ORDER)


def test_the_committed_ledger_is_well_formed() -> None:
    """Every committed row parses and names a §10.14 line (the ledger is append-only; its rows are not pinned)."""
    for row in SpendLedger().rows():
        assert row.line in spend.LINE_IDS and Decimal(row.usd) >= 0
    assert SpendLedger().spent() <= CAP_USD


def test_the_vendor_record_lists_only_models_the_spec_names() -> None:
    """§2.10 and §10.15: OpenAI's three models, Gemini only gemini-4-carbon, Claude by the evaluation key; xAI never
    passes. An invariant of the record whatever its verdicts, which are the operator's (HUMAN-H4)."""
    allowed = {
        ("openai", "gpt-6-luna"), ("openai", "gpt-6.1-terra"), ("openai", "gpt-6.2-sol"),
        ("google", "gemini-4-carbon"), ("anthropic", "claude-opus-5-5"),
    }  # fmt: skip
    record = tomllib.loads(spend.VENDOR_FILE.read_text(encoding="utf-8"))
    listed = {(provider, model) for provider, entry in record.items() for model in entry.get("models", {})}
    assert listed <= allowed
    assert record["xai"]["verdict"] != "pass" and not record["xai"].get("models")
    assert all(m["batch_discount"] == 0.5 for e in record.values() for m in e.get("models", {}).values())  # §10.14
    assert set(PRICES) == listed  # the passing stand-in prices every model the record lists


def test_only_entries_passed_at_both_levels_are_priced(tmp_path: Path) -> None:
    path = tmp_path / "vendor_passes.toml"
    model = 'input = 1.0\noutput = 2.0\nbatch_discount = 0.5\nprices_read = "stand-in"\n'
    path.write_text(
        '[a]\nverdict = "pass"\n[a.models.m1]\nverdict = "pass"\n' + model
        + '[a.models.m2]\nverdict = "pending"\n' + model
        + '[b]\nverdict = "pending"\n[b.models.m3]\nverdict = "pass"\n' + model,
        encoding="utf-8",
    )  # fmt: skip
    assert set(spend.read_prices(path)) == {("a", "m1")}
