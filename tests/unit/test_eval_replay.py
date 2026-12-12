"""``eval-replay``'s pure parts, tier 1 with no network (spec Part 10 §10.12; REQ-D3-21, REQ-D3-22, REQ-D3-24; M1.10):
the comparator against planted regressions and an improvement, the plan proxy against a planted plan change, the
filter invariant against a planted dropped filter, the cold-cache rule, the cache key and the slice's records.

``baseline.json`` and ``plans.json`` are evaluation artifacts: the tests below read their shape and that they belong
to the committed slice and recordings, never a metric value (BM-TEST-01)."""

from __future__ import annotations

import copy
import json
import re
import socket
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from es_eval import recordings, replay, searchruns

from tests.fakes.voyage import FakeVoyage, UnrecordedCallError, rerank_replay_key
from tests.support import netguard
from tests.support.pins import REPO_ROOT


def _metrics(t: dict[str, float], k: dict[str, float], moved: Sequence[str] = ()) -> dict[str, Any]:
    """Metrics as ``query_metrics`` writes them; ``moved`` queries carry another ranked list."""
    ranked = {q: replay.ranked_digest(["b", "a"] if q in moved else ["a", "b"]) for q in [*t, *k]}
    return {"gs_t": {"mean": sum(t.values()) / len(t), "per_query": t},
            "gs_k": {"mean": sum(k.values()) / len(k), "per_query": k}, "ranked_ids": ranked}  # fmt: skip


BASE = _metrics({"t1": 0.8, "t2": 0.6, "t3": 0.4}, {"k1": 1.0, "k2": 0.5, "k3": 1.0})


def test_an_identical_run_passes_with_no_annotation() -> None:
    result = replay.compare(BASE, copy.deepcopy(BASE))
    assert result.passed and not result.annotations


def test_a_mean_ndcg_drop_past_one_hundredth_fails() -> None:
    run = _metrics({"t1": 0.78, "t2": 0.58, "t3": 0.39}, {"k1": 1.0, "k2": 0.5, "k3": 1.0})  # mean -0.0167
    result = replay.compare(BASE, run)
    assert not result.passed and any("mean nDCG@10 dropped" in f for f in result.failures)


def test_a_drop_within_the_tolerance_passes() -> None:
    run = _metrics({"t1": 0.79, "t2": 0.6, "t3": 0.4}, {"k1": 1.0, "k2": 0.5, "k3": 1.0})  # mean -0.0033
    assert replay.compare(BASE, run).passed


def test_one_query_losing_two_tenths_fails_even_when_the_mean_holds() -> None:
    run = _metrics({"t1": 0.6, "t2": 0.7, "t3": 0.5}, {"k1": 1.0, "k2": 0.5, "k3": 1.0})  # t1 -0.2, mean unchanged
    result = replay.compare(BASE, run)
    assert result.failures == ["t1 lost 0.2000 nDCG@10 (0.8000 -> 0.6000)"]


def test_a_gs_k_mrr_drop_fails() -> None:
    run = _metrics({"t1": 0.8, "t2": 0.6, "t3": 0.4}, {"k1": 0.5, "k2": 0.5, "k3": 1.0})
    assert any("GS-K MRR@10 dropped" in f for f in replay.compare(BASE, run).failures)


def test_an_improvement_passes_with_an_annotation() -> None:
    run = _metrics({"t1": 0.9, "t2": 0.6, "t3": 0.4}, {"k1": 1.0, "k2": 1.0, "k3": 1.0})
    result = replay.compare(BASE, run)
    assert result.passed
    assert any("mean nDCG@10 improved" in a for a in result.annotations)
    assert any("GS-K MRR@10 improved" in a for a in result.annotations)


def test_a_gs_k_query_losing_two_tenths_fails_even_when_the_mean_holds() -> None:
    run = _metrics({"t1": 0.8, "t2": 0.6, "t3": 0.4}, {"k1": 0.5, "k2": 1.0, "k3": 1.0})  # k1 -0.5, k2 +0.5
    assert "k1 lost 0.5000 MRR@10 (1.0000 -> 0.5000)" in replay.compare(BASE, run).failures


