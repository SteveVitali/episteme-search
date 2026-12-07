"""Judge calibration against the Opus reference (spec Part 10 §10.8 "Luna counts only when all hold", "Luna fails",
"Change of judge"; REQ-D3-10, REQ-F3-10, REQ-F3-11, served here and stamped by M1.9; M1.8b).

The figures are inter-model agreement, not accuracy (the report says so with the banner of ``es_eval.golden``):

- binary κ (grade ≥ 2) ≥ 0.60, with the lower bound of a 90% query-cluster bootstrap ≥ 0.45 (queries resampled with
  replacement, seeded);
- quadratic-weighted κ over grades 0 to 3 ≥ 0.65, and the mean grade bias (judge - reference) within ±0.25;
- the Opus retest κ ≥ 0.70 (the reference against its own retest a day later), and Luna's binary κ at most 0.10 below
  it;
- Luna's repeat agreement (the same pairs judged twice) ≥ 0.90;
- the interval is reported with the cluster design effect, 1 + (m-bar - 1) x ICC at the assumed ICC 0.10 (m-bar =
  pairs a query: 18 gives 2.7), and κ per tag.

:func:`record` appends the outcome to M1.8a's calibration book under the judge's fingerprint, so a run is refused
unless it passed (``es_eval.fingerprint.require_calibrated``). :func:`label_plan` is the switch: a failed Luna labels
no gate input and Opus labels the gate-deciding unions in sessions (144 packets for the 96 queries, 180 with the
reserve); an unstable Opus (retest κ < 0.70) voids the gate and the operator is asked.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from es.clock import Clock
from es_eval.fingerprint import CalibrationBook, CalibrationRecord, JudgeKey

__all__ = [
    "ICC",
    "REFERENCE_QUERIES",
    "RETEST_PAIRS",
    "THRESHOLDS",
    "UNION_PACKETS",
    "Calibration",
    "LabelPlan",
    "Pair",
    "agreement",
    "binary_kappa",
    "calibrate",
    "cluster_lower_bound",
    "cohen_kappa",
    "design_effect",
    "label_plan",
    "quadratic_kappa",
    "record",
    "reference_queries",
    "retest_pairs",
]

GRADES = (0, 1, 2, 3)
RELEVANT = 2
ICC = 0.10  # assumed intra-class correlation (§10.8 "Interval")
BOOTSTRAP_RESAMPLES = 10_000
THRESHOLDS: Mapping[str, float] = {
    "binary_kappa": 0.60,
    "binary_kappa_lower": 0.45,
    "quadratic_kappa": 0.65,
    "bias": 0.25,
    "retest_kappa": 0.70,
    "retest_gap": 0.10,
    "repeat_agreement": 0.90,
}
UNION_PACKETS: Mapping[int, int] = {96: 144, 120: 180}  # gate queries → Opus session packets when Luna fails


@dataclass(frozen=True)
class Pair:
    """One (query, document) judged twice: ``a`` by the judge under test (or the first sitting), ``b`` by the
    reference (or the second sitting)."""

    query_id: str
    url_key: str
    a: int
    b: int


def cohen_kappa(a: Sequence[int], b: Sequence[int], categories: Sequence[int]) -> float:
    """Unweighted Cohen's κ; 1.0 when both raters use one and the same category throughout."""
    return _kappa(a, b, categories, lambda i, j: float(i != j))


def quadratic_kappa(a: Sequence[int], b: Sequence[int], categories: Sequence[int] = GRADES) -> float:
    """Quadratic-weighted κ over ordered categories (weights (i - j)² / (k - 1)²)."""
    k = len(categories) - 1
    return _kappa(a, b, categories, lambda i, j: (i - j) ** 2 / k**2)


def _kappa(a: Sequence[int], b: Sequence[int], categories: Sequence[int], weight: Callable[[int, int], float]) -> float:
    if len(a) != len(b) or not a:
        raise ValueError("κ needs the same non-empty list of judgments on both sides")
    index = {c: n for n, c in enumerate(categories)}
    observed = np.zeros((len(categories), len(categories)))
    for x, y in zip(a, b, strict=True):
        observed[index[x], index[y]] += 1
    observed /= len(a)
    expected = np.outer(observed.sum(axis=1), observed.sum(axis=0))
    weights = np.array([[weight(i, j) for j in range(len(categories))] for i in range(len(categories))])
    disagreement = float((weights * expected).sum())
    if disagreement == 0:
        return 1.0 if float((weights * observed).sum()) == 0 else 0.0
    return 1.0 - float((weights * observed).sum()) / disagreement


