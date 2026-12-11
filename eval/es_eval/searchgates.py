"""The search gates' inputs and reports on S1 (spec Part 10 §10.7 "Power", §10.8 "Luna counts only when all hold",
§10.9; Part 05 §5.3.5's rho ladder; REQ-D3-03, REQ-D3-10, REQ-D3-14, REQ-D3-15, REQ-F3-10, REQ-F3-11, REQ-C2-09; M1.9
pass 4). Pure functions over ``url_key`` lists, grades and labels; nothing here reads a database or calls a vendor.

- **Calibration pairs.** Luna's grade of a reference pair is its pool grade (the slice takes only documents Luna
  graded, ``searchruns.slice_documents``); the Opus retest pairs the first sitting with the retest; Luna's repeat pairs
  its pool grade with a second judgment of the same pairs in fresh calls (:func:`calibration_pairs`).
- **sigma and n** (§10.7): sigma is the sd of the per-query paired Δ nDCG@10 (hybrid plus rerank minus hybrid fused) of
  the first judged runs over GS-T's gate queries (dev and test); ``metrics.power`` applies the growth rule.
- **rho** (§10.9, Part 05 §5.3.5): recall@100 of the dense leg (binary top C, rescored) over recall@100 of the exact
  float scan, per query over GS-T (grade ≥ 2) and GS-K (the anchor and its syndication group), pooled into one ratio of
  means (``metrics.rho``).
- **Variants** (§10.9 "Fusion variants", "Recency grid", "Relaxation and head length"): each variant's per-query
  nDCG@10 against the shipped configuration's, paired, on dev, confirmed on test (:func:`compare`).

The figures are inter-model agreement and model labels, not human judgment: every report carries the banner.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from es_eval import metrics
from es_eval.calibration import Pair

__all__ = [
    "Comparison",
    "Verdict",
    "bm25_unions",
    "calibration_pairs",
    "collapse_by_group",
    "compare",
    "fusion_verdict",
    "gate_unions",
    "gs_k_relevant",
    "per_query",
    "recency_verdict",
    "rho_values",
    "sigma_deltas",
    "tuning_verdict",
]

type Grades = Mapping[str, Mapping[str, int]]  # query id -> url_key -> grade


def calibration_pairs(
    reference: Iterable[tuple[str, str, int]], other: Grades
) -> tuple[list[Pair], list[tuple[str, str]]]:
    """Pairs of ``other``'s grade (a) and the reference's (b) on each reference (query, url_key, grade); the reference
    pairs ``other`` did not grade are returned apart (they are reported, never silently dropped)."""
    pairs: list[Pair] = []
    missing: list[tuple[str, str]] = []
    for query_id, url_key, grade in reference:
        theirs = other.get(query_id, {}).get(url_key)
        if theirs is None:
            missing.append((query_id, url_key))
        else:
            pairs.append(Pair(query_id, url_key, int(theirs), int(grade)))
    return pairs, missing


def per_query(
    ranked: Mapping[str, Sequence[str]], grades: Grades, denied: Mapping[str, Collection[str]] | None = None
) -> dict[str, float]:
    """nDCG@10 of each query's condensed list (unjudged and denied documents removed, §10.8 "Unjudged")."""
    return {q: metrics.ndcg_at_10(keys, grades.get(q, {}), (denied or {}).get(q, ()))
            for q, keys in sorted(ranked.items())}  # fmt: skip


def sigma_deltas(
    hybrid: Mapping[str, Sequence[str]],
    reranked: Mapping[str, Sequence[str]],
    grades: Grades,
    queries: Collection[str],
    denied: Mapping[str, Collection[str]] | None = None,
) -> dict[str, float]:
    """Δ = nDCG@10(hybrid plus rerank) - nDCG@10(hybrid fused) per gate query (§10.7 "Power": sigma from the first
    judged
    runs; §10.9: Δ is the rerank gate's)."""
    fused = per_query({q: hybrid[q] for q in queries}, grades, denied)
    plus = per_query({q: reranked[q] for q in queries}, grades, denied)
    return {q: plus[q] - fused[q] for q in sorted(queries)}


def gs_k_relevant(items: Iterable[Mapping[str, Any]]) -> dict[str, set[str]]:
    """GS-K's relevant documents: the anchor and its syndication group (the construction label, Q-105)."""
    return {str(item["item_id"]): set(item["labels"]["group"]) | set(item["anchors"]) for item in items}


