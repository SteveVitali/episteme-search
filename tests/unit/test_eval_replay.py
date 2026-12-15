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
from collections.abc import Iterator, Sequence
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


class BrokenBody(Archive):
    """Answers as the real archive does (``ETag``, ``Content-Range``), and breaks the first ``breaks`` bodies after 10
    bytes: such a read is resumed inside ``read_record`` (M3.4b, ADR-049)."""

    def __init__(self, data: bytes, breaks: int) -> None:
        super().__init__(data)
        self.breaks = breaks

    def handler(self, request: httpx.Request) -> httpx.Response:
        content = super().handler(request).content
        first, last = request.headers["Range"].removeprefix("bytes=").split("-")
        headers = {"ETag": '"slice"', "Content-Range": f"bytes {first}-{last}/{len(self.data)}"}
        if not self.breaks:
            return httpx.Response(206, headers=headers, content=content)
        self.breaks -= 1

        def body() -> Iterator[bytes]:
            yield content[:10]
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

        return httpx.Response(206, headers=headers, content=body())


def test_a_body_dropped_once_is_resumed_inside_the_read_without_a_restart(tmp_path: Any) -> None:
    data, entries = _fixture_entries()
    archive = BrokenBody(data, breaks=1)
    deadline = replay.Deadline(10_000.0, archive.now)
    cache = CopyCache(tmp_path / "c", FakeClock(T0))
    result = replay.fetch_missing(archive.client(deadline), cache, entries[:2], deadline, rng=_seeded())
    assert result == replay.FetchResult(fetched=2, restarts=0, stopped=None)
    first, last = entries[0].offset, entries[0].offset + entries[0].length - 1
    assert [r for _t, r in archive.requests[:2]] == [f"bytes={first}-{last}", f"bytes={first + 10}-{last}"]
    assert archive.acquired == len(archive.requests) == 3  # the resume took a token from the host bucket too
    assert replay.slice_status(cache, entries[:2]).complete


def test_a_deadline_met_in_the_wait_before_a_resume_ends_the_run(tmp_path: Any) -> None:
    data, entries = _fixture_entries()
    archive = BrokenBody(data, breaks=1)
    deadline = replay.Deadline(0.001, archive.now)
    cache = CopyCache(tmp_path / "c", FakeClock(T0))
    result = replay.fetch_missing(archive.client(deadline), cache, entries, deadline, rng=_seeded())
    assert result == replay.FetchResult(fetched=0, restarts=0, stopped="deadline")
    assert [raised for _s, raised in archive.sleeps] == [True]  # the client's own wait met it
    assert len(archive.requests) == 1 and cache.keys() == []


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


# ---- M1.10b (ADR-042): a new UTC month seeded from the previous month's copy, tier 1 with no network ----------------
# The month arithmetic, the window, the horizon and the key grammar have one definition (ops/ci/eval_replay_cache.py),
# shared with the deletion job. Every instant below is synthetic.

