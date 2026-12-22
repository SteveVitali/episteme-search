"""The backlog clause of ``embed_stall`` on Postgres with FakeVoyage (M3.4a AC-1 to AC-5a, AC-7 to AC-10; ADR-048;
closes D-M1.5-1; REQ-C3-15, REQ-C2-16, REQ-D2-03, REQ-C1-11 cited; spec Part 04 §4.12, §4.14, Part 03 §3.5.1, §3.8.1),
and the 6-hour age from the first job of a document's run (M3.4d AC-1 to AC-3, AC-5; ADR-060; closes D-M3.4a-1;
§3.5.1 as amended by Q-107).

A document that needs a vector and that no live ``embed`` job holds gets a new job by its newest job's state: ``dead``,
``succeeded`` or purged at the next sweep, ``failed`` an hour after it failed, ``cancelled`` never; and only while the
embed slot's own check would admit the batch. The 6-hour age and the hour read the database clock, so the tests move
``created_at`` and ``finished_at`` back. Synthetic documents; no vendor call.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg.types.json import Jsonb

from es.config.prices import load_prices
from es.db.suppressions import Scope, Suppression, apply_suppression, lift_suppressions
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.ingest import embed
from es.ingest.embed import (
    BACKFILL_PRIORITY,
    BACKLOG_METRIC,
    CANCELLED_METRIC,
    EmbedStage,
    VoyageBudgetRefusedError,
    backfill_open,
    estimated_tokens,
    make_embed_handler,
)
from es.ingest.texts import DocumentText, embedding_input
from es.ingest.tokenizer import voyage_tokenizer
from es.obs.metrics import METRICS
from es.ops.admin import job_cancel
from es.search.budget import REFUSED_METRIC, Stage, VoyageCall
from es.search.query_embedding import prepare
from es.vendors.voyage import MODEL
from es.worker import queue
from es.worker.kinds import REGISTRY, JobKind, Registry
from es.worker.retention import retention
from es.worker.worker import Worker
from tests.db.jobs import connect, wait_for
from tests.db.search_rows import publish
from tests.db.test_embed_stage import BODY, NOW, one, pending, place, run_job, stage, sweep, vectors
from tests.fakes.extract import CRAWLED_AT, observation
from tests.fakes.queue_kinds import FAST
from tests.fakes.voyage import FakeVoyage
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, load_fixture_registry, record_opt_out, run
from tests.support.pipeline_docs import feed
from tests.support.search import as_api
from tests.support.warcgen import page

type Conn = psycopg.Connection[Any]

_N = iter(range(1, 10**6))


def finished(conn: Conn, ids: list[UUID], state: str, *, created_h: float = 2, finished_min: float = 0) -> int:
    """An ``embed`` job over ``ids`` in ``state``, created ``created_h`` hours and finished ``finished_min`` minutes
    ago (a live state has no finish)."""
    ended = None if state in ("queued", "running") else finished_min
    return int(
        one(
            conn,
            "INSERT INTO jobs (kind, natural_key, state, payload, created_at, finished_at, lease_expires_at) "
            "VALUES ('embed', %s, %s, %s, now() - make_interval(secs => %s), now() - make_interval(secs => %s), "
            "CASE WHEN %s = 'running' THEN now() + interval '1 hour' END) RETURNING job_id",
            [f"embed:{ids[0]}:{next(_N)}", state, Jsonb({"document_ids": [str(i) for i in ids]}), created_h * 3600,
             None if ended is None else ended * 60, state],
        )
    )  # fmt: skip


def queued(conn: Conn) -> list[list[str]]:
    """The payloads of the queued ``embed`` jobs, in job order."""
    rows = conn.execute("SELECT payload FROM jobs WHERE kind = 'embed' AND state = 'queued' ORDER BY job_id")
    return [r[0]["document_ids"] for r in rows.fetchall()]


def status(conn: Conn, doc: UUID) -> str:
    return str(one(conn, "SELECT status::text FROM documents WHERE document_id = %s", [doc]))


def lexical(conn: Conn, title: str) -> UUID:
    """A document published lexical-only (``live``, no vector), in no ``embed`` job."""
    (doc,) = pending(conn, [title])
    publish(conn, [doc])
    conn.execute("UPDATE ingest_clock SET seq = greatest(seq, (SELECT max(ingest_seq) FROM documents))")
    return doc


def drain(db: Database, st: EmbedStage) -> int:
    """Run every queued ``embed`` job on ``st``; returns how many ran."""
    ran = 0
    while True:
        with db.connect() as conn:
            keys = [r[0] for r in conn.execute("SELECT natural_key FROM jobs WHERE kind = 'embed' "
                                               "AND state = 'queued'").fetchall()]  # fmt: skip
        if not keys:
            return ran

        async def body(key: str = str(keys[0])) -> None:
            async with job(as_worker(db.dsn), "embed", key) as ctx:  # the key exists: it only claims the next job
                await make_embed_handler(st.client_factory, stage=st)(ctx)

        run(body())
        ran += 1


def cost_of(titles: list[str]) -> tuple[int, int]:
    """(estimated tokens, micro-USD without free tokens) of one request over ``titles``' documents, as the stage
    estimates and prices it."""
    tok = voyage_tokenizer()
    tokens = sum(estimated_tokens(embedding_input(DocumentText(t, None, BODY, False), tok).text) for t in titles)
    return tokens, load_prices().model(MODEL).input_cost(tokens)


def budgets(db: Database, **left: int) -> None:
    """The stage clock's three rows with ``left`` micro-USD of room on the named ones. The month caps stay as
    configured (a reader puts another back), so a month's room is set by what it has committed."""
    day, month = NOW.date(), NOW.date().replace(day=1)
    caps = {"voyage_day": 500_000, "voyage_month": 11_000_000, "variable_month": 31_000_000}
    with db.connect() as conn:
        for name, cap in caps.items():
            conn.execute(
                "INSERT INTO spend_budgets (budget, period_start, cap_micro_usd, committed_micro_usd) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (budget, period_start) DO UPDATE "
                "SET cap_micro_usd = excluded.cap_micro_usd, committed_micro_usd = excluded.committed_micro_usd",
                [name, day if name == "voyage_day" else month, cap, cap - left.get(name, cap)],
            )


