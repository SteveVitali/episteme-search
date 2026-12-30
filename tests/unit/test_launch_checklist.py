"""The launch checklist against the spec (M4c.6 AC-2, AC-9, AC-10; spec Part 09 §9.13 "Launch checklist", §9.2;
Part 10 §10.5; Part 11 §11.8, §11.13; REQ-D1-32, REQ-E1-19, REQ-D1-33's record, REQ-B2-23's item; REQ-D2-06's and
REQ-F3-07's checklist clauses; ADR-080 decision 5).

Every HP item of §11.8 is in ``ops/launch-checklist.md`` once, mapped to the HUMAN rows that §11.8 maps it to, or
closed, removed or void as its "Not scheduled" table says; the blockers are REQ-D1-32's; §9.13's other rows are the
launch rows; the budget row's three amounts are the configured ones; and a recorded workspace limit holds
``llm_month``. The expected mapping is read from the spec, never restated here. The checklist is a living record that
M4c.10, M4c.7 and the operator fill in, so no test reads a box's state (BM-TEST-01).
"""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from es.config.quotas import RATIFIED_BUDGETS, budget_rule_problems, load_quotas
from es.vendors.voyage import RERANK_MODEL, OptOutGate, VoyageOptOutUnsetError
from tests.support.pins import REPO_ROOT
from tests.unit.test_voyage_client import ARGS, Vendor, _client

CHECKLIST = REPO_ROOT / "ops" / "launch-checklist.md"
HUMAN = REPO_ROOT / "docs" / "spec_src" / "11_build-ladder.md"
HP_IDS = [*(f"HP-{n}" for n in range(1, 15)), "HP-C6-1", "HP-C6-2", "HP-C6-3", "HP-F1-1"]
_HP = re.compile(r"HP-(?:C6-|F1-)?\d+")


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert match is not None, heading
    return match.group(1)


def _rows(section: str) -> list[list[str]]:
    rows = [[c.strip() for c in line.strip().strip("|").split(" | ")] for line in section.splitlines()
            if line.startswith("| ") and not line.startswith("|---")]  # fmt: skip
    return rows[1:]  # the header


def checklist() -> str:
    return CHECKLIST.read_text(encoding="utf-8")


def hp_rows() -> dict[str, dict[str, str]]:
    header = ["item", "what", "row", "status", "blocks", "done"]
    return {r[0]: dict(zip(header, r, strict=True)) for r in _rows(_section(checklist(), "HP items"))}


def spec_mapping() -> tuple[dict[str, set[str]], dict[str, tuple[set[str], str]]]:
    """§11.8: the HUMAN rows each HP item maps to, and the "Not scheduled" items with their rows and state."""
    text = HUMAN.read_text(encoding="utf-8")
    part = text[text.index("## 11.8 Human prerequisites") : text.index("## 11.9")]
    mapped: dict[str, set[str]] = {}
    for line in part.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
        if len(cells) == 5 and re.fullmatch(r"H\d+", cells[0]):
            for hp in _HP.findall(cells[2]):
                mapped.setdefault(hp, set()).add(cells[0])
    unscheduled: dict[str, tuple[set[str], str]] = {}
    for line in part.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
        if len(cells) == 2 and re.fullmatch(r"H\d+(, H\d+)*", cells[0]):
            state = cells[1].split(":")[0]
            for hp in _HP.findall(cells[1]):
                unscheduled[hp] = (set(cells[0].split(", ")), state)
    return mapped, unscheduled


# ---- AC-2: every HP item, mapped or marked (REQ-E1-19, REQ-D1-32) ----------------------------------------------


def test_every_hp_item_is_listed_once_in_order() -> None:
    items = [r[0] for r in _rows(_section(checklist(), "HP items"))]
    assert items == HP_IDS


def test_each_open_item_maps_to_the_human_rows_of_section_11_8() -> None:
    mapped, unscheduled = spec_mapping()
    assert set(mapped) | set(unscheduled) == set(HP_IDS)  # §11.8 accounts for every item
    rows = hp_rows()
    for hp, humans in mapped.items():
        listed = set(re.findall(r"H\d+", rows[hp]["row"]))
        assert listed == humans, (hp, listed, humans)
        if hp == "HP-9":  # Q-112: waived by the operator until the entity exists, never done
            assert rows[hp]["status"].startswith("waived by the operator") and rows[hp]["done"] == "n/a", hp
            continue
        assert rows[hp]["status"] in {"open", "done"} and rows[hp]["done"] in {"[ ]", "[x]"}, hp  # its state is live


