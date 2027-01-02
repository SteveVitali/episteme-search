"""The search pipeline (spec Part 05 §5.1.3 steps 2 to 9, Part 03 §3.4; REQ-C1-06, REQ-C1-07, REQ-A3-03, REQ-A3-05,
REQ-C2-12 to REQ-C2-15, REQ-C2-25; I-2, I-4, I-9, I-13).

One search, in process, from an admitted request to its ranked, scored members:

2. **Prepare**: one short read of the active space, the opt-out date and the Voyage budget (``prepare``).
3. **Embed the query** (``hybrid`` and ``semantic``): cache, else Voyage, with no transaction open.
4. **Open the snapshot** (``snapshot``): ``BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY``, then one statement reads
   ``ingest_clock.seq`` (the watermark), ``now() - (SELECT search_window())`` (the window start), ``ingested_through``
   and the active space, and exports the snapshot for a ``hybrid`` request. A space other than the one embedded is
   served as a failed embedding (O1).
5. **Legs**: lexical on this connection and dense on a second one that imports the snapshot, both at once (Q-78). The
   second connection is taken only when one is free at once (``Connections.spare``); otherwise, or when the import
   fails, the dense leg follows the lexical one on the first, over the same snapshot, and ``search_dense_serial``
   moves (O2). The second transaction ends the moment its leg does, and a first connection whose leg ended first
   waits inside a statement, so neither is ever idle in its transaction while the other leg runs
   (``parallel_legs``; the server ends such a session after ``idle_in_transaction_session_timeout``, Part 03 §3.1.1).
   ``lexical`` and ``semantic`` use one connection. In ``hybrid``, the lexical leg runs inside a savepoint: when the
   role's ``statement_timeout`` cancels it (``QueryCanceled`` alone), the savepoint is rolled back and the request is
   served ``semantic`` from the dense leg of the same snapshot, with ``retrieval-degraded`` (``served: "semantic"``)
   and ``search_lexical_timeout`` counted (§5.11.3, Q-119, ADR-098).
6. **Combine**, still in the snapshot: collapse each list, the canonicals, fusion, the window and the members, and
   ``copy_count`` (``es.search.collapse``, ``es.search.fuse``).
7. **Read rerank text** when the rerank checks pass, then **commit**.
8. **Rerank**, with no transaction open (``es.search.rerank``).
9. **Order**: recency, at most 100 items, scores (``order``; §5.6.5, §5.7.3).

Every value is read from the request's one snapshot, so the same request at the same watermark gives the same ids
(§5.7.2). Any other database error in step 2, 4, 5, 6 or 7 (a dense-leg timeout, any error of a ``lexical`` request)
leaves no mode to serve: ``RetrievalUnavailableError`` (503). The
result (``SearchResult``) is in memory: M1.6b freezes it (step 10), hydrates and meters its calls (step 11); M2.1,
M3.5 and M4a.2 reuse it. No projection and no paging here.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from es.clock import SYSTEM_CLOCK, Clock
from es.config.search import SearchSettings, load_search_settings
from es.ingest.texts import DocumentText
from es.obs.metrics import METRICS
from es.search.budget import BudgetConfig, VoyageCall
from es.search.collapse import canonicals, collapse, copy_counts
from es.search.dense import DenseResult, DenseRetriever, SqlDenseRetriever
from es.search.fuse import Fused, Selection, fuse, select
from es.search.lexical import LexicalFilters, LexicalResult, LexicalRetriever, SqlLexicalRetriever
from es.search.query_embedding import (
    Caller,
    Degraded,
    Mode,
    Preparation,
    QueryEmbedder,
    QueryEmbedding,
    RetrievalUnavailableError,
    check_space,
    prepare,
    served_mode,
)
from es.search.recency import Recency
from es.search.rerank import NOT_RUN, RerankAllowance, Reranker, RerankOutcome, RerankSkipped, read_inputs

__all__ = [
    "LEXICAL_TIMEOUT_METRIC",
    "SCORE_FLOOR",
    "SERIAL_METRIC",
    "Connections",
    "PoolConnections",
    "Prepared",
    "RankedItem",
    "SearchNotice",
    "SearchPipeline",
    "SearchRequest",
    "SearchResult",
    "SnapshotView",
    "order",
    "parallel_legs",
    "snapshot",
    "stored_instant",
]

type AsyncConn = psycopg.AsyncConnection[Any]
type Sort = Literal["relevance", "newest"]

SCORE_FLOOR = 0.0001  # §5.7.3: search scores are rounded to 4 places, never below this
TAIL_FACTOR = 0.99  # §5.7.3: the tail after the reranked window (O1)
SERIAL_METRIC = "search_dense_serial"
LEXICAL_TIMEOUT_METRIC = "search_lexical_timeout"
METRICS.declare(
    LEXICAL_TIMEOUT_METRIC,
    "hybrid searches served semantic because the lexical leg hit the statement timeout (Part 05 §5.11.3; Q-119)",
)
METRICS.declare(
    SERIAL_METRIC,
    "hybrid searches whose dense leg ran on the first connection after the lexical one (no second connection free at "
    "once, or the snapshot import failed; Part 05 §5.1.3)",
)


# ---- connections ---------------------------------------------------------------------------------------------


class Connections(Protocol):
    """Where a search takes its connections: ``connection`` waits as the pool does; ``spare`` gives a second one only
    when one is free at once, else None (§5.1.3: a request that cannot have two never waits while it holds one)."""

    def connection(self) -> AbstractAsyncContextManager[AsyncConn]: ...

    def spare(self) -> AbstractAsyncContextManager[AsyncConn | None]: ...


SPARE_WAIT_S = 0.001  # only an idle connection is taken; this bound is never a wait for a new one


class PoolConnections:
    """The API's pool of autocommit connections (``es.api.app``)."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self.pool = pool

    def connection(self) -> AbstractAsyncContextManager[AsyncConn]:
        return self.pool.connection()

    @asynccontextmanager
    async def spare(self) -> AsyncIterator[AsyncConn | None]:
        conn: AsyncConn | None = None
        if self.pool.get_stats().get("pool_available", 0) > 0:  # idle in the pool now, not one still to be opened
            try:
                conn = await self.pool.getconn(timeout=SPARE_WAIT_S)
            except PoolTimeout:
                conn = None
        try:
            yield conn
        finally:
            if conn is not None:
                await self.pool.putconn(conn)


