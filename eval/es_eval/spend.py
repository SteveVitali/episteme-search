"""Evaluation spend: the ledger, the worst-case estimator and the stop rule (spec Part 10 §10.14 "The rule";
Q-27, Q-70, Q-104; REQ-D3-26).

Every paid call appends one row to ``eval/ledger.jsonl`` (:class:`LedgerRow`): the run id, the §10.14 budget line it
charges, the provider, the requested and returned model, the prompt version, the tokens and the USD at list price.
Before a run, :func:`authorize` estimates the run's worst case from its planned calls and refuses it when ledger +
estimate + held reserve passes :data:`CAP_USD`, §10.14's stop figure of $22.52 (Q-27's figure raised by Δ, the
operator's rise under Q-104 for Astra's share of lines 11 to 15). The $3.25 reserve is held until R6 passes; a run
that the reserve itself pays for (the one prompt iteration, the R6 re-run) is authorized with ``hold_reserve=False``.
List prices come from the vendor record (``eval/vendor_passes.toml``); a model without a recorded price cannot be
estimated, so it cannot run.

Nothing here calls a vendor or reads a key.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any

from es.clock import Clock
from es_eval.vendors import VENDOR_FILE, load_record

__all__ = [
    "CAP_USD",
    "CUT_ORDER",
    "HELD_RESERVE_USD",
    "LEDGER_FILE",
    "LINES",
    "VENDOR_FILE",
    "BudgetLine",
    "LedgerRow",
    "PlannedCall",
    "Price",
    "SpendLedger",
    "SpendRefusedError",
    "authorize",
    "call_usd",
    "estimate",
    "read_prices",
]

EVAL_ROOT = Path(__file__).resolve().parents[1]
LEDGER_FILE = EVAL_ROOT / "ledger.jsonl"
CAP_USD = Decimal("22.52")  # §10.14's stop figure: Q-27's figure + Δ, Δ = $3.02 (Q-104; ADR-027)
HELD_RESERVE_USD = Decimal("3.25")
_MILLION = Decimal(1_000_000)
_CENT = Decimal("0.000001")  # USD is kept to the micro-dollar; the cap is compared exactly


@dataclass(frozen=True)
class BudgetLine:
    id: str
    what: str
    usd: Decimal
    mandatory: bool = True


# §10.14's table. B and C are conditional: they run only if actual spend leaves room under the stop rule.
LINES: tuple[BudgetLine, ...] = (
    BudgetLine("1", "Drafting, about 270 drafts (Luna)", Decimal("0.09")),
    BudgetLine("2", "Relevance pools, top-ups, similar, GS-U: about 9,100 judgments (Luna, Batch)", Decimal("0.68")),
    BudgetLine("3", "Luna calibration: 1,520 judgments", Decimal("0.23")),
    BudgetLine("4", "Terra calibration", Decimal("2.49")),
    BudgetLine("5", "Terra on runs: about 190 answers and 80 summaries", Decimal("1.52")),
    BudgetLine("6", "Claude pilot", Decimal("0.51")),
    BudgetLine("7", "Claude R1", Decimal("1.86")),
    BudgetLine("8", "Claude R2 and R3", Decimal("1.39")),
    BudgetLine("9", "Claude R6 by Batch and the 30 deployed Asks", Decimal("2.63")),
    BudgetLine("10", "Opus reference, retest, GS-U, draft review, in sessions", Decimal("0")),
    BudgetLine("11", "Answer calibration labels, Batch: Astra, Sol", Decimal("3.13")),
    BudgetLine("12", "Perturbation competence check, Batch: Astra, Sol", Decimal("1.20")),
    BudgetLine("13", "Confirmation of judge flags at GATE-G2 and R6: Astra, Sol", Decimal("1.35")),
    BudgetLine("14", "Draft review of the GA sets: Astra", Decimal("0.70")),
    BudgetLine("15", "GA-U confirmation: Astra, Sol", Decimal("1.00")),
    BudgetLine("B", "Conditional: effort medium on 30 dev Asks", Decimal("0.95"), mandatory=False),
    BudgetLine("C", "Conditional: 8,000-token pack on 30 dev Asks", Decimal("0.90"), mandatory=False),
)
LINE_IDS = frozenset(line.id for line in LINES)
# §10.14 "Cut order" (Q-70), when estimates run high: line C, line B, a smaller perturbation check (line 12), then the
# held reserve.
CUT_ORDER: tuple[str, ...] = ("C", "B", "12", "reserve")


class SpendRefusedError(RuntimeError):
    """A run whose worst case would take evaluation spend past the stop rule."""


@dataclass(frozen=True)
class Price:
    input: Decimal  # USD per million input tokens
    output: Decimal
    batch_discount: Decimal  # Batch costs this share of each (§10.14: half)


def read_prices(path: Path = VENDOR_FILE) -> dict[tuple[str, str], Price]:
    """List prices of every model the vendor record passes, keyed by (provider, model)."""
    record = load_record(path)
    prices: dict[tuple[str, str], Price] = {}
    for provider, entry in record.items():
        if entry.get("verdict") != "pass":
            continue
        for model, model_entry in entry.get("models", {}).items():
            if model_entry.get("verdict") == "pass":
                prices[(provider, model)] = Price(
                    Decimal(str(model_entry["input"])),
                    Decimal(str(model_entry["output"])),
                    Decimal(str(model_entry["batch_discount"])),
                )
    return prices


def call_usd(
    prices: Mapping[tuple[str, str], Price],
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    batch: bool = False,
) -> Decimal:
    """USD at list price for one call (§10.14: Batch is half of each), rounded to the micro-dollar."""
    return _exact_usd(prices, provider, model, input_tokens, output_tokens, batch=batch).quantize(_CENT)


def _exact_usd(
    prices: Mapping[tuple[str, str], Price],
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    batch: bool,
) -> Decimal:
    price = prices.get((provider, model))
    if price is None:
        raise SpendRefusedError(f"{provider}/{model} has no recorded pass and price in the vendor record (§10.15)")
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("token counts are not negative")
    usd = (input_tokens * price.input + output_tokens * price.output) / _MILLION
    return usd * price.batch_discount if batch else usd


@dataclass(frozen=True)
class PlannedCall:
    """A class of calls a run plans, at its worst case: the most input and output tokens any one call may use."""

    line: str
    provider: str
    model: str
    max_input_tokens: int
    max_output_tokens: int
    count: int = 1
    batch: bool = False


def estimate(plan: Iterable[PlannedCall], prices: Mapping[tuple[str, str], Price]) -> Decimal:
    """The run's worst-case cost: every planned call at its maximum tokens, at list price, summed exactly and then
    rounded up to the micro-dollar (a worst case never rounds down)."""
    total = Decimal(0)
    for call in plan:
        if call.line not in LINE_IDS:
            raise ValueError(f"budget line {call.line!r} is not one of §10.14's lines")
        if call.count < 0:
            raise ValueError("a planned call count is not negative")
        one = _exact_usd(
            prices, call.provider, call.model, call.max_input_tokens, call.max_output_tokens, batch=call.batch
        )
        total += one * call.count
    return total.quantize(_CENT, rounding=ROUND_CEILING)


@dataclass(frozen=True)
class LedgerRow:
    run_id: str
    line: str
    provider: str
    model_requested: str
    model_returned: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    batch: bool
    usd: str  # a decimal string, so the ledger sums exactly
    at: str  # UTC instant of the call, from the clock
    priced_as: str  # the model whose list price gave usd: model_returned, else model_requested


class SpendLedger:
    """``eval/ledger.jsonl``: append-only, one row per paid call."""

    def __init__(self, path: Path = LEDGER_FILE) -> None:
        self.path = path

    def rows(self) -> list[LedgerRow]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [LedgerRow(**json.loads(line)) for line in lines if line.strip()]

    def spent(self) -> Decimal:
        return sum((Decimal(row.usd) for row in self.rows()), Decimal(0))

    def record(
        self,
        prices: Mapping[tuple[str, str], Price],
        clock: Clock,
        *,
        run_id: str,
        line: str,
        provider: str,
        model_requested: str,
        model_returned: str,
        prompt_version: str,
        input_tokens: int,
        output_tokens: int,
        batch: bool = False,
        usd: Decimal | None = None,
    ) -> LedgerRow:
        """Append the row of one paid call. The call is already paid for, so the row is always written: it is priced
        at the returned model's list price, or, when the vendor returned a name the record has no price for (a dated
        snapshot name, say), at the requested model's, and ``priced_as`` says which. ``authorize`` priced the
        requested model before the call, so a priced row always exists. ``usd`` is the cost where the tokens
        alone do not give it: a Claude call's, whose cached input has its own prices (``es_eval.answerrun``)."""
        if line not in LINE_IDS:
            raise ValueError(f"budget line {line!r} is not one of §10.14's lines")
        if not run_id or not prompt_version:
            raise ValueError("a ledger row names its run and its prompt version")
        priced_as = model_returned if (provider, model_returned) in prices else model_requested
        if usd is None:
            usd = call_usd(prices, provider, priced_as, input_tokens, output_tokens, batch=batch)
        row = LedgerRow(
            run_id, line, provider, model_requested, model_returned, prompt_version, input_tokens, output_tokens,
            batch, str(usd), clock.now().isoformat().replace("+00:00", "Z"), priced_as,
        )  # fmt: skip
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(row), sort_keys=True) + "\n")
        return row


def authorize(
    plan: Iterable[PlannedCall],
    prices: Mapping[tuple[str, str], Price],
    ledger: SpendLedger,
    *,
    hold_reserve: bool = True,
) -> dict[str, Any]:
    """Refuse the run (``SpendRefusedError``) when ledger + worst-case estimate + held reserve > ``CAP_USD``; otherwise
    return the figures, which the run report prints."""
    worst = estimate(plan, prices)
    spent = ledger.spent()
    reserve = HELD_RESERVE_USD if hold_reserve else Decimal(0)
    total = spent + worst + reserve
    figures = {"spent": spent, "estimate": worst, "held_reserve": reserve, "total": total, "cap": CAP_USD}
    if total > CAP_USD:
        raise SpendRefusedError(
            f"refused: ledger ${spent} + estimate ${worst} + held reserve ${reserve} = ${total} > ${CAP_USD} "
            f"(§10.14; cut order {', '.join(CUT_ORDER)})"
        )
    return figures