def test_a_changed_order_with_no_metric_change_fails() -> None:
    """REQ-D3-21: a changed RRF tie-break reorders the fused tail past the rerank window, so no metric moves; the
    ranked ids do."""
    run = _metrics({"t1": 0.8, "t2": 0.6, "t3": 0.4}, {"k1": 1.0, "k2": 0.5, "k3": 1.0}, moved=["t2"])
    result = replay.compare(BASE, run)
    assert not result.passed
    assert result.failures[0].startswith("the ranked ids changed on 1 query (e.g. t2) with no metric improvement")


def test_a_changed_order_that_improves_passes_with_an_annotation() -> None:
    run = _metrics({"t1": 0.9, "t2": 0.6, "t3": 0.4}, {"k1": 1.0, "k2": 0.5, "k3": 1.0}, moved=["t1", "k2"])
    result = replay.compare(BASE, run)
    assert result.passed
    assert "the ranked ids changed on 2 queries (e.g. k2)" in result.annotations


def test_a_changed_order_within_the_tolerance_but_lower_fails() -> None:
    run = _metrics({"t1": 0.79, "t2": 0.6, "t3": 0.4}, {"k1": 1.0, "k2": 0.5, "k3": 1.0}, moved=["t1"])
    assert not replay.compare(BASE, run).passed


def test_the_ranked_digest_reads_the_whole_order() -> None:
    sixty = [f"u{i}" for i in range(60)]
    swapped_tail = [*sixty[:50], sixty[51], sixty[50], *sixty[52:]]  # a tie broken the other way past the window
    assert replay.ranked_digest(sixty) == replay.ranked_digest(list(sixty))
    assert replay.ranked_digest(sixty) != replay.ranked_digest(swapped_tail)
    assert replay.ranked_digest(sixty) != replay.ranked_digest(sixty[:59])
    assert len(replay.ranked_digest(sixty)) == 16


def test_query_metrics_digest_every_query_s_ranking() -> None:
    ranked = {"t1": ["a", "b"], "k1": ["b", "a"]}
    out = replay.query_metrics(ranked, {"t1": {"a": 2}}, {"k1": ["a"]})
    assert out["ranked_ids"] == {"k1": replay.ranked_digest(["b", "a"]), "t1": replay.ranked_digest(["a", "b"])}
    assert out["gs_k"]["per_query"] == {"k1": 0.5}


def test_a_changed_query_set_fails() -> None:
    run = copy.deepcopy(BASE)
    run["gs_k"]["per_query"]["k4"] = 1.0
    assert not replay.compare(BASE, run).passed


def _explain(nodes: Sequence[tuple[str, str | None]], hit: int, read: int) -> list[dict[str, Any]]:
    """A nested EXPLAIN JSON: each node the parent of the next."""
    plan: dict[str, Any] | None = None
    for node_type, index in reversed(nodes):
        node: dict[str, Any] = {"Node Type": node_type, "Plans": [plan] if plan else []}
        if index:
            node["Index Name"] = index
        plan = node
    assert plan is not None
    plan.update({"Shared Hit Blocks": hit, "Shared Read Blocks": read})
    return [{"Plan": plan, "Planning": {"Shared Hit Blocks": 999}}]


GIN = [("Limit", None), ("Sort", None), ("Bitmap Heap Scan", None), ("Bitmap Index Scan", "search_text_tsv")]
SEQ = [("Limit", None), ("Sort", None), ("Seq Scan", None)]


def test_plan_shape_reads_node_types_in_pre_order_and_buffers_without_planning() -> None:
    shape = replay.plan_shape(_explain(GIN, 30, 10))
    assert shape == {"nodes": ["Limit", "Sort", "Bitmap Heap Scan", "Bitmap Index Scan on search_text_tsv"],
                     "shared_buffers": 40}  # fmt: skip


def test_a_dropped_gin_index_fails_the_plan_check() -> None:
    recorded = {"q": [replay.plan_shape(_explain(GIN, 40, 0))]}
    dropped = {"q": [replay.plan_shape(_explain(SEQ, 40, 0))]}
    assert replay.compare_plans(recorded, recorded) == []
    failures = replay.compare_plans(recorded, dropped)
    assert len(failures) == 1 and "Seq Scan" in failures[0]


