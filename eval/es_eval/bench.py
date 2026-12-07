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

Every timed request ends as exactly one **outcome** (M1.11a): ``ok``; ``timeout`` (the server cancelled a statement,
``statement_timeout`` of the API role, Part 03 §3.1.1); ``unavailable`` (a connection the server ended, or
``RetrievalUnavailableError`` from any other cause); ``refused`` (any other error, or a request not served in the
mode its row measures). The underlying cause decides: a ``RetrievalUnavailableError`` raised from a ``QueryCanceled``
is a ``timeout``. A row carries each outcome's count and share, and its percentiles twice: over the ``ok`` requests and
over all of them, each other request at its elapsed time. A connection the server ended is replaced before the next
request, so one failure never runs into the rest of the row, and a failed row never stops the run; only a setup
failure does (``SetupError``: no search window or no active space; the database not ready; the gate).

After both passes, the plans of the slowest and the fastest one-keyword queries of pass 1 are captured with
``EXPLAIN (ANALYZE, BUFFERS)`` of §5.2.3's statement (synthetic words only), with each word's document count.

The Voyage rows stay assumed (§5.12.2 "Vendors"). ``report`` compares the warm figures with §5.12.1, derives the
recommendations and states that the report passes no gate.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import subprocess
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Any

import psycopg
from psycopg_pool import AsyncConnectionPool

from es.clock import SYSTEM_CLOCK
from es.config.search import DenseSettings, load_search_settings
from es.obs.metrics import METRICS
from es.ops.policy import set_policy
from es.search.dense import SqlDenseRetriever
from es.search.lexical import LexicalFilters, SqlLexicalRetriever, level_sql
from es.search.pipeline import (
    SERIAL_METRIC,
    PoolConnections,
    SearchPipeline,
    SearchRequest,
    SnapshotView,
    parallel_legs,
    snapshot,
)
from es.search.query_embedding import QueryEmbedder, QueryVector, RetrievalUnavailableError
from es.search.rerank import Reranker
from es.vendors.voyage import DIMENSION, INPUT_TYPE_QUERY, MODEL
from es_eval.synthetic import F5_TARGETS, Corpus, Query
from tests.fakes.voyage import FakeVoyage, replay_key