from ops.ci import eval_replay_cache as cache_months  # noqa: E402 -- grouped with the tests that read it


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def test_the_key_step_writes_the_month_pair_the_window_and_the_horizon_from_one_clock_reading(
    tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-1: the committed slice's key, its previous month's key, the window and the horizon, each written once, as
    strings; `--month` still prints that month's key and is refused with `--github-output`."""
    from es_eval import cli

    sliced = json.loads(recordings.SLICE.read_text(encoding="utf-8"))
    cases = [("2027-01-01T00:00:00Z", "2027-01", "2026-12", "true", "2027-02-11T00:00:00Z"),
             ("2027-01-07T23:59:59Z", "2027-01", "2026-12", "true", "2027-02-11T00:00:00Z"),
             ("2027-01-08T00:00:00Z", "2027-01", "2026-12", "false", "2027-02-11T00:00:00Z"),
             ("2027-01-31T23:59:59Z", "2027-01", "2026-12", "false", "2027-02-11T00:00:00Z"),
             ("2026-12-14T00:00:00Z", "2026-12", "2026-11", "false", "2027-01-11T00:00:00Z"),
             ("2027-03-01T04:53:00Z", "2027-03", "2027-02", "true", "2027-04-11T00:00:00Z")]  # fmt: skip
    for n, (instant, month, previous, allowed, horizon) in enumerate(cases):
        out = tmp_path / f"out-{n}"
        assert cli.main(["replay", "key", "--github-output", str(out)], clock=FakeClock(_at(instant))) == 0
        printed = capsys.readouterr().out.strip()
        lines = out.read_text(encoding="utf-8").splitlines()
        assert [line.split("=", 1)[0] for line in lines] == ["key", "seed_key", "seed_allowed", "horizon"]
        values = dict(line.split("=", 1) for line in lines)
        assert printed == values["key"] and values["key"].endswith(f"-{month}")
        assert values["key"].startswith(f"eval-replay-{sliced['manifest_sha256'][:16]}-")
        assert values["seed_key"] == values["key"].removesuffix(month) + previous
        assert (values["seed_allowed"], values["horizon"]) == (allowed, horizon)
    assert cli.main(["replay", "key", "--month", "2026-11"], clock=FakeClock(_at("2027-01-01T00:00:00Z"))) == 0
    assert capsys.readouterr().out.strip().endswith("-2026-11")
    with pytest.raises(SystemExit, match="refused"):
        cli.main(["replay", "key", "--month", "2026-11", "--github-output", str(tmp_path / "x")])
    assert not (tmp_path / "x").exists()


def test_the_month_window_horizon_and_key_grammar_have_one_definition() -> None:
    """AC-1 (deliverable 1): replay.py imports the standard-library module the deletion job runs, and keeps no copy."""
    assert Path(cache_months.__file__).resolve() == REPO_ROOT / "ops" / "ci" / "eval_replay_cache.py"
    assert vars(replay)["cache_months"] is cache_months and replay.PARTIAL_SEPARATOR is cache_months.PARTIAL_SEPARATOR
    assert replay.cache_key("ab" * 32, "trafilatura-2.0.0/default-v1", "2026-12") == cache_months.month_key(
        "ab" * 32, "trafilatura-2.0.0/default-v1", "2026-12"
    )
    source = (REPO_ROOT / "eval" / "es_eval" / "replay.py").read_text(encoding="utf-8")
    for definition in ("timedelta(days=7)", "SEED_WINDOW =", "DELETION_", "eval-replay-{", r"\d{4}-\d{2}"):
        assert definition not in source, definition


_CANDIDATES = ("current_exact", "current_partials", "previous_exact", "previous_partials")


@pytest.mark.parametrize(
    ("event", "ref"),
    [
        ("schedule", "refs/heads/main"),
        ("workflow_dispatch", "refs/heads/main"),
        ("pull_request", "refs/pull/7/merge"),
        ("workflow_dispatch", "refs/heads/feature"),
    ],
)
def test_the_restore_order_over_every_combination(event: str, ref: str) -> None:
    """AC-2: the current month always wins over a seed; the previous complete copy over its partial; a seed only on
    `main`, inside the window."""
    on_main = event != "pull_request" and ref == "refs/heads/main"
    for allowed, *flags in itertools.product((True, False), *[(True, False)] * 4):
        have = dict(zip(_CANDIDATES, flags, strict=True))
        got = replay.restore_choice(event=event, ref=ref, seed_allowed=allowed, **have)
        if have["current_exact"]:
            want: str | None = "current"
        elif have["current_partials"]:
            want = "current-partial"
        elif not (on_main and allowed):
            want = None
        elif have["previous_exact"]:
            want = "seed"
        else:
            want = "seed-partial" if have["previous_partials"] else None
        assert got == want, (allowed, have)


def test_a_december_entry_left_by_a_failed_deletion_is_never_restored_after_the_window() -> None:
    """AC-2: on 2027-01-20 the window is closed, so December's month key is not a seed whatever the list holds."""
    late = _at("2027-01-20T04:53:00Z")
    assert not cache_months.seed_allowed(late)
    assert replay.restore_choice(event="schedule", ref="refs/heads/main", seed_allowed=cache_months.seed_allowed(late),
                                 current_exact=False, current_partials=False, previous_exact=True,
                                 previous_partials=True) is None  # fmt: skip


@pytest.mark.parametrize(
    ("event", "ref"),
    [
        ("schedule", "refs/heads/main"),
        ("workflow_dispatch", "refs/heads/main"),
        ("pull_request", "refs/pull/7/merge"),
        ("schedule", "refs/heads/feature"),
    ],
)
def test_decide_and_the_save_decision_over_every_combination(event: str, ref: str) -> None:
    """AC-4: (event, ref, current exact hit, seeded, complete, grew, have), ADR-040's cases included."""
    on_main = event != "pull_request" and ref == "refs/heads/main"
    for hit, seeded, complete, grew, have in itertools.product((True, False), (True, False), (True, False),
                                                               (True, False), (0, 5)):  # fmt: skip
        save = replay.save_decision(event=event, ref=ref, cache_hit=hit, seeded=seeded, complete=complete, grew=grew,
                                    have=have)  # fmt: skip
        action = replay.decide(event, ref, hit, complete)
        if not on_main:
            assert save == "none" and action in {"measure", "cold"}  # a pull request never fetches or saves
            assert (action == "measure") == (hit and complete)
            continue
        assert action == ("measure" if complete else "materialize")
        if complete:
            assert save == ("none" if hit else "month")
        else:
            assert save == ("partial" if grew or (seeded and have > 0) else "none")
    main = {"event": "schedule", "ref": "refs/heads/main"}
    assert replay.save_decision(**main, cache_hit=False, seeded=True, complete=True, grew=False, have=4) == "month"
    assert replay.decide("schedule", "refs/heads/main", False, True) == "measure"  # a complete seed measures
    assert replay.save_decision(**main, cache_hit=False, seeded=True, complete=False, grew=False, have=3) == "partial"
    assert replay.save_decision(**main, cache_hit=False, seeded=True, complete=False, grew=False, have=0) == "none"
    assert replay.save_decision(**main, cache_hit=False, seeded=False, complete=False, grew=False, have=3) == "none"


def test_the_save_decision_step_reads_the_latest_status(tmp_path: Any) -> None:
    """AC-4: the status after the fetch when the fetch ran, else the first status; `grew` only from the fetch."""
    from es_eval import cli

    out = tmp_path / "out"
    base = ["replay", "save-decision", "--event", "schedule", "--ref", "refs/heads/main", "--cache-hit", "",
            "--github-output", str(out)]  # fmt: skip
    assert cli.main([*base, "--seeded", "true", "--status-complete", "true", "--status-have", "4"]) == 0
    assert cli.main([*base, "--seeded", "true", "--status-complete", "false", "--status-have", "2",
                     "--after-complete", "false", "--after-grew", "false", "--after-have", "2"]) == 0  # fmt: skip
    assert cli.main([*base, "--seeded", "", "--status-complete", "false", "--status-have", "2",
                     "--after-complete", "true", "--after-grew", "true", "--after-have", "4"]) == 0  # fmt: skip
    assert cli.main([*base, "--seeded", "", "--status-complete", "false", "--status-have", "2"]) == 0
    pr = ["replay", "save-decision", "--event", "pull_request", "--ref", "refs/pull/7/merge", "--github-output",
          str(out), "--status-complete", "true", "--status-have", "4"]  # fmt: skip
    assert cli.main(pr) == 0
    assert out.read_text(encoding="utf-8") == "save=month\nsave=partial\nsave=month\nsave=none\nsave=none\n"


def _put_at(directory: Path, when: str, key: str, data: bytes) -> None:
    CopyCache(directory, FakeClock(_at(when))).put(key, data)


JANUARY = "2027-01-05T04:53:00Z"
JANUARY_HORIZON = cache_months.horizon("2027-01")


def test_the_prune_keeps_verified_slice_records_whose_bound_meets_the_horizon(tmp_path: Any) -> None:
    """AC-3: a December record and one whose bound equals January's horizon are kept, one bound a day earlier is
    deleted; no kept fetch time changes; the status then counts only the kept records."""
    data, entries = _fixture_entries()
    directory = tmp_path / "c"
    _put_at(directory, "2026-12-14T19:00:00Z", entries[0].key, _member(data, entries[0]))
    _put_at(directory, "2026-11-06T00:00:00Z", entries[1].key, _member(data, entries[1]))  # bound 2027-02-11T00:00Z
    _put_at(directory, "2026-11-05T00:00:00Z", entries[2].key, _member(data, entries[2]))  # bound 2027-02-10T00:00Z
    assert _at("2027-02-11T00:00:00Z") == JANUARY_HORIZON
    cache = CopyCache(directory, FakeClock(_at(JANUARY)))
    before = {e.key: cache.entry(e.key) for e in entries[:2]}
    result = replay.prune(cache, entries, JANUARY_HORIZON)
    assert result.kept == 2 and {f"{entries[2].key}.bin", f"{entries[2].key}.json"} <= set(result.removed)
    assert {e.key: cache.entry(e.key) for e in entries[:2]} == before  # fetch times unchanged
    status = replay.slice_status(cache, entries)
    assert status.have == 2 and status.missing == (entries[2], entries[3])  # what the materialize step fetches
    assert sorted(p.name for p in directory.iterdir()) == sorted(
        ["CACHEDIR.TAG", *(f"{e.key}{s}" for e in entries[:2] for s in (".bin", ".json"))]
    )


@pytest.mark.parametrize(
    "defect", ["not-in-slice", "sha256", "digest", "torn", "expired", "tmp", "orphan-bin", "dir", "no-bin", "odd-json"]
)
def test_the_prune_is_an_allowlist(tmp_path: Any, defect: str) -> None:
    """AC-3: a stray record, a SHA-256 or manifest-digest mismatch, torn metadata, an expired record, a planted
    temporary file, an orphan `.bin` and a directory are each deleted; `CACHEDIR.TAG` and the good record stay."""
    data, entries = _fixture_entries()
    directory = tmp_path / "c"
    _put_at(directory, "2026-12-20T00:00:00Z", entries[0].key, _member(data, entries[0]))
    bad = entries[3]
    if defect == "not-in-slice":
        _put_at(directory, "2026-12-20T00:00:00Z", "stray-record", b"third-party text")
    elif defect == "sha256":
        _put_at(directory, "2026-12-20T00:00:00Z", bad.key, _member(data, bad))
        (directory / f"{bad.key}.bin").write_bytes(_member(data, entries[2]))
    elif defect == "digest":
        _put_at(directory, "2026-12-20T00:00:00Z", bad.key, _member(data, entries[2]))  # not the manifest's payload
    elif defect == "torn":
        _put_at(directory, "2026-12-20T00:00:00Z", bad.key, _member(data, bad))
        (directory / f"{bad.key}.json").write_text('{"fetched_at": "2026-12', encoding="utf-8")
    elif defect == "expired":
        _put_at(directory, "2026-09-20T00:00:00Z", bad.key, _member(data, bad))  # 107 days old in January
    elif defect == "tmp":
        (directory / f".{bad.key}.bin.0badc0de.tmp").write_bytes(b"x")
    elif defect == "orphan-bin":
        (directory / "orphan.bin").write_bytes(b"third-party text")
    elif defect == "no-bin":  # a record whose `.bin` is missing
        _put_at(directory, "2026-12-20T00:00:00Z", bad.key, _member(data, bad))
        (directory / f"{bad.key}.bin").unlink()
    elif defect == "odd-json":  # a name the copy cache refuses as a key: `purge` raises, the allowlist removes it
        (directory / "Stray.json").write_text('{"fetched_at": "2026-12-20T00:00:00+00:00"}', encoding="utf-8")
    else:
        (directory / "nested").mkdir()
        (directory / "nested" / "copy.bin").write_bytes(b"third-party text")
    cache = CopyCache(directory, FakeClock(_at(JANUARY)))
    result = replay.prune(cache, entries, JANUARY_HORIZON)
    assert result.kept == 1 and result.removed
    assert sorted(p.name for p in directory.iterdir()) == sorted(
        ["CACHEDIR.TAG", f"{entries[0].key}.bin", f"{entries[0].key}.json"]
    )
    assert replay.slice_status(cache, entries).missing == tuple(entries[1:])


def test_the_prune_step_writes_seeded_and_the_restored_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from es_eval import cli

    data, entries = _fixture_entries()
    monkeypatch.setattr(replay, "_flat_entries", lambda: entries)
    _put_at(tmp_path / "c", "2026-12-20T00:00:00Z", entries[0].key, _member(data, entries[0]))
    dec = "eval-replay-4c42117c5ab8117b-trafilatura-2.0.0-default-v1-2026-12"
    out, summary = tmp_path / "out", tmp_path / "summary"
    common = ["replay", "prune", "--cache", str(tmp_path / "c"), "--horizon", "2027-02-11T00:00:00Z",
              "--github-output", str(out), "--summary", str(summary)]  # fmt: skip
    clock = FakeClock(_at("2027-01-01T04:53:00Z"))
    assert cli.main([*common, "--current-matched-key", "", "--seed-matched-key", dec], clock=clock) == 0
    assert cli.main([*common, "--current-matched-key", dec.replace("2026-12", "2027-01")], clock=clock) == 0
    assert cli.main(common, clock=clock) == 0
    jan = dec.replace("2026-12", "2027-01")
    assert out.read_text(encoding="utf-8").splitlines() == [
        "seeded=true", f"restored_from={dec}", "seeded=false", f"restored_from={jan}", "seeded=false", "restored_from="
    ]  # fmt: skip
    text = capsys.readouterr().out
    assert f"::notice title=eval-replay::seeded from {dec}; the prune kept 1 slice records" in text
    assert summary.read_text(encoding="utf-8").count("eval-replay: ") == 3
    with pytest.raises(SystemExit, match="not an eval-replay key"):
        cli.main([*common, "--seed-matched-key", "setup-uv-x"], clock=clock)


# ---- AC-6: the month boundary, offline ------------------------------------------------------------------------------

_SLICE_MANIFEST = "4c42117c5ab8117b" + "0" * 48
_SLICE_VID = "trafilatura-2.0.0/default-v1"


def _entry(key: str, created: str, ident: int) -> cache_months.CacheEntry:
    return cache_months.CacheEntry(ident, key, cache_months.MAIN, _at(created))


def _ranges(entries: Sequence[LocatorEntry]) -> list[str]:
    return [f"bytes={e.offset}-{e.offset + e.length - 1}" for e in entries]


def _a_run_on_main(
    tmp_path: Any, now: str, entries: list[LocatorEntry], archive: Archive, *, previous_exact: bool,
    previous_partials: bool, deadline_s: float = 10_000.0,
) -> dict[str, Any]:  # fmt: skip
    """One scheduled run on `main` with nothing of the current month: keys, restore choice, prune, status, fetch,
    status, save decision (the directory holds what the seed restore restored)."""
    clock = FakeClock(_at(now))
    outputs = replay.key_outputs(_SLICE_MANIFEST, _SLICE_VID, clock.now())
    choice = replay.restore_choice(event="schedule", ref="refs/heads/main", seed_allowed=outputs["seed_allowed"] ==
                                   "true", current_exact=False, current_partials=False, previous_exact=previous_exact,
                                   previous_partials=previous_partials)  # fmt: skip
    cache = CopyCache(tmp_path / "c", clock)
    pruned = replay.prune(cache, entries, _at(outputs["horizon"]))
    status = replay.slice_status(cache, entries)
    action = replay.decide("schedule", "refs/heads/main", False, status.complete)  # the seed's hit is never read
    deadline = replay.Deadline(deadline_s, archive.now)
    fetched = replay.fetch_missing(archive.client(deadline), cache, status.missing, deadline,
                                   sleep=deadline_sleeper_spy(archive, deadline), rng=_seeded())  # fmt: skip
    after = replay.slice_status(cache, entries)
    save = replay.save_decision(event="schedule", ref="refs/heads/main", cache_hit=False, seeded=choice is not None,
                                complete=after.complete, grew=after.have > status.have, have=after.have)  # fmt: skip
    return {"outputs": outputs, "choice": choice, "pruned": pruned, "status": status, "action": action,
            "fetched": fetched, "after": after, "save": save, "cache": cache}  # fmt: skip


def test_january_seeds_from_december_fetches_only_what_is_missing_and_deletes_december(tmp_path: Any) -> None:
    """AC-6, January: December's partial copy (one record torn, one absent) seeds January's first run; the fetch asks
    exactly for the pruned and absent records, one after another; the save goes to January's keys only, and the
    deletion plan then deletes every December entry in the same run."""
    data, entries = _fixture_entries()
    directory = tmp_path / "c"
    _put_at(directory, "2026-12-14T19:00:00Z", entries[0].key, _member(data, entries[0]))
    _put_at(directory, "2026-12-20T04:53:00Z", entries[1].key, _member(data, entries[1]))
    _put_at(directory, "2026-12-21T04:53:00Z", entries[2].key, _member(data, entries[2]))
    (directory / f"{entries[2].key}.json").write_text('{"fetched_at": "2026-12', encoding="utf-8")  # torn
    december = [_entry(replay.cache_key(_SLICE_MANIFEST, _SLICE_VID, "2026-12") + f"-partial-{n}-1",
                       f"2026-12-{14 + n}T19:00:00Z", n) for n in (1, 2, 3)]  # fmt: skip
    archive = Archive(data)
    run = _a_run_on_main(tmp_path, "2027-01-01T04:53:00Z", entries, archive, previous_exact=False,
                         previous_partials=True)  # fmt: skip
    outputs = run["outputs"]
    assert outputs["key"].endswith("-2027-01") and outputs["seed_key"].endswith("-2026-12")
    assert run["choice"] == "seed-partial" and run["pruned"].kept == 2
    assert run["status"].missing == (entries[2], entries[3]) and run["action"] == "materialize"
    assert [r for _t, r in archive.requests] == _ranges(entries[2:])  # only the pruned and absent records
    times = [t for t, _r in archive.requests]
    assert all(b - a >= 1 / 3 - 1e-6 for a, b in itertools.pairwise(times))  # sequential, at §4.3's rate
    assert run["after"].complete and run["save"] == "month"  # complete: measured, saved under January's month key
    saved = _entry(outputs["key"], "2027-01-01T05:15:00Z", 10)
    assert saved.key.endswith("-2027-01") and "-2026-12" not in saved.key
    plan = cache_months.plan([*december, saved], _at("2027-01-01T05:20:00Z"), outputs["key"])
    assert {d.entry.key for d in plan.deletions} == {e.key for e in december} and not plan.failed


def test_a_january_run_that_stays_incomplete_saves_a_partial_and_december_s_seed_waits_for_the_window(
    tmp_path: Any,
) -> None:
    """AC-6, January: throttled at its deadline, the seeded run saves a January partial and is not measured; the plan
    keeps December's seed-readable entry until 2027-01-08T00:00:00Z and deletes it on the first run at or after it."""
    data, entries = _fixture_entries()
    _put_at(tmp_path / "c", "2026-12-14T19:00:00Z", entries[0].key, _member(data, entries[0]))
    december = [_entry(replay.cache_key(_SLICE_MANIFEST, _SLICE_VID, "2026-12") + f"-partial-{n}-1",
                       f"2026-12-{14 + n}T19:00:00Z", n) for n in (1, 2)]  # fmt: skip
    archive = Archive(data, [206] + [503] * 1000)
    run = _a_run_on_main(tmp_path, "2027-01-01T04:53:00Z", entries, archive, previous_exact=False,
                         previous_partials=True, deadline_s=30.0)  # fmt: skip
    assert run["fetched"].stopped == "deadline" and run["after"].have == 2 and not run["after"].complete
    assert run["save"] == "partial"  # not measured: the measure needs a complete slice
    partial = _entry(run["outputs"]["key"] + "-partial-777-1", "2027-01-01T05:15:00Z", 10)
    listed = [*december, partial]
    kept = cache_months.plan(listed, _at("2027-01-01T05:20:00Z"), run["outputs"]["key"])
    assert {d.entry.key for d in kept.deletions} == {december[0].key}  # the older December partial only
    at_window = cache_months.plan(listed, _at("2027-01-08T00:00:00Z"), run["outputs"]["key"])
    assert {d.entry.key for d in at_window.deletions} == {e.key for e in december} and not at_window.failed


def test_march_drops_every_december_fetched_record_refetches_the_slice_and_reports_january_late(tmp_path: Any) -> None:
    """AC-6, March: a February copy of December-fetched records (on or after 2026-12-04T00:00Z, the earliest a
    February copy can hold) seeds March; March's horizon drops all of them; the fetch asks for the whole slice; the
    plan deletes January's entries, late."""
    data, entries = _fixture_entries()
    for n, entry in enumerate(entries):
        _put_at(tmp_path / "c", f"2026-12-{4 + n:02d}T00:00:00Z", entry.key, _member(data, entry))
    february_horizon = cache_months.horizon("2027-02")
    feb_check = replay.prune(CopyCache(tmp_path / "c", FakeClock(_at("2027-02-20T04:53:00Z"))), entries,
                             february_horizon)  # fmt: skip
    assert feb_check.kept == len(entries)  # a February copy could hold them all
    archive = Archive(data)
    run = _a_run_on_main(tmp_path, "2027-03-01T04:53:00Z", entries, archive, previous_exact=True,
                         previous_partials=False)  # fmt: skip
    assert run["outputs"]["horizon"] == "2027-04-11T00:00:00Z" and run["choice"] == "seed"
    assert run["pruned"].kept == 0 and run["status"].missing == tuple(entries)
    assert [r for _t, r in archive.requests] == _ranges(entries)
    assert run["save"] == "month" and run["outputs"]["key"].endswith("-2027-03")
    listed = [_entry(replay.cache_key(_SLICE_MANIFEST, _SLICE_VID, "2027-01"), "2027-01-01T05:15:00Z", 1),
              _entry(replay.cache_key(_SLICE_MANIFEST, _SLICE_VID, "2027-02"), "2027-02-01T05:15:00Z", 2),
              _entry(run["outputs"]["key"], "2027-03-01T05:15:00Z", 3)]  # fmt: skip
    plan = cache_months.plan(listed, _at("2027-03-01T05:20:00Z"), run["outputs"]["key"])
    assert {d.entry.key for d in plan.deletions} == {listed[0].key, listed[1].key}
    assert {d.entry.key for d in plan.late} == {listed[0].key} and plan.failed
