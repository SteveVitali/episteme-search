"""The one loader of ``config/dedup.toml``: the dedup ladder's versioned configuration (spec Part 04 §4.9; ADR-008).

``dedup@1`` is the port's seeds, unvalidated (§4.9). ``rung3_enabled`` is false at launch (Q-81, Q-86). The version
names the values: ``VERSIONS`` pins every known version's values, and the loader refuses a version it does not pin or
a file whose values differ from the pinned ones. Switching rung 3 on, or retuning a threshold, is therefore a reviewed
change that adds a version here, which ``dedup_vid`` (``pipeline_versions``, component ``dedup``) then records on
every review pair.
"""

from __future__ import annotations

import dataclasses
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "DEDUP_1",
    "DEDUP_COMPONENT",
    "DEDUP_FILE",
    "VERSIONS",
    "DedupConfig",
    "DedupConfigError",
    "load_dedup_config",
]

DEDUP_FILE = Path(__file__).resolve().parents[2] / "config" / "dedup.toml"
DEDUP_COMPONENT = "dedup"
_VERSION = re.compile(r"^dedup@[0-9]+(?:[.+-][a-z0-9.+-]+)?$")


class DedupConfigError(ValueError):
    """A missing, unknown or out-of-range value, or ``dedup@1`` with values that are not its seeds."""


@dataclass(frozen=True, slots=True)
class DedupConfig:
    """One version of the ladder's values (§4.9)."""

    version: str
    rung3_enabled: bool
    shingle_words: int
    quote_max_chars: int
    min_prose_shingles: int
    minhash_values: int
    minhash_bands: int
    simhash_distance: int
    rung3_crawl_window_days: int
    rung3_candidate_cap: int
    resemblance: float
    containment: float
    review_floor: float
    prior_relaxation: float

    def __post_init__(self) -> None:
        if not _VERSION.match(self.version):
            raise DedupConfigError(f"{self.version!r} is not a dedup version (dedup@<n>[+suffix])")
        # The block indexes find every pair within Hamming 3 (four 16-bit blocks): a wider distance would miss pairs.
        if not 0 <= self.simhash_distance <= 3:
            raise DedupConfigError("simhash_distance must lie in 0..3 (four 16-bit block indexes)")
        if (
            not 0
            < self.review_floor
            < min(self.resemblance, self.containment)
            <= max(self.resemblance, self.containment)
            <= 1
        ):
            raise DedupConfigError("need 0 < review_floor < resemblance, containment <= 1")
        if not 0 < self.prior_relaxation <= 1:
            raise DedupConfigError("prior_relaxation must lie in (0, 1]")
        positive = ("shingle_words", "quote_max_chars", "min_prose_shingles", "minhash_values", "minhash_bands",
                    "rung3_crawl_window_days", "rung3_candidate_cap")  # fmt: skip
        if any(getattr(self, name) < 1 for name in positive):
            raise DedupConfigError(f"{', '.join(positive)} must be at least 1")
        if self.minhash_values % self.minhash_bands:
            raise DedupConfigError("minhash_values must be a multiple of minhash_bands")

    @property
    def rows_per_band(self) -> int:
        return self.minhash_values // self.minhash_bands


# The port's seeds (§4.9 tables; extraction/ExtractionConfig.scala and NearDup.scala at the H21 commit).
DEDUP_1 = DedupConfig(
    version="dedup@1",
    rung3_enabled=False,
    shingle_words=5,
    quote_max_chars=600,
    min_prose_shingles=20,
    minhash_values=64,
    minhash_bands=16,
    simhash_distance=3,
    rung3_crawl_window_days=7,
    rung3_candidate_cap=500,
    resemblance=0.70,
    containment=0.80,
    review_floor=0.50,
    prior_relaxation=0.85,
)

VERSIONS: dict[str, DedupConfig] = {DEDUP_1.version: DEDUP_1}  # every version's values, pinned

_TABLES: dict[str, tuple[str, ...]] = {
    "": ("version", "rung3_enabled"),
    "fingerprints": ("shingle_words", "quote_max_chars", "min_prose_shingles", "minhash_values", "minhash_bands"),
    "rungs": ("simhash_distance", "rung3_crawl_window_days", "rung3_candidate_cap"),
    "decision": ("resemblance", "containment", "review_floor", "prior_relaxation"),
}


def _typed(name: str, value: Any) -> Any:
    expected = {f.name: f.type for f in dataclasses.fields(DedupConfig)}[name]
    ok = {
        "str": isinstance(value, str),
        "bool": isinstance(value, bool),
        "int": isinstance(value, int) and not isinstance(value, bool),
        "float": isinstance(value, int | float) and not isinstance(value, bool),
    }[str(expected)]
    if not ok:
        raise DedupConfigError(f"{name} = {value!r} is not a {expected}")
    return float(value) if expected == "float" else value


def load_dedup_config(path: Path = DEDUP_FILE) -> DedupConfig:
    """The configured version, checked."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    values: dict[str, Any] = {}
    for table, names in _TABLES.items():
        section = data if not table else data.get(table)
        if not isinstance(section, dict):
            raise DedupConfigError(f"{path.name}: missing [{table}]")
        allowed = set(names) | (set(_TABLES) - {""} if not table else set())
        if unknown := set(section) - allowed:
            raise DedupConfigError(f"{path.name}: unknown key(s) {sorted(unknown)} in [{table or 'top level'}]")
        for name in names:
            if name not in section:
                raise DedupConfigError(f"{path.name}: missing {name}")
            values[name] = _typed(name, section[name])
    config = DedupConfig(**values)
    pinned = VERSIONS.get(config.version)
    if pinned is None:
        raise DedupConfigError(f"{path.name}: {config.version} is not a registered version (es.config.dedup.VERSIONS)")
    if config != pinned:
        raise DedupConfigError(f"{path.name}: {config.version} pins other values; a changed value needs a new version")
    return config
