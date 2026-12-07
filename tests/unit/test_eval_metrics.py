"""Search metrics against hand-computed cases (spec Part 10 §10.9, §10.7 "Power"; Part 05 §5.3 "rho ladder";
REQ-C2-09, REQ-D3-03, REQ-D3-06, REQ-D3-14, REQ-D3-15; M1.8b AC-2, AC-3, AC-4). Tier 1: pure functions, no network."""

from __future__ import annotations

import math

import pytest
from es_eval import metrics
from es_eval.metrics import (
    condense,
    corrected_rerank,
    derive_n,
    duplicate_slot_rate,
    judged_at_10,
    mrr_at_10,
    ndcg_at_10,
    paired_bootstrap,
    power,
    recall_at_100,
    reference_slice_size,
    rho,
    rho_ladder,
    slices,
)

GRADES = {"a": 3, "b": 2, "c": 0, "d": 1}


def test_ndcg_at_10_by_hand() -> None:
    # Ranked b, a, c, d. DCG = 3/log2 2 + 7/log2 3 + 0 + 1/log2 5; ideal a, b, d, c = 7 + 3/log2 3 + 1/log2 4.
    dcg = 3 + 7 / math.log2(3) + 0 + 1 / math.log2(5)
    ideal = 7 + 3 / math.log2(3) + 1 / 2
    assert ndcg_at_10(["b", "a", "c", "d"], GRADES) == pytest.approx(dcg / ideal)
    assert ndcg_at_10(["a", "b", "d", "c"], GRADES) == pytest.approx(1.0)
    assert ndcg_at_10(["x"], {"x": 0}) == 0.0  # nothing relevant: 0, never a division by zero


def test_the_ideal_list_uses_every_judged_document_of_the_query() -> None:
    # A run that retrieves only c still pays for missing a, b and d.
    assert ndcg_at_10(["c"], GRADES) == 0.0
    assert ndcg_at_10(["d"], GRADES) == pytest.approx(1 / (7 + 3 / math.log2(3) + 1 / 2))


def test_condensed_lists_remove_unjudged_and_denied_documents() -> None:
    """REQ-D3-06's condensed-list metric test: unjudged and denied documents drop out and the rest close ranks."""
    ranked = ["u1", "a", "denied", "u2", "b"]
    assert condense(ranked, GRADES, {"denied"}) == ["a", "b"]
    with_denied = {**GRADES, "denied": 3}  # even a stray grade for a denied document is never used
    assert ndcg_at_10(ranked, with_denied, {"denied"}) == pytest.approx(ndcg_at_10(["a", "b"], GRADES))
    assert ndcg_at_10(["a", "b"], GRADES) == pytest.approx((7 + 3 / math.log2(3)) / (7 + 3 / math.log2(3) + 0.5))


def test_recall_at_100_counts_grade_two_and_up() -> None:
    assert recall_at_100(["a", "c", "d"], GRADES) == 0.5
    assert recall_at_100(["c"], {"c": 1}) is None  # no relevant document: left out of the mean
    assert metrics.mean_defined([0.5, None, 1.0]) == 0.75


def test_recall_counts_the_condensed_top_100() -> None:
    unjudged = [f"u{i}" for i in range(150)]
    assert recall_at_100([*unjudged, "a", "b"], GRADES) == 1.0  # unjudged documents do not take places
    judged = {f"j{i}": 0 for i in range(100)} | GRADES
    assert recall_at_100([*[f"j{i}" for i in range(100)], "a", "b"], judged) == 0.0


def test_known_item_recall_reads_the_list_as_served() -> None:
    """GS-K judges only the anchor and its group, so nothing is condensed: an anchor at rank 101 is a miss."""
    ranked = [f"u{i}" for i in range(100)] + ["anchor"]
    assert metrics.known_item_recall_at_100(ranked, {"anchor", "copy"}) == 0.0
    assert metrics.known_item_recall_at_100(["copy", *ranked], {"anchor", "copy"}) == 1.0


def test_mrr_duplicate_slots_and_judged_at_10() -> None:
    assert mrr_at_10(["x", "y", "anchor"], {"anchor", "copy"}) == pytest.approx(1 / 3)
    assert mrr_at_10([*"abcdefghij", "anchor"], {"anchor"}) == 0.0  # rank 11
    groups = {"a": "g1", "b": "g1", "c": None, "d": "g2", "e": "g2"}
    assert duplicate_slot_rate(["a", "b", "c", "d", "e"], groups) == pytest.approx(2 / 5)
    assert duplicate_slot_rate([], groups) == 0.0
    ranked = ["a", "b", "u1", "denied", *"cdefgh"]
    grades = {k: 1 for k in "abcdefgh"}
    assert judged_at_10(ranked, grades) == pytest.approx(8 / 10)
    assert judged_at_10(ranked, grades, {"denied"}) == pytest.approx(8 / 9)  # denied: removed, not unjudged


def test_the_paired_bootstrap_is_seeded_and_paired() -> None:
    a = [0.1, 0.2, 0.3, 0.4, 0.5]
    b = [0.2, 0.3, 0.4, 0.5, 0.6]  # +0.1 on every query: every resample's mean is 0.1
    result = paired_bootstrap(a, b, seed=7)
    assert result.mean == pytest.approx(0.1) and result.lower == pytest.approx(0.1) and result.resamples == 10_000
    mixed = [(i * 37 % 11 - 5) / 47 for i in range(40)]
    zeros = [0.0] * len(mixed)
    first, again = paired_bootstrap(zeros, mixed, seed=3), paired_bootstrap(zeros, mixed, seed=3)
    assert first == again and first.lower < first.mean < first.upper
    assert paired_bootstrap(zeros, mixed, seed=4).lower != first.lower
    with pytest.raises(ValueError, match="same non-empty"):
        paired_bootstrap([0.1], [0.1, 0.2], seed=1)


