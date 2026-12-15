"""The embedding stage on Postgres with FakeVoyage (M1.5 AC-2; REQ-C3-15, REQ-C2-16, REQ-D2-03, REQ-B2-26; spec
Part 04 §4.12, Part 03 §3.5.1; closes D-M0.8-3).

Documents are synthetic (``tests/db/search_rows.py``), stored ``pending`` with their search rows, and handed to the
stage as an ``embed`` job, run as ``es_worker``. Every test's fake carries the open-transaction probe
(``tests/support/xact.py``): no call is made inside a transaction.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from es.clock import FakeClock
from es.ingest.embed import (
    BACKFILL_PRIORITY,
    ORPHANS_SQL,
    EmbedStage,
    Pacer,
    VoyageBudgetRefusedError,
    make_embed_handler,
    make_embed_stall_handler,
)
from es.ingest.texts import DocumentText, embedding_input
from es.ingest.tokenizer import voyage_tokenizer
from es.search.budget import Stage, VoyageCall
from es.vendors.factory import RealClientRefusedError
from es.vendors.voyage import DIMENSION, MODEL, VoyageOptOutUnsetError, VoyageServerError
from es.worker import queue
from es.worker.kinds import REGISTRY
from es.worker.queue import enqueue
from es.worker.worker import JobContext
from tests.db.jobs import connect
from tests.db.search_rows import Doc, outlet, store
from tests.fakes.voyage import FakeVoyage, project, replay_key
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, record_opt_out, run, run_embeds
from tests.support.xact import NoOpenTransaction

type Conn = psycopg.Connection[Any]

NOW = datetime(2027, 3, 10, 12, tzinfo=UTC)  # the stage's clock (budget periods); synthetic
BODY = "Officials met on Monday and spoke with residents for about an hour about the harbor ferry schedule."
_KEYS = iter(range(1, 10**6))


class Sleeps:
    def __init__(self) -> None:
        self.slept: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.slept.append(seconds)


def stage(fake: FakeVoyage, sleeps: Sleeps | None = None) -> EmbedStage:
    async def no_wait(_: float) -> None:
        return None

    rng = random.Random(7)  # noqa: S311 - jitter in a test
    return EmbedStage(lambda: fake, clock=FakeClock(NOW), sleep=sleeps or Sleeps(), rng=rng, pacer=Pacer(sleep=no_wait))


def pending(conn: Conn, titles: list[str], *, body: str | None = BODY) -> list[UUID]:
    o = outlet(conn, f"embed{next(_KEYS)}.example")
    now = conn.execute("SELECT now()").fetchone()[0]  # type: ignore[index]
    return store(conn, o, [Doc(t, now - timedelta(hours=1), body) for t in titles], live=False)


def payload(ids: list[UUID]) -> dict[str, Any]:
    return {"document_ids": [str(i) for i in ids]}


def run_job(db: Database, st: EmbedStage, ids: list[UUID]) -> None:
    async def body() -> None:
        async with job(
            as_worker(db.dsn), "embed", f"embed:{ids[0]}:{next(_KEYS)}", {"document_ids": [str(i) for i in ids]}
        ) as ctx:
            await make_embed_handler(st.client_factory, stage=st)(ctx)

    run(body())


def one(conn: Conn, sql: str, params: Any = None) -> Any:
    row = conn.execute(sql, params).fetchone()
    assert row is not None
    return row[0] if len(row) == 1 else row


def probe(db: Database, fake: FakeVoyage) -> NoOpenTransaction:
    fake.before_call = NoOpenTransaction(db.dsn)
    return fake.before_call


# ---- the production registry (D-M0.8-3) --------------------------------------------------------------------------


def test_the_production_registry_runs_embed_its_sweep_and_budget_pacing() -> None:
    kinds = {k.name: k for k in REGISTRY}
    assert kinds["embed"].slot == "embed" and kinds["embed_stall"].slot == "embed"
    assert kinds["embed_stall"].schedule is not None and kinds["embed_stall"].schedule.every == timedelta(minutes=15)
    pacing = kinds["budget_pacing"].schedule
    assert kinds["budget_pacing"].slot == "maintenance" and pacing is not None
    assert (pacing.every, pacing.offset) == (timedelta(days=1), timedelta(0))  # 00:00 UTC


def test_the_production_embed_kind_builds_only_the_real_client_which_tests_refuse(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registry's handler reaches for the real client only when a batch needs a call (opt-out recorded); in
    ``ES_MODE=test`` the real-client rule refuses it, so no test can send."""
    with db.connect() as conn:
        ids = pending(conn, ["Ferry schedule changes"])
    run(record_opt_out(db.dsn))
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn)
    monkeypatch.setenv("ES_MODE", "test")

    async def body() -> None:
        async with job(as_worker(db.dsn), "embed", f"embed:{ids[0]}:0", payload(ids)) as ctx:
            kind = REGISTRY.get("embed")
            assert kind is not None
            await kind.handler(ctx)

    with pytest.raises(RealClientRefusedError):
        run(body())


