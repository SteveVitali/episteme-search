"""``eval-replay``'s pure parts, tier 1 with no network (spec Part 10 §10.12; REQ-D3-21, REQ-D3-22, REQ-D3-24; M1.10):
the comparator against planted regressions and an improvement, the plan proxy against a planted plan change, the
filter invariant against a planted dropped filter, the cold-cache rule, the cache key and the slice's records.

``baseline.json`` and ``plans.json`` are evaluation artifacts: the tests below read their shape and that they belong
to the committed slice and recordings, never a metric value (BM-TEST-01)."""

from __future__ import annotations

import copy
import itertools
import json
import random
import re
import socket
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from es_eval import recordings, replay, searchruns

from es.clock import FakeClock
from es.ops.copy_cache import MAX_AGE, CopyCache
from es.sources.ccnews.client import CcNewsClient, TokenBucket
from es.sources.ccnews.locator import LocatorEntry, LocatorMismatchError
from es.sources.ccnews.reader import UnexpectedResponseError
from tests.fakes.voyage import FakeVoyage, UnrecordedCallError, rerank_replay_key
from tests.support import netguard
from tests.support.pins import REPO_ROOT
from tests.support.warcgen import FILES, MANIFEST
from tests.support.warcgen import FIXTURES as FIXTURES_DIR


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


# ---- M1.10a (ADR-040): the resumable materialization, tier 1 with no network -----------------------------------------
# A synthetic slice of real WARC records (the committed fixture archive's `mixed.warc.gz`, served by an
# `httpx.MockTransport`), a temporary copy cache on a fake clock, and a fake monotonic clock for the deadline.


def _fixture_entries() -> tuple[bytes, list[LocatorEntry]]:
    records = json.loads((FIXTURES_DIR / MANIFEST).read_text())["files"]["warc/mixed.warc.gz"]["records"]
    data = (FIXTURES_DIR / "warc" / "mixed.warc.gz").read_bytes()
    path = FILES["mixed.warc.gz"]
    entries = [LocatorEntry(path, r["offset"], r["length"], r["payload_sha256"]) for r in records
               if r["type"] == "response"][:4]  # fmt: skip
    return data, entries


def _seeded() -> random.Random:
    return random.Random(11)  # noqa: S311 -- backoff jitter, seeded so the timings are the same every run


def _member(data: bytes, entry: LocatorEntry) -> bytes:
    return data[entry.offset : entry.offset + entry.length]


T0 = datetime(2026, 12, 14, 17, 0, tzinfo=UTC)  # synthetic instant for the copy cache's fetch times


class Archive:
    """A scripted archive on one fake clock. ``script`` is the status of each request in turn (206 serves the requested
    range); past its end every request is served. Every sleep (the bucket's, the backoff's) advances the clock."""

    def __init__(self, data: bytes, script: Sequence[int] = ()) -> None:
        self.data, self.script = data, list(script)
        self.clock = FakeClock(T0)
        self.requests: list[tuple[float, str]] = []  # (start time, Range)
        self.acquired = 0
        self.sleeps: list[tuple[float, bool]] = []  # backoff sleeps: (seconds asked, raised)

    @property
    def t(self) -> float:
        return (self.clock.now() - T0).total_seconds()

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.clock.advance(timedelta(seconds=seconds))

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((self.t, request.headers["Range"]))
        status = self.script.pop(0) if self.script else 206
        if status != 206:
            return httpx.Response(status)
        first, last = (int(x) for x in request.headers["Range"].removeprefix("bytes=").split("-"))
        return httpx.Response(206, content=self.data[first : last + 1])

    def client(self, deadline: replay.Deadline) -> CcNewsClient:
        archive = self

        class CountingBucket(TokenBucket):  # the host bucket's stand-in: every request takes one of its tokens
            def acquire(self) -> None:
                archive.acquired += 1
                super().acquire()

        http = httpx.Client(transport=httpx.MockTransport(self.handler), base_url="https://data.commoncrawl.org")
        bucket = replay.DeadlineBucket(CountingBucket(3.0, clock=self.clock, sleep=self.sleep), deadline)
        rng = random.Random(7)  # noqa: S311 -- backoff jitter, not a secret
        return CcNewsClient(http, bucket=bucket, sleep=deadline_sleeper_spy(self, deadline), rng=rng)


def deadline_sleeper_spy(archive: Archive, deadline: replay.Deadline) -> Any:
    bound = replay.deadline_sleeper(deadline, archive.sleep)

    def sleeper(seconds: float) -> None:
        try:
            bound(seconds)
        except replay.DeadlineReachedError:
            archive.sleeps.append((seconds, True))
            raise
        archive.sleeps.append((seconds, False))

    return sleeper


