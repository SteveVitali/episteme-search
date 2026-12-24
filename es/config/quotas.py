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
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

__all__ = [
    "DEFAULT_PLAN", "QUOTAS_FILE", "RATIFIED_BUDGETS", "Quotas", "QuotasError", "Values", "budget_rule_problems",
    "load_quotas",
]  # fmt: skip

QUOTAS_FILE = Path(__file__).resolve().parents[2] / "config" / "quotas.toml"
DEFAULT_PLAN = "free"
# Part 10 §10.5's ruled values (Q-54, K6): what ``budget_rule_problems`` measures a change against.
RATIFIED_BUDGETS: Mapping[str, Decimal] = MappingProxyType(
    {"cap": Decimal(100), "llm_month": Decimal(20), "voyage_month": Decimal(11), "variable_month": Decimal(31)}
)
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


def budget_rule_problems(quotas: Quotas, workspace_limit: Decimal | None = None) -> list[str]:
    """The budget rules the launch checklist relies on (M4c.6, ADR-080), each problem one line; none is a pass.

    - REQ-D1-33: ``llm_month`` is at most the Anthropic workspace limit: ``workspace_limit``, the value the operator
      recorded in ``ops/launch-checklist.md``, or ``[budgets] anthropic_workspace_limit`` when none is recorded.
    - REQ-D2-12 (Part 10 §10.4): a ``voyage_month`` above §10.5's $11 is a cold-path or space-migration month, whose
      re-embed cost moves from ``llm_month`` dollar for dollar, so the raise is at most the cut of ``llm_month`` below
      its $20; ``variable_month`` ($31) and the cap ($100) never rise, and nor does ``llm_month`` ($20): any other
      rebalancing is an operator ruling, which changes §10.5 and these values with it.

    ``load_quotas`` does not apply them: a test does, over the committed file (``tests/unit/test_budget_rules.py``),
    so a change that breaks one fails CI before it can be deployed (§10.1's change protocol).
    """
    budgets = quotas.budgets

    def money(key: str) -> Decimal:
        return Decimal(str(budgets[key]))

    problems: list[str] = []
    for key in ("cap", "variable_month", "llm_month"):
        if money(key) > RATIFIED_BUDGETS[key]:
            problems.append(f"{key} {money(key)} rises above its ruled {RATIFIED_BUDGETS[key]} (§10.4, §10.5)")
    raised = money("voyage_month") - RATIFIED_BUDGETS["voyage_month"]
    cut = RATIFIED_BUDGETS["llm_month"] - money("llm_month")
    if raised > 0 and raised > cut:
        problems.append(
            f"voyage_month is raised by {raised} with llm_month cut by {max(cut, Decimal(0))}: a re-embed month moves "
            "its cost dollar for dollar (REQ-D2-12)"
        )
    limit = money("anthropic_workspace_limit") if workspace_limit is None else workspace_limit
    if money("llm_month") > limit:
        problems.append(f"llm_month {money('llm_month')} is above the Anthropic workspace limit {limit} (REQ-D1-33)")
    return problems