def rho_values(
    binary: Mapping[str, Sequence[str]],
    exact: Mapping[str, Sequence[str]],
    grades: Grades,
    denied: Mapping[str, Collection[str]],
    targets: Mapping[str, Collection[str]],
) -> tuple[list[float | None], list[float | None]]:
    """Per-query recall@100 of the binary leg and of the exact scan, over the same queries in query order: a GS-T query
    by its grades (grade >= 2, condensed; ``metrics.recall_at_100``), a GS-K query by its known items
    (``metrics.known_item_recall_at_100``). A GS-T query with no relevant document is None on both sides."""
    queries = sorted(set(binary) & set(exact))
    b: list[float | None] = []
    e: list[float | None] = []
    for q in queries:
        if q in targets:
            b.append(metrics.known_item_recall_at_100(binary[q], targets[q]))
            e.append(metrics.known_item_recall_at_100(exact[q], targets[q]))
        else:
            b.append(metrics.recall_at_100(binary[q], grades.get(q, {}), denied.get(q, ())))
            e.append(metrics.recall_at_100(exact[q], grades.get(q, {}), denied.get(q, ())))
    return b, e


GATE_RUNS = (
    "hybrid",
    "hybrid_rerank",
)  # §10.9's corrected estimator: Δ = nDCG@10(hybrid plus rerank) - nDCG@10(hybrid)
GATE_TOP = 10


def gate_unions(
    ranked: Mapping[str, Mapping[str, Sequence[str]]],
    copies: Mapping[str, Mapping[str, str]],
    denied: Mapping[str, Collection[str]],
    labelled: Mapping[str, Collection[str]],
    queries: Iterable[str],
) -> dict[str, list[str]]:
    """The gate-deciding union of each query (§10.8 "Luna fails"): the top 10 of ``hybrid`` and of ``hybrid_rerank``,
    a copy standing for its judged member, in rank order, without the documents the judge view cannot show and the
    pairs Opus has already labelled (the reference slice holds each of its queries' whole union). Queries left with
    nothing to label are omitted."""
    out: dict[str, list[str]] = {}
    for q in queries:
        chosen: list[str] = []
        for name in GATE_RUNS:
            for key in ranked.get(name, {}).get(q, [])[:GATE_TOP]:
                member = copies.get(q, {}).get(key, key)
                if member in chosen or member in denied.get(q, ()) or member in labelled.get(q, ()):
                    continue
                chosen.append(member)
        if chosen:
            out[q] = chosen
    return out


def collapse_by_group(ranked: Sequence[str], group_of: Mapping[str, str | None]) -> list[str]:
    """A list kept to the first document of each syndication group (a document without a group is its own), as the
    product's lists are collapsed (§5.5): the offline BM25 baseline ranks every copy."""
    seen: set[str] = set()
    kept = []
    for key in ranked:
        group = group_of.get(key) or key
        if group not in seen:
            seen.add(group)
            kept.append(key)
    return kept


def bm25_unions(  # noqa: PLR0917 -- gate_unions' inputs and the group map
    bm25: Mapping[str, Sequence[str]],
    group_of: Mapping[str, str | None],
    copies: Mapping[str, Mapping[str, str]],
    denied: Mapping[str, Collection[str]],
    labelled: Mapping[str, Collection[str]],
    queries: Iterable[str],
) -> dict[str, list[str]]:
    """The pairs Opus labels so that §10.9's BM25 gap reads ``bm25s``'s top 10 judged (M1.9 pass 6; D-M1.9-10): each
    query's ``bm25s`` list collapsed by syndication group as the report scores it (:func:`collapse_by_group`), the
    documents the judge view cannot show removed first (as ``judged@10`` removes them), its top 10, a copy standing for
    its pool member, in rank order, without the pairs Opus has already labelled. Queries left with nothing to label
    are omitted."""
    out: dict[str, list[str]] = {}
    for q in queries:
        shown = [k for k in collapse_by_group(bm25.get(q, []), group_of) if k not in denied.get(q, ())]
        chosen: list[str] = []
        for key in shown[:GATE_TOP]:
            member = copies.get(q, {}).get(key, key)
            if member in chosen or member in denied.get(q, ()) or member in labelled.get(q, ()):
                continue
            chosen.append(member)
        if chosen:
            out[q] = chosen
    return out


@dataclass(frozen=True)
class Comparison:
    """A variant against the shipped configuration, paired per query on one split."""

    split: str
    n: int
    base: float
    variant: float
    delta: float
    lower: float  # the one-sided 95% lower bound of the paired bootstrap of the mean delta (``metrics``)
    upper: float  # its 95th percentile
    worst_slice: str | None
    worst_slice_delta: float | None
    worst_slice_holds: bool
    slices: tuple[tuple[str, int, float], ...] = ()  # every tag slice of the deltas: (tag, n, mean)


