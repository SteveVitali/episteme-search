"""The search pipeline on Postgres (M1.6a AC-1 to AC-7; REQ-C1-06, REQ-C1-07, REQ-A3-03, REQ-A3-05, REQ-C2-12 to
REQ-C2-15, REQ-C2-25; REQ-C2-16's rerank stage and REQ-D2-03's "rerank stops first"; spec Part 05 §5.1.3, §5.5 to
§5.7, §5.11; Part 03 §3.4).

Every search runs as ``es_api`` on a real pool of autocommit connections (``PoolConnections``), with FakeVoyage for the
query embedding and the rerank (projection mode: shared words, higher cosine; rerank by word overlap). Documents are
synthetic (``tests/db/search_rows``); their vectors are FakeVoyage's projection of their text, stored as §3.10's
publication batch stores them. Publications that race a search use the ingest's own clock and publisher
(``es.ingest.publish``).
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from es.clock import FakeClock
from es.config.dedup import DEDUP_1
from es.config.prices import load_prices
from es.config.search import RerankSettings, SearchSettings, load_search_settings
from es.ingest.publish import publish, take_clock
from es.ingest.tokenizer import voyage_tokenizer
from es.obs.metrics import METRICS
from es.search.budget import BudgetConfig, SpendLedger, Stage
from es.search.collapse import collapse
from es.search.fuse import fuse
from es.search.lexical import LexicalFilters, LexicalResult
from es.search.pipeline import (
    SERIAL_METRIC,
    Connections,
    PoolConnections,
    SearchPipeline,
    SearchRequest,
    SearchResult,
    snapshot,
)
from es.search.query_embedding import Degraded, Mode, QueryEmbedder, RetrievalUnavailableError
from es.search.rerank import Reranker
from tests.db.dedup_rows import ladder, store_page
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, remove, store
from tests.fakes.voyage import FakeVoyage, project
from tests.support.database import Database
from tests.support.pipeline import as_worker, record_opt_out, run
from tests.support.xact import NoOpenTransaction

type Conn = psycopg.Connection[Any]
type AsyncConn = psycopg.AsyncConnection[Any]

NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)  # synthetic: the budget periods of the request
# The shipped settings with rerank on: these tests drive the reranked path, which ships off since M3.9's gate (ADR-058)
SHIPPED = load_search_settings()
SETTINGS = replace(SHIPPED, rerank=replace(SHIPPED.rerank, rerank_enabled=True))
CONFIG = BudgetConfig.from_quotas()
BODY = "Officials met on Monday and spoke with residents for about an hour about the schedule."
_KEYS = itertools.count(1)


# ---- corpus -------------------------------------------------------------------------------------------------


def _literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


def embed(conn: Conn, ids: Sequence[UUID]) -> None:
    """Store each document's vector (FakeVoyage's projection of its title, description and body) and its code."""
    for document_id in ids:
        row = conn.execute(
            "SELECT d.title, coalesce(d.publisher_description, ''), coalesce(t.body, '') FROM documents d "
            "LEFT JOIN document_texts t USING (document_id) WHERE d.document_id = %s",
            [document_id],
        ).fetchone()
        assert row is not None
        vector = _literal(project("\n\n".join(p for p in row if p)))
        conn.execute(
            "INSERT INTO doc_embeddings (document_id, space_id, emb, input_tokens, source_sha256, source_simhash64) "
            "VALUES (%s, 1, %s::halfvec(1024), 10, '\\x00', 0)",
            [document_id, vector],
        )
        conn.execute(
            "UPDATE search_docs SET space_id = 1, code = binary_quantize(%s::halfvec(1024))::bit(1024) "
            "WHERE document_id = %s",
            [vector, document_id],
        )


def put(conn: Conn, outlet_id: UUID, docs: Sequence[Doc], *, vectors: bool = True, live: bool = True) -> list[UUID]:
    """Store ``docs`` (published by ``search_rows``, which numbers ``ingest_seq`` itself), then move the ingest clock
    to the highest value, so the watermark covers them and a later publication on the real clock takes a new one."""
    ids = store(conn, outlet_id, docs, live=live)
    if vectors:
        embed(conn, ids)
    conn.execute("UPDATE ingest_clock SET seq = greatest(seq, (SELECT coalesce(max(ingest_seq), 0) FROM documents))")
    return ids


def group(conn: Conn, members: Sequence[UUID], canonical: UUID) -> UUID:
    """One syndication group (dedup's writer is M0.7's; the rows here follow its election)."""
    row = conn.execute(
        "INSERT INTO syndication_groups (group_id, canonical_document_id, member_count) VALUES (uuidv7(), %s, %s) "
        "RETURNING group_id",
        [canonical, len(members)],
    ).fetchone()
    assert row is not None
    with conn.transaction():
        conn.execute(
            "UPDATE documents SET syndication_group_id = %s, is_group_canonical = (document_id = %s) "
            "WHERE document_id = ANY (%s::uuid[])",
            [row[0], canonical, list(members)],
        )
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [list(members)])
    return UUID(str(row[0]))


def news(conn: Conn, n: int, *, now: datetime, title: str = "Harbor ferry news", domain: str = "news") -> list[UUID]:
    o = outlet(conn, f"{domain}{next(_KEYS)}.example")
    return put(conn, o, [Doc(f"{title} {i}", now - timedelta(hours=i + 1), BODY) for i in range(n)])


@pytest.fixture
def now(conn: Conn) -> datetime:
    return conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index,no-any-return]


@pytest.fixture(autouse=True)
def _opt_out(db: Database) -> None:
    run(record_opt_out(db.dsn))  # every Voyage stage's precondition (Part 02 §2.10)


# ---- the pipeline under test --------------------------------------------------------------------------------


@asynccontextmanager
async def pipeline(
    db: Database,
    *,
    size: int = 2,
    embedder: FakeVoyage | None = None,
    reranker: Any = None,
    settings: SearchSettings = SETTINGS,
    rerank_settings: RerankSettings | None = None,
    wrap: Callable[[Connections], Connections] | None = None,
    line_closed: Callable[[], bool] = lambda: False,
    options: str | None = None,
) -> AsyncIterator[SearchPipeline]:
    dsn = db.dsn_as("es_api") if options is None else make_conninfo(db.dsn_as("es_api"), options=options)
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        dsn, min_size=size, max_size=size, open=False, kwargs={"autocommit": True}
    )
    await pool.open(wait=True)
    try:
        connections: Connections = PoolConnections(pool)
        clock = FakeClock(NOW)
        embed_fake, rerank_fake = embedder or FakeVoyage(), reranker or FakeVoyage()
        yield SearchPipeline(
            wrap(connections) if wrap is not None else connections,
            QueryEmbedder(lambda: embed_fake, clock=clock),
            Reranker(lambda: rerank_fake, clock=clock, settings=rerank_settings or settings.rerank),
            settings=settings,
            line_closed=line_closed,
            clock=clock,
        )
    finally:
        await pool.close()


def search(db: Database, request: SearchRequest, **kwargs: Any) -> SearchResult:
    async def body() -> SearchResult:
        async with pipeline(db, **kwargs) as p:
            return await p.search(request)

    return run(body())  # type: ignore[no-any-return]


def ids_of(hits: Any) -> list[UUID]:
    return [h.document_id for h in hits.hits] if hits is not None else []


def codes(result: SearchResult) -> dict[str, Any]:
    return {n.code: dict(n.details) for n in result.notices}


RERANK_OFF = replace(SETTINGS, rerank=RerankSettings(rerank_enabled=False))
RUNG3 = replace(DEDUP_1, version="dedup@1+test-rung3", rung3_enabled=True)  # as tests/db/test_dedup_ladder.py


# ---- AC-1: one snapshot, no external call inside it (REQ-C1-07) ---------------------------------------------


def test_no_voyage_call_runs_while_either_transaction_is_open(conn: Conn, db: Database, now: datetime) -> None:
    """REQ-C1-07: the instrumented client fails the test if a transaction is open at the embed or the rerank call."""
    news(conn, 30, now=now)
    probe = NoOpenTransaction(db.dsn)
    embed_fake, rerank_fake = FakeVoyage(before_call=probe), FakeVoyage(before_call=probe)
    before = METRICS.snapshot()[SERIAL_METRIC]
    result = search(db, SearchRequest("harbor ferry"), embedder=embed_fake, reranker=rerank_fake)
    assert probe.calls == 2 and probe.violations == []
    assert result.served == "hybrid" and result.reranked and ids_of(result.lexical) and ids_of(result.dense)
    assert METRICS.snapshot()[SERIAL_METRIC] == before  # both legs ran at once, on two connections
    assert result.watermark == conn.execute("SELECT seq FROM ingest_clock").fetchone()[0]  # type: ignore[index]


class PublishBeforeSpare:
    """Commits a publication after the first ``BEGIN`` and the export, before the second connection's ``BEGIN``."""

    def __init__(self, inner: Connections, publication: Callable[[], Any]) -> None:
        self.inner, self.publication = inner, publication

    def connection(self) -> AbstractAsyncContextManager[AsyncConn]:
        return self.inner.connection()

    @asynccontextmanager
    async def spare(self) -> AsyncIterator[AsyncConn | None]:
        await self.publication()
        async with self.inner.spare() as conn:
            yield conn