__all__ = [
    "BUDGETS",
    "FIXES",
    "LAPTOP",
    "OUTCOMES",
    "PAGE_TARGETS",
    "NotServed",
    "SetupError",
    "Timed",
    "build_report",
    "measure",
    "outcome",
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


OUTCOMES = ("ok", "timeout", "unavailable", "refused")


class SetupError(RuntimeError):
    """The run cannot measure at all (no search window or no active space): it stops, unlike a failed request."""


class NotServed(RuntimeError):
    """A request served in another mode than the one its row measures (``refused``)."""


def _causes(error: BaseException) -> list[BaseException]:
    """``error`` and the errors under it (``__cause__``, else ``__context__``), outermost first."""
    chain: list[BaseException] = []
    at: BaseException | None = error
    while at is not None and all(at is not seen for seen in chain):
        chain.append(at)
        at = at.__cause__ if at.__cause__ is not None else at.__context__
    return chain


# The errors that end the session: the connection class (08), the server's shutdowns and the session timeouts (57P,
# 25P03, 25P04; the last two psycopg maps to ``InternalError``). Other ``OperationalError``s (a deadlock, a lock not
# available, out of resources) leave the connection usable and are ``refused``.
_ENDED = (
    psycopg.errors.ConnectionException,
    psycopg.errors.AdminShutdown,
    psycopg.errors.CrashShutdown,
    psycopg.errors.CannotConnectNow,
    psycopg.errors.DatabaseDropped,
    psycopg.errors.IdleSessionTimeout,
    psycopg.errors.IdleInTransactionSessionTimeout,
    psycopg.errors.TransactionTimeout,
)


def _ended(error: BaseException) -> bool:
    """A connection the server (or the network) ended: one of ``_ENDED``, or an ``OperationalError`` without a
    SQLSTATE, which psycopg raises client-side when the connection is lost."""
    if isinstance(error, _ENDED):
        return True
    return isinstance(error, psycopg.OperationalError) and getattr(error, "sqlstate", None) is None


def outcome(error: BaseException | None) -> str:
    """The outcome of one request by its underlying cause: a cancelled statement anywhere under the error is a
    ``timeout`` (a ``QueryCanceled`` is also an ``OperationalError``, so it is tested first); a connection the server
    ended (``_ended``, e.g. ``IdleInTransactionSessionTimeout``) or ``RetrievalUnavailableError`` from any other cause
    is ``unavailable``; anything else is ``refused``."""
    if error is None:
        return "ok"
    chain = _causes(error)
    if any(isinstance(e, psycopg.errors.QueryCanceled) for e in chain):
        return "timeout"
    if any(_ended(e) or isinstance(e, RetrievalUnavailableError) for e in chain):
        return "unavailable"
    return "refused"


def _cause_name(error: BaseException) -> str:
    """The innermost database error's class name (the underlying cause), else the error's own."""
    database = [e for e in _causes(error) if isinstance(e, psycopg.Error)]
    return type(database[-1] if database else error).__name__


@dataclass(frozen=True, slots=True)
class Timed:
    """One timed request: its elapsed milliseconds, its outcome, what it returned (``ok`` only) and its cause."""

    ms: float
    outcome: str = "ok"
    value: Any = None
    cause: str | None = None


class _Watch:
    """The timed part of a request: from ``start`` (else creation) to ``stop`` (else now)."""

    def __init__(self) -> None:
        self.began: float = perf_counter()
        self.ended: float | None = None

    def start(self) -> None:
        self.began = perf_counter()

    def stop(self) -> None:
        self.ended = perf_counter()

    @property
    def ms(self) -> float:
        return ((self.ended if self.ended is not None else perf_counter()) - self.began) * 1000


async def _request(body: Callable[[_Watch], Awaitable[Any]]) -> Timed:
    """Run one request; any failure but ``SetupError`` becomes its outcome, at the time it took."""
    watch = _Watch()
    try:
        value = await body(watch)
    except SetupError:
        raise
    except Exception as exc:  # every other failure is a measured outcome (deliverable 1), never the run's end
        return Timed(watch.ms, outcome(exc), None, _cause_name(exc))
    return Timed(watch.ms, "ok", value)


def _ms(result: Timed | float) -> float:
    return result.ms if isinstance(result, Timed) else float(result)


def summary(name: str, results: Sequence[Timed | float], **extra: Any) -> dict[str, Any]:
    """A row: its outcome counts and shares, and p50 / p95 / max twice, over the ``ok`` requests (``p95_ms``; None
    when none ended ``ok``) and over all of them (``p95_all_ms``). A bare number is an ``ok`` request."""
    timed = [r if isinstance(r, Timed) else Timed(float(r)) for r in results]
    counts = {o: sum(r.outcome == o for r in timed) for o in OUTCOMES}
    ok = [r.ms for r in timed if r.outcome == "ok"]
    every = [r.ms for r in timed]
    row: dict[str, Any] = {
        "name": name,
        "n": len(timed),
        "outcomes": counts,
        "shares": {o: round(c / len(timed), 4) if timed else 0.0 for o, c in counts.items()},
        "p50_ms": round(percentile(ok, 50), 1) if ok else None,
        "p95_ms": round(percentile(ok, 95), 1) if ok else None,
        "max_ms": round(max(ok), 1) if ok else None,
        "p50_all_ms": round(percentile(every, 50), 1) if every else None,
        "p95_all_ms": round(percentile(every, 95), 1) if every else None,
        "max_all_ms": round(max(every), 1) if every else None,
    }
    causes = Counter(r.cause for r in timed if r.cause is not None)
    if causes:
        row["causes"] = dict(sorted(causes.items()))
    return row | extra


async def _conn(dsn: str) -> AsyncConn:
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True)