def compare(
    base: Mapping[str, float],
    variant: Mapping[str, float],
    queries: Collection[str],
    tags: Mapping[str, Sequence[str]],
    *,
    split: str,
    seed: int,
) -> Comparison:
    """Mean nDCG@10 of both over ``queries``, the paired bootstrap of the delta, and the worst tag slice (n >= 15)."""
    chosen = sorted(q for q in queries if q in base and q in variant)
    deltas = {q: variant[q] - base[q] for q in chosen}
    boot = metrics.paired_bootstrap([base[q] for q in chosen], [variant[q] for q in chosen], seed=seed)
    report = metrics.slices(deltas, {q: tags.get(q, ()) for q in chosen})
    worst = report.worst
    return Comparison(
        split, len(chosen), sum(base[q] for q in chosen) / len(chosen), sum(variant[q] for q in chosen) / len(chosen),
        boot.mean, boot.lower, boot.upper, worst.tag if worst else None, worst.mean if worst else None,
        report.passes, tuple((x.tag, x.n, x.mean) for x in report.slices),
    )  # fmt: skip


@dataclass(frozen=True)
class Verdict:
    adopted: bool
    reason: str


FUSION_GAIN = 0.02  # §10.9 "Fusion variants": adopted only at >= +0.02
RECENCY_SLICE_GAIN = 0.01  # §10.9 "Recency grid": >= +0.01 on the dev time-sensitive slice
RECENCY_DEV_FLOOR = -0.005  # no worse than -0.005 overall on dev
TUNING_GAIN = 0.01  # §10.9 "Relaxation and head length": >= +0.01 on dev that holds on test


def fusion_verdict(dev: Comparison, test: Comparison) -> Verdict:
    """§10.9: a fusion variant is adopted only at >= +0.02 on dev, confirmed on test (its test delta is not below 0),
    and under the worst-slice rule on both."""
    if dev.delta < FUSION_GAIN:
        return Verdict(False, f"dev {dev.delta:+.4f} < +{FUSION_GAIN}")
    if test.delta < 0:
        return Verdict(False, f"dev {dev.delta:+.4f}, not confirmed on test ({test.delta:+.4f})")
    if not (dev.worst_slice_holds and test.worst_slice_holds):
        return Verdict(False, "the worst-slice rule fails")
    return Verdict(True, f"dev {dev.delta:+.4f} >= +{FUSION_GAIN}, test {test.delta:+.4f}")


def recency_verdict(time_sensitive_dev: Comparison, dev: Comparison, test: Comparison) -> Verdict:
    """§10.9 "Recency grid": ship at >= +0.01 on the dev time-sensitive slice, no worse than -0.005 overall on dev,
    not worse on test, and under the worst-slice rule."""
    if time_sensitive_dev.delta < RECENCY_SLICE_GAIN:
        return Verdict(False, f"time-sensitive dev {time_sensitive_dev.delta:+.4f} < +{RECENCY_SLICE_GAIN}")
    if dev.delta < RECENCY_DEV_FLOOR:
        return Verdict(False, f"dev overall {dev.delta:+.4f} < {RECENCY_DEV_FLOOR}")
    if test.delta < 0:
        return Verdict(False, f"worse on test ({test.delta:+.4f})")
    if not (dev.worst_slice_holds and test.worst_slice_holds):
        return Verdict(False, "the worst-slice rule fails")
    return Verdict(True, f"time-sensitive dev {time_sensitive_dev.delta:+.4f}, dev {dev.delta:+.4f}, "
                         f"test {test.delta:+.4f}")  # fmt: skip


def tuning_verdict(gs_t: tuple[Comparison, Comparison], gs_k: tuple[Comparison, Comparison]) -> Verdict:
    """§10.9 "Relaxation and head length", measured on dev GS-T (nDCG@10) and GS-K (MRR@10): adopted only when one
    measure gains >= +0.01 on dev while the other does not fall, and on test the gain stays positive while the other
    does not fall (ADR-036), under the worst-slice rule on GS-T."""
    (t_dev, t_test), (k_dev, k_test) = gs_t, gs_k
    gains = [(name, dev, test, other_dev, other_test) for name, dev, test, other_dev, other_test in (
        ("GS-T nDCG@10", t_dev, t_test, k_dev, k_test), ("GS-K MRR@10", k_dev, k_test, t_dev, t_test))
        if dev.delta >= TUNING_GAIN]  # fmt: skip
    if not gains:
        return Verdict(False, f"dev GS-T {t_dev.delta:+.4f}, GS-K {k_dev.delta:+.4f}: neither >= +{TUNING_GAIN}")
    for name, dev, test, other_dev, other_test in gains:
        if other_dev.delta >= 0 and test.delta > 0 and other_test.delta >= 0 and t_dev.worst_slice_holds:
            return Verdict(True, f"{name} dev {dev.delta:+.4f}, test {test.delta:+.4f}; the other measure holds")
    return Verdict(False, f"dev GS-T {t_dev.delta:+.4f} / GS-K {k_dev.delta:+.4f}; test GS-T {t_test.delta:+.4f} / "
                          f"GS-K {k_test.delta:+.4f}: the gain does not hold")  # fmt: skip