def test_the_status_counts_only_cached_unexpired_verified_records(tmp_path: Any) -> None:
    """AC-1: absent, expired, digest-mismatched and torn-metadata records each count as missing; a full cache reads
    complete; the total is the slice's."""
    data, entries = _fixture_entries()
    clock = FakeClock(T0)
    cache = CopyCache(tmp_path / "c", clock)
    empty = replay.slice_status(cache, entries)
    assert (empty.have, empty.total, empty.complete) == (0, len(entries), False)
    assert empty.missing == tuple(entries) and empty.line == f"materializing: 0 of {len(entries)}"
    cache.put(entries[0].key, _member(data, entries[0]))
    clock.advance(MAX_AGE)  # entries[0] is now 97 days old: expired
    for entry in entries[1:]:
        cache.put(entry.key, _member(data, entry))
    full_but_one = replay.slice_status(cache, entries)
    assert full_but_one.missing == (entries[0],)
    cache.put(entries[0].key, _member(data, entries[0]))  # fetched again
    full = replay.slice_status(cache, entries)
    assert full.complete and full.have == full.total == len(entries)
    assert full.line == f"complete: {len(entries)} of {len(entries)}"
    cache.put(entries[1].key, _member(data, entries[2]))  # the bytes match their record, not the manifest's digest
    (tmp_path / "c" / f"{entries[2].key}.json").write_text('{"fetched_at": "2026-12', encoding="utf-8")  # torn
    (tmp_path / "c" / f"{entries[3].key}.bin").unlink()  # the record without its data
    status = replay.slice_status(cache, entries)
    assert status.missing == (entries[1], entries[2], entries[3]) and status.have == 1
    assert cache.entry(entries[2].key) is None  # a torn record reads as absent, never an exception
    meta = tmp_path / "c" / f"{entries[0].key}.json"
    meta.write_text(meta.read_text().replace("+00:00", ""), encoding="utf-8")  # a naive time: no comparable age
    assert cache.entry(entries[0].key) is None and replay.slice_status(cache, entries[:1]).have == 0
    (tmp_path / "c" / f"{entries[0].key}.json").unlink()
    (tmp_path / "c" / f"{entries[0].key}.json").mkdir()  # not a file
    assert cache.entry(entries[0].key) is None
    (tmp_path / "c" / f"{entries[0].key}.json").rmdir()
    cache.put(entries[0].key, _member(data, entries[0]))
    slice_total = replay.slice_status(cache, entries[:2])
    assert slice_total.total == 2  # the total is the slice's count, never a literal


def test_a_throttled_record_is_begun_again_and_fetched_through_the_host_bucket(tmp_path: Any) -> None:
    """AC-2: a chain the client ends (8 tries of 503) is begun again at the same rate and policy and the record is
    fetched; requests are sequential, in the slice's order, each through the bucket and at most 3 a second."""
    data, entries = _fixture_entries()
    archive = Archive(data, [206] + [503] * 8 + [503, 206])
    deadline = replay.Deadline(10_000.0, archive.now)
    cache = CopyCache(tmp_path / "c", FakeClock(T0))
    wait = deadline_sleeper_spy(archive, deadline)
    result = replay.fetch_missing(archive.client(deadline), cache, entries[:3], deadline, sleep=wait, rng=_seeded())
    assert result == replay.FetchResult(fetched=3, restarts=1, stopped=None)
    assert replay.slice_status(cache, entries[:3]).complete
    ranges = [r for _t, r in archive.requests]
    want = [f"bytes={e.offset}-{e.offset + e.length - 1}" for e in entries[:3]]
    assert ranges == [want[0]] + [want[1]] * 10 + [want[2]]  # one record at a time, never ahead of its turn
    assert archive.acquired == len(archive.requests)  # every request took a token from the host bucket
    times = [t for t, _r in archive.requests]
    assert all(b - a >= 1 / 3 - 1e-6 for a, b in itertools.pairwise(times))  # §4.3: at most 3 a second
    backoff = [s for s, _raised in archive.sleeps]
    # 7 waits inside the ended chain, the wait its 9th try would have had before the new chain, 1 inside the new one.
    assert len(backoff) == 7 + 1 + 1
    assert all(s <= min(300.0, 2.0 * 2**i) for i, s in enumerate(backoff[:7]))
    assert backoff[7] <= 256.0 and backoff[8] <= 2.0
    assert times[1] - times[0] >= 1 / 3 - 1e-6 and times[9] - times[8] >= backoff[7] - 1e-6  # the new chain waited