# ---- the snapshot (step 4) -----------------------------------------------------------------------------------

_BEGIN = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"
_READING = """
SELECT c.seq, now() - (SELECT search_window()), (SELECT value FROM instance_state WHERE key = 'ingested_through'),
       (SELECT space_id FROM embedding_spaces WHERE status = 'active'), {snapshot}
FROM ingest_clock c
"""
_OPEN, _OPEN_EXPORT = _READING.format(snapshot="NULL::text"), _READING.format(snapshot="pg_export_snapshot()")
_IMPORT = "SET TRANSACTION SNAPSHOT {}"


@dataclass(frozen=True, slots=True)
class SnapshotView:
    """Step 4's one reading: the watermark W, the window start (None when ``window_days`` is unset: nothing is read),
    ``ingested_through`` (None when absent), the active space and the exported snapshot id (``hybrid`` only)."""

    watermark: int
    window_start: datetime | None
    ingested_through: datetime | None
    space_id: int | None
    snapshot_id: str | None = None


def stored_instant(value: object) -> datetime | None:
    """``instance_state.ingested_through``: an ISO-8601 instant (UTC when it names no offset); anything else is
    absent (§5.6.4: m is then 1)."""
    if not isinstance(value, str):
        return None
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        return None
    return instant if instant.tzinfo is not None else instant.replace(tzinfo=UTC)


@asynccontextmanager
async def snapshot(conn: AsyncConn, *, export: bool = False) -> AsyncIterator[SnapshotView]:
    """Step 4 on an autocommit connection: the snapshot transaction and its one reading; committed when the block
    ends, rolled back when it raises."""
    if not conn.autocommit:  # psycopg would open its own transaction first, and the isolation level would be lost
        raise ValueError("the search snapshot needs an autocommit connection")
    await conn.execute(_BEGIN)
    try:
        row = await (await conn.execute(_OPEN_EXPORT if export else _OPEN)).fetchone()
        if row is None:
            raise psycopg.DataError("ingest_clock has no row (0001 inserts it)")
        seq, window_start, ingested, space_id, snapshot_id = row
        yield SnapshotView(int(seq), window_start, stored_instant(ingested), space_id, snapshot_id)
    except BaseException:
        await _rollback(conn)
        raise
    await conn.execute("COMMIT")


