"""The leg benchmark of the early measurement and its report (spec Part 05 §5.12.2 "Measured" and "Result";
REQ-C2-29; Q-78; open items 5 to 7 of §5.13).

``measure`` runs against a database that ``es_eval.synthetic.load`` filled, connected as ``es_api`` (the API role's
planner settings of §5.1.1), with the product's own legs (``SqlLexicalRetriever``, ``SqlDenseRetriever``), snapshot
(``es.search.pipeline.snapshot``) and pipeline. Each query runs in its own snapshot transaction, as a request does; a
time is the leg's (or the legs') wall time in milliseconds, measured by this process over loopback.

1. **Cold dense** (§5.12.2): when ``evict`` is given, the command restarts the database and drops the OS cache; the hot
   tier of Part 10 §10.2 is then read back with ``pg_prewarm`` (``doc_embeddings`` is not), and the dense leg runs
   at C = 200 over queries of its own, so the rescoring reads ``doc_embeddings`` from disk. Without ``evict`` the
   row is recorded with ``evicted: false``.
2. **Two passes** of: the lexical leg alone per class (one-, two- and three-keyword; the two-keyword case is its own
   row); the dense leg alone at C = 200, 400 and 1,000; both legs in parallel on one exported snapshot (a second
   connection imports it, §5.1.3 step 5) and both in series on one connection; the pipeline's ``hybrid`` steps 2 to 9
   (no rerank; the query vector from FakeVoyage in replay mode) with a second connection free, and with none, which
   takes §5.1.3's free-connection fallback (``search_dense_serial`` counts it). Pass 1 is the first pass, pass 2 warm.

The Voyage rows stay assumed (§5.12.2 "Vendors"). ``report`` compares the warm figures with §5.12.1, derives the
recommendations and states that the report passes no gate.
"""

from __future__ import annotations

import asyncio
import math
import subprocess
from collections.abc import Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from time import perf_counter
from typing import Any

import psycopg
from psycopg import sql
from psycopg_pool import AsyncConnectionPool

from es.clock import SYSTEM_CLOCK
from es.config.search import DenseSettings, load_search_settings
from es.obs.metrics import METRICS
from es.ops.policy import set_policy
from es.search.dense import SqlDenseRetriever
from es.search.lexical import LexicalFilters, SqlLexicalRetriever
from es.search.pipeline import SERIAL_METRIC, PoolConnections, SearchPipeline, SearchRequest, SnapshotView, snapshot
from es.search.query_embedding import QueryEmbedder, QueryVector
from es.search.rerank import Reranker
from es.vendors.voyage import DIMENSION, INPUT_TYPE_QUERY, MODEL
from es_eval.synthetic import F5_TARGETS, Corpus, Query
from tests.fakes.voyage import FakeVoyage, replay_key

__all__ = [
    "BUDGETS",
    "FIXES",
    "LAPTOP",
    "PAGE_TARGETS",
    "build_report",
    "measure",
    "percentile",
    "recommendations",
    "render_markdown",
]

type AsyncConn = psycopg.AsyncConnection[Any]

# §5.12.1: the VM p95 budget of each step (ms), the laptop measurements (p50, p95) and the page targets (p95).
BUDGETS = {"snapshot": 10, "embedding": 300, "lexical": 400, "dense": 350, "combine": 5, "rerank": 400, "freeze": 20}
LAPTOP = {"lexical": (64, 494), "lexical_two": (72, 1_070), "dense": (123, 186)}
PAGE_TARGETS = {"lexical": 450, "hybrid": 800, "hybrid_rerank": 1_200}
CANDIDATES = (200, 400, 1_000)
# Part 10 §10.2's hot tier: search_docs, search_text and their indexes, and the indexes of documents.
_HOT_TIER = """
SELECT c.oid::regclass::text FROM pg_class c
WHERE c.oid IN ('search_docs'::regclass, 'search_text'::regclass)
   OR c.oid IN (SELECT indexrelid FROM pg_index
                WHERE indrelid IN ('search_docs'::regclass, 'search_text'::regclass, 'documents'::regclass))
"""
_EMB_READS = (
    "SELECT coalesce(heap_blks_read, 0), coalesce(heap_blks_hit, 0) FROM pg_statio_user_tables WHERE relname = %s"
)