def test_a_run_still_throttled_at_its_deadline_stops_inside_a_backoff_and_keeps_what_it_fetched(tmp_path: Any) -> None:
    """AC-2: the deadline binds mid-chain, during a backoff sleep; no request starts after it; the run ends before an
    injected hard stop with the records fetched before it kept."""
    data, entries = _fixture_entries()
    archive = Archive(data, [206] + [503] * 1000)
    deadline = replay.Deadline(30.0, archive.now)  # inside the first chain after the fetched record (seeded jitter)
    hard_stop = deadline.at + 240.0  # the deadline plus the slowest request the client can make (30 + 30 + 3 * 60 s)
    cache = CopyCache(tmp_path / "c", FakeClock(T0))
    wait = deadline_sleeper_spy(archive, deadline)
    result = replay.fetch_missing(archive.client(deadline), cache, entries, deadline, sleep=wait, rng=_seeded())
    assert result.stopped == "deadline" and result.fetched == 1
    assert archive.sleeps and archive.sleeps[-1][1]  # it was a backoff sleep that met the deadline
    assert (len(archive.requests) - 1) % 8 != 0  # mid-chain: the last chain had made fewer than its 8 tries
    assert all(t < deadline.at for t, _r in archive.requests)
    assert archive.t < hard_stop
    status = replay.slice_status(cache, entries)
    assert status.have == 1 and status.line == f"materializing: 1 of {len(entries)}"


def test_a_deadline_passed_while_waiting_for_a_token_starts_no_request(tmp_path: Any) -> None:
    data, entries = _fixture_entries()
    archive = Archive(data)
    deadline = replay.Deadline(0.5, archive.now)  # the bucket's wait for the second token ends at 1/3 s, the third 2/3
    result = replay.fetch_missing(archive.client(deadline), CopyCache(tmp_path / "c", FakeClock(T0)), entries,
                                  deadline, sleep=archive.sleep, rng=_seeded())  # fmt: skip
    assert result == replay.FetchResult(fetched=2, restarts=0, stopped="deadline")
    assert len(archive.requests) == 2 and all(t < deadline.at for t, _r in archive.requests)


class ShortBody(Archive):
    """Serves the first ``short`` ranged reads one byte short (the body broke: ``ReadInterruptedError``)."""

    def __init__(self, data: bytes, short: int) -> None:
        super().__init__(data)
        self.short = short

    def handler(self, request: httpx.Request) -> httpx.Response:
        response = super().handler(request)
        if self.short:
            self.short -= 1
            return httpx.Response(206, content=response.content[:-1])
        return response


def test_a_broken_body_read_is_begun_again_after_a_jittered_wait_bound_by_the_deadline(tmp_path: Any) -> None:
    data, entries = _fixture_entries()
    archive = ShortBody(data, short=1)
    deadline = replay.Deadline(10_000.0, archive.now)
    cache = CopyCache(tmp_path / "c", FakeClock(T0))
    result = replay.fetch_missing(
        archive.client(deadline), cache, entries[:1], deadline, sleep=archive.sleep, rng=_seeded()
    )
    assert result == replay.FetchResult(fetched=1, restarts=1, stopped=None)
    assert len(archive.requests) == 2 and archive.requests[1][0] > archive.requests[0][0]
    assert replay.slice_status(cache, entries[:1]).complete
    # The same wait, met by the deadline: the run stops, nothing more is requested.
    archive = ShortBody(data, short=1)
    deadline = replay.Deadline(0.001, archive.now)
    spied: list[float] = []

    def sleeper(seconds: float) -> None:
        spied.append(seconds)
        replay.deadline_sleeper(deadline, archive.sleep)(seconds)

    result = replay.fetch_missing(archive.client(replay.Deadline(10_000.0, archive.now)), cache, entries[1:2],
                                  deadline, sleep=sleeper, rng=_seeded())  # fmt: skip
    assert result == replay.FetchResult(fetched=0, restarts=1, stopped="deadline")
    assert len(spied) == 1 and 0.0 <= spied[0] <= 2.0 and len(archive.requests) == 1