async def _rollback(conn: AsyncConn) -> None:
    with contextlib.suppress(psycopg.Error):  # a broken connection: the pool discards it
        await conn.execute("ROLLBACK")


# The second transaction holds a transaction-level advisory lock keyed by the snapshot it imported, so its end (commit
# or rollback) is something the first connection can wait for inside a statement. The two-key form never meets the
# one-key locks of es.db.rights_lock and es.db.migrate; the snapshot id is unique among open snapshots.
LEGS_LOCK_CLASS = 0x4C454753  # "LEGS"
_HOLD = "SELECT pg_advisory_xact_lock(%s, hashtext(%s))"
_AWAIT = "SELECT pg_advisory_xact_lock_shared(%s, hashtext(%s))"


async def _import(conn: AsyncConn, snapshot_id: str) -> bool:
    """The second connection's transaction on the exported snapshot, holding the legs lock; False (and nothing open)
    when the import fails."""
    try:
        await conn.execute(_BEGIN)
        await conn.execute(sql.SQL(_IMPORT).format(sql.Literal(snapshot_id)))
        await conn.execute(_HOLD, [LEGS_LOCK_CLASS, snapshot_id])
    except psycopg.Error:
        await _rollback(conn)
        return False
    return True


async def parallel_legs[L, D](
    first: AsyncConn,
    second: AsyncConn,
    snapshot_id: str,
    lexical: Callable[[AsyncConn], Awaitable[L]],
    dense: Callable[[AsyncConn], Awaitable[D]],
) -> tuple[L, D] | None:
    """Step 5's two legs at once: ``lexical`` on ``first`` (inside its snapshot) and ``dense`` on ``second``, which
    imports ``snapshot_id``. None (and nothing open on ``second``) when the import fails: the caller runs the legs in
    series instead (O2).

    Neither connection is idle in its transaction while the other leg runs (the server would end it after
    ``idle_in_transaction_session_timeout``, 30 s, Part 03 §3.1.1, and the request with it): the second transaction
    ends the moment the dense leg does, committed after its rows or rolled back after its error; and when the lexical
    leg ends first, ``first`` waits for that end in a statement (the legs lock, shared), which the role's
    ``statement_timeout`` bounds. On any failure the dense leg is let finish before the error propagates, so the
    second connection goes back to the pool outside any transaction; the caller's snapshot rolls ``first`` back."""
    if not await _import(second, snapshot_id):
        return None

    async def dense_then_end() -> D:
        try:
            rows = await dense(second)
        except BaseException:
            await _rollback(second)
            raise
        await second.execute("COMMIT")  # the second transaction ends now, never after the lexical leg
        return rows

    task = asyncio.ensure_future(dense_then_end())
    try:
        lexical_rows = await lexical(first)
        if not task.done():
            await first.execute(_AWAIT, [LEGS_LOCK_CLASS, snapshot_id])  # returns when the second transaction ends
    except BaseException:
        await asyncio.gather(task, return_exceptions=True)
        raise
    return lexical_rows, await task


# ---- the request and the result ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """An admitted search's retrieval inputs. ``sources`` None is no filter and an empty tuple matches nothing;
    ``ai_eligible`` is Ask's re-run predicate (§5.9)."""

    q: str
    mode: Mode = "hybrid"
    published_after: datetime | None = None
    published_before: datetime | None = None
    sources: tuple[UUID, ...] | None = None
    exclude_sources: tuple[UUID, ...] = ()
    collapse: bool = True
    sort: Sort = "relevance"
    ai_eligible: bool = False
    caller: Caller | None = None
    allowance: RerankAllowance | None = None  # the caller's rerank_daily (M3.1); None: no unit is taken

    def filters(self, window_start: datetime) -> LexicalFilters:
        return LexicalFilters(
            window_start, self.published_after, self.published_before, self.sources, self.exclude_sources,
            self.ai_eligible,
        )  # fmt: skip

    @property
    def date_bound(self) -> bool:
        return self.published_after is not None or self.published_before is not None


class SearchNotice(Protocol):
    """A notice of §1.6.3 as the pipeline raises it (``retrieval-degraded``, ``rerank-skipped``)."""

    @property
    def code(self) -> str: ...
    @property
    def message(self) -> str: ...
    @property
    def details(self) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class RankedItem:
    """One member in served relevance order. ``relevance`` is rerank's ``relevance_score`` (clamped) before recency,
    kept in memory for Part 06 §6.3 and never stored or sent; ``copy_count`` is None outside a group."""

    document_id: UUID
    score: float
    published_at: datetime
    syndication_group_id: UUID | None
    copy_count: int | None
    fused: int
    relevance: float | None = None


