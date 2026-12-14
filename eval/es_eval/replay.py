"""M1.10: ``eval-replay``, the search half of tier 2 (spec Part 10 §10.12; REQ-D3-21, REQ-D3-22, REQ-D3-24; Part 11
§11.6; ADR-039). M3.8 extends it with the Ask replay (REQ-D3-23).

- **Materialize** (``materialize``; the job's only network step): the CI slice's records (``eval/fixtures/ci/
  slice.json``, M1.9) by single ranged reads of S1's manifest locations into a copy cache outside the repository,
  each payload checked against its digest, at Part 04 §4.3's rate (the archive client's host bucket). The workflow
  keeps that directory in the Actions cache under :func:`cache_key` (manifest hash, ``extraction_vid``, UTC month),
  written only on ``main``; :func:`decide` is the cold-cache rule.
- **Resumable on ``main``** (M1.10a, ADR-040): the archive throttles (503 SlowDown), so the slice is materialized
  across runs. ``status`` (:func:`slice_status`) counts the records that are cached, unexpired and verified;
  ``materialize`` fetches only the missing ones (:func:`fetch_missing`) and stops itself at an in-step deadline
  (:class:`Deadline`), exiting 0 with ``materializing: k of N`` when throttling or the deadline stopped it; the workflow
  saves each run's progress under a run-unique partial key and restores the newest one. Only a complete, verified
  slice is measured (``run`` refuses anything else).
- **Measure** (``run``; egress blocked by the socket guard of §11.4.3, installed for the whole process): a fresh
  evaluation database (S1's window, registry and space, ``es_eval.s1.create``), the product's ingest over the cached
  records (S3 to S4 in process, P1 to P6) and its embed stage on FakeVoyage in strict replay of the committed
  vectors; then the latency proxy (:func:`plan_shape`, ``plans.json``), two passes of the shipped pipeline over the
  120 CI queries with rerank replayed from the committed superset (a miss fails ``unrecorded-call``; a degraded
  search fails), the comparison against ``baseline.json`` (:func:`compare`) and the invariants (filters, teaser-only
  bodies, an injected suppression).
- ``--write-baseline --reason "… eval/reports/<report>"`` rewrites ``baseline.json`` and ``plans.json`` from the run:
  a deliberate ranking change updates them in its own pull request, citing a snapshot report (§10.12 "Compare").
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import re
import time
import zlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from warcio.exceptions import ArchiveLoadFailed

from es.clock import Clock
from es.ops.copy_cache import CopyCache, default_cache_dir
from es.sources.ccnews.client import CcNewsClient, TokenBucket, UpstreamUnavailableError
from es.sources.ccnews.locator import LocatorEntry, read, verify_member
from es.sources.ccnews.reader import ReadInterruptedError, read_record
from es_eval import golden, metrics, recordings, searchruns

__all__ = [
    "BASELINE",
    "PARTIAL_SEPARATOR",
    "PLANS",
    "Comparison",
    "Deadline",
    "DeadlineBucket",
    "DeadlineReachedError",
    "FetchResult",
    "SliceStatus",
    "cache_key",
    "compare",
    "compare_plans",
    "deadline_sleeper",
    "decide",
    "fetch_missing",
    "filter_violations",
    "invariant_failures",
    "plan_shape",
    "ranked_digest",
    "slice_entries",
    "slice_status",
]

REPO = recordings.REPO
FIXTURES = recordings.FIXTURES
BASELINE = FIXTURES / "baseline.json"
PLANS = FIXTURES / "plans.json"
REPORT = REPO / "build" / "eval-replay" / "report.json"  # git-ignored; the job uploads nothing
RECORDING_REPORT = recordings.REPORT  # M1.9's provenance of the recordings (the opt-out date they were paid under)
GS_T = REPO / "eval" / "golden" / "gs-t.jsonl"
GS_K = REPO / "eval" / "golden" / "gs-k.jsonl"
DATABASE = "es_eval_replay"
CACHE_NAME = "eval-replay"  # the copy cache's directory under the user cache (CI: the runner's, restored by key)
# The partial copies on `main` (ADR-040): `<month key>-partial-<run id>-<run attempt>`, restored by the prefix
# `<month key>-partial-`, so a partial copy never crosses the (manifest hash, extraction_vid, UTC month) tuple.
PARTIAL_SEPARATOR = "-partial-"
# §10.12 "Materialize": the step's own 15-minute limit is the workflow's `timeout-minutes` (the hard stop). The step
# stops itself earlier: no request or backoff sleep starts past the deadline, which leaves the slowest request the
# client can make (connect 30 s, write 30 s, then the response and two body reads at up to 60 s each) and the
# process's start inside it.
MATERIALIZE_LIMIT_S = 15 * 60
MATERIALIZE_DEADLINE_S = 10 * 60

# §10.12 "Compare": mean nDCG@10 may drop by at most 0.01, no query may lose 0.2 or more, GS-K MRR@10 at most 0.01.
MEAN_NDCG_DROP = 0.01
QUERY_NDCG_LOSS = 0.2
MRR_DROP = 0.01
BUFFER_TOLERANCE = 0.25  # §10.12 "Latency proxy": shared buffers within 25% of plans.json
PLAN_QUERIES = 10
MEASURE_LIMIT_S = 360  # §10.12: at most 6 minutes on a 2-core runner, materialization excluded
FLOAT_TOLERANCE = 1e-9
# S1's ``ingested_through`` (read from the CI-slice database M1.9 recorded on, 2026-12-11; ADR-039): recency's age is
# measured from it (Part 05 §5.6.4), so the replay ranks as the recording did on any calendar day.
S1_INGESTED_THROUGH = "2026-12-01T02:29:56+00:00"


# ---- the pure parts (tier 1) -----------------------------------------------------------------------------------------


def slice_entries(sliced: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> dict[str, list[LocatorEntry]]:
    """The slice's records from S1's manifest rows, by WARC path (sorted) and offset (ascending): the order S1's build
    read them in. Every slice ``url_key`` must have a row."""
    wanted = {k for keys in sliced["documents"].values() for k in keys}
    by_path: dict[str, list[LocatorEntry]] = {}
    found: set[str] = set()
    for row in rows:
        if row["url_key"] in wanted:
            found.add(row["url_key"])
            entry = LocatorEntry(row["warc"], int(row["offset"]), int(row["length"]), row["payload_sha256"])
            by_path.setdefault(entry.path, []).append(entry)
    missing = sorted(wanted - found)
    if missing:
        raise ValueError(f"{len(missing)} slice document(s) have no manifest row, e.g. {missing[0]}")
    return {path: sorted(by_path[path], key=lambda e: e.offset) for path in sorted(by_path)}


def cache_key(manifest_sha256: str, extraction_vid: str, month: str) -> str:
    """The Actions cache key of the materialized slice (§10.12 "Materialize"): one per manifest, extractor and UTC
    month, so a cached copy is at most a month old and a new extractor or manifest never reads an old copy."""
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(f"month {month!r} is YYYY-MM")
    vid = re.sub(r"[^A-Za-z0-9.]+", "-", extraction_vid).strip("-")
    return f"eval-replay-{manifest_sha256[:16]}-{vid}-{month}"


def decide(event: str, ref: str, cache_hit: bool, complete: bool) -> str:
    """What the job does (ADR-039 §4, ADR-040). ``cache_hit`` is the restore's exact match on the month key (never a
    prefix match on a partial copy); ``complete`` is :func:`slice_status` over what was restored.

    - A pull request, or any ref but ``main``: ``measure`` only on an exact hit with a complete slice; otherwise
      ``cold``, which reports "not run, cold cache" (it never fetches and never writes a cache).
    - ``main``: ``measure`` when the restored slice is complete (an exact hit, or a partial copy that is already
      whole, which the job then saves under the month key); otherwise ``materialize``, which fetches what is missing
      and measures only if the slice is then complete."""
    if event == "pull_request" or ref != "refs/heads/main":
        return "measure" if cache_hit and complete else "cold"
    return "measure" if complete else "materialize"


# ---- the resumable materialization (M1.10a, ADR-040) -----------------------------------------------------------------


@dataclass(frozen=True)
class SliceStatus:
    """How much of the slice the copy cache holds: ``have`` records cached, unexpired and verified against their
    manifest digest, of ``total`` (the slice's own count); ``missing`` in the slice's order."""

    have: int
    total: int
    missing: tuple[LocatorEntry, ...]

    @property
    def complete(self) -> bool:
        return self.have == self.total

    @property
    def line(self) -> str:
        return f"{'complete' if self.complete else 'materializing'}: {self.have:,} of {self.total:,}"


# What an absent, expired, torn or foreign copy raises when read and verified: it counts as missing.
_UNVERIFIED = (LookupError, ValueError, TypeError, OSError, EOFError, zlib.error, ArchiveLoadFailed)


def record_verified(cache: CopyCache, entry: LocatorEntry) -> bool:
    """The record is in the cache, under 97 days old, its bytes match their recorded SHA-256 and its payload matches
    the manifest's (``locator.read``)."""
    try:
        read(cache, entry)
    except _UNVERIFIED:
        return False
    return True


def slice_status(cache: CopyCache, entries: Sequence[LocatorEntry]) -> SliceStatus:
    """Count the slice's verified records (REQ-D3-22); "complete" means every one verifies."""
    missing = tuple(e for e in entries if not record_verified(cache, e))
    return SliceStatus(len(entries) - len(missing), len(entries), missing)


class DeadlineReachedError(Exception):
    """The materialization's in-step deadline: no request and no backoff sleep starts past it."""


@dataclass(frozen=True)
class Deadline:
    """A point on a monotonic clock (``now``, injectable for tests)."""

    at: float
    now: Callable[[], float] = time.monotonic

    @classmethod
    def after(cls, seconds: float, now: Callable[[], float] = time.monotonic) -> Deadline:
        return cls(now() + seconds, now)

    def passed(self) -> bool:
        return self.now() >= self.at

    def check(self) -> None:
        if self.passed():
            raise DeadlineReachedError("the in-step deadline")


def deadline_sleeper(deadline: Deadline, sleep: Callable[[float], None] = time.sleep) -> Callable[[float], None]:
    """The client's backoff sleeper bound by ``deadline``: a sleep that would end at or past it raises
    :class:`DeadlineReachedError` instead of sleeping, so the deadline binds inside a retry chain."""

    def sleeper(seconds: float) -> None:
        if deadline.now() + seconds >= deadline.at:
            raise DeadlineReachedError(f"a {seconds:.1f} s backoff would end past the in-step deadline")
        sleep(seconds)

    return sleeper


class DeadlineBucket(TokenBucket):
    """The archive's host bucket behind a deadline. Every token still comes from ``bucket`` (the process's one bucket
    for the host, so §4.3's rate is unchanged); a request starts only if the deadline has not passed once the token is
    taken. Its own token state is never used."""

    def __init__(self, bucket: TokenBucket, deadline: Deadline) -> None:
        super().__init__(bucket.rate)
        self.bucket = bucket
        self.deadline = deadline

    def acquire(self) -> None:
        self.bucket.acquire()
        self.deadline.check()


@dataclass(frozen=True)
class FetchResult:
    """``fetched`` records this run; ``restarts``: chains begun again after the client gave up on a record (8 tries
    throttled or timed out) or a read broke inside the body; ``stopped`` is ``"deadline"`` when the deadline ended the
    run with records still missing, else None."""

    fetched: int
    restarts: int
    stopped: str | None


def fetch_missing(
    client: CcNewsClient,
    cache: CopyCache,
    missing: Sequence[LocatorEntry],
    deadline: Deadline,
    *,
    sleep: Callable[[float], None] | None = None,
    rng: random.Random | None = None,
) -> FetchResult:
    """Fetch ``missing`` one record at a time, in order, each by a single ranged read through ``client`` (its host
    bucket and §4.3's backoff, unchanged), verify it against its manifest digest and cache it.

    A record whose chain the client ends (``UpstreamUnavailableError``: 8 tries of 503, 429, another 5xx or a
    timeout) is begun again after the policy's next jittered wait, as is one whose body read broke
    (``ReadInterruptedError``, after a base-step jittered wait), while the deadline allows; nothing raises the rate.
    The deadline (the client's bucket and sleeper should be :class:`DeadlineBucket` and :func:`deadline_sleeper` on the
    same deadline) ends the run with what it fetched kept.
    Any other error propagates and fails the step: a digest mismatch (``LocatorMismatchError``), another status
    (``UnexpectedResponseError``, ``ObjectChangedError``), a code error."""
    wait = sleep if sleep is not None else deadline_sleeper(deadline)
    jitter = rng or random.Random()  # noqa: S311 -- backoff jitter, not a secret
    fetched = restarts = 0
    for entry in missing:
        while True:
            try:
                deadline.check()
                member = read_record(client, entry.path, entry.offset, entry.length)
            except DeadlineReachedError:
                return FetchResult(fetched, restarts, "deadline")
            except (UpstreamUnavailableError, ReadInterruptedError) as stopped:
                restarts += 1
                # Before the new chain, the policy's next wait: after an ended chain, the one its ninth try would
                # have had (full jitter up to min(cap, base · 2^(tries-1)), as the queue's retry waits); after a
                # broken body read, the first step's. Only ever slower than the rate, never faster.
                failures = client.backoff.tries if isinstance(stopped, UpstreamUnavailableError) else 1
                try:
                    wait(client.backoff.delay(failures, jitter))
                except DeadlineReachedError:
                    return FetchResult(fetched, restarts, "deadline")
                continue
            verify_member(entry, member)
            cache.put(entry.key, member)
            fetched += 1
            break
    return FetchResult(fetched, restarts, None)


@dataclass
class Comparison:
    failures: list[str] = field(default_factory=list)
    annotations: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


def compare(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> Comparison:
    """§10.12 "Compare": fail if mean nDCG@10 drops by more than 0.01, any query (GS-T nDCG@10 or GS-K MRR@10) loses
    0.2 or more, or GS-K MRR@10 drops by more than 0.01; an improvement passes with an annotation. A query the baseline
    has and the run lacks (or the reverse) fails: the slice changed without a new baseline.

    The replay is deterministic, so each query's whole ranked list is compared too (``ranked_ids``, a digest a query;
    ADR-039): a changed order with no improvement fails. That is how REQ-D3-21's "a changed RRF tie-break fails" is
    seen: rerank orders the top 50 by its scores, so a fusion tie-break moves no grade and shows only in the fused
    tail past the rerank window. A deliberate ranking change rewrites ``baseline.json`` in its own pull request."""
    out = Comparison()
    for part in ("gs_t", "gs_k", "ranked_ids"):
        if set(baseline[part] if part == "ranked_ids" else baseline[part]["per_query"]) != set(
            current[part] if part == "ranked_ids" else current[part]["per_query"]
        ):
            out.failures.append(f"{part}: the run's queries are not the baseline's (rewrite baseline.json)")
    if out.failures:
        return out
    for part, name, limit in (("gs_t", "mean nDCG@10", MEAN_NDCG_DROP), ("gs_k", "GS-K MRR@10", MRR_DROP)):
        was, now = float(baseline[part]["mean"]), float(current[part]["mean"])
        if was - now > limit + FLOAT_TOLERANCE:
            out.failures.append(f"{name} dropped {was - now:.4f} ({was:.4f} -> {now:.4f}), past {limit}")
        elif now - was > FLOAT_TOLERANCE:
            out.annotations.append(f"{name} improved {now - was:+.4f} ({was:.4f} -> {now:.4f})")
    for part, metric in (("gs_t", "nDCG@10"), ("gs_k", "MRR@10")):
        for query, was in sorted(baseline[part]["per_query"].items()):
            now = float(current[part]["per_query"][query])
            if float(was) - now >= QUERY_NDCG_LOSS - FLOAT_TOLERANCE:
                out.failures.append(f"{query} lost {float(was) - now:.4f} {metric} ({float(was):.4f} -> {now:.4f})")
    changed = sorted(q for q, digest in baseline["ranked_ids"].items() if current["ranked_ids"][q] != digest)
    if changed:
        what = f"the ranked ids changed on {len(changed)} quer{'y' if len(changed) == 1 else 'ies'} (e.g. {changed[0]})"
        if out.annotations and not out.failures:
            out.annotations.append(what)
        elif not out.failures:
            out.failures.append(f"{what} with no metric improvement: a deliberate ranking change rewrites "
                                "baseline.json in its pull request (--write-baseline)")  # fmt: skip
    return out


def plan_shape(explain: Any) -> dict[str, Any]:
    """One ``EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`` as its node types in pre-order (an index scan with its index)
    and its shared buffers, hit plus read (planning excluded; hit and read trade places with the cache's warmth)."""
    plan = explain[0]["Plan"] if isinstance(explain, list) else explain["Plan"]
    nodes: list[str] = []

    def walk(node: Mapping[str, Any]) -> None:
        nodes.append(node["Node Type"] + (f" on {node['Index Name']}" if "Index Name" in node else ""))
        for child in node.get("Plans", ()):
            walk(child)

    walk(plan)
    return {
        "nodes": nodes,
        "shared_buffers": int(plan.get("Shared Hit Blocks", 0)) + int(plan.get("Shared Read Blocks", 0)),
    }


def compare_plans(
    recorded: Mapping[str, Any], current: Mapping[str, Any], tolerance: float = BUFFER_TOLERANCE
) -> list[str]:
    """§10.12 "Latency proxy": each statement's node types equal ``plans.json``'s and its shared buffers within
    ``tolerance`` of them (REQ-D3-24)."""
    failures: list[str] = []
    if set(recorded) != set(current):
        return [f"plans: the run's queries {sorted(current)} are not plans.json's {sorted(recorded)}"]
    for query in sorted(recorded):
        was, now = recorded[query], current[query]
        if len(was) != len(now):
            failures.append(f"{query}: {len(now)} statement(s), plans.json has {len(was)}")
            continue
        for i, (a, b) in enumerate(zip(was, now, strict=True)):
            if a["nodes"] != b["nodes"]:
                failures.append(f"{query} statement {i}: plan {b['nodes']} is not {a['nodes']}")
            elif abs(b["shared_buffers"] - a["shared_buffers"]) > tolerance * max(a["shared_buffers"], 1):
                failures.append(f"{query} statement {i}: {b['shared_buffers']} shared buffers, plans.json "
                                f"{a['shared_buffers']} (more than {tolerance:.0%} apart)")  # fmt: skip
    return failures


@dataclass(frozen=True)
class Filter:
    """One filtered request of the invariants and the bound every result must satisfy."""

    name: str
    sources: tuple[UUID, ...] | None = None
    exclude_sources: tuple[UUID, ...] = ()
    published_after: datetime | None = None
    published_before: datetime | None = None


def filter_violations(f: Filter, rows: Iterable[tuple[UUID, UUID, datetime]]) -> list[str]:
    """The results ``(document_id, outlet_id, published_at)`` that break the request's filter (§10.12 "filters
    hold"): an outlet outside ``sources`` or inside ``exclude_sources``, or a date outside the bounds."""
    bad: list[str] = []
    for document_id, outlet_id, published_at in rows:
        if f.sources is not None and outlet_id not in f.sources:
            bad.append(f"{f.name}: {document_id} from outlet {outlet_id}, outside the sources filter")
        if outlet_id in f.exclude_sources:
            bad.append(f"{f.name}: {document_id} from excluded outlet {outlet_id}")
        if f.published_after is not None and published_at < f.published_after:
            bad.append(f"{f.name}: {document_id} published {published_at.isoformat()}, before the bound")
        if f.published_before is not None and published_at >= f.published_before:
            bad.append(f"{f.name}: {document_id} published {published_at.isoformat()}, after the bound")
    return bad


def invariant_failures(invariants: Mapping[str, Any]) -> list[str]:
    """§10.12 "Invariants" as failures: a filter broken, a teaser-only document with body tokens, a suppressed document
    ranked; and any of the three not exercised (no filtered result read, no teaser-only document, nothing suppressed,
    or a search not served hybrid), because an empty or degraded list holds every invariant vacuously."""
    filters, teasers, suppression = invariants["filters"], invariants["teaser_only"], invariants["suppression"]
    out = list(filters["violations"])
    if not filters["results_checked"] or filters["degraded"]:
        out.append(f"filter invariant not exercised: {filters['results_checked']} results checked, "
                   f"{filters['degraded']} searches not served hybrid")  # fmt: skip
    if teasers["violations"]:
        out.append(f"teaser-only documents with body tokens: {teasers['violations']}")
    if not teasers["teaser_only"]:
        out.append("teaser-only invariant not exercised: the slice ingested no teaser-only document")
    if suppression["ranked_after"]:
        out.append(f"suppressed documents still ranked: {suppression['ranked_after']}")
    if not suppression["removed"] or suppression["degraded"]:
        out.append(f"suppression invariant not exercised: {suppression['removed']} removed, "
                   f"{suppression['degraded']} searches not served hybrid")  # fmt: skip
    return out


def query_metrics(
    ranked: Mapping[str, Sequence[str]], gs_t: Mapping[str, Mapping[str, int]], gs_k: Mapping[str, Sequence[str]]
) -> dict[str, Any]:
    """nDCG@10 of each GS-T query over its committed grades and MRR@10 of each GS-K query over its group (url_keys),
    with their means: what ``baseline.json`` holds."""
    t = {q: round(metrics.ndcg_at_10(ranked[q], gs_t[q]), 6) for q in sorted(gs_t)}
    k = {q: round(metrics.mrr_at_10(ranked[q], set(gs_k[q])), 6) for q in sorted(gs_k)}
    return {"gs_t": {"mean": round(sum(t.values()) / len(t), 6), "per_query": t},
            "gs_k": {"mean": round(sum(k.values()) / len(k), 6), "per_query": k},
            "ranked_ids": {q: ranked_digest(ranked[q]) for q in sorted({*gs_t, *gs_k})}}  # fmt: skip


def ranked_digest(ranked: Sequence[str]) -> str:
    """A query's ranked ids (``url_key`` values, in served order, the whole list) as 16 hex digits of SHA-256: the
    baseline records the order without listing it."""
    return hashlib.sha256("\n".join(ranked).encode()).hexdigest()[:16]


def plan_query_ids(sliced: Mapping[str, Any], n: int = PLAN_QUERIES) -> list[str]:
    """The latency proxy's representative queries: 4 GS-T, 3 GS-K headlines and 3 GS-K rare-keyword queries, the first
    of each by item id (a query of each shape the legs see)."""
    t = sorted(r["item_id"] for r in sliced["gs_t"])[:4]
    heads = sorted(r["item_id"] for r in sliced["gs_k"] if r["mode"] == "headline")[:3]
    rare = sorted(r["item_id"] for r in sliced["gs_k"] if r["mode"] == "rare-keywords")[: n - 7]
    return t + heads + rare


# ---- the commands ------------------------------------------------------------------------------------------------


def add_commands(commands: Any) -> None:
    rep = commands.add_parser("replay", help="eval-replay: the CI slice replayed with no paid call (§10.12; M1.10)")
    steps = rep.add_subparsers(dest="step", required=True)
    key = steps.add_parser("key", help="print the Actions cache key of the materialized slice")
    key.add_argument("--month", default=None, help="YYYY-MM (default: the clock's UTC month)")
    stat = steps.add_parser("status", help="count the slice's cached, unexpired, verified records")
    stat.add_argument("--cache", type=Path, default=None)
    stat.add_argument("--github-output", type=Path, default=None, help="append have, total, complete (and grew) here")
    stat.add_argument("--since", type=int, default=None,
                      help="the count restored before the fetch: writes grew=true|false and, when incomplete, the "
                           "materializing outcome")  # fmt: skip
    stat.add_argument("--annotate", action="store_true", help="the materializing outcome as an Actions notice")
    stat.add_argument("--summary", type=Path, default=None, help="append the materializing outcome here")
    dec = steps.add_parser("decide", help="the cold-cache rule; writes `action` to GITHUB_OUTPUT when set")
    dec.add_argument("--event", required=True)
    dec.add_argument("--ref", required=True)
    dec.add_argument("--cache-hit", default="", help="the restore's `cache-hit` (an exact month-key match)")
    dec.add_argument("--complete", default="", help="the status step's `complete`")
    dec.add_argument("--github-output", type=Path, default=None, help="append `action=<...>` here (the job's outputs)")
    mat = steps.add_parser("materialize", help="the slice's missing records into the copy cache (network: the archive "
                           "only); stops itself at the deadline")  # fmt: skip
    mat.add_argument("--cache", type=Path, default=None)
    mat.add_argument("--deadline-s", type=float, default=MATERIALIZE_DEADLINE_S,
                     help=f"stop starting requests after this many seconds (default {MATERIALIZE_DEADLINE_S}; the "
                          f"step's hard stop is {MATERIALIZE_LIMIT_S})")  # fmt: skip
    run = steps.add_parser("run", help="ingest, plans, two passes, compare, invariants (egress blocked)")
    run.add_argument("--dsn", required=True, help="a loopback Postgres server (owner); the database is replaced")
    run.add_argument("--cache", type=Path, default=None)
    run.add_argument("--report", type=Path, default=REPORT)
    run.add_argument("--write-baseline", action="store_true", help="rewrite baseline.json and plans.json")
    run.add_argument("--reason", default="", help="with --write-baseline: why, citing a report under eval/reports/")
    run.add_argument("--annotate", action="store_true", help="print failures and notes as Actions annotations")
    run.add_argument("--summary", type=Path, default=None, help="append the result here (the job's step summary)")


def _cache_dir(path: Path | None) -> Path:
    return path if path is not None else default_cache_dir(CACHE_NAME)


def _slice_and_rows() -> tuple[dict[str, Any], dict[str, Any], dict[str, list[LocatorEntry]]]:
    from es_eval import s1  # noqa: PLC0415

    sliced = json.loads(recordings.SLICE.read_text(encoding="utf-8"))
    header, rows = s1.read_manifest(recordings.MANIFEST)
    if searchruns.file_sha256(recordings.MANIFEST) != sliced["manifest_sha256"]:
        raise SystemExit("eval-replay: S1's manifest is not the one the slice was selected from")
    return sliced, header, slice_entries(sliced, rows)


def _key(args: argparse.Namespace, clock: Clock) -> int:
    sliced, header, _ = _slice_and_rows()
    print(cache_key(sliced["manifest_sha256"], header["extraction_vid"], args.month or clock.now().strftime("%Y-%m")))
    return 0


def _append(path: Path | None, text: str) -> None:
    if path is not None:  # the workflow passes $GITHUB_OUTPUT / $GITHUB_STEP_SUMMARY: evaluation reads no variable
        with path.open("a", encoding="utf-8") as out:
            out.write(text)


def _flat_entries() -> list[LocatorEntry]:
    _sliced, _header, entries = _slice_and_rows()
    return [e for path in entries for e in entries[path]]


def _status(args: argparse.Namespace, clock: Clock) -> int:
    status = slice_status(CopyCache(_cache_dir(args.cache), clock), _flat_entries())
    print(f"eval-replay: {status.line}")
    outputs = f"have={status.have}\ntotal={status.total}\ncomplete={'true' if status.complete else 'false'}\n"
    if args.since is not None:
        outputs += f"grew={'true' if status.have > args.since else 'false'}\n"  # a string: conditions compare strings
        if not status.complete:
            line = f"not run, {status.line} ({max(status.have - args.since, 0):,} fetched this run)"
            if args.annotate:
                print(f"::notice title=eval-replay::{line}")
            _append(args.summary, f"eval-replay: **{line}**\n")
    _append(args.github_output, outputs)
    return 0


def _decide(args: argparse.Namespace, _clock: Clock) -> int:
    action = decide(args.event, args.ref, args.cache_hit == "true", args.complete == "true")
    print(f"eval-replay: {'not run, cold cache' if action == 'cold' else action}")
    _append(args.github_output, f"action={action}\n")
    return 0


def materialize_slice(client: Any, cache: CopyCache) -> tuple[int, int]:
    """Fetch every slice record not already cached, failing on the first error (§10.12 "Materialize"; the `network`
    test's local full check, ADR-040); returns (records, fetched)."""
    from es.sources.ccnews.locator import materialize  # noqa: PLC0415

    flat = _flat_entries()
    return len(flat), len(materialize(client, cache, flat))


def _materialize(args: argparse.Namespace, clock: Clock) -> int:
    """The job's network step (ADR-040): fetch the missing records until the slice is complete or the deadline stops
    the run; exit 0 either way, failing only on a non-throttle error (raised)."""
    from es.sources.ccnews.client import CCNEWS_HOST, host_bucket  # noqa: PLC0415
    from tests.support.known_item import client_from_env  # noqa: PLC0415

    started = time.monotonic()
    deadline = Deadline(started + args.deadline_s)
    sleeper = deadline_sleeper(deadline)
    try:  # §4.3: the contact URL is configuration; without it nothing is fetched and the step fails
        client = client_from_env(bucket=DeadlineBucket(host_bucket(CCNEWS_HOST), deadline), sleep=sleeper)
    except RuntimeError as refused:
        raise SystemExit(f"eval-replay materialize: {refused}") from None
    cache = CopyCache(_cache_dir(args.cache), clock)
    cache.purge()  # expired copies, records without a readable age, writes stopped before their rename (I-6)
    with client:
        before = slice_status(cache, _flat_entries())
        result = fetch_missing(client, cache, before.missing, deadline, sleep=sleeper)
    after = SliceStatus(before.have + result.fetched, before.total, before.missing[result.fetched :])
    stopped = " (stopped at the in-step deadline)" if result.stopped else ""
    print(f"eval-replay materialize: {after.line}; {result.fetched:,} fetched this run, {result.restarts} chain(s) "
          f"begun again, {time.monotonic() - started:.0f} s{stopped}")  # fmt: skip
    return 0


def _run(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- the job's measure step
    from tests.support.netguard import block_process_egress, require_loopback_dsn  # noqa: PLC0415

    block_process_egress()  # §10.12: the measure steps run with egress blocked (REQ-D3-22)
    require_loopback_dsn(args.dsn)
    status = slice_status(CopyCache(_cache_dir(args.cache), clock), _flat_entries())
    if not status.complete:  # behind the workflow's condition (ADR-040): a partial slice is never measured
        raise SystemExit(f"eval-replay: the copy cache is not complete and verified ({status.line}); "
                         "materialize the slice first")  # fmt: skip
    if args.write_baseline:
        cited = re.findall(r"eval/reports/[\w./-]+", args.reason)
        if not cited or not all((REPO / c).is_file() for c in cited):
            raise SystemExit("eval-replay: --write-baseline needs a --reason citing a report under eval/reports/")
    from es_eval import replay_run  # noqa: PLC0415

    report = asyncio.run(replay_run.measure(args.dsn, CopyCache(_cache_dir(args.cache), clock), clock))
    ok = replay_run.conclude(report, write_baseline=args.write_baseline, reason=args.reason, clock=clock)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    replay_run.summarize(report, annotate=args.annotate, summary=args.summary)
    return 0 if ok else 1


RUN_STEPS = {"key": _key, "status": _status, "decide": _decide, "materialize": _materialize, "run": _run}


# Shared with replay_run (kept here so the pure parts and their constants live in one module).
def fresh_database(dsn: str, first_day: date) -> str:
    """Drop the replay database when it is one (its name and S1's evaluation mark), then ``s1 create`` it afresh."""
    from es_eval import s1  # noqa: PLC0415

    target = make_conninfo(dsn, dbname=DATABASE)
    with psycopg.connect(make_conninfo(dsn, dbname="postgres"), autocommit=True) as admin:
        row = admin.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s",
                            [DATABASE]).fetchone()  # fmt: skip
        if row is not None:
            if not str(row[0] or "").startswith(s1.MARK):
                raise SystemExit(f"eval-replay: database {DATABASE} exists and is no evaluation database")
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(DATABASE)))
    s1.create(target, first_day)
    return target


