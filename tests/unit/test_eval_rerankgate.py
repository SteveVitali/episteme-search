"""The rerank gate at M3 (§10.9; REQ-D3-13, REQ-F3-12, REQ-C2-28): the spread rule read before Δ̂, the slice it grows
to, the formula and the Opus reading that decides under §10.8 "Luna fails", the worst slice, the report's order."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from es_eval import metrics, rerankgate

REPO = Path(__file__).resolve().parents[2]

BETTER = ["a", "b", "c"]  # a is grade 3: first is best
WORSE = ["c", "b", "a"]


def _world(
    n: int, *, flip: Sequence[str] = (), luna_off: Sequence[str] = ()
) -> tuple[dict[str, dict[str, list[str]]], dict[str, dict[str, int]], dict[str, dict[str, int]], list[str]]:
    """``n`` queries where rerank puts the best document first, except in ``flip`` (rerank worse); Luna grades as Opus
    except in ``luna_off``, where it grades the other way round."""
    queries = [f"q{i:03d}" for i in range(n)]
    runs: dict[str, dict[str, list[str]]] = {"hybrid": {}, "hybrid_rerank": {}}
    opus: dict[str, dict[str, int]] = {}
    luna: dict[str, dict[str, int]] = {}
    for q in queries:
        runs["hybrid"][q] = WORSE if q not in flip else BETTER
        runs["hybrid_rerank"][q] = BETTER if q not in flip else WORSE
        opus[q] = {"a": 3, "b": 1, "c": 0}
        luna[q] = {"a": 0, "b": 1, "c": 3} if q in luna_off else dict(opus[q])
    return runs, opus, luna, queries


def _gate(runs: Any, opus: Any, luna: Any, queries: list[str], tags: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    stamps = iter(["2026-12-21T00:00:01Z", "2026-12-21T00:00:02Z"])
    return rerankgate.gate(
        runs, opus=opus, luna=luna, denied={}, queries=queries, reference=queries[:40], grown=queries[:96],
        tags=tags, now=lambda: next(stamps),
    )  # fmt: skip


def test_the_spread_rule_is_read_and_stamped_before_any_delta_hat() -> None:
    runs, opus, luna, queries = _world(120)
    report = _gate(runs, opus, luna, queries, {})
    assert report["spread"] == {"read_at": "2026-12-21T00:00:01Z", "queries": 40, "limit": 0.06, "m": 40,
                                "sd": 0.0, "grows": False}  # fmt: skip
    assert report["estimated_at"] == "2026-12-21T00:00:02Z"
    assert next(iter(report)) == "spread"
    assert report["m"] == 40


def test_a_spread_past_0_06_grows_the_slice_to_the_96_and_nothing_else_does() -> None:
    runs, opus, luna, queries = _world(120, luna_off=[f"q{i:03d}" for i in range(0, 40, 4)])
    report = _gate(runs, opus, luna, queries, {})
    assert report["spread"]["sd"] > 0.06
    assert (report["spread"]["m"], report["spread"]["grows"], report["m"]) == (96, True, 96)
    # Luna wrong on 10 of the grown 96: the correction is the mean of Δ_Opus - Δ_Luna over the 96.
    d = metrics.ndcg_at_10(BETTER, opus["q000"]) - metrics.ndcg_at_10(WORSE, opus["q000"])
    assert report["corrected"]["corrected"] == pytest.approx(report["uncorrected"]["delta"] + 10 * 2 * d / 96)


def test_the_formula_and_the_opus_reading_agree_when_luna_grades_as_opus() -> None:
    runs, opus, luna, queries = _world(120, flip=["q100"])
    report = _gate(runs, opus, luna, queries, {})
    assert report["corrected"]["corrected"] == pytest.approx(report["uncorrected"]["delta"])
    assert report["decides"]["delta"] == pytest.approx(report["corrected"]["corrected"])
    assert report["ships"] is True and report["agree"] is True
    assert report["decides"]["judged_at_10"] == {"hybrid": 1.0, "hybrid_rerank": 1.0}


def test_a_slice_of_15_lowered_past_0_03_keeps_rerank_off_whatever_the_mean() -> None:
    flipped = [f"q{i:03d}" for i in range(100, 115)]
    runs, opus, luna, queries = _world(120, flip=flipped)
    tags = {q: ["deep-detail"] for q in flipped}
    report = _gate(runs, opus, luna, queries, tags)
    assert report["decides"]["delta"] > metrics.GATE_DELTA and report["decides"]["lower"] > 0
    assert report["worst_slice"]["tag"] == "deep-detail" and report["worst_slice"]["n"] == 15
    assert report["decides"]["worst_slice_holds"] is False
    assert report["ships"] is False
    # 14 such queries are a slice under the rule's n: it ships.
    tags = {q: ["deep-detail"] for q in flipped[:14]}
    assert _gate(runs, opus, luna, queries, tags)["ships"] is True


def test_the_reference_deltas_are_on_documents_both_models_judged() -> None:
    opus = {"q": {"a": 3, "b": 1, "x": 3}}
    luna = {"q": {"a": 3, "b": 1}}
    assert rerankgate.condensed_to(opus, luna, ["q"]) == {"q": {"a": 3, "b": 1}}


def test_the_slices_must_nest() -> None:
    runs, opus, luna, queries = _world(120)
    with pytest.raises(ValueError, match="40 queries inside the 96"):
        rerankgate.gate(
            runs, opus=opus, luna=luna, denied={}, queries=queries, reference=queries[:40], grown=queries[50:146],
            tags={}, now=lambda: "t",
        )  # fmt: skip


def test_same_lists_counts_unchanged_top_tens() -> None:
    first = {"hybrid": {"q1": ["a", "b"], "q2": ["a"]}, "hybrid_rerank": {"q1": ["b"], "q2": ["a"]}}
    now = {"hybrid": {"q1": ["a", "b"], "q2": ["b"]}, "hybrid_rerank": {"q1": ["b"], "q2": ["a"]}}
    assert rerankgate.same_lists(first, now, ["q1", "q2"]) == {"hybrid": 1, "hybrid_rerank": 2}


def test_the_report_prints_the_spread_first_then_both_deltas_the_bound_and_the_worst_slice() -> None:
    runs, opus, luna, queries = _world(120, flip=["q100"])
    text = rerankgate.render(_gate(runs, opus, luna, queries, {"q100": ["local"]}))
    assert text.index("Spread rule, read 2026-12-21T00:00:01Z") < text.index("| uncorrected |")
    for needed in ("| uncorrected | Luna |", "| corrected (the formula) |", "| **deciding**", "Worst slice (Opus)"):
        assert needed in text


def test_the_configured_rerank_default_is_the_committed_gates_outcome() -> None:
    report = REPO / "eval" / "reports" / "m3.9-rerank-gate.json"
    if not report.exists():
        pytest.skip("the gate's report is committed by M3.9's pass 2")
    import json

    outcome = json.loads(report.read_text(encoding="utf-8"))["ships"]
    with (REPO / "config" / "search.toml").open("rb") as f:
        assert tomllib.load(f)["rerank"]["rerank_enabled"] is outcome