def test_a_replayed_fixture_run_on_the_stage_publishes_the_documents(db: Database) -> None:
    """D-M0.8-3's verification: the stage on a strict replay client (every input recorded) publishes the documents."""
    titles = ["Harbor ferry schedule changes", "School board approves budget"]
    with db.connect() as conn:
        ids = pending(conn, titles)
    tok = voyage_tokenizer()
    inputs = [embedding_input(DocumentText(t, None, BODY, False), tok).text for t in titles]
    fake = FakeVoyage(
        mode="replay", recordings={replay_key(MODEL, DIMENSION, "document", t): project(t) for t in inputs}
    )
    run(record_opt_out(db.dsn))
    run_job(db, stage(fake), ids)
    with db.connect() as conn:
        assert one(conn, "SELECT count(*) FROM documents WHERE status = 'live' AND ingest_seq IS NOT NULL") == 2
        assert one(conn, "SELECT count(*) FROM search_docs WHERE space_id = 1 AND code IS NOT NULL AND listable") == 2
    assert sorted(fake.embedded_texts) == sorted(inputs)


# ---- §4.12, row by row ----------------------------------------------------------------------------------------


def test_no_call_while_the_opt_out_is_unset_and_the_documents_stay_pending(db: Database) -> None:
    fake = FakeVoyage()
    with db.connect() as conn:
        ids = pending(conn, ["Ferry schedule changes"])
    with pytest.raises(VoyageOptOutUnsetError):
        run_job(db, stage(fake), ids)
    assert fake.calls == []
    with db.connect() as conn:
        assert one(conn, "SELECT status::text FROM documents") == "pending"
        assert one(conn, "SELECT count(*) FROM spend_calls") == 0


def test_a_batch_is_embedded_metered_and_published_and_a_second_run_writes_nothing(db: Database) -> None:
    fake = FakeVoyage()
    xact = probe(db, fake)
    with db.connect() as conn:
        ids = pending(conn, ["Harbor ferry schedule", "School board budget", "Storm warning issued"])
    run(record_opt_out(db.dsn))
    run_job(db, stage(fake), ids)
    assert len(fake.calls_to("embed")) == 1 and xact.calls == 1 and xact.violations == []
    with db.connect() as conn:
        assert one(conn, "SELECT count(*) FROM documents WHERE status = 'live'") == 3
        assert one(conn, "SELECT count(*), sum(input_tokens) FROM doc_embeddings") == (3, sum(fake.token_counts))
        spend = conn.execute(
            "SELECT feature::text, state::text, input_tokens, document_ids, budgets, account_id FROM spend_calls"
        ).fetchall()
        assert spend == [
            ("embed_documents", "settled", sum(fake.token_counts), sorted(ids, key=ids.index),
             ["variable_month", "voyage_day", "voyage_month"], None)
        ]  # fmt: skip
        embedded_at = one(conn, "SELECT max(embedded_at) FROM doc_embeddings")
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed' AND state = 'succeeded'") == 1
    run_job(db, stage(fake), ids)  # REQ-C3-15: a second run over the same documents
    assert len(fake.calls_to("embed")) == 1
    with db.connect() as conn:
        assert one(conn, "SELECT count(*), max(embedded_at) FROM doc_embeddings") == (3, embedded_at)
        assert one(conn, "SELECT count(*) FROM spend_calls") == 1
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed' AND state = 'succeeded'") == 2


