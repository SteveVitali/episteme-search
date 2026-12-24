"""The benchmark job on the VM (spec Part 10 §10.13; Part 05 §5.12.2 "The benchmark job", §5.12.3; REQ-C2-23 and
REQ-D3-25, whose ids M4c.7 stamps; REQ-C2-26; M4c.9, ADR-081).

**An API client (S-101).** The job calls the deployed service over HTTP with one key of the operator's account on plan
``bench`` (``ES_EVAL_BENCH_KEY`` in the environment file it is handed) and holds no product key. It refuses to start
when that file holds a vendor key under any name (an Anthropic, OpenAI or Voyage key shape, or one of evaluation's own
vendor names): none of them reaches the VM (§10.15 "Keys"). The 30 Asks reach Claude through the deployed service only
(I-3). Every time is this process's wall time for one request, from loopback (``--base-url``), and for one pass from
the public name (``--public-url``).

**The plan** (§10.13's table; ``plan``):

1. *First pass*, concurrency 1. With ``--cold`` the operator restarted the stack and dropped the OS cache just
   before (``OPERATOR_STEPS``; the job never does it), and the pass is the cold one. Per set the order is
   ``semantic`` (the dense leg with a cold ``doc_embeddings``, §5.12.2; its first request of each query also embeds
   it), ``hybrid``, ``lexical``; the broad two-word queries ``hybrid`` then ``lexical``; page 2 of every GS-T
   ``hybrid`` first page; similar documents and document reads for the seeds (the top hit of each GS-K ``lexical``
   first page, at most 100).
2. *Two warm passes*, each at concurrency 1 and 4, of the same requests. The query vectors are cached (Part 05
   §5.3.4), so no warm request calls Voyage.
3. *Reranked*: §10.13's one warm pass of GS-T and GS-K in ``hybrid`` with rerank at concurrency 1 (O1) is **not
   run** (ADR-081). EP-01 has no per-request rerank switch (Part 01 §1.10; rerank is the deployment's
   ``rerank_enabled``, Part 05 §5.6.3), so one deployment serves every ``hybrid`` and ``semantic`` page with rerank
   or every one without. The shipped setting is off (REQ-C2-28: M3.9's rerank gate failed), so the passes above are
   the "without rerank" rows and the reranked rows and Voyage's rerank latency read ``not_run`` with that reason. The
   operator states the setting (``--rerank``); with ``on`` the job refuses, since every pass would rerank (beyond
   §10.13's 520 calls and plan ``bench``'s ``rerank_daily``): an open problem raised with the operator before M4c.7.
   ``not-served``, and a row with none served reads ``not_run``.
4. *Public*: one pass of GS-T in ``lexical`` and ``hybrid`` at concurrency 1 through the public name.
5. *Asks*: the 30 GA dev questions, streamed, one at a time: the time to the first ``sentence`` event and to the end.

Requests a pass did not serve in the mode its row measures (``retrieval-degraded``, a non-200) are counted by
outcome (``ok``, ``not-served``, ``refused``, ``unavailable``); percentiles are over the ``ok`` requests.

**Voyage latency** is derived (ADR-081): a query's first embedding request minus the same request at concurrency 1 in
the second warm pass (a cache hit), over the 620 queries (GS-T and GS-K in ``semantic``, the broad ones in
``hybrid``); the rerank half is not run (step 3). It
includes what a cold cache adds, so it is an upper bound, and the report says so.

**The report** (``build_report``; ``eval/reports/bench-<date>.json``, schema ``es-bench/1``, ``validate``): per row p50,
p95, p99, n, mode, cache state and outcomes, each set against its §5.12.1 or §10.13 target; the two leg budgets over
the warm ``lexical`` and ``semantic`` rows; Voyage; the Asks; the graduation flags of §5.12.3 and Part 11 §11.11.1
(``graduation``: a breached trigger names its move; nothing is built for it); the operator steps; and what the run made
through the service. No article text and no query text is written: queries are named by item id.

**Queries.** GS-K's queries are built from S1's headlines (§10.6), so they never enter git: ``bench queries`` writes
the query file outside the repository on the build machine (GS-T's 120 dev and test items by id, GS-K's 400, the 100
broad pairs of ``broad_pairs``, GA's 30 dev questions), and ``bench run`` reads it on the VM.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx

from es.clock import Clock

__all__ = [
    "ASK_FIRST_SENTENCE_MS",
    "ASK_TURN_P99_MS",
    "BENCH_KEY",
    "LEG_BUDGETS_MS",
    "OPERATOR_STEPS",
    "PAGE_TARGETS_MS",
    "SCHEMA",
    "Plan",
    "ProductKeyError",
    "Query",
    "RerankOnError",
    "bench_key",
    "broad_pairs",
    "build_report",
    "graduation",
    "percentile",
    "run_plan",
    "validate",
]

SCHEMA = "es-bench/1"
BENCH_KEY = "ES_EVAL_BENCH_KEY"  # a key of the operator's account on plan `bench`, in the environment file only
# §5.12.1 and §10.13 (p95, ms): first pages per mode, later pages, similar documents, document reads.
PAGE_TARGETS_MS: Mapping[str, int] = {
    "lexical": 450, "hybrid": 800, "hybrid+rerank": 1200, "page2": 100, "similar": 400, "document": 100,
}  # fmt: skip
# The legs (§5.12.1), read off the warm pages that run each leg alone: `lexical`, and `semantic`, whose query vector
# is cached when warm. A page holds more than its leg, so a pass here is conservative.
LEG_BUDGETS_MS: Mapping[str, tuple[str, int]] = {"lexical": ("lexical", 400), "dense": ("semantic", 350)}
DENSE_COLD_BUDGET_MS = 350  # §10.13 "Dense leg with a cold doc_embeddings": §5.12's dense budget
ASK_FIRST_SENTENCE_MS = 10_000  # §10.13: first served sentence ≤ 10 s (p95 of the 30)
ASK_TURN_P99_MS = 80_000  # §10.13: turn p99 ≤ 80 s
QUERY_EMBED_DEADLINE_MS, RERANK_DEADLINE_MS = 800, 1000  # Part 05 §5.6 (es.search.query_embedding, es.search.rerank)
DENSE_CORPUS_TRIGGER = 1_500_000  # §5.12.3
BM25_GAP_TRIGGER = 0.03  # §5.12.3, REQ-D3-15
SIMILAR_SEEDS = 100
BROAD = 100
OUTCOMES = ("ok", "not-served", "refused", "unavailable")
OPERATOR_STEPS = (
    "plan: es-admin has no plan-change command (Part 08 §8.12); the operator's account is on plan `bench` for the run "
    "and returns to `free` after it (§10.13): M4c.7 raises this with the operator before the run",
    "rerank: read the deployed rerank_enabled (Part 05 §5.6.3) on es-vm and pass it as --rerank; the job runs with "
    "it off only (ADR-081)",
    "key: a key of that account in the environment file given to `bench run` as ES_EVAL_BENCH_KEY, and nothing else",
    "cold: on es-vm, just before `bench run --cold`: `compose restart db api` (empties shared buffers and the query-"
    "vector cache), then `sync; echo 3 | sudo tee /proc/sys/vm/drop_caches` (drops the OS cache)",
    "after: the report into eval/reports/ by an ordinary pull request; a breach opens a graduation ticket",
)
# No response carries a leg's own time, so a leg is read off pages that run it alone; the page adds §5.12.1's fixed
# steps (validation to snapshot, fusion, hydration: about 35 ms of budget), so a leg figure here is an upper bound.
UPPER_BOUND = "an upper bound: a page time, which holds the leg and §5.12.1's fixed steps"
RERANK_NOT_RUN = (
    "not run: EP-01 has no per-request rerank switch and the deployment's rerank_enabled is false "
    "(REQ-C2-28), so every pass is without rerank (ADR-081)"
)
RERANK_ON = (
    "the deployment reranks (rerank_enabled = true): every hybrid and semantic page of every pass would "
    "rerank, which §10.13's plan does not allow (its 520 calls are one warm pass); raise it with the operator "
    "before M4c.7 (ADR-081)"
)
_VENDOR_VALUE = re.compile(r"^(sk-|pa-)")  # Anthropic, OpenAI and Voyage key shapes


class RerankOnError(RuntimeError):
    """The deployment reranks; §10.13's plan cannot be run against it from a client (``RERANK_ON``)."""


