"""``purge_removed``, ``suppression_check`` and the lifted-suppressions step of ``retention_monthly`` on Postgres
(es.worker.removal, es.worker.retention; spec Part 02 §2.8, Part 03 §3.6.1, §3.6.3, §3.8.1; REQ-B2-20, REQ-F2-07,
REQ-F2-08; M1.7b AC-3, AC-5 and, discharged for M0.4 (Part 11 §11.1), REQ-B2-12's purge lag).

Every job runs as ``es_worker`` on a claimed job, as the worker runs it; suppressions are written by the one writer as
``es_api``. Rows are aged by their own dates (``removed_at``, ``effective_at``); the database clock is never moved
(§11.3). Synthetic text (I-6).
"""

from __future__ import annotations

import asyncio
import dataclasses
import itertools
import logging
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es import ids
from es.db.rights_lock import take_rights_lock
from es.db.suppressions import Scope, Suppression, apply_suppression, write_lift
from es.domain.rights import SuppressionBasis, SuppressionEffect
from es.registry import loader
from es.registry.data import RegistryFile
from es.worker import removal
from es.worker.kinds import REGISTRY, Schedule
from es.worker.removal import (
    DRIFT_EVENT,
    OVERDUE_EVENT,
    PurgeOverdueError,
    make_purge_removed,
    purge_removed,
    suppression_check,
)
from es.worker.retention import retention_monthly
from tests.db.jobs import connect
from tests.db.retention_rows import DEPENDENT_TABLES, aged, dependent_counts, existing, new_outlet, nine, stored_file
from tests.db.rights_rows import store_document
from tests.db.test_suppression_races import waiting_on_the_rights_lock
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, run
from tests.support.registry import fixture_registry
from tests.support.search import scalar

type Conn = psycopg.Connection[Any]

PATH = "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260101000000-00002.warc.gz"
GAZETTE, OPTOUT = "gazette.example", "index-optout.example"
_RUNS = itertools.count(1)


def _apply(db: Database, request: Suppression) -> Any:
    async def body() -> Any:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await apply_suppression(conn, request)

    return run(body())


def _remove(db: Database, document_id: UUID, basis: SuppressionBasis = SuppressionBasis.DMCA_NOTICE) -> Any:
    return _apply(db, Suppression(Scope.document(document_id), SuppressionEffect.REMOVE, basis, "test-operator",
                                  reason="notice received"))  # fmt: skip


def _run(db: Database, handler: Any = purge_removed, kind: str = "purge_removed") -> None:
    async def body() -> None:
        async with job(as_worker(db.dsn), kind, f"{kind}:test-{next(_RUNS)}") as ctx:
            await handler(ctx)

    asyncio.run(body())


def _point(conn: Conn, document_id: UUID, offset: int) -> None:
    file_id = scalar(conn, "SELECT file_id FROM ingest_files WHERE path = %s", [PATH]) or stored_file(
        conn, 1, path=PATH
    )
    conn.execute(
        "UPDATE documents SET origin_file_id = %s, origin_offset = %s, origin_length = 700 WHERE document_id = %s",
        [file_id, offset, document_id],
    )


def _suppression(conn: Conn, suppression_id: UUID) -> dict[str, Any]:
    cur = conn.execute(
        "SELECT scope::text, effect::text, basis::text, scope_hash, scope_document_id, actor, reason, origin_path, "
        "origin_offset, origin_length FROM suppressions WHERE suppression_id = %s",
        [suppression_id],
    )
    names = [c.name for c in cur.description or ()]
    row = cur.fetchone()
    assert row is not None
    return dict(zip(names, row, strict=True))