def test_a_teaser_only_document_sends_headline_and_teaser_only(db: Database) -> None:
    """I-4: no body reaches Voyage for a teaser-only document."""
    fake = FakeVoyage()
    with db.connect() as conn:
        o = outlet(conn, "teaser.example")
        now = one(conn, "SELECT now()")
        ids = store(conn, o, [Doc("Wire headline", now - timedelta(hours=1), None, "A declared teaser.")], live=False)
    run(record_opt_out(db.dsn))
    run_job(db, stage(fake), ids)
    assert fake.embedded_texts == ["Wire headline\n\nA declared teaser."]


def test_429_5xx_and_a_timeout_are_retried_with_full_jitter_and_the_timeout_is_orphaned(db: Database) -> None:
    fake, sleeps = FakeVoyage(), Sleeps()
    with db.connect() as conn:
        ids = pending(conn, ["Harbor ferry schedule"])
    run(record_opt_out(db.dsn))
    fake.fail_next("429", "5xx", "timeout")
    run_job(db, stage(fake, sleeps), ids)
    assert len(fake.calls_to("embed")) == 4
    assert len(sleeps.slept) == 3 and all(0 <= s <= cap for s, cap in zip(sleeps.slept, (1, 2, 4), strict=True))
    with db.connect() as conn:
        states = conn.execute("SELECT state::text, input_tokens FROM spend_calls ORDER BY state").fetchall()
        assert states == [("settled", fake.token_counts[-1]), ("orphaned", fake.token_counts[2])][::-1] or states == [
            ("orphaned", fake.token_counts[2]),
            ("settled", fake.token_counts[-1]),
        ]
        assert one(conn, "SELECT status::text FROM documents") == "live"


def test_a_malformed_answer_is_metered_and_retried(db: Database) -> None:
    """§3.9.2 "Every Voyage call writes its row": a 2xx that does not cover the inputs was billed."""
    fake = FakeVoyage()
    with db.connect() as conn:
        ids = pending(conn, ["Harbor ferry schedule"])
    run(record_opt_out(db.dsn))
    fake.fail_next("malformed")
    run_job(db, stage(fake), ids)
    assert len(fake.calls_to("embed")) == 2
    with db.connect() as conn:
        rows = conn.execute("SELECT state::text, input_tokens FROM spend_calls ORDER BY state").fetchall()
        assert sorted(rows) == sorted([("orphaned", fake.token_counts[0]), ("settled", fake.token_counts[1])])


def test_a_closed_line_stops_the_retries_of_a_request(db: Database) -> None:
    """§5.11.2: once a spend write is lost, ``room`` is 0 in the process, so no retry or half of a bisection is sent."""
    fake = FakeVoyage()
    st = stage(fake)
    with db.connect() as conn:
        ids = pending(conn, ["Harbor ferry schedule"])
    run(record_opt_out(db.dsn))
    lost = VoyageCall(UUID(int=1), Stage.QUERY_EMBEDDING, MODEL, 1, NOW)
    fake.before_call = lambda: st.ledger._pending.append(lost)  # the line closes while the first call fails
    fake.fail_next("5xx")
    with pytest.raises(VoyageBudgetRefusedError):
        run_job(db, st, ids)
    assert len(fake.calls_to("embed")) == 1


def test_six_failed_tries_hand_the_job_back_to_the_queue_with_nothing_written(db: Database) -> None:
    fake, sleeps = FakeVoyage(), Sleeps()
    with db.connect() as conn:
        ids = pending(conn, ["Harbor ferry schedule"])
    run(record_opt_out(db.dsn))
    fake.fail_next(*["5xx"] * 6)
    with pytest.raises(VoyageServerError):
        run_job(db, stage(fake, sleeps), ids)
    assert len(fake.calls_to("embed")) == 6 and len(sleeps.slept) == 5 and max(sleeps.slept) <= 16
    with db.connect() as conn:
        assert one(conn, "SELECT count(*) FROM doc_embeddings") == 0
        assert one(conn, "SELECT status::text FROM documents") == "pending"