class ProductKeyError(RuntimeError):
    """The benchmark's environment holds a key it must not hold."""


def bench_key(environment: Mapping[str, str]) -> str:
    """The bench key from the operator's environment file; refuses one that holds any vendor key (S-101, §10.15)."""
    from es_eval.keys import EVAL_KEY_NAMES  # noqa: PLC0415

    vendor = sorted(name for name, value in environment.items()
                    if name in EVAL_KEY_NAMES.values() or _VENDOR_VALUE.match(value.strip()))  # fmt: skip
    if vendor:
        raise ProductKeyError(f"the benchmark holds no product or vendor key (§10.13, S-101): remove {vendor[0]}")
    key = environment.get(BENCH_KEY, "").strip()
    if not key:
        raise ProductKeyError(f"{BENCH_KEY} is not set: a key of the operator's account on plan `bench`")
    return key


# ---- the plan ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Query:
    set: str  # GS-T, GS-K, broad, GA
    id: str
    q: str


@dataclass(frozen=True)
class Plan:
    queries: Sequence[Query]  # GS-T, GS-K and broad
    asks: Sequence[Query] = ()
    cold: bool = False  # the operator prepared the cold state just before
    rerank: str = "off"  # the deployment's rerank_enabled as the operator read it on es-vm; off only
    public_url: str | None = None
    concurrency: Sequence[int] = (1, 4)
    warm_passes: int = 2
    corpus_documents: int | None = None  # the operator's count of live documents, for the dense trigger

    def of(self, *sets: str) -> list[Query]:
        return [q for q in self.queries if q.set in sets]


