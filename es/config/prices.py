"""The one loader of ``config/prices.toml`` (spec Part 06 §6.1 "Price table"; Part 05 §5.11.2).

The table is versioned and keyed by model id; each row names its provider and its prices in USD per million tokens,
which is micro-USD per token. M1.5 owns the Voyage rows (``input`` only: embeddings and reranks bill input tokens);
M3.3 Claude's row (``ClaudePrice``: input, the two cache writes, cache read and output), which must be complete (§6.1,
REQ-C4-18). Values are read as exact decimals, so a cost is computed without float rounding and then rounded up to a
whole micro-dollar (§5.11.2: "rounded up to a micro-dollar"; the ledger errs high). An unknown model, a missing column
and a negative price are refused rather than defaulted. ``Prices.table`` is the form ``audit_log`` records (§6.1).
"""

from __future__ import annotations

import math
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any

__all__ = ["PRICES_FILE", "ClaudePrice", "ModelPrice", "Prices", "PricesError", "load_prices", "parse_prices"]

PRICES_FILE = Path(__file__).resolve().parents[2] / "config" / "prices.toml"
_CLAUDE_PRICES = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")
_COLUMNS = {  # provider -> the price columns its rows hold, exactly
    "voyage": ("input",),
    "anthropic": _CLAUDE_PRICES,
}


class PricesError(ValueError):
    """A malformed price table, or a model it has no row for."""


@dataclass(frozen=True, slots=True)
class ModelPrice:
    model: str
    provider: str
    input: Fraction  # USD per million tokens = micro-USD per token

    def input_cost(self, tokens: int) -> int:
        """``tokens`` input tokens in micro-USD, rounded up."""
        if tokens < 0:
            raise PricesError("a token count is never negative")
        return math.ceil(self.input * tokens)


@dataclass(frozen=True, slots=True)
class ClaudePrice(ModelPrice):
    """§6.1's columns; ``output`` covers thinking."""

    cache_write_5m: Fraction
    cache_write_1h: Fraction
    cache_read: Fraction
    output: Fraction


def _decimal(value: Fraction) -> str:
    """``value`` as the plain decimal it was written as (every price is a finite decimal)."""
    return format((Decimal(value.numerator) / Decimal(value.denominator)).normalize(), "f")


@dataclass(frozen=True)
class Prices:
    version: int
    models: Mapping[str, ModelPrice]

    def model(self, model: str) -> ModelPrice:
        try:
            return self.models[model]
        except KeyError:
            raise PricesError(f"config/prices.toml has no row for model {model!r}") from None

    def claude(self, model: str) -> ClaudePrice:
        """The complete Claude row of ``model``, or a refusal (§6.1: startup refuses a model without one)."""
        price = self.model(model)
        if not isinstance(price, ClaudePrice):
            raise PricesError(f"config/prices.toml's row for {model!r} is not a Claude row")
        return price

    def table(self) -> dict[str, Any]:
        """The whole table as JSON, prices as decimal strings."""
        rows = {
            name: {"provider": price.provider}
            | {column: _decimal(getattr(price, column)) for column in _COLUMNS[price.provider]}
            for name, price in sorted(self.models.items())
        }
        return {"version": self.version, "models": rows}


def _price(model: str, column: str, value: Any) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise PricesError(f"[model.{model!r}] {column} is not a number")
    exact = Fraction(Decimal(str(value)))  # the decimal as written, not the float's binary value
    if exact < 0:
        raise PricesError(f"[model.{model!r}] {column} is negative")
    return exact


def parse_prices(data: Mapping[str, Any]) -> Prices:
    if set(data) != {"version", "model"}:
        raise PricesError(f"prices.toml holds `version` and [model.*]; found {sorted(data)}")
    version = data["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise PricesError("prices.toml `version` is a positive integer")
    models: dict[str, ModelPrice] = {}
    for model, row in dict(data["model"]).items():
        if not isinstance(row, dict) or row.get("provider") not in _COLUMNS:
            raise PricesError(f"[model.{model!r}] needs a provider among {sorted(_COLUMNS)}")
        provider, columns = row["provider"], _COLUMNS[row["provider"]]
        if set(row) != {"provider", *columns}:
            raise PricesError(f"[model.{model!r}] ({provider}) holds exactly {sorted(('provider', *columns))}")
        prices = {column: _price(model, column, row[column]) for column in columns}
        models[model] = (ClaudePrice if provider == "anthropic" else ModelPrice)(model, provider, **prices)
    return Prices(version, MappingProxyType(models))


def load_prices(path: Path = PRICES_FILE) -> Prices:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise PricesError(f"{path.name}: {exc}") from None
    return parse_prices(data)