def test_shared_buffers_within_a_quarter_pass_and_beyond_fail() -> None:
    recorded = {"q": [replay.plan_shape(_explain(GIN, 100, 0))]}
    assert replay.compare_plans(recorded, {"q": [replay.plan_shape(_explain(GIN, 60, 65))]}) == []  # 125
    over = replay.compare_plans(recorded, {"q": [replay.plan_shape(_explain(GIN, 126, 0))]})
    assert len(over) == 1 and "shared buffers" in over[0]


def test_a_missing_statement_or_query_fails_the_plan_check() -> None:
    one = replay.plan_shape(_explain(GIN, 10, 0))
    assert replay.compare_plans({"q": [one, one]}, {"q": [one]})
    assert replay.compare_plans({"q": [one]}, {"r": [one]})


NOW = datetime(2026, 11, 20, tzinfo=UTC)  # synthetic: a fixture instant, not a recorded event


def test_the_filter_invariant_flags_a_dropped_filter() -> None:
    a, b = uuid4(), uuid4()
    rows = [(uuid4(), a, NOW), (uuid4(), b, NOW)]
    assert replay.filter_violations(replay.Filter("ok", sources=(a, b)), rows) == []
    assert len(replay.filter_violations(replay.Filter("sources", sources=(a,)), rows)) == 1
    assert len(replay.filter_violations(replay.Filter("exclude", exclude_sources=(b,)), rows)) == 1
    dates = replay.Filter("dates", published_after=NOW + timedelta(hours=1), published_before=NOW + timedelta(days=1))
    assert len(replay.filter_violations(dates, rows)) == 2
    assert replay.filter_violations(replay.Filter("upper", published_before=NOW), rows)  # the bound is exclusive


INVARIANTS: dict[str, dict[str, Any]] = {
    "filters": {"violations": [], "results_checked": 40, "degraded": 0},
    "teaser_only": {"teaser_only": 3, "violations": 0},
    "suppression": {"removed": 2, "ranked_after": [], "degraded": 0},
}


def test_held_and_exercised_invariants_pass() -> None:
    assert replay.invariant_failures(INVARIANTS) == []


@pytest.mark.parametrize(
    ("part", "field", "value", "expect"),
    [
        ("filters", "violations", ["q sources: d from outlet o, outside the sources filter"], "outside the sources"),
        ("filters", "results_checked", 0, "filter invariant not exercised"),
        ("filters", "degraded", 1, "filter invariant not exercised"),
        ("teaser_only", "violations", 1, "teaser-only documents with body tokens"),
        ("teaser_only", "teaser_only", 0, "teaser-only invariant not exercised"),
        ("suppression", "ranked_after", ["u1"], "suppressed documents still ranked"),
        ("suppression", "removed", 0, "suppression invariant not exercised"),
        ("suppression", "degraded", 2, "suppression invariant not exercised"),
    ],
)
def test_a_broken_or_vacuous_invariant_fails(part: str, field: str, value: Any, expect: str) -> None:
    invariants = copy.deepcopy(INVARIANTS)
    invariants[part][field] = value
    failures = replay.invariant_failures(invariants)
    assert len(failures) == 1 and expect in failures[0]


def test_the_date_filter_spans_two_whole_days_around_the_median() -> None:
    lo, hi = replay.window_bounds([NOW, NOW + timedelta(days=5, hours=3), NOW - timedelta(days=9)])
    assert (lo, hi) == (NOW - timedelta(days=1), NOW + timedelta(days=1))


@pytest.mark.parametrize(
    ("event", "ref", "hit", "action"),
    [
        ("pull_request", "refs/pull/7/merge", True, "measure"),
        ("pull_request", "refs/pull/7/merge", False, "cold"),
        ("schedule", "refs/heads/main", False, "materialize"),
        ("workflow_dispatch", "refs/heads/main", False, "materialize"),
        ("workflow_dispatch", "refs/heads/feature", False, "cold"),
        ("schedule", "refs/heads/main", True, "measure"),
    ],
)
def test_the_cold_cache_rule(event: str, ref: str, hit: bool, action: str) -> None:
    """Only the job on main materializes (and so writes the cache); a cold pull request is "not run, cold cache"."""
    assert replay.decide(event, ref, hit) == action


