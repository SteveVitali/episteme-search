"""Calibration figures on fixed fixtures, the record M1.8a's refusal reads, and the failed-calibration switch (spec
Part 10 §10.8; REQ-D3-10, REQ-F3-10, REQ-F3-11, served; M1.8b AC-4). Tier 1: no network, no vendor."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from es_eval import calibration
from es_eval.calibration import (
    Pair,
    agreement,
    binary_kappa,
    calibrate,
    cluster_lower_bound,
    cohen_kappa,
    design_effect,
    label_plan,
    quadratic_kappa,
    record,
)
from es_eval.fingerprint import CalibrationBook, CalibrationRefusedError, JudgeKey, Prompt, require_calibrated

from es.clock import FakeClock

CLOCK = FakeClock(datetime(2026, 10, 1, tzinfo=UTC))
REL = Prompt("rel-1", "Grade each document 0 to 3 for the query.")
KEY = JudgeKey.of("relevance", "gpt-6-luna", REL, "low")


def test_cohen_kappa_by_hand() -> None:
    # 10 items: both say 1 on 4, both 0 on 4, they differ on 2. po = 0.8; pe = 0.5·0.5 + 0.5·0.5 = 0.5; κ = 0.6.
    a = [1, 1, 1, 1, 0, 0, 0, 0, 1, 0]
    b = [1, 1, 1, 1, 0, 0, 0, 0, 0, 1]
    assert cohen_kappa(a, b, (0, 1)) == pytest.approx(0.6)
    assert cohen_kappa([1, 1], [1, 1], (0, 1)) == 1.0  # one category on both sides: perfect, not undefined
    assert cohen_kappa([1, 1], [0, 0], (0, 1)) == 0.0


def test_quadratic_kappa_by_hand() -> None:
    # a = [0, 1, 2, 3], b = [0, 2, 2, 3]: weights (i-j)²/9. Observed disagreement 1/9 · 1/4; expected from marginals.
    a, b = [0, 1, 2, 3], [0, 2, 2, 3]
    observed = (1 / 9) / 4
    pa, pb = [0.25, 0.25, 0.25, 0.25], [0.25, 0.0, 0.5, 0.25]
    expected = sum(pa[i] * pb[j] * (i - j) ** 2 / 9 for i in range(4) for j in range(4))
    assert quadratic_kappa(a, b) == pytest.approx(1 - observed / expected)
    assert quadratic_kappa(a, a) == 1.0


def _pairs(n_queries: int, per: int, flip_every: int) -> list[Pair]:
    """Fixed pairs: the reference cycles grades 0 to 3; the judge agrees except on every ``flip_every``-th pair, where
    it moves one grade across the relevant line."""
    out = []
    for q in range(n_queries):
        for d in range(per):
            ref = (q + d) % 4
            n = q * per + d
            judged = (3 - ref if ref in (1, 2) else ref) if flip_every and n % flip_every == 0 else ref
            out.append(Pair(f"q{q:02d}", f"doc{q}-{d}", judged, ref))
    return out


def test_binary_kappa_bias_agreement_and_the_design_effect() -> None:
    pairs = _pairs(10, 18, 0)
    assert binary_kappa(pairs) == 1.0 and agreement(pairs) == 1.0
    assert design_effect(pairs) == pytest.approx(2.7)  # 18 pairs a query at ICC 0.10 (§10.8)
    lower, se = cluster_lower_bound(_pairs(10, 18, 5), binary_kappa, seed=11, resamples=500)
    again = cluster_lower_bound(_pairs(10, 18, 5), binary_kappa, seed=11, resamples=500)
    assert (lower, se) == again and 0 < lower < binary_kappa(_pairs(10, 18, 5)) and se > 0


def test_a_good_judge_passes_and_its_record_unlocks_runs(tmp_path: Path) -> None:
    good = _pairs(40, 18, 0)
    result = calibrate(good, good, good, seed=5, resamples=300, tags={"q00": ["local"], "q01": ["local", "broad"]})
    assert result.passes and result.opus_stable
    assert result.figures["pairs"] == 720 and result.figures["queries"] == 40
    assert result.figures["design_effect"] == pytest.approx(2.7)
    assert set(result.per_tag) == {"broad", "local"} and result.per_tag["local"]["pairs"] == 36
    book = CalibrationBook(tmp_path / "calibration.jsonl")
    with pytest.raises(CalibrationRefusedError):
        require_calibrated(book, KEY)
    written = record(book, CLOCK, KEY, result, model_returned="gpt-6-luna-2026-11-01", run_id="cal-1")
    assert written.verdict == "pass" and written.figures["checks"]["binary_kappa"] is True
    assert require_calibrated(book, KEY) == written  # M1.8a's refusal accepts the record
    plan = label_plan(result, 96)
    assert (plan.gate_labeler, plan.opus_packets, plan.luna_labels_gate, plan.void) == ("judge", 0, True, False)


def test_a_failed_calibration_switches_to_opus_labelled_gate_unions(tmp_path: Path) -> None:
    """REQ-F3-11: a failed-calibration fixture switches the path; Luna labels no gate input but keeps tuning."""
    bad = _pairs(40, 18, 2)  # every second pair crosses the relevant line
    result = calibrate(bad, _pairs(40, 18, 0), _pairs(40, 18, 0), seed=5, resamples=300)
    assert not result.passes and not result.checks["binary_kappa"] and result.opus_stable
    book = CalibrationBook(tmp_path / "calibration.jsonl")
    assert record(book, CLOCK, KEY, result, model_returned="gpt-6-luna-2026-11-01", run_id="cal-2").verdict == "fail"
    with pytest.raises(CalibrationRefusedError, match="latest calibration is fail"):
        require_calibrated(book, KEY)
    for gate, packets in ((96, 144), (120, 180)):
        plan = label_plan(result, gate)
        assert (plan.gate_labeler, plan.opus_packets, plan.luna_labels_gate, plan.luna_keeps_tuning) == (
            "reference", packets, False, True,
        )  # fmt: skip
    with pytest.raises(ValueError, match="gate unions"):
        label_plan(result, 100)


def test_each_threshold_decides() -> None:
    good = _pairs(40, 18, 0)
    unstable = calibrate(good, _pairs(40, 18, 2), good, seed=1, resamples=200)  # Opus retest κ low
    assert not unstable.opus_stable and label_plan(unstable, 96).void and label_plan(unstable, 96).opus_packets == 0
    repeat = calibrate(good, good, _pairs(40, 18, 4), seed=1, resamples=200)  # Luna's repeat agreement 0.875
    assert repeat.checks == {**dict.fromkeys(repeat.checks, True), "repeat_agreement": False}
    edge = calibrate(good, good, _pairs(40, 18, 5), seed=1, resamples=200)  # exactly 0.90 holds
    assert edge.figures["repeat_agreement"] == pytest.approx(0.9) and edge.checks["repeat_agreement"]
    biased = [Pair(p.query_id, p.url_key, min(p.a + 1, 3) if p.b == 2 else p.a, p.b) for p in good]
    shifted = calibrate(biased, good, good, seed=1, resamples=200)  # grade 2 read as 3: bias without a binary flip
    assert shifted.checks["binary_kappa"] and shifted.figures["bias"] == pytest.approx(0.25)
    assert calibration.THRESHOLDS["bias"] == 0.25 and shifted.checks["bias"]  # within ±0.25 inclusive


def test_the_reference_slice_samples_40_non_reserve_queries_by_style() -> None:
    styles = ("keyword", "entity", "question", "agent")
    items = [{"item_id": f"gst-{n:03d}", "split": "reserve" if n > 96 else ("dev" if n <= 72 else "test"),
              "tags": [f"style:{styles[n % 4]}"]} for n in range(1, 121)]  # fmt: skip
    chosen = calibration.reference_queries(items, seed=3)
    assert len(chosen) == 40 and all(int(q[4:]) <= 96 for q in chosen)  # never the reserve
    by_style = {style: sum(1 for q in chosen if int(q[4:]) % 4 == k) for k, style in enumerate("keqa")}
    assert sorted(by_style.values()) == [10, 10, 10, 10]  # 24 a style among the 96: 10 each
    assert calibration.reference_queries(items, seed=3) == chosen != calibration.reference_queries(items, seed=4)
    with pytest.raises(ValueError, match="non-reserve"):
        calibration.reference_queries(items[:30], seed=3)


def test_the_retest_takes_80_seeded_pairs() -> None:
    pairs = [(f"q{q}", f"doc{d}") for q in range(40) for d in range(18)]
    retest = calibration.retest_pairs(pairs, seed=1)
    assert len(retest) == 80 == len(set(retest)) and set(retest) <= set(pairs)
    assert calibration.retest_pairs(pairs, seed=1) == retest
    with pytest.raises(ValueError, match="retest takes 80"):
        calibration.retest_pairs(pairs[:50], seed=1)
