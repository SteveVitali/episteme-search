"""A passing vendor record for the evaluation tests (spec Part 10 §10.14, §10.15; M1.8a, M1.8c).

The committed ``eval/vendor_passes.toml`` is a living record: its verdicts are the operator's (HUMAN-H4) and its
prices are re-read before each release, so no test reads either. Tests that need passing vendors write this record
instead: the models §2.10 and §10.15 name, at §10.14's list prices (USD per million tokens, Batch at half), every
verdict ``pass`` (Astra's included, which the committed record holds ``pending`` until HUMAN-H6), Google and xAI not
called (Q-104). Read dates are stand-ins, not dates.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["SPEC_PRICES", "write_passing_record"]

# §10.14 "List prices": Luna 0.10 / 0.50, Terra 1 / 5, Sol 2 / 10, Astra 8 / 40, Opus 5.5 4 / 20.
SPEC_PRICES: dict[tuple[str, str], tuple[str, str]] = {
    ("openai", "gpt-6-luna"): ("0.10", "0.50"),
    ("openai", "gpt-6.1-terra"): ("1.00", "5.00"),
    ("openai", "gpt-6.2-sol"): ("2.00", "10.00"),
    ("openai", "gpt-6.2-astra"): ("8.00", "40.00"),
    ("anthropic", "claude-opus-5-5"): ("4.00", "20.00"),
}


def write_passing_record(directory: Path) -> Path:
    lines: list[str] = []
    for provider in dict.fromkeys(p for p, _ in SPEC_PRICES):
        lines += [f"[{provider}]", 'statement = "stand-in"', 'statement_read = "stand-in"', 'verdict = "pass"']
        for (owner, model), (price_in, price_out) in SPEC_PRICES.items():
            if owner == provider:
                lines += [f'[{provider}.models."{model}"]', f"input = {price_in}", f"output = {price_out}",
                          "batch_discount = 0.5", 'prices_read = "stand-in"', 'verdict = "pass"']  # fmt: skip
    for never in ("google", "xai"):
        lines += [f"[{never}]", 'statement = "stand-in"', 'statement_read = "stand-in"', 'verdict = "not-called"']
    path = directory / "vendor_passes.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