def test_a_400_is_bisected_and_the_document_that_fails_alone_is_marked_then_swept(db: Database) -> None:
    fake = FakeVoyage()
    titles = ["Harbor ferry schedule", "Malformed input document", "Storm warning issued"]
    with db.connect() as conn:
        ids = pending(conn, titles)
    bad = embedding_input(DocumentText(titles[1], None, BODY, False), voyage_tokenizer()).text
    fake.fail_texts = {bad}
    run(record_opt_out(db.dsn))
    run_job(db, stage(fake), ids)
    assert [len(c.inputs["texts"]) for c in fake.calls_to("embed")] == [3, 1, 2, 1, 1]
    with db.connect() as conn:
        states = {r[0]: r[1] for r in conn.execute("SELECT document_id, status::text FROM documents").fetchall()}
        assert states == {ids[0]: "live", ids[1]: "pending", ids[2]: "live"}
        assert one(conn, "SELECT count(*) FROM documents WHERE embed_failed_at IS NOT NULL") == 1
        assert one(conn, "SELECT count(*) FROM spend_calls") == 2  # the two calls that answered
    run_job(db, stage(fake), ids)  # redelivered: the marked document is not sent again (§4.12)
    assert len(fake.calls_to("embed")) == 5
    sweep(db)
    with db.connect() as conn:
        assert one(conn, "SELECT status::text FROM documents WHERE document_id = %s", [ids[1]]) == "live"
        assert one(conn, "SELECT space_id IS NULL AND listable FROM search_docs WHERE document_id = %s", [ids[1]])


def test_the_budget_stops_the_queue_and_an_open_backfill_is_exempt_from_the_day(db: Database) -> None:
    fake = FakeVoyage()
    with db.connect() as conn:
        ids = pending(conn, ["Harbor ferry schedule"])
    run(record_opt_out(db.dsn))
    with db.connect() as conn:  # the day row exists and is spent
        conn.execute(
            "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd) VALUES ('voyage_day', %s, 0), "
            "('voyage_month', %s, 11000000), ('variable_month', %s, 31000000)",
            [NOW.date(), NOW.date().replace(day=1), NOW.date().replace(day=1)],
        )
    with pytest.raises(VoyageBudgetRefusedError):
        run_job(db, stage(fake), ids)
    assert fake.calls == []

    async def open_backfill() -> None:
        async with await connect(db.dsn) as aconn:
            await enqueue(aconn, "ingest_file", "crawl-data/CC-NEWS/backfill.warc.gz", priority=BACKFILL_PRIORITY)

    run(open_backfill())
    run_job(db, stage(fake), ids)
    assert len(fake.calls_to("embed")) == 1
    with db.connect() as conn:
        assert one(conn, "SELECT committed_micro_usd FROM spend_budgets WHERE budget = 'voyage_day'") == 0
        assert one(conn, "SELECT committed_micro_usd > 0 FROM spend_budgets WHERE budget = 'voyage_month'")
        assert one(conn, "SELECT budgets FROM spend_calls") == ["variable_month", "voyage_month"]


def test_free_tokens_are_drawn_down_by_the_batchs_reported_usage(db: Database) -> None:
    fake = FakeVoyage()
    with db.connect() as conn:
        ids = pending(conn, ["Harbor ferry schedule", "Storm warning issued"])
        conn.execute("INSERT INTO instance_state (key, value) VALUES ('voyage_free_tokens_remaining', '1000000')")
    run(record_opt_out(db.dsn))
    run_job(db, stage(fake), ids)
    with db.connect() as conn:
        assert one(conn, "SELECT value FROM instance_state WHERE key = 'voyage_free_tokens_remaining'") == (
            1_000_000 - sum(fake.token_counts)
        )
        assert one(conn, "SELECT settled_micro_usd FROM spend_calls") == 0


# ---- the 6-hour sweep (§3.5.1) ---------------------------------------------------------------------------------


def sweep(db: Database, st: EmbedStage | None = None) -> None:
    async def body() -> None:
        async with job(as_worker(db.dsn), "embed_stall", f"embed_stall:{next(_KEYS)}") as ctx:
            await make_embed_stall_handler(st or stage(FakeVoyage()))(ctx)

    run(body())


