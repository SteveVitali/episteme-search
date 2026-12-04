"""The one loader of ``config/search.toml``: the retrieval settings of spec Part 05 §5.1.4 (the "Setting" rows,
under ``search.``).

M1.4 owns the lexical rows (``relax_min_hits``, ``relax_fraction``), M1.5 the dense candidates C
(``dense.candidates``), M1.6a the fusion, rerank and recency rows (``rrf_weights``, ``rerank_enabled``,
``rerank_window``, ``recency_floor``, ``recency_half_life_h``). A change is a reviewed configuration change (§5.1.4), so
the loader refuses a missing key, an unknown key and a value outside its range rather than fall back to a default.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

__all__ = [
    "DENSE_CANDIDATE_STEPS",
    "SEARCH_FILE",
    "DenseSettings",
    "FusionSettings",
    "LexicalSettings",
    "RecencySettings",
    "RerankSettings",
    "SearchConfigError",
    "SearchSettings",
    "load_search_settings",
]

SEARCH_FILE = Path(__file__).resolve().parents[2] / "config" / "search.toml"


class SearchConfigError(ValueError):
    """A missing, unknown or out-of-range retrieval setting."""


@dataclass(frozen=True, slots=True)
class LexicalSettings:
    """§5.2.4's two settings: level 2 runs when level 1 returned fewer than ``relax_min_hits`` rows, and keeps
    k = ⌈``relax_fraction`` · n'⌉ of the n' rarest free lexemes."""

    relax_min_hits: int = 20
    relax_fraction: Fraction = Fraction(3, 5)

    def __post_init__(self) -> None:
        if not 1 <= self.relax_min_hits <= 200:  # 200 is the list length of a leg (§5.1.4)
            raise SearchConfigError("search.lexical.relax_min_hits is from 1 to 200")
        if not 0 < self.relax_fraction < 1:
            raise SearchConfigError("search.lexical.relax_fraction is a fraction strictly between 0 and 1")

    def required(self, n: int) -> int:
        """k = ⌈fraction · n⌉ in integers: (p·n + q - 1) // q, which for 3/5 is §5.2.4's (3·n' + 4) // 5."""
        p, q = self.relax_fraction.numerator, self.relax_fraction.denominator
        return (p * n + q - 1) // q


# §5.3.5's rho ladder: C is 200 and rises only through these steps (REQ-C2-09); above 200 the latency check re-runs.
DENSE_CANDIDATE_STEPS = (200, 400, 600, 800, 1000)


@dataclass(frozen=True, slots=True)
class DenseSettings:
    """§5.3.5: the exact Hamming top ``candidates`` (C) are rescored by cosine."""

    candidates: int = 200

    def __post_init__(self) -> None:
        if isinstance(self.candidates, bool) or self.candidates not in DENSE_CANDIDATE_STEPS:
            raise SearchConfigError(f"search.dense.candidates is one of {list(DENSE_CANDIDATE_STEPS)} (§5.3.5)")


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


@dataclass(frozen=True, slots=True)
class FusionSettings:
    """§5.6.1: ``rrf_weights``, the integer w of the lexical and the dense list (1 : 1 at launch, 07_C2 D7)."""

    rrf_weights: tuple[int, int] = (1, 1)

    def __post_init__(self) -> None:
        if len(self.rrf_weights) != 2 or not all(_integer(w) and 1 <= w <= 100 for w in self.rrf_weights):
            raise SearchConfigError("search.fusion.rrf_weights is two integers from 1 to 100 (lexical, dense)")


@dataclass(frozen=True, slots=True)
class RerankSettings:
    """§5.6.2 and §5.6.3: ``rerank_enabled`` (Q-50, subject to REQ-C2-28) and the window W, from 20 to 100."""

    rerank_enabled: bool = True
    rerank_window: int = 50

    def __post_init__(self) -> None:
        if not isinstance(self.rerank_enabled, bool):
            raise SearchConfigError("search.rerank.rerank_enabled is true or false")
        if not _integer(self.rerank_window) or not 20 <= self.rerank_window <= 100:
            raise SearchConfigError("search.rerank.rerank_window is an integer from 20 to 100 (§5.1.4)")


@dataclass(frozen=True, slots=True)
class RecencySettings:
    """§5.6.4: ``m(age) = floor + (1 - floor) · 2^(-age / half_life)``; assumed until tuned (M1.9, Part 10 §10.9)."""

    recency_floor: float = 0.75
    recency_half_life_h: float = 72.0

    def __post_init__(self) -> None:
        if not _number(self.recency_floor) or not 0 < self.recency_floor <= 1:
            raise SearchConfigError("search.recency.recency_floor is a number in (0, 1]")
        if not _number(self.recency_half_life_h) or not 0 < self.recency_half_life_h <= 24 * 365:
            raise SearchConfigError("search.recency.recency_half_life_h is a number of hours in (0, 8760]")


@dataclass(frozen=True, slots=True)
class SearchSettings:
    lexical: LexicalSettings = LexicalSettings()
    dense: DenseSettings = DenseSettings()
    fusion: FusionSettings = FusionSettings()
    rerank: RerankSettings = RerankSettings()
    recency: RecencySettings = RecencySettings()


def _fraction(value: Any) -> Fraction:
    if not isinstance(value, str) or "/" not in value:
        raise SearchConfigError('search.lexical.relax_fraction is written "p/q"')
    try:
        return Fraction(value)
    except ValueError, ZeroDivisionError:
        raise SearchConfigError(f"search.lexical.relax_fraction {value!r} is not a fraction") from None


def _exact_keys(table: Any, name: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(table, dict):
        raise SearchConfigError(f"[{name}] is missing")
    if set(table) != keys:
        missing, unknown = sorted(keys - set(table)), sorted(set(table) - keys)
        raise SearchConfigError(f"[{name}]: missing {missing}, unknown {unknown}")
    return table


_TABLES = ("dense", "fusion", "lexical", "recency", "rerank")


def parse_search_settings(data: dict[str, Any]) -> SearchSettings:
    if set(data) != set(_TABLES):
        raise SearchConfigError(f"config/search.toml holds the tables {list(_TABLES)}, not {sorted(data)}")
    lexical = _exact_keys(data["lexical"], "lexical", {"relax_min_hits", "relax_fraction"})
    hits = lexical["relax_min_hits"]
    if not _integer(hits):
        raise SearchConfigError("search.lexical.relax_min_hits is an integer")
    dense = _exact_keys(data["dense"], "dense", {"candidates"})
    fusion = _exact_keys(data["fusion"], "fusion", {"rrf_weights"})
    weights = fusion["rrf_weights"]
    if not isinstance(weights, list) or len(weights) != 2:
        raise SearchConfigError("search.fusion.rrf_weights is a list of two integers (lexical, dense)")
    rerank = _exact_keys(data["rerank"], "rerank", {"rerank_enabled", "rerank_window"})
    recency = _exact_keys(data["recency"], "recency", {"recency_floor", "recency_half_life_h"})
    return SearchSettings(
        LexicalSettings(hits, _fraction(lexical["relax_fraction"])),
        DenseSettings(dense["candidates"]),
        FusionSettings((weights[0], weights[1])),
        RerankSettings(rerank["rerank_enabled"], rerank["rerank_window"]),
        RecencySettings(recency["recency_floor"], recency["recency_half_life_h"]),
    )


def load_search_settings(path: Path = SEARCH_FILE) -> SearchSettings:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SearchConfigError(f"{path.name}: {exc}") from None
    return parse_search_settings(data)