def binary_kappa(pairs: Sequence[Pair]) -> float:
    """κ on relevant (grade ≥ 2) against not."""
    return cohen_kappa([int(p.a >= RELEVANT) for p in pairs], [int(p.b >= RELEVANT) for p in pairs], (0, 1))


def agreement(pairs: Sequence[Pair]) -> float:
    """The share of pairs given the same grade twice (Luna's repeat agreement)."""
    return sum(p.a == p.b for p in pairs) / len(pairs)


def design_effect(pairs: Sequence[Pair], icc: float = ICC) -> float:
    """1 + (m-bar - 1) x ICC, m-bar the mean number of pairs a query."""
    queries = {p.query_id for p in pairs}
    return 1 + (len(pairs) / len(queries) - 1) * icc


def _by_query(pairs: Sequence[Pair]) -> list[list[Pair]]:
    grouped: dict[str, list[Pair]] = defaultdict(list)
    for pair in pairs:
        grouped[pair.query_id].append(pair)
    return [grouped[q] for q in sorted(grouped)]


def cluster_lower_bound(
    pairs: Sequence[Pair],
    statistic: Callable[[Sequence[Pair]], float],
    *,
    seed: int,
    level: float = 0.90,
    resamples: int = BOOTSTRAP_RESAMPLES,
) -> tuple[float, float]:
    """The lower bound of the ``level`` query-cluster bootstrap interval of ``statistic`` (queries resampled with
    replacement, all of a query's pairs together), and the bootstrap standard error."""
    clusters = _by_query(pairs)
    rng = np.random.default_rng(seed)
    values = np.array([
        statistic([p for i in rng.integers(0, len(clusters), size=len(clusters)) for p in clusters[i]])
        for _ in range(resamples)
    ])  # fmt: skip
    return float(np.quantile(values, (1 - level) / 2)), float(values.std(ddof=1))


@dataclass(frozen=True)
class Calibration:
    figures: Mapping[str, Any]
    checks: Mapping[str, bool]
    per_tag: Mapping[str, Mapping[str, float]] = field(default_factory=dict)

    @property
    def passes(self) -> bool:
        """Luna's labels count only when every check holds."""
        return all(self.checks.values())

    @property
    def opus_stable(self) -> bool:
        return self.checks["retest_kappa"]


def calibrate(
    judge: Sequence[Pair],
    retest: Sequence[Pair],
    repeat: Sequence[Pair],
    *,
    seed: int,
    tags: Mapping[str, Sequence[str]] | None = None,
    resamples: int = BOOTSTRAP_RESAMPLES,
) -> Calibration:
    """§10.8's figures. ``judge``: Luna (a) against the Opus reference (b); ``retest``: the reference's first sitting
    (a) against its retest (b); ``repeat``: Luna's first judgment (a) against its repeat (b). ``tags`` maps a query to
    its tags for the per-tag κ."""
    kappa = binary_kappa(judge)
    lower, se = cluster_lower_bound(judge, binary_kappa, seed=seed, resamples=resamples)
    qwk = quadratic_kappa([p.a for p in judge], [p.b for p in judge])
    bias = sum(p.a - p.b for p in judge) / len(judge)
    retest_kappa = binary_kappa(retest)
    repeat_agreement = agreement(repeat)
    figures = {
        "pairs": len(judge), "queries": len({p.query_id for p in judge}), "binary_kappa": kappa,
        "binary_kappa_lower_90": lower, "binary_kappa_se": se, "quadratic_kappa": qwk, "bias": bias,
        "retest_pairs": len(retest), "retest_kappa": retest_kappa, "repeat_pairs": len(repeat),
        "repeat_agreement": repeat_agreement, "design_effect": design_effect(judge), "icc_assumed": ICC,
        "seed": seed, "resamples": resamples,
    }  # fmt: skip
    t = THRESHOLDS
    checks = {
        "binary_kappa": kappa >= t["binary_kappa"],
        "binary_kappa_lower": lower >= t["binary_kappa_lower"],
        "quadratic_kappa": qwk >= t["quadratic_kappa"],
        "bias": abs(bias) <= t["bias"],
        "retest_kappa": retest_kappa >= t["retest_kappa"],
        "retest_gap": kappa >= retest_kappa - t["retest_gap"],
        "repeat_agreement": repeat_agreement >= t["repeat_agreement"],
    }
    per_tag: dict[str, dict[str, float]] = {}
    for tag in sorted({tag for values in (tags or {}).values() for tag in values}):
        tagged = [p for p in judge if tag in (tags or {}).get(p.query_id, ())]
        if tagged:
            per_tag[tag] = {"pairs": float(len(tagged)), "binary_kappa": binary_kappa(tagged)}
    return Calibration(figures, checks, per_tag)


