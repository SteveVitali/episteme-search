"""The budget rules the launch checklist relies on, as configuration tests (M4c.6 AC-4; spec Part 09 §9.2, Part 10
§10.4, §10.5; REQ-D1-33, REQ-D2-12; ADR-080 decision 6).

``budget_rule_problems`` over ``config/quotas.toml`` as committed, and over copies with one ``[budgets]`` value
changed: ``llm_month`` above the recorded workspace limit fails; a ``voyage_month`` raise without an equal ``llm_month``
cut fails (a cold-path month moves the re-embed cost dollar for dollar); ``variable_month`` and the cap never rise.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest

from es.config.quotas import QUOTAS_FILE, RATIFIED_BUDGETS, Quotas, budget_rule_problems, load_quotas
from tests.support.pins import REPO_ROOT

REEMBED = Decimal("7.41")  # Part 10 §10.4: the cold-path re-embed of 1.06 M documents


def budgets_with(tmp_path: Path, **values: str) -> Quotas:
    """``config/quotas.toml`` with ``[budgets]`` keys changed, read through the one loader."""
    text = QUOTAS_FILE.read_text(encoding="utf-8")
    for key, value in values.items():
        text, n = re.subn(rf"^{key} = [^\s#]+", f"{key} = {value}", text, count=1, flags=re.MULTILINE)
        assert n == 1, key
    path = tmp_path / "quotas.toml"
    path.write_text(text, encoding="utf-8")
    return load_quotas(path)


def test_the_committed_budgets_pass_every_rule() -> None:
    """The rules, not the values: a lowering or a cold-path month passes too (the values are REQ-F3-01's test's)."""
    assert budget_rule_problems(load_quotas()) == []


def test_the_ruled_values_are_section_10_5s() -> None:
    """What a change is measured against, read from the ratified spec (frozen input), not from the committed file."""
    spec = " ".join((REPO_ROOT / "docs/spec_src/10_capacity-cost-evaluation.md").read_text(encoding="utf-8").split())
    assert "`llm_month` $20, `voyage_month` $11, `variable_month` $31" in spec and "the $100 cap" in spec
    assert dict(RATIFIED_BUDGETS) == {"cap": 100, "llm_month": 20, "voyage_month": 11, "variable_month": 31}


# ---- REQ-D1-33: `llm_month` at most the recorded workspace limit ----------------------------------------------------


def test_llm_month_above_the_recorded_workspace_limit_fails(tmp_path: Path) -> None:
    ruled = budgets_with(tmp_path, llm_month="20", voyage_month="11")  # §10.5's values, whatever is committed
    [problem] = budget_rule_problems(ruled, Decimal("19.99"))
    assert "llm_month 20 is above the Anthropic workspace limit 19.99 (REQ-D1-33)" in problem
    assert budget_rule_problems(ruled, Decimal(20)) == []  # equal is within it
    assert any("REQ-D1-33" in p for p in budget_rule_problems(budgets_with(tmp_path, anthropic_workspace_limit="19")))


# ---- REQ-D2-12: a raise of `voyage_month` is paid by an equal cut of `llm_month`; nothing else rises -------------


def test_a_voyage_month_raise_without_an_equal_llm_month_cut_fails(tmp_path: Path) -> None:
    raised = budgets_with(tmp_path, voyage_month=str(11 + REEMBED), llm_month="20")
    [problem] = budget_rule_problems(raised)
    assert "voyage_month is raised by 7.41 with llm_month cut by 0" in problem and "REQ-D2-12" in problem
    partly = budgets_with(tmp_path, voyage_month=str(11 + REEMBED), llm_month="15")
    assert any("REQ-D2-12" in p for p in budget_rule_problems(partly))


@pytest.mark.parametrize("llm", [str(20 - REEMBED), "10"], ids=["an equal cut", "a larger cut"])
def test_a_cold_path_month_that_moves_the_cost_dollar_for_dollar_passes(tmp_path: Path, llm: str) -> None:
    assert budget_rule_problems(budgets_with(tmp_path, voyage_month=str(11 + REEMBED), llm_month=llm)) == []


@pytest.mark.parametrize(("key", "value"), [("variable_month", "31.01"), ("cap", "101")])
def test_variable_month_and_the_cap_never_rise(tmp_path: Path, key: str, value: str) -> None:
    [problem] = budget_rule_problems(budgets_with(tmp_path, **{key: value}))
    assert problem.startswith(f"{key} {value} rises above its ruled") and "(§10.4, §10.5)" in problem


def test_llm_month_never_rises_even_paid_for_by_a_voyage_cut(tmp_path: Path) -> None:
    """§10.4: the one move is `llm_month` to `voyage_month`; the reverse is "any other rebalancing", a ruling."""
    [problem] = budget_rule_problems(budgets_with(tmp_path, llm_month="22", voyage_month="9"))
    assert problem.startswith("llm_month 22 rises above its ruled 20")


def test_lowering_a_line_is_never_refused(tmp_path: Path) -> None:
    lowered = budgets_with(tmp_path, llm_month="15", voyage_month="9", variable_month="24", cap="90")
    assert budget_rule_problems(lowered) == []
