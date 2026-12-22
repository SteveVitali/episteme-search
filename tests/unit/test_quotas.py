"""`config/quotas.toml` and its one loader (spec Part 10 §10.5 "Values"; manifest Shared decisions, M0.2)."""

from __future__ import annotations

import math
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


# ---- M3.1 AC1: the values output.md §11 lists (REQ-D2-05, REQ-F3-02) ----------------------------------------------

OUTPUT = (REPO_ROOT / "docs" / "design" / "capacity" / "output.md").read_text(encoding="utf-8")


def _section_11_rows() -> dict[str, tuple[str, str]]:
    """``output.md`` §11's quota table: quota name → (value cell, basis cell), the worksheet's generated output."""
    section = OUTPUT.split("## 11. Per-feature quotas", 1)[1].split("\n## ", 1)[0]
    rows: dict[str, tuple[str, str]] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0].startswith("`"):
            rows[cells[0].split("`")[1]] = (cells[2].strip("*"), cells[3])
    return rows


def test_every_quota_output_md_section_11_lists_equals_the_free_plan() -> None:
    """REQ-D2-05 and REQ-F3-02: Ask 3 and summaries 10 a day, the rest unchanged, as ``output.md`` §11 lists them
    (``rate_minute``'s cell is "60, burst 10"; ``monitors_active`` names its global cap beside it)."""
    rows, free = _section_11_rows(), load_quotas().plan()
    assert set(rows) == {"ask_daily", "summary_daily", "ask_concurrent", "search_daily", "rerank_daily", "read_daily",
                         "rate_minute", "monitors_active", "keys_active"}  # fmt: skip
    assert rows["ask_daily"][0] == "3" and rows["summary_daily"][0] == "10"  # Q-55
    for quota, (value, _) in rows.items():
        if quota == "rate_minute":
            minute, burst = (int(v) for v in re.findall(r"\d+", value))
            assert (free["rate_minute"], free["rate_burst"]) == (minute, burst)
        else:
            assert free[quota] == int(value.replace(",", "")), quota
    service = load_quotas().service
    assert "global 5,000" in rows["monitors_active"][1] and service["monitors_global"] == 5000


def test_rerank_daily_is_sized_by_rerank_account_share() -> None:
    """REQ-D2-04's value: floor50(rerank_account_share x the affordable reranked pages a day), as §11's basis cell
    states it (``rerank_account_share`` is the worksheet's assumption, 25%)."""
    basis = _section_11_rows()["rerank_daily"][1]
    match = re.search(r"floor50\((\d+)% x ([\d,]+) affordable", basis)
    assert match is not None, basis
    share, affordable = int(match[1]) / 100, int(match[2].replace(",", ""))
    assert load_quotas().plan().integer("rerank_daily") == math.floor(share * affordable / 50) * 50 == 250


# ---- M3.4 AC1: one configuration, the values of output.md §9 (REQ-D2-02, REQ-F3-01) ---------------------------------


def _dollars(text: str) -> float:
    match = re.search(r"\$(\d+(?:\.\d+)?)", text)
    assert match is not None, text
    return float(match[1])


def test_the_budgets_equal_output_md_section_9() -> None:
    """The $100 cap split by line, value by value. §9 has no cell for the cap, the pacing factor and the embedding
    reserve: the first is its title, the other two are §10.4's."""
    title, section = OUTPUT.split("## 9. ", 1)[1].split("\n## ", 1)[0].split("\n", 1)
    header, _, row = [line.strip("|").split("|") for line in section.splitlines() if line.startswith("|")][:3]
    cells = {name.strip(" `"): value.strip(" *") for name, value in zip(header, row, strict=True)}
    gcp = re.search(r"GCP budget amount [^:]*: (\$\d+),.* stops the VM at (\$[\d.]+) \(([\d.]+) x", section)
    workspace = re.search(r"Anthropic workspace limit: (\$\d+\.\d+)", section)
    assert gcp is not None and workspace is not None
    llm, voyage = _dollars(cells["llm_month"]), _dollars(cells["voyage_month"])
    assert "`variable_month` = `voyage_month` + `llm_month`" in section
    budgets = load_quotas().budgets
    assert dict(budgets) == {
        "cap": _dollars(title),
        "other_fixed": _dollars(cells["Other fixed"]),
        "llm_month": llm,
        "voyage_month": voyage,
        "variable_month": voyage + llm,
        "pacing_factor": 1.5,
        "embedding_reserve": 0.08,
        "gcp_budget": _dollars(gcp[1]),
        "capper_stop_ratio": float(gcp[3]),
        "anthropic_workspace_limit": _dollars(workspace[1]),
    }
    assert (llm, voyage, voyage + llm) == (20, 11, 31)  # Q-54
    assert budgets["gcp_budget"] * budgets["capper_stop_ratio"] == pytest.approx(_dollars(gcp[2]))


_SELECTOR = re.compile(
    r"^(phase|profile|preset|scenario|tier|stage|mode|select\w*|use|active_\w+|\w+_(phase|profile|preset|set))$"
)
_MONTH_CAPS = {"llm_month", "voyage_month", "variable_month"}


def set_selecting_keys(config: Path) -> list[str]:
    """REQ-F3-01's grep over ``config/``: a key whose name chooses between sets, a ``budgets`` table beside
    ``quotas.toml``'s one, or a month cap outside it."""
    found: list[str] = []

    def walk(file: str, table: str, node: dict[str, object]) -> None:
        if file == "store_table.toml" and table.startswith("store.tables."):
            return  # the store table's column maps (M4b.2): their keys are the schema's column names, not settings
        for key, value in node.items():
            name = f"{table}.{key}" if table else key
            second_set = "budget" in key and name != "budgets" and isinstance(value, dict | list)
            elsewhere = key in _MONTH_CAPS | {"budgets"} and (file, table or key) != ("quotas.toml", "budgets")
            if _SELECTOR.match(key) or second_set or elsewhere:
                found.append(f"{file}: {name}")
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, dict):
                    walk(file, name, child)

    for path in sorted(config.glob("**/*.toml")):
        walk(path.name, "", tomllib.loads(path.read_text(encoding="utf-8")))
    return found


def test_no_key_of_config_selects_between_budget_sets(tmp_path: Path) -> None:
    assert set_selecting_keys(REPO_ROOT / "config") == []
    planted = {
        "a.toml": '[service]\nphase = "b"\n', "b.toml": 'active_budgets = "low"\n', "c.toml": "[budgets]\ncap = 1\n",
        "d.toml": '[llm]\nbudget_profile = "x"\n', "e.toml": "[llm]\nllm_month = 5\n",
        "quotas.toml": "[budgets]\nllm_month = 20\n[budgets.phase_b]\nllm_month = 5\n",
        "store_table.toml": "[store.budgets]\nphase = 1\n",  # only the column maps under store.tables are skipped
    }  # fmt: skip
    for name, text in planted.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert {entry.split(":")[0] for entry in set_selecting_keys(tmp_path)} == set(planted)
