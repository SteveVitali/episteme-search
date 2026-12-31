"""The benchmark job's pure parts (M4c.9; spec Part 10 §10.13, Part 05 §5.12.1 and §5.12.3; REQ-C2-26, and the code of
REQ-C2-23 and REQ-D3-25): the key it may hold, the report's schema and its comparison with the targets, the
graduation flags, the broad queries, and the replay comparison of a Postgres-major rehearsal (REQ-D3-29). Tier 1: no
network, no database; the end-to-end pass is ``tests/db/test_vmbench_stack.py``."""

from __future__ import annotations

import asyncio
import copy
from typing import Any

import httpx
import pytest
from es_eval import majorreplay, vmbench
from es_eval.vmbench import Plan, Query, Run, Sample

GS_T = [Query("GS-T", f"gs-t-{n}", f"query {n}") for n in range(3)]
BROAD = [Query("broad", "broad-001", "harbor ferry")]
PLAN = Plan([*GS_T, *BROAD])


def _key(prefix: str) -> str:
    return prefix + "x" * 30  # a synthetic value of the shape only, built here so no key-shaped literal is committed


# ---- the key: an API client with no product key (S-101; §10.15 "Keys") ---------------------------------------------


def test_the_job_takes_only_the_bench_key() -> None:
    assert vmbench.bench_key({vmbench.BENCH_KEY: " esk_bench ", "OTHER": "plain"}) == "esk_bench"


@pytest.mark.parametrize("name", ["ES_EVAL_ANTHROPIC_API_KEY", "ES_EVAL_VOYAGE_API_KEY", "ES_EVAL_OPENAI_API_KEY"])
def test_it_refuses_an_evaluation_vendor_name_even_empty(name: str) -> None:
    with pytest.raises(vmbench.ProductKeyError, match=name):
        vmbench.bench_key({vmbench.BENCH_KEY: "esk_bench", name: ""})


@pytest.mark.parametrize("prefix", ["sk-" + "ant-", "sk-", "pa-"])
def test_it_refuses_a_vendor_key_under_any_name(prefix: str) -> None:
    with pytest.raises(vmbench.ProductKeyError, match="no product or vendor key"):
        vmbench.bench_key({vmbench.BENCH_KEY: "esk_bench", "SOMETHING": _key(prefix)})


def test_it_refuses_to_start_without_the_bench_key() -> None:
    with pytest.raises(vmbench.ProductKeyError, match=vmbench.BENCH_KEY):
        vmbench.bench_key({})


# ---- the report -----------------------------------------------------------------------------------------------------


def _samples(
    row: tuple[str, ...], times: list[float], outcome: str = "ok", ids: list[str] | None = None
) -> list[Sample]:
    return [Sample(row, (ids or [f"gs-t-{n}" for n in range(len(times))])[n], t, outcome) for n, t in enumerate(times)]


def _run(scale: float = 1.0) -> Run:
    """A run with every bench of §10.13 at ``scale`` times a fast baseline."""
    run = Run()
    ids = [q.id for q in GS_T]
    for phase, concurrencies in (("cold", ("1",)), ("warm-1", ("1", "4")), ("warm-2", ("1", "4"))):
        for c in concurrencies:
            for mode, ms in (("lexical", 100), ("semantic", 120), ("hybrid", 300)):
                run.samples += _samples(("search", "GS-T", mode, phase, c, "loopback"), [ms * scale] * 3, ids=ids)
            run.samples += _samples(
                ("search", "broad", "hybrid", phase, c, "loopback"), [310 * scale], ids=["broad-001"]
            )
            run.samples += _samples(
                ("search", "broad", "lexical", phase, c, "loopback"), [90 * scale], ids=["broad-001"]
            )
            run.samples += _samples(("page2", "GS-T", "hybrid", phase, c, "loopback"), [40 * scale] * 3, ids=ids)
            run.samples += _samples(("similar", "seeds", "similar", phase, c, "loopback"), [150 * scale], ids=["d1"])
            run.samples += _samples(("document", "seeds", "document", phase, c, "loopback"), [30 * scale], ids=["d1"])
    # the cold pass's first semantic request embeds each query: 200 ms more than warm pass 2's cache hit
    for s in run.samples:
        if s.row[:4] == ("search", "GS-T", "semantic", "cold"):
            s.ms += 200 * scale
    run.asks = [{"id": f"ga-{n}", "opened": True, "first_sentence_ms": 2000.0 * scale, "turn_ms": 9000.0 * scale,
                 "outcome": "ok"} for n in range(3)]  # fmt: skip
    run.calls.update(search=90, ask=3)
    return run


