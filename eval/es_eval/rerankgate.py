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
the deciding labels. The report holds ids and figures, no text.

**Row 9 again at R6** (``rerank-r6``; GATE-G3 row 1; ADR-038, ADR-094): the same readings over GS-T's dev, test and
reserve queries (N = 265, ADR-038's reading of "N = 120 at R6"), with m as M3.9 read it (96): the spread rule is read
once, before Δ̂, and is not read again (REQ-F3-12). The reserve's runs come from ``variants --r6``.

**What the gate takes** (:func:`require_counts`): a run file only with the report that made it, whose counts show
every query of ``hybrid`` served fused and every query of ``hybrid_rerank`` reranked. A report with fewer, or none, is
refused (OPEN FINDINGS 2027-01-01T10:03:49Z: a degraded search must not be scored as its variant)."""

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

__all__ = [
    "RUNS", "RUN_STEPS", "CountsRefusedError", "add_commands", "condensed_to", "gate", "gate_r6", "opus_reading",
    "render", "require_counts", "same_lists",
]  # fmt: skip

RUNS: Final = ("hybrid", "hybrid_rerank")
Grades = Mapping[str, Mapping[str, int]]


class CountsRefusedError(ValueError):
    """A run file the gate will not take: its report carries no counts, or fewer whole searches than queries."""


def require_counts(reports: Mapping[str, Mapping[str, Any]], n: int) -> None:
    """Refuse the runs unless each report (by file name) counts, for ``hybrid`` and ``hybrid_rerank``, every one of its
    queries served in the run's mode and, for the rerank run, reranked; and the reports cover at least ``n`` queries.
    ``es-eval runs`` reports name them ``runs``, ``es-eval variants`` reports ``variants``."""
    if not reports:
        raise CountsRefusedError("the gate takes no run without the report that counts its searches")
    for name, report in reports.items():
        counts, queries = report.get("variants") or report.get("runs"), report.get("queries")
        if not isinstance(counts, Mapping) or not isinstance(queries, int) or any(r not in counts for r in RUNS):
            raise CountsRefusedError(f"{name}: no served and reranked counts for {', '.join(RUNS)}")
        for run in RUNS:
            entry = counts[run]
            mode, rerank = entry.get("mode"), entry.get("rerank_enabled", entry.get("rerank"))
            served, reranked = entry.get("served"), entry.get("reranked")
            if not isinstance(served, Mapping) or not isinstance(reranked, int) or mode is None:
                raise CountsRefusedError(f"{name}: {run} carries no served and reranked counts")
            if served.get(mode, 0) < queries or (rerank and reranked < queries):
                raise CountsRefusedError(f"{name}: {run} served {dict(served)} and reranked {reranked} of {queries} "
                                         "queries: a degraded search would be scored as the run's")  # fmt: skip
    covered = sum(int(r["queries"]) for r in reports.values())
    if covered < n:
        raise CountsRefusedError(f"the reports count {covered} queries, fewer than the gate's {n}")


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
    return _estimate(first, opus=opus, luna=luna, denied=denied, queries=queries, ref=ref, tags=tags, spread=spread,
                     now=now)  # fmt: skip


def gate_r6(
    first: Mapping[str, Mapping[str, Sequence[str]]], *, opus: Grades, luna: Grades,
    denied: Mapping[str, Collection[str]], queries: Sequence[str], ref: Sequence[str],
    tags: Mapping[str, Sequence[str]],
    recorded: Mapping[str, Any], now: Callable[[], str],
) -> dict[str, Any]:  # fmt: skip
    """Row 9 again at R6: the gate over ``queries`` (GS-T dev, test and reserve: N = 265) on ``ref``, the reference
    slice M3.9's spread rule chose, ``recorded`` being that reading (M3.9's report's ``spread``). The rule is read once,
    before Δ̂ (§10.9; REQ-F3-12): nothing here reads it again, so m stays what it was and the reserve grows nothing."""
    if int(recorded["m"]) != len(ref):
        raise ValueError(f"M3.9 read m = {recorded['m']}; the slice given holds {len(ref)} queries")
    if not set(ref) <= set(queries):
        raise ValueError("the reference slice is not inside the gate's queries")
    missing = [q for q in queries for run in RUNS if q not in first[run]]
    if missing:
        raise ValueError(f"{len(missing)} gate quer(ies) without both runs: {sorted(set(missing))[:5]}")
    spread = dict(recorded) | {"read_again": False, "why": "read once at M3.9, before any Δ̂ (§10.9; REQ-F3-12)"}
    return _estimate(first, opus=opus, luna=luna, denied=denied, queries=queries, ref=list(ref), tags=tags,
                     spread=spread, now=now)  # fmt: skip


def _estimate(
    first: Mapping[str, Mapping[str, Sequence[str]]], *, opus: Grades, luna: Grades,
    denied: Mapping[str, Collection[str]], queries: Sequence[str], ref: Sequence[str],
    tags: Mapping[str, Sequence[str]],
    spread: Mapping[str, Any], now: Callable[[], str],
) -> dict[str, Any]:  # fmt: skip
    """Δ̂, its bound and the worst slice over ``queries``, corrected on the reference slice ``ref``."""
    hybrid, reranked = first["hybrid"], first["hybrid_rerank"]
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
        "spread": dict(spread),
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


def render(report: Mapping[str, Any], title: str = "M3.9: the rerank gate (§10.9)") -> str:
    """The report's Markdown: the spread rule with its time first, then Δ, Δ̂, the bound and the worst slice."""
    s = report["spread"]
    grows = " (grows)" if s["grows"] else " (stands)"
    again = "" if s.get("read_again", True) else " It is not read again: m stays as read, whatever the reserve shows."
    lines = [
        f"# {title}", "",
        f"Spread rule, read {s['read_at']} before any Δ̂: sd(Δ_Opus - Δ_Luna) over the first {s['queries']} reference "
        f"queries = {s['sd']:.4f} (limit {s['limit']}); m = {s['m']}{grows}.{again}",
        "",
    ]  # fmt: skip
    u, c, d, t = report["uncorrected"], report["corrected"], report["decides"], report["threshold"]
    w = report["worst_slice"]
    worst = "none of n ≥ 15" if w is None else f"`{w['tag']}` n {w['n']} mean Δ {w['mean']:+.4f}"
    lines += [
        f"Gate queries N = {report['n']} (GS-T {report.get('splits', 'dev + test')}), reference queries m = "
        f"{report['m']}; "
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


def _counted(paths: Sequence[Path], n: int) -> None:
    """The counts' reports of a run file, held to :func:`require_counts`; a refusal stops the step."""
    try:
        require_counts({p.name: json.loads(p.read_text(encoding="utf-8")) for p in paths}, n)
    except CountsRefusedError as exc:
        raise SystemExit(f"rerank gate: {exc}") from exc


def _graded_by(pools_file: Path) -> tuple[Callable[[Sequence[Path]], dict[str, dict[str, int]]], dict[str, set[str]]]:
    found = json.loads(pools_file.read_text(encoding="utf-8"))
    pooled = {q: pools.Pool(q, judge=list(p["judge"]), copies=dict(p["copies"]),
                            denied=set(p["denied"]) | set(p.get("unreadable", [])))
              for q, p in found.items()}  # fmt: skip

    def graded(paths: Sequence[Path]) -> dict[str, dict[str, int]]:
        judged = gaterun._by_query([row for path in paths for row in gaterun.read_labels(path)])
        return {q: pools.grades_with_copies(pooled[q], g) if q in pooled else dict(g) for q, g in judged.items()}

    return graded, {q: set(p.denied) for q, p in pooled.items()}


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads M1.9's files outside git
    gs_t = golden.read_golden_file(args.gs_t).items
    tags = {str(i["item_id"]): list(i["tags"]) for i in gs_t}
    queries = [str(i["item_id"]) for i in gs_t if i["split"] in ("dev", "test")]
    _counted(args.first_counts, len(queries))
    _counted(args.re_counts, len(queries))
    first = json.loads(args.first_runs.read_text(encoding="utf-8"))
    rerun = json.loads(args.re_runs.read_text(encoding="utf-8"))
    graded, denied = _graded_by(args.pools)
    reference = sorted(json.loads(args.slice.read_text(encoding="utf-8"))["slice"])
    grown = sorted({*reference, *json.loads(args.unions.read_text(encoding="utf-8"))["union"]})
    if not set(grown) <= set(queries):
        raise SystemExit("the reference slice is not inside GS-T's dev and test")
    same = same_lists(first, rerun, queries)
    opus = graded(args.opus)
    report = gate(
        first, opus=opus, luna=graded(args.luna), denied=denied, queries=queries, reference=reference, grown=grown,
        tags=tags, now=lambda: clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
    )  # fmt: skip
    report["same_lists_as_first_runs"] = {"queries": len(queries), **same}
    report["at_head"] = opus_reading(rerun, opus, denied, queries, tags)
    inputs = (
        args.first_runs,
        args.re_runs,
        args.pools,
        args.slice,
        args.unions,
        args.gs_t,
        *args.opus,
        *args.luna,
        *args.first_counts,
        *args.re_counts,
    )
    report["inputs_sha256"] = {p.name: searchruns.file_sha256(p) for p in inputs}
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    args.out.with_suffix(".md").write_text(render(report), encoding="utf-8")
    print(f"rerank gate: spread sd {report['spread']['sd']:.4f} m {report['spread']['m']}; "
          f"Δ_Luna {report['uncorrected']['delta']:+.4f}, Δ̂ {report['corrected']['corrected']:+.4f} "
          f"(lower {report['corrected']['lower']:+.4f}), Δ_Opus {report['decides']['delta']:+.4f} "
          f"(lower {report['decides']['lower']:+.4f}); ships {report['ships']}; same lists {same}")  # fmt: skip
    return 0


def _run_r6(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads files outside git
    """Row 9 again with the reserve: M3.9's first judged runs and the reserve's runs of ``variants --r6``, every GS-T
    query (N = 265), on M3.9's reference slice (m = 96, as its spread rule read it)."""
    gs_t = golden.read_golden_file(args.gs_t).items
    tags = {str(i["item_id"]): list(i["tags"]) for i in gs_t}
    queries = [str(i["item_id"]) for i in gs_t if i["split"] in ("dev", "test", "reserve")]
    reserve = [str(i["item_id"]) for i in gs_t if i["split"] == "reserve"]
    _counted(args.first_counts, len(queries) - len(reserve))
    _counted(args.reserve_counts, len(reserve))
    first = json.loads(args.first_runs.read_text(encoding="utf-8"))
    added = json.loads(args.reserve_runs.read_text(encoding="utf-8"))
    if any(q not in reserve for run in RUNS for q in added[run]):
        raise SystemExit("rerank-r6: the reserve's runs hold a query outside the reserve")
    runs = {run: {**first[run], **added[run]} for run in RUNS}
    graded, denied = _graded_by(args.pools)
    recorded = json.loads(args.recorded.read_text(encoding="utf-8"))
    ref = sorted({*json.loads(args.slice.read_text(encoding="utf-8"))["slice"],
                  *json.loads(args.unions.read_text(encoding="utf-8"))["union"]})  # fmt: skip
    report = gate_r6(
        runs,
        opus=graded(args.opus),
        luna=graded(args.luna),
        denied=denied,
        queries=queries,
        ref=ref,
        tags=tags,
        recorded=recorded["spread"],
        now=lambda: clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    report["splits"] = "dev + test + reserve"
    report["rerank_default"] = "unchanged (off, as shipped): turning it on is the operator's at GATE-G3, not R6's"
    inputs = (args.first_runs, args.reserve_runs, args.pools, args.slice, args.unions, args.gs_t, args.recorded,
              *args.opus, *args.luna, *args.first_counts, *args.reserve_counts)  # fmt: skip
    report["inputs_sha256"] = {p.name: searchruns.file_sha256(p) for p in inputs}
    args.out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    args.out.with_suffix(".md").write_text(render(report, "R6: row 9 again, the reserve included (§10.9)"),
                                           encoding="utf-8")  # fmt: skip
    print(
        f"rerank gate at R6: N {report['n']} m {report['m']}; Δ_Luna {report['uncorrected']['delta']:+.4f}, "
        f"Δ̂ {report['corrected']['corrected']:+.4f} (lower {report['corrected']['lower']:+.4f}), Δ_Opus "
        f"{report['decides']['delta']:+.4f} (lower {report['decides']['lower']:+.4f}); ships {report['ships']}"
    )
    return 0


RUN_STEPS: Final[Mapping[str, Callable[[argparse.Namespace, Clock], int]]] = {"rerank": _run, "rerank-r6": _run_r6}


def add_commands(steps: Any) -> None:
    """The rerank gate's steps: files in, the report out; no vendor call."""
    r6 = steps.add_parser("rerank-r6", help="row 9 again at R6, the reserve included (no vendor; ADR-094)")
    r6.add_argument("--first-runs", type=Path, required=True, help="M3.9's first judged runs (outside git)")
    r6.add_argument("--first-counts", type=Path, nargs="+", required=True, help="the reports that made them")
    r6.add_argument("--reserve-runs", type=Path, required=True, help="`variants --r6 --splits reserve` (outside git)")
    r6.add_argument("--reserve-counts", type=Path, nargs="+", required=True, help="that run's report")
    r6.add_argument("--pools", type=Path, required=True, help="the pools (copies, denied, unreadable)")
    r6.add_argument("--opus", type=Path, nargs="+", required=True, help="Opus's labels, the reserve's unions included")
    r6.add_argument("--luna", type=Path, nargs="+", required=True, help="Luna's pool grades")
    r6.add_argument("--recorded", type=Path, default=REPO / "eval" / "reports" / "m3.9-rerank-gate.json",
                    help="M3.9's report: the spread rule as read, once")  # fmt: skip
    r6.add_argument("--slice", type=Path, default=REPO / "eval" / "reports" / "m1.9-reference-slice.json")
    r6.add_argument("--unions", type=Path, default=REPO / "eval" / "reports" / "m1.9-gate-unions.json")
    r6.add_argument("--gs-t", type=Path, default=REPO / "eval" / "golden" / "gs-t.jsonl")
    r6.add_argument("--out", type=Path, required=True, help="eval/reports/r6-rerank-gate-<date>.json")
    step = steps.add_parser("rerank", help="the rerank gate from M1.9's first judged runs (no vendor)")
    step.add_argument("--first-runs", type=Path, required=True, help="the first judged runs (outside git)")
    step.add_argument("--first-counts", type=Path, nargs="+", required=True, help="the reports that made them")
    step.add_argument("--re-runs", type=Path, required=True, help="hybrid and hybrid_rerank re-run at HEAD")
    step.add_argument("--re-counts", type=Path, nargs="+", required=True, help="the report that made them")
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