@dataclass
class Sample:
    row: tuple[str, ...]  # (bench, set, mode, pass, concurrency, via)
    id: str
    ms: float
    outcome: str


@dataclass
class Run:
    samples: list[Sample] = field(default_factory=list)
    seeds: list[str] = field(default_factory=list)
    asks: list[dict[str, Any]] = field(default_factory=list)
    calls: Counter[str] = field(default_factory=Counter)  # what the run made through the service


def broad_pairs(texts: Iterable[str], n: int = BROAD) -> list[str]:
    """``n`` broad two-word queries: pairs of the words of 4 or more letters that the most of ``texts`` contain
    (each counted once a text; ties by the word), the commonest pairs first. Deterministic; built with the query
    file, outside git, because GS-K's texts are S1's headlines."""
    df: Counter[str] = Counter()
    for text in texts:
        df.update({w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in _STOP})
    words = [w for w, _ in sorted(df.items(), key=lambda kv: (-kv[1], kv[0]))]
    pairs = sorted(((a, b) for i, a in enumerate(words[:40]) for b in words[i + 1 : 40]),
                   key=lambda p: (-(df[p[0]] + df[p[1]]), p))  # fmt: skip
    return [f"{a} {b}" for a, b in pairs[:n]]


_STOP = frozenset(
    ("that", "this", "with", "from", "have", "were", "what", "when", "where", "which", "their", "there", "about",
     "after", "said", "says", "will", "been", "into", "than", "them", "they", "over", "also", "more", "most", "some",
     "such", "only", "other", "could", "would", "should")
)  # fmt: skip


# ---- requests ------------------------------------------------------------------------------------------------------

type Send = Callable[[], Awaitable[httpx.Response]]


def _served(response: httpx.Response, mode: str | None) -> bool:
    """A search served in the row's ``mode``: the mode asked, not ``retrieval-degraded`` to lexical. ``mode`` None: any
    200."""
    return mode is None or response.json().get("search", {}).get("retrieval") == mode


def _outcome(response: httpx.Response | None, mode: str | None) -> str:
    if response is None or response.status_code >= 500:
        return "unavailable"
    if response.status_code >= 400:
        return "refused"
    return "ok" if response.status_code == 200 and _served(response, mode) else "not-served"


async def _timed(send: Send) -> tuple[float, httpx.Response | None]:
    started = perf_counter()
    try:
        response = await send()
        await response.aread()
    except httpx.HTTPError:
        return (perf_counter() - started) * 1000, None
    return (perf_counter() - started) * 1000, response


async def _bounded(jobs: Sequence[Callable[[], Awaitable[None]]], concurrency: int) -> None:
    gate = asyncio.Semaphore(concurrency)

    async def one(job: Callable[[], Awaitable[None]]) -> None:
        async with gate:
            await job()

    await asyncio.gather(*(one(j) for j in jobs))