def percentile(values: Sequence[float], p: float) -> float:
    """The nearest-rank percentile (p in (0, 100]); the 95th of 100 values is the 95th smallest."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def summary(name: str, values: Sequence[float], **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "n": len(values),
        "p50_ms": round(percentile(values, 50), 1),
        "p95_ms": round(percentile(values, 95), 1),
        "max_ms": round(max(values), 1),
    } | extra


async def _timed(action: Callable[[], Awaitable[Any]]) -> tuple[float, Any]:
    began = perf_counter()
    result = await action()
    return (perf_counter() - began) * 1000, result


async def _import(conn: AsyncConn, snapshot_id: str) -> None:
    await conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
    await conn.execute(sql.SQL("SET TRANSACTION SNAPSHOT {}").format(sql.Literal(snapshot_id)))


class _NoSpare(PoolConnections):
    """The pool with no second connection free at once: §5.1.3's fallback runs the dense leg after the lexical one."""

    @asynccontextmanager
    async def spare(self) -> Any:
        yield None


def _bounds(view: SnapshotView, q: Query) -> tuple[LexicalFilters, QueryVector]:
    """The request's filters (the window start of its snapshot only) and its query vector in the active space."""
    if view.window_start is None or view.space_id is None:
        raise RuntimeError("the database has no search window or no active space: run migrate_and_gate first")
    return LexicalFilters(view.window_start), QueryVector(view.space_id, q.vector)


class _Legs:
    def __init__(self, conn: AsyncConn, second: AsyncConn) -> None:
        self.conn, self.second = conn, second
        self.lexical = SqlLexicalRetriever()
        self.dense = {c: SqlDenseRetriever(DenseSettings(candidates=c)) for c in CANDIDATES}

    async def lexical_alone(self, q: Query) -> tuple[float, int]:
        async with snapshot(self.conn) as view:
            filters, _ = _bounds(view, q)
            ms, result = await _timed(lambda: self.lexical.retrieve(self.conn, q.text, filters))
        return ms, (result.levels[0].matched if result.levels else 0)

    async def dense_alone(self, q: Query, c: int) -> float:
        async with snapshot(self.conn) as view:
            filters, vector = _bounds(view, q)
            ms, _ = await _timed(
                lambda: self.dense[c].retrieve(self.conn, vector, filters, active_space_id=vector.space_id)
            )
        return ms

    async def both(self, q: Query, *, parallel: bool) -> float:
        async with snapshot(self.conn, export=parallel) as view:
            filters, vector = _bounds(view, q)
            space = vector.space_id
            if not parallel:
                lexical = lambda: self.lexical.retrieve(self.conn, q.text, filters)  # noqa: E731
                dense = lambda: self.dense[200].retrieve(self.conn, vector, filters, active_space_id=space)  # noqa: E731
                ms_l, _ = await _timed(lexical)
                ms_d, _ = await _timed(dense)
                return ms_l + ms_d

            async def legs() -> Any:  # the pipeline pays the second connection's snapshot import too
                await _import(self.second, str(view.snapshot_id))
                return await asyncio.gather(
                    self.lexical.retrieve(self.conn, q.text, filters),
                    self.dense[200].retrieve(self.second, vector, filters, active_space_id=space),
                )

            ms, _ = await _timed(legs)
            await self.second.execute("COMMIT")
        return ms


def _replay(queries: Sequence[Query]) -> FakeVoyage:
    """FakeVoyage in replay mode over the queries' story vectors (``tests/fakes/voyage.py``: the recorded fake)."""
    recordings = {
        replay_key(MODEL, DIMENSION, INPUT_TYPE_QUERY, q.text): tuple(float(x) for x in q.vector) for q in queries
    }
    return FakeVoyage(mode="replay", recordings=recordings)


