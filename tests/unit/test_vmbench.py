"""The benchmark job's pure parts (M4c.9; spec Part 10 §10.13, Part 05 §5.12.1 and §5.12.3; REQ-C2-26, and the code of
REQ-C2-23 and REQ-D3-25): the key it may hold, the report's schema and its comparison with the targets, the
graduation flags, the broad queries, and the replay comparison of a Postgres-major rehearsal (REQ-D3-29). Tier 1: no
network, no database; the end-to-end pass is ``tests/db/test_vmbench_stack.py``."""

from __future__ import annotations

import argparse
import asyncio
import copy
from typing import Any

import httpx
import pytest
from es_eval import majorreplay, vmbench
from es_eval.vmbench import Plan, Query, Run, Sample

from tests.lint.evaluation import is_prose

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


# ---- rerank-rows: the benchmark against a reranking deployment (M4c.7d; ADR-098) ------------------------------------

GS_K = [Query("GS-K", f"gs-k-{n}", f"headline words {n}") for n in range(2)]
BASE = {"generated_at": "2027-01-01T17:30:09Z", "rows": []}  # a rerank-off report with no matching row
RR = Plan(
    [*GS_T, *GS_K, *BROAD], rerank="on", name=vmbench.RERANK_ROWS, passes=(1,), voyage_cap_usd=0.30, baseline=BASE
)