@dataclass(frozen=True, slots=True)
class Prepared:
    """Steps 2 and 3 of a search already run: what Ask's re-run reuses (§5.9 step 2). The embedding's calls are left
    out, because the first result carries them."""

    preparation: Preparation
    embedding: QueryEmbedding | None


@dataclass(frozen=True, slots=True)
class SearchResult:
    """The pipeline's in-memory result: at most 100 members in relevance order with their scores, the mode served
    after any degradation, the watermark and the window start of the snapshot, the notices, and the Voyage calls for
    step 11 to meter. ``window`` is the rerank window's representatives in fused order."""

    served: Mode
    items: tuple[RankedItem, ...]
    watermark: int
    window_start: datetime | None
    ingested_through: datetime | None
    notices: tuple[SearchNotice, ...] = ()
    calls: tuple[VoyageCall, ...] = ()
    reranked: bool = False
    window: tuple[UUID, ...] = ()
    lexical: LexicalResult | None = None
    dense: DenseResult | None = None
    prepared: Prepared | None = field(default=None, repr=False, compare=False)

    @property
    def ids(self) -> tuple[UUID, ...]:
        return tuple(item.document_id for item in self.items)


# ---- step 9: order and score ---------------------------------------------------------------------------------


def _score(value: float) -> float:
    return max(SCORE_FLOOR, round(value, 4))


def order(
    selection: Selection, outcome: RerankOutcome, recency: Recency, copy_count: Mapping[UUID, int]
) -> tuple[RankedItem, ...]:
    """§5.6.5 and §5.7.3. Reranked: the window by ``relevance · m`` descending, then ``document_id``, scored by that
    product; then the other members in fused order, scored ``0.99 · s_min · f / f_max`` (``s_min`` the lowest reranked
    score, ``f_max`` the largest f of the tail). Otherwise every member by ``f · m`` descending, then ``document_id``,
    scored ``m · f / f_max`` (``f_max`` the largest f of the set). Scores are rounded to 4 places with a floor of
    0.0001, so they never increase with rank and lie in (0, 1]."""

    def item(fused: Fused, score: float, relevance: float | None = None) -> RankedItem:
        rep = fused.representative
        group = rep.syndication_group_id
        count = None if group is None else copy_count.get(group, 0)
        return RankedItem(rep.document_id, _score(score), rep.published_at, group, count, fused.f, relevance)

    relevance = outcome.relevance
    if relevance is not None:
        window = [(relevance[f.representative.document_id], f) for f in selection.window]
        ranked = sorted(
            ((r * recency.m(f.representative.published_at), r, f) for r, f in window),
            key=lambda x: (-x[0], x[2].representative.document_id),
        )
        in_window = {f.key for _, f in window}
        tail = [f for f in selection.members if f.key not in in_window]
        s_min = min((s for s, _, _ in ranked), default=0.0)
        f_max = max((f.f for f in tail), default=1)
        return tuple(item(f, s, r) for s, r, f in ranked) + tuple(
            item(f, TAIL_FACTOR * s_min * f.f / f_max) for f in tail
        )
    weighted = sorted(
        ((f.f * recency.m(f.representative.published_at), f) for f in selection.members),
        key=lambda x: (-x[0], x[1].representative.document_id),
    )
    f_max = max((f.f for f in selection.members), default=1)
    return tuple(item(f, fm / f_max) for fm, f in weighted)


def _without(selection: Selection, missing: set[UUID]) -> Selection:
    """Step 7: a window document missing from ``listable_documents`` leaves the window, and the set."""
    if not missing:
        return selection

    def kept(items: Sequence[Fused]) -> tuple[Fused, ...]:
        return tuple(f for f in items if f.representative.document_id not in missing)

    return Selection(kept(selection.window), kept(selection.members))


# ---- the pipeline --------------------------------------------------------------------------------------------