@pytest.mark.parametrize(
    ("case", "error"),
    [("digest", LocatorMismatchError), ("404", UnexpectedResponseError), ("403", UnexpectedResponseError)],
)
def test_a_non_throttle_error_fails_the_fetch(tmp_path: Any, case: str, error: type[Exception]) -> None:
    """AC-2: a digest mismatch or another 4xx fails the step (raised); it is never retried as throttling."""
    data, entries = _fixture_entries()
    wanted = [entries[0], entries[1]]
    if case == "digest":
        wanted[1] = LocatorEntry(entries[1].path, entries[1].offset, entries[1].length, "0" * 64)
    archive = Archive(data, [206, int(case)] if case != "digest" else [])
    deadline = replay.Deadline(10_000.0, archive.now)
    cache = CopyCache(tmp_path / "c", FakeClock(T0))
    with pytest.raises(error):
        replay.fetch_missing(archive.client(deadline), cache, wanted, deadline, sleep=archive.sleep, rng=_seeded())
    assert len(archive.requests) == 2  # no retry of a 4xx; nothing more after the failure
    assert replay.slice_status(cache, wanted).have == 1  # the record verified before it is kept, the bad one is not


def test_the_materialize_command_fails_without_the_contact_url(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from es_eval import cli

    monkeypatch.delenv("ES_CCNEWS_CONTACT_URL", raising=False)
    with pytest.raises(SystemExit, match="ES_CCNEWS_CONTACT_URL is not set"):
        cli.main(["replay", "materialize", "--cache", str(tmp_path / "c")])


def test_the_materialize_command_exits_0_and_reports_materializing_when_the_deadline_stops_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-2: a run stopped by throttling at its deadline exits 0 and reports `materializing: k of N`; it built its
    client on the host bucket behind the deadline and the deadline-bound sleeper."""
    from es_eval import cli

    from es.sources.ccnews.client import CCNEWS_HOST, host_bucket
    from tests.support import known_item

    data, entries = _fixture_entries()
    archive = Archive(data, [206] + [503] * 1000)
    built: dict[str, Any] = {}

    def fake_client(**options: Any) -> CcNewsClient:
        built.update(options)
        http = httpx.Client(transport=httpx.MockTransport(archive.handler), base_url="https://data.commoncrawl.org")
        return CcNewsClient(http, **options)

    monkeypatch.setattr(known_item, "client_from_env", fake_client)
    monkeypatch.setattr(replay, "_flat_entries", lambda: entries)
    assert cli.main(["replay", "materialize", "--cache", str(tmp_path / "c"), "--deadline-s", "3"]) == 0
    out = capsys.readouterr().out
    assert f"materializing: 1 of {len(entries)}" in out and "stopped at the in-step deadline" in out
    assert isinstance(built["bucket"], replay.DeadlineBucket) and built["bucket"].bucket is host_bucket(CCNEWS_HOST)
    assert built["sleep"] is not None


# ---- decide and the outcomes (AC-5) -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "ref", "hit", "complete", "action"),
    [
        ("pull_request", "refs/pull/7/merge", True, True, "measure"),  # the month key, exact
        ("pull_request", "refs/pull/7/merge", False, False, "cold"),  # nothing, or main's partial copy
        ("pull_request", "refs/pull/7/merge", False, True, "cold"),  # a complete partial: still no exact hit
        ("pull_request", "refs/pull/7/merge", True, False, "cold"),
        ("schedule", "refs/heads/main", False, False, "materialize"),  # cold, or a partial copy restored
        ("workflow_dispatch", "refs/heads/main", False, False, "materialize"),
        ("schedule", "refs/heads/main", False, True, "measure"),  # a complete partial: measure, save the month key
        ("schedule", "refs/heads/main", True, True, "measure"),
        ("workflow_dispatch", "refs/heads/feature", False, True, "cold"),
    ],
)
def test_decide_over_event_ref_exact_hit_and_completeness(
    event: str, ref: str, hit: bool, complete: bool, action: str
) -> None:
    assert replay.decide(event, ref, hit, complete) == action


def test_the_status_step_writes_have_total_complete_and_grew_and_the_materializing_outcome(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from es_eval import cli

    data, entries = _fixture_entries()
    monkeypatch.setattr(replay, "_flat_entries", lambda: entries)
    cache_dir = tmp_path / "c"
    cache = CopyCache(cache_dir, FakeClock(T0))
    cache.put(entries[0].key, _member(data, entries[0]))
    out, summary = tmp_path / "out", tmp_path / "summary"
    assert cli.main(["replay", "status", "--cache", str(cache_dir), "--github-output", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == f"have=1\ntotal={len(entries)}\ncomplete=false\n"
    cache.put(entries[1].key, _member(data, entries[1]))
    argv = ["replay", "status", "--cache", str(cache_dir), "--github-output", str(out), "--since", "1", "--annotate",
            "--summary", str(summary)]  # fmt: skip
    assert cli.main(argv) == 0
    assert out.read_text(encoding="utf-8").endswith(f"have=2\ntotal={len(entries)}\ncomplete=false\ngrew=true\n")
    line = f"not run, materializing: 2 of {len(entries)} (1 fetched this run)"
    assert f"::notice title=eval-replay::{line}" in capsys.readouterr().out
    assert summary.read_text(encoding="utf-8") == f"eval-replay: **{line}**\n"
    assert "PASS" not in summary.read_text(encoding="utf-8")
    argv[argv.index("1")] = "2"
    assert cli.main(argv) == 0
    assert out.read_text(encoding="utf-8").endswith("grew=false\n")
    for entry in entries[2:]:
        cache.put(entry.key, _member(data, entry))
    summary.unlink()
    assert cli.main(argv) == 0
    assert out.read_text(encoding="utf-8").endswith(f"have={len(entries)}\ntotal={len(entries)}\ncomplete=true\n"
                                                    "grew=true\n")  # fmt: skip
    assert not summary.exists()  # complete: the measure reports the outcome


def test_the_decide_step_reads_the_status_s_completeness(tmp_path: Any) -> None:
    from es_eval import cli

    out = tmp_path / "out"
    argv = ["replay", "decide", "--event", "schedule", "--ref", "refs/heads/main", "--cache-hit", ""]
    assert cli.main([*argv, "--complete", "true", "--github-output", str(out)]) == 0
    assert cli.main([*argv, "--complete", "false", "--github-output", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == "action=measure\naction=materialize\n"


def test_the_measure_command_refuses_an_incomplete_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """AC-5: behind the workflow's condition, `replay run` measures only a complete, verified slice (the committed
    slice against an empty cache here), before it touches a database."""
    from es_eval import cli

    monkeypatch.setattr(netguard, "block_process_egress", lambda: None)  # the session's guard holds in any case
    with pytest.raises(SystemExit, match=r"not complete and verified \(materializing: 0 of 1,367\)"):
        cli.main(["replay", "run", "--dsn", "postgresql://es_owner@127.0.0.1:9/x", "--cache", str(tmp_path / "c")])


# ---- the copy cache's atomic put (AC-3) ------------------------------------------------------------------------------


def test_a_put_interrupted_before_its_record_s_rename_leaves_an_entry_that_reads_as_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    data, entries = _fixture_entries()
    clock = FakeClock(T0)
    cache = CopyCache(tmp_path / "c", clock)
    cache.put(entries[0].key, _member(data, entries[0]))
    real = CopyCache._replace
    calls: list[str] = []

    def stop_before_the_record(path: Path, payload: bytes) -> None:
        calls.append(path.name)
        if path.suffix == ".json":
            raise KeyboardInterrupt  # the step's hard stop, between the data's rename and the record's
        real(path, payload)

    monkeypatch.setattr(CopyCache, "_replace", staticmethod(stop_before_the_record))
    for entry, member in ((entries[1], _member(data, entries[1])), (entries[0], _member(data, entries[2]))):
        with pytest.raises(KeyboardInterrupt):
            cache.put(entry.key, member)  # a new key, then an existing key with new data
    monkeypatch.setattr(CopyCache, "_replace", staticmethod(real))
    assert calls == [f"{entries[1].key}.bin", f"{entries[1].key}.json", f"{entries[0].key}.bin",
                     f"{entries[0].key}.json"]  # fmt: skip
    assert cache.entry(entries[1].key) is None  # data with no record: absent
    with pytest.raises(KeyError, match="SHA-256"):
        cache.get(entries[0].key)  # new data under the old record: refused
    assert replay.slice_status(cache, entries[:2]).have == 0
    assert not list((tmp_path / "c").glob(".*.tmp"))  # no temporary file left behind
    (tmp_path / "c" / f".{entries[2].key}.bin.0badc0de.tmp").write_bytes(b"x")  # a write killed before its rename
    assert cache.keys() == [entries[0].key]  # never an entry
    removed = cache.purge()
    assert f".{entries[2].key}.bin.0badc0de.tmp" in removed and entries[1].key in removed
    assert not list((tmp_path / "c").glob(".*.tmp"))


def test_put_writes_through_a_temporary_file_and_a_rename(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    renamed: list[tuple[str, str]] = []
    real = Path.replace

    def spy(self: Path, target: Any) -> Any:
        renamed.append((self.name, Path(target).name))
        return real(self, target)

    monkeypatch.setattr(Path, "replace", spy)
    cache = CopyCache(tmp_path / "c", FakeClock(T0))
    cache.put("abc", b"data")
    assert [t for _s, t in renamed] == ["abc.bin", "abc.json"]  # the data before the record
    assert all(s.startswith(".abc.") and s.endswith(".tmp") for s, _t in renamed)
    assert cache.get("abc") == b"data"