def test_a_document_published_between_the_two_begins_is_in_neither_leg(conn: Conn, db: Database, now: datetime) -> None:
    news(conn, 10, now=now)
    [late] = put(conn, outlet(conn, "late.example"), [Doc("Harbor ferry late edition", now, BODY)], live=False)

    async def publication() -> None:  # the ingest's own clock and publisher (Part 03 §3.4), committed elsewhere
        async with await connect(as_worker(db.dsn)) as worker, worker.transaction():
            await publish(worker, [late], await take_clock(worker, 1))

    before = METRICS.snapshot()[SERIAL_METRIC]
    result = search(db, SearchRequest("harbor ferry late edition"), wrap=lambda c: PublishBeforeSpare(c, publication))
    assert METRICS.snapshot()[SERIAL_METRIC] == before  # the dense leg ran on the second connection
    assert late not in ids_of(result.lexical) and late not in ids_of(result.dense) and late not in result.ids
    seq = conn.execute("SELECT ingest_seq FROM documents WHERE document_id = %s", [late]).fetchone()[0]  # type: ignore[index]
    assert result.watermark < seq
    after = search(db, SearchRequest("harbor ferry late edition"))
    assert late in ids_of(after.lexical) and late in ids_of(after.dense) and after.watermark >= seq


def test_with_no_second_connection_free_the_ids_are_the_same_and_the_counter_moves(
    conn: Conn, db: Database, now: datetime
) -> None:
    news(conn, 40, now=now)
    news(conn, 15, now=now, title="Ferry timetable change")
    request = SearchRequest("harbor ferry timetable")
    before = METRICS.snapshot()[SERIAL_METRIC]
    two = search(db, request, size=2)
    assert METRICS.snapshot()[SERIAL_METRIC] == before
    one = search(db, request, size=1)  # the only connection holds the snapshot: no second is free at once
    assert METRICS.snapshot()[SERIAL_METRIC] == before + 1
    assert one.ids == two.ids and [i.score for i in one.items] == [i.score for i in two.items]
    assert ids_of(one.lexical) == ids_of(two.lexical) and ids_of(one.dense) == ids_of(two.dense)


