"""The ``purge_documents`` call pattern and the retention jobs on Postgres (M1.7a AC-2's deletion, AC-5, AC-6, AC-9;
REQ-B2-30, REQ-F2-04, REQ-F2-05, REQ-F2-06, REQ-F2-10; and, discharged for M0.2 (Part 11 §11.1), REQ-C1-26's sketches
gone at 7 days; spec Part 03 §3.6.1, §3.6.2, §3.8.1; Part 02 §2.12).

Every job runs as ``es_worker`` on a claimed job, as the worker runs it. Rows are aged by their own dates; the
database clock is never moved (§11.3).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.worker import retention as retention_module
from es.worker import schedules
from es.worker.kinds import MONTH, REGISTRY, JobKind, Registry, Schedule
from es.worker.queue import enqueue
from es.worker.retention import (
    BATCH,
    FILE_HOURS,
    NO_WINDOW_EVENT,
    OVERDUE_EVENT,
    RetentionOverdueError,
    RetentionReport,
    WindowMissingError,
    make_retention_handler,
    outlet_stats,
    purge,
    retention,
    retention_monthly,
    run_step,
)
from es.worker.worker import Worker
from tests.db.jobs import connect
from tests.db.retention_rows import (
    DEPENDENT_TABLES,
    aged,
    db_now,
    dependent_counts,
    existing,
    group_rows,
    new_outlet,
    nine,
    stored_file,
)
from tests.db.search_rows import mirror_mismatches, remove
from tests.db.test_search_pipeline import group
from tests.fakes.queue_kinds import FAST
from tests.support.database import Database
from tests.support.pipeline import as_worker, job
from tests.support.search import scalar

type Conn = psycopg.Connection[Any]


def _retention(db: Database, **kwargs: Any) -> RetentionReport:
    """One run of the ``retention`` handler as ``es_worker``; returns its report (raises what the handler raises)."""
    reports: list[RetentionReport] = []
    handler = make_retention_handler(on_report=reports.append, **kwargs)

    async def body() -> None:
        async with job(as_worker(db.dsn), "retention", f"retention:{datetime.now(UTC).isoformat()}") as ctx:
            await handler(ctx)

    asyncio.run(body())
    return reports[0]


def _window(conn: Conn, days: int) -> None:
    conn.execute("UPDATE policy_config SET value = to_jsonb(%s::int) WHERE key = 'window_days'", [days])


# ---- AC-2, REQ-F2-04, REQ-B2-30: deletion at 90 and at 60, a second run deletes nothing ---------------------------


@pytest.mark.parametrize(
    ("window_days", "kept", "deleted"), [(90, [89], [91, 98]), (60, [59], [61, 89])], ids=["90", "60"]
)
def test_retention_deletes_past_the_window_keeps_inside_and_a_second_run_deletes_nothing(
    db: Database, conn: Conn, window_days: int, kept: list[int], deleted: list[int]
) -> None:
    """REQ-B2-30, REQ-F2-04 (and REQ-C1-13's delete fixtures): every document past ``window_days`` goes, through
    ``purge_documents``, with its dependent rows; nothing inside the window is touched; a second run deletes
    nothing; nothing older than 97 days remains."""
    _window(conn, window_days)
    o = new_outlet(conn, f"retention{window_days}.example")
    docs = {d: aged(conn, o, d) for d in [*kept, *deleted]}
    other = aged(conn, o, 1)
    for doc in docs.values():
        nine(conn, doc, other)
    first = _retention(db)
    assert existing(conn, list(docs.values())) == {docs[d] for d in kept}
    assert first.documents == len(deleted) and first.overdue == 0 and first.batches == 1
    for d in deleted:
        assert dependent_counts(conn, docs[d]) == dict.fromkeys(DEPENDENT_TABLES, 0)
    for d in kept:
        assert all(n >= 1 for n in dependent_counts(conn, docs[d]).values())
    second = _retention(db)
    assert second.documents == 0 and second.batches == 0
    assert second.deleted == dict.fromkeys([name for name, _, _ in retention_module._STEPS], 0)
    assert existing(conn, list(docs.values())) == {docs[d] for d in kept}
    assert conn.execute(
        "SELECT count(*) FROM documents WHERE published_at < now() - interval '97 days'"
    ).fetchone() == (0,)


def test_batches_hold_at_most_the_batch_size_and_a_killed_run_resumes(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§3.6.1: at most 5,000 ids a batch (here 5), each batch its own transaction, so a run killed after its first
    batch keeps that batch and the next run finishes the rest."""
    assert BATCH == 5_000
    o = new_outlet(conn, "batches.example")
    old = [aged(conn, o, 95 + i / 100) for i in range(12)]
    keep = aged(conn, o, 10)
    real = retention_module.purge_expired
    calls = 0

    async def dies_on_the_second_batch(c: Any, *, batch: int = BATCH) -> tuple[int, int]:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("killed")
        return await real(c, batch=batch)

    monkeypatch.setattr(retention_module, "purge_expired", dies_on_the_second_batch)
    with pytest.raises(RuntimeError, match="killed"):
        _retention(db, batch=5)
    assert len(existing(conn, old)) == 7  # the first batch committed, the second rolled back
    monkeypatch.setattr(retention_module, "purge_expired", real)
    report = _retention(db, batch=5)
    assert report.documents == 7 and report.batches == 2
    assert existing(conn, [*old, keep]) == {keep}
    with pytest.raises(ValueError, match="at most 5000"):
        asyncio.run(_purge_too_many(db))


async def _purge_too_many(db: Database) -> None:
    async with await connect(db.dsn) as aconn:
        await purge(aconn, [UUID(int=i) for i in range(BATCH + 1)])


# ---- the alert-and-fail rules -------------------------------------------------------------------------------------


def test_with_the_key_missing_retention_alerts_fails_and_deletes_nothing(
    db: Database, conn: Conn, caplog: pytest.LogCaptureFixture
) -> None:
    """§3.5.3, §3.6.1, REQ-F2-04, REQ-F2-17: ``search_window()`` NULL → the job fails with an alert, deleting nothing,
    not even the rows the later steps would."""
    o = new_outlet(conn, "nokey.example")
    old = aged(conn, o, 120)
    sketch_doc = aged(conn, o, 3)
    conn.execute(
        "INSERT INTO dedup_sketches (created_at, document_id, minhash_bands) VALUES (now() - interval '30 days', %s, "
        "'{1}')",
        [sketch_doc],
    )
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
    with caplog.at_level(logging.ERROR, logger="es.worker"), pytest.raises(WindowMissingError):
        _retention(db)
    assert f"ALERT {NO_WINDOW_EVENT}" in caplog.text
    assert existing(conn, [old, sketch_doc]) == {old, sketch_doc}
    assert conn.execute("SELECT count(*) FROM dedup_sketches").fetchone() == (1,)


def test_a_document_past_97_days_left_after_the_last_batch_alerts_and_fails_the_job(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """§3.6.1's 97-day bound: when the batches leave a document older than 97 days (here a purge that deletes
    nothing), the job runs its other steps, then alerts and fails."""
    o = new_outlet(conn, "overdue.example")
    stuck = aged(conn, o, 98)
    file_id = stored_file(conn, 110, path="crawl-data/CC-NEWS/overdue.warc.gz")

    async def deletes_nothing(c: Any, *, batch: int = BATCH) -> tuple[int, int]:
        del c, batch
        return 0, 0

    monkeypatch.setattr(retention_module, "purge_expired", deletes_nothing)
    with caplog.at_level(logging.ERROR, logger="es.worker"), pytest.raises(RetentionOverdueError):
        _retention(db)
    assert f"ALERT {OVERDUE_EVENT}: 1 documents" in caplog.text
    assert existing(conn, [stuck]) == {stuck}
    assert conn.execute("SELECT count(*) FROM ingest_files WHERE file_id = %s", [file_id]).fetchone() == (0,)


def test_the_worker_records_a_failed_run_as_failed_with_its_code(db: Database, conn: Conn) -> None:
    """The handler's errors are permanent: a run with the key missing ends ``failed`` with the event as its code, and
    the next day's schedule runs it again."""
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
    registry = Registry()
    registry.add(JobKind("retention", "maintenance", retention, lease=timedelta(minutes=15)))

    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as aconn:
            await enqueue(aconn, "retention", "retention:failed-run")
        worker = Worker(as_worker(db.dsn), registry, FAST)
        task = asyncio.create_task(worker.run())
        try:
            async with asyncio.timeout(30):
                while True:
                    async with await connect(db.dsn) as aconn:
                        row = await (await aconn.execute("SELECT state::text, last_error FROM jobs")).fetchone()
                    if row is not None and row[0] != "queued" and row[0] != "running":
                        break
                    await asyncio.sleep(0.05)
        finally:
            worker.stop()
            await task

    asyncio.run(body())
    assert conn.execute("SELECT state::text, last_error FROM jobs").fetchone() == (
        "failed",
        f"es.worker.retention.WindowMissingError:{NO_WINDOW_EVENT}",
    )


# ---- AC-5, REQ-F2-05: groups kept whole ---------------------------------------------------------------------------


def test_purge_re_elects_heirs_deletes_empty_groups_and_leaves_no_row_against_the_deferred_key(
    db: Database, conn: Conn
) -> None:
    """17_F2 F4's three group fixtures and one whose earliest member is outside the window (REQ-F2-05), purged through
    the call pattern (the retention job):

    - A: the canonical expires, two members inside survive → the earliest inside member is the heir;
    - B: every member expires → the group is deleted;
    - C: a non-canonical member expires → the canonical stays, the count drops;
    - D: the canonical expires; the earliest survivor is outside the window but not yet purged in this call (another
      outlet's purge is the next batch), a later one inside → the inside one is the heir;
    - E (§3.6.2's first key): a removed member is never chosen before a live one.
    """
    o = new_outlet(conn, "groups.example")
    a_canon, a_early, a_late = aged(conn, o, 95), aged(conn, o, 30), aged(conn, o, 10)
    ga = group(conn, [a_canon, a_early, a_late], a_canon)
    b1, b2 = aged(conn, o, 92), aged(conn, o, 93)
    gb = group(conn, [b1, b2], b1)
    c_canon, c_old = aged(conn, o, 20), aged(conn, o, 94)
    gc = group(conn, [c_canon, c_old], c_canon)
    d_canon, d_outside, d_inside = aged(conn, o, 96), aged(conn, o, 91), aged(conn, o, 5)
    gd = group(conn, [d_canon, d_outside, d_inside], d_canon)
    e_canon, e_removed, e_live = aged(conn, o, 97), aged(conn, o, 40), aged(conn, o, 50)
    ge = group(conn, [e_canon, e_removed, e_live], e_canon)
    remove(conn, [e_removed])

    async def purge_d_canon_alone() -> None:  # D: one call with the canonical alone, the outside member stays
        async with await connect(as_worker(db.dsn)) as aconn, aconn.transaction():
            assert await purge(aconn, [d_canon]) == 1
            assert await purge(aconn, [d_canon]) == 0  # a second call with the same ids does nothing

    asyncio.run(purge_d_canon_alone())
    heir_d = conn.execute("SELECT canonical_document_id FROM syndication_groups WHERE group_id = %s", [gd]).fetchone()
    assert heir_d == (d_inside,)  # inside the window before outside, though d_outside is earlier

    _retention(db)
    groups = {r[0]: r for r in group_rows(conn)}
    assert gb not in groups  # B: empty, deleted
    assert groups[ga][1:] == (a_early, 2, 2, 1, True)  # A: the earliest inside member
    assert groups[gc][1:] == (c_canon, 1, 1, 1, True)  # C: canonical unchanged, count recomputed
    assert groups[gd][1:] == (d_inside, 1, 1, 1, True)  # D: d_outside expired with the run
    assert groups[ge][1:] == (e_live, 2, 2, 1, True)  # E: live before removed, though e_removed is earlier
    assert all(r[5] for r in groups.values())
    # No row violates the deferred key: every canonical exists, and every group has members.
    assert conn.execute(
        "SELECT count(*) FROM syndication_groups g WHERE NOT EXISTS "
        "(SELECT 1 FROM documents d WHERE d.document_id = g.canonical_document_id)"
    ).fetchone() == (0,)
    assert mirror_mismatches(conn) == []  # the heirs were synced (sync_search_rows)


# ---- AC-5, REQ-F2-06: the cascade and the catalog -----------------------------------------------------------------

# Part 03 §3.6.2, REQ-F2-06: every column that references documents, with its action ('c' cascade, 'a' no action:
# the group's canonical, deferred to commit), and the one key to ingest_files (REQ-F2-10: a restrict).
REFERENCES = {
    ("dedup_review_pairs", "document_id", "documents", "c", False),
    ("dedup_review_pairs", "other_document_id", "documents", "c", False),
    ("dedup_sketches", "document_id", "documents", "c", False),
    ("doc_embeddings", "document_id", "documents", "c", False),
    ("document_aliases", "survivor_id", "documents", "c", False),
    ("document_texts", "document_id", "documents", "c", False),
    ("monitor_matches", "document_id", "documents", "c", False),
    ("search_docs", "document_id", "documents", "c", False),
    ("search_text", "document_id", "documents", "c", False),
    ("summaries", "document_id", "documents", "c", False),
    ("syndication_groups", "canonical_document_id", "documents", "a", True),
    ("documents", "origin_file_id", "ingest_files", "a", False),
}


def test_the_catalog_lists_every_referencing_column_cascading_or_restricting_and_index_leading(conn: Conn) -> None:
    """REQ-F2-06's catalog test: the columns that reference ``documents`` (and ``ingest_files``), each a cascade or
    a restrict, each the leading column of an index, so every cascade is an index lookup (17_F2 F4)."""
    found = conn.execute(
        """
        SELECT c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text, c.confdeltype, c.condeferred,
               EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])
        FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f' AND c.confrelid IN ('documents'::regclass, 'ingest_files'::regclass)
          AND cardinality(c.conkey) = 1
        """
    ).fetchall()
    assert {r[:5] for r in found} == REFERENCES
    assert all(r[5] for r in found), [r for r in found if not r[5]]
    assert {t for t, _, ref, action, _ in REFERENCES if ref == "documents" and action == "c"} == set(DEPENDENT_TABLES)


def test_purging_a_document_leaves_no_row_in_its_nine_dependent_tables(db: Database, conn: Conn) -> None:
    """17_F2 F4's fixture (REQ-F2-06): a document with rows in all nine tables, purged; the other side of its review
    pair keeps its own rows."""
    o = new_outlet(conn, "cascade.example")
    doomed, other = aged(conn, o, 3), aged(conn, o, 4)
    nine(conn, doomed, other)
    assert all(n >= 1 for n in dependent_counts(conn, doomed).values())

    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as aconn, aconn.transaction():
            assert await purge(aconn, [doomed]) == 1

    asyncio.run(body())
    assert dependent_counts(conn, doomed) == dict.fromkeys(DEPENDENT_TABLES, 0)
    assert existing(conn, [other]) == {other}
    assert conn.execute("SELECT count(*) FROM search_docs WHERE document_id = %s", [other]).fetchone() == (1,)


# ---- AC-6, REQ-F2-10: ingest files ----------------------------------------------------------------------------------


def test_an_old_file_goes_only_when_no_document_references_it(db: Database, conn: Conn) -> None:
    """REQ-F2-10: a referenced file cannot be deleted (by the job, nor by hand: the key is a restrict); an
    unreferenced file listed over 104 days ago is deleted; a younger one stays."""
    o = new_outlet(conn, "files.example")
    referenced = stored_file(conn, 110, path="crawl-data/CC-NEWS/referenced.warc.gz")
    unreferenced = stored_file(conn, 105, path="crawl-data/CC-NEWS/unreferenced.warc.gz")
    young = stored_file(conn, 103, path="crawl-data/CC-NEWS/young.warc.gz")
    holder = aged(conn, o, 30)
    conn.execute("UPDATE documents SET origin_file_id = %s WHERE document_id = %s", [referenced, holder])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("DELETE FROM ingest_files WHERE file_id = %s", [referenced])
    report = _retention(db)
    assert report.deleted["ingest_files"] == 1
    left = {r[0] for r in conn.execute("SELECT file_id FROM ingest_files")}
    assert left == {referenced, young} and unreferenced not in left


# ---- AC-9 (REQ-C1-26, discharged for M0.2), the review pairs and finished jobs --------------------------------------


def test_req_c1_26_sketches_are_gone_at_7_days_and_review_pairs_at_30(db: Database, conn: Conn) -> None:
    """REQ-C1-26 (M0.2's id; this clause closes at M1.7, Part 11 §11.1): dedup sketches older than 7 days are
    deleted, younger ones kept; review pairs at 30 days (Part 02 §2.12)."""
    o = new_outlet(conn, "sketches.example")
    a, b, c, d = (aged(conn, o, i) for i in (1, 2, 3, 4))
    vid = conn.execute("SELECT version_id FROM pipeline_versions LIMIT 1").fetchone()[0]  # type: ignore[index]
    conn.execute(
        "INSERT INTO dedup_sketches (created_at, document_id, minhash_bands) VALUES "
        "(now() - interval '7 days 1 minute', %s, '{1}'), (now() - interval '6 days 23 hours', %s, '{2}')",
        [a, b],
    )
    conn.execute(
        "INSERT INTO dedup_review_pairs (created_at, document_id, other_document_id, resemblance, containment, "
        "dedup_vid) VALUES (now() - interval '30 days 1 minute', %s, %s, 0.5, 0.5, %s), "
        "(now() - interval '29 days', %s, %s, 0.5, 0.5, %s)",
        [c, d, vid, d, c, vid],
    )
    report = _retention(db)
    assert report.deleted["dedup_sketches"] == 1 and report.deleted["dedup_review_pairs"] == 1
    assert [r[0] for r in conn.execute("SELECT document_id FROM dedup_sketches")] == [b]
    assert [r[0] for r in conn.execute("SELECT document_id FROM dedup_review_pairs")] == [d]
    assert existing(conn, [a, b, c, d]) == {a, b, c, d}  # the documents themselves are inside the window


def test_finished_jobs_go_7_days_after_finishing_and_open_ones_stay(db: Database, conn: Conn) -> None:
    """§3.6.1 (§3.8: a finished row is kept 7 days): terminal jobs finished over 7 days ago are deleted; younger
    terminal jobs and queued or running ones stay, however old."""
    conn.execute(
        """
        INSERT INTO jobs (kind, natural_key, state, finished_at, created_at) VALUES
          ('x', 'succeeded-old', 'succeeded', now() - interval '7 days 1 minute', now() - interval '9 days'),
          ('x', 'dead-old', 'dead', now() - interval '8 days', now() - interval '9 days'),
          ('x', 'cancelled-old', 'cancelled', now() - interval '20 days', now() - interval '21 days'),
          ('x', 'failed-young', 'failed', now() - interval '6 days', now() - interval '9 days'),
          ('x', 'queued-old', 'queued', NULL, now() - interval '30 days')
        """
    )
    report = _retention(db)
    assert report.deleted["jobs"] == 3
    keys = {r[0] for r in conn.execute("SELECT natural_key FROM jobs WHERE kind = 'x'")}
    assert keys == {"failed-young", "queued-old"}


def test_matches_and_terminal_deliveries_go_at_30_days(db: Database, conn: Conn) -> None:
    """§3.6.1 and Part 07 §7.3 "Match retention" (M4a.2): a match made over 30 days ago is deleted and a younger one
    kept; a terminal delivery whose last attempt (or creation) is over 30 days old is deleted; an open one is kept,
    however old."""
    o = new_outlet(conn, "matches.example")
    docs = [aged(conn, o, 2) for _ in range(2)]
    monitor = _monitor_of(conn)
    for n, (document, days) in enumerate(zip(docs, (30.1, 29.9), strict=True)):
        conn.execute(
            "INSERT INTO monitor_matches (matched_at, match_seq, match_id, monitor_id, document_id, match_basis) "
            "VALUES (now() - make_interval(hours => %s), %s, uuidv7(), %s, %s, 'lexical')",
            [round(days * 24), 9_000_000 + n, monitor, document],
        )
    conn.execute(
        """
        INSERT INTO webhook_deliveries (delivery_id, monitor_id, first_match_seq, last_match_seq, state,
                                        created_at, last_attempt_at) VALUES
          (uuidv7(), %(m)s, 1, 1, 'succeeded', now() - interval '40 days', now() - interval '31 days'),
          (uuidv7(), %(m)s, 2, 2, 'dropped', now() - interval '40 days', now() - interval '29 days'),
          (uuidv7(), %(m)s, 3, 3, 'cancelled', now() - interval '31 days', NULL),
          (uuidv7(), %(m)s, 4, 4, 'pending', now() - interval '40 days', now() - interval '35 days')
        """,
        {"m": monitor},
    )
    report = _retention(db)
    assert (report.deleted["monitor_matches"], report.deleted["webhook_deliveries"]) == (1, 2)
    assert [r[0] for r in conn.execute("SELECT document_id FROM monitor_matches")] == [docs[1]]
    states = sorted(r[0] for r in conn.execute("SELECT state::text FROM webhook_deliveries"))
    assert states == ["dropped", "pending"]


def test_an_uploaded_safety_record_goes_13_days_after_its_upload_and_a_waiting_one_stays(
    db: Database, conn: Conn
) -> None:
    """Part 03 §3.11.1 "Kept" (M4c.5a): ``retention`` deletes a row uploaded over 13 days ago; a younger one, and one
    never uploaded (``--mirror-later``, however old), stay."""
    conn.execute(
        "INSERT INTO ops_journal (op, table_name, pk, at, mirrored_at) VALUES "
        "('suppress', 'suppressions', '\"a\"', now() - interval '20 days', now() - interval '13 days 1 hour'), "
        "('suppress', 'suppressions', '\"b\"', now() - interval '20 days', now() - interval '12 days 23 hours'), "
        "('suppress', 'suppressions', '\"c\"', now() - interval '20 days', NULL)"
    )
    assert _retention(db).deleted["ops_journal"] == 1
    assert sorted(r[0] for r in conn.execute("SELECT pk #>> '{}' FROM ops_journal")) == ["b", "c"]


def _monitor_of(conn: Conn) -> UUID:
    from tests.db.retention_rows import _monitor

    return _monitor(conn)


def test_the_steps_run_in_section_3_6_1s_order(db: Database, conn: Conn) -> None:
    """Documents first, then ingest_files, then the rest (§3.6.1); each later writer appends its own step. A file
    referenced only by an expired document goes in the same run: its document went first."""
    assert [name for name, _, _ in retention_module._STEPS] == [
        "ingest_files",
        "dedup_sketches",
        "dedup_review_pairs",
        "jobs",
        "usage_daily_fold",  # M3.1: the fold precedes the events' cut (Part 08 §8.6)
        "usage_events",
        "quota_counters",
        "usage_daily",
        "monitor_matches",  # M4a.2: matches and terminal deliveries at 30 days (Part 07 §7.3)
        "webhook_deliveries",
        "ops_journal",  # M4c.5a: uploaded safety records at 13 days (Part 03 §3.11.1)
    ]
    o = new_outlet(conn, "order.example")
    expired = aged(conn, o, 95)
    old_file = stored_file(conn, 110, path="crawl-data/CC-NEWS/order.warc.gz")
    conn.execute("UPDATE documents SET origin_file_id = %s WHERE document_id = %s", [old_file, expired])
    report = _retention(db)
    assert report.documents == 1 and report.deleted["ingest_files"] == 1
    assert scalar(conn, "SELECT count(*) FROM ingest_files WHERE file_id = %s", [old_file]) == 0


def test_a_later_step_deletes_nothing_once_the_key_is_gone(db: Database, conn: Conn) -> None:
    """§3.6.1 "deleting nothing" when ``search_window()`` is NULL holds for each step, not only at the run's first
    check: a key deleted after that check makes the next step alert and fail before its delete."""
    old_file = stored_file(conn, 110, path="crawl-data/CC-NEWS/late.warc.gz")
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")

    async def body() -> None:
        async with await connect(as_worker(db.dsn)) as aconn, aconn.transaction():
            await run_step(aconn, retention_module._FILES, FILE_HOURS)

    with pytest.raises(WindowMissingError):
        asyncio.run(body())
    assert scalar(conn, "SELECT count(*) FROM ingest_files WHERE file_id = %s", [old_file]) == 1


def test_purge_takes_the_groups_before_the_documents_as_ingest_does(db: Database, conn: Conn) -> None:
    """Ingest's dedup locks a group, then its matched member (``es.db.dedup._lock_match``). ``purge`` takes the ids'
    groups first, so while a writer holds a group the purge of its non-canonical member waits on the group without
    holding the member: the writer's second lock is free (in the other order the two would deadlock)."""
    o = new_outlet(conn, "lockorder.example")
    canon, member = aged(conn, o, 10), aged(conn, o, 95)
    g = group(conn, [canon, member], canon)
    errors: list[BaseException] = []

    def purge_member() -> None:
        async def body() -> None:
            async with await connect(as_worker(db.dsn)) as aconn, aconn.transaction():
                await purge(aconn, [member])

        try:
            asyncio.run(body())
        except BaseException as exc:
            errors.append(exc)

    with db.connect(autocommit=False) as holder:
        holder.execute("SELECT 1 FROM syndication_groups WHERE group_id = %s FOR UPDATE", [g])
        worker = threading.Thread(target=purge_member)
        worker.start()
        deadline = time.monotonic() + 15
        while not scalar(conn, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                               "AND usename = 'es_worker' AND wait_event_type = 'Lock'"):  # fmt: skip
            assert time.monotonic() < deadline, "the purge never waited on the held group"
            time.sleep(0.02)
        with db.connect(autocommit=False) as writer:  # the writer's second lock, as _lock_match takes it
            locked = writer.execute(
                "SELECT 1 FROM documents WHERE document_id = %s FOR UPDATE NOWAIT", [member]
            ).fetchone()
            writer.rollback()
        holder.rollback()
    worker.join(timeout=30)
    assert locked == (1,)
    assert errors == []
    assert existing(conn, [canon, member]) == {canon}


# ---- retention_monthly ----------------------------------------------------------------------------------------------


def test_retention_monthly_deletes_audit_rows_older_than_3_years_under_the_retention_flag(
    db: Database, conn: Conn
) -> None:
    """§3.6.1, §2.12 †: ``audit_log`` rows older than 3 years go, under ``app.retention_purge``; younger ones stay; the
    flag is local to the job's transaction."""
    conn.execute(
        "INSERT INTO audit_log (at, actor, action, object_kind, object_id) VALUES "
        "(now() - interval '3 years 1 day', 'test', 'old', 'x', '1'), "
        "(now() - interval '3 years' + interval '1 day', 'test', 'young', 'x', '2')"
    )

    async def body() -> None:
        async with job(as_worker(db.dsn), "retention_monthly", "retention_monthly:test") as ctx:
            await retention_monthly(ctx)
            assert ctx.finished
            # The pool holds at most 3 connections; holding 3 reads the flag on the step's connection too.
            async with ctx.pool.connection() as a, ctx.pool.connection() as b, ctx.pool.connection() as c:
                for aconn in (a, b, c):
                    flag = await (await aconn.execute("SELECT current_setting('app.retention_purge', true)")).fetchone()
                    assert flag in ((None,), ("",))

    asyncio.run(body())
    assert [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE actor = 'test'")] == ["young"]


# ---- the registry rows and their schedules -------------------------------------------------------------------------


def test_the_registry_rows_and_schedules_are_section_3_8_1s() -> None:
    kinds = {k.name: k for k in REGISTRY}
    daily, monthly, stats = kinds["retention"], kinds["retention_monthly"], kinds["outlet_stats"]
    assert daily.slot == monthly.slot == stats.slot == "maintenance"
    assert daily.handler is retention and monthly.handler is retention_monthly and stats.handler is outlet_stats
    assert daily.lease == timedelta(minutes=15) and monthly.lease is None
    assert daily.schedule == Schedule(timedelta(days=1), timedelta(hours=3))
    assert monthly.schedule == Schedule(MONTH, timedelta(hours=4))
    assert stats.schedule == Schedule(timedelta(hours=1))
    with pytest.raises(ValueError, match="offset inside it"):
        Schedule(MONTH, timedelta(days=28))


def test_ensure_puts_retention_at_03_00_and_the_monthly_job_on_the_1st_at_04_00_utc(db: Database, conn: Conn) -> None:
    """The schedules rows: the next 03:00 UTC, the next 1st at 04:00 UTC; a monthly tick moves by a calendar
    month."""
    registry = Registry()
    for name in ("retention", "retention_monthly"):
        kind = REGISTRY.get(name)
        assert kind is not None
        registry.add(kind)

    async def body() -> None:
        async with await connect(db.dsn) as aconn:
            assert sorted(await schedules.ensure(aconn, registry)) == ["retention", "retention_monthly"]

    asyncio.run(body())
    now = db_now(conn)
    rows = dict(conn.execute("SELECT name, next_run_at FROM schedules WHERE name LIKE 'retention%'").fetchall())
    daily, monthly = rows["retention"].astimezone(UTC), rows["retention_monthly"].astimezone(UTC)
    assert (daily.hour, daily.minute) == (3, 0) and now < daily <= now + timedelta(days=1)
    assert (monthly.day, monthly.hour, monthly.minute) == (1, 4, 0) and now < monthly <= now + timedelta(days=32)
    assert conn.execute(
        "SELECT every = interval '1 month' FROM schedules WHERE name = 'retention_monthly'"
    ).fetchone() == (True,)
    # Fire the monthly row as if a month were due: the period start stays the 1st, the next run the next 1st. The
    # calendar arithmetic is UTC's, as ensure and tick use, whatever the server's time zone.
    conn.execute("SET TimeZone = 'UTC'")
    conn.execute(
        "UPDATE schedules SET next_run_at = next_run_at - interval '2 months' WHERE name = 'retention_monthly'"
    )

    async def tick() -> list[schedules.Fired]:
        async with await connect(db.dsn) as aconn:
            return await schedules.tick(aconn, registry)

    fired = [f for f in asyncio.run(tick()) if f.schedule == "retention_monthly"]
    assert len(fired) == 1 and fired[0].period.astimezone(UTC).day == 1
    after = conn.execute("SELECT next_run_at FROM schedules WHERE name = 'retention_monthly'").fetchone()
    assert after is not None and after[0].astimezone(UTC) == monthly