def record(
    book: CalibrationBook, clock: Clock, key: JudgeKey, calibration: Calibration, *, model_returned: str, run_id: str
) -> CalibrationRecord:
    """Append the outcome to the calibration book under the judge's fingerprint (``pass`` or ``fail``, with the
    figures and checks that decided it). The run that measured it is ``run_id``."""
    figures = {**calibration.figures, "checks": dict(calibration.checks)}
    verdict = "pass" if calibration.passes else "fail"
    return book.append(clock, key, model_returned=model_returned, verdict=verdict, run_id=run_id, figures=figures)


@dataclass(frozen=True)
class LabelPlan:
    gate_labeler: str  # "judge" (Luna labels the gate unions), "reference" (Opus sessions) or "none" (void)
    opus_packets: int  # Opus session packets for the gate unions (0 when Luna's labels count)
    luna_labels_gate: bool
    luna_keeps_tuning: bool
    void: bool  # the gate is void: the operator is asked
    reason: str


REFERENCE_QUERIES = 40  # §10.8 "Reference slice": 40 GS-T queries of the 96 non-reserve ones
RETEST_PAIRS = 80  # §10.8 "Retest": 80 of the reference pairs


def reference_queries(items: Sequence[Mapping[str, Any]], *, seed: int, n: int = REFERENCE_QUERIES) -> list[str]:
    """The reference slice's queries: a seeded sample of GS-T's non-reserve items, stratified by query style (each
    style's share of the sample as of the non-reserve items, by largest remainder)."""
    by_style: dict[str, list[str]] = {}
    for item in items:
        if item["split"] != "reserve":
            style = next((t for t in item["tags"] if t.startswith("style:")), "style:none")
            by_style.setdefault(style, []).append(str(item["item_id"]))
    total = sum(len(ids) for ids in by_style.values())
    if total < n:
        raise ValueError(f"{total} non-reserve items; the reference slice samples {n}")
    exact = {style: n * len(ids) / total for style, ids in by_style.items()}
    quotas = {style: int(v) for style, v in exact.items()}
    for style in sorted(exact, key=lambda k: (quotas[k] - exact[k], k))[: n - sum(quotas.values())]:
        quotas[style] += 1
    rng = random.Random(f"{seed}:reference")  # noqa: S311 -- a seeded sample, not a secret
    return sorted(q for style in sorted(by_style) for q in rng.sample(sorted(by_style[style]), quotas[style]))


def retest_pairs(pairs: Sequence[tuple[str, str]], *, seed: int, n: int = RETEST_PAIRS) -> list[tuple[str, str]]:
    """The retest: a seeded sample of ``n`` of the reference slice's (query id, url_key) pairs, labelled again in a
    fresh session at least a day later (``es_eval.reference.check_retest``)."""
    if len(pairs) < n:
        raise ValueError(f"{len(pairs)} reference pairs; the retest takes {n}")
    return sorted(random.Random(f"{seed}:retest").sample(sorted(pairs), n))  # noqa: S311


def label_plan(calibration: Calibration, gate_queries: int) -> LabelPlan:
    """Who labels the gate-deciding unions (§10.8 "Luna fails"; REQ-F3-11)."""
    if not calibration.opus_stable:
        return LabelPlan("none", 0, False, True, True, "Opus retest κ below 0.70: the gate is void; ask the operator")
    if calibration.passes:
        return LabelPlan("judge", 0, True, True, False, "Luna passed calibration: its labels count")
    if gate_queries not in UNION_PACKETS:
        raise ValueError(f"the gate unions are {sorted(UNION_PACKETS)} queries, not {gate_queries}")
    failed = ", ".join(name for name, ok in calibration.checks.items() if not ok)
    why = f"Luna failed calibration ({failed}): Opus labels the gate unions; Luna keeps the tuning pools"
    return LabelPlan("reference", UNION_PACKETS[gate_queries], False, True, False, why)
