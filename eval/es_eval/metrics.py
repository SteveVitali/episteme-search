"""Search metrics and the gates' arithmetic (spec Part 10 §10.9; §10.7 "Power"; Part 05 §5.3 "rho ladder"; REQ-C2-09,
REQ-D3-14, REQ-D3-15; M1.8b). Pure functions over ranked lists of ``url_key`` and a query's judged grades; nothing
here reads a database or calls a vendor.

- A ranked list is **condensed** before it is scored (§10.8 "Unjudged"): every unjudged document, and every denied
  document (never judged, Part 02 §2.10), is removed and the rest keep their order. ``judged@10`` is read on the list
  as served, less the denied documents, which the condensed lists always remove.
- **nDCG@10** has gain 2^g - 1 and discount log2(rank + 1); the ideal list is built from all judged documents of the
  query, a copy counted with the grade it inherits (§10.8 "Copies"; ADR-024). **recall@100** counts grade >= 2.
  **MRR@10** and recall@100 for GS-K (:func:`known_item_recall_at_100`) use the anchor and its syndication group as
  the relevant set, on the list as served: a known-item set judges nothing else, so nothing is condensed. The
  **duplicate-slot rate** is the share of top-10 slots whose syndication group already filled an earlier slot.
- Comparisons are paired per query with a **seeded bootstrap** of 10,000 resamples; every tag slice is reported with
  its n, and the **worst-slice rule** fails a change that lowers any slice of n >= 15 by more than 0.03.
- **rho** is recall@100 of the binary top C plus rescoring over recall@100 of the exact float scan, on GS-T and GS-K;
  below 0.97, C climbs Part 05 §5.3's ladder.
- The **corrected rerank estimator** (§10.9) and the power formula of §10.7 (n = ((1.645 + 0.842) sigma ÷ δ)²).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

__all__ = [
    "BOOTSTRAP_RESAMPLES",
    "C_LADDER",
    "RHO_THRESHOLD",
    "Bootstrap",
    "Power",
    "RerankEstimate",
    "RhoStep",
    "Slice",
    "SliceReport",
    "condense",
    "corrected_rerank",
    "derive_n",
    "duplicate_slot_rate",
    "judged_at_10",
    "known_item_recall_at_100",
    "mean_defined",
    "mrr_at_10",
    "ndcg_at_10",
    "paired_bootstrap",
    "power",
    "precision_at_5",
    "recall_at_100",
    "reference_slice_size",
    "rho",
    "rho_ladder",
    "slices",
]

BOOTSTRAP_RESAMPLES = 10_000
RHO_THRESHOLD = 0.97
C_LADDER = (200, 400, 600, 800, 1_000)  # Part 05 §5.3: C = 200, then 400 to 1,000 while rho < 0.97
RELEVANT_GRADE = 2
SLICE_MIN_N = 15  # worst-slice rule: slices of n >= 15
SLICE_TOLERANCE = 0.03
GATE_DELTA = 0.03  # the rerank gate's δ
Z_ALPHA = 1.645  # one-sided 95%
Z_POWER = 0.842  # 80% power
REFERENCE_M = 40
REFERENCE_M_GROWN = 96
REFERENCE_SD_LIMIT = 0.06
SIGMA_GROWTH = 0.13  # §10.7: GS-T grows to the derived n when sigma passes 0.13

type Grades = Mapping[str, int]


def condense(ranked: Sequence[str], grades: Grades, denied: Collection[str] = ()) -> list[str]:
    """The judged documents of ``ranked`` in their order: unjudged and denied documents removed (§10.8)."""
    return [key for key in ranked if key in grades and key not in denied]


def _dcg(gains: Iterable[int]) -> float:
    return float(sum((2**grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(gains, start=1)))


def ndcg_at_10(ranked: Sequence[str], grades: Grades, denied: Collection[str] = ()) -> float:
    """nDCG@10 of the condensed list; 0.0 for a query with no judged document above grade 0."""
    ideal = _dcg(sorted((g for key, g in grades.items() if key not in denied), reverse=True)[:10])
    if ideal == 0:
        return 0.0
    return _dcg(grades[key] for key in condense(ranked, grades, denied)[:10]) / ideal


def precision_at_5(ranked: Sequence[str], grades: Grades, denied: Collection[str] = ()) -> float:
    """P@5 at ``RELEVANT_GRADE`` (§10.9's similar-documents row): the share of the condensed list's top 5 graded at
    least 2, over 5 (a list shorter than 5 counts its missing places as not relevant)."""
    return sum(grades[key] >= RELEVANT_GRADE for key in condense(ranked, grades, denied)[:5]) / 5


def recall_at_100(
    ranked: Sequence[str], grades: Grades, denied: Collection[str] = (), threshold: int = RELEVANT_GRADE
) -> float | None:
    """The share of the query's relevant documents (grade >= ``threshold``) in the condensed top 100; None when the
    query has none (it is then left out of the mean)."""
    relevant = {key for key, grade in grades.items() if grade >= threshold and key not in denied}
    if not relevant:
        return None
    return len(relevant.intersection(condense(ranked, grades, denied)[:100])) / len(relevant)


def known_item_recall_at_100(ranked: Sequence[str], targets: Collection[str]) -> float:
    """GS-K's recall@100: 1 when the anchor or a member of its group is in the served top 100, else 0."""
    return 1.0 if set(ranked[:100]) & set(targets) else 0.0


def mrr_at_10(ranked: Sequence[str], relevant: Collection[str]) -> float:
    """The reciprocal rank of the first relevant document in the top 10, else 0 (GS-K: the anchor and its group)."""
    for rank, key in enumerate(ranked[:10], start=1):
        if key in relevant:
            return 1.0 / rank
    return 0.0


def duplicate_slot_rate(ranked: Sequence[str], group_of: Mapping[str, str | None]) -> float:
    """The share of the top-10 slots whose syndication group already filled an earlier slot (a document without a
    group is its own)."""
    top = ranked[:10]
    if not top:
        return 0.0
    seen: set[str] = set()
    repeats = 0
    for key in top:
        group = group_of.get(key) or key
        repeats += group in seen
        seen.add(group)
    return repeats / len(top)


def judged_at_10(ranked: Sequence[str], grades: Grades, denied: Collection[str] = ()) -> float:
    """The share of the top 10 that is judged, on the served list less the denied documents. A run counts only at
    >= 0.95 (§10.8); an empty list is fully judged."""
    top = [key for key in ranked if key not in denied][:10]
    return 1.0 if not top else sum(key in grades for key in top) / len(top)


def mean_defined(values: Iterable[float | None]) -> float | None:
    """The mean of the defined values (None when there is none)."""
    kept = [v for v in values if v is not None]
    return sum(kept) / len(kept) if kept else None


# ---- paired comparisons -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Bootstrap:
    n: int
    mean: float  # mean of (b - a) per query
    lower: float  # one-sided 95% lower bound (the 5th percentile of the resampled means)
    upper: float  # the 95th percentile
    seed: int
    resamples: int


def paired_bootstrap(
    a: Sequence[float], b: Sequence[float], *, seed: int, resamples: int = BOOTSTRAP_RESAMPLES
) -> Bootstrap:
    """The paired, seeded bootstrap of mean(b - a) over queries (§10.9): one seed gives one answer."""
    if len(a) != len(b) or not a:
        raise ValueError("a paired comparison needs the same non-empty list of queries on both sides")
    deltas = np.asarray(b, dtype=float) - np.asarray(a, dtype=float)
    rng = np.random.default_rng(seed)
    means = deltas[rng.integers(0, len(deltas), size=(resamples, len(deltas)))].mean(axis=1)
    lower, upper = np.quantile(means, [0.05, 0.95])
    return Bootstrap(len(deltas), float(deltas.mean()), float(lower), float(upper), seed, resamples)


@dataclass(frozen=True)
class Slice:
    tag: str
    n: int
    mean: float


@dataclass(frozen=True)
class SliceReport:
    slices: tuple[Slice, ...]  # every tag slice with its n, by tag
    worst: Slice | None  # the lowest mean among slices of n >= 15
    passes: bool  # no slice of n >= 15 lowered by more than 0.03


def slices(deltas: Mapping[str, float], tags: Mapping[str, Sequence[str]], *, min_n: int = SLICE_MIN_N) -> SliceReport:
    """Every tag slice of the per-query deltas with its n, the worst slice and the worst-slice rule (§10.9)."""
    members: dict[str, list[float]] = {}
    for item_id, delta in deltas.items():
        for tag in tags.get(item_id, ()):
            members.setdefault(tag, []).append(delta)
    found = tuple(Slice(tag, len(v), sum(v) / len(v)) for tag, v in sorted(members.items()))
    ruled = [s for s in found if s.n >= min_n]
    worst = min(ruled, key=lambda s: (s.mean, s.tag)) if ruled else None
    return SliceReport(found, worst, worst is None or worst.mean >= -SLICE_TOLERANCE)


# ---- rho ------------------------------------------------------------------------------------------------------------


def rho(binary: Sequence[float | None], exact: Sequence[float | None]) -> float:
    """rho = mean recall@100 of the binary top C plus rescoring ÷ mean recall@100 of the exact float scan, over the same
    queries (GS-T and GS-K; queries without a relevant document are left out of both)."""
    if len(binary) != len(exact):
        raise ValueError("rho compares the same queries")
    pairs = [(b, e) for b, e in zip(binary, exact, strict=True) if b is not None and e is not None]
    exact_mean = sum(e for _, e in pairs) / len(pairs) if pairs else 0.0
    if exact_mean == 0:
        raise ValueError("rho is undefined: the exact scan recalls nothing")
    return sum(b for b, _ in pairs) / len(pairs) / exact_mean


@dataclass(frozen=True)
class RhoStep:
    c: int
    rho: float
    passes: bool


def rho_ladder(measure: Callable[[int], float], ladder: Sequence[int] = C_LADDER) -> list[RhoStep]:
    """Measure rho at each C of the ladder until one reaches 0.97. The last step failing means the gate cannot be
    passed and the operator decides (Q-88); any C above 200 re-runs the latency check before it ships."""
    steps: list[RhoStep] = []
    for c in ladder:
        value = measure(c)
        steps.append(RhoStep(c, value, value >= RHO_THRESHOLD))
        if value >= RHO_THRESHOLD:
            break
    return steps


# ---- the corrected rerank estimator and power --------------------------------------------------------------------


@dataclass(frozen=True)
class RerankEstimate:
    n: int
    m: int
    uncorrected: float  # mean Delta_Luna over the N gate queries
    uncorrected_lower: float
    corrected: float  # Delta-hat
    variance: float
    lower: float  # Delta-hat - 1.645 sqrt Var
    worst_slice_holds: bool
    ships: bool


def _var(values: np.ndarray) -> float:
    return float(values.var(ddof=1)) if len(values) > 1 else 0.0


def corrected_rerank(
    delta_luna: Sequence[float],
    delta_opus_ref: Sequence[float],
    delta_luna_ref: Sequence[float],
    *,
    worst_slice_holds: bool,
) -> RerankEstimate:
    """§10.9's estimator. Delta is nDCG@10 of hybrid plus rerank minus hybrid fused per query: ``delta_luna`` over the N
    gate queries on Luna's labels; ``delta_opus_ref`` and ``delta_luna_ref`` over the m reference queries, both computed
    on the same documents (the others condensed away)."""
    if len(delta_opus_ref) != len(delta_luna_ref) or not delta_luna or not delta_opus_ref:
        raise ValueError("the estimator needs N gate deltas and m paired reference deltas")
    gate = np.asarray(delta_luna, dtype=float)
    diff = np.asarray(delta_opus_ref, dtype=float) - np.asarray(delta_luna_ref, dtype=float)
    corrected = float(gate.mean() + diff.mean())
    variance = _var(gate) / len(gate) + _var(diff) / len(diff)
    lower = corrected - Z_ALPHA * math.sqrt(variance)
    uncorrected = float(gate.mean())
    uncorrected_lower = uncorrected - Z_ALPHA * math.sqrt(_var(gate) / len(gate))
    ships = corrected >= GATE_DELTA and lower > 0 and worst_slice_holds
    return RerankEstimate(len(gate), len(diff), uncorrected, uncorrected_lower, corrected, variance, lower,
                          worst_slice_holds, ships)  # fmt: skip


def reference_slice_size(first_differences: Sequence[float]) -> int:
    """m: 40, or 96 when sd(Delta_Opus - Delta_Luna) over the first 40 reference queries passes 0.06. Read before
    Delta-hat is computed; no other rule grows the slice."""
    if len(first_differences) != REFERENCE_M:
        raise ValueError(f"the growth rule reads the first {REFERENCE_M} reference queries")
    return (
        REFERENCE_M_GROWN
        if _var(np.asarray(first_differences, dtype=float)) ** 0.5 > REFERENCE_SD_LIMIT
        else REFERENCE_M
    )


def derive_n(sigma: float, delta: float = GATE_DELTA) -> int:
    """§10.7's power: n = ((1.645 + 0.842) x sigma ÷ δ)², rounded up (69 at sigma 0.10, 99 at sigma 0.12)."""
    if sigma < 0 or delta <= 0:
        raise ValueError("sigma >= 0 and δ > 0")
    return math.ceil(round(((Z_ALPHA + Z_POWER) * sigma / delta) ** 2, 9))


@dataclass(frozen=True)
class Power:
    sigma: float  # re-derived: the sd of the per-query paired Delta of the first judged runs (GS-T) or the pilot (GA)
    n: int  # the derived n at δ = 0.03
    planned: int
    grows: bool  # sigma > 0.13: the set grows to the derived n
    size: int  # the set's size after the rule


def power(deltas: Sequence[float], planned: int, *, delta: float = GATE_DELTA) -> Power:
    """sigma re-derived from per-query paired deltas, the derived n, and §10.7's growth rule (REQ-D3-03)."""
    if len(deltas) < 2:
        raise ValueError("sigma needs at least two queries")
    sigma = _var(np.asarray(deltas, dtype=float)) ** 0.5
    n = derive_n(sigma, delta)
    grows = sigma > SIGMA_GROWTH
    return Power(sigma, n, planned, grows, max(planned, n) if grows else planned)