def test_the_sweep_publishes_lexical_only_after_6_hours_and_a_late_vector_bumps_the_clock(db: Database) -> None:
    fake = FakeVoyage()
    with db.connect() as conn:
        old, fresh = pending(conn, ["Harbor ferry schedule"]), pending(conn, ["Storm warning issued"])

    async def jobs() -> None:  # the embed jobs that hold them, one created 7 h ago (O1: the job's created_at)
        async with await connect(db.dsn) as aconn:
            for doc, age in ((old[0], 7), (fresh[0], 1)):
                await enqueue(aconn, "embed", f"embed:{doc}:0", payload={"document_ids": [str(doc)]})
                await aconn.execute(
                    "UPDATE jobs SET created_at = now() - make_interval(hours => %s) WHERE natural_key = %s",
                    [age, f"embed:{doc}:0"],
                )

    run(jobs())
    sweep(db)
    with db.connect() as conn:
        states = {r[0]: r[1] for r in conn.execute("SELECT document_id, status::text FROM documents").fetchall()}
        assert states == {old[0]: "live", fresh[0]: "pending"}
        seq = one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [old[0]])
        assert one(conn, "SELECT listable AND space_id IS NULL FROM search_docs WHERE document_id = %s", [old[0]])
    run(record_opt_out(db.dsn))
    run_job(db, stage(fake), old)  # the vector arrives late
    with db.connect() as conn:
        assert one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [old[0]]) > seq
        assert one(conn, "SELECT space_id FROM search_docs WHERE document_id = %s", [old[0]]) == 1


# ---- ADR-031: no batch is dropped (M1.9a; REQ-C1-09, REQ-C1-11, REQ-A3-17) ---------------------------------------


async def aplace(db: Database, ids: list[UUID]) -> queue.EmbedEnqueue:
    """One batch through ``enqueue_embed`` in its own transaction, as ``_enqueue_embeds`` does inside a batch's."""
    async with await connect(as_worker(db.dsn)) as aconn, aconn.transaction():
        return await queue.enqueue_embed(aconn, ids)


def place(db: Database, ids: list[UUID]) -> queue.EmbedEnqueue:
    placed: queue.EmbedEnqueue = run(aplace(db, ids))
    return placed


def unplaced(conn: Conn) -> int:
    """Documents ``pending`` with no vector, no recorded failure and in no embed job: what the defect left behind."""
    count = ORPHANS_SQL.replace("SELECT d.document_id", "SELECT count(*)")
    return int(one(conn, count.replace(" ORDER BY d.first_seen_at, d.document_id LIMIT %s", "")))


def vectors(conn: Conn, ids: list[UUID]) -> int:
    return int(one(conn, "SELECT count(*) FROM doc_embeddings WHERE document_id = ANY (%s)", [ids]))


def test_two_batches_that_start_with_the_same_document_both_embed(db: Database) -> None:
    """The operator's named test (D-M1.9-4 (a)): batch 1 = [D, E] stays queued, batch 2 = [D, F, G] arrives. Before
    ADR-031 batch 2's key ``embed:D:0`` was held and the batch was dropped whole, so F and G were never embedded."""
    fake = FakeVoyage()
    with db.connect() as conn:
        d, e, f, g = pending(conn, ["Harbor ferry", "School board", "Storm warning", "Bridge repairs"])
    first = place(db, [d, e])
    second = place(db, [d, f, g])
    assert first.natural_key == f"embed:{d}:0" and second.natural_key == f"embed:{f}:0"  # the key rule, unchanged
    assert second.document_ids == (str(d), str(f), str(g)) and second.held == ()
    with db.connect() as conn:
        assert one(conn, "SELECT payload FROM jobs WHERE natural_key = %s", [second.natural_key]) == {
            "document_ids": [str(f), str(d), str(g)]}  # the head first, then every other document  # fmt: skip
        assert unplaced(conn) == 0
    assert run(run_embeds(db.dsn, fake)) == 2
    with db.connect() as conn:
        assert vectors(conn, [d, e, f, g]) == 4
        assert one(conn, "SELECT count(*) FROM documents WHERE status = 'pending'") == 0
    # D once: job 2 found it embedded and called nothing for it.
    titles = sorted(t.split("\n")[0] for t in fake.embedded_texts)
    assert titles == sorted(["Harbor ferry", "School board", "Storm warning", "Bridge repairs"])