# ---- the purge drill (AC-3) -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("basis", "pointer"), [(SuppressionBasis.DMCA_NOTICE, True), (SuppressionBasis.PRIVACY_REQUEST, False)]
)
def test_the_purge_drill_leaves_no_content_and_a_row_that_matches_the_basis(
    db: Database, conn: Conn, basis: SuppressionBasis, pointer: bool
) -> None:
    """REQ-B2-20: after the job the document and its nine dependent tables' rows are gone (``search_docs`` and
    ``search_text`` included); what remains is the row: the hashed key, the effect and basis, the actor and reason,
    and the WARC pointer only where the basis allows one. A document not removed is untouched."""
    o = new_outlet(conn, "drill.example")
    target, other = aged(conn, o, 3), aged(conn, o, 4)
    nine(conn, target, other)
    _point(conn, target, 4096)
    url_key = scalar(conn, "SELECT url_key FROM documents WHERE document_id = %s", [target])
    applied = _remove(db, target, basis)
    assert applied.pointer is pointer
    _run(db)
    assert existing(conn, [target, other]) == {other}
    assert dependent_counts(conn, target) == dict.fromkeys(DEPENDENT_TABLES, 0)
    assert scalar(conn, "SELECT count(*) FROM search_docs WHERE document_id = %s", [other]) == 1
    row = _suppression(conn, applied.suppression_id)
    assert row == {
        "scope": "document", "effect": "remove", "basis": basis.value, "scope_hash": ids.url_key_hash(url_key),
        "scope_document_id": target, "actor": "test-operator", "reason": "notice received",
        "origin_path": PATH if pointer else None, "origin_offset": 4096 if pointer else None,
        "origin_length": 700 if pointer else None,
    }  # fmt: skip
    assert url_key not in str(row)  # the key itself is not kept, only its hash


def test_purge_removed_takes_every_removed_document_in_batches_and_is_idempotent(
    db: Database, conn: Conn, caplog: pytest.LogCaptureFixture
) -> None:
    o = new_outlet(conn, "batches.example")
    docs = [aged(conn, o, 2 + i) for i in range(5)]
    for d in docs[:4]:
        _remove(db, d)
    with caplog.at_level(logging.INFO, logger="es.worker"):
        _run(db, make_purge_removed(batch=2))
    assert existing(conn, docs) == {docs[4]}
    assert "purge_removed: documents=4 overdue=0" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="es.worker"):
        _run(db, make_purge_removed(batch=2))
    assert "purge_removed: documents=0 overdue=0" in caplog.text
    assert existing(conn, docs) == {docs[4]}
    assert scalar(conn, "SELECT count(*) FROM suppressions") == 4


