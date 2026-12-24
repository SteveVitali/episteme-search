"""The search replay of a Postgres-major rehearsal (spec Part 10 §10.14 "Re-run triggers", the Postgres-major row; RB-9;
REQ-D3-29; M4c.9, ADR-081).

RB-9 step 2 rehearses the upgrade on a drill VM: ``make eval-replay-measure`` (``es-eval replay run``) against the
cluster before ``pg_upgrade``, and again on the upgraded copy. Each run is the CI slice replayed with FakeVoyage in
strict replay and egress blocked (§10.12), so neither makes a paid call: a vector or rerank score that is not recorded
fails the run ``unrecorded-call`` instead of calling Voyage. ``compare`` reads the two run reports and passes when

- the ranked ids (each query's whole served list, as ``ranked_ids`` digests) are identical on at least 99% of queries,
- the mean nDCG@10 over GS-T is within 0.005 of the run before the upgrade, and
- neither run reports an unrecorded call.

``es-eval replay compare-major --before <report> --after <report>`` writes
``eval/reports/pg-major-replay-<date>.json``, which RB-9's record cites; exit 0 on a pass.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from es.clock import Clock

__all__ = ["IDENTICAL_SHARE", "NDCG_WITHIN", "REPORT_DIR", "add_step", "compare", "report_path", "run_compare"]

IDENTICAL_SHARE = 0.99  # §10.14: identical ranked ids on at least 99% of queries
NDCG_WITHIN = 0.005  # §10.14: nDCG@10 within 0.005
TOLERANCE = 1e-9  # the reports round per-query figures to 6 places
REPORT_DIR = Path(__file__).resolve().parents[1] / "reports"
SCHEMA = "es-pg-major-replay/1"


def _metrics(report: Mapping[str, Any], which: str) -> Mapping[str, Any]:
    metrics = report.get("metrics")
    if not isinstance(metrics, Mapping) or not {"gs_t", "gs_k", "ranked_ids"} <= set(metrics):
        raise ValueError(f"{which}: not an eval-replay run report (no metrics with gs_t, gs_k and ranked_ids)")
    return metrics


def compare(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """§10.14's Postgres-major check over two ``es-eval replay run`` reports."""
    b, a = _metrics(before, "before"), _metrics(after, "after")
    failures: list[str] = []
    queries = sorted(b["ranked_ids"])
    if set(queries) != set(a["ranked_ids"]):
        failures.append("the two runs replayed different queries: the slice changed between them")
    shared = [q for q in queries if q in a["ranked_ids"]]
    changed = sorted(q for q in shared if a["ranked_ids"][q] != b["ranked_ids"][q])
    share = (len(shared) - len(changed)) / len(shared) if shared else 0.0
    if share < IDENTICAL_SHARE - TOLERANCE:
        failures.append(f"identical ranked ids on {share:.2%} of queries, below {IDENTICAL_SHARE:.0%}")
    was, now = float(b["gs_t"]["mean"]), float(a["gs_t"]["mean"])
    if abs(now - was) > NDCG_WITHIN + TOLERANCE:
        failures.append(f"mean nDCG@10 moved {now - was:+.4f} ({was:.4f} -> {now:.4f}), past {NDCG_WITHIN}")
    unrecorded = [f for r in (before, after) for f in r.get("failures", []) if "unrecorded" in str(f)]
    if unrecorded:
        failures.append(f"a run reported an unrecorded call, so it was not a replay: {unrecorded[0]}")
    return {
        "schema": SCHEMA,
        "passed": not failures,
        "failures": failures,
        "queries": len(shared),
        "identical_ranked_ids": len(shared) - len(changed),
        "identical_share": round(share, 6),
        "changed_queries": changed,
        "ndcg_at_10": {"before": was, "after": now, "delta": round(now - was, 6)},
        "mrr_at_10_gs_k": {"before": float(b["gs_k"]["mean"]), "after": float(a["gs_k"]["mean"])},
        "paid_calls": 0,  # both runs are strict replays with egress blocked (§10.12); an unrecorded call fails above
        "thresholds": {"identical_share": IDENTICAL_SHARE, "ndcg_within": NDCG_WITHIN},
        "spec": "Part 10 §10.14 (Postgres major, RB-9); REQ-D3-29",
    }


def report_path(clock: Clock) -> Path:
    return REPORT_DIR / f"pg-major-replay-{clock.now():%Y-%m-%d}.json"


def add_step(steps: Any) -> None:
    major = steps.add_parser("compare-major", help="RB-9: a Postgres-major rehearsal's two replay runs against §10.14 "
                             "(≥ 99%% identical ranked ids, nDCG@10 within 0.005)")  # fmt: skip
    major.add_argument("--before", type=Path, required=True, help="the run report before pg_upgrade")
    major.add_argument("--after", type=Path, required=True, help="the run report on the upgraded copy")
    major.add_argument("--out", type=Path, default=None, help="default eval/reports/pg-major-replay-<date>.json")


def run_compare(args: argparse.Namespace, clock: Clock) -> int:
    before = json.loads(Path(args.before).read_text(encoding="utf-8"))
    after = json.loads(Path(args.after).read_text(encoding="utf-8"))
    result = compare(before, after) | {"before": Path(args.before).name, "after": Path(args.after).name,
                                       "compared_at": f"{clock.now():%Y-%m-%dT%H:%M:%SZ}"}  # fmt: skip
    out = Path(args.out) if args.out else report_path(clock)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    verdict = "pass" if result["passed"] else "FAIL: " + "; ".join(result["failures"])
    print(f"pg-major replay: {result['identical_share']:.2%} identical, nDCG@10 delta "
          f"{result['ndcg_at_10']['delta']:+.4f}: {verdict} -> {out}")  # fmt: skip
    return 0 if result["passed"] else 1