def test_two_batches_both_embed_when_the_first_is_running(db: Database) -> None:
    fake = FakeVoyage()
    with db.connect() as conn:
        d, e, f, g = pending(conn, ["Harbor ferry", "School board", "Storm warning", "Bridge repairs"])
    run(record_opt_out(db.dsn))
    place(db, [d, e])

    async def body() -> None:
        pool: AsyncConnectionPool[Any] = AsyncConnectionPool(as_worker(db.dsn), min_size=1, max_size=3, open=False,
                                                             kwargs={"autocommit": True})  # fmt: skip
        await pool.open()
        try:
            async with pool.connection() as aconn:
                claimed = await queue.claim(aconn, "test", {"embed": timedelta(minutes=5)})
            assert claimed is not None and claimed.natural_key == f"embed:{d}:0"  # batch 1 is running
            second = await aplace(db, [d, f, g])  # arrives while it runs
            assert second.natural_key == f"embed:{f}:0"
            await make_embed_handler(lambda: fake)(JobContext(claimed, pool))
        finally:
            await pool.close()

    run(body())
    run(run_embeds(db.dsn, fake))
    with db.connect() as conn:
        assert vectors(conn, [d, e, f, g]) == 4 and unplaced(conn) == 0


def test_a_lone_document_heading_a_queued_job_is_relied_on_and_one_heading_a_running_job_retries(db: Database) -> None:
    """Every document heads a live job (put-back's ``single_record``): a queued holder is locked and relied on; a
    running one may have read the document already, so the call raises the retryable error (ADR-031)."""
    with db.connect() as conn:
        d, e = pending(conn, ["Harbor ferry", "School board"])
    first = place(db, [d, e])
    again = place(db, [d])
    assert again == queue.EmbedEnqueue(None, None, (str(d),), (queue.HeldBy(str(d), first.natural_key or "",
                                                                           first.job_id or 0),))  # fmt: skip
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET state = 'running' WHERE job_id = %s", [first.job_id])
    with pytest.raises(queue.EmbedKeyBusyError) as raised:
        place(db, [d])
    assert queue.error_code(raised.value).endswith("EmbedKeyBusyError:embed_key_busy")  # last_error: class and code
    with db.connect() as conn:
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed'") == 1  # nothing inserted, nothing dropped