class _NoSpare(PoolConnections):
    """The pool with no second connection free at once: §5.1.3's fallback runs the dense leg after the lexical one."""

    @asynccontextmanager
    async def spare(self) -> Any:
        yield None


def _bounds(view: SnapshotView, q: Query) -> tuple[LexicalFilters, QueryVector]:
    """The request's filters (the window start of its snapshot only) and its query vector in the active space."""
    if view.window_start is None or view.space_id is None:
        raise SetupError("the database has no search window or no active space: run migrate_and_gate first")
    return LexicalFilters(view.window_start), QueryVector(view.space_id, q.vector)


class _Legs:
    """The legs on two connections of ``es_api``. With ``dsn``, a connection the server ended (or one left in a
    transaction that will not roll back) is replaced before the next request (``replaced`` counts them)."""

    def __init__(self, conn: AsyncConn, second: AsyncConn, dsn: str | None = None) -> None:
        self.conn, self.second, self.dsn = conn, second, dsn
        self.replaced = 0
        self.lexical = SqlLexicalRetriever()
        self.dense = {c: SqlDenseRetriever(DenseSettings(candidates=c)) for c in CANDIDATES}

    async def _usable(self, conn: AsyncConn) -> AsyncConn:
        if not conn.closed and conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            with contextlib.suppress(psycopg.Error):
                await conn.execute("ROLLBACK")
        if not conn.closed and conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
            return conn
        if self.dsn is None:
            raise SetupError("a connection was lost and there is no dsn to replace it")
        with contextlib.suppress(psycopg.Error):
            await conn.close()
        self.replaced += 1
        return await _conn(self.dsn)

    async def fresh(self) -> None:
        self.conn = await self._usable(self.conn)
        self.second = await self._usable(self.second)

    async def close(self) -> None:
        for conn in (self.conn, self.second):
            with contextlib.suppress(psycopg.Error):
                await conn.close()

    async def lexical_alone(self, q: Query) -> Timed:
        """The leg's time; ``value`` is level 1's matches counted (capped at 5,001)."""
        await self.fresh()

        async def body(watch: _Watch) -> int:
            async with snapshot(self.conn) as view:
                filters, _ = _bounds(view, q)
                watch.start()
                result = await self.lexical.retrieve(self.conn, q.text, filters)
                watch.stop()
            return result.levels[0].matched if result.levels else 0

        return await _request(body)

    async def dense_alone(self, q: Query, c: int) -> Timed:
        await self.fresh()

        async def body(watch: _Watch) -> None:
            async with snapshot(self.conn) as view:
                filters, vector = _bounds(view, q)
                watch.start()
                await self.dense[c].retrieve(self.conn, vector, filters, active_space_id=vector.space_id)
                watch.stop()

        return await _request(body)

    async def both(self, q: Query, *, parallel: bool) -> Timed:
        """Both legs on one snapshot: in parallel through the product's own runner (``parallel_legs``: the second
        connection imports the snapshot, which the time includes), or in series on one connection (the two leg
        times added)."""
        await self.fresh()

        async def body(watch: _Watch) -> float | None:
            async with snapshot(self.conn, export=parallel) as view:
                filters, vector = _bounds(view, q)
                space = vector.space_id

                def lexical(conn: AsyncConn) -> Awaitable[Any]:
                    return self.lexical.retrieve(conn, q.text, filters)

                def dense(conn: AsyncConn) -> Awaitable[Any]:
                    return self.dense[200].retrieve(conn, vector, filters, active_space_id=space)

                if not parallel:
                    watch.start()
                    await lexical(self.conn)
                    lexical_ms = watch.ms
                    watch.start()
                    await dense(self.conn)
                    return lexical_ms + watch.ms
                watch.start()
                legs = await parallel_legs(self.conn, self.second, str(view.snapshot_id), lexical, dense)
                watch.stop()
                if legs is None:
                    raise NotServed("the snapshot import failed: the legs would have run in series")
            return None

        timed = await _request(body)
        if timed.outcome == "ok" and timed.value is not None:  # in series: the sum of the two leg times
            return Timed(timed.value)
        return timed


