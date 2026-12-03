"""The one loader of ``config/quotas.toml`` (spec Part 10 §10.5 "Values"; manifest Shared decisions, M0.2).

The file is §10.5's block: ``[budgets]`` (USD), ``[plan.<name>]`` (account quotas by ``accounts.plan``; ``free`` is
the default and the base, and every other plan states only the keys it raises) and ``[service]`` (service-wide
values). Every reader goes through ``load_quotas``; no other module opens the file (a lint row checks it). Unknown
tables, plans and keys are refused rather than defaulted, so a typo fails loudly.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

__all__ = ["DEFAULT_PLAN", "QUOTAS_FILE", "Quotas", "QuotasError", "Values", "load_quotas"]

QUOTAS_FILE = Path(__file__).resolve().parents[2] / "config" / "quotas.toml"
DEFAULT_PLAN = "free"
_TABLES = frozenset({"budgets", "plan", "service"})

type Number = int | float


class QuotasError(KeyError):
    """An unknown table, plan or key, or a value that is not a number."""

    def __str__(self) -> str:  # KeyError would show the repr of its message
        return str(self.args[0]) if self.args else ""


class Values(Mapping[str, Number]):
    """One table's values. Reading a key the table does not have is refused (``QuotasError``), ``get`` included."""

    def __init__(self, table: str, values: Mapping[str, Number]) -> None:
        self._table = table
        self._values = MappingProxyType(dict(values))

    def __getitem__(self, key: str) -> Number:
        try:
            return self._values[key]
        except KeyError:
            raise QuotasError(f"[{self._table}] has no key {key!r}") from None

    def get(self, key: str, default: object = None) -> Number:
        """No silent default: an unknown key is refused like ``values[key]``."""
        return self[key]

    def integer(self, key: str) -> int:
        value = self[key]
        if not isinstance(value, int):
            raise QuotasError(f"[{self._table}] {key} is {value!r}, not an integer")
        return value

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"Values({self._table!r}, {dict(self._values)!r})"


@dataclass(frozen=True)
class Quotas:
    budgets: Values
    service: Values
    plans: Mapping[str, Values]  # every plan, each already filled from free

    def plan(self, name: str = DEFAULT_PLAN) -> Values:
        """A plan's values by ``accounts.plan``; ``free`` by default. An unknown plan is refused."""
        try:
            return self.plans[name]
        except KeyError:
            raise QuotasError(f"no plan {name!r} in quotas.toml (plans: {', '.join(sorted(self.plans))})") from None


def _numbers(table: str, raw: object) -> dict[str, Number]:
    if not isinstance(raw, dict):
        raise QuotasError(f"[{table}] is not a table")
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise QuotasError(f"[{table}] {key} is {value!r}, not a number")
    return dict(raw)


def load_quotas(path: Path = QUOTAS_FILE) -> Quotas:
    """Read and check the file: exactly its three tables; ``plan.free`` present; every other plan's keys among
    free's."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    if set(data) != _TABLES:
        raise QuotasError(f"{path.name} holds exactly [budgets], [plan.*] and [service]; found {sorted(data)}")
    plans_raw = data["plan"]
    if not isinstance(plans_raw, dict) or DEFAULT_PLAN not in plans_raw:
        raise QuotasError(f"{path.name} has no [plan.{DEFAULT_PLAN}], the base of every plan")
    base = _numbers(f"plan.{DEFAULT_PLAN}", plans_raw[DEFAULT_PLAN])
    plans: dict[str, Values] = {}
    for name, raw in plans_raw.items():
        values = _numbers(f"plan.{name}", raw)
        extra = set(values) - set(base)
        if extra:
            raise QuotasError(f"[plan.{name}] sets key(s) free does not have: {', '.join(sorted(extra))}")
        plans[name] = Values(f"plan.{name}", base | values)
    return Quotas(
        budgets=Values("budgets", _numbers("budgets", data["budgets"])),
        service=Values("service", _numbers("service", data["service"])),
        plans=MappingProxyType(plans),
    )