def test_each_unscheduled_item_is_marked_closed_removed_or_void_as_section_11_8_says() -> None:
    _, unscheduled = spec_mapping()
    rows = hp_rows()
    for hp, (humans, state) in unscheduled.items():
        assert state in {"closed", "removed", "void"}, (hp, state)
        assert rows[hp]["status"].startswith(f"{state}:"), (hp, rows[hp]["status"])
        assert set(re.findall(r"H\d+", rows[hp]["row"])) == humans, hp
        assert (rows[hp]["blocks"], rows[hp]["done"]) == ("nothing", "n/a"), hp


def test_hp_3_8_and_9_block_launch_and_hp_14_through_gate_g3() -> None:
    """REQ-D1-32 (S-265) as amended by Q-112: HP-3, HP-8, HP-9 block launch, HP-9 waived by the operator until the
    entity exists; HP-14 through GATE-G3; HP-8 also the first Voyage call."""
    rows = hp_rows()
    for hp in ("HP-3", "HP-8", "HP-9"):
        assert re.search(r"\blaunch\b", rows[hp]["blocks"]), hp
    assert rows["HP-14"]["blocks"] == "launch (GATE-G3)"
    assert "first Voyage call" in rows["HP-8"]["blocks"]
    blockers = {hp for hp, r in rows.items() if re.search(r"\blaunch\b", r["blocks"])}
    assert {"HP-3", "HP-8", "HP-9", "HP-14"} <= blockers
    assert "HP-9 waived by the operator until the entity exists, Q-112" in " ".join(checklist().split())


def test_the_real_voyage_client_still_refuses_to_send_without_the_opt_out() -> None:
    """REQ-D1-32's acceptance (REQ-B2-26, I-4): HP-8's date is what opens the client; without it nothing is sent."""
    vendor = Vendor()
    client = _client(vendor, OptOutGate())
    with pytest.raises(VoyageOptOutUnsetError):
        client.embed(["text"], **ARGS)
    with pytest.raises(VoyageOptOutUnsetError):
        client.rerank("q", ["d"], model=RERANK_MODEL)
    assert vendor.requests == []


# ---- the launch rows of §9.13 ------------------------------------------------------------------------------------


def test_the_launch_rows_carry_section_9_13s_rows_without_an_hp_item() -> None:
    rows = {r[0]: " ".join(r[1:]) for r in _rows(_section(checklist(), "Launch rows"))}
    assert list(rows) == [f"L-{n}" for n in range(1, 10)]
    needles = {
        "L-1": ("pulumi up", "H18"),
        "L-2": ("nine probe checks", "staging CA"),
        "L-3": ("nine probe checks", "production CA"),
        "L-4": ("workspace limit", "Voyage", "before the backfill"),
        "L-5": ("live capper test", "ratio 1.2", "drill VM", "es-drill", "makes the cut"),
        "L-6": ("after the backfill and M4c.7's evaluation runs", "lowered", "steady values"),
        "L-7": ("probe_api_key", "check 9 returns 200"),
        "L-8": ("dmca_registered", "60 days before its three-year end", "REQ-B2-23"),
        "L-9": (
            "outlet registry loaded in production",
            "es-admin registry load 1",
            "then `2`",
            "registry show",
            "before `es-admin backfill seed`",
            "Q-110",
            "D-M4c.10b-1",
        ),
    }
    for row, words in needles.items():
        for word in words:
            assert word in rows[row], (row, word)


# ---- AC-9, AC-10: the budget row (REQ-D2-06, REQ-F3-07) ----------------------------------------------------------


def _dollars(cell: str) -> Decimal:
    match = re.fullmatch(r"\$(\d+(?:\.\d{2})?)", cell)
    assert match is not None, cell
    return Decimal(match[1])


def test_the_budget_row_holds_the_configured_64_76_80_and_22() -> None:
    """The $22 is §10.5's ruled `llm_month` plus 10%, not the committed one: a cold-path month lowers `llm_month`
    (REQ-D2-12) and leaves the workspace limit where it is."""
    budgets = load_quotas().budgets
    rows = {r[0]: r for r in _rows(_section(checklist(), "The budget row"))}
    gcp = Decimal(str(budgets["gcp_budget"]))
    assert _dollars(rows["GCP project budget"][1]) == gcp == 64
    assert _dollars(rows["Capper stop"][1]) == gcp * Decimal(str(budgets["capper_stop_ratio"])) == Decimal("76.80")
    limit = _dollars(rows["Anthropic workspace spend limit"][1])
    assert limit == Decimal(str(budgets["anthropic_workspace_limit"])) == RATIFIED_BUDGETS["llm_month"] * Decimal("1.1")


