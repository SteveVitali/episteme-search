"""θ's calibrate, check and adjust procedure (spec Part 07 §7.1's θ table; REQ-C5-06; M4a.2) on fake cosines and a
fake labeler: no vendor call. The database half (the candidates and the audited write) is
``tests/db/test_monitor_theta.py``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date

import pytest
from es_eval.theta import (
    LABEL,
    PRECISION,
    SAMPLE,
    STEP,
    Candidate,
    calibrate,
    draw,
    procedure,
    report_json,
    report_markdown,
)

DAY = date(2026, 12, 1)


def _corpus(queries: int = 30, per: int = 12) -> list[Candidate]:
    """Query ``i``'s candidates at cosines 0.80, 0.79, … less ``i`` thousandths; every seventh denies AI use."""
    return [Candidate(f"q{i:02}", f"news.example/{i}/{j}", round(0.80 - j * 0.01 - i * 0.001, 4), denied=j % 7 == 6)
            for i in range(queries) for j in range(per)]  # fmt: skip


class Labeler:
    """A fake Luna: grade 3 at or above ``good`` cosine, else 0; records every key it was sent."""

    def __init__(self, corpus: Sequence[Candidate], good: float) -> None:
        self.cosine = {(c.query_id, c.url_key): c.cosine for c in corpus}
        self.denied = {(c.query_id, c.url_key) for c in corpus if c.denied}
        self.good = good
        self.sent: list[tuple[str, str]] = []

    def __call__(self, todo: Mapping[str, Sequence[str]]) -> Mapping[str, Mapping[str, int]]:
        self.sent += [(q, k) for q, keys in todo.items() for k in keys]
        return {q: {k: 3 if self.cosine[(q, k)] >= self.good else 0 for k in keys} for q, keys in todo.items()}


def test_calibration_is_the_median_of_each_querys_fifth_cosine() -> None:
    corpus = _corpus(queries=3)
    theta, used = calibrate(corpus)
    fifth = sorted(round(0.80 - 4 * 0.01 - i * 0.001, 4) for i in range(3))
    assert (theta, used) == (fifth[1], 3)
    short = [*corpus, *(Candidate("few", f"x/{j}", 0.9) for j in range(4))]  # four candidates: no fifth cosine
    assert calibrate(short) == (theta, 3)
    assert calibrate([]) == (None, 0)


def test_the_check_draws_at_most_100_never_a_denied_document_and_the_same_for_a_seed() -> None:
    corpus = _corpus()
    drawn, denied = draw(corpus, 0.70, seed=7)
    assert len(drawn) == SAMPLE and all(c.cosine >= 0.70 and not c.denied for c in drawn)
    assert denied == sum(c.denied and c.cosine >= 0.70 for c in corpus) > 0
    assert draw(corpus, 0.70, seed=7) == (drawn, denied) and draw(corpus, 0.70, seed=8)[0] != drawn


def test_a_passing_theta_is_kept_and_nothing_denied_is_sent() -> None:
    corpus = _corpus()
    labeler = Labeler(corpus, good=0.0)
    report = procedure(corpus, labeler, seed=1, day=DAY, space_id=1)
    assert report.theta == report.calibrated_theta and len(report.checks) == 1
    assert report.checks[0].precision == 1.0 and report.checks[0].judged == SAMPLE
    assert labeler.sent and not set(labeler.sent) & labeler.denied


def test_low_precision_raises_theta_by_002_until_it_passes() -> None:
    corpus = _corpus()
    labeler = Labeler(corpus, good=0.78)
    report = procedure(corpus, labeler, seed=1, day=DAY, space_id=1)
    assert report.theta is not None and report.checks[-1].precision is not None
    assert report.checks[-1].precision >= PRECISION
    assert all(c.precision is not None and c.precision < PRECISION for c in report.checks[:-1])
    steps = [round(b.theta - a.theta, 4) for a, b in zip(report.checks, report.checks[1:], strict=False)]
    assert steps and set(steps) == {STEP}
    assert len(labeler.sent) == len(set(labeler.sent))  # a document graded once is not sent again
    assert not set(labeler.sent) & labeler.denied


def test_no_theta_when_precision_is_never_reached() -> None:
    corpus = _corpus()
    report = procedure(corpus, Labeler(corpus, good=2.0), seed=1, day=DAY, space_id=1)
    assert report.theta is None and report.checks and report.checks[-1].theta <= max(c.cosine for c in corpus)


def test_the_report_is_marked_model_labelled_and_holds_no_query_or_document() -> None:
    corpus = _corpus()
    report = procedure(corpus, Labeler(corpus, good=0.0), seed=1, day=DAY, space_id=1)
    md, js = report_markdown(report), report_json(report)
    assert LABEL in md and LABEL in js and "precision" in md
    for c in corpus:
        assert c.url_key not in md + js


@pytest.mark.parametrize("bad", [0.0, 1.5, -0.2])
def test_theta_out_of_range_is_refused(bad: float) -> None:
    from es_eval.theta import write_theta

    with pytest.raises(ValueError, match="cosine"):
        write_theta(None, bad, "0" * 64, "operator")  # type: ignore[arg-type]


def test_a_calibration_read_apart_is_used_as_given() -> None:
    """The command calibrates on each query's nearest five, then checks over every candidate at or above that θ."""
    corpus = _corpus()
    theta, used = calibrate(corpus)
    above = [c for c in corpus if theta is not None and c.cosine >= theta]
    report = procedure(above, Labeler(corpus, good=0.0), seed=1, day=DAY, space_id=1, calibration=(theta, used),
                       queries=40)  # fmt: skip
    assert (report.calibrated_theta, report.calibrated, report.queries) == (theta, used, 40)
    assert report.theta == theta