class BrokenImport:
    """A second connection whose import fails (a query already ran in its transaction)."""

    def __init__(self, inner: Connections, dsn: str) -> None:
        self.inner, self.dsn = inner, dsn
        self.spares: list[psycopg.pq.TransactionStatus] = []

    def connection(self) -> AbstractAsyncContextManager[AsyncConn]:
        return self.inner.connection()

    @asynccontextmanager
    async def spare(self) -> AsyncIterator[AsyncConn | None]:
        async with await connect(self.dsn) as conn:
            await conn.execute("BEGIN")
            await conn.execute("SELECT 1")
            yield conn
            self.spares.append(conn.info.transaction_status)


def test_a_failed_snapshot_import_runs_the_dense_leg_after_the_lexical_one(
    conn: Conn, db: Database, now: datetime
) -> None:
    news(conn, 25, now=now)
    request = SearchRequest("harbor ferry")
    normal = search(db, request)
    broken: list[BrokenImport] = []

    def wrap(c: Connections) -> Connections:
        broken.append(BrokenImport(c, db.dsn_as("es_api")))
        return broken[0]

    before = METRICS.snapshot()[SERIAL_METRIC]
    fallback = search(db, request, wrap=wrap)
    assert METRICS.snapshot()[SERIAL_METRIC] == before + 1
    assert fallback.ids == normal.ids and ids_of(fallback.dense) == ids_of(normal.dense)
    assert broken[0].spares == [psycopg.pq.TransactionStatus.IDLE]  # the failed import was rolled back


def test_the_snapshot_refuses_a_connection_that_is_not_autocommit(db: Database) -> None:
    """psycopg would open its own transaction before ``BEGIN ISOLATION LEVEL REPEATABLE READ``, which would then only
    warn: the snapshot would be ``READ COMMITTED``. The pool's connections are autocommit; anything else is refused."""

    async def body() -> None:
        async with await psycopg.AsyncConnection.connect(db.dsn_as("es_api")) as plain:
            with pytest.raises(ValueError, match="autocommit"):
                async with snapshot(plain):
                    pass
            assert plain.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    run(body())


# ---- AC-2: the watermark (REQ-C1-06) ------------------------------------------------------------------------


def test_two_publishers_and_a_reader_never_see_an_invisible_seq_at_or_below_w(conn: Conn, db: Database) -> None:
    """REQ-C1-06: two publishers take the clock first and hold it while they publish; a reader opening the pipeline's
    snapshot in a loop never reads a W with an invisible ``ingest_seq ≤ W``, and W never decreases."""
    o = outlet(conn, "race.example")
    pending = put(conn, o, [Doc(f"Race {i}", datetime.now(UTC) - timedelta(hours=1), BODY) for i in range(41)],
                  vectors=False, live=False)  # fmt: skip
    held, pending = pending[-1], pending[:-1]
    readings: list[tuple[int, set[UUID]]] = []

    async def publisher(ids: Sequence[UUID]) -> None:
        async with await connect(as_worker(db.dsn)) as worker:
            for document_id in ids:
                async with worker.transaction():
                    clock = await take_clock(worker, 1)  # first, in the same transaction
                    await asyncio.sleep(
                        0.003
                    )  # the clock's row lock is held: the other publisher and the reader overlap
                    await publish(worker, [document_id], clock)

    async def reader(done: asyncio.Event) -> None:
        async with await connect(db.dsn_as("es_api")) as api:
            while not done.is_set() or len(readings) < 5:
                async with snapshot(api) as view:
                    cur = await api.execute(
                        "SELECT document_id FROM documents WHERE status = 'live' AND ingest_seq <= %s",
                        [view.watermark],
                    )
                    readings.append((view.watermark, {r[0] for r in await cur.fetchall()}))
                await asyncio.sleep(0)

    async def body() -> None:
        done = asyncio.Event()
        task = asyncio.create_task(reader(done))
        await asyncio.gather(publisher(pending[0::2]), publisher(pending[1::2]))
        done.set()
        await task

    async def while_held() -> tuple[int, int, bool, int, bool]:
        """Deterministic: a reading taken while a publisher holds the clock, and one after it commits."""
        async with await connect(as_worker(db.dsn)) as worker, await connect(db.dsn_as("es_api")) as api:
            seen = "SELECT count(*) FROM documents WHERE document_id = %s AND status = 'live'"
            async with worker.transaction():
                taken = await take_clock(worker, 1)
                row = await (await worker.execute("SELECT seq FROM ingest_clock")).fetchone()  # its own update
                seq = int(row[0]) if row is not None else -1
                await publish(worker, [held], taken)  # published, not yet committed
                async with snapshot(api) as during:
                    hidden = (await (await api.execute(seen, [held])).fetchone()) == (0,)
            async with snapshot(api) as after:
                shown = (await (await api.execute(seen, [held])).fetchone()) == (1,)
        return during.watermark, seq, hidden, after.watermark, shown

    run(body())
    w_during, seq, hidden, w_after, shown = run(while_held())
    assert w_during < seq <= w_after and hidden and shown  # the uncommitted value is above W; W moves past it
    final = conn.execute("SELECT document_id, ingest_seq FROM documents WHERE document_id = ANY (%s)", [pending])
    seqs = dict(final.fetchall())
    assert len(set(seqs.values())) == len(pending)  # every publication took its own value
    watermarks = [w for w, _ in readings]
    assert watermarks == sorted(watermarks) and len(readings) >= 5  # W never decreases
    for w, visible in readings:
        assert visible == {d for d, s in seqs.items() if s <= w}


