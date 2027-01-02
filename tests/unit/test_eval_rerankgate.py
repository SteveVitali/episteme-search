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
    """The last reading of row 9 decides: R6's, with the reserve (M4c.7c), over M3.9's; the operator's timing rule
    then held (GATE DECISIONS 2027-01-02T03:17:01Z; ADR-097)."""
    report = REPO / "eval" / "reports" / "r6-rerank-gate-2027-01-02.json"
    import json

    outcome = json.loads(report.read_text(encoding="utf-8"))["ships"]
    earlier = json.loads((REPO / "eval" / "reports" / "m3.9-rerank-gate.json").read_text(encoding="utf-8"))
    assert outcome is True and earlier["ships"] is False
    with (REPO / "config" / "search.toml").open("rb") as f:
        assert tomllib.load(f)["rerank"]["rerank_enabled"] is outcome


# ---- row 9 again at R6, and what the gate takes (M4c.7c; ADR-094) ---------------------------------------------------

RECORDED = {"read_at": "2026-12-21T17:43:21Z", "queries": 40, "limit": 0.06, "m": 96, "sd": 0.0943, "grows": True}


def _r6(n: int = 265, **world: Any) -> tuple[dict[str, Any], list[str]]:
    runs, opus, luna, queries = _world(n, **world)
    stamps = iter(["2027-01-02T00:00:01Z"])
    report = rerankgate.gate_r6(runs, opus=opus, luna=luna, denied={}, queries=queries, ref=queries[:96], tags={},
                                recorded=RECORDED, now=lambda: next(stamps))  # fmt: skip
    return report, queries


def test_row_9_at_r6_reads_every_query_with_m_as_m3_9_read_it_and_never_reads_the_spread_again() -> None:
    # Luna wrong on a quarter of the first 40: a spread read now would differ from the recorded one; it is not read.
    report, _ = _r6(luna_off=[f"q{i:03d}" for i in range(0, 40, 4)])
    assert (report["n"], report["m"]) == (265, 96)
    assert report["spread"]["read_at"] == RECORDED["read_at"] and report["spread"]["sd"] == RECORDED["sd"]
    assert report["spread"]["read_again"] is False and report["spread"]["m"] == 96
    assert report["estimated_at"] == "2027-01-02T00:00:01Z"  # the only stamp taken: Δ̂'s
    assert report["uncorrected"]["delta"] > 0 and report["decides"]["delta"] > 0  # rerank is better on every query
    assert report["corrected"]["corrected"] > report["uncorrected"]["delta"]  # Luna's misses corrected on the 96
    assert report["worst_slice"] is None  # no tag slice of n ≥ 15


def test_row_9_at_r6_refuses_another_m_or_a_query_without_both_runs() -> None:
    runs, opus, luna, queries = _world(265)
    with pytest.raises(ValueError, match=r"M3\.9 read m = 96"):
        rerankgate.gate_r6(runs, opus=opus, luna=luna, denied={}, queries=queries, ref=queries[:40], tags={},
                           recorded=RECORDED, now=lambda: "t")  # fmt: skip
    del runs["hybrid_rerank"]["q200"]
    with pytest.raises(ValueError, match="without both runs"):
        rerankgate.gate_r6(runs, opus=opus, luna=luna, denied={}, queries=queries, ref=queries[:96], tags={},
                           recorded=RECORDED, now=lambda: "t")  # fmt: skip


def test_row_9_at_r6_renders_its_own_title_and_says_the_spread_is_not_read_again() -> None:
    report, _ = _r6()
    report["splits"] = "dev + test + reserve"
    text = rerankgate.render(report, "R6: row 9 again, the reserve included (§10.9)")
    assert text.startswith("# R6: row 9 again") and "It is not read again" in text
    assert "N = 265 (GS-T dev + test + reserve)" in text


def _counts(queries: int, *, served: int | None = None, reranked: int | None = None, key: str = "variants") -> Any:
    whole = {
        "hybrid": {"mode": "hybrid", "rerank": False, "served": {"hybrid": queries}, "reranked": 0},
        "hybrid_rerank": {"mode": "hybrid", "rerank": True, "served": {"hybrid": queries}, "reranked": queries},
    }
    if served is not None:
        whole["hybrid"]["served"] = {"hybrid": served, "lexical": queries - served}
    if reranked is not None:
        whole["hybrid_rerank"]["reranked"] = reranked
    return {"queries": queries, key: whole}


def test_the_gate_takes_runs_only_with_counts_of_every_query_whole() -> None:
    rerankgate.require_counts({"a.json": _counts(164, key="runs"), "b.json": _counts(145, key="runs")}, 212)
    rerankgate.require_counts({"reserve.json": _counts(53)}, 53)
    refused = {
        "no counts": ({"a.json": {"queries": 212}}, "no served and reranked counts"),
        "no report": ({}, "without the report"),
        "a lexical fallback": ({"a.json": _counts(212, served=211)}, "hybrid served"),
        "a rerank skipped": ({"a.json": _counts(212, reranked=200)}, "reranked 200 of 212"),
        "too few queries": ({"a.json": _counts(100)}, "fewer than the gate's 212"),
    }
    for reports, said in refused.values():
        with pytest.raises(rerankgate.CountsRefusedError, match=said):
            rerankgate.require_counts(reports, 212)


def test_the_committed_first_runs_reports_pass_the_reader() -> None:
    import json

    reports = {p: json.loads((REPO / "eval" / "reports" / p).read_text(encoding="utf-8"))
               for p in ("m1.9-runs-gs-t.json", "m1.9-runs-gs-t-grow.json")}  # fmt: skip
    rerankgate.require_counts(reports, 212)
    rerankgate.require_counts(
        {
            "m1.9-variants-gs-t-grown-base.json": json.loads(
                (REPO / "eval" / "reports" / "m1.9-variants-gs-t-grown-base.json").read_text(encoding="utf-8")
            )
        },
        212,
    )