class Bench:
    def __init__(self, client: httpx.AsyncClient, plan: Plan, run: Run) -> None:
        self.client, self.plan, self.run = client, plan, run

    async def search(self, q: Query, mode: str, row: tuple[str, ...], *, page2: bool = False) -> httpx.Response | None:
        params = {"q": q.q, "retrieval": mode}
        self.run.calls["search"] += 1
        ms, response = await _timed(lambda: self.client.get("/v1/search", params=params))
        self.run.samples.append(Sample(row, q.id, ms, _outcome(response, mode)))
        info = response.json().get("page_info", {}) if response is not None and response.status_code == 200 else {}
        if page2 and info.get("has_next_page") and info.get("end_cursor"):
            after = {**params, "after": info["end_cursor"]}
            ms, nxt = await _timed(lambda: self.client.get("/v1/search", params=after))
            self.run.calls["search"] += 1
            self.run.samples.append(Sample(("page2", q.set, mode, *row[3:]), q.id, ms, _outcome(nxt, mode)))
        return response

    async def get(self, bench: str, path: str, ident: str, row: tuple[str, ...]) -> None:
        self.run.calls[bench] += 1
        ms, response = await _timed(lambda: self.client.get(path))
        self.run.samples.append(Sample((bench, "seeds", bench, *row), ident, ms, _outcome(response, None)))

    async def one_pass(self, name: str, concurrency: int, *, via: str = "loopback") -> None:
        """One pass of every first page, page 2, similar and document request, in the plan's order."""
        row = (name, str(concurrency), via)
        order = ("semantic", "hybrid", "lexical")
        for mode in order:
            for group in (("GS-T", "GS-K"), ("broad",)):
                if group == ("broad",) and mode == "semantic":
                    continue
                queries = self.plan.of(*group)

                def job(q: Query, mode: str = mode) -> Callable[[], Awaitable[None]]:
                    async def go() -> None:
                        response = await self.search(q, mode, ("search", q.set, mode, *row),
                                                     page2=mode == "hybrid" and q.set == "GS-T")  # fmt: skip
                        if len(self.run.seeds) < SIMILAR_SEEDS:
                            self._seed(q, mode, response)

                    return go

                await _bounded([job(q) for q in queries], concurrency)
        seeds = self.run.seeds[:SIMILAR_SEEDS]
        await _bounded([self._similar(s, row) for s in seeds], concurrency)

    def _seed(self, q: Query, mode: str, response: httpx.Response | None) -> None:
        if q.set != "GS-K" or mode != "lexical" or response is None or response.status_code != 200:
            return
        edges = response.json().get("edges") or []
        if edges and (seed := edges[0]["node"]["document_id"]) not in self.run.seeds:
            self.run.seeds.append(seed)

    def _similar(self, seed: str, row: tuple[str, ...]) -> Callable[[], Awaitable[None]]:
        async def go() -> None:
            await self.get("similar", f"/v1/documents/{seed}/similar", seed, row)
            await self.get("document", f"/v1/documents/{seed}", seed, row)

        return go

    async def ask(self, q: Query) -> None:
        """One streamed Ask: ms to the first ``sentence`` event, ms to the end, and how it ended."""
        self.run.calls["ask"] += 1
        started, first, ending, opened = perf_counter(), None, "unavailable", False
        try:
            headers = {"Accept": "text/event-stream"}
            async with self.client.stream("POST", "/v1/ask", json={"question": q.q}, headers=headers) as response:
                if response.status_code != 200:
                    ending = "refused" if response.status_code < 500 else "unavailable"
                else:
                    opened = True
                    async for line in response.aiter_lines():
                        if line == "event: sentence" and first is None:
                            first = (perf_counter() - started) * 1000
                        elif line in ("event: done", "event: error"):
                            ending = "ok" if line == "event: done" else "refused"
        except httpx.HTTPError:
            ending = "unavailable"
        self.run.asks.append({"id": q.id, "opened": opened, "first_sentence_ms": first,
                              "turn_ms": (perf_counter() - started) * 1000,
                              "outcome": ending if first is not None or ending != "ok" else "no-sentence"})  # fmt: skip


async def run_plan(client: httpx.AsyncClient, plan: Plan, public: httpx.AsyncClient | None = None) -> Run:
    """The plan of the module docstring, in order. ``client`` is on the loopback base URL with the bench key."""
    if plan.rerank != "off":
        raise RerankOnError(RERANK_ON)
    run = Run()
    bench = Bench(client, plan, run)
    await bench.one_pass("cold" if plan.cold else "first", 1)
    for n in range(1, plan.warm_passes + 1):
        for concurrency in plan.concurrency:
            await bench.one_pass(f"warm-{n}", concurrency)
    if public is not None:
        via = Bench(public, Plan(plan.of("GS-T")), run)
        for mode in ("lexical", "hybrid"):
            for q in plan.of("GS-T"):
                await via.search(q, mode, ("search", q.set, mode, "warm-public", "1", "public"))
    for q in plan.asks:
        await bench.ask(q)
    return run


# ---- the report ----------------------------------------------------------------------------------------------------