# ---- AC-3: collapse (REQ-A3-03, REQ-C2-12) ------------------------------------------------------------------


def wire_story(conn: Conn, now: datetime, outlets: int = 20, canonical: int = 5) -> tuple[list[UUID], list[UUID], UUID]:
    """One story on ``outlets`` outlets, grouped around ``copies[canonical]``. Returns (copies, outlets, group)."""
    outlet_ids = [outlet(conn, f"wire{next(_KEYS)}.example") for _ in range(outlets)]
    copies = [put(conn, o, [Doc("Harbor ferry strike wire story", now - timedelta(hours=2, minutes=i), BODY)])[0]
              for i, o in enumerate(outlet_ids)]  # fmt: skip
    return copies, outlet_ids, group(conn, copies, copies[canonical])


def test_a_story_on_20_outlets_takes_one_slot_and_collapse_off_returns_every_copy(
    conn: Conn, db: Database, now: datetime
) -> None:
    copies, _, group_id = wire_story(conn, now)
    news(conn, 30, now=now)
    rerank_fake = FakeVoyage()
    folded = search(db, SearchRequest("harbor ferry strike"), reranker=rerank_fake)
    story = [i for i in folded.items if i.document_id in copies]
    assert len(story) == 1 and story[0].document_id == copies[5]  # the canonical represents the group
    assert (story[0].syndication_group_id, story[0].copy_count) == (group_id, 20)
    sent = rerank_fake.calls_to("rerank")[0].inputs["documents"]
    assert sum(1 for d in sent if d.startswith("Harbor ferry strike wire story")) == 1  # one rerank slot
    every = search(db, SearchRequest("harbor ferry strike", collapse=False))
    assert {i.document_id for i in every.items} >= set(copies)
    assert all(i.copy_count == 20 for i in every.items if i.document_id in copies)  # it describes the group


def test_a_filter_to_a_syndicating_outlet_returns_that_outlets_copy(conn: Conn, db: Database, now: datetime) -> None:
    copies, outlet_ids, _ = wire_story(conn, now, outlets=4, canonical=3)
    filtered = search(db, SearchRequest("harbor ferry strike", sources=(outlet_ids[2],)))
    assert filtered.ids == (copies[2],)  # the canonical, on another outlet, fails the filter
    assert filtered.items[0].copy_count == 4  # copy_count ignores the request's filters
    unfiltered = search(db, SearchRequest("harbor ferry strike"))
    assert [i for i in unfiltered.ids if i in copies] == [copies[3]]  # without a filter: the canonical


def test_common_source_overlap_is_not_collapsed(conn: Conn, db: Database, now: datetime) -> None:
    """Two originals sharing a long quote, through the dedup ladder (rung 3 on): the pair is counted as
    ``common_source_overlap`` and not linked (Part 04 §4.9), so neither carries a group and both are results."""
    stored = {
        k: store_page(conn, k, published_at=now - timedelta(hours=1), config=RUNG3) for k in ("quote-a", "quote-b")
    }
    outcomes = {k: ladder(db.dsn, page, RUNG3) for k, page in stored.items()}
    assert outcomes["quote-b"].common_source_overlap == 1 and outcomes["quote-b"].matched is None
    a, b = stored["quote-a"].document_id, stored["quote-b"].document_id
    groups = conn.execute("SELECT syndication_group_id FROM documents WHERE document_id = ANY (%s)", [[a, b]])
    assert [g for (g,) in groups.fetchall()] == [None, None]
    embed(conn, [a, b])  # the ladder's rows carry a 'simple' tsvector: the dense leg finds them
    result = search(db, SearchRequest("story quote"))
    assert {a, b} <= set(result.ids)
    assert all(i.copy_count is None and i.syndication_group_id is None for i in result.items if i.document_id in (a, b))


def test_copy_count_counts_listable_members_inside_the_window_only(conn: Conn, db: Database, now: datetime) -> None:
    window_start = conn.execute("SELECT now() - (SELECT search_window())").fetchone()[0]  # type: ignore[index]
    o = [outlet(conn, f"count{i}.example") for i in range(4)]
    inside = [put(conn, o[i], [Doc("Harbor ferry count story", now - timedelta(hours=i), BODY)])[0] for i in range(2)]
    outside = put(conn, o[2], [Doc("Harbor ferry count story", window_start - timedelta(hours=1), BODY)])[0]
    removed = put(conn, o[3], [Doc("Harbor ferry count story", now, BODY)])[0]
    group(conn, [*inside, outside, removed], inside[0])
    remove(conn, [removed])
    result = search(db, SearchRequest("harbor ferry count"))
    [item] = [i for i in result.items if i.document_id in inside]
    assert item.copy_count == 2 and outside not in result.ids and removed not in result.ids


# ---- AC-4: the reserved slots (REQ-A3-05, REQ-C2-13) --------------------------------------------------------