def _replay(queries: Sequence[Query]) -> FakeVoyage:
    """FakeVoyage in replay mode over the queries' story vectors (``tests/fakes/voyage.py``: the recorded fake)."""
    recordings = {
        replay_key(MODEL, DIMENSION, INPUT_TYPE_QUERY, q.text): tuple(float(x) for x in q.vector) for q in queries
    }
    return FakeVoyage(mode="replay", recordings=recordings)


async def _pipeline(dsn_api: str, queries: Sequence[Query], *, spare: bool) -> tuple[list[Timed], int]:
    """The pipeline's ``hybrid`` steps 2 to 9 per query; a request served in another mode is ``refused`` (the recorded
    embedding was not used). The pool replaces a connection the server ended."""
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
        times: list[Timed] = []
        for q in queries:

            async def body(watch: _Watch, q: Query = q) -> None:
                result = await pipeline.search(SearchRequest(q.text, mode="hybrid"))
                watch.stop()
                if result.served != "hybrid":
                    raise NotServed(f"the pipeline served {result.served}: the recorded embedding was not used")

            times.append(await _request(body))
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


# The captured plans: the statement of §5.2.3 for one word, as the API role runs it (its settings and timeout).
_EXPLAIN = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "
_SHAPE = "EXPLAIN (FORMAT JSON) "  # the plan chosen, not executed
_DF = (
    "SELECT count(*) FROM search_text WHERE tsv @@ %(tq)s::tsquery AND listable AND published_at >= %(lo)s"  # eligible
)
PLANS = 3  # the slowest and the fastest one-keyword queries of pass 1


def _plan_nodes(plan: dict[str, Any]) -> list[str]:
    """The plan's scan nodes, depth first (``Index Scan:search_text_pub``, ``Bitmap Index Scan:search_text_tsv``)."""
    out: list[str] = []

    def walk(node: dict[str, Any]) -> None:
        if node["Node Type"].endswith("Scan") and node["Node Type"] != "CTE Scan":
            out.append(node["Node Type"] + (f":{node['Index Name']}" if "Index Name" in node else ""))
        for child in node.get("Plans", []):
            walk(child)

    walk(plan)
    return out


async def _plans(dsn_api: str, words: Sequence[str]) -> list[dict[str, Any]]:
    """``EXPLAIN (ANALYZE, BUFFERS)`` of the level-1 statement for each one-keyword query, with its document count;
    a plan that fails (e.g. the statement timeout) is recorded with its outcome."""
    out: list[dict[str, Any]] = []
    async with await _conn(dsn_api) as conn:
        for word in words:
            entry: dict[str, Any] = {"query": word}
            try:
                async with snapshot(conn) as view:
                    if view.window_start is None:
                        raise SetupError("the database has no search window")
                    tq = (
                        await (
                            await conn.execute("SELECT websearch_to_tsquery('english', %s)::text", [word])
                        ).fetchone()
                        or [""]
                    )[0]
                    statement = level_sql(LexicalFilters(view.window_start), exclude_level1=False)
                    row = await (
                        await conn.execute(_EXPLAIN + statement, {"tq": tq, "lo": view.window_start})
                    ).fetchone()
                    df = await (await conn.execute(_DF, {"tq": tq, "lo": view.window_start})).fetchone()
                plan = row[0][0] if row else {}
                top = plan.get("Plan", {})
                entry |= {
                    "document_count": int(df[0]) if df else None,
                    "execution_ms": round(float(plan.get("Execution Time", 0.0)), 1),
                    "shared_hit": top.get("Shared Hit Blocks"),
                    "shared_read": top.get("Shared Read Blocks"),
                    "scans": _plan_nodes(top),
                    "outcome": "ok",
                }
            except SetupError:
                raise
            except Exception as exc:  # a plan that cannot be read is recorded, never the run's end
                await _legs_rollback(conn)
                entry |= {"outcome": outcome(exc), "cause": _cause_name(exc)}
                if entry["outcome"] == "timeout":  # the statement outlived the role's timeout: keep the plan's shape
                    entry["scans"] = await _plan_shape(conn, word)
            out.append(entry)
    return out


