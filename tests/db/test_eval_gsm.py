"""``es-eval gsm`` (``es_eval.gsm``; M2.1 AC10, AC11; REQ-D3-15, §10.9's similar-documents row): P@5 at grade 2,
the report with and without labels, its verdicts, and the run over a test database with the product's §5.8 code.
Synthetic text only (I-6); the run reaches no vendor client (FakeVoyage is never constructed here)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg
import pytest
from es_eval import gsm, metrics

from tests.db.search_rows import Doc, outlet
from tests.db.test_search_pipeline import BODY, put
from tests.support.database import Database
from tests.support.pipeline import record_opt_out, run

type Conn = psycopg.Connection[Any]

SEEDS = [
    {"url_key": "a.example/1", "split": "dev", "scope": "local", "topic": "topic:x"},
    {"url_key": "a.example/2", "split": "test", "scope": "national", "topic": "topic:y"},
    {"url_key": "a.example/3", "split": "reserve", "scope": "local", "topic": "topic:x"},
]
PINS = {"commit": "c0ffee", "manifest_sha256": "m", "watermark": 7, "dense": {"candidates": 200}, "paid_calls": 0,
        "spend_calls_before": 0, "spend_calls_after": 0, "ledger_rows_before": 3, "ledger_rows_after": 3}  # fmt: skip
RANKED: dict[str, Any] = {
    "a.example/1": [(f"b.example/{i}", round(0.9 - i / 100, 4)) for i in range(10)],
    "a.example/2": [(f"c.example/{i}", 0.5) for i in range(10)],
    "a.example/3": "no-embedding",
}


def test_precision_at_5_counts_grade_2_and_up_over_5() -> None:
    grades = {"a": 3, "b": 2, "c": 1, "d": 0, "e": 2, "f": 3}
    assert metrics.precision_at_5(["a", "b", "c", "d", "e", "f"], grades) == pytest.approx(3 / 5)
    assert metrics.precision_at_5(["x", "a", "y", "b"], grades) == pytest.approx(2 / 5)  # unjudged condensed away
    assert metrics.precision_at_5([], grades) == 0.0
    assert metrics.precision_at_5(["a", "b"], grades, denied={"a"}) == pytest.approx(1 / 5)


def test_without_labels_every_metric_is_null_and_the_gap_is_printed() -> None:
    rep = gsm.report(SEEDS, RANKED, None, PINS)
    assert rep["banner"] == "model-labelled, not human-validated" and rep["labelers"] == "none"
    assert rep["verdict"] == "undecided: unlabelled" and rep["gap"]
    assert rep["p5_dev_test"] is None and rep["ndcg10_dev_test"] is None and rep["n"] == 3
    assert rep["splits"]["dev"] == {"n": 1, "labelled": 0, "p5": None, "ndcg10": None, "judged10": 0.0}
    assert rep["seeds"][2]["top10"] == "no-embedding"
    text = gsm.render(rep)
    assert text.startswith("# GS-M") and "> model-labelled, not human-validated" in text and "**Gap:**" in text


def _labels(first: dict[str, int], second: dict[str, int]) -> dict[str, Any]:
    return {"labelers": ["fixture-labeler"], "grades": {"a.example/1": first, "a.example/2": second}}


def test_with_labels_p5_and_ndcg_are_reported_over_dev_and_test_and_decide_the_verdict() -> None:
    good = {f"b.example/{i}": 3 for i in range(10)}
    poor = {f"c.example/{i}": (2 if i < 2 else 0) for i in range(10)}
    rep = gsm.report(SEEDS, RANKED, _labels(good, good | poor), PINS)
    assert rep["p5_dev_test"] == pytest.approx((1.0 + 0.4) / 2) and rep["verdict"] == "keep §5.8"
    assert rep["splits"]["dev"]["judged10"] == 1.0 and rep["labelers"] == ["fixture-labeler"] and rep["gap"] is None
    rep = gsm.report(SEEDS, RANKED, _labels(poor, poor), PINS)
    assert rep["verdict"] == "reopen §5.8: P@5 below 0.6"


def test_a_headline_lexical_variant_is_scored_on_the_same_labels_and_its_margin_decides() -> None:
    good = {f"b.example/{i}": 3 for i in range(10)}
    mixed = {f"c.example/{i}": (3 if i >= 5 else 2) for i in range(10)}  # EP-04 ranks the grade-2 half first
    better = {"a.example/1": [f"b.example/{i}" for i in range(10)],
              "a.example/2": [f"c.example/{i}" for i in range(9, -1, -1)]}  # fmt: skip
    rep = gsm.report(SEEDS, RANKED, _labels(good, mixed), PINS, better)
    compared = rep["headline_lexical_variant"]
    assert compared["seeds"] == 2 and compared["judged10"] == 1.0 and compared["margin"] > 0
    assert compared["margin"] == pytest.approx(compared["ndcg10"] - compared["ep04_ndcg10"], abs=1e-4)
    assert compared["margin"] == pytest.approx((1.0 - 0.7871) / 2, abs=1e-4)  # the second seed's ideal order
    assert rep["verdict"] == "reopen §5.8: a headline-lexical variant wins by >= 0.05 nDCG@10"
    same = gsm.report(SEEDS, RANKED, _labels(good, mixed), PINS, {k: [x for x, _ in RANKED[k]] for k in better})
    assert same["headline_lexical_variant"]["margin"] == 0.0 and same["verdict"] == "keep §5.8"
    assert gsm.report(SEEDS, RANKED, None, PINS, better)["headline_lexical_variant"].startswith("not run")


def test_the_verdict_follows_section_10_9_s_row() -> None:
    assert gsm.verdict(None) == "undecided: unlabelled"
    assert gsm.verdict(0.5999).startswith("reopen") and gsm.verdict(0.6) == "keep §5.8"
    assert gsm.verdict(0.8, variant_margin=0.05).startswith("reopen") and gsm.verdict(0.8, 0.0499) == "keep §5.8"


@pytest.fixture
def corpus(conn: Conn, db: Database) -> dict[str, Any]:
    run(record_opt_out(db.dsn))
    now = conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    source = outlet(conn, "gsm.example")
    docs = [Doc(f"Harbor ferry timetable {i}", now - timedelta(hours=i + 1), BODY, url_key=f"gsm.example/{i}")
            for i in range(14)]  # fmt: skip
    put(conn, source, docs)
    put(conn, source, [Doc("Harbor ferry bare", now, BODY, url_key="gsm.example/bare")], vectors=False)
    return {"now": now}


def test_the_run_ranks_each_seed_with_the_product_code_and_spends_nothing(db: Database, corpus: Any) -> None:
    seeds = [{"url_key": "gsm.example/0"}, {"url_key": "gsm.example/bare"}, {"url_key": "gone.example/x"}]
    ranked, counts = run(gsm.run_seeds(db.dsn, seeds))
    top = ranked["gsm.example/0"]
    assert isinstance(top, list) and len(top) == 10
    assert "gsm.example/0" not in [k for k, _ in top]  # never the anchor
    assert all(0 < s <= 1 for _, s in top) and [s for _, s in top] == sorted((s for _, s in top), reverse=True)
    assert ranked["gsm.example/bare"] == "no-embedding" and ranked["gone.example/x"] == "not-listable"
    assert counts["spend_calls_before"] == counts["spend_calls_after"] and counts["watermark"] > 0