def committed(db: Database) -> list[tuple[Any, ...]]:
    with db.connect() as conn:
        return conn.execute("SELECT budget, cap_micro_usd, committed_micro_usd, reserved_micro_usd "
                            "FROM spend_budgets ORDER BY budget").fetchall()  # fmt: skip


def count(name: str) -> int:
    return METRICS.snapshot()[name]


# ---- AC-1, AC-2: dead and purged -----------------------------------------------------------------------------------


def test_a_dead_jobs_lexical_only_document_is_embedded_once_the_budget_allows(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    """D-M1.5-1's how-to-verify. The budget refuses the stage (one ``ALERT``) and the job dies; the sweeps publish the
    document lexical-only and enqueue nothing while the budget refuses; then it admits and the late vector lands."""
    caplog.set_level(logging.WARNING)
    fake = FakeVoyage()
    st = stage(fake)
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
    run(record_opt_out(db.dsn))
    budgets(db, voyage_day=0)
    with pytest.raises(VoyageBudgetRefusedError):
        run_job(db, st, [doc])
    with db.connect() as conn:  # its last claim, 7 hours on
        conn.execute("UPDATE jobs SET state = 'dead', finished_at = now(), lease_expires_at = NULL, "
                     "created_at = now() - interval '7 hours' WHERE kind = 'embed'")  # fmt: skip
    for _ in range(3):
        sweep(db, st)
    with db.connect() as conn:
        assert status(conn, doc) == "live" and queued(conn) == [] and fake.calls == []
        assert one(conn, "SELECT space_id IS NULL AND listable FROM search_docs WHERE document_id = %s", [doc])
        seq = one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [doc])
    assert caplog.text.count("ALERT") == 1  # the stage's own refusal, not repeated by the sweeps

    budgets(db)
    before = count(BACKLOG_METRIC)
    sweep(db, st)
    assert count(BACKLOG_METRIC) == before + 1
    assert caplog.text.count("embed_stall: 1 document(s) without a vector got a new embed job") == 1
    with db.connect() as conn:
        assert queued(conn) == [[str(doc)]]
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed' AND state = 'dead'") == 1  # kept as history
    assert drain(db, st) == 1
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1
        assert one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [doc]) > seq
        assert one(conn, "SELECT space_id FROM search_docs WHERE document_id = %s", [doc]) == 1
    sweep(db, st)
    with db.connect() as conn:
        assert queued(conn) == []


def test_a_pending_document_ages_from_its_first_job_and_is_embedded(db: Database) -> None:
    """Deliverable 1a, converted by M3.4d to ADR-060 (which replaces ADR-048 decision 9; §3.5.1 as amended by Q-107):
    the new job continues the dead job's run, so the document ages from the dead job, the run's first, and the 9-hour
    dead job publishes it lexical-only at the second sweep while its 5-hour new job stays queued and embeds it."""
    st = stage(FakeVoyage())
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        dead = finished(conn, [doc], "dead", created_h=5)
    run(record_opt_out(db.dsn))
    sweep(db, st)
    with db.connect() as conn:
        assert queued(conn) == [[str(doc)]] and status(conn, doc) == "pending"
        conn.execute("UPDATE jobs SET created_at = now() - interval '9 hours' WHERE job_id = %s", [dead])
        conn.execute("UPDATE jobs SET created_at = now() - interval '5 hours' WHERE state = 'queued'")
    sweep(db, st)
    with db.connect() as conn:
        assert status(conn, doc) == "live" and vectors(conn, [doc]) == 0  # 9 hours old by its first job
        assert queued(conn) == [[str(doc)]]  # the new job is kept, and no other is enqueued
    drain(db, st)
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1


def purge_finished_jobs(db: Database) -> None:
    """The real ``retention`` job, eight days after every ``embed`` job finished."""
    with db.connect() as conn:
        conn.execute("UPDATE jobs SET finished_at = now() - interval '8 days' "
                     "WHERE kind = 'embed' AND finished_at IS NOT NULL")  # fmt: skip

    async def body() -> None:
        async with job(as_worker(db.dsn), "retention", f"retention:{next(_N)}") as ctx:
            await retention(ctx)

    run(body())
    with db.connect() as conn:
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed' AND finished_at IS NOT NULL") == 0


def test_a_lexical_only_document_whose_dead_job_was_purged_is_embedded(db: Database) -> None:
    st = stage(FakeVoyage())
    with db.connect() as conn:
        doc = lexical(conn, "Harbor ferry schedule")
        finished(conn, [doc], "dead")
    purge_finished_jobs(db)
    run(record_opt_out(db.dsn))
    sweep(db, st)
    with db.connect() as conn:
        assert queued(conn) == [[str(doc)]]
    drain(db, st)
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1


# ---- AC-3: left alone, idempotence and interleavings ----------------------------------------------------------------