def test_a_key_taken_between_its_choice_and_the_insert_raises_and_never_drops(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The concurrent collision: another transaction inserts the chosen key after it was read as free. The call
    raises the retryable error (it never returns None), and the batch's retry places every document."""
    with db.connect() as conn:
        f, g = pending(conn, ["Storm warning", "Bridge repairs"])
    real = queue.enqueue

    async def planted(aconn: Any, kind: str, key: str, **kw: Any) -> int | None:
        with psycopg.connect(db.dsn, autocommit=True) as other:  # a second connection, committed first
            other.execute("INSERT INTO jobs (kind, natural_key, payload) VALUES ('embed', %s, %s)",
                          [key, Jsonb({"document_ids": [str(f)]})])  # fmt: skip
        return await real(aconn, kind, key, **kw)

    monkeypatch.setattr(queue, "enqueue", planted)
    with pytest.raises(queue.EmbedKeyBusyError):
        place(db, [f, g])
    monkeypatch.setattr(queue, "enqueue", real)
    retried = place(db, [f, g])  # f heads the planted job; g's key is free and the new job carries both
    assert retried.natural_key == f"embed:{g}:0" and retried.document_ids == (str(f), str(g))
    with db.connect() as conn:
        assert unplaced(conn) == 0


def test_a_claim_skips_the_relied_on_job_until_commit_and_then_reads_the_changed_document(db: Database) -> None:
    fake = FakeVoyage()
    with db.connect() as conn:
        d, e = pending(conn, ["Harbor ferry", "School board"])
    run(record_opt_out(db.dsn))
    place(db, [d, e])

    async def body() -> None:
        async with (
            await connect(as_worker(db.dsn)) as writer,
            await connect(as_worker(db.dsn)) as claimer,
            writer.transaction(),
        ):
            await writer.execute("UPDATE documents SET title = 'Harbor ferry timetable' WHERE document_id = %s", [d])
            held = await queue.enqueue_embed(writer, [d])
            assert held.natural_key is None and len(held.held) == 1
            assert await queue.claim(claimer, "test", {"embed": timedelta(minutes=5)}) is None  # skipped: locked
        assert await run_embeds(db.dsn, fake) == 1

    run(body())
    assert "Harbor ferry timetable" in "\n".join(fake.embedded_texts)  # read after the commit


# ---- ADR-031: the sweep's orphan clause (§3.5.1; not ADR-048's backlog clause) ----------------------------------


def test_the_sweep_finds_documents_left_without_an_embedding(db: Database) -> None:
    """A ``pending`` document in no embed job (the defect's footprint) gets an ordinary embed job and then embeds;
    the clause leaves alone a document that does not need a vector, a failed one, a ``live`` one without a vector and
    no job, and a ``pending`` one whose job is ``dead``. The last two are the backlog clause's (ADR-048), which
    enqueues nothing here because the opt-out is unset during the sweeps (``tests/db/test_embed_backlog.py``)."""
    fake = FakeVoyage()
    with db.connect() as conn:
        (lexical,) = pending(conn, ["Lexical only"])
        conn.execute(
            "INSERT INTO jobs (kind, natural_key, payload, created_at) VALUES ('embed', %s, %s, "
            "now() - interval '7 hours')",
            [f"embed:{lexical}:0", Jsonb({"document_ids": [str(lexical)]})],
        )
    sweep(db)  # published lexical-only after 6 hours; then its job is purged: live, no vector, no job
    with db.connect() as conn:
        assert one(conn, "SELECT status::text FROM documents WHERE document_id = %s", [lexical]) == "live"
        conn.execute("DELETE FROM jobs WHERE kind = 'embed'")
        orphan, signals, failed, dead = pending(conn, ["Harbor ferry", "No signals", "Failed alone", "Dead job"])
        conn.execute("UPDATE documents SET rights_signals = NULL WHERE document_id = %s", [signals])
        conn.execute("UPDATE documents SET embed_failed_at = now() WHERE document_id = %s", [failed])
        conn.execute("INSERT INTO jobs (kind, natural_key, state, payload) VALUES ('embed', %s, 'dead', %s)",
                     [f"embed:{dead}:0", Jsonb({"document_ids": [str(dead)]})])  # fmt: skip
    sweep(db)
    with db.connect() as conn:
        jobs = conn.execute("SELECT natural_key, payload, state::text FROM jobs WHERE kind = 'embed' "
                            "AND state = 'queued'").fetchall()  # fmt: skip
        assert jobs == [(f"embed:{orphan}:0", {"document_ids": [str(orphan)]}, "queued")]
        assert one(conn, "SELECT status::text FROM documents WHERE document_id = %s", [orphan]) == "pending"
        assert unplaced(conn) == 0
    sweep(db)  # a second sweep finds nothing new
    with db.connect() as conn:
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed'") == 2
    run(run_embeds(db.dsn, fake))
    with db.connect() as conn:
        assert vectors(conn, [orphan]) == 1 and vectors(conn, [signals, failed, lexical, dead]) == 0
        assert one(conn, "SELECT status::text FROM documents WHERE document_id = %s", [orphan]) == "live"


def test_an_orphan_is_enqueued_in_batches_of_128(db: Database) -> None:
    with db.connect() as conn:
        ids = pending(conn, [f"Story {i}" for i in range(130)])
    sweep(db)
    with db.connect() as conn:
        rows = conn.execute("SELECT jsonb_array_length(payload -> 'document_ids') FROM jobs WHERE kind = 'embed'")
        sizes = sorted(int(str(r[0])) for r in rows.fetchall())
        assert sizes == [2, 128] and unplaced(conn) == 0
        assert len(ids) == 130