async def _pipeline(dsn_api: str, queries: Sequence[Query], *, spare: bool) -> tuple[list[float], int]:
    fake = _replay(queries)
    settings = load_search_settings()
    settings = replace(settings, rerank=replace(settings.rerank, rerank_enabled=False))
    async with AsyncConnectionPool(dsn_api, min_size=2, max_size=2, kwargs={"autocommit": True}, open=False) as pool:
        await pool.wait()
        connections = PoolConnections(pool) if spare else _NoSpare(pool)
        pipeline = SearchPipeline(
            connections,
            QueryEmbedder(lambda: fake),
            Reranker(lambda: fake, settings=settings.rerank),
            settings=settings,
        )
        before = METRICS.snapshot().get(SERIAL_METRIC, 0)
        times: list[float] = []
        for q in queries:
            began = perf_counter()
            result = await pipeline.search(SearchRequest(q.text, mode="hybrid"))
            ms = (perf_counter() - began) * 1000
            if result.served != "hybrid":
                raise RuntimeError(f"the pipeline served {result.served}: the recorded embedding was not used")
            times.append(ms)
        return times, METRICS.snapshot().get(SERIAL_METRIC, 0) - before


async def _prewarm(dsn_owner: str) -> list[str]:
    async with await psycopg.AsyncConnection.connect(dsn_owner, autocommit=True) as conn:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS pg_prewarm")
        relations = [str(r[0]) for r in await (await conn.execute(_HOT_TIER)).fetchall()]
        for rel in relations:
            await conn.execute("SELECT pg_prewarm(%s::regclass)", [rel])
    return relations


async def _ready(dsn: str, timeout_s: float = 180) -> None:
    deadline = perf_counter() + timeout_s
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(dsn, connect_timeout=5) as conn:
                await conn.execute("SELECT 1")
                return
        except psycopg.OperationalError:
            if perf_counter() > deadline:
                raise
            await asyncio.sleep(2)


async def _record_opt_out(dsn_owner: str) -> None:
    """The precondition of every Voyage stage (Part 02 §2.10), through the audited command path: the throwaway
    database's recorded opt-out lets the query embedder call the recorded fake."""
    async with await psycopg.AsyncConnection.connect(dsn_owner, autocommit=True) as conn:
        row = await (
            await conn.execute("SELECT value FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
        ).fetchone()
        if row is None:
            at = SYSTEM_CLOCK.now().strftime("%Y-%m-%dT%H:%M:%SZ")
            await set_policy(
                conn, "voyage_training_opt_out_at", at, actor="early-vm", reason="synthetic benchmark database (M1.11)"
            )


async def _conn(dsn: str) -> AsyncConn:
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True)