def test_a_rare_identifier_at_lexical_rank_3_only_enters_the_rerank_window(
    conn: Conn, db: Database, now: datetime
) -> None:
    o = outlet(conn, "rare.example")
    top = put(conn, o, [Doc("Harbor harbor harbor update", now - timedelta(minutes=i), BODY) for i in range(2)])
    rare = put(conn, o, [Doc("Harbor harbor zq81 manifest", now - timedelta(minutes=5), BODY)], vectors=False)[0]
    news(conn, 80, now=now - timedelta(hours=1), title="Harbor report")
    rerank_fake = FakeVoyage()
    result = search(db, SearchRequest("harbor"), reranker=rerank_fake)
    assert ids_of(result.lexical)[:3] == [*top, rare] and rare not in ids_of(result.dense)
    assert result.lexical is not None and result.dense is not None
    lexical, dense = collapse(result.lexical.hits, collapse=True), collapse(result.dense.hits, collapse=True)
    fused_rank = [f.representative.document_id for f in fuse(lexical, dense, {}, (1, 1))].index(rare) + 1
    assert fused_rank > SETTINGS.rerank.rerank_window  # fused order alone would leave it out
    assert rare in result.window and len(result.window) == SETTINGS.rerank.rerank_window
    assert "Harbor harbor zq81 manifest\n" + BODY in rerank_fake.calls_to("rerank")[0].inputs["documents"]


# ---- AC-5: rerank faults (REQ-C2-15) ------------------------------------------------------------------------


def _budget_room(conn: Conn, room: int) -> None:
    """Leave ``room`` micro-USD in ``voyage_month`` for NOW's periods; ``voyage_day`` and ``variable_month`` stay ample,
    so ``room`` is the request's room (§5.11.1)."""
    day, month = NOW.date(), NOW.date().replace(day=1)
    conn.execute("DELETE FROM spend_budgets WHERE period_start IN (%s, %s)", [day, month])
    conn.execute(
        "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, committed_micro_usd) VALUES "
        "('voyage_month', %s, %s, %s), ('variable_month', %s, %s, 0), ('voyage_day', %s, %s, 0)",
        [month, CONFIG.voyage_month, CONFIG.voyage_month - room, month, CONFIG.variable_month, day,
         CONFIG.voyage_month],
    )  # fmt: skip


@pytest.mark.parametrize("fault", ["timeout", "5xx", "budget"])
def test_a_rerank_fault_leaves_the_fused_order_with_rerank_skipped(
    conn: Conn, db: Database, now: datetime, fault: str
) -> None:
    news(conn, 60, now=now)
    request = SearchRequest("harbor ferry news")
    fused = search(db, request, settings=RERANK_OFF)
    assert fused.notices == () and not fused.reranked  # off is a product setting: no notice
    rerank_fake = FakeVoyage()
    if fault == "budget":
        _budget_room(conn, CONFIG.embedding_reserve - 1)
    else:
        rerank_fake.fail_next(fault)
    skipped = search(db, request, reranker=rerank_fake)
    reason = "budget" if fault == "budget" else "unavailable"
    assert skipped.served == "hybrid" and not skipped.reranked
    assert codes(skipped) == {"rerank-skipped": {"reason": reason}}
    assert skipped.ids == fused.ids and [i.score for i in skipped.items] == [i.score for i in fused.items]
    assert len(rerank_fake.calls_to("rerank")) == (0 if fault == "budget" else 1)  # no retry
    reranks = [c for c in skipped.calls if c.feature is Stage.RERANK]
    assert [c.orphaned for c in reranks] == ([True] if fault == "timeout" else [])


def test_the_fake_sees_at_most_w_documents_of_at_most_256_tokens_deny_and_teaser_included(
    conn: Conn, db: Database, now: datetime
) -> None:
    long_body = " ".join(f"harbor ferry crossing {i}" for i in range(200))
    o = outlet(conn, "long.example")
    put(conn, o, [Doc(f"Harbor ferry long read {i}", now - timedelta(hours=i), long_body) for i in range(70)])
    denied = put(conn, o, [Doc("Harbor ferry denied", now, BODY, ai_input="deny")])[0]
    teaser = put(conn, o, [Doc("Harbor ferry teaser", now, None, "Paywalled harbor ferry teaser")])[0]
    for window in (50, 20):
        rerank_fake = FakeVoyage()  # the reranker owns W: the pipeline's own settings keep the shipped 50
        rerank_settings = RerankSettings(True, window)
        result = search(
            db, SearchRequest("harbor ferry denied teaser"), reranker=rerank_fake, rerank_settings=rerank_settings
        )
        sent = rerank_fake.calls_to("rerank")[0].inputs["documents"]
        assert len(sent) == len(result.window) == window
        assert max(voyage_tokenizer().counts(sent)) <= 256
        assert {denied, teaser} <= set(result.window)  # ai_input = deny is reranked (Q-63)
        assert "Harbor ferry teaser\nPaywalled harbor ferry teaser" in sent  # teaser-only: headline and teaser
        assert not any(BODY in d for d in sent if d.startswith("Harbor ferry teaser"))


@pytest.mark.mirror_unguarded  # a search row out of step with its document drives step 7's re-check
def test_a_window_document_missing_from_listable_documents_leaves_the_window(
    conn: Conn, db: Database, now: datetime
) -> None:
    """Step 7 reads the window through ``listable_documents``; a document it does not return leaves the window and the
    set (in production the document at the exact window bound: the legs read ``>=``, the view ``>``, §5.4)."""
    ids = news(conn, 12, now=now)
    request = SearchRequest("harbor ferry news")
    assert ids[0] in search(db, request).window  # the control
    conn.execute("UPDATE documents SET status = 'removed', removed_at = now() WHERE document_id = %s", [ids[0]])
    rerank_fake = FakeVoyage()
    result = search(db, request, reranker=rerank_fake)
    assert ids[0] in ids_of(result.lexical) and ids[0] in ids_of(result.dense)  # the legs still return it
    assert ids[0] not in result.window and ids[0] not in result.ids and len(result.items) == 11
    assert len(rerank_fake.calls_to("rerank")[0].inputs["documents"]) == 11