def api_dsn(dsn: str) -> str:
    return make_conninfo(dsn, user="es_api")


def owner_of(dsn: str) -> str:
    return str(conninfo_to_dict(dsn).get("user") or "es_owner")


def gs_t_grades(sliced: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, dict[str, int]]]:
    """The slice's GS-T queries (text, committed grades by ``url_key``) from the frozen set."""
    items = {str(i["item_id"]): i for i in golden.read_golden_file(GS_T).items}
    texts = {r["item_id"]: str(items[r["item_id"]]["text"]) for r in sliced["gs_t"]}
    grades = {r["item_id"]: {str(k): int(v) for k, v in items[r["item_id"]]["labels"]["grades"].items()}
              for r in sliced["gs_t"]}  # fmt: skip
    return texts, grades


def gs_k_groups(sliced: Mapping[str, Any]) -> dict[str, list[str]]:
    items = {str(i["item_id"]): i for i in golden.read_golden_file(GS_K).items}
    return {r["item_id"]: [str(k) for k in items[r["item_id"]]["labels"]["group"]] for r in sliced["gs_k"]}


def window_bounds(published: Sequence[datetime]) -> tuple[datetime, datetime]:
    """A two-day date filter around the median of ``published`` (whole UTC days)."""
    mid = sorted(published)[len(published) // 2]
    start = mid.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return start, start + timedelta(days=2)
