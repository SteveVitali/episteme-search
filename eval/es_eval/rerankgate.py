"""The rerank gate at M3 (spec Part 10 §10.9 "Rerank on by default", "The corrected rerank estimator"; §10.8 "Luna
fails"; REQ-D3-13, REQ-F3-12, REQ-C2-28; M3.9, ADR-058). Pure: ranked ``url_key`` lists and grades in, the report out.

Δ is nDCG@10 of ``hybrid_rerank`` minus ``hybrid`` per query, on condensed lists (§10.8 "Unjudged"). The order is the
spec's: the spread rule is read on the first 40 reference queries and recorded with its time **before** any Δ̂ is
computed, and nothing else changes m.

- **The formula as written** (``corrected``): Luna's Δ over the N gate queries, corrected by the mean of Δ_Opus - Δ_Luna
  over the m reference queries, both on the documents both judged.
- **The reading that decides** (``decides``): Luna failed its calibration (M1.9, ADR-036), so §10.8's "Luna fails"
  holds: Opus labelled every gate-deciding union, and Luna labels no gate input. The gate reads Δ_Opus over the N gate
  queries; with Opus on both legs the formula's correction term is zero and its variance is var(Δ_Opus) / N.

Both are printed with the uncorrected Δ (Luna's mean), the bound and the worst slice; the worst-slice rule is read on
the deciding labels. The report holds ids and figures, no text."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, Final

import numpy as np

from es.clock import Clock
from es_eval import gaterun, golden, metrics, pools, searchgates, searchruns
from es_eval.gaterun import REPO

__all__ = ["RUNS", "RUN_STEPS", "add_commands", "condensed_to", "gate", "opus_reading", "render", "same_lists"]

RUNS: Final = ("hybrid", "hybrid_rerank")
Grades = Mapping[str, Mapping[str, int]]


def condensed_to(grades: Grades, other: Grades, queries: Collection[str]) -> dict[str, dict[str, int]]:
    """``grades`` of ``queries`` kept to the documents ``other`` judged too: §10.9's "same documents"."""
    return {q: {k: g for k, g in grades.get(q, {}).items() if k in other.get(q, {})} for q in queries}


def same_lists(
    first: Mapping[str, Mapping[str, Sequence[str]]], now: Mapping[str, Mapping[str, Sequence[str]]],
    queries: Collection[str],
) -> dict[str, int]:  # fmt: skip
    """For each run, the gate queries whose top 10 today is the first judged run's, in order."""
    return {run: sum(list(first[run][q][:10]) == list(now[run][q][:10]) for q in queries) for run in RUNS}


def opus_reading(
    runs: Mapping[str, Mapping[str, Sequence[str]]], opus: Grades, denied: Mapping[str, Collection[str]],
    queries: Sequence[str], tags: Mapping[str, Sequence[str]],
) -> dict[str, Any]:  # fmt: skip
    """The Opus reading of a pair of runs: Δ_Opus over the gate queries, its bound, the worst slice and each run's
    ``judged@10`` (the share of each top 10 Opus judged)."""
    d = searchgates.sigma_deltas(runs["hybrid"], runs["hybrid_rerank"], opus, queries, denied)
    found = metrics.slices(d, tags)
    e = metrics.corrected_rerank(list(d.values()), list(d.values()), list(d.values()), worst_slice_holds=found.passes)
    judged = {r: pools.run_judged_at_10([(runs[r][q], opus.get(q, {}), denied.get(q, ())) for q in queries])
              for r in RUNS}  # fmt: skip
    return {"delta": e.corrected, "lower": e.lower, "variance": e.variance, "worst_slice_holds": e.worst_slice_holds,
            "worst_slice": None if found.worst is None else asdict(found.worst), "ships": e.ships,
            "judged_at_10": judged}  # fmt: skip