# ---- AC-6: recency and score (REQ-C2-14, REQ-C2-25) ---------------------------------------------------------


def test_recency_reads_ingested_through_in_the_snapshot_and_is_off_with_a_date_bound_or_sort_newest(
    conn: Conn, db: Database, now: datetime
) -> None:
    o = outlet(conn, "recency.example")
    old = put(conn, o, [Doc("Harbor ferry", now - timedelta(days=20), BODY)])[0]  # matched in its headline (A)
    new = put(conn, o, [Doc("Port news", now - timedelta(hours=1), "Harbor ferry crossing resumed. " + BODY)])[0]
    request = SearchRequest("harbor ferry", mode="lexical")
    assert search(db, request).ids[:2] == (old, new) and search(db, request).ingested_through is None  # m = 1
    conn.execute(
        "INSERT INTO instance_state (key, value) VALUES ('ingested_through', to_jsonb(%s::text))",
        [now.isoformat()],
    )
    recent_first = search(db, request)
    assert recent_first.ingested_through == now and recent_first.ids[:2] == (new, old)
    bounded = replace(request, published_after=now - timedelta(days=60))
    assert search(db, bounded).ids[:2] == (old, new)
    assert search(db, replace(request, sort="newest")).ids[:2] == (old, new)  # relevance order, recency off


VOCABULARY = ["harbor", "ferry", "bridge", "council", "storm", "museum", "river", "budget", "strike", "school"]


def test_score_is_monotone_in_rank_and_in_0_1_over_200_fixture_queries(conn: Conn, db: Database, now: datetime) -> None:
    """REQ-C2-25 over 200 fixture queries: hybrid with rerank, lexical, and semantic; never increasing, in (0, 1]."""
    o = outlet(conn, "scores.example")
    docs = [Doc(" ".join(c).title() + f" {i}", now - timedelta(hours=7 * i), " ".join(c) + ". " + BODY)
            for i, c in enumerate(itertools.combinations(VOCABULARY, 3))]  # fmt: skip
    put(conn, o, docs)
    queries = [" ".join(c) for c in itertools.combinations(VOCABULARY, 2)]
    queries += [" ".join(c) for c in itertools.combinations(VOCABULARY, 3)]
    queries += [" ".join(c) for c in itertools.combinations(VOCABULARY, 4)][: 200 - len(queries)]
    modes = itertools.cycle(["hybrid", "lexical", "semantic", "hybrid"])

    async def body() -> list[SearchResult]:
        async with pipeline(db) as p:
            return [await p.search(SearchRequest(q, mode=next(modes))) for q in queries]  # type: ignore[arg-type]

    results = run(body())
    assert len(results) == 200 and sum(1 for r in results if r.reranked) >= 100
    for result in results:
        scores = [i.score for i in result.items]
        assert scores and all(0 < s <= 1 and round(s, 4) == s for s in scores)
        assert all(a >= b for a, b in itertools.pairwise(scores))


# ---- AC-7: the budget walk's rerank stage (REQ-C2-16, REQ-D2-03) --------------------------------------------


def test_the_budget_walk_stops_rerank_first_then_the_query_embedding_req_c2_16_req_d2_03(
    conn: Conn, db: Database, now: datetime
) -> None:
    """REQ-C2-16's rerank stage and REQ-D2-03's "rerank stops first": room at the reserve reranks; just below it the
    query embedding still runs and rerank alone yields (``budget``); below $0.002 the search is served lexical."""
    news(conn, 30, now=now)
    request = SearchRequest("harbor ferry")
    walk = [
        (CONFIG.embedding_reserve, "hybrid", True, {}),
        (CONFIG.embedding_reserve - 1, "hybrid", False, {"rerank-skipped": {"reason": "budget"}}),
        (1_999, "lexical", False, {"retrieval-degraded": {"served": "lexical"}}),
    ]
    for room, served, reranked, notices in walk:
        _budget_room(conn, room)
        embed_fake, rerank_fake = FakeVoyage(), FakeVoyage()
        result = search(db, request, embedder=embed_fake, reranker=rerank_fake)
        assert (result.served, result.reranked, codes(result)) == (served, reranked, notices)
        assert len(rerank_fake.calls_to("rerank")) == int(reranked)
        assert len(embed_fake.calls_to("embed")) == int(served == "hybrid")


def test_ledger_sums_equal_the_fakes_tokens_with_the_rerank_call_req_c2_16(
    conn: Conn, db: Database, now: datetime
) -> None:
    news(conn, 30, now=now)
    embed_fake, rerank_fake = FakeVoyage(), FakeVoyage()
    result = search(db, SearchRequest("harbor ferry"), embedder=embed_fake, reranker=rerank_fake)
    [rerank_call] = rerank_fake.calls_to("rerank")
    counts = voyage_tokenizer().counts([rerank_call.inputs["query"], *rerank_call.inputs["documents"]])
    rerank_tokens = counts[0] * (len(counts) - 1) + sum(counts[1:])
    ledger = SpendLedger(CONFIG, load_prices())

    @asynccontextmanager
    async def connected() -> AsyncIterator[AsyncConn]:
        async with await connect(db.dsn_as("es_api")) as c:
            yield c

    assert run(ledger.record(connected, result.calls))
    rows = dict(conn.execute("SELECT feature, input_tokens FROM spend_calls").fetchall())
    assert rows == {"embed_query": sum(embed_fake.token_counts), "rerank": rerank_tokens}
    committed = conn.execute("SELECT committed_micro_usd FROM spend_budgets WHERE budget = 'voyage_month'").fetchone()[
        0
    ]  # type: ignore[index]
    price = load_prices()
    assert committed == price.model("voyage-4-lite").input_cost(rows["embed_query"]) + price.model(
        "rerank-3-lite"
    ).input_cost(rerank_tokens)