class Service(httpx.AsyncBaseTransport):
    """EP-01 and ``/healthz`` as a reranking deployment answers them; ``skipped`` maps a query to its
    ``rerank-skipped`` reason."""

    def __init__(self, skipped: dict[str, str] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.skipped = skipped or {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/healthz":
            return httpx.Response(200, json={"status": "ok", "release": "sha256-test"})
        params = dict(request.url.params)
        empty = "published_before" in params or "after" in params
        notices = []
        if (reason := self.skipped.get(params["q"])) is not None and not empty:
            notices.append({"code": "rerank-skipped", "message": "Results are in fused order.",
                            "details": {"reason": reason}})  # fmt: skip
        body = {"search": {"retrieval": params.get("retrieval", "hybrid")}, "notices": notices,
                "edges": [] if empty else [{"node": {"document_id": "d1"}}],
                "page_info": {"has_next_page": not empty, "end_cursor": "cursor-1"}}  # fmt: skip
        return httpx.Response(200, json=body)


def _drive(plan: Plan, service: Service | None = None, *, deployed: str = "on", daily: int = 1000) -> Run:
    async def body() -> Run:
        transport = service or Service()
        async with httpx.AsyncClient(transport=transport, base_url="http://bench.invalid") as client:
            return await vmbench.run_plan(client, plan, deployed=deployed, rerank_daily=daily)

    return asyncio.run(body())


class NoRequests(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"sent {request.url}")


@pytest.mark.parametrize(("asked", "deployed"), [("on", "off"), ("off", "on")])
def test_the_command_reads_the_deployed_value_and_exits_2_on_a_mismatch(
    tmp_path: Any, capsys: pytest.CaptureFixture[str], asked: str, deployed: str
) -> None:
    """ADR-098: either way, exit 2 before any request (the base URL cannot be reached, and nothing is written)."""
    import json

    (env := tmp_path / "bench.env").write_text(f"{vmbench.BENCH_KEY}=esk_bench\n")
    (queries := tmp_path / "q.jsonl").write_text("".join(json.dumps(q.__dict__) + "\n" for q in RR.queries))
    (base := tmp_path / "base.json").write_text(json.dumps(BASE))
    args = argparse.Namespace(
        step="run", env_file=env, queries=queries, cold=False, rerank=asked, public_url=None, corpus_documents=None,
        plan=vmbench.RERANK_ROWS if asked == "on" else "full", passes=(1,) if asked == "on" else (),
        voyage_cap_usd=0.30 if asked == "on" else None, baseline=base, bm25=None, out=tmp_path / "out.json",
        base_url="http://bench.invalid",
    )  # fmt: skip
    assert vmbench.command(args, clock=None, reader=lambda: deployed) == 2  # type: ignore[arg-type]
    assert not (tmp_path / "out.json").exists()
    assert "--rerank given is not the deployed" in capsys.readouterr().out


def test_rerank_on_outside_rerank_rows_is_still_refused_and_rerank_rows_needs_rerank_on() -> None:
    with pytest.raises(vmbench.RerankOnError):
        vmbench.refuse(Plan(PLAN.queries, rerank="on"), "on", 1000)
    with pytest.raises(ValueError, match="--rerank on only"):
        vmbench.refuse(Plan(PLAN.queries, name=vmbench.RERANK_ROWS, passes=(1,), voyage_cap_usd=0.3), "off", 1000)
    with pytest.raises(ValueError, match="--voyage-cap-usd"):
        vmbench.refuse(Plan(PLAN.queries, rerank="on", name=vmbench.RERANK_ROWS, passes=(1,)), "on", 1000)
    with pytest.raises(ValueError, match="--baseline"):
        vmbench.refuse(
            Plan(PLAN.queries, rerank="on", name=vmbench.RERANK_ROWS, passes=(1,), voyage_cap_usd=0.3), "on", 1
        )
    assert vmbench._passes("c1, c4") == (1, 4)
    for loose in ("x4", "14", "4", "c1,"):
        with pytest.raises(argparse.ArgumentTypeError):
            vmbench._passes(loose)


def test_rerank_rows_warms_up_in_semantic_on_new_connections_then_measures_hybrid_with_page_2() -> None:
    service = Service()
    run = _drive(RR, service)
    searches = [r for r in service.requests if r.url.path == "/v1/search"]
    n = len(RR.of("GS-T", "GS-K"))
    warm, measured = searches[: 4 * n], searches[4 * n :]
    assert all(dict(r.url.params) == {"q": dict(r.url.params)["q"], "retrieval": "semantic",
                                      "published_before": vmbench.WARMUP_BEFORE} for r in warm)  # fmt: skip
    assert all(r.headers.get("connection") == "close" for r in warm)
    assert sorted(dict(r.url.params)["q"] for r in warm) == sorted([q.q for q in RR.of("GS-T", "GS-K")] * 4)
    firsts = [r for r in measured if "after" not in r.url.params]
    assert [dict(r.url.params)["retrieval"] for r in firsts] == ["hybrid"] * n
    assert len([r for r in measured if "after" in r.url.params]) == len(GS_T)  # GS-T's page 2
    assert not any(dict(r.url.params)["q"] in {q.q for q in BROAD} for r in searches)  # no GATE-G3 row names broad
    assert [p["concurrency"] for p in run.passes] == [*vmbench.WARMUPS, 1] and run.release == "sha256-test"
    report = vmbench.build_report(run, RR, generated_at="2027-01-02T00:00:00Z")
    assert vmbench.validate(report) == []
    hybrid = [r for r in report["rows"] if r["bench"] == "search"]
    assert {r["set"] for r in hybrid} == {"GS-T", "GS-K"} and all(r["rerank"] == "on" for r in hybrid)
    assert all(r["target_ms"] == 1200 and r["reranked"] == r["n"] for r in hybrid)
    (page2,) = [r for r in report["rows"] if r["bench"] == "page2"]
    assert page2["rerank"] == "off" and page2["target_ms"] == 100
    assert report["config"]["deployed_rerank"] == "on" and report["config"]["release"] == "sha256-test"
    assert report["voyage"]["rerank"]["passes"] == [
        {"concurrency": 1, "pages": n, "reranked": n, "skipped": dict.fromkeys(vmbench.SKIP_REASONS, 0),
         "deadline_or_error": 0}
    ]  # fmt: skip


def test_a_page_with_rerank_skipped_is_not_reranked_with_its_reason_and_left_out_of_the_percentiles() -> None:
    run = _drive(RR, Service({"query 0": "budget", "query 1": "unavailable", "headline words 0": "quota"}))
    report = vmbench.build_report(run, RR, generated_at="2027-01-02T00:00:00Z")
    rows = {r["set"]: r for r in report["rows"] if r["bench"] == "search"}
    assert rows["GS-T"]["outcomes"]["not-reranked"] == 2 and rows["GS-T"]["n"] == 1
    assert rows["GS-T"]["not_reranked"] == {"budget": 1, "quota": 0, "unavailable": 1}
    assert rows["GS-K"]["not_reranked"]["quota"] == 1 and rows["GS-K"]["reranked"] == 1
    (leg,) = report["voyage"]["rerank"]["passes"]
    assert leg["skipped"] == {"budget": 1, "quota": 1, "unavailable": 1} and leg["deadline_or_error"] == 1


def _reranked(p95: float, concurrency: int = 1, set_: str = "GS-T") -> list[Sample]:
    return _samples(("search", set_, "hybrid", "warm-rerank", str(concurrency), "loopback"), [p95] * 20)


@pytest.mark.parametrize(("p95", "breach"), [(1150.0, False), (1250.0, True)])
def test_a_reranked_hybrid_row_is_held_to_1200_not_800(p95: float, breach: bool) -> None:
    run = Run(samples=_reranked(p95))
    (row,) = vmbench.build_report(run, RR, generated_at="2027-01-02T00:00:00Z")["rows"]
    assert row["target_ms"] == 1200 and row["rerank"] == "on" and row["breach"] is breach


def test_the_derived_rerank_estimate_subtracts_the_baseline_at_the_same_concurrency() -> None:
    def base(c: int, p95: float) -> dict[str, Any]:
        return {"bench": "search", "set": "GS-T", "mode": "hybrid", "pass": "warm-2", "concurrency": c,
                "via": "loopback", "p95_ms": p95}  # fmt: skip

    baseline = {"generated_at": "2027-01-01T17:30:09Z", "rows": [base(1, 500.0), base(4, 1700.0)]}
    plan = Plan(RR.queries, rerank="on", name=vmbench.RERANK_ROWS, passes=(4,), voyage_cap_usd=0.3, baseline=baseline)
    report = vmbench.build_report(Run(samples=_reranked(1900.0, 4)), plan, generated_at="2027-01-02T00:00:00Z")
    (derived,) = report["voyage"]["rerank"]["derived"]
    assert derived == {"set": "GS-T", "concurrency": 4, "p95_ms": 1900.0, "baseline_p95_ms": 1700.0,
                       "delta_p95_ms": 200.0}  # fmt: skip
    rerank = report["voyage"]["rerank"]
    assert rerank["method"].startswith("derived") and rerank["in_process"]["p95_ms"] == 156.1
    assert report["config"]["stands"] == vmbench.STANDS


def test_the_cap_refuses_the_pass_that_would_cross_it_and_every_later_one_and_the_report_stays_valid() -> None:
    queries = RR.of("GS-T", "GS-K")
    warm = vmbench.pass_bound(queries, reranked=False, window=RR.rerank_window).usd
    cap = 4 * warm + 1e-6  # room for the four warm-ups, not for the measured pass
    service = Service()
    plan = Plan(RR.queries, rerank="on", name=vmbench.RERANK_ROWS, passes=(1,), voyage_cap_usd=cap, baseline=BASE)
    run = _drive(plan, service)
    assert run.refused_by_cap == "warm-rerank c1"
    assert not any(dict(r.url.params).get("retrieval") == "hybrid" for r in service.requests)
    report = vmbench.build_report(run, plan, generated_at="2027-01-02T00:00:00Z")
    assert vmbench.validate(report) == [] and report["config"]["refused_by_cap"] == "warm-rerank c1"
    assert report["config"]["bound_sum_usd"] <= cap + 4e-6  # each pass bound rounded up to a micro-dollar
    assert all(p.get("start") and p.get("end") for p in report["config"]["pass_bounds"][:4])
    # a cap below the first warm-up refuses every pass: nothing is searched
    none = Plan(RR.queries, rerank="on", name=vmbench.RERANK_ROWS, passes=(1,), voyage_cap_usd=warm / 2, baseline=BASE)
    service = Service()
    run = _drive(none, service)
    assert run.refused_by_cap == "warmup-1 c1" and all(p["refused_by_cap"] for p in run.passes)
    assert [r.url.path for r in service.requests] == ["/healthz"]


def test_a_run_past_rerank_daily_is_refused_before_it_starts() -> None:
    plan = Plan(RR.queries, rerank="on", name=vmbench.RERANK_ROWS, passes=(1, 4), voyage_cap_usd=0.6, baseline=BASE)
    pages = 2 * len(RR.of("GS-T", "GS-K"))
    with pytest.raises(vmbench.DailyAllowanceError, match="rerank_daily"):
        _drive(plan, NoRequests(), daily=pages - 1)  # type: ignore[arg-type]
    assert vmbench.bench_rerank_daily() < 2 * 520  # config/quotas.toml [plan.bench]: c1 and c4 take two UTC dates


def test_the_bound_covers_2027_01_02s_measured_rerank_tokens() -> None:
    """100 GS-T calls reranked 1,072,209 tokens on es-vm (docs/build/reports/live/M4c.7c/rerank-timing-2027-01-02.json,
    a frozen reading). Which 100 is not recorded, so 100 x the mean bound of GS-T's 120 dev and test items stands in."""
    from es_eval import golden

    items = golden.read_golden_file(majorreplay.REPORT_DIR.parent / "golden" / "gs-t.jsonl").items
    gs_t = sorted((i for i in items if i["split"] in ("dev", "test")), key=lambda i: str(i["item_id"]))[:120]
    queries = [Query("GS-T", str(i["item_id"]), str(i["text"])) for i in gs_t]
    bound = vmbench.pass_bound(queries, reranked=True, window=50)
    assert 100 * bound.rerank_tokens / len(queries) >= 1_072_209


def test_the_report_holds_no_run_of_prose_the_eval_text_lint_refuses() -> None:
    def strings(value: Any) -> list[str]:
        if isinstance(value, dict):
            return [s for child in value.values() for s in strings(child)]
        if isinstance(value, list):
            return [s for child in value for s in strings(child)]
        return [value] if isinstance(value, str) else []

    report = vmbench.build_report(Run(samples=_reranked(900.0)), RR, generated_at="2027-01-02T00:00:00Z")
    assert report["config"]["stands"]
    assert [s for s in strings(report) if is_prose(s)] == []


def test_validate_holds_the_rerank_rows_fields() -> None:
    report = vmbench.build_report(_drive(RR), RR, generated_at="2027-01-02T00:00:00Z")
    assert vmbench.validate(report) == []
    broken = copy.deepcopy(report)
    del broken["rows"][0]["rerank"]
    assert "row 0: rerank None, reranked 3" in vmbench.validate(broken)
    broken = copy.deepcopy(report)
    next(r for r in broken["rows"] if r["rerank"] == "on")["target_ms"] = 800
    assert any("target is 1200" in p for p in vmbench.validate(broken))
    broken = copy.deepcopy(report)
    broken["config"]["voyage_cap_usd"] = 0.0001
    assert "config: the bounds of the passes run exceed the cap" in vmbench.validate(broken)
    broken = copy.deepcopy(report)
    del broken["voyage"]["rerank"]["passes"]
    assert "voyage: rerank-rows without the rerank leg's passes" in vmbench.validate(broken)