def _live_holder(conn: Conn, doc: UUID) -> None:
    finished(conn, [doc], "running", created_h=3)  # older than the dead one: any live holder counts, not the newest
    finished(conn, [doc], "dead", created_h=2)


def _set(column: str) -> Callable[[Conn, UUID], None]:
    def change(conn: Conn, doc: UUID) -> None:
        finished(conn, [doc], "dead")
        conn.execute(f"UPDATE documents SET {column} WHERE document_id = %s", [doc])  # noqa: S608 -- a test constant

    return change


def _pending_one(conn: Conn, title: str) -> UUID:
    return pending(conn, [title])[0]


def _embedded(conn: Conn, doc: UUID) -> None:
    conn.execute(
        "UPDATE search_docs SET space_id = 1, code = repeat('0', 1024)::bit(1024) WHERE document_id = %s", [doc]
    )
    finished(conn, [doc], "dead")


@pytest.mark.parametrize(
    ("store", "state"),
    [
        pytest.param(lexical, _live_holder, id="held-by-a-live-job"),
        pytest.param(lexical, _set("embed_failed_at = now()"), id="embed_failed_at-set"),
        pytest.param(lexical, _set("rights_signals = NULL"), id="null-rights_signals"),
        pytest.param(_pending_one, _set("rights_signals = NULL"), id="pending-with-null-rights_signals"),
        pytest.param(lexical, _embedded, id="already-embedded"),
    ],
)
def test_a_document_that_does_not_need_a_new_job_is_left_alone(
    db: Database, store: Callable[[Conn, str], UUID], state: Callable[[Conn, UUID], None]
) -> None:
    """Beside a control whose job is dead, which the same sweep enqueues alone. Behind a ``cancelled`` job it is not
    counted as waiting either: it waits for nothing."""
    with db.connect() as conn:
        doc, control = store(conn, "Left alone"), lexical(conn, "Control")
        state(conn, doc)
        finished(conn, [control], "dead")
    run(record_opt_out(db.dsn))
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == [[str(control)]]
        conn.execute("UPDATE jobs SET state = 'cancelled' WHERE state = 'dead'")
    before = count(CANCELLED_METRIC)
    sweep(db)
    assert count(CANCELLED_METRIC) == before


def test_while_the_opt_out_is_unset_only_orphans_are_enqueued(db: Database) -> None:
    with db.connect() as conn:
        orphan, dead = pending(conn, ["No job", "Dead job"])
        purged = lexical(conn, "Purged job")
        finished(conn, [dead], "dead")
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == [[str(orphan)]]
    run(record_opt_out(db.dsn))
    sweep(db)
    with db.connect() as conn:
        assert {frozenset(p) for p in queued(conn)} == {frozenset({str(orphan)}), frozenset({str(dead), str(purged)})}


def test_a_second_sweep_enqueues_nothing_also_once_the_new_job_is_claimed(db: Database) -> None:
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        finished(conn, [doc], "dead")
    run(record_opt_out(db.dsn))
    sweep(db)
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == [[str(doc)]]

    async def claim() -> None:
        async with await connect(as_worker(db.dsn)) as conn:
            assert await queue.claim(conn, "test", {"embed": timedelta(minutes=5)}) is not None

    run(claim())
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == []
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed' AND state = 'running'") == 1