def gate(
    first: Mapping[str, Mapping[str, Sequence[str]]], *, opus: Grades, luna: Grades,
    denied: Mapping[str, Collection[str]], queries: Sequence[str], reference: Sequence[str],
    grown: Sequence[str], tags: Mapping[str, Sequence[str]], now: Callable[[], str],
) -> dict[str, Any]:  # fmt: skip
    """The gate's report. ``queries`` are GS-T's dev and test items (N), ``reference`` the reference slice's 40,
    ``grown`` the slice the spread rule grows to (the 96 frozen non-reserve queries, the 40 among them: §10.8's sample
    of 96 of the 96, so no draw chooses); ``now`` stamps the spread rule's reading, taken before any Δ̂ is computed."""
    hybrid, reranked = first["hybrid"], first["hybrid_rerank"]
    sizes = (len(reference), len(grown)) == (metrics.REFERENCE_M, metrics.REFERENCE_M_GROWN)
    if not sizes or not set(reference) <= set(grown):
        raise ValueError("the reference slice is 40 queries inside the 96 it grows to")
    # 1. The spread rule, on the first 40 reference queries, before any Δ̂.
    opus_ref = searchgates.sigma_deltas(hybrid, reranked, condensed_to(opus, luna, reference), reference, denied)
    luna_ref = searchgates.sigma_deltas(hybrid, reranked, condensed_to(luna, opus, reference), reference, denied)
    first_40 = [opus_ref[q] - luna_ref[q] for q in reference[: metrics.REFERENCE_M]]
    m = metrics.reference_slice_size(first_40)
    spread = {"read_at": now(), "queries": len(first_40), "limit": metrics.REFERENCE_SD_LIMIT, "m": m,
              "sd": float(np.asarray(first_40).std(ddof=1)), "grows": m != metrics.REFERENCE_M}  # fmt: skip
    # 2. Δ̂, its bound and the worst slice, on the slice the rule chose.
    ref = list(reference) if m == metrics.REFERENCE_M else list(grown)
    opus_ref = searchgates.sigma_deltas(hybrid, reranked, condensed_to(opus, luna, ref), ref, denied)
    luna_ref = searchgates.sigma_deltas(hybrid, reranked, condensed_to(luna, opus, ref), ref, denied)
    unpaired = [q for q in ref if not condensed_to(opus, luna, [q])[q]]
    if unpaired:
        raise ValueError(f"reference queries with no document both judged: {unpaired}")
    d_luna = searchgates.sigma_deltas(hybrid, reranked, luna, queries, denied)
    d_opus = searchgates.sigma_deltas(hybrid, reranked, opus, queries, denied)
    luna_slices, opus_slices = metrics.slices(d_luna, tags), metrics.slices(d_opus, tags)
    deciding = opus_reading(first, opus, denied, queries, tags) | {"labels": "opus (§10.8 'Luna fails')"}
    corrected = metrics.corrected_rerank(
        [d_luna[q] for q in queries], [opus_ref[q] for q in ref], [luna_ref[q] for q in ref],
        worst_slice_holds=luna_slices.passes,
    )  # fmt: skip
    threshold = {"delta_at_least": metrics.GATE_DELTA, "lower_above": 0.0, "slice_tolerance": metrics.SLICE_TOLERANCE}
    return {
        "spread": spread,
        "n": len(queries),
        "m": len(ref),
        "uncorrected": {"delta": corrected.uncorrected, "lower": corrected.uncorrected_lower, "labels": "luna"},
        "corrected": asdict(corrected) | {"labels": "luna, corrected on the reference slice by opus"},
        "decides": deciding,
        "threshold": threshold,
        "slices": [asdict(s) for s in opus_slices.slices],
        "worst_slice": None if opus_slices.worst is None else asdict(opus_slices.worst),
        "luna_worst_slice": None if luna_slices.worst is None else asdict(luna_slices.worst),
        "ships": deciding["ships"],
        "agree": deciding["ships"] == corrected.ships,
        "estimated_at": now(),
    }


def render(report: Mapping[str, Any]) -> str:
    """The report's Markdown: the spread rule with its time first, then Δ, Δ̂, the bound and the worst slice."""
    s = report["spread"]
    grows = " (grows)" if s["grows"] else " (stands)"
    lines = [
        "# M3.9: the rerank gate (§10.9)", "",
        f"Spread rule, read {s['read_at']} before any Δ̂: sd(Δ_Opus - Δ_Luna) over the first {s['queries']} reference "
        f"queries = {s['sd']:.4f} (limit {s['limit']}); m = {s['m']}{grows}.",
        "",
    ]  # fmt: skip
    u, c, d, t = report["uncorrected"], report["corrected"], report["decides"], report["threshold"]
    w = report["worst_slice"]
    worst = "none of n ≥ 15" if w is None else f"`{w['tag']}` n {w['n']} mean Δ {w['mean']:+.4f}"
    lines += [
        f"Gate queries N = {report['n']} (GS-T dev + test), reference queries m = {report['m']}; "
        f"Δ̂ read {report['estimated_at']}.",
        "",
        "| reading | labels | Δ | lower bound (Δ - 1.645 sqrt Var) | worst slice holds | ships |",
        "|---|---|---|---|---|---|",
        f"| uncorrected | Luna | {u['delta']:+.4f} | {u['lower']:+.4f} | | |",
        f"| corrected (the formula) | Luna, corrected by Opus on the slice | {c['corrected']:+.4f} | "
        f"{c['lower']:+.4f} | {c['worst_slice_holds']} | {c['ships']} |",
        f"| **deciding** (§10.8 'Luna fails') | Opus | **{d['delta']:+.4f}** | **{d['lower']:+.4f}** | "
        f"{d['worst_slice_holds']} | **{d['ships']}** |",
        "",
        f"The gate: Δ̂ ≥ {t['delta_at_least']} and its lower bound > {t['lower_above']}, and no tag slice of n ≥ "
        f"{metrics.SLICE_MIN_N} lowered by more than {t['slice_tolerance']}.",
        "",
        f"Worst slice (Opus): {worst}.",
        "",
        "| slice | n | mean Δ (Opus) |", "|---|---|---|",
        *[f"| `{x['tag']}` | {x['n']} | {x['mean']:+.4f} |" for x in report["slices"]],
        "",
        *_at_head(report),
        f"Rerank default: `rerank_enabled = {str(report['ships']).lower()}`. The two readings "
        + ("agree." if report["agree"] else "disagree; the Opus reading decides (Luna labels no gate input)."),
        "",
    ]  # fmt: skip
    return "\n".join(lines)


