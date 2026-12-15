"""The one loader of ``config/metering.toml`` (spec Part 08 §8.6: the drift bound, "assumed, in configuration").

``config/quotas.toml`` is §10.5's block, value for value (its test compares the two), so §8.6's assumed drift bound
has a file of its own (ADR-044 §5). Unknown tables and keys are refused, and the bound is a non-negative integer.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["METERING_FILE", "MeteringConfigError", "MeteringSettings", "load_metering"]

METERING_FILE = Path(__file__).resolve().parents[2] / "config" / "metering.toml"
_KEYS = {"quota_check": frozenset({"positive_drift_alert"})}


class MeteringConfigError(ValueError):
    """An unknown table or key, or a bound that is not a non-negative integer."""


@dataclass(frozen=True)
class MeteringSettings:
    positive_drift_alert: int  # a closed day's total positive drift above this alerts (§8.6)


def load_metering(path: Path = METERING_FILE) -> MeteringSettings:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    if set(data) != set(_KEYS):
        raise MeteringConfigError(f"{path.name} holds exactly [quota_check]; found {sorted(data)}")
    table = data["quota_check"]
    if not isinstance(table, dict) or set(table) != _KEYS["quota_check"]:
        raise MeteringConfigError(f"[quota_check] holds exactly {sorted(_KEYS['quota_check'])}")
    bound = table["positive_drift_alert"]
    if isinstance(bound, bool) or not isinstance(bound, int) or bound < 0:
        raise MeteringConfigError(f"positive_drift_alert is {bound!r}, not a non-negative integer")
    return MeteringSettings(positive_drift_alert=bound)
