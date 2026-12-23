"""The one loader of ``config/ops.toml``: the hot tier and its thresholds (Part 10 §10.2; REQ-D2-08) and the renewal
dates the operator keeps current (Part 09 §9.11, Part 02 §2.9; Q-45). Unknown tables and keys are refused."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

__all__ = ["DMCA_TERM_YEARS", "OPS_FILE", "HotSet", "OpsConfig", "OpsConfigError", "load_ops"]

OPS_FILE = Path(__file__).resolve().parents[2] / "config" / "ops.toml"
DMCA_TERM_YEARS = 3  # Part 02 §2.9: a designation lasts three years
_KEYS = {
    "hot_tier": frozenset({"tables", "indexes_of", "ticket_bytes", "alert_bytes"}),
    "renewals": frozenset({"dmca_registered", "domain_expires"}),
}
_NAME = re.compile(r"[a-z_][a-z0-9_]*")


class OpsConfigError(ValueError):
    """A table, key or value of ``config/ops.toml`` is not what this loader accepts."""


@dataclass(frozen=True)
class HotSet:
    tables: tuple[str, ...]  # heap and every index
    indexes_of: tuple[str, ...]  # every index, not the heap
    ticket_bytes: int
    alert_bytes: int


@dataclass(frozen=True)
class OpsConfig:
    hot_set: HotSet
    dmca_registered: date | None
    domain_expires: date | None

    @property
    def dmca_expires(self) -> date | None:
        r = self.dmca_registered
        if r is None:
            return None
        return r.replace(year=r.year + DMCA_TERM_YEARS, day=28 if (r.month, r.day) == (2, 29) else r.day)


def _names(table: dict[str, object], key: str) -> tuple[str, ...]:
    value = table[key]
    if not isinstance(value, list) or not all(isinstance(v, str) and _NAME.fullmatch(v) for v in value):
        raise OpsConfigError(f"[hot_tier] {key} is not a list of relation names")
    return tuple(value)


def _date(table: dict[str, object], key: str) -> date | None:
    value = table[key]
    if value == "":
        return None
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        raise OpsConfigError(f"[renewals] {key} is not YYYY-MM-DD") from None


def load_ops(path: Path = OPS_FILE) -> OpsConfig:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    if set(data) != set(_KEYS) or any(not isinstance(data[t], dict) or set(data[t]) != k for t, k in _KEYS.items()):
        raise OpsConfigError(f"{path.name} holds exactly {sorted(_KEYS)} with their keys")
    hot, renewals = data["hot_tier"], data["renewals"]
    ticket, alert = hot["ticket_bytes"], hot["alert_bytes"]
    if not all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in (ticket, alert)) or ticket >= alert:
        raise OpsConfigError("[hot_tier] ticket_bytes and alert_bytes are positive integers, ticket below alert")
    for key in _KEYS["renewals"]:
        if not isinstance(renewals[key], str):
            raise OpsConfigError(f"[renewals] {key} is not a string")
    return OpsConfig(
        HotSet(_names(hot, "tables"), _names(hot, "indexes_of"), ticket, alert),
        _date(renewals, "dmca_registered"),
        _date(renewals, "domain_expires"),
    )
