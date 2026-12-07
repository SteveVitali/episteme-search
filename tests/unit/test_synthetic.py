"""The early measurement's generator and report, offline (M1.11 AC-1, AC-7; REQ-C2-29; spec Part 05 §5.12.2).

The corpus statistics are those §5.12.2's "Data" row names (07_C2 F8, F11), checked on a small seed; the database half
(the load, the english configuration over the whole vocabulary, the benchmark end to end) is
``tests/db/test_synthetic_load.py``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from es_eval import bench
from es_eval.synthetic import (
    CHUNK,
    FUNCTION_WORDS,
    QUERY_BANDS,
    Corpus,
    corpus_hash,
    stream,
    vector_rows,
    vocabulary,
)

from tests.lint.evaluation import check_eval_text

SMALL = Corpus(documents=CHUNK + 2_500, seed=7)


@pytest.fixture(scope="module")
def docs() -> list[Any]:
    return list(stream(SMALL))


def test_one_seed_gives_one_corpus_hash() -> None:
    corpus = Corpus(documents=1_500, seed=7)
    assert corpus_hash(corpus) == corpus_hash(Corpus(documents=1_500, seed=7))
    assert corpus_hash(corpus) != corpus_hash(Corpus(documents=1_500, seed=8))
    assert corpus_hash(corpus) != corpus_hash(Corpus(documents=1_501, seed=7))


def test_a_chunk_is_the_same_whichever_process_makes_it_first() -> None:
    late = Corpus(documents=SMALL.documents, seed=7)
    late.chunk(0)
    assert SMALL.chunk_digest(*SMALL.chunk(1)) == late.chunk_digest(*late.chunk(1))


def test_every_word_comes_from_the_synthetic_lists(docs: list[Any]) -> None:
    """AC-1: no text from an outside source: the output vocabulary is the pseudo-words plus the function words."""
    words = vocabulary()
    assert len(words) == len(set(words)) == 100_000
    assert all(re.fullmatch(r"(?:[bdfgklmnprtvz][aou]){2,4}", w) for w in words)
    allowed = set(words) | set(FUNCTION_WORDS)
    seen = {w for d in docs for w in f"{d.title} {d.description or ''} {d.body}".split()}
    assert seen <= allowed
    assert len(seen & set(FUNCTION_WORDS)) > 30


def test_lengths_follow_07_c2_f11(docs: list[Any]) -> None:
    body = np.array([len(d.body.split()) for d in docs])
    assert 538 * 0.92 < np.median(body) < 538 * 1.08
    assert 752 * 0.92 < body.mean() < 752 * 1.08
    assert 12.1 < np.mean([len(d.title.split()) for d in docs]) < 13.1
    assert 0.94 < np.mean([d.description is not None for d in docs]) < 0.96
    tokens = " ".join(d.body for d in docs[:500]).split()
    assert 0.40 < np.mean([t in FUNCTION_WORDS for t in tokens]) < 0.44


def test_every_document_is_inside_the_window_and_ids_are_stable(docs: list[Any]) -> None:
    ages = np.array([d.age_s for d in docs])
    assert ages.min() >= 3_600 and ages.max() <= 89.5 * 86_400
    assert len({d.document_id for d in docs}) == len(docs)
    assert docs[5].document_id == Corpus(documents=10, seed=7).document_id(5)
    assert {d.outlet for d in docs} <= set(range(150))


def test_vectors_follow_07_c2_f8() -> None:
    chunk, vectors = SMALL.chunk(0)
    v = vectors.astype(np.float32)
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=2e-3)
    stories = np.array([d.story for d in chunk])
    sims = v[:600] @ v[:600].T
    same = stories[:600, None] == stories[None, :600]
    off_diagonal = ~np.eye(600, dtype=bool)
    assert abs(sims[same & off_diagonal].mean() - 0.75) < 0.05
    assert abs(sims[~same].mean() - 0.30) < 0.05


def test_the_halfvec_wire_rows_carry_the_vectors() -> None:
    _, vectors = SMALL.chunk(0)
    raw = vector_rows(0, vectors[:2])
    assert len(raw) == 2 * (2 + 4 + 4 + 4 + 4 + 2 * 1024)
    assert raw[:2] == b"\x00\x02" and raw[6:10] == b"\x00\x00\x00\x00"  # two fields; n = 0
    first = np.frombuffer(raw[18 : 18 + 2048], dtype=">f2")
    assert np.array_equal(first, vectors[0])


@pytest.mark.parametrize("keywords", [1, 2, 3])
def test_queries_draw_distinct_words_from_their_band(keywords: int) -> None:
    queries = SMALL.queries(keywords, 30)
    assert queries == SMALL.queries(keywords, 30)
    assert queries != SMALL.queries(keywords, 30, stream=1)
    rank = {w: i for i, w in enumerate(vocabulary())}
    low, high = QUERY_BANDS[keywords]
    for q in queries:
        assert len(q.words) == len(set(q.words)) == keywords
        shares = [SMALL.word_share[rank[w]] for w in q.words]
        assert all(low * 0.9 <= s <= high * 1.1 for s in shares), (q.words, shares)
        assert q.vector.dtype == np.float16 and abs(float(np.linalg.norm(q.vector.astype(np.float32))) - 1) < 2e-3


# ---- the report --------------------------------------------------------------------------------------------------


def test_percentile_is_the_nearest_rank() -> None:
    values = list(range(1, 101))
    assert bench.percentile(values, 50) == 50
    assert bench.percentile(values, 95) == 95
    assert bench.percentile([7.0], 95) == 7.0
    assert bench.percentile([3, 1, 2], 50) == 2
    with pytest.raises(ValueError, match="no values"):
        bench.percentile([], 50)


def _measured(
    *,
    lexical: float = 120,
    two: float = 150,
    dense: float = 160,
    parallel: float = 200,
    series: float = 300,
    cold: float = 250,
) -> dict[str, Any]:
    rows = []
    for pass_no in (1, 2):

        def row(name: str, p95: float, **extra: Any) -> None:
            rows.append(bench.summary(name, [p95 / 2] * 10 + [p95] * 10, **extra) | {"pass": pass_no})  # noqa: B023

        row("lexical leg, all classes", lexical, step="lexical")
        for k, p95 in ((1, lexical), (2, two), (3, lexical)):
            row(f"lexical leg, {k}-keyword", p95, step="lexical", keywords=k)
        for c in bench.CANDIDATES:
            row(f"dense leg, C = {c}", dense * c / 200, step="dense", candidates=c)
        row("both legs in parallel", parallel, step="legs_parallel")
        row("both legs in series", series, step="legs_series")
        row("hybrid steps 2-9, second connection free", parallel + 20, step="pipeline", serial_count=0)
        row("hybrid steps 2-9, no free connection", series + 20, step="pipeline", serial_count=20)
    cold_row = bench.summary(
        "dense leg, doc_embeddings out of cache, C = 200", [cold] * 10, evicted=True, blocks_read=100, blocks_hit=10
    )
    matched = {"1": [5_001] * 40, "2": [3_000] * 26 + [5_001] * 14, "3": [600] * 38 + [5_001] * 2}
    return {"rows": rows, "cold": cold_row, "matched": matched, "queries": {"1": 40, "2": 40, "3": 40}}


def test_the_report_carries_every_field_and_passes_no_gate(tmp_path: Path) -> None:
    corpus = {"documents": 1_060_000, "seed": 1, "corpus_hash": "ab" * 32, "seconds": {}, "sizes": {}}
    vm = {
        "class": "e2-standard-2",
        "zone": "us-central1-a",
        "disk": "60 GB pd-balanced boot disk",
        "created_at": "2026-12-07T09:00:00Z",
        "deleted_at": "2026-12-07T11:00:00Z",
        "deleted_same_day": True,
    }
    report = bench.build_report("2026-12-07", vm, corpus, _measured())
    assert report["passes_gate"] is False and report["requirement"] == "REQ-C2-29"
    assert report["vm"]["class"] == "e2-standard-2" and report["corpus"]["documents"] == 1_060_000
    assert report["match_counts"]["2"] == {
        "p50": 3_000,
        "p95": 5_001,
        "capped": 14,
        "n": 40,
        "f5_p50": 3_007,
        "f5_p95": 5_001,
    }
    names = {r["name"] for r in report["measurements"]["rows"]}
    for needed in (
        "lexical leg, 2-keyword",
        "dense leg, C = 400",
        "dense leg, C = 1000",
        "both legs in parallel",
        "both legs in series",
        "hybrid steps 2-9, no free connection",
    ):
        assert needed in names
    sums = report["page_sums"]
    assert sums["hybrid with rerank, legs in parallel"]["sum_ms"] == 10 + 5 + 20 + 300 + 200 + 400
    markdown = bench.render_markdown(report)
    assert "passes no gate" in markdown and "e2-standard-2" in markdown and "1,060,000" in markdown
    (tmp_path / "eval" / "reports").mkdir(parents=True)
    import json

    (tmp_path / "eval" / "reports" / "early-vm-2026-12-07.json").write_text(json.dumps(report))
    (tmp_path / "eval" / "reports" / "early-vm-2026-12-07.md").write_text(markdown)
    assert check_eval_text(tmp_path) == []


def test_within_budget_no_fix_is_due() -> None:
    readings = bench.recommendations(_measured())
    assert readings["order_of_fixes"] == [{"fix": "none-due"}]
    steps = {b["step"]: b for b in readings["step_budgets"]}
    assert steps["dense, C = 200"]["within"] and steps["lexical"]["within"]
    assert all(b["proposed_budget_ms"] == b["budget_ms"] for b in steps.values() if b["within"])


def test_a_miss_orders_the_fixes_by_the_spec_rules() -> None:
    """AC-7: hybrid with rerank over 1.2 s → W = 30, then GATE-G3; the dense and lexical triggers of §5.12.3; the
    cold-cache options of §5.12.2."""
    readings = bench.recommendations(_measured(lexical=450, two=1_100, dense=400, parallel=600, series=900, cold=700))
    order = [f["fix"] for f in readings["order_of_fixes"]]
    assert order == ["w30-then-gate-g3", "dense-graduation", "cold-rescoring", "lexical-spike", "lexical-page-risk"]
    first = bench.FIXES[order[0]]
    assert first.index("W = 30") < first.index("GATE-G3")
    assert "HNSW" in bench.FIXES["dense-graduation"] and "pg_textsearch" in bench.FIXES["lexical-spike"]
    two = next(b for b in readings["step_budgets"] if b["step"] == "lexical, 2-keyword")
    assert two == {
        "step": "lexical, 2-keyword",
        "p95_ms": 1_100,
        "budget_ms": 400,
        "within": False,
        "proposed_budget_ms": 1_100,
    }