def _report(scale: float = 1.0, **plan: Any) -> dict[str, Any]:
    return vmbench.build_report(_run(scale), Plan(PLAN.queries, cold=True, **plan), generated_at="2026-12-24T00:00:00Z")


def test_a_report_holds_every_field_of_section_10_13_and_validates() -> None:
    report = _report()
    assert vmbench.validate(report) == []
    modes = {(r["bench"], r["mode"]) for r in report["rows"]}
    assert {("search", m) for m in ("lexical", "semantic", "hybrid")} <= modes
    assert {("page2", "hybrid"), ("similar", "similar"), ("document", "document")} <= modes
    caches = {r["cache"] for r in report["rows"]}
    assert caches == {"cold", "warm"}
    for row in report["rows"]:
        assert {"p50_ms", "p95_ms", "p99_ms", "n", "mode", "cache", "concurrency"} <= set(row)
    assert {r["concurrency"] for r in report["rows"]} == {1, 4}
    voyage = report["voyage"]
    assert voyage["query_embedding"]["n"] == 4 and voyage["query_embedding"]["p95_ms"] == 200.0
    assert voyage["rerank"]["n"] == 0 and voyage["rerank"]["not_run"] == vmbench.RERANK_NOT_RUN  # ADR-081
    assert report["config"]["rerank"] == "off" and report["config"]["reranked_pass"] == vmbench.RERANK_NOT_RUN
    assert report["ask"]["first_sentence"]["p95_ms"] == 2000.0 and report["ask"]["turn"]["p99_ms"] == 9000.0
    assert report["breaches"] == [] and report["graduation_tickets"] == []


def test_each_row_is_compared_with_its_target_and_a_breach_is_named() -> None:
    report = _report(scale=4.0)  # lexical 400 (< 450), hybrid 1,200 (> 800), page 2 160 (> 100), similar 600 (> 400)
    breached = {(r["bench"], r["mode"]) for r in report["rows"] if r["breach"]}
    assert ("search", "hybrid") in breached and ("page2", "hybrid") in breached and ("similar", "similar") in breached
    assert ("search", "lexical") not in breached
    cold_dense = next(r for r in report["rows"] if r["mode"] == "semantic" and r["cache"] == "cold")
    assert cold_dense["target_ms"] == vmbench.DENSE_COLD_BUDGET_MS and cold_dense["breach"]
    assert report["ask"]["first_sentence"]["breach"] is False  # 8 s
    assert vmbench.validate(report) == []
    assert any("hybrid" in b for b in report["breaches"])


def test_a_not_served_request_is_counted_not_timed() -> None:
    run = Run()
    run.samples += _samples(("search", "GS-T", "semantic", "first", "1", "loopback"), [5.0] * 2, "not-served")
    report = vmbench.build_report(run, PLAN, generated_at="2026-12-24T00:00:00Z")
    (row,) = report["rows"]
    assert row["n"] == 0 and row["outcomes"]["not-served"] == 2 and row["p95_ms"] is None and row["not_run"]
    assert report["voyage"]["query_embedding"]["not_run"] and report["voyage"]["query_embedding"]["not_served"] == 2
    assert vmbench.validate(report) == []