def _recorded() -> dict[str, list[str]]:
    return {r[0]: r for r in _rows(_section(checklist(), "Recorded values"))}


def test_the_recorded_values_plan_section_9_2s_limits_and_each_is_recorded_or_blank() -> None:
    """REQ-D1-33: the workspace limit and the Voyage limits before and after the backfill (§9.2's values)."""
    rows = _recorded()
    planned = {
        "Anthropic workspace spend limit": "$22",
        "Voyage `voyage-4-lite` TPM, until the backfill is done": "8,000,000",
        "Voyage RPM, until the backfill is done": "600",
        "Voyage embeddings TPM, after the backfill": "400,000",
        "Voyage embeddings RPM, after the backfill": "600",
        "Voyage reranker TPM, after the backfill": "200,000",
        "Voyage reranker RPM, after the backfill": "60",
    }
    assert {name: r[1] for name, r in rows.items()} == planned
    spec = " ".join((REPO_ROOT / "docs" / "spec_src" / "09_edge-deployment-ops.md").read_text(encoding="utf-8").split())
    for phrase in ("spend limit **$22**", "8 M TPM for `voyage-4-lite`", "and 600 RPM until the backfill is done",
                   "400,000 TPM and 600 RPM for embeddings", "200,000 TPM and 60 RPM for the reranker"):  # fmt: skip
        assert phrase in spec, phrase
    for name, (_, _, recorded, at) in ((n, r) for n, r in rows.items()):
        if recorded == "—":
            assert at == "—", name
        else:  # once recorded, a value and a UTC time
            # in the planned value's own form: dollars as `_dollars` reads them, limits as a plain count
            assert (_dollars(recorded) > 0) if planned[name].startswith("$") else re.fullmatch(r"\d[\d,]*", recorded)
            assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at), name


def test_llm_month_is_within_the_workspace_limit_the_checklist_records() -> None:
    """REQ-D1-33's configuration test against the live record: the recorded limit when there is one (D2-06)."""
    recorded = _recorded()["Anthropic workspace spend limit"][2]
    limit = None if recorded == "—" else _dollars(recorded)
    assert budget_rule_problems(load_quotas(), limit) == []


# ---- Q-112 (M4c.10d): HP-9 and L-8 waived while no designation exists; never shown done ------------------------

WAIVED = ("waived by the operator until the entity exists (Q-112; GATE DECISIONS 2026-12-30T07:54:23Z, "
          "2026-12-30T07:55:48Z)")  # fmt: skip


def _all_rows() -> dict[str, list[str]]:
    text = checklist()
    return {r[0]: r for heading in ("HP items", "Launch rows") for r in _rows(_section(text, heading))}


def test_only_hp_9_and_l_8_may_be_waived_each_citing_the_operators_words_and_never_done() -> None:
    from es.config.ops import load_ops

    waived = {row: cells for row, cells in _all_rows().items() if any("waived" in c for c in cells)}
    assert set(waived) <= {"HP-9", "L-8"}
    for row, cells in waived.items():
        assert any(WAIVED in c for c in cells), row
        assert cells[-1] != "[x]", row  # a waived row is never shown done
    # HP-9 and L-8 are waived exactly while config/ops.toml records no DMCA designation (Q-112, §9.11)
    assert (set(waived) == {"HP-9", "L-8"}) == (load_ops().dmca_registered is None)
    if waived:
        assert hp_rows()["HP-9"]["done"] == "n/a" and _all_rows()["L-8"][-1] == "n/a"


def test_hp_c6_2_is_the_one_address_and_hp_14_holds_the_launch_day_publish_commands() -> None:
    rows = hp_rows()
    assert "the one contact address for legal, privacy and abuse mail" in rows["HP-C6-2"]["what"]
    assert re.search(r"\blaunch\b", rows["HP-C6-2"]["blocks"]) and rows["HP-C6-2"]["status"] == "open"
    for doc in ("terms", "acceptable-use", "privacy"):
        assert f"`es-admin terms publish {doc} 2026-12-30 --effective <launch day>`" in rows["HP-14"]["what"], doc
    assert rows["HP-14"]["blocks"] == "launch (GATE-G3)" and rows["HP-14"]["status"] == "open"


def test_the_rows_that_rely_on_separate_keys_stay_open_and_are_named_a_gate_g3_finding() -> None:
    text = " ".join(checklist().split())
    assert hp_rows()["HP-7"]["status"] == "open"
    assert text.count("DECISIONS 2026-12-24T04:17:36Z and 2026-12-30T07:46:22Z") == 2  # the HP note and the budget's
    assert text.count("a GATE-G3 finding for the operator, not done and not waived here") == 2