def test_every_tag_slice_is_reported_and_the_worst_slice_rule() -> None:
    deltas = {f"q{i}": (-0.05 if i < 15 else 0.02) for i in range(30)}
    tags = {f"q{i}": (["local"] if i < 15 else ["broad"]) + (["rare"] if i % 10 == 0 else []) for i in range(30)}
    report = slices(deltas, tags)
    assert [(s.tag, s.n) for s in report.slices] == [("broad", 15), ("local", 15), ("rare", 3)]
    assert report.worst is not None and report.worst.tag == "local" and not report.passes  # -0.05 < -0.03
    small = {k: v for k, v in tags.items() if "rare" in v}
    assert slices({k: -0.5 for k in small}, small).passes  # n < 15 is reported, not ruled
    assert slices({k: -0.03 for k in tags}, tags).passes  # exactly -0.03 is not "more than 0.03"


def test_rho_and_its_ladder() -> None:
    assert rho([0.9, 0.8, None], [1.0, 0.8, None]) == pytest.approx(0.85 / 0.9)
    with pytest.raises(ValueError, match="recalls nothing"):
        rho([0.0], [0.0])
    measured = {200: 0.95, 400: 0.96, 600: 0.975, 800: 0.99, 1_000: 0.99}
    steps = rho_ladder(measured.__getitem__)
    assert [(s.c, s.passes) for s in steps] == [(200, False), (400, False), (600, True)]  # stops at the first pass
    failing = rho_ladder(lambda _c: 0.9)
    assert [s.c for s in failing] == [200, 400, 600, 800, 1_000] and not failing[-1].passes


def test_the_corrected_rerank_estimator_by_hand() -> None:
    luna = [0.05, 0.03, 0.04, 0.04]  # mean 0.04, var 0.0000666…
    opus_ref, luna_ref = [0.06, 0.02], [0.04, 0.02]  # differences 0.02, 0.0: mean 0.01, var 0.0002
    est = corrected_rerank(luna, opus_ref, luna_ref, worst_slice_holds=True)
    assert est.uncorrected == pytest.approx(0.04) and est.corrected == pytest.approx(0.05)
    var = (0.0002 / 3) / 4 + 0.0002 / 2
    assert est.variance == pytest.approx(var) and est.lower == pytest.approx(0.05 - 1.645 * math.sqrt(var))
    assert est.ships
    assert not corrected_rerank(luna, opus_ref, luna_ref, worst_slice_holds=False).ships
    assert not corrected_rerank([0.02] * 4, [0.0, 0.0], [0.0, 0.0], worst_slice_holds=True).ships  # below +0.03


def test_the_reference_slice_grows_only_on_its_rule() -> None:
    assert reference_slice_size([0.0, 0.01] * 20) == 40
    assert reference_slice_size([-0.07, 0.07] * 20) == 96  # sd about 0.071: just past 0.06
    assert reference_slice_size([-0.1, 0.1] * 20) == 96  # sd ≈ 0.10 > 0.06
    with pytest.raises(ValueError, match="first 40"):
        reference_slice_size([0.0] * 39)


def test_power_and_the_derived_n() -> None:
    """§10.7: n = ((1.645 + 0.842) sigma / δ)², 69 at sigma 0.10 and 99 at sigma 0.12; GS-T grows past sigma 0.13."""
    assert derive_n(0.10) == 69 and derive_n(0.12) == 99
    calm = power([0.1, -0.1] * 50, planned=120)  # sigma ≈ 0.1005
    assert not calm.grows and calm.size == 120 and calm.n == derive_n(calm.sigma)
    wild = power([0.2, -0.2] * 50, planned=120)  # sigma ≈ 0.201: n ≈ 279
    assert wild.grows and wild.size == wild.n == derive_n(wild.sigma) > 120


def test_sigma_and_n_from_a_fixture_run() -> None:
    """AC-2: sigma and n computed from a fixture run: two runs' per-query nDCG@10 on fixed grades, their deltas, then
    §10.7's formula. The live sigma of GS-T closes at M1.9 and of GA at M3.9 (Part 11 §11.1, AC-6)."""
    grades = {f"q{q}": {f"d{d}": (q + d) % 4 for d in range(12)} for q in range(30)}
    base = {q: sorted(g, key=lambda d: int(d[1:])) for q, g in grades.items()}  # id order
    better = {
        q: sorted(g, key=lambda d: (-g[d], int(d[1:])) if int(q[1:]) % 3 else int(d[1:])) for q, g in grades.items()
    }
    deltas = [ndcg_at_10(better[q], grades[q]) - ndcg_at_10(base[q], grades[q]) for q in sorted(grades)]
    assert sum(d == 0 for d in deltas) == 10 and all(d > 0 for d in deltas if d)  # every third query unchanged
    mean = sum(deltas) / len(deltas)
    sigma = math.sqrt(sum((d - mean) ** 2 for d in deltas) / (len(deltas) - 1))
    planned = power(deltas, planned=120)
    assert planned.sigma == pytest.approx(sigma) and planned.n == math.ceil(((1.645 + 0.842) * sigma / 0.03) ** 2)
    assert planned.grows is (sigma > 0.13)