def test_a_lost_spend_write_stops_rerank_and_the_query_embedding(conn: Conn, db: Database, now: datetime) -> None:
    news(conn, 10, now=now)
    embed_fake, rerank_fake = FakeVoyage(), FakeVoyage()
    result = search(db, SearchRequest("harbor ferry"), embedder=embed_fake, reranker=rerank_fake,
                    line_closed=lambda: True)  # fmt: skip
    assert result.served == "lexical" and embed_fake.calls == [] and rerank_fake.calls == []
    assert codes(result) == {"retrieval-degraded": {"served": "lexical"}}


# ---- modes, degradation and errors --------------------------------------------------------------------------


def test_lexical_mode_makes_no_voyage_call_and_semantic_runs_the_dense_leg_alone(
    conn: Conn, db: Database, now: datetime
) -> None:
    news(conn, 15, now=now)
    embed_fake, rerank_fake = FakeVoyage(), FakeVoyage()
    lexical = search(db, SearchRequest("harbor ferry", mode="lexical"), embedder=embed_fake, reranker=rerank_fake)
    assert lexical.served == "lexical" and lexical.dense is None and lexical.notices == () and lexical.calls == ()
    assert embed_fake.calls == [] and rerank_fake.calls == []
    before = METRICS.snapshot()[SERIAL_METRIC]
    semantic = search(db, SearchRequest("harbor ferry", mode="semantic"))
    assert semantic.served == "semantic" and semantic.lexical is None and ids_of(semantic.dense)
    assert semantic.reranked and METRICS.snapshot()[SERIAL_METRIC] == before


def test_a_space_changed_before_the_snapshot_serves_lexical(conn: Conn, db: Database, now: datetime) -> None:
    news(conn, 10, now=now)
    taken: list[int] = []

    class SpaceMoves:
        def __init__(self, inner: Connections) -> None:
            self.inner = inner

        @asynccontextmanager
        async def connection(self) -> AsyncIterator[AsyncConn]:
            taken.append(1)
            if len(taken) == 2:  # after step 3, before step 4
                with db.connect() as owner, owner.transaction():
                    owner.execute(
                        "UPDATE embedding_spaces SET status = 'retired', retired_at = now() WHERE space_id = 1"
                    )
                    owner.execute(
                        "INSERT INTO embedding_spaces (space_id, provider, model, dimension, output_dtype, "
                        "input_template_version, digest, status, activated_at) "
                        "VALUES (2, 'voyage', 'next', 1024, 'float', 'v2', '\\x02', 'active', now())"
                    )
            async with self.inner.connection() as inner:
                yield inner

        def spare(self) -> AbstractAsyncContextManager[AsyncConn | None]:
            return self.inner.spare()

    rerank_fake = FakeVoyage()
    result = search(db, SearchRequest("harbor ferry"), wrap=SpaceMoves, reranker=rerank_fake)
    assert result.served == "lexical" and result.dense is None and rerank_fake.calls == []
    assert codes(result) == {"retrieval-degraded": {"served": "lexical"}}
    assert [c.feature for c in result.calls] == [Stage.QUERY_EMBEDDING]  # the embedding made is still metered
    assert [n for n in result.notices if isinstance(n, Degraded)] == [Degraded("space_changed")]


class FailingLexical:
    def __init__(self, error: psycopg.Error) -> None:
        self.error = error

    async def retrieve(self, conn: AsyncConn, q: str, filters: LexicalFilters) -> LexicalResult:
        await conn.execute("SELECT 1")
        raise self.error


class Released:
    """Records each connection's transaction status as the pipeline gives it back (the pool would hide a leak: it
    rolls back a connection returned inside a transaction)."""

    def __init__(self, inner: Connections) -> None:
        self.inner = inner
        self.statuses: list[tuple[str, psycopg.pq.TransactionStatus]] = []

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[AsyncConn]:
        async with self.inner.connection() as conn:
            try:
                yield conn
            finally:
                self.statuses.append(("connection", conn.info.transaction_status))

    @asynccontextmanager
    async def spare(self) -> AsyncIterator[AsyncConn | None]:
        async with self.inner.spare() as conn:
            try:
                yield conn
            finally:
                if conn is not None:
                    self.statuses.append(("spare", conn.info.transaction_status))


def test_a_database_error_in_a_leg_is_503_and_leaves_no_transaction_open(
    conn: Conn, db: Database, now: datetime
) -> None:
    """Both connections leave the pipeline outside any transaction when a leg fails: the snapshot's and the second's."""
    news(conn, 5, now=now)
    seen: dict[Mode, Released] = {}

    async def body(mode: Mode) -> None:
        def wrap(c: Connections) -> Connections:
            seen[mode] = Released(c)
            return seen[mode]

        async with pipeline(db, wrap=wrap) as p:
            # a `hybrid` lexical leg's statement timeout is served `semantic` since Q-119 (test_lexical_timeout.py)
            timeout = mode == "lexical"
            p.lexical = FailingLexical(psycopg.errors.QueryCanceled() if timeout else psycopg.errors.InternalError_())
            with pytest.raises(RetrievalUnavailableError):
                await p.search(SearchRequest("harbor ferry", mode=mode))

    for mode in ("lexical", "hybrid"):
        run(body(mode))
    idle = psycopg.pq.TransactionStatus.IDLE
    assert [kind for kind, _ in seen["lexical"].statuses] == ["connection", "connection"]
    assert [kind for kind, _ in seen["hybrid"].statuses] == ["connection", "spare", "connection"]
    assert all(status == idle for r in seen.values() for _, status in r.statuses)
    assert RetrievalUnavailableError("x").problem().status == 503