def test_a_removed_document_still_stored_24_hours_after_its_removal_fails_the_job_with_an_alert(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The check after the last batch: a purge that deleted nothing (stubbed here) leaves a document removed 25 h ago;
    the job raises ``purge_removed_overdue``. One removed 23 h ago is not yet overdue."""
    o = new_outlet(conn, "overdue.example")
    late, recent = aged(conn, o, 3), aged(conn, o, 4)
    for d in (late, recent):
        _remove(db, d)
    conn.execute("UPDATE documents SET removed_at = now() - interval '23 hours' WHERE document_id = %s", [recent])

    async def nothing(_conn: Any, *, batch: int) -> tuple[int, int]:
        return 0, 0

    monkeypatch.setattr(removal, "purge_removed_batch", nothing)
    with caplog.at_level(logging.ERROR, logger="es.worker"):
        _run(db)
    assert OVERDUE_EVENT not in caplog.text
    conn.execute("UPDATE documents SET removed_at = now() - interval '25 hours' WHERE document_id = %s", [late])
    with caplog.at_level(logging.ERROR, logger="es.worker"), pytest.raises(PurgeOverdueError):
        _run(db)
    assert f"ALERT {OVERDUE_EVENT}: 1 removed documents older than 24 h remain" in caplog.text


def test_a_lift_holding_the_rights_lock_keeps_its_document_from_the_purge(db: Database, conn: Conn) -> None:
    """The purge holds the rights lock shared; a lift holds it exclusively from its read to its commit, so a document
    the lift returns is never deleted in between."""
    o = new_outlet(conn, "lift.example")
    doc = aged(conn, o, 3)
    applied = _remove(db, doc)

    async def body() -> None:
        async with await connect(db.dsn_as("es_api")) as lifter:
            async with lifter.transaction():
                await take_rights_lock(lifter, exclusive=True)
                purge = asyncio.create_task(_purge_task(db))
                await waiting_on_the_rights_lock(db.dsn)
                assert not purge.done()
                await write_lift(lifter, [applied.suppression_id], actor="test-operator")
            await purge

    run(body())
    assert existing(conn, [doc]) == {doc}
    assert scalar(conn, "SELECT status::text FROM documents WHERE document_id = %s", [doc]) == "live"


async def _purge_task(db: Database) -> None:
    async with job(as_worker(db.dsn), "purge_removed", "purge_removed:lift") as ctx:
        await purge_removed(ctx)


# ---- REQ-B2-12's purge lag (AC-5; the clause discharged for M0.4) ---------------------------------------------------


def test_req_b2_12_a_stored_document_whose_outlet_now_says_search_no_is_purged_within_24_hours(
    db: Database, conn: Conn
) -> None:
    """REQ-B2-12: a stored document under ``search=no`` is purged within 24 h of the signal being observed. A registry
    version that gives a stored outlet ``search=no`` removes its documents in the load's own transaction (a
    ``signal_optout`` row, D-M0.4-1); ``purge_removed`` (every 15 minutes) deletes every removed document on its
    next run, so the lag is at most that interval plus a run, inside the 24 h its overdue check enforces."""
    v1 = fixture_registry()

    async def load(registry: RegistryFile) -> None:
        async with await connect(db.dsn) as aconn:
            await loader.load_registry(aconn, registry, actor="test")

    run(load(v1))
    from es.ingest import rights
    from es.ingest.rights import RIGHTS_COMPONENT

    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    outlet = v1.by_domain()[GAZETTE].outlet_rights(1, loaded_at)
    stored = [store_document(conn, GAZETTE, rights.resolve(outlet, [], rights_vid=vid), f"lag-{i}") for i in range(2)]
    signal = v1.by_domain()[OPTOUT].content_signal
    rows = tuple(dataclasses.replace(r, content_signal=signal) if r.domain == GAZETTE else r for r in v1.rows)
    run(load(RegistryFile(2, b"\x02" * 32, rows)))
    observed = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 2")
    assert {scalar(conn, "SELECT status::text FROM documents WHERE document_id = %s", [d]) for d in stored} == {
        "removed"
    }
    _run(db)
    assert existing(conn, stored) == set()
    lag = scalar(conn, "SELECT now() - %s::timestamptz", [observed])
    assert lag < timedelta(hours=24)
    kind = {k.name: k for k in REGISTRY}["purge_removed"]
    assert kind.schedule == Schedule(timedelta(minutes=15))
    assert scalar(conn, "SELECT count(*) FROM suppressions WHERE basis = 'signal_optout' AND scope_host = %s",
                  [GAZETTE]) == 1  # fmt: skip


# ---- the job kinds (§3.8.1) -----------------------------------------------------------------------------------------


def test_the_kinds_are_section_3_8_1s() -> None:
    kinds = {k.name: k for k in REGISTRY}
    purge, check, reingest = kinds["purge_removed"], kinds["suppression_check"], kinds["reingest_record"]
    assert (purge.slot, check.slot, reingest.slot) == ("maintenance", "maintenance", "ingest")
    assert purge.handler is purge_removed and check.handler is suppression_check
    assert purge.schedule == Schedule(timedelta(minutes=15))
    assert check.schedule == Schedule(timedelta(days=1), timedelta(hours=2))
    assert reingest.schedule is None


# ---- suppression_check (§3.6.3 "Nightly check") ---------------------------------------------------------------------


def test_suppression_check_repairs_drift_in_the_restrictive_direction_only(
    db: Database, conn: Conn, caplog: pytest.LogCaptureFixture
) -> None:
    o = new_outlet(conn, "drift.example")
    removed, denied, plain, free = (aged(conn, o, 2 + i) for i in range(4))
    keys = {d: scalar(conn, "SELECT url_key FROM documents WHERE document_id = %s", [d]) for d in (removed, denied)}
    _remove(db, removed)
    _apply(db, Suppression(Scope.document(denied), SuppressionEffect.AI_OFF, SuppressionBasis.POLICY, "t"))
    _apply(db, Suppression(Scope.url(keys[denied]), SuppressionEffect.BLURB_OFF, SuppressionBasis.POLICY, "t"))
    with conn.transaction():  # a page's own denial, which no suppression covers
        conn.execute("UPDATE documents SET ai_input = 'deny', ai_input_basis = 'page_signal' WHERE document_id = %s",
                     [free])  # fmt: skip
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[free]])
    with conn.transaction():  # drift: what a faulty writer might leave (each change synced, so the guard passes)
        conn.execute("UPDATE documents SET status = 'live', removed_at = NULL WHERE document_id = %s", [removed])
        conn.execute("UPDATE documents SET ai_input = 'allow', ai_input_basis = 'default', blurb_allowed = true "
                     "WHERE document_id = %s", [denied])  # fmt: skip
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[removed, denied]])
    with caplog.at_level(logging.INFO, logger="es.worker"):
        _run(db, suppression_check, "suppression_check")
    flags = (
        "SELECT status::text, ai_input::text, ai_input_basis::text, blurb_allowed FROM documents WHERE document_id = %s"
    )
    state = {d: tuple(conn.execute(flags, [d]).fetchone() or ()) for d in (removed, denied, plain, free)}
    assert state[removed][0] == "removed"
    assert state[denied] == ("live", "deny", "suppression", False)
    assert state[plain] == ("live", "allow", "default", True)  # nothing covers it: never loosened or touched
    assert state[free] == ("live", "deny", "page_signal", True)  # never loosened
    assert scalar(conn, "SELECT listable FROM search_docs WHERE document_id = %s", [removed]) is False
    assert f"ALERT {DRIFT_EVENT}" in caplog.text
    assert "remove': 1" in caplog.text and "ai_off': 1" in caplog.text and "blurb_off': 1" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="es.worker"):
        _run(db, suppression_check, "suppression_check")
    assert DRIFT_EVENT not in caplog.text and "repaired=none" in caplog.text


# ---- retention_monthly: lifted suppressions with their lifts (§2.12, §3.6.1) ----------------------------------------

_ROW = """
INSERT INTO suppressions (received_at, effective_at, suppression_id, scope, effect, basis, scope_hash, actor, is_lift,
                          lifts)