def test_the_decide_step_writes_its_action_and_says_not_run_on_a_cold_cache(
    tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from es_eval import cli

    out = tmp_path / "out"
    argv = ["replay", "decide", "--event", "pull_request", "--ref", "refs/pull/1/merge", "--cache-hit", ""]
    assert cli.main([*argv, "--github-output", str(out)]) == 0
    assert "not run, cold cache" in capsys.readouterr().out
    assert out.read_text(encoding="utf-8") == "action=cold\n"


def test_the_cache_key_names_the_manifest_the_extractor_and_the_month() -> None:
    key = replay.cache_key("ab" * 32, "trafilatura-2.0.0/default-v1", "2026-12")
    assert key == "eval-replay-abababababababab-trafilatura-2.0.0-default-v1-2026-12"
    assert replay.cache_key("ab" * 32, "trafilatura-2.0.0/default-v1", "2027-01") != key
    with pytest.raises(ValueError, match="YYYY-MM"):
        replay.cache_key("ab" * 32, "v", "2026-12-11")


def _row(url_key: str, warc: str, offset: int) -> dict[str, Any]:
    return {"url_key": url_key, "warc": warc, "offset": offset, "length": 10, "payload_sha256": "0" * 64}


W1 = "crawl-data/CC-NEWS/2026/11/CC-NEWS-20261120074041-00014.warc.gz"
W2 = "crawl-data/CC-NEWS/2026/11/CC-NEWS-20261110000000-00001.warc.gz"


def test_slice_entries_group_by_file_in_offset_order_and_refuse_a_missing_row() -> None:
    sliced = {"documents": {"pool": ["a.example/1", "b.example/2"], "distractor": ["c.example/3"]}}
    rows = [_row("a.example/1", W1, 500), _row("x.example/9", W1, 1), _row("b.example/2", W1, 100),
            _row("c.example/3", W2, 7)]  # fmt: skip
    entries = replay.slice_entries(sliced, rows)
    assert list(entries) == [W2, W1]
    assert [e.offset for e in entries[W1]] == [100, 500]
    with pytest.raises(ValueError, match="no manifest row"):
        replay.slice_entries(sliced, rows[:2])


def test_the_committed_slice_resolves_to_manifest_records_within_the_limit() -> None:
    sliced, header, entries = replay._slice_and_rows()
    assert sum(len(v) for v in entries.values()) == sliced["counts"]["total"] <= recordings.MAX_DOCUMENTS
    assert header["extraction_vid"]


def test_the_plan_queries_are_ten_of_the_slice_of_each_shape() -> None:
    sliced = json.loads(recordings.SLICE.read_text(encoding="utf-8"))
    chosen = replay.plan_query_ids(sliced)
    assert len(chosen) == replay.PLAN_QUERIES == len(set(chosen))
    modes = {r["item_id"]: r["mode"] for r in sliced["gs_k"]}
    assert sum(q.startswith("gs-t-") for q in chosen) == 4
    assert sorted(modes[q] for q in chosen if q in modes) == ["headline"] * 3 + ["rare-keywords"] * 3


def test_the_baseline_and_plans_belong_to_the_committed_slice_and_recordings() -> None:
    """Shape and provenance only (evaluation artifacts; no metric value is pinned): rewritten in the pull request that
    changes the slice, the recordings or the ranking (§10.12 "Compare")."""
    sliced = json.loads(recordings.SLICE.read_text(encoding="utf-8"))
    baseline = json.loads(replay.BASELINE.read_text(encoding="utf-8"))
    plans = json.loads(replay.PLANS.read_text(encoding="utf-8"))
    for body in (baseline, plans):
        assert body["slice_sha256"] == searchruns.file_sha256(recordings.SLICE)
        assert body["recordings"] == {"vectors_sha256": searchruns.file_sha256(recordings.VECTORS),
                                      "rerank_sha256": searchruns.file_sha256(recordings.RERANK)}  # fmt: skip
        cited = re.findall(r"eval/reports/[\w./-]+", body["reason"])
        assert cited and all((REPO_ROOT / c).is_file() for c in cited)  # the update rule's citation (ADR-039)
    assert set(baseline["gs_t"]["per_query"]) == {r["item_id"] for r in sliced["gs_t"]}
    assert set(baseline["gs_k"]["per_query"]) == {r["item_id"] for r in sliced["gs_k"]}
    assert set(baseline["ranked_ids"]) == {r["item_id"] for r in [*sliced["gs_t"], *sliced["gs_k"]]}
    assert set(plans["queries"]) == set(replay.plan_query_ids(sliced))
    assert all(s["nodes"] and s["shared_buffers"] > 0 for shapes in plans["queries"].values() for s in shapes)


def test_replay_mode_fails_and_notes_an_unrecorded_rerank_pair() -> None:
    fake = FakeVoyage(mode="replay", scores={rerank_replay_key("m", "q", "known"): 0.25})
    assert fake.rerank("q", ["known"], model="m").scores == (0.25,)
    with pytest.raises(UnrecordedCallError):
        fake.rerank("q", ["known", "other"], model="m")
    assert fake.misses == [rerank_replay_key("m", "q", "other")]
    with pytest.raises(UnrecordedCallError):
        fake.embed(["no vector"], model="m", input_type="query", output_dimension=1024, output_dtype="float")
    assert len(fake.misses) == 2


def test_the_measure_step_blocks_egress_before_anything_else(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-D3-22: ``replay run`` installs the process-wide socket guard first (here a sentinel stands in for it)."""
    from es_eval import cli

    class Blocked(Exception):
        pass

    def sentinel() -> None:
        raise Blocked

    monkeypatch.setattr(netguard, "block_process_egress", sentinel)
    with pytest.raises(Blocked):
        cli.main(["replay", "run", "--dsn", "postgresql://es_owner@db.example:5432/x"])


def test_the_process_guard_refuses_a_remote_address_and_admits_loopback() -> None:
    with pytest.MonkeyPatch.context() as mp:
        guard = netguard._Guard()  # the guard block_process_egress installs, here undone at the end
        guard.install(mp)
        sock = socket.socket()
        try:
            with pytest.raises(netguard.SocketBlockedError):
                sock.connect(("192.0.2.1", 443))
            assert netguard.is_loopback_host("127.0.0.1")
        finally:
            sock.close()


def test_a_uuid_round_trips_in_the_filter_rows() -> None:
    document = UUID(int=1)
    assert replay.filter_violations(replay.Filter("x", exclude_sources=(document,)), [(uuid4(), document, NOW)])


_EGRESS = """
import socket
from tests.support.netguard import SocketBlockedError, block_process_egress

block_process_egress()
try:
    socket.create_connection(("192.0.2.1", 443), timeout=1)
except SocketBlockedError:
    print("blocked")
"""


def test_block_process_egress_blocks_a_fresh_process_for_good() -> None:
    """REQ-D3-22: the guard `replay run` installs first holds for the whole process, outside pytest (a fresh
    interpreter, so the session's own guard is not what refuses)."""
    out = subprocess.run([sys.executable, "-c", _EGRESS], cwd=REPO_ROOT, capture_output=True, text=True, check=True,
                         timeout=60)  # fmt: skip
    assert out.stdout.strip() == "blocked", out.stderr


def test_the_summary_goes_to_the_step_summary_and_annotations_only_when_asked(
    tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from es_eval import replay_run

    report = {"failures": ["q lost 0.5000 MRR@10"], "annotations": ["note"], "search_s": 1, "measure_s": 2,
              "ingest": {"files": 1, "embed_jobs": 1, "ingest_s": 1, "embed_s": 1}, "passes": {}}  # fmt: skip
    replay_run.summarize(report)
    assert "::error" not in capsys.readouterr().out
    summary = tmp_path / "summary.md"
    replay_run.summarize(report, annotate=True, summary=summary)
    out = capsys.readouterr().out
    assert "::error title=eval-replay::q lost 0.5000 MRR@10" in out and "::notice title=eval-replay::note" in out
    assert summary.read_text(encoding="utf-8").startswith("eval-replay: FAIL\n")