def test_a_deployment_that_reranks_is_refused_before_any_request() -> None:
    """ADR-081: EP-01 has no per-request rerank switch, so against a deployment that reranks every pass would rerank;
    the job refuses before it sends anything."""

    class NoRequests(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise AssertionError(f"sent {request.url}")

    async def body() -> None:
        async with httpx.AsyncClient(transport=NoRequests(), base_url="http://bench.invalid") as client:
            await vmbench.run_plan(client, Plan(PLAN.queries, rerank="on"))

    with pytest.raises(vmbench.RerankOnError, match="rerank_enabled = true"):
        asyncio.run(body())


def test_an_ask_that_fails_slowly_counts_for_the_turn_and_a_refused_one_does_not() -> None:
    """Every opened stream counts for the turn's p99 however it ended, so a turn cut at 90 s breaches 80 s; an Ask
    refused before its stream opened (a 429) is no turn."""
    run = _run()
    run.asks += [{"id": "ga-slow", "opened": True, "first_sentence_ms": 3000.0, "turn_ms": 90_000.0,
                  "outcome": "unavailable"},
                 {"id": "ga-429", "opened": False, "first_sentence_ms": None, "turn_ms": 5.0,
                  "outcome": "refused"}]  # fmt: skip
    asks = vmbench.build_report(run, PLAN, generated_at="2026-12-24T00:00:00Z")["ask"]
    assert asks["turn"]["n"] == 4 and asks["turn"]["p99_ms"] == 90_000.0 and asks["turn"]["breach"]
    assert asks["first_sentence"]["n"] == 4 and asks["outcomes"] == {"ok": 3, "unavailable": 1, "refused": 1}


def test_a_leg_read_off_pages_is_labelled_an_upper_bound() -> None:
    report = _report()
    assert all(leg["bound"] == vmbench.UPPER_BOUND for leg in report["legs"])
    assert [f["bound"] is not None for f in report["graduation"]] == [True, False, True, False]
    cold = next(r for r in report["rows"] if r["mode"] == "semantic" and r["cache"] == "cold")
    assert "upper bound" in cold["target"] and "query embedding" in cold["target"]


def test_validate_finds_a_missing_field_and_disordered_percentiles() -> None:
    report = _report()
    broken = copy.deepcopy(report)
    del broken["rows"][0]["p99_ms"]
    assert "row 0: missing p99_ms" in vmbench.validate(broken)
    broken = copy.deepcopy(report)
    broken["rows"][0] |= {"p50_ms": 9.0, "p95_ms": 5.0}
    assert "row 0: percentiles out of order" in vmbench.validate(broken)
    broken = copy.deepcopy(report)
    broken["rows"][0]["q"] = "a query"
    assert "the report holds query text" in vmbench.validate(broken)
    assert "missing voyage" in vmbench.validate({k: v for k, v in report.items() if k != "voyage"})


def test_percentiles_are_nearest_rank() -> None:
    values = [float(n) for n in range(1, 101)]
    assert [vmbench.percentile(values, p) for p in (50, 95, 99)] == [50.0, 95.0, 99.0]
    assert vmbench.percentile([], 95) is None and vmbench.percentile([7.0], 99) == 7.0


# ---- graduation (§5.12.3; Part 11 §11.11.1; REQ-C2-26) -----------------------------------------------------------


def _legs(dense: float, lexical: float) -> list[dict[str, Any]]:
    return [{"leg": "dense", "p95_ms": dense}, {"leg": "lexical", "p95_ms": lexical}]


@pytest.mark.parametrize(
    ("legs", "corpus", "bm25", "trigger"),
    [
        (_legs(351, 100), 10, None, "VM p95 above 350 ms"),
        (_legs(100, 100), 1_500_001, None, "corpus above 1.5 M documents"),
        (_legs(100, 401), 10, None, "VM p95 above 400 ms"),
        (_legs(100, 100), 10, {"delta": 0.03, "lower": 0.001}, "BM25 gap at least 0.03 with a lower bound above 0 "
                                                               "(REQ-D3-15)"),
    ],
)  # fmt: skip
def test_a_report_above_a_trigger_flags_it_and_names_its_move(
    legs: list[dict[str, Any]], corpus: int, bm25: dict[str, float] | None, trigger: str
) -> None:
    flags = vmbench.graduation(legs, corpus, bm25)
    hit = [f for f in flags if f["breached"]]
    assert [f["trigger"] for f in hit] == [trigger]
    move = hit[0]["move"]
    assert ("HNSW" in move) if hit[0]["leg"] == "dense" else ("pg_textsearch" in move)


def test_a_report_below_every_trigger_flags_none() -> None:
    flags = vmbench.graduation(_legs(350, 400), 1_500_000, {"delta": 0.0299, "lower": 0.01})
    assert [f["breached"] for f in flags] == [False] * 4 and all(f["move"] is None for f in flags)
    assert {f["leg"] for f in flags} == {"dense", "lexical"}
    # a gap whose lower bound is not above 0 does not open the spike
    assert not vmbench.graduation(_legs(1, 1), 1, {"delta": 0.2, "lower": 0.0})[3]["breached"]


def test_the_report_carries_the_flags_and_m1_9s_measured_gap_opens_the_spike() -> None:
    gap = vmbench.bm25_gap(majorreplay.REPORT_DIR / "m1.9-search-gates.json")
    assert gap is not None
    report = vmbench.build_report(_run(), Plan(PLAN.queries), generated_at="2026-12-24T00:00:00Z", bm25=gap)
    assert report["graduation_tickets"] == ["a one-ticket pg_textsearch spike behind LexicalRetriever"]
    assert vmbench.validate(report) == []


# ---- the broad queries -------------------------------------------------------------------------------------------


def test_the_broad_pairs_are_the_commonest_words_paired_deterministically() -> None:
    texts = ["harbor ferry fares", "harbor ferry vote", "harbor council", "ferry timetable", "the that this"]
    pairs = vmbench.broad_pairs(texts, n=3)
    assert pairs == vmbench.broad_pairs(list(reversed(texts)), n=3)
    assert pairs[0] == "ferry harbor" and len(pairs) == 3 and all(len(p.split()) == 2 for p in pairs)
    assert not any(w in p.split() for p in pairs for w in ("that", "this"))


# ---- the Postgres-major replay (§10.14; RB-9; REQ-D3-29) ----------------------------------------------------------


def _replay(n: int = 100, mean: float = 0.5, changed: int = 0) -> dict[str, Any]:
    ranked = {f"q{i:03d}": ("changed" if i < changed else f"digest-{i}") for i in range(n)}
    return {"metrics": {"gs_t": {"mean": mean, "per_query": {}}, "gs_k": {"mean": 0.9, "per_query": {}},
                        "ranked_ids": ranked}, "failures": []}  # fmt: skip


def test_identical_runs_pass() -> None:
    result = majorreplay.compare(_replay(), _replay())
    assert result["passed"] and result["identical_share"] == 1.0 and result["paid_calls"] == 0


def test_99_percent_identical_ids_pass_and_98_fail() -> None:
    assert majorreplay.compare(_replay(), _replay(changed=1))["passed"]
    result = majorreplay.compare(_replay(), _replay(changed=2))
    assert not result["passed"] and "98.00%" in result["failures"][0] and len(result["changed_queries"]) == 2


def test_ndcg_within_0_005_passes_and_0_006_fails() -> None:
    assert majorreplay.compare(_replay(mean=0.5), _replay(mean=0.505))["passed"]
    result = majorreplay.compare(_replay(mean=0.5), _replay(mean=0.494))
    assert not result["passed"] and "past 0.005" in result["failures"][0]


def test_an_unrecorded_call_or_another_slice_fails() -> None:
    paid = _replay() | {"failures": ["unrecorded-call: a vector key with no recording"]}
    assert "not a replay" in majorreplay.compare(_replay(), paid)["failures"][0]
    assert "different queries" in majorreplay.compare(_replay(), _replay(n=99))["failures"][0]
    with pytest.raises(ValueError, match="not an eval-replay run report"):
        majorreplay.compare({}, _replay())


def test_no_string_in_a_report_is_prose_under_the_eval_text_scan() -> None:
    """REQ-D3-02: a committed bench report passes `tests.lint`'s eval-text rule (M4c.7's report tripped it)."""
    from tests.lint.evaluation import is_prose

    def strings(value: Any) -> list[str]:
        if isinstance(value, dict):
            return [s for child in value.values() for s in strings(child)]
        if isinstance(value, list):
            return [s for child in value for s in strings(child)]
        return [value] if isinstance(value, str) else []

    for cold in (True, False):
        report = vmbench.build_report(_run(), Plan(PLAN.queries, cold=cold), generated_at="2026-12-31T00:00:00Z")
        assert [s for s in strings(report) if is_prose(s)] == []