def test_without_window_days_nothing_is_read(conn: Conn, db: Database, now: datetime) -> None:
    news(conn, 5, now=now)
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
    result = search(db, SearchRequest("harbor ferry"))
    assert result.items == () and result.window_start is None and result.watermark >= 0


# ---- M1.11a AC-3: neither connection idles in its transaction while the other leg runs (REQ-C1-07) ----------------

# The server ends a session idle in its transaction after this long (lowered for these sessions only; the repository's
# ops/postgresql.conf keeps Part 03 §3.1.1's 30 s), and a leg is held longer than that.
IDLE_LIMIT = "idle_in_transaction_session_timeout=1000"
HOLD_S = 1.5


class HeldLexical:
    """The real lexical leg, after ``holds`` statements of ``seconds`` each on its own connection."""

    def __init__(self, inner: Any, seconds: float, holds: int = 1) -> None:
        self.inner, self.seconds, self.holds = inner, seconds, holds

    async def retrieve(self, conn: AsyncConn, q: str, filters: LexicalFilters) -> LexicalResult:
        for _ in range(self.holds):
            await conn.execute("SELECT pg_sleep(%s)", [self.seconds])
        return await self.inner.retrieve(conn, q, filters)  # type: ignore[no-any-return]


class HeldDense:
    """The real dense leg, after ``holds`` statements of ``seconds`` each on its own (the second) connection."""

    def __init__(self, inner: Any, seconds: float, holds: int = 1) -> None:
        self.inner, self.seconds, self.holds = inner, seconds, holds

    async def retrieve(self, conn: AsyncConn, *args: Any, **kwargs: Any) -> Any:
        for _ in range(self.holds):
            await conn.execute("SELECT pg_sleep(%s)", [self.seconds])
        return await self.inner.retrieve(conn, *args, **kwargs)


@pytest.mark.parametrize("held", ["lexical", "dense"])
def test_a_leg_held_past_the_idle_limit_never_leaves_the_other_connection_idle(
    conn: Conn, db: Database, now: datetime, held: str
) -> None:
    """The lexical leg held: the second transaction ends as soon as its dense leg does, so it is never idle while the
    lexical one runs. The dense leg held: the first connection waits for it inside a statement. Either way the request
    is served on two connections, with the same ids as unheld, and both go back outside any transaction."""
    news(conn, 30, now=now)
    request = SearchRequest("harbor ferry")
    plain = search(db, request)
    seen: list[Released] = []

    def wrap(c: Connections) -> Connections:
        seen.append(Released(c))
        return seen[0]

    async def body() -> SearchResult:
        async with pipeline(db, wrap=wrap, options=f"-c {IDLE_LIMIT}") as p:
            if held == "lexical":
                p.lexical = HeldLexical(p.lexical, HOLD_S)
            else:
                p.dense = HeldDense(p.dense, HOLD_S)
            return await p.search(request)

    before = METRICS.snapshot()[SERIAL_METRIC]
    result = run(body())
    assert METRICS.snapshot()[SERIAL_METRIC] == before  # the legs ran at once, on two connections
    assert result.served == "hybrid" and result.ids == plain.ids
    assert ids_of(result.lexical) == ids_of(plain.lexical) and ids_of(result.dense) == ids_of(plain.dense)
    assert [kind for kind, _ in seen[0].statuses] == ["connection", "spare", "connection"]
    assert all(status == psycopg.pq.TransactionStatus.IDLE for _, status in seen[0].statuses)


def test_a_dense_leg_longer_than_the_statement_timeout_is_a_clean_refusal(
    conn: Conn, db: Database, now: datetime
) -> None:
    """The dense leg held as three statements, each inside the role's statement timeout and longer than the idle
    limit together: the first connection's wait is cancelled by the statement timeout (a ``QueryCanceled``, never
    the server ending an idle session), the request is a 503, and both connections go back outside any
    transaction."""
    news(conn, 10, now=now)
    seen: list[Released] = []

    def wrap(c: Connections) -> Connections:
        seen.append(Released(c))
        return seen[0]

    async def body() -> None:
        # the idle limit at 1.5 s: the fixed tree's first connection, its wait cancelled at 1 s, sits in its aborted
        # transaction until the dense leg ends at 1.8 s (0.8 s, a 0.7 s margin); the pre-fix tree idles it 1.8 s
        options = "-c idle_in_transaction_session_timeout=1500 -c statement_timeout=1000"
        async with pipeline(db, wrap=wrap, options=options) as p:
            p.dense = HeldDense(p.dense, 0.6, holds=3)
            await p.search(SearchRequest("harbor ferry"))

    with pytest.raises(RetrievalUnavailableError) as raised:
        run(body())
    causes = []
    at: BaseException | None = raised.value
    while at is not None:
        causes.append(type(at))
        at = at.__cause__
    assert psycopg.errors.QueryCanceled in causes and psycopg.errors.IdleInTransactionSessionTimeout not in causes
    assert [kind for kind, _ in seen[0].statuses] == ["connection", "spare", "connection"]
    assert all(status == psycopg.pq.TransactionStatus.IDLE for _, status in seen[0].statuses)