def test_an_ingest_batch_that_commits_its_own_job_during_the_sweep_leaves_one_live_job(db: Database) -> None:
    """The batch holds the ingest clock when the sweep reaches its enqueuing step (the tokenizer hook runs between the
    sweep's first read and that step) and commits once the sweep waits for it. Its job is headed by another document,
    so no key collision could save the sweep: only the clock and the second read do."""
    with db.connect() as conn:
        doc, other = pending(conn, ["Harbor ferry schedule", "School board budget"])
        finished(conn, [doc], "dead")
        finished(conn, [other], "queued")
    run(record_opt_out(db.dsn))
    waited: list[bool] = []
    writers: list[threading.Thread] = []

    def commit_when_waited_for(writer: Conn) -> None:
        waiting = ("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                   "AND wait_event_type = 'Lock' AND query LIKE 'UPDATE ingest_clock%'")  # fmt: skip
        with db.connect() as watch:
            deadline = time.monotonic() + 10
            while not (seen := one(watch, waiting) > 0) and time.monotonic() < deadline:
                time.sleep(0.02)
        waited.append(seen)
        writer.commit()
        writer.close()

    def tokenizer() -> Any:
        writer = psycopg.connect(db.dsn)
        writer.execute("UPDATE ingest_clock SET seq = seq + 1")
        finished(writer, [other, doc], "queued", created_h=0)
        writers.append(threading.Thread(target=commit_when_waited_for, args=(writer,)))
        writers[-1].start()
        return voyage_tokenizer()

    st = stage(FakeVoyage())
    st.tokenizer = tokenizer
    sweep(db, st)
    for thread in writers:
        thread.join(timeout=15)
    assert waited == [True]
    with db.connect() as conn:
        assert queued(conn) == [[str(other)], [str(other), str(doc)]]


def test_a_job_claimed_for_the_document_during_the_sweep_stays_its_only_live_job(db: Database) -> None:
    """Between the sweep's first read and its enqueuing step, a batch commits a job for the document and a worker
    claims it: the second read sees the running job."""
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        finished(conn, [doc], "dead")
    run(record_opt_out(db.dsn))
    claimed: list[int] = []

    def tokenizer() -> Any:
        with db.connect() as conn:
            claimed.append(finished(conn, [doc], "running", created_h=0))
        return voyage_tokenizer()

    st = stage(FakeVoyage())
    st.tokenizer = tokenizer
    sweep(db, st)
    with db.connect() as conn:
        live = conn.execute("SELECT job_id FROM jobs WHERE kind = 'embed' AND state IN ('queued', 'running')")
        assert [r[0] for r in live.fetchall()] == claimed and len(claimed) == 1


def test_a_batch_whose_documents_all_changed_does_not_end_the_sweep(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backlog is read once a sweep. Its first document stops needing a vector before its batch is read; the next
    batch still gets its job."""
    with db.connect() as conn:
        first, second = pending(conn, ["Harbor ferry schedule", "School board budget"])
        finished(conn, [first, second], "dead")
    run(record_opt_out(db.dsn))

    async def prepare_after_a_change(*args: Any, **kwargs: Any) -> Any:
        with db.connect() as conn:
            conn.execute("UPDATE documents SET embed_failed_at = now() WHERE document_id = %s", [first])
        return await prepare(*args, **kwargs)

    monkeypatch.setattr(embed, "prepare", prepare_after_a_change)
    monkeypatch.setattr(embed, "MAX_REQUEST_DOCUMENTS", 1)
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == [[str(second)]]


# ---- AC-4: the backfill ----------------------------------------------------------------------------------------------


def _backfill_is_open(db: Database) -> bool:
    async def body() -> bool:
        async with await connect(as_worker(db.dsn)) as conn:
            return await backfill_open(conn)

    return bool(run(body()))


def test_a_backfill_held_open_by_a_dead_job_closes_and_its_day_exemption_ends(db: Database) -> None:
    st = stage(FakeVoyage())
    with db.connect() as conn:
        doc = lexical(conn, "Harbor ferry schedule")
        finished(conn, [doc], "dead")
        path = "crawl-data/CC-NEWS/backfill.warc.gz"
        file_id = one(conn, "INSERT INTO ingest_files (path, adapter_id, state) VALUES (%s, 1, 'done') "
                      "RETURNING file_id", [path])  # fmt: skip
        conn.execute("UPDATE documents SET origin_file_id = %s WHERE document_id = %s", [file_id, doc])
        conn.execute("INSERT INTO jobs (kind, natural_key, priority, state, finished_at) "
                     "VALUES ('ingest_file', %s, %s, 'succeeded', now())", [path, BACKFILL_PRIORITY])  # fmt: skip
    run(record_opt_out(db.dsn))
    budgets(db, voyage_day=0)  # the day is spent: only the open backfill's exemption admits
    assert _backfill_is_open(db)
    sweep(db, st)
    drain(db, st)
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1
    assert not _backfill_is_open(db)
    with db.connect() as conn:
        finished(conn, [lexical(conn, "Storm warning issued")], "dead")
    sweep(db, st)
    with db.connect() as conn:
        assert queued(conn) == []


# ---- AC-5, AC-5a: the precheck -------------------------------------------------------------------------------------


@pytest.mark.parametrize("row", ["voyage_month", "variable_month", "voyage_day"])
def test_the_sweep_enqueues_exactly_when_the_stage_would_admit(db: Database, row: str) -> None:
    """Each row one micro-dollar short of the batch, then exactly enough, then short again: the sweep and the stage's
    own check, run over the same document, agree each time, and the sweep commits nothing."""
    title = "Harbor ferry schedule " * 60
    _, cost = cost_of([title])
    assert cost > 1
    run(record_opt_out(db.dsn))
    for left, admitted in ((cost - 1, False), (cost, True), (cost - 1, False)):
        fake = FakeVoyage()
        st = stage(fake)
        with db.connect() as conn:
            doc = lexical(conn, title)
            finished(conn, [doc], "dead")
        budgets(db, **{row: left})
        before = committed(db)
        sweep(db, st)
        assert committed(db) == before
        with db.connect() as conn:
            assert queued(conn) == ([[str(doc)]] if admitted else [])
            conn.execute("DELETE FROM jobs WHERE kind = 'embed'")
        if admitted:
            run_job(db, st, [doc])
        else:
            with pytest.raises(VoyageBudgetRefusedError):
                run_job(db, st, [doc])
        assert len(fake.calls) == int(admitted)
        with db.connect() as conn:
            conn.execute("DELETE FROM jobs WHERE kind = 'embed'")
            conn.execute("UPDATE documents SET embed_failed_at = now() WHERE document_id = %s", [doc])  # out of the way


def test_a_closed_line_admits_nothing_even_when_free_tokens_cover_the_batch(db: Database) -> None:
    st = stage(FakeVoyage())
    with db.connect() as conn:
        finished(conn, [lexical(conn, "Harbor ferry schedule")], "dead")
        conn.execute("INSERT INTO instance_state (key, value) VALUES ('voyage_free_tokens_remaining', '1000000')")
    run(record_opt_out(db.dsn))
    budgets(db, voyage_month=0)  # no money, and none needed
    st.ledger._pending.append(VoyageCall(UUID(int=1), Stage.QUERY_EMBEDDING, MODEL, 1, NOW))
    sweep(db, st)
    with db.connect() as conn:
        assert queued(conn) == []
    st.ledger._pending.clear()
    sweep(db, st)
    with db.connect() as conn:
        assert len(queued(conn)) == 1


@pytest.mark.parametrize("means", ["budget", "free tokens"])
def test_with_room_for_one_batch_of_two_one_sweep_enqueues_one(db: Database, means: str) -> None:
    """130 documents are two batches. The first is the 128 earliest by ``first_seen_at``; what it will cost, in money or
    in free tokens, is no longer there for the second in the same sweep."""
    titles = [f"Story {i:03d}" for i in range(130)]
    with db.connect() as conn:
        ids = pending(conn, titles)
        for i, doc in enumerate(ids):  # the last inserted is the first seen
            conn.execute("UPDATE documents SET first_seen_at = first_seen_at - make_interval(secs => %s) "
                         "WHERE document_id = %s", [i, doc])  # fmt: skip
        finished(conn, ids[:100], "dead")
        finished(conn, ids[100:], "dead")
    run(record_opt_out(db.dsn))
    tokens, cost = cost_of(titles[2:])
    if means == "budget":
        budgets(db, voyage_month=cost)
    else:
        budgets(db, voyage_month=0)
        with db.connect() as conn:
            conn.execute("INSERT INTO instance_state (key, value) VALUES ('voyage_free_tokens_remaining', %s)",
                         [Jsonb(tokens)])  # fmt: skip
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == [[str(i) for i in reversed(ids[2:])]]
        assert one(conn, "SELECT priority FROM jobs WHERE state = 'queued'") == 100


def test_the_sweep_stops_at_the_first_refusal(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first batch costs more than the room and the second would fit: the queue pauses, it does not skip ahead."""
    long, short = "Harbor ferry schedule " * 60, "Storm warning"
    with db.connect() as conn:
        ids = pending(conn, [long, short])
        finished(conn, ids, "dead")
    run(record_opt_out(db.dsn))
    room = cost_of([long])[1] - 1
    assert cost_of([short])[1] <= room
    budgets(db, voyage_month=room)
    monkeypatch.setattr(embed, "MAX_REQUEST_DOCUMENTS", 1)
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == []


def test_a_batch_is_one_request_of_the_stage(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """The admitted estimate covers the whole job: documents past the request's token limit go to the next batch."""
    titles = ["Harbor ferry schedule", "School board budget", "Storm warning issued"]
    with db.connect() as conn:
        ids = pending(conn, titles)
        finished(conn, ids, "dead")
    run(record_opt_out(db.dsn))
    monkeypatch.setattr(embed, "MAX_REQUEST_TOKENS", cost_of(titles[:2])[0])
    sweep(db)
    with db.connect() as conn:
        assert queued(conn) == [[str(ids[0]), str(ids[1])], [str(ids[2])]]


def test_the_precheck_never_counts_a_refusal(db: Database) -> None:
    """AC-5a: ``voyage_budget_refused`` rises by the stage's own refusals only."""
    st = stage(FakeVoyage())
    with db.connect() as conn:
        doc = lexical(conn, "Harbor ferry schedule")
        finished(conn, [doc], "dead")
    run(record_opt_out(db.dsn))
    budgets(db, voyage_day=0)
    before = count(REFUSED_METRIC)
    for _ in range(3):
        sweep(db, st)
    assert count(REFUSED_METRIC) == before
    with pytest.raises(VoyageBudgetRefusedError):
        run_job(db, st, [doc])
    assert count(REFUSED_METRIC) == before + 1


def test_the_production_sweep_shares_the_embed_stage_and_builds_no_client(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deliverable 2a: the registered handler enqueues without reaching for the real client, which tests refuse."""
    with db.connect() as conn:
        doc = lexical(conn, "Harbor ferry schedule")
        finished(conn, [doc], "dead")
    run(record_opt_out(db.dsn))
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn)
    monkeypatch.setenv("ES_MODE", "test")

    async def body() -> None:
        kind = REGISTRY.get("embed_stall")
        assert kind is not None
        async with job(as_worker(db.dsn), "embed_stall", "embed_stall:production") as ctx:
            await kind.handler(ctx)

    run(body())
    with db.connect() as conn:
        assert queued(conn) == [[str(doc)]]


# ---- AC-7 to AC-10: one rule per terminal state --------------------------------------------------------------------


def test_succeeded_a_job_that_skipped_a_removed_document_is_replaced_after_the_lift(db: Database) -> None:
    fake = FakeVoyage()
    st = stage(fake)
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
    run(record_opt_out(db.dsn))
    place(db, [doc])

    async def remove() -> UUID:
        demand = Suppression(Scope.document(doc), SuppressionEffect.REMOVE, SuppressionBasis.DMCA_NOTICE, "test")
        async with await connect(as_api(db.dsn)) as conn:
            return (await apply_suppression(conn, demand)).suppression_id

    async def lift(suppression_id: UUID) -> None:
        async with await connect(as_api(db.dsn)) as conn:
            await lift_suppressions(conn, [suppression_id], actor="test", reason="counter-notice")

    suppression_id = run(remove())
    assert drain(db, st) == 1 and fake.calls == []
    sweep(db, st)  # removed: it needs no vector
    with db.connect() as conn:
        assert queued(conn) == [] and status(conn, doc) == "removed"
    run(lift(suppression_id))
    with db.connect() as conn:
        assert status(conn, doc) == "pending"
        assert one(conn, "SELECT state::text FROM jobs WHERE kind = 'embed'") == "succeeded"
    sweep(db, st)
    with db.connect() as conn:
        assert queued(conn) == [[str(doc)]]
    drain(db, st)
    sweep(db, st)
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1 and queued(conn) == []


def work(db: Database, st: EmbedStage) -> None:
    """The real ``Worker`` on ``st`` until no ``embed`` job is live."""
    registry = Registry()
    registry.add(JobKind("embed", "embed", make_embed_handler(st.client_factory, stage=st)))

    async def idle() -> bool:
        async with await connect(db.dsn) as conn:
            cur = await conn.execute("SELECT 1 FROM jobs WHERE kind = 'embed' AND state IN ('queued', 'running')")
            return await cur.fetchone() is None

    async def body() -> None:
        worker = Worker(as_worker(db.dsn), registry, FAST)
        task = asyncio.create_task(worker.run())
        try:
            await wait_for(idle, what="the embed jobs to finish")
        finally:
            worker.stop()
            await asyncio.wait_for(task, 10)

    run(body())


def test_failed_is_replaced_once_an_hour_has_passed_since_it_failed(db: Database) -> None:
    fake = FakeVoyage()
    st = stage(fake)
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        finished(conn, [doc], "dead", created_h=3, finished_min=120)  # older: it does not release the document
    run(record_opt_out(db.dsn))
    place(db, [doc])

    def failed_ago(minutes: float) -> None:
        with db.connect() as conn:
            conn.execute("UPDATE jobs SET finished_at = now() - make_interval(secs => %s) WHERE job_id = "
                         "(SELECT max(job_id) FROM jobs WHERE kind = 'embed')", [minutes * 60])  # fmt: skip

    def swept() -> int:
        sweep(db, st)
        with db.connect() as conn:
            return len(queued(conn))

    for attempt in (1, 2):  # the key is refused twice: each failure has its own hour
        fake.fail_next("refused")
        work(db, st)
        assert len(fake.calls_to("embed")) == attempt
        with db.connect() as conn:
            assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed' AND state = 'failed'") == attempt
        waiting = count(CANCELLED_METRIC)
        assert swept() == 0
        failed_ago(59)
        assert swept() == 0 and count(CANCELLED_METRIC) == waiting  # only waiting: not counted
        failed_ago(60)
        assert swept() == 1
    work(db, st)
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1 and status(conn, doc) == "live"
        assert one(conn, "SELECT count(*) FROM spend_calls") == 1  # a refused call records no spend


def test_cancelled_is_never_replaced_until_its_purge(db: Database, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    st = stage(FakeVoyage())
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        finished(conn, [doc], "dead", created_h=3, finished_min=120)
    run(record_opt_out(db.dsn))
    job_id = place(db, [doc]).job_id
    assert job_id is not None

    async def cancel() -> None:
        async with await connect(db.dsn) as conn:
            await job_cancel(conn, job_id, reason="test")

    run(cancel())
    before = count(CANCELLED_METRIC)
    for n, hours in enumerate((0, 1.5, 7), 1):  # at once, after one hour, after six
        with db.connect() as conn:
            conn.execute("UPDATE jobs SET created_at = now() - make_interval(secs => %(ago)s), finished_at = now() - "
                         "make_interval(secs => %(ago)s) WHERE job_id = %(job)s",
                         {"ago": hours * 3600, "job": job_id})  # fmt: skip
            conn.execute("UPDATE jobs SET created_at = now() - interval '9 hours' WHERE state = 'dead'")
        sweep(db, st)
        with db.connect() as conn:
            assert queued(conn) == []
            assert status(conn, doc) == ("live" if hours > 6 else "pending")  # then lexical-only, as today
        assert count(CANCELLED_METRIC) == before + n  # counted again at each sweep
    assert caplog.text.count("1 document(s) without a vector wait behind a cancelled embed job") == 3
    budgets(db, voyage_day=0)
    sweep(db, st)
    assert count(CANCELLED_METRIC) == before + 4  # whether or not the precheck admits
    budgets(db)
    purge_finished_jobs(db)
    sweep(db, st)
    with db.connect() as conn:
        assert queued(conn) == [[str(doc)]]
    assert count(CANCELLED_METRIC) == before + 4


def test_one_sweep_over_every_state_enqueues_exactly_what_the_rule_admits(db: Database) -> None:
    """Each document's jobs, oldest first, and whether the sweep replaces the newest; two jobs created at one instant
    are ordered by ``job_id``."""
    cases: list[tuple[list[tuple[str, float, float]], bool]] = [  # (state, created hours ago, finished minutes ago)
        ([], True),  # purged
        ([("dead", 2, 0)], True),  # died a moment ago: no hour's wait
        ([("succeeded", 2, 0)], True),
        ([("failed", 2, 59)], False),
        ([("failed", 2, 60)], True),
        ([("cancelled", 5, 240)], False),
        ([("queued", 2, 0)], False),
        ([("running", 2, 0)], False),
        ([("dead", 4, 180), ("failed", 2, 5)], False),
        ([("failed", 4, 5), ("dead", 2, 5)], True),
        ([("dead", 4, 180), ("cancelled", 2, 90)], False),
        ([("cancelled", 4, 180), ("dead", 2, 5)], True),
        ([("queued", 4, 0), ("dead", 2, 5)], False),
    ]
    with db.connect() as conn:
        docs = [lexical(conn, f"Case {i}") for i in range(len(cases) + 2)]
        for doc, (jobs, _) in zip(docs, cases, strict=False):
            for state, created_h, finished_min in jobs:
                finished(conn, [doc], state, created_h=created_h, finished_min=finished_min)
        with conn.transaction():  # one now() for both
            for doc, states in ((docs[-2], ("cancelled", "dead")), (docs[-1], ("dead", "cancelled"))):
                for state in states:
                    finished(conn, [doc], state)
        live = len(queued(conn))
    run(record_opt_out(db.dsn))
    budgets(db, voyage_month=0)
    sweep(db)
    with db.connect() as conn:
        assert len(queued(conn)) == live  # none of them while the budget refuses
    budgets(db)
    sweep(db)
    wanted = {str(d) for d, (_, replaced) in zip(docs, cases, strict=False) if replaced} | {str(docs[-2])}
    with db.connect() as conn:
        assert len(queued(conn)) == live + 1 and set(queued(conn)[-1]) == wanted


# ---- M3.4d: the age runs from the first job of the document's run (ADR-060; §3.5.1 as amended by Q-107) -----------


def ages(conn: Conn, job_id: int, *, created_min: float, finished_min: float | None = None) -> None:
    """Move one job's ``created_at`` (and ``finished_at``) back on the database clock."""
    conn.execute(
        "UPDATE jobs SET created_at = now() - make_interval(secs => %s), "
        "finished_at = coalesce(now() - make_interval(secs => %s), finished_at) WHERE job_id = %s",
        [created_min * 60, None if finished_min is None else finished_min * 60, job_id],
    )


def newest_job(conn: Conn) -> tuple[int, str]:
    row = one(conn, "SELECT job_id, state::text FROM jobs WHERE kind = 'embed' ORDER BY job_id DESC LIMIT 1")
    return int(row[0]), str(row[1])


def test_replacements_spanning_6_hours_publish_the_document_6_hours_after_its_first_job(db: Database) -> None:
    """AC-1 (D-M3.4a-1's first test). The first job dies and the real sweep replaces it; the new one fails through the
    real ``Worker`` on FakeVoyage's ``refused`` key and is replaced after its hour. Each job ended or was replaced
    within 6 hours of its own ``created_at`` and the newest is minutes old: by the newest job (ADR-048 decision 9) the
    document would never be published; by the run's first it is published past 6 hours, and the vector lands later."""
    fake = FakeVoyage()
    st = stage(fake)
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        first = finished(conn, [doc], "dead", created_h=0.5, finished_min=1)  # dead after its retries (inserted)
    run(record_opt_out(db.dsn))
    sweep(db, st)  # the dead job is replaced at the next sweep
    with db.connect() as conn:
        second, state = newest_job(conn)
        assert state == "queued" and second != first and status(conn, doc) == "pending"
    fake.fail_next("refused")
    work(db, st)  # the key is refused: the job fails at once
    with db.connect() as conn:
        assert newest_job(conn) == (second, "failed")
        ages(conn, first, created_min=5 * 60, finished_min=4 * 60)
        ages(conn, second, created_min=3 * 60, finished_min=61)  # past its hour
    sweep(db, st)
    with db.connect() as conn:
        third, state = newest_job(conn)
        assert state == "queued" and third not in (first, second) and status(conn, doc) == "pending"
        ages(conn, first, created_min=5 * 60 + 59)
        assert one(conn, "SELECT now() - created_at < interval '6 hours' FROM jobs WHERE job_id = %s", [third])
    sweep(db, st)
    with db.connect() as conn:
        assert status(conn, doc) == "pending"  # 5 h 59 min after the first job
        ages(conn, first, created_min=6 * 60 + 1)
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed' "
                         "AND (coalesce(finished_at, now()) - created_at) >= interval '6 hours'") == 0  # fmt: skip
        # Each job was replaced (the next one created) within 6 hours of its own creation.
        assert one(conn, "SELECT bool_and(next - created_at < interval '6 hours') FROM (SELECT created_at, "
                         "lead(created_at) OVER (ORDER BY created_at, job_id) AS next FROM jobs "
                         "WHERE kind = 'embed') j WHERE next IS NOT NULL")  # fmt: skip
    sweep(db, st)
    with db.connect() as conn:
        assert status(conn, doc) == "live" and vectors(conn, [doc]) == 0
        assert one(conn, "SELECT listable AND space_id IS NULL FROM search_docs WHERE document_id = %s", [doc])
        seq = one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [doc])
        assert seq is not None and queued(conn) == [[str(doc)]]  # the third job still holds it: nothing new
    work(db, st)  # the client answers
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1 and newest_job(conn) == (third, "succeeded")
        assert one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [doc]) > seq
        assert one(conn, "SELECT space_id FROM search_docs WHERE document_id = %s", [doc]) == 1


def test_a_document_whose_dead_job_is_past_6_hours_is_published_and_gets_its_new_job_in_one_sweep(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    """AC-2 (D-M3.4a-1's second test): the first clause publishes it lexical-only and the backlog clause, in the same
    sweep, gives it exactly one new job; the job's vector then lands."""
    caplog.set_level(logging.WARNING)
    st = stage(FakeVoyage())
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        finished(conn, [doc], "dead", created_h=7, finished_min=5 * 60)
    run(record_opt_out(db.dsn))
    before = count(BACKLOG_METRIC)
    sweep(db, st)
    assert count(BACKLOG_METRIC) == before + 1
    assert caplog.text.count("embed_stall: 1 document(s) without a vector got a new embed job") == 1
    with db.connect() as conn:
        assert status(conn, doc) == "live"
        assert one(conn, "SELECT listable AND space_id IS NULL FROM search_docs WHERE document_id = %s", [doc])
        seq = one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [doc])
        assert queued(conn) == [[str(doc)]]
        assert one(conn, "SELECT count(*) FROM jobs WHERE kind = 'embed'") == 2
    assert drain(db, st) == 1
    with db.connect() as conn:
        assert vectors(conn, [doc]) == 1
        assert one(conn, "SELECT ingest_seq FROM documents WHERE document_id = %s", [doc]) > seq


@pytest.mark.parametrize(
    ("jobs", "published"),
    [  # the document's jobs, oldest first: (state, created hours ago); whether one sweep publishes it
        pytest.param([("dead", 9), ("cancelled", 5)], False, id="newest-cancelled-5h-after-a-9h-dead"),
        pytest.param([("dead", 9), ("cancelled", 7)], True, id="newest-cancelled-7h-after-a-9h-dead"),
        pytest.param([("dead", 9), ("cancelled", 7), ("dead", 2)], True, id="older-cancelled-7h-then-a-newer-job"),
        pytest.param([("dead", 9), ("cancelled", 5), ("dead", 2)], False, id="older-cancelled-5h-then-a-newer-job"),
        pytest.param([("dead", 7), ("queued", 1)], True, id="newest-queued"),
        pytest.param([("failed", 7), ("running", 1)], True, id="newest-running"),
        pytest.param([("succeeded", 7), ("dead", 1)], True, id="succeeded-in-the-run"),
        pytest.param([("queued", 7), ("dead", 2)], True, id="older-queued-in-the-run"),
        pytest.param([("dead", 5)], False, id="only-job-under-6h"),
        pytest.param([("queued", 5)], False, id="only-job-queued-under-6h"),
    ],
)
def test_the_run_of_a_documents_jobs_starts_at_its_newest_cancel_else_its_oldest_job(
    db: Database, jobs: list[tuple[str, float]], published: bool
) -> None:
    """AC-3: inserted job rows (no product path makes these quickly); the opt-out is unset, so the sweep enqueues
    nothing and only its first clause acts."""
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        for state, created_h in jobs:
            finished(conn, [doc], state, created_h=created_h, finished_min=30)
    sweep(db)
    with db.connect() as conn:
        assert status(conn, doc) == ("live" if published else "pending")


def test_embed_failed_at_still_publishes_at_once(db: Database) -> None:
    """AC-3: a document the stage marked ``embed_failed_at`` is published at the next sweep, whatever its jobs' age;
    a sibling under the same 1-hour job stays ``pending``."""
    with db.connect() as conn:
        failed, waiting = pending(conn, ["Harbor ferry schedule", "Storm warning issued"])
        finished(conn, [failed, waiting], "succeeded", created_h=1)
        conn.execute("UPDATE documents SET embed_failed_at = now() WHERE document_id = %s", [failed])
    sweep(db)
    with db.connect() as conn:
        assert status(conn, failed) == "live" and status(conn, waiting) == "pending"


def test_a_purged_first_job_leaves_the_run_to_its_oldest_surviving_job(db: Database) -> None:
    """AC-3: the real ``retention`` deletes the 9-hour first job (only its ``finished_at`` is moved back past the
    window); the run then starts at the 5-hour ``dead`` job and the document stays ``pending``."""
    with db.connect() as conn:
        (doc,) = pending(conn, ["Harbor ferry schedule"])
        first = finished(conn, [doc], "dead", created_h=9, finished_min=8 * 24 * 60)
        kept = finished(conn, [doc], "dead", created_h=5, finished_min=4 * 60)

    async def purge() -> None:
        async with job(as_worker(db.dsn), "retention", f"retention:{next(_N)}") as ctx:
            await retention(ctx)

    run(purge())
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT job_id FROM jobs WHERE kind = 'embed'").fetchall()] == [kept]
        assert first != kept
    sweep(db)
    with db.connect() as conn:
        assert status(conn, doc) == "pending"
        ages(conn, kept, created_min=6 * 60 + 1)
    sweep(db)
    with db.connect() as conn:
        assert status(conn, doc) == "live"


def test_a_recaptures_job_continues_the_run(db: Database) -> None:
    """AC-3, through the real ingest write path (``_replaced``, ``write_texts``, ``_enqueue_embeds``; the fixtures of
    ``tests/db/test_merge_and_embed.py``): a ``pending`` document whose job ended ``dead`` is recaptured with a material
    change, so ingest gives it a new job; the document still ages from the dead job, the run's first."""
    story = page("recap-story", "https://gazette.example/news/recap-story")
    rewrite = page("recap-rewrite", story.url).body_text
    base = observation(story, offset=1)
    material = replace(observation(story, offset=4, body_text=rewrite), crawled_at=CRAWLED_AT + timedelta(hours=6))
    fake = FakeVoyage()

    async def ingest() -> None:
        async with await connect(db.dsn) as conn:
            await load_fixture_registry(conn)
        await feed(db.dsn, [base], fake, embed=False)

    run(ingest())
    with db.connect() as conn:
        doc = one(conn, "SELECT document_id FROM documents")
        first, state = newest_job(conn)
        assert state == "queued" and status(conn, doc) == "pending"
        conn.execute("UPDATE jobs SET state = 'dead', finished_at = now(), lease_expires_at = NULL WHERE job_id = %s",
                     [first])  # fmt: skip
        ages(conn, first, created_min=5 * 60, finished_min=4 * 60)
    run(feed(db.dsn, [material], fake, embed=False))
    with db.connect() as conn:
        second, state = newest_job(conn)
        assert state == "queued" and second != first and status(conn, doc) == "pending"
        assert one(conn, "SELECT body FROM document_texts WHERE document_id = %s", [doc]) == rewrite
    sweep(db)
    with db.connect() as conn:
        assert status(conn, doc) == "pending"  # 5 hours after the first job
        ages(conn, first, created_min=6 * 60 + 1)
    sweep(db)
    with db.connect() as conn:
        assert status(conn, doc) == "live" and queued(conn) == [[str(doc)]] and fake.calls == []