def percentile(values: Sequence[float], p: float) -> float | None:
    """The nearest-rank percentile (``p`` in (0, 100]); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)], 1)


def _stats(values: Sequence[float]) -> dict[str, Any]:
    return {"n": len(values), "p50_ms": percentile(values, 50), "p95_ms": percentile(values, 95),
            "p99_ms": percentile(values, 99)}  # fmt: skip


def _target(bench: str, mode: str, phase: str) -> tuple[int | None, str]:
    if bench == "search" and mode == "semantic" and phase == "cold":
        return DENSE_COLD_BUDGET_MS, f"dense leg, cold doc_embeddings (§10.13): {UPPER_BOUND} and the query embedding"
    if bench == "search":
        return PAGE_TARGETS_MS.get(mode), f"{mode} first page (§10.13, §5.12.1)" if mode in PAGE_TARGETS_MS else ""
    return PAGE_TARGETS_MS.get(bench), f"{bench} (§10.13)"


def _rows(samples: Sequence[Sample]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, ...], list[Sample]] = {}
    for s in samples:
        grouped.setdefault(s.row, []).append(s)
    rows = []
    for (bench, set_, mode, phase, concurrency, via), got in grouped.items():
        ok = [s.ms for s in got if s.outcome == "ok"]
        target, kind = _target(bench, mode, phase)
        stats = _stats(ok)
        rows.append({"bench": bench, "set": set_, "mode": mode, "pass": phase,
                     "cache": "cold" if phase == "cold" else "first" if phase == "first" else "warm",
                     "concurrency": int(concurrency), "via": via, **stats,
                     "outcomes": {o: sum(1 for s in got if s.outcome == o) for o in OUTCOMES},
                     "target_ms": target, "target": kind,
                     "breach": bool(target is not None and stats["p95_ms"] is not None and stats["p95_ms"] > target),
                     "not_run": None if ok else "no request was served in this mode"})  # fmt: skip
    return rows


def _paired(samples: Sequence[Sample], first: Callable[[Sample], bool], base: Callable[[Sample], bool]) -> list[float]:
    """Per query, the first matching request minus the base request of the same query, when both were served."""
    firsts: dict[tuple[str, str], Sample] = {}
    for s in samples:
        if first(s):
            firsts.setdefault((s.row[1], s.id), s)
    bases = {(s.row[1], s.id): s for s in samples if base(s)}
    return [firsts[k].ms - bases[k].ms for k in sorted(firsts) if k in bases
            and firsts[k].outcome == bases[k].outcome == "ok"]  # fmt: skip


def _voyage(samples: Sequence[Sample], first_pass: str) -> dict[str, Any]:
    def embeds(s: Sample) -> bool:
        return (
            s.row[0] == "search"
            and s.row[3] == first_pass
            and (
                (s.row[1] in ("GS-T", "GS-K") and s.row[2] == "semantic")
                or (s.row[1] == "broad" and s.row[2] == "hybrid")
            )
        )

    def warm(mode_of: Callable[[Sample], str]) -> Callable[[Sample], bool]:
        return lambda s: s.row[0] == "search" and s.row[3] == "warm-2" and s.row[4] == "1" and s.row[2] == mode_of(s)

    embed_delta = _paired(samples, embeds, warm(lambda s: "hybrid" if s.row[1] == "broad" else "semantic"))
    degraded = sum(1 for s in samples if embeds(s) and s.outcome == "not-served")
    out = {
        "query_embedding": {**_stats(embed_delta), "deadline_ms": QUERY_EMBED_DEADLINE_MS, "not_served": degraded,
                            "method": f"derived: the {first_pass} pass's embedding request minus the same request at "
                                      "concurrency 1 in warm pass 2 (a cache hit); includes what a cold cache adds, "
                                      "an upper bound"},
        "rerank": {**_stats([]), "deadline_ms": RERANK_DEADLINE_MS, "method": "not run (ADR-081)"},
    }  # fmt: skip
    for part, deadline in (("query_embedding", QUERY_EMBED_DEADLINE_MS), ("rerank", RERANK_DEADLINE_MS)):
        p95 = out[part]["p95_ms"]
        out[part]["breach"] = bool(p95 is not None and p95 > deadline)
        out[part]["not_run"] = None if out[part]["n"] else "no paired request was served"
    out["rerank"]["not_run"] = RERANK_NOT_RUN
    out["rerank"]["on_breach"] = "rerank window to 30 (§10.13)"
    return out


def _asks(asks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    # Every Ask that served a sentence counts for the first sentence, and every opened stream for the turn however
    # it ended (an error or a cut at the deadline included), so a slow failure cannot hide from the turn's p99.
    firsts = [float(a["first_sentence_ms"]) for a in asks if a["first_sentence_ms"] is not None]
    turns = [float(a["turn_ms"]) for a in asks if a.get("opened")]
    first, turn = _stats(firsts), _stats(turns)
    return {
        "n": len(asks), "outcomes": dict(Counter(str(a["outcome"]) for a in asks)),
        "first_sentence": {**first, "target_ms": ASK_FIRST_SENTENCE_MS, "target": "p95 ≤ 10 s (§10.13)",
                           "breach": bool(first["p95_ms"] is not None and first["p95_ms"] > ASK_FIRST_SENTENCE_MS)},
        "turn": {**turn, "target_ms": ASK_TURN_P99_MS, "target": "p99 ≤ 80 s (§10.13)",
                 "breach": bool(turn["p99_ms"] is not None and turn["p99_ms"] > ASK_TURN_P99_MS)},
        "on_breach": "Part 06 §6.7's deadline", "grounding": "not judged: a latency sample only (§10.13, O1)",
    }  # fmt: skip


def _legs(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for leg, (mode, budget) in LEG_BUDGETS_MS.items():
        p95s = [r["p95_ms"] for r in rows if r["bench"] == "search" and r["mode"] == mode and r["cache"] == "warm"
                and r["concurrency"] == 1 and r["via"] == "loopback" and r["p95_ms"] is not None]  # fmt: skip
        p95 = max(p95s) if p95s else None
        out.append({"leg": leg, "from": f"warm {mode} pages at concurrency 1 (the worst set)", "bound": UPPER_BOUND,
                    "p95_ms": p95,
                    "budget_ms": budget, "breach": bool(p95 is not None and p95 > budget)})  # fmt: skip
    return out


def graduation(legs: Sequence[Mapping[str, Any]], corpus_documents: int | None,
               bm25: Mapping[str, Any] | None) -> list[dict[str, Any]]:  # fmt: skip
    """§5.12.3 and Part 11 §11.11.1's dense and lexical triggers (REQ-C2-26): each flagged when breached, naming its
    move and who decides. Nothing is built for a move."""
    p95 = {leg["leg"]: leg["p95_ms"] for leg in legs}
    dense_move = ("HNSW on (subvector(emb, 1, 512)::halfvec(512)) halfvec_cosine_ops for requests with at least "
                  "150,000 eligible rows, relaxed iterative scan, exact rescoring on emb; the exact scan stays below "
                  "that and as the under-fill fallback; the window ladder (Part 10 §10.2) comes first")  # fmt: skip
    lexical_move = "a one-ticket pg_textsearch spike behind LexicalRetriever"
    gap, lower = (float(bm25["delta"]), float(bm25["lower"])) if bm25 else (None, None)
    triggers = [
        ("dense", "VM p95 above 350 ms", p95["dense"], 350, p95["dense"] is not None and p95["dense"] > 350),
        ("dense", "corpus above 1.5 M documents", corpus_documents, DENSE_CORPUS_TRIGGER,
         corpus_documents is not None and corpus_documents > DENSE_CORPUS_TRIGGER),
        ("lexical", "VM p95 above 400 ms", p95["lexical"], 400, p95["lexical"] is not None and p95["lexical"] > 400),
        ("lexical", "BM25 gap at least 0.03 with a lower bound above 0 (REQ-D3-15)", gap, BM25_GAP_TRIGGER,
         gap is not None and lower is not None and gap >= BM25_GAP_TRIGGER and lower > 0),
    ]  # fmt: skip
    return [{"leg": leg, "trigger": what, "value": value, "threshold": threshold, "breached": bool(hit),
             "bound": UPPER_BOUND if what.startswith("VM p95") else None,
             "move": (dense_move if leg == "dense" else lexical_move) if hit else None,
             "decides": "operator, at a ticket" if leg == "dense" else "a ticket",
             "unknown": value is None} for leg, what, value, threshold, hit in triggers]  # fmt: skip


def build_report(run: Run, plan: Plan, *, generated_at: str, bm25: Mapping[str, Any] | None = None) -> dict[str, Any]:
    rows = _rows(run.samples)
    legs = _legs(rows)
    first = "cold" if plan.cold else "first"
    voyage = _voyage(run.samples, first)
    asks = _asks(run.asks)
    flags = graduation(legs, plan.corpus_documents, bm25)
    breaches = [f"{r['bench']} {r['set']} {r['mode']} {r['pass']} c{r['concurrency']} {r['via']}: p95 {r['p95_ms']} "
                f"ms > {r['target_ms']} ms" for r in rows if r["breach"]]  # fmt: skip
    breaches += [f"{leg['leg']} leg: p95 {leg['p95_ms']} ms > {leg['budget_ms']} ms" for leg in legs if leg["breach"]]
    breaches += [f"voyage {k}: p95 {v['p95_ms']} ms > {v['deadline_ms']} ms" for k, v in voyage.items() if v["breach"]]
    breaches += [f"ask {k}: {v['target']}" for k, v in asks.items() if isinstance(v, dict) and v.get("breach")]
    return {
        "schema": SCHEMA, "generated_at": generated_at, "spec": "Part 10 §10.13; Part 05 §5.12; REQ-C2-23, REQ-D3-25",
        "config": {"cold_prepared": plan.cold, "rerank": plan.rerank, "reranked_pass": RERANK_NOT_RUN,
                   "public_pass": plan.public_url is not None,
                   "concurrency": list(plan.concurrency), "warm_passes": plan.warm_passes,
                   "corpus_documents": plan.corpus_documents,
                   "sets": dict(Counter(q.set for q in plan.queries)), "asks": len(plan.asks)},
        "rows": rows, "legs": legs, "voyage": voyage, "ask": asks, "graduation": flags,
        "graduation_tickets": [f["move"] for f in flags if f["breached"]],
        "breaches": breaches, "operator_steps": list(OPERATOR_STEPS),
        "calls": dict(run.calls), "seeds": len(run.seeds),
        "note": "latency on the VM only (Part 11 §11.4.1); a breach opens a graduation ticket (Part 11 §11.11)",
    }  # fmt: skip


_ROW_KEYS = {"bench", "set", "mode", "pass", "cache", "concurrency", "via", "n", "p50_ms", "p95_ms", "p99_ms",
             "outcomes", "target_ms", "target", "breach", "not_run"}  # fmt: skip
_TOP_KEYS = {"schema", "generated_at", "config", "rows", "legs", "voyage", "ask", "graduation", "breaches",
             "operator_steps", "calls"}  # fmt: skip


def validate(report: Mapping[str, Any]) -> list[str]:
    """The report's schema (``es-bench/1``): what M4c.7 commits and GATE-G3 reads. Empty when valid."""
    problems = [f"missing {k}" for k in sorted(_TOP_KEYS - set(report))]
    if report.get("schema") != SCHEMA:
        problems.append(f"schema is not {SCHEMA}")
    for i, row in enumerate(report.get("rows", [])):
        problems += [f"row {i}: missing {k}" for k in sorted(_ROW_KEYS - set(row))]
        if row.get("cache") not in ("cold", "first", "warm"):
            problems.append(f"row {i}: cache state {row.get('cache')!r}")
        for p in ("p50_ms", "p95_ms", "p99_ms"):
            if row.get(p) is not None and not isinstance(row[p], (int, float)):
                problems.append(f"row {i}: {p} is not a number")
        got = [row.get(p) for p in ("p50_ms", "p95_ms", "p99_ms")]
        if row.get("n", 0) and None not in got and not (got[0] <= got[1] <= got[2]):
            problems.append(f"row {i}: percentiles out of order")
    for part in ("query_embedding", "rerank"):
        if part not in report.get("voyage", {}):
            problems.append(f"voyage: missing {part}")
    for part in ("first_sentence", "turn"):
        if part not in report.get("ask", {}):
            problems.append(f"ask: missing {part}")
    if {f.get("leg") for f in report.get("graduation", [])} != {"dense", "lexical"}:
        problems.append("graduation: the dense and lexical triggers")
    if re.search(r'"q"\s*:', json.dumps(report)):
        problems.append("the report holds query text")
    return problems