async def _plan_shape(conn: AsyncConn, word: str) -> list[str] | None:
    """The scan nodes of the plan chosen for one word, without executing it (plain ``EXPLAIN``): what a capture that
    ran past the API role's statement timeout still records, under the same role and settings."""
    try:
        async with snapshot(conn) as view:
            if view.window_start is None:
                return None
            tq = (
                await (await conn.execute("SELECT websearch_to_tsquery('english', %s)::text", [word])).fetchone()
                or [""]
            )[0]
            statement = level_sql(LexicalFilters(view.window_start), exclude_level1=False)
            row = await (await conn.execute(_SHAPE + statement, {"tq": tq, "lo": view.window_start})).fetchone()
        return _plan_nodes(row[0][0]["Plan"]) if row else None
    except Exception:  # the shape is a diagnostic: its failure is recorded as no shape
        await _legs_rollback(conn)
        return None


async def _legs_rollback(conn: AsyncConn) -> None:
    with contextlib.suppress(psycopg.Error):
        await conn.execute("ROLLBACK")


async def _cold(legs: _Legs, corpus: Corpus, cold: int, *, evicted: bool) -> dict[str, Any]:
    """The dense leg at C = 200 over queries of its own, with doc_embeddings' blocks read and hit meanwhile."""
    before = await (await legs.conn.execute(_EMB_READS, ["doc_embeddings"])).fetchone()
    times = [await legs.dense_alone(q, 200) for q in corpus.queries(2, cold, stream=1)]
    await legs.fresh()
    await legs.conn.execute("SELECT pg_stat_force_next_flush()")  # this backend's pending block counts
    after = await (await legs.conn.execute(_EMB_READS, ["doc_embeddings"])).fetchone()
    if before is None or after is None:
        raise SetupError("pg_statio_user_tables has no doc_embeddings row")
    return summary(
        "dense leg, doc_embeddings out of cache, C = 200",
        times,
        evicted=evicted,
        blocks_read=int(after[0] - before[0]),
        blocks_hit=int(after[1] - before[1]),
    )


async def _one_pass(
    legs: _Legs, dsn_api: str, classes: dict[int, list[Query]]
) -> tuple[list[dict[str, Any]], dict[str, list[int]], dict[str, float]]:
    """One pass of every row; also the matches of each ``ok`` lexical request per class and each one-keyword query's
    time."""
    hybrid = classes[1] + classes[2] + classes[3]  # every class: the broad one-keyword queries are the slowest (F5)
    rows: list[dict[str, Any]] = []
    matched: dict[str, list[int]] = {}
    every: list[Timed] = []
    one_keyword: dict[str, float] = {}
    for k, queries in classes.items():
        results = [await legs.lexical_alone(q) for q in queries]
        every += results
        matched[str(k)] = [r.value for r in results if r.outcome == "ok"]
        if k == 1:
            one_keyword = {q.text: r.ms for q, r in zip(queries, results, strict=True)}
        rows.append(summary(f"lexical leg, {k}-keyword", results, step="lexical", keywords=k))
    rows.insert(0, summary("lexical leg, all classes", every, step="lexical"))
    for c in CANDIDATES:
        times = [await legs.dense_alone(q, c) for q in hybrid]
        rows.append(summary(f"dense leg, C = {c}", times, step="dense", candidates=c))
    parallel = [await legs.both(q, parallel=True) for q in hybrid]
    rows.append(summary("both legs in parallel", parallel, step="legs_parallel"))
    series = [await legs.both(q, parallel=False) for q in hybrid]
    rows.append(summary("both legs in series", series, step="legs_series"))
    for spare in (True, False):
        times, serial = await _pipeline(dsn_api, hybrid, spare=spare)
        name = "hybrid steps 2-9, second connection free" if spare else "hybrid steps 2-9, no free connection"
        rows.append(summary(name, times, step="pipeline", fallback=not spare, serial_count=serial))
    return rows, matched, one_keyword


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
    out: dict[str, Any] = {"queries": {str(k): len(v) for k, v in classes.items()}, "rows": [], "cold": {}}
    if evict:
        log(f"bench: evicting caches: {evict}")
        subprocess.run(evict, shell=True, check=True)  # noqa: S602 -- the operator's own command line, never request text
        await _ready(dsn_owner)
    out["prewarmed"] = await _prewarm(dsn_owner)
    legs = _Legs(await _conn(dsn_api), await _conn(dsn_api), dsn_api)
    one_keyword: dict[str, float] = {}
    try:
        out["cold"] = await _cold(legs, corpus, cold, evicted=bool(evict))
        log(f"bench: cold dense {out['cold']}")
        for pass_no in (1, 2):
            rows, matched, times = await _one_pass(legs, dsn_api, classes)
            for row in rows:
                row["pass"] = pass_no
                log(f"bench: pass {pass_no} {row}")
            out["rows"] += rows
            if pass_no == 1:
                out["matched"], one_keyword = matched, times
        out["replaced_connections"] = legs.replaced
    finally:
        await legs.close()
    ranked = sorted(one_keyword, key=lambda w: one_keyword[w], reverse=True)
    chosen = list(dict.fromkeys(ranked[:PLANS] + ranked[-PLANS:]))
    out["plans"] = [p | {"pass1_ms": round(one_keyword[p["query"]], 1)} for p in await _plans(dsn_api, chosen)]
    log(f"bench: plans {out['plans']}")
    return out


