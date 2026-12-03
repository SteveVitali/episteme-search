"""`config/quotas.toml` and its one loader (spec Part 10 §10.5 "Values"; manifest Shared decisions, M0.2)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from es.config.quotas import QUOTAS_FILE, QuotasError, load_quotas
from tests.lint.harness import RULES, check_config_readers
from tests.support.pins import REPO_ROOT

SPEC = (REPO_ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")


def spec_block() -> str:
    """§10.5's ```toml block, the one home of these numbers."""
    section = SPEC.split("## 10.5 ", 1)[1].split("## 10.6 ", 1)[0]
    block = section.split("```toml\n", 1)[1].split("```", 1)[0]
    assert block.startswith("# config/quotas.toml\n")
    return block


def test_the_file_parses_to_exactly_section_10_5s_block() -> None:
    """Every table and every key, compared value for value (comments may differ, numbers may not)."""
    assert tomllib.loads(QUOTAS_FILE.read_text(encoding="utf-8")) == tomllib.loads(spec_block())


def test_the_loader_returns_every_table_of_the_file() -> None:
    raw = tomllib.loads(spec_block())
    quotas = load_quotas()
    assert dict(quotas.budgets) == raw["budgets"]
    assert dict(quotas.service) == raw["service"]
    assert set(quotas.plans) == set(raw["plan"])


def test_free_is_the_default_plan() -> None:
    quotas = load_quotas()
    assert quotas.plan() is quotas.plan("free")
    assert dict(quotas.plan()) == tomllib.loads(spec_block())["plan"]["free"]


def test_bench_takes_free_for_every_key_it_omits() -> None:
    raw = tomllib.loads(spec_block())["plan"]
    bench = load_quotas().plan("bench")
    assert set(bench) == set(raw["free"])
    for key, value in bench.items():
        assert value == raw["bench"].get(key, raw["free"][key]), key
    assert bench.integer("rate_minute") == raw["bench"]["rate_minute"]
    assert bench["keys_active"] == raw["free"]["keys_active"]  # a key bench omits


def test_an_unknown_plan_or_key_is_refused() -> None:
    quotas = load_quotas()
    with pytest.raises(QuotasError, match="no plan 'pro'"):
        quotas.plan("pro")
    with pytest.raises(QuotasError, match=r"\[plan.free\] has no key 'ask_dialy'"):
        quotas.plan()["ask_dialy"]
    with pytest.raises(QuotasError, match="has no key"):
        quotas.plan().get("ask_dialy", 3)  # no silent default either
    with pytest.raises(QuotasError, match=r"\[budgets\] has no key"):
        quotas.budgets["llm_week"]
    assert "ask_daily" in quotas.plan() and "ask_dialy" not in quotas.plan()


def test_integer_refuses_a_fraction() -> None:
    with pytest.raises(QuotasError, match="not an integer"):
        load_quotas().budgets.integer("pacing_factor")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[budgets]\n[service]\n", "exactly [budgets], [plan.*] and [service]"),
        ("[budgets]\n[service]\n[plan.free]\na = 1\n[limits]\n", "exactly [budgets]"),
        ("[budgets]\n[service]\n[plan.bench]\na = 1\n", "no [plan.free]"),
        ("[budgets]\n[service]\n[plan.free]\na = 1\n[plan.bench]\nb = 2\n", "sets key(s) free does not have: b"),
        ('[budgets]\ncap = "100"\n[service]\n[plan.free]\na = 1\n', "cap is '100', not a number"),
        ("[budgets]\n[service]\nflag = true\n[plan.free]\na = 1\n", "flag is True, not a number"),
    ],
)
def test_a_malformed_file_is_refused(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "quotas.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(QuotasError, match=re.escape(message)):
        load_quotas(path)


# ---- one reader (a grep, run by the harness) -----------------------------------------------------------------------


def test_no_other_module_reads_the_file() -> None:
    assert "config-readers" in {rule.id for rule in RULES}
    assert check_config_readers(REPO_ROOT) == []


def _plant(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_a_second_reader_or_copy_fails_the_grep(tmp_path: Path) -> None:
    _plant(tmp_path, "es/config/quotas.py", 'FILE = "quotas.toml"\n')
    _plant(tmp_path, "es/shell/limits.py", '"""Reads quotas.toml (a docstring may say so)."""\nimport tomllib\n'
           'raw = tomllib.load(open("config/quotas.toml", "rb"))\n')  # fmt: skip
    _plant(tmp_path, "eval/es_eval/bench.py", 'NAME = f"{\'quotas\'}.toml" or "policy_defaults.toml"\n')
    _plant(tmp_path, "ops/quotas.toml", "[budgets]\n")
    _plant(tmp_path, "tests/unit/test_x.py", 'PATH = "config/quotas.toml"\n')  # tests may read it
    found = sorted(f"{v.path}:{v.line}" for v in check_config_readers(tmp_path))
    assert found == ["es/shell/limits.py:3", "eval/es_eval/bench.py:1", "ops/quotas.toml:0"]