VALUES (now() - make_interval(days => %(age)s), now() - make_interval(days => %(age)s), uuidv7(), 'url_key', 'remove',
        'dmca_notice', %(hash)s, 'test', %(lift)s, %(lifts)s::uuid[])
RETURNING suppression_id
"""


def _row(conn: Conn, age_days: int, n: int, lifts: list[UUID] | None = None) -> UUID:
    value: UUID = scalar(conn, _ROW, {"age": age_days, "hash": bytes([n]) * 16, "lift": bool(lifts),
                                      "lifts": lifts or []})  # fmt: skip
    return value


def test_retention_monthly_deletes_suppressions_lifted_3_years_ago_with_their_lifts(db: Database, conn: Conn) -> None:
    """A lift whose ``effective_at`` is 3 years old goes with the rows it lifted, under ``app.retention_purge``; a
    younger lift and its rows stay; an old row nothing lifted stays (it still blocks re-ingest)."""
    years = 3 * 365 + 1
    old_a, old_b = _row(conn, years + 30, 1), _row(conn, years + 30, 2)
    old_lift = _row(conn, years, 3, [old_a, old_b])
    young = _row(conn, years + 30, 4)
    young_lift = _row(conn, years - 2, 5, [young])
    unlifted = _row(conn, years + 400, 6)
    _run(db, retention_monthly, "retention_monthly")
    left = {r[0] for r in conn.execute("SELECT suppression_id FROM suppressions")}
    assert left == {young, young_lift, unlifted}
    assert old_lift not in left and old_a not in left