async def measure(
    dsn_api: str,
    dsn_owner: str,
    corpus: Corpus,
    *,
    per_class: int = 40,
    cold: int = 100,
    evict: str | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Every measurement of §5.12.2's "Measured" row (see the module docstring); returns the report's fields."""
    await _record_opt_out(dsn_owner)
    classes = {k: corpus.queries(k, per_class) for k in (1, 2, 3)}
    hybrid = classes[1] + classes[2] + classes[3]  # every class: the broad one-keyword queries are the slowest (F5)
    out: dict[str, Any] = {"queries": {str(k): len(v) for k, v in classes.items()}, "rows": [], "cold": {}}
    if evict:
        log(f"bench: evicting caches: {evict}")
        subprocess.run(evict, shell=True, check=True)  # noqa: S602 -- the operator's own command line, never request text
        await _ready(dsn_owner)
    out["prewarmed"] = await _prewarm(dsn_owner)
    async with await _conn(dsn_api) as conn, await _conn(dsn_api) as second:
        legs = _Legs(conn, second)
        before = await (await conn.execute(_EMB_READS, ["doc_embeddings"])).fetchone()
        cold_times = [await legs.dense_alone(q, 200) for q in corpus.queries(2, cold, stream=1)]
        await conn.execute("SELECT pg_stat_force_next_flush()")  # this backend's pending block counts
        after = await (await conn.execute(_EMB_READS, ["doc_embeddings"])).fetchone()
        if before is None or after is None:
            raise RuntimeError("pg_statio_user_tables has no doc_embeddings row")
        out["cold"] = summary(
            "dense leg, doc_embeddings out of cache, C = 200",
            cold_times,
            evicted=bool(evict),
            blocks_read=int(after[0] - before[0]),
            blocks_hit=int(after[1] - before[1]),
        )
        log(f"bench: cold dense {out['cold']}")
        for pass_no in (1, 2):
            rows: list[dict[str, Any]] = []
            matched: dict[str, list[int]] = {}
            every: list[float] = []
            for k, queries in classes.items():
                pairs = [await legs.lexical_alone(q) for q in queries]
                every += [ms for ms, _ in pairs]
                matched[str(k)] = [m for _, m in pairs]
                rows.append(summary(f"lexical leg, {k}-keyword", [ms for ms, _ in pairs], step="lexical", keywords=k))
            rows.insert(0, summary("lexical leg, all classes", every, step="lexical"))
            for c in CANDIDATES:
                times = [await legs.dense_alone(q, c) for q in hybrid]
                rows.append(summary(f"dense leg, C = {c}", times, step="dense", candidates=c))
            rows.append(
                summary(
                    "both legs in parallel", [await legs.both(q, parallel=True) for q in hybrid], step="legs_parallel"
                )
            )
            rows.append(
                summary("both legs in series", [await legs.both(q, parallel=False) for q in hybrid], step="legs_series")
            )
            for spare in (True, False):
                times, serial = await _pipeline(dsn_api, hybrid, spare=spare)
                name = "hybrid steps 2-9, second connection free" if spare else "hybrid steps 2-9, no free connection"
                rows.append(summary(name, times, step="pipeline", fallback=not spare, serial_count=serial))
            for row in rows:
                row["pass"] = pass_no
                log(f"bench: pass {pass_no} {row}")
            out["rows"] += rows
            if pass_no == 1:
                out["matched"] = matched
    return out


# ---- the report ------------------------------------------------------------------------------------------------


def _row(rows: Sequence[dict[str, Any]], name: str, pass_no: int = 2) -> dict[str, Any]:
    return next(r for r in rows if r["name"] == name and r["pass"] == pass_no)


def match_counts(matched: dict[str, list[int]]) -> dict[str, Any]:
    """The achieved matches ranked per class (capped at 5,001, as 07_C2 F5 counted them) against F5's."""
    out = {}
    for k, values in matched.items():
        target = F5_TARGETS[int(k)]
        out[k] = {
            "p50": percentile(values, 50),
            "p95": percentile(values, 95),
            "capped": sum(v > 5_000 for v in values),
            "n": len(values),
            "f5_p50": target[0],
            "f5_p95": target[1],
        }
    return out


def page_sums(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """§5.12.1's page sums with the measured warm leg p95s in place of the leg budgets (other steps at budget)."""
    lexical = _row(rows, "lexical leg, all classes")["p95_ms"]
    parallel, series = _row(rows, "both legs in parallel")["p95_ms"], _row(rows, "both legs in series")["p95_ms"]
    rest = BUDGETS["snapshot"] + BUDGETS["combine"] + BUDGETS["freeze"]
    return {
        "lexical first page": {"target_ms": PAGE_TARGETS["lexical"], "sum_ms": round(rest + lexical, 1)},
        "hybrid without rerank, legs in parallel": {
            "target_ms": PAGE_TARGETS["hybrid"],
            "sum_ms": round(rest + BUDGETS["embedding"] + parallel, 1),
        },
        "hybrid without rerank, legs in series": {
            "target_ms": PAGE_TARGETS["hybrid"],
            "sum_ms": round(rest + BUDGETS["embedding"] + series, 1),
        },
        "hybrid with rerank, legs in parallel": {
            "target_ms": PAGE_TARGETS["hybrid_rerank"],
            "sum_ms": round(rest + BUDGETS["embedding"] + parallel + BUDGETS["rerank"], 1),
        },
        "hybrid with rerank, legs in series": {
            "target_ms": PAGE_TARGETS["hybrid_rerank"],
            "sum_ms": round(rest + BUDGETS["embedding"] + series + BUDGETS["rerank"], 1),
        },
    }


# The fixes in §5.12.1's, §5.12.2's and §5.12.3's own words, in the order they apply (the JSON carries the codes).
FIXES = {
    "w30-then-gate-g3": "hybrid with rerank misses 1.2 s on the sum: first W = 30 (§5.12.1), then the operator's "
    "disposition at GATE-G3",
    "dense-graduation": "dense VM p95 above 350 ms: §5.12.3's dense graduation (HNSW on the 512-dimension prefix)",
    "cold-rescoring": "doc_embeddings out of cache misses the dense budget: fewer rescoring candidates or a "
    "512-dimension rescoring copy (§5.12.2)",
    "lexical-spike": "lexical VM p95 above 400 ms: §5.12.3's lexical trigger, a one-ticket pg_textsearch spike "
    "behind LexicalRetriever",
    "lexical-page-risk": "lexical first page over 450 ms on the sum: Q-78's disclosed risk (§5.12.1); the row "
    "stays and M4c.7 decides on the production corpus",
    "none-due": "no fix is due on synthetic data: every measured leg is within its budget; M4c.7 re-measures on the "
    "production corpus (W = 30, then GATE-G3, if hybrid with rerank misses 1.2 s there)",
}


def recommendations(measured: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Step-budget readings and the order of fixes before M4c, by the spec's rules (codes of ``FIXES``)."""
    rows = measured["rows"]
    p95 = {
        "lexical": _row(rows, "lexical leg, all classes")["p95_ms"],
        "lexical, 2-keyword": _row(rows, "lexical leg, 2-keyword")["p95_ms"],
        **{f"dense, C = {c}": _row(rows, f"dense leg, C = {c}")["p95_ms"] for c in CANDIDATES},
        "dense, doc_embeddings out of cache": measured["cold"]["p95_ms"],
    }
    budgets = []
    for step, value in p95.items():
        budget = BUDGETS["lexical" if step.startswith("lexical") else "dense"]
        budgets.append(
            {
                "step": step,
                "p95_ms": value,
                "budget_ms": budget,
                "within": value <= budget,
                "proposed_budget_ms": budget if value <= budget else math.ceil(value / 10) * 10,
            }
        )
    sums = page_sums(rows)
    rerank = sums["hybrid with rerank, legs in parallel"]
    due = [
        ("w30-then-gate-g3", rerank["sum_ms"] > rerank["target_ms"]),
        ("dense-graduation", p95["dense, C = 200"] > BUDGETS["dense"]),
        (  # only a reading taken after the eviction says anything about the cold table
            "cold-rescoring",
            bool(measured["cold"].get("evicted")) and p95["dense, doc_embeddings out of cache"] > BUDGETS["dense"],
        ),
        ("lexical-spike", p95["lexical"] > BUDGETS["lexical"]),  # §5.12.3: the leg's p95; 2-keyword is a reading
        ("lexical-page-risk", sums["lexical first page"]["sum_ms"] > PAGE_TARGETS["lexical"]),
    ]
    fixes = [{"fix": code} for code, hit in due if hit] or [{"fix": "none-due"}]
    return {"step_budgets": budgets, "order_of_fixes": fixes}


def build_report(date: str, vm: dict[str, Any], corpus: dict[str, Any], measured: dict[str, Any]) -> dict[str, Any]:
    """The committed report (``eval/reports/early-vm-<date>.json``): numbers and labels only."""
    return {
        "report": "early-vm",
        "requirement": "REQ-C2-29",
        "date": date,
        "passes_gate": False,
        "why_no_gate": 'synthetic text and vectors (Part 05 §5.12.2 "Result")',
        "voyage": "recorded fake (replay mode): the query-embedding and rerank rows of §5.12.1 stay assumed",
        "vm": vm,
        "corpus": corpus,
        "budgets_ms": BUDGETS,
        "laptop_ms": LAPTOP,
        "match_counts": match_counts(measured["matched"]),
        "measurements": measured,
        "page_sums": page_sums(measured["rows"]),
        "recommendations": recommendations(measured),
    }


def render_markdown(report: dict[str, Any]) -> str:
    """The short summary beside the JSON report (numbers and labels only)."""
    vm, corpus = report["vm"], report["corpus"]
    lines = [
        f"# Early measurement on a throwaway VM ({report['date']})",
        "",
        "REQ-C2-29 (Part 05 §5.12.2, Q-78). **This report passes no gate**: text and vectors are synthetic. "
        "Voyage is the recorded fake, so the two Voyage rows of §5.12.1 stay assumed.",
        "",
        f"- VM: {vm['class']} in {vm.get('zone', '?')}, {vm.get('disk', '?')}, created {vm.get('created_at', '?')}, "
        f"deleted {vm.get('deleted_at', '?')} with its disk (same UTC day: {vm.get('deleted_same_day', '?')})",
        f"- Corpus: {corpus['documents']:,} synthetic documents, seed {corpus['seed']}, "
        f"hash {corpus['corpus_hash'][:16]}",
        "- Layout: the search tables are freshly packed (`VACUUM FULL`, GIN built once), tighter than production's "
        "after months of updates; the readings carry no bloat.",
        "- Each pass runs the same queries, and C = 400 and 1,000 follow C = 200 on them, so later rows start warmer.",
        "",
        "## Achieved match counts (matches ranked, capped at 5,001; 07_C2 F5 in brackets)",
        "",
        "| keywords | p50 | p95 | capped | n |",
        "|---|---|---|---|---|",
    ]
    for k, m in report["match_counts"].items():
        lines.append(f"| {k} | {m['p50']} ({m['f5_p50']}) | {m['p95']} ({m['f5_p95']}) | {m['capped']} | {m['n']} |")
    lines += [
        "",
        "## Measurements (ms; pass 2 is warm, pass 1 the first pass)",
        "",
        "| measurement | pass | n | p50 | p95 | §5.12.1 |",
        "|---|---|---|---|---|---|",
    ]
    for row in report["measurements"]["rows"]:
        budget = BUDGETS.get(row.get("step", ""), "")
        lines.append(f"| {row['name']} | {row['pass']} | {row['n']} | {row['p50_ms']} | {row['p95_ms']} | {budget} |")
    cold = report["measurements"]["cold"]
    lines.append(
        f"| {cold['name']} (evicted: {cold['evicted']}, blocks read {cold['blocks_read']}) | cold | "
        f"{cold['n']} | {cold['p50_ms']} | {cold['p95_ms']} | 350 |"
    )
    lines += [
        "",
        "## Page sums (warm leg p95 in place of the leg budgets)",
        "",
        "| page | sum | target |",
        "|---|---|---|",
    ]
    lines += [f"| {k} | {v['sum_ms']} | {v['target_ms']} |" for k, v in report["page_sums"].items()]
    lines += [
        "",
        "## Recommended step budgets (warm p95 against §5.12.1; C follows rho, REQ-C2-09, at M1.9)",
        "",
        "| step | p95 | budget | within | recommended budget |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {b['step']} | {b['p95_ms']} | {b['budget_ms']} | {b['within']} | {b['proposed_budget_ms']} |"
        for b in report["recommendations"]["step_budgets"]
    ]
    lines += ["", "## Order of fixes before M4c", ""]
    lines += [f"{i}. {FIXES[f['fix']]}" for i, f in enumerate(report["recommendations"]["order_of_fixes"], 1)]
    return "\n".join(lines) + "\n"
