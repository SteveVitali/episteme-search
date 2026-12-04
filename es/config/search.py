"""The one loader of ``config/search.toml``: the retrieval settings of spec Part 05 §5.1.4 (the "Setting" rows,
under ``search.``).

M1.4 owns the lexical rows (``relax_min_hits``, ``relax_fraction``), M1.5 the dense candidates C
(``dense.candidates``); the fusion, rerank and recency rows join with their tickets. A change is a reviewed
configuration change (§5.1.4), so the loader refuses a missing key, an unknown key and a value outside its range rather
than fall back to a default.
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
    "LexicalSettings",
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


@dataclass(frozen=True, slots=True)
class SearchSettings:
    lexical: LexicalSettings = LexicalSettings()
    dense: DenseSettings = DenseSettings()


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


def parse_search_settings(data: dict[str, Any]) -> SearchSettings:
    if set(data) != {"lexical", "dense"}:
        raise SearchConfigError(f"config/search.toml holds the tables ['dense', 'lexical'], not {sorted(data)}")
    lexical = _exact_keys(data["lexical"], "lexical", {"relax_min_hits", "relax_fraction"})
    hits = lexical["relax_min_hits"]
    if not isinstance(hits, int) or isinstance(hits, bool):
        raise SearchConfigError("search.lexical.relax_min_hits is an integer")
    dense = _exact_keys(data["dense"], "dense", {"candidates"})
    return SearchSettings(
        LexicalSettings(hits, _fraction(lexical["relax_fraction"])), DenseSettings(dense["candidates"])
    )


def load_search_settings(path: Path = SEARCH_FILE) -> SearchSettings:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SearchConfigError(f"{path.name}: {exc}") from None
    return parse_search_settings(data)
