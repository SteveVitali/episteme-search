"""The run report's schema and its text scan (M3.8 AC4, AC6; REQ-D3-30, REQ-F3-14; spec Part 10 §10.14 "Reports"; I-6;
Q-104; ADR-054)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from es_eval.answerreport import LIMITATION, MEMBERS, SCHEMA, ArticleText, ReportRefusedError, leaks, problems, write
from es_eval.flags import COLUMNS
from es_eval.golden import BANNER

AGREED = {"sentences": {"n": 40, "raw": 0.9, "kappa": 0.7, "ac1": 0.8}}
REPORT: dict[str, Any] = {
    "schema": SCHEMA,
    "run_id": "m39-r1",
    "config": {"snapshot": "s1", "watermark": 7, "commit": "c0ffee", "prompt_version": 1, "effort": "low", "k": 10,
               "pack_budget": 5_000, "rerank_window": 50, "recency": {"weight": 0.1}, "judges": {}},
    "banner": f"{BANNER}; labelers: gpt-6.2-sol@label-sol-1, gpt-6.2-astra@label-astra-1",
    "known_limitation": LIMITATION,
    "labelers": {"consensus:gpt-6.2-sol@label-sol-1+gpt-6.2-astra@label-astra-1": 50, "operator": 2},
    "per_item": [{"item_id": "ga-001", "outcome": "answered", "units": 3}],
    "slices": [{"slice": "scope:local", "n": 12, "value": 0.02}, {"slice": "scope:national", "n": 9, "value": 0.05}],
    "worst_slice": {"slice": "scope:national", "n": 9, "value": 0.05},
    "bootstrap": {"n": 60, "mean": 0.02, "lower": 0.0, "upper": 0.05, "seed": 1, "resamples": 10_000},
    "judged_at_10": 0.97,
    "delta": {"uncorrected": 0.01, "corrected": 0.008},
    "agreement": {"sol-astra": AGREED, "terra-sol": AGREED, "terra-astra": AGREED},
    "estimator": {"gated": {"bad": 0.02, "contradicted": 0.0}, "reported": {"raw_judge_rate": {"bad": 0.06}}},
    "sentences": [dict(zip(COLUMNS, ("m39-r1", "ga-001", 2, "unsupported", ""), strict=True))],
    "gates": [],
    "counts": {"protocol": 1},
    "names": {"served": 150, "flagged": 4, "confirmed": 1},
    "costs": {"usd": "1.23", "lines": {"7": "1.23"}},
    "not_measured": {},
}  # fmt: skip


def changed(**members: Any) -> dict[str, Any]:
    return copy.deepcopy(REPORT) | members


def test_a_whole_report_passes_its_schema() -> None:
    assert problems(REPORT) == [] and set(REPORT) == set(MEMBERS)


@pytest.mark.parametrize("name", sorted(MEMBERS))
def test_a_report_without_any_member_is_refused(name: str) -> None:
    assert problems({k: v for k, v in REPORT.items() if k != name}) == [f"{name}: missing"]


@pytest.mark.parametrize("name", ["shared_vendor", "shared_vendor_flag", "text"])
def test_there_is_no_member_for_a_shared_vendor_flag_or_text(name: str) -> None:
    assert problems(changed(**{name: False})) == [f"{name}: not a member of the schema"]
    assert "shared_vendor" not in json.dumps(sorted(MEMBERS))


def test_terras_agreement_with_each_labeler_is_printed_apart() -> None:
    pooled = changed(agreement={"sol-astra": AGREED, "terra": AGREED})
    assert problems(pooled) == ["agreement: an object with exactly sol-astra, terra-sol, terra-astra"]
    extra = changed(agreement=REPORT["agreement"] | {"shared_vendor_flag": False})
    assert problems(extra) == ["agreement: an object with exactly sol-astra, terra-sol, terra-astra"]


def test_the_known_limitation_is_stated_word_for_word() -> None:
    assert "OpenAI" in LIMITATION and "cannot be measured" in LIMITATION
    assert problems(changed(known_limitation="none")) == ["known_limitation: the stated line (Q-104)"]


def test_a_figure_that_was_not_measured_is_null_with_its_reason() -> None:
    assert problems(changed(delta=None)) == ["delta: null without a reason under not_measured"]
    assert problems(changed(delta=None, not_measured={"delta": "no compared run"})) == []
    assert problems(changed(banner=None, not_measured={"banner": "x"})) == ["banner: a str"]


@pytest.mark.parametrize(
    ("members", "problem"),
    [
        ({"schema": "es-answer-report/0"}, f"schema: {SCHEMA}"),
        ({"banner": "validated"}, "banner: model labels need the banner, the labelers and their versions (REQ-F3-08)"),
        ({"labelers": {}}, "banner: model labels need the banner, the labelers and their versions (REQ-F3-08)"),
        ({"judged_at_10": True}, "judged_at_10: a float"),
        ({"per_item": [{"item_id": "ga-001"}]}, "per_item: item_id and outcome"),
        ({"worst_slice": {"slice": "other", "n": 1, "value": 1.0}}, "worst_slice: one of the slices"),
        ({"sentences": [{"item_id": "ga-001", "sentence": "x"}]}, f"sentences: exactly {', '.join(COLUMNS)}"),
    ],
)  # fmt: skip
def test_a_malformed_member_is_named(members: dict[str, Any], problem: str) -> None:
    assert problems(changed(**members)) == [problem]


# ---- AC4: the text scan ---------------------------------------------------------------------------------------------

BODY = "The harbor council voted to add fourteen early crossings on weekdays after a crowded meeting."
DOCUMENT = ArticleText("Ferry plan passes", (None, "A short teaser about the new ferry plan.", BODY))


def noted(text: str) -> dict[str, Any]:
    return changed(counts={"note": text})


@pytest.mark.parametrize(
    ("report", "found"),
    [
        (REPORT, []),
        (noted("council VOTED to add, fourteen early"), ["1 document(s) or string(s) leak a passage"]),  # six words
        (noted("council voted to add fourteen"), []),  # five
        (noted("see: ferry plan passes!"), ["1 document(s) or string(s) leak a headline"]),
        (noted("short teaser about the new ferry"), ["1 document(s) or string(s) leak a passage"]),
        (noted("x CANARY-71 y"), ["1 document(s) or string(s) leak a canary"]),
        (changed(counts={BODY: 1}), ["1 document(s) or string(s) leak a passage"]),  # a key is a string too
    ],
)
def test_article_text_is_found_wherever_it_stands(report: dict[str, Any], found: list[str]) -> None:
    assert leaks(report, [DOCUMENT], ["CANARY-71"]) == found


def test_a_headline_of_two_words_is_no_leak() -> None:
    assert leaks(noted("ferry plan"), [ArticleText("Ferry plan", (BODY,))]) == []


def test_a_planted_headline_fails_the_write_and_nothing_is_written(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    with pytest.raises(ReportRefusedError, match="leak a headline") as refused:
        write(path, noted("Ferry plan passes"), [DOCUMENT])
    assert "Ferry" not in str(refused.value)
    with pytest.raises(ReportRefusedError, match="run_id: missing"):
        write(path, {k: v for k, v in REPORT.items() if k != "run_id"}, [DOCUMENT])
    assert not path.exists()
    write(path, REPORT, [DOCUMENT], ["CANARY-71"])
    assert json.loads(path.read_text(encoding="utf-8")) == REPORT