@dataclass
class _Retrieved:
    view: SnapshotView
    served: Mode
    embedding: QueryEmbedding | None
    lexical: LexicalResult | None = None
    dense: DenseResult | None = None
    selection: Selection = field(default_factory=lambda: Selection((), ()))
    copy_count: Mapping[UUID, int] = field(default_factory=dict)
    planned: RerankOutcome | None = NOT_RUN  # None only once step 6's checks pass: step 8 then calls
    texts: Mapping[UUID, DocumentText] = field(default_factory=dict)
    degraded: Degraded | None = None  # the lexical leg's statement timeout in hybrid: served semantic (Q-119)


class SearchPipeline:
    """Steps 2 to 9 of one search. ``line_closed`` reads the process's ``SpendLedger.closed`` (a lost spend write
    stops every Voyage stage, §5.11.2). The rerank settings (``rerank_enabled`` and the window W) are the reranker's,
    so one object owns both; ``settings`` gives the legs, fusion and recency."""

    def __init__(
        self,
        connections: Connections,
        embedder: QueryEmbedder,
        reranker: Reranker,
        *,
        lexical: LexicalRetriever | None = None,
        dense: DenseRetriever | None = None,
        settings: SearchSettings | None = None,
        budget: BudgetConfig | None = None,
        line_closed: Callable[[], bool] = lambda: False,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:
        self.connections = connections
        self.embedder = embedder
        self.reranker = reranker
        self.settings = settings if settings is not None else load_search_settings()
        self.lexical = lexical if lexical is not None else SqlLexicalRetriever(self.settings.lexical)
        self.dense = dense if dense is not None else SqlDenseRetriever(self.settings.dense)
        self.budget = budget if budget is not None else BudgetConfig.from_quotas()
        self.line_closed = line_closed
        self.clock = clock

    async def _prepare(self, request: SearchRequest) -> Prepared:
        try:
            async with self.connections.connection() as conn:  # step 2, then the connection goes back
                prep = await prepare(conn, self.budget, self.clock, line_closed=self.line_closed())
        except psycopg.Error as exc:
            raise RetrievalUnavailableError(type(exc).__name__) from exc
        return Prepared(prep, await self.embedder.for_mode(request.mode, request.q, prep, request.caller))  # step 3

    async def search(self, request: SearchRequest, prepared: Prepared | None = None) -> SearchResult:
        """Steps 2 to 9, or only 4 to 9 when ``prepared`` holds an earlier result's steps 2 and 3 (§5.9 step 2)."""
        ready = prepared if prepared is not None else await self._prepare(request)
        prep, embedding = ready.preparation, ready.embedding
        try:
            async with self.connections.connection() as first:
                got = await self._retrieve(first, request, prep, embedding)  # steps 4 to 7, then commit
        except psycopg.Error as exc:  # the embedding call was made and billed: it is still metered (step 11)
            made = embedding.calls if embedding is not None else ()
            raise RetrievalUnavailableError(type(exc).__name__, calls=made) from exc
        outcome = got.planned  # step 8, no transaction open
        if outcome is None:
            outcome = await self._rerank(request, got)
        recency = Recency.for_request(
            self.settings.recency, got.view.ingested_through, date_bound=request.date_bound,
            sort_newest=request.sort == "newest",
        )  # fmt: skip
        notices: list[SearchNotice] = []
        if got.embedding is not None and got.embedding.degraded is not None:
            notices.append(got.embedding.degraded)
        if got.degraded is not None:
            notices.append(got.degraded)
        if outcome.skipped is not None:
            notices.append(outcome.skipped)
        return SearchResult(
            served=got.served,
            items=order(got.selection, outcome, recency, got.copy_count),  # step 9
            watermark=got.view.watermark,
            window_start=got.view.window_start,
            ingested_through=got.view.ingested_through,
            notices=tuple(notices),
            calls=(got.embedding.calls if got.embedding is not None else ()) + outcome.calls,
            reranked=outcome.reranked,
            window=tuple(f.representative.document_id for f in got.selection.window),
            lexical=got.lexical,
            dense=got.dense,
            prepared=Prepared(prep, None if embedding is None else replace(embedding, calls=())),
        )

    async def _rerank(self, request: SearchRequest, got: _Retrieved) -> RerankOutcome:
        """Step 8 with the caller's ``rerank_daily`` (Part 05 §5.11.1): one unit just before the call; beyond the
        allowance the fused order stands (reason ``quota``); the unit is given back when the call left no settled
        row (none made, or ``orphaned``), never otherwise."""
        allowance = request.allowance
        if allowance is not None and (reason := await allowance.take()) is not None:
            return RerankOutcome(skipped=RerankSkipped(reason))
        window = [f.representative.document_id for f in got.selection.window]
        try:
            outcome = await self.reranker.rerank(request.q, [(i, got.texts[i]) for i in window], request.caller)
        except Exception:
            if allowance is not None:
                await allowance.give_back()
            raise
        if allowance is not None and not outcome.settled:
            await allowance.give_back()
        return outcome

    async def _retrieve(
        self, first: AsyncConn, request: SearchRequest, prep: Preparation, embedding: QueryEmbedding | None
    ) -> _Retrieved:
        both = served_mode(request.mode, embedding) == "hybrid"
        async with snapshot(first, export=both) as view:  # step 4
            if embedding is not None:
                embedding = check_space(embedding, view.space_id)
            got = _Retrieved(view, served_mode(request.mode, embedding), embedding)
            if view.window_start is None:  # no window_days: every read shows nothing (0001's search_window)
                return got
            filters = request.filters(view.window_start)
            got.lexical, got.dense = await self._legs(first, view, got, request.q, filters)  # step 5
            lexical = collapse(got.lexical.hits, collapse=request.collapse) if got.lexical else ()  # step 6
            dense = collapse(got.dense.hits, collapse=request.collapse) if got.dense else ()
            groups = {k.key.id for k in (*lexical, *dense) if k.key.grouped}
            canon = await canonicals(first, groups, filters) if groups else {}
            weights = self.settings.fusion.rrf_weights
            fused = fuse(lexical, dense, canon, weights)
            got.selection = select(fused, lexical, dense, self.reranker.settings.rerank_window)  # one owner
            got.planned = self.reranker.check(got.served, len(got.selection.window), prep)
            if got.planned is None:  # step 7: the window's texts, in this snapshot
                window = [f.representative.document_id for f in got.selection.window]
                got.texts = await read_inputs(first, window)
                got.selection = _without(got.selection, set(window) - set(got.texts))
            members = {f.representative.syndication_group_id for f in got.selection.members}
            got.copy_count = await copy_counts(first, {g for g in members if g is not None})
        return got  # committed: no transaction is open from here

    async def _legs(
        self, first: AsyncConn, view: SnapshotView, got: _Retrieved, q: str, filters: LexicalFilters
    ) -> tuple[LexicalResult | None, DenseResult | None]:
        """Step 5 by the mode served."""
        vector = got.embedding.vector if got.embedding is not None else None
        if got.served == "lexical" or vector is None:
            return await self.lexical.retrieve(first, q, filters), None
        if got.served == "semantic":
            return None, await self.dense.retrieve(first, vector, filters, active_space_id=view.space_id)
        legs: tuple[LexicalResult | None, DenseResult] | None = None
        async with self.connections.spare() as second:
            if second is not None and view.snapshot_id is not None:
                legs = await parallel_legs(
                    first,
                    second,
                    view.snapshot_id,
                    lambda conn: self._lexical_leg(conn, q, filters),
                    lambda conn: self.dense.retrieve(conn, vector, filters, active_space_id=view.space_id),
                )
        if legs is None:
            METRICS.add(SERIAL_METRIC)  # no second connection free at once, or the import failed (O2)
            lexical = await self._lexical_leg(first, q, filters)
            legs = lexical, await self.dense.retrieve(first, vector, filters, active_space_id=view.space_id)
        if legs[0] is None:  # the lexical leg's statement timeout: served semantic, as a semantic search is (Q-119)
            got.served, got.degraded = "semantic", Degraded("lexical_timeout", served="semantic")
        return legs

    async def _lexical_leg(self, conn: AsyncConn, q: str, filters: LexicalFilters) -> LexicalResult | None:
        """A ``hybrid`` request's lexical leg inside a savepoint of the snapshot's transaction. None when the role's
        ``statement_timeout`` cancelled it (SQLSTATE 57014): the savepoint is rolled back, so the transaction and the
        snapshot go on for the dense leg. Every other error propagates (503). A leg that ends changes nothing."""
        await conn.execute("SAVEPOINT lexical_leg")
        try:
            lexical = await self.lexical.retrieve(conn, q, filters)
        except psycopg.errors.QueryCanceled:
            await conn.execute("ROLLBACK TO SAVEPOINT lexical_leg")
            METRICS.add(LEXICAL_TIMEOUT_METRIC)
            return None
        await conn.execute("RELEASE SAVEPOINT lexical_leg")
        return lexical