# ---- the commands --------------------------------------------------------------------------------------------------


def read_queries(path: Path) -> tuple[list[Query], list[Query]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    queries = [Query(r["set"], r["id"], r["q"]) for r in rows]
    return [q for q in queries if q.set != "GA"], [q for q in queries if q.set == "GA"]


def bm25_gap(path: Path | None) -> Mapping[str, Any] | None:
    """The BM25 gap of a search-gates report (M1.9's ``eval/reports/m1.9-search-gates.json``: dev and test)."""
    if path is None or not path.is_file():
        return None
    found: Mapping[str, Any] = json.loads(path.read_text(encoding="utf-8"))["bm25_gap"]["dev_test"]
    return found


def add_commands(commands: Any) -> None:
    bench = commands.add_parser("bench", help="the benchmark job on the VM (§10.13; an API client)")
    steps = bench.add_subparsers(dest="step", required=True)
    run = steps.add_parser("run", help="every pass of §10.13 against the deployed service; writes the report")
    run.add_argument("--base-url", required=True, help="the service from loopback, e.g. http://127.0.0.1:8000")
    run.add_argument("--public-url", default=None, help="the public name, for one pass")
    run.add_argument("--env-file", type=Path, required=True, help=f"holds {BENCH_KEY} and no other key")
    run.add_argument("--queries", type=Path, required=True, help="the query file `bench queries` wrote (outside git)")
    run.add_argument("--cold", action="store_true", help="the operator prepared the cold state just before")
    run.add_argument(
        "--rerank",
        choices=("off", "on"),
        required=True,
        help="the deployment's rerank_enabled (Part 05 §5.6.3, on es-vm); on is refused (ADR-081)",
    )
    run.add_argument("--corpus-documents", type=int, default=None, help="live documents, for the dense trigger")
    run.add_argument("--bm25", type=Path, default=Path(__file__).resolve().parents[1] / "reports" /
                     "m1.9-search-gates.json", help="the search-gates report with the BM25 gap")  # fmt: skip
    run.add_argument("--out", type=Path, default=None, help="default eval/reports/bench-<date>.json")
    qs = steps.add_parser("queries", help="on the build machine: the query file, outside git")
    qs.add_argument("--dsn", required=True, help="S1's database (read-only)")
    qs.add_argument("--manifest", type=Path, required=True, help="S1's manifest (its watermark)")
    qs.add_argument("--ndoc", type=Path, required=True, help="S1's lexeme frequencies (`es-eval ndoc`)")
    qs.add_argument("--out", type=Path, required=True)


async def _run_async(args: argparse.Namespace, plan: Plan, key: str) -> Run:
    headers = {"Authorization": f"Bearer {key}"}
    timeout = httpx.Timeout(120.0)
    async with httpx.AsyncClient(base_url=args.base_url, headers=headers, timeout=timeout) as client:
        if args.public_url is None:
            return await run_plan(client, plan)
        async with httpx.AsyncClient(base_url=args.public_url, headers=headers, timeout=timeout) as public:
            return await run_plan(client, plan, public)


def command(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- the operator's run on the VM
    from es_eval.keys import read_environment_file  # noqa: PLC0415

    if args.step == "queries":
        return _queries(args)
    key = bench_key(read_environment_file(args.env_file))
    queries, asks = read_queries(args.queries)
    plan = Plan(queries, asks, cold=args.cold, rerank=args.rerank, public_url=args.public_url,
                corpus_documents=args.corpus_documents)  # fmt: skip
    run = asyncio.run(_run_async(args, plan, key))
    report = build_report(run, plan, generated_at=f"{clock.now():%Y-%m-%dT%H:%M:%SZ}", bm25=bm25_gap(args.bm25))
    problems = validate(report)
    out = args.out or Path(__file__).resolve().parents[1] / "reports" / f"bench-{clock.now():%Y-%m-%d}.json"
    out.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"bench: {len(report['rows'])} rows, {len(report['breaches'])} breaches -> {out}")
    for line in report["breaches"]:
        print(f"breach: {line}")
    return 1 if problems else 0


def _queries(args: argparse.Namespace) -> int:  # pragma: no cover -- reads S1 on the build machine
    import psycopg  # noqa: PLC0415

    from es_eval import golden, reference  # noqa: PLC0415
    from es_eval.gaterun import _manifest_pins, _read_ndoc, known_item_queries  # noqa: PLC0415

    reference._outside_git(args.out.parent)
    root = Path(__file__).resolve().parents[1] / "golden"
    gs_t = sorted((i for i in golden.read_golden_file(root / "gs-t.jsonl").items if i["split"] in ("dev", "test")),
                  key=lambda i: str(i["item_id"]))[:120]  # fmt: skip
    gs_k = golden.read_golden_file(root / "gs-k.jsonl").items
    ga = [i for i in golden.read_golden_file(root / "ga.jsonl").items if i["split"] == "dev"][:30]
    watermark, _digest = _manifest_pins(args.manifest)
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        k = known_item_queries(conn, gs_k, _read_ndoc(args.ndoc) or {}, watermark)
    rows = [Query("GS-T", str(i["item_id"]), str(i["text"])) for i in gs_t]
    rows += [Query("GS-K", item, q) for item, q in k]
    rows += [Query("broad", f"broad-{n:03d}", q) for n, q in enumerate(broad_pairs(r.q for r in rows), start=1)]
    rows += [Query("GA", str(i["item_id"]), str(i["text"])) for i in ga]
    args.out.write_text("".join(json.dumps(r.__dict__) + "\n" for r in rows), encoding="utf-8")
    print(f"bench queries: {len(rows)} -> {args.out}")
    return 0