# ---- the report ------------------------------------------------------------------------------------------------


def _row(rows: Sequence[dict[str, Any]], name: str, pass_no: int = 2) -> dict[str, Any]:
    return next(r for r in rows if r["name"] == name and r["pass"] == pass_no)


def _p95(row: dict[str, Any]) -> float:
    """The p95 a budget is read against: over all requests, each request that did not end ``ok`` at its elapsed time
    (equal to the ``ok`` p95 when every request ended ``ok``)."""
    return float(row["p95_all_ms"] if row.get("p95_all_ms") is not None else row["p95_ms"])


def match_counts(matched: dict[str, list[int]]) -> dict[str, Any]:
    """The achieved matches ranked per class (capped at 5,001, as 07_C2 F5 counted them) against F5's, over the
    requests that ended ``ok``."""
    out = {}
    for k, values in matched.items():
        target = F5_TARGETS[int(k)]
        out[k] = {
            "p50": percentile(values, 50) if values else None,
            "p95": percentile(values, 95) if values else None,
            "capped": sum(v > 5_000 for v in values),
            "n": len(values),
            "f5_p50": target[0],
            "f5_p95": target[1],
        }
    return out


def page_sums(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """§5.12.1's page sums with the measured warm leg p95s in place of the leg budgets (other steps at budget)."""
    lexical = _p95(_row(rows, "lexical leg, all classes"))
    parallel, series = _p95(_row(rows, "both legs in parallel")), _p95(_row(rows, "both legs in series"))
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
        "lexical": _p95(_row(rows, "lexical leg, all classes")),
        "lexical, 2-keyword": _p95(_row(rows, "lexical leg, 2-keyword")),
        **{f"dense, C = {c}": _p95(_row(rows, f"dense leg, C = {c}")) for c in CANDIDATES},
        "dense, doc_embeddings out of cache": _p95(measured["cold"]),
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
    return {"step_budgets": budgets, "order_of_fixes": fixes, "non_ok": non_ok(measured)}


def non_ok(measured: dict[str, Any]) -> list[dict[str, Any]]:
    """Every row (both passes, and the cold row) in which a request did not end ``ok``, with its counts and causes."""
    out = []
    for row in [measured["cold"], *measured["rows"]]:
        counts = row.get("outcomes", {})
        if any(c for o, c in counts.items() if o != "ok"):
            out.append(
                {
                    "row": row["name"],
                    "pass": row.get("pass", "cold"),
                    "outcomes": counts,
                    "shares": row.get("shares", {}),
                    "causes": row.get("causes", {}),
                }
            )
    return out


# The step each budget reading belongs to, and the fix of FIXES that answers a miss there.
_STEP_FIX = {"lexical": "lexical-spike", "dense": "dense-graduation", "cold": "cold-rescoring"}
_PAGE_FIX = {"lexical first page": "lexical-page-risk", "hybrid with rerank, legs in parallel": "w30-then-gate-g3"}


def findings(measured: dict[str, Any], readings: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Every warm reading over its §5.12.1 budget or page target, the parallel legs slower than in series (open item
    6), and every row with a request that did not end ``ok``, each with its figures and the code of the fix of
    ``FIXES`` that answers it (None when §5.12 names none), in the order of fixes. Nothing here changes a budget
    (§5.12.2 "Result"): they are readings for the operator. Labels and numbers only (``render_markdown`` words them)."""
    out: list[dict[str, Any]] = []
    for b in readings["step_budgets"]:
        if not b["within"]:
            kind = "cold" if "out of cache" in b["step"] else b["step"].split(",")[0]
            out.append(
                {
                    "kind": "step",
                    "item": b["step"],
                    "ms": b["p95_ms"],
                    "limit_ms": b["budget_ms"],
                    "fix": _STEP_FIX[kind],
                }
            )
    for page, v in page_sums(measured["rows"]).items():
        if v["sum_ms"] > v["target_ms"]:
            out.append(
                {
                    "kind": "page",
                    "item": page,
                    "ms": v["sum_ms"],
                    "limit_ms": v["target_ms"],
                    "fix": _PAGE_FIX.get(page),
                }
            )
    parallel = _p95(_row(measured["rows"], "both legs in parallel"))
    series = _p95(_row(measured["rows"], "both legs in series"))
    if parallel > series:
        out.append(
            {"kind": "parallel", "item": "both legs in parallel", "ms": parallel, "limit_ms": series, "fix": None}
        )
    for row in readings.get("non_ok", []):
        out.append(
            {
                "kind": "outcomes",
                "item": row["row"],
                "pass": row["pass"],
                "outcomes": row["outcomes"],
                "causes": row["causes"],
                "fix": None,
            }
        )
    order = list(FIXES)
    return sorted(out, key=lambda f: order.index(f["fix"]) if f["fix"] in order else len(order))


def finding_text(f: dict[str, Any]) -> str:
    """One finding in words (the Markdown summary)."""
    fix = FIXES[f["fix"]] if f.get("fix") else "none named by §5.12; a reading for M4c.7 and the operator"
    if f["kind"] == "step":
        what = f"{f['item']}: p95 {f['ms']} ms against the {f['limit_ms']} ms budget"
    elif f["kind"] == "page":
        what = f"{f['item']}: {f['ms']} ms on the sum against the {f['limit_ms']} ms target"
    elif f["kind"] == "parallel":
        what = f"both legs in parallel: p95 {f['ms']} ms, above in series ({f['limit_ms']} ms; open item 6 of §5.13)"
    else:
        counts = ", ".join(f"{o} {c}" for o, c in f["outcomes"].items() if o != "ok" and c)
        causes = ", ".join(f"{k} {v}" for k, v in f.get("causes", {}).items())
        what = f"{f['item']} (pass {f['pass']}): {counts} of {sum(f['outcomes'].values())} requests ({causes})"
    return f"{what}. Fix: {fix}"


# The cause and the fix of the one-keyword tail of M1.11's first VM run (ADR-026): codes in the JSON, words here.
LEXICAL_TAIL = {
    "adr": "docs/adr/ADR-026-m1-11a-benchmark-outcomes-lexical-plan-idle-legs.md",
    "cause": "planner-walks-published-at-and-reads-tsv-toast",
    "fix": "migration-0003-no-statistics-on-tsv",
}
TAIL_WORDS = {
    "planner-walks-published-at-and-reads-tsv-toast": "with a frequency for a common lexeme (the most-common "
    "elements ANALYZE gathered on tsv), the planner ran §5.2.3's level by walking search_text_pub newest-first and "
    "testing tsv on every row, reading each tested row's tsv from TOAST, a cost its model does not price",
    "migration-0003-no-statistics-on-tsv": "migration 0003 gathers no statistics on search_text.tsv (SET STATISTICS 0, "
    "the gathered ones cleared), so the level keeps the GIN bitmap; the statement, its results, the rank cap and the "
    "list length are unchanged",
}


def build_report(date: str, vm: dict[str, Any], corpus: dict[str, Any], measured: dict[str, Any]) -> dict[str, Any]:
    """The committed report (``eval/reports/early-vm-<date>.json``): numbers and labels only."""
    readings = recommendations(measured)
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
        "recommendations": readings,
        "findings": findings(measured, readings),
        "lexical_tail": LEXICAL_TAIL,
        "plans": measured.get("plans", []),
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
        "Outcomes: ok, timeout (a statement cancelled by the role's statement_timeout), unavailable (a connection "
        "the server ended), refused (another error, or a request not served in the row's mode). p50 and p95 are over "
        "the ok requests; p95 all counts every request at its elapsed time, and is what the budgets are read against.",
        "",
        "| measurement | pass | n | ok / timeout / unavailable / refused | p50 | p95 | p95 all | §5.12.1 |",
        "|---|---|---|---|---|---|---|---|",
    ]

    def counts(row: dict[str, Any]) -> str:
        return " / ".join(str(row.get("outcomes", {}).get(o, row["n"] if o == "ok" else 0)) for o in OUTCOMES)

    for row in report["measurements"]["rows"]:
        budget = BUDGETS.get(row.get("step", ""), "")
        lines.append(
            f"| {row['name']} | {row['pass']} | {row['n']} | {counts(row)} | {row['p50_ms']} | {row['p95_ms']} | "
            f"{row.get('p95_all_ms', row['p95_ms'])} | {budget} |"
        )
    cold = report["measurements"]["cold"]
    lines.append(
        f"| {cold['name']} (evicted: {cold['evicted']}, blocks read {cold['blocks_read']}) | cold | "
        f"{cold['n']} | {counts(cold)} | {cold['p50_ms']} | {cold['p95_ms']} | {cold.get('p95_all_ms', cold['p95_ms'])}"
        " | 350 |"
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
    lines += ["", "## Findings (figures over budget and requests that did not end ok; no budget is changed here)", ""]
    lines += [f"- {finding_text(f)}" for f in report.get("findings", [])]
    if not report.get("findings"):
        lines.append("- none")
    tail = report.get("lexical_tail")
    if tail:
        lines += [
            "",
            "## The one-keyword tail of the first run",
            "",
            f"- Cause: {TAIL_WORDS[tail['cause']]}.",
            f"- Fix: {TAIL_WORDS[tail['fix']]}.",
            f"- Record: `{tail['adr']}`.",
        ]
    plans = report.get("plans", [])
    if plans:
        lines += [
            "",
            "## One-keyword plans (EXPLAIN ANALYZE BUFFERS of §5.2.3's level; the slowest and the fastest of pass 1)",
            "",
            "| query | documents | pass 1 ms | plan ms | buffers hit / read | scans |",
            "|---|---|---|---|---|---|",
        ]
        for plan in plans:
            if plan.get("outcome", "ok") != "ok":
                shape = ", ".join(plan.get("scans") or [])
                lines.append(f"| {plan['query']} | | {plan.get('pass1_ms')} | {plan['outcome']} | | {shape} |")
                continue
            lines.append(
                f"| {plan['query']} | {plan['document_count']} | {plan.get('pass1_ms')} | {plan['execution_ms']} | "
                f"{plan['shared_hit']} / {plan['shared_read']} | {', '.join(plan['scans'])} |"
            )
    return "\n".join(lines) + "\n"