def _at_head(report: Mapping[str, Any]) -> list[str]:
    h, same = report.get("at_head"), report.get("same_lists_as_first_runs")
    if h is None or same is None:
        return []
    w = h["worst_slice"]
    worst = "none of n ≥ 15" if w is None else f"`{w['tag']}` n {w['n']} mean Δ {w['mean']:+.4f}"
    return [
        f"At HEAD (hybrid and hybrid_rerank re-run on the same queries; the same top 10 as the first runs on "
        f"{same['hybrid']} and {same['hybrid_rerank']} of {same['queries']}): Δ_Opus {h['delta']:+.4f}, lower "
        f"{h['lower']:+.4f}, worst slice {worst}, judged@10 {h['judged_at_10']['hybrid']:.4f} and "
        f"{h['judged_at_10']['hybrid_rerank']:.4f}; ships {h['ships']} (a confirmation; the first judged runs decide).",
        "",
    ]


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads M1.9's files outside git
    gs_t = golden.read_golden_file(args.gs_t).items
    tags = {str(i["item_id"]): list(i["tags"]) for i in gs_t}
    queries = [str(i["item_id"]) for i in gs_t if i["split"] in ("dev", "test")]
    first = json.loads(args.first_runs.read_text(encoding="utf-8"))
    rerun = json.loads(args.re_runs.read_text(encoding="utf-8"))
    found = json.loads(args.pools.read_text(encoding="utf-8"))
    pooled = {q: pools.Pool(q, judge=list(p["judge"]), copies=dict(p["copies"]),
                            denied=set(p["denied"]) | set(p.get("unreadable", [])))
              for q, p in found.items()}  # fmt: skip

    def graded(paths: Sequence[Path]) -> dict[str, dict[str, int]]:
        judged = gaterun._by_query([row for path in paths for row in gaterun.read_labels(path)])
        return {q: pools.grades_with_copies(pooled[q], g) if q in pooled else dict(g) for q, g in judged.items()}

    reference = sorted(json.loads(args.slice.read_text(encoding="utf-8"))["slice"])
    grown = sorted({*reference, *json.loads(args.unions.read_text(encoding="utf-8"))["union"]})
    if not set(grown) <= set(queries):
        raise SystemExit("the reference slice is not inside GS-T's dev and test")
    same = same_lists(first, rerun, queries)
    opus, denied = graded(args.opus), {q: set(p.denied) for q, p in pooled.items()}
    report = gate(
        first, opus=opus, luna=graded(args.luna), denied=denied, queries=queries, reference=reference, grown=grown,
        tags=tags, now=lambda: clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
    )  # fmt: skip
    report["same_lists_as_first_runs"] = {"queries": len(queries), **same}
    report["at_head"] = opus_reading(rerun, opus, denied, queries, tags)
    inputs = (args.first_runs, args.re_runs, args.pools, args.slice, args.unions, args.gs_t, *args.opus, *args.luna)
    report["inputs_sha256"] = {p.name: searchruns.file_sha256(p) for p in inputs}
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    args.out.with_suffix(".md").write_text(render(report), encoding="utf-8")
    print(f"rerank gate: spread sd {report['spread']['sd']:.4f} m {report['spread']['m']}; "
          f"Δ_Luna {report['uncorrected']['delta']:+.4f}, Δ̂ {report['corrected']['corrected']:+.4f} "
          f"(lower {report['corrected']['lower']:+.4f}), Δ_Opus {report['decides']['delta']:+.4f} "
          f"(lower {report['decides']['lower']:+.4f}); ships {report['ships']}; same lists {same}")  # fmt: skip
    return 0


RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {"rerank": _run}


def add_commands(steps: Any) -> None:
    """The rerank gate's step: files in, the report out; no vendor call."""
    step = steps.add_parser("rerank", help="the rerank gate from M1.9's first judged runs (no vendor)")
    step.add_argument("--first-runs", type=Path, required=True, help="the first judged runs (outside git)")
    step.add_argument("--re-runs", type=Path, required=True, help="hybrid and hybrid_rerank re-run at HEAD")
    step.add_argument("--pools", type=Path, required=True, help="the pools (copies, denied, unreadable)")
    step.add_argument("--opus", type=Path, nargs="+", required=True, help="Opus's labels")
    step.add_argument("--luna", type=Path, nargs="+", required=True, help="Luna's pool grades")
    step.add_argument("--slice", type=Path, default=REPO / "eval" / "reports" / "m1.9-reference-slice.json")
    step.add_argument(
        "--unions",
        type=Path,
        default=REPO / "eval" / "reports" / "m1.9-gate-unions.json",
        help="the other 56 frozen gate queries Opus labelled (the slice the spread rule grows to)",
    )
    step.add_argument("--gs-t", type=Path, default=REPO / "eval" / "golden" / "gs-t.jsonl")
    step.add_argument("--out", type=Path, default=REPO / "eval" / "reports" / "m3.9-rerank-gate.json")
