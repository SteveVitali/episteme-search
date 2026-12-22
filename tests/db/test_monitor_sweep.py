"""The global sweep over a test database (M4a.2 AC1 to AC4, AC6, the kind-H rows of M4a.1; REQ-C5-01, REQ-C5-02,
REQ-C5-03, REQ-C5-04, REQ-C5-06, REQ-C5-07, REQ-C5-08, REQ-C1-25, REQ-A3-18; spec Part 07 §7.1 to §7.3).

Documents are published on the real ingest clock (``tests.support.sweep``) and ``monitors_eval`` runs as the worker
runs it, as ``es_worker``. Synthetic text only (I-6); no network (I-5).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import psycopg
import pytest

from es.ids import match_id
from es.ingest.embed import seed_space_sync
from es.monitors import caps, lifecycle
from es.monitors import sweep as sweep_module
from es.monitors.sweep import MIN_WINDOW, PAIRS_PER_WINDOW, SweepConflictError, window_bounds
from es.obs.metrics import METRICS
from es.worker.kinds import REGISTRY
from tests.db.search_rows import remove
from tests.db.test_search_pipeline import group
from tests.support.database import Database
from tests.support.pipeline import as_worker, run
from tests.support.search import scalar
from tests.support.shell import db_now, make_keys, quotas_with
from tests.support.sweep import (
    Doc,
    bump,
    eval_through,
    matches,
    plant_monitor,
    publish_now,
    set_theta,
    source,
    sweep,
    unit,
)

BODY = "Residents spoke with officials about the schedule for an hour on Monday."
LONG = " ".join([BODY] * 12)  # 144 words: past the head's first 120 (§5.2.1)


@pytest.fixture
def conn(db: Database) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(db.dsn, autocommit=True) as c:
        seed_space_sync(c)
        yield c


@pytest.fixture
def account(db: Database, conn: psycopg.Connection[Any]) -> UUID:
    return make_keys(db, 5101)[0]


@pytest.fixture
def now(db: Database, conn: psycopg.Connection[Any]) -> datetime:
    return db_now(db)


def docs_of(rows: list[tuple[Any, ...]]) -> list[UUID]:
    return [r[0] for r in rows]


# ---- AC1: the match rule per mode (REQ-C5-01) --------------------------------------------------------------------


def test_each_mode_matches_by_its_rule(db: Database, conn: Any, account: UUID, now: datetime) -> None:
    near, far = unit(0.61), unit(0.59)  # θ = 0.60: fake vectors at θ ± 0.01
    o, other = source(conn), source(conn, "other")
    lexical = plant_monitor(conn, account, "harbor", retrieval="lexical", query_embedding=unit(1.0))
    hybrid = plant_monitor(conn, account, "harbor", retrieval="hybrid", query_embedding=unit(1.0))
    semantic = plant_monitor(conn, account, "harbor", retrieval="semantic", query_embedding=unit(1.0))
    only_other = plant_monitor(conn, account, "harbor", retrieval="lexical", sources=[other])
    not_other = plant_monitor(conn, account, "harbor", retrieval="lexical", exclude_sources=[other])
    set_theta(conn, 0.60)
    hour = now - timedelta(hours=1)
    head, body_only, near_doc, far_doc, teaser = publish_now(conn, o, [
        Doc("Harbor gates close", hour, BODY),  # a head match (headline)
        Doc("Council session notes", hour, f"{LONG} The harbor was mentioned once."),  # the body only, past the head
        Doc("Ocean liner arrives", hour, BODY),  # semantic only, just above θ
        Doc("Ocean liner departs", hour, BODY),  # just below θ
        Doc("Paywalled report", hour, None, description="A teaser about the harbor works."),  # teaser-only
    ], [unit(0.2), None, near, far, None])  # fmt: skip
    [elsewhere] = publish_now(conn, other, [Doc("Harbor lights", hour, BODY)])
    expired, removed = publish_now(conn, o, [Doc("Harbor history", now - timedelta(days=31), BODY),
                                             Doc("Harbor rumor", hour, BODY)])  # fmt: skip
    remove(conn, [removed])
    sweep(db)

    assert docs_of(matches(conn, lexical)) == [head, body_only, teaser, elsewhere]
    assert docs_of(matches(conn, hybrid)) == [head, near_doc, teaser, elsewhere]  # the head, or cosine ≥ θ
    assert docs_of(matches(conn, semantic)) == [near_doc]
    assert docs_of(matches(conn, only_other)) == [elsewhere]
    assert docs_of(matches(conn, not_other)) == [head, body_only, teaser]
    for monitor in (lexical, hybrid, semantic, only_other, not_other):
        assert not {expired, removed, far_doc} & set(docs_of(matches(conn, monitor)))
    # score: the cosine when both vectors exist, else null; match_basis by the legs that held.
    by_doc = {r[0]: r[2:] for r in matches(conn, hybrid)}
    assert by_doc[head] == (pytest.approx(0.2, abs=0.01), "lexical")
    assert by_doc[near_doc] == (pytest.approx(0.61, abs=0.002), "semantic")
    assert by_doc[teaser] == (None, "lexical")
    assert {r[0]: r[3] for r in matches(conn, semantic)} == {near_doc: "semantic"}
    assert [(r[2], r[3]) for r in matches(conn, lexical)][1] == (None, "lexical")  # body_only: no vector
    assert [r[2] for r in matches(conn, only_other)] == [None]  # the monitor has no vector


def test_both_legs_give_both_and_match_seq_is_ingest_seq(db: Database, conn: Any, account: UUID,
                                                         now: datetime) -> None:  # fmt: skip
    set_theta(conn, 0.5)
    monitor = plant_monitor(conn, account, "harbor", query_embedding=unit(1.0))
    [doc] = publish_now(conn, source(conn), [Doc("Harbor dredging", now - timedelta(hours=2), BODY)], [unit(0.9)])
    sweep(db)
    seq = conn.execute("SELECT ingest_seq FROM documents WHERE document_id = %s", [doc]).fetchone()[0]
    row = conn.execute("SELECT match_seq, match_id, match_basis::text FROM monitor_matches").fetchone()
    assert row == (seq, match_id(monitor, doc), "both")


def test_the_30_day_bound_is_independent_of_window_days(db: Database, conn: Any, account: UUID,
                                                        now: datetime) -> None:  # fmt: skip
    conn.execute("UPDATE policy_config SET value = '90' WHERE key = 'window_days'")
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    docs = [Doc("Harbor young", now - timedelta(days=29), BODY),
            Doc("Harbor old", now - timedelta(days=30, hours=1), BODY)]  # fmt: skip
    young, old = publish_now(conn, source(conn), docs)
    sweep(db)
    assert docs_of(matches(conn, monitor)) == [young]  # old is in the 90-day window, not in the 30 days
    assert old not in docs_of(matches(conn, monitor))


def test_documents_ingested_before_the_monitor_never_match(db: Database, conn: Any, account: UUID,
                                                           now: datetime) -> None:  # fmt: skip
    o = source(conn)
    [before] = publish_now(conn, o, [Doc("Harbor before", now - timedelta(hours=1), BODY)])
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    [after] = publish_now(conn, o, [Doc("Harbor after", now - timedelta(hours=1), BODY)])
    sweep(db)
    assert docs_of(matches(conn, monitor)) == [after]
    bump(conn, before)  # a late vector re-publishes it after the monitor's watch_from: it is new to the monitor
    sweep(db)
    assert docs_of(matches(conn, monitor)) == [after, before]


# ---- AC2: one fenced sweep, windows, kill and resume, commit order, no per-monitor jobs (REQ-C5-02) ------------


def test_the_window_bounds() -> None:
    assert window_bounds(100, 10_000, 0) == 10_000  # no evaluated monitor: up to the clock, nothing matched
    assert window_bounds(100, 10_000, 1_000) == 100 + PAIRS_PER_WINDOW // 1_000
    assert window_bounds(100, 10_000, 100_000) == 100 + MIN_WINDOW
    assert window_bounds(100, 110, 1) == 110  # never past the clock
    assert window_bounds(100, 100, 5) == 100


def test_a_window_is_one_repeatable_read_transaction_opened_by_the_fence(db: Database, conn: Any,
                                                                         account: UUID) -> None:  # fmt: skip
    plant_monitor(conn, account, "harbor")
    seen: list[str] = []
    original = sweep_module._evaluate

    async def spy(c: Any, quotas: Any) -> Any:
        # Before the window's first read, this transaction has already written: the fence's lease renewal.
        wrote = await (await c.execute("SELECT pg_current_xact_id_if_assigned() IS NOT NULL")).fetchone()
        seen.append(str(wrote[0]))
        seen.append((await (await c.execute("SHOW transaction_isolation")).fetchone())[0])
        fenced = await (await c.execute("SELECT count(*) FROM jobs WHERE state = 'running' AND kind = 'monitors_eval' "
                                        "AND lease_expires_at > now()")).fetchone()  # fmt: skip
        seen.append(str(fenced[0]))
        return await original(c, quotas)

    sweep_module._evaluate = spy  # type: ignore[assignment]
    try:
        sweep(db)
    finally:
        sweep_module._evaluate = original
    assert seen == ["True", "repeatable read", "1"]


def test_a_worker_killed_mid_window_leaves_no_duplicate_and_no_gap(
    db: Database, conn: Any, account: UUID, now: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    ids = publish_now(conn, source(conn), [Doc(f"Harbor {i}", now - timedelta(hours=1), BODY) for i in range(5)])
    before = eval_through(conn)
    original = sweep_module._evaluate

    async def killed(c: Any, quotas: Any) -> Any:
        await original(c, quotas)  # the insert, the monitors' columns and the cursor's advance, all written
        raise RuntimeError("the worker died after the window's last statement, before the commit")

    monkeypatch.setattr(sweep_module, "_evaluate", killed)
    with pytest.raises(RuntimeError):
        sweep(db)
    # The matches and the cursor commit together: neither survived.
    assert matches(conn, monitor) == [] and eval_through(conn) == before
    monkeypatch.undo()
    sweep(db)
    sweep(db)  # a replay of a caught-up sweep adds nothing
    assert docs_of(matches(conn, monitor)) == ids
    assert eval_through(conn) == conn.execute("SELECT seq FROM ingest_clock").fetchone()[0]


def test_windows_resume_from_the_cursor_across_jobs(db: Database, conn: Any, account: UUID, now: datetime,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    ids = publish_now(conn, source(conn), [Doc(f"Harbor {i}", now - timedelta(hours=1), BODY) for i in range(90)])
    monkeypatch.setattr(sweep_module, "PAIRS_PER_WINDOW", 1)  # windows of 32 documents with one monitor
    calls: list[int] = []
    original = sweep_module.run_window

    async def counted(job: Any, quotas: Any) -> Any:
        window = await original(job, quotas)
        calls.append(window.hi - window.lo)
        return window

    monkeypatch.setattr(sweep_module, "run_window", counted)
    sweep(db)
    assert calls == [32, 32, 26] and docs_of(matches(conn, monitor)) == ids


def test_concurrent_publishers_give_matches_in_commit_order(db: Database, conn: Any, account: UUID,
                                                            now: datetime) -> None:  # fmt: skip
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    o = source(conn)
    hour = now - timedelta(hours=1)
    from tests.db.search_rows import store

    [first] = store(conn, o, [Doc("Harbor first", hour, BODY)], live=False)
    [second] = store(conn, o, [Doc("Harbor second", hour, BODY)], live=False)
    slow = psycopg.connect(db.dsn)  # holds its clock value, uncommitted, while a sweep runs
    try:
        seq = scalar(slow, "UPDATE ingest_clock SET seq = seq + 1 RETURNING seq")
        slow.execute("UPDATE documents SET status = 'live', ingest_seq = %s WHERE document_id = %s", [seq, first])
        slow.execute("SELECT sync_search_rows(%s::uuid[])", [[first]])
        sweep(db)  # the clock row is the slow publisher's: the sweep reads the older value and stops below it
        assert matches(conn, monitor) == [] and eval_through(conn) == seq - 1
        done = threading.Event()

        def publish_second() -> None:  # waits on the clock row, then takes the next value
            with psycopg.connect(db.dsn, autocommit=True) as c2, c2.transaction():
                s2 = scalar(c2, "UPDATE ingest_clock SET seq = seq + 1 RETURNING seq")
                c2.execute("UPDATE documents SET status = 'live', ingest_seq = %s WHERE document_id = %s",
                           [s2, second])  # fmt: skip
                c2.execute("SELECT sync_search_rows(%s::uuid[])", [[second]])
            done.set()

        thread = threading.Thread(target=publish_second)
        thread.start()
        slow.commit()
        thread.join(10)
        assert done.is_set()
    finally:
        slow.close()
    sweep(db)
    assert docs_of(matches(conn, monitor)) == [first, second]
    seqs = [r[1] for r in matches(conn, monitor)]
    assert seqs == sorted(seqs) and seqs[0] == seq


def test_jobs_rows_are_the_same_at_10_and_at_1000_monitors(db: Database, conn: Any, account: UUID,
                                                           now: datetime) -> None:  # fmt: skip
    counts = []
    o = source(conn)
    for n in (10, 1_000):
        conn.execute("DELETE FROM monitors")
        others = [make_keys(db, 6000 + n + i)[0] for i in range(n // 3)] if n > 10 else []
        for i in range(n):
            owner = account if not others else others[i % len(others)]
            plant_monitor(conn, owner, f"harbor {i}", retrieval="lexical")
        publish_now(conn, o, [Doc(f"Harbor {n} {i}", now - timedelta(hours=1), BODY) for i in range(40)])
        jobs = conn.execute("SELECT count(*) FROM jobs").fetchone()[0]
        sweep(db)
        counts.append(conn.execute("SELECT count(*) FROM jobs").fetchone()[0] - jobs)
    assert counts == [1, 1]  # the sweep's own job, and nothing per monitor
    assert [k.name for k in REGISTRY if k.slot == "monitors"] == ["monitors_eval"]
    kind = REGISTRY.get("monitors_eval")
    assert kind is not None and kind.schedule is not None and kind.schedule.every == timedelta(seconds=60)


def test_a_conflicting_window_is_retried_then_the_job_fails(db: Database, conn: Any, account: UUID,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    plant_monitor(conn, account, "harbor")
    tries: list[int] = []
    original = sweep_module._evaluate

    async def conflicted(c: Any, quotas: Any) -> Any:
        tries.append(1)
        if len(tries) <= 2:
            raise psycopg.errors.SerializationFailure("simulated")
        return await original(c, quotas)

    monkeypatch.setattr(sweep_module, "_evaluate", conflicted)
    sweep(db)  # two conflicts, then the window commits
    assert len(tries) == 3
    tries.clear()

    async def always(c: Any, quotas: Any) -> Any:
        tries.append(1)
        raise psycopg.errors.ForeignKeyViolation("simulated")

    monkeypatch.setattr(sweep_module, "_evaluate", always)
    with pytest.raises(SweepConflictError):
        sweep(db)
    assert len(tries) == 4  # the first try and 3 retries


def test_an_owner_edit_under_the_window_rolls_it_back_and_it_retries(
    db: Database, conn: Any, account: UUID, now: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    [doc] = publish_now(conn, source(conn), [Doc("Harbor edit", now - timedelta(hours=1), BODY)])
    original, edited = sweep_module._evaluate, list[int]()

    async def edit_once(c: Any, quotas: Any) -> Any:
        await c.execute("SELECT seq FROM ingest_clock")  # the snapshot is taken
        if not edited:  # an owner's EP-11 commits a name change after it
            with psycopg.connect(db.dsn, autocommit=True) as other:
                other.execute("UPDATE monitors SET name = 'renamed', updated_at = now() WHERE monitor_id = %s",
                              [monitor])  # fmt: skip
            edited.append(1)
        return await original(c, quotas)

    monkeypatch.setattr(sweep_module, "_evaluate", edit_once)
    conflicts = METRICS.snapshot().get("monitor_window_conflicts_total", 0)
    sweep(db)  # the window's update of last_match_at met the edit (40001) and ran again
    assert METRICS.snapshot().get("monitor_window_conflicts_total", 0) == conflicts + 1
    assert docs_of(matches(conn, monitor)) == [doc]
    assert conn.execute("SELECT name, last_match_at IS NOT NULL FROM monitors WHERE monitor_id = %s",
                        [monitor]).fetchone() == ("renamed", True)  # fmt: skip


# ---- AC3: unique per (monitor, document), one per syndication group (REQ-C5-03) -----------------------------------


def test_a_20_outlet_story_gives_one_match_or_twenty(db: Database, conn: Any, account: UUID, now: datetime) -> None:
    collapsed = plant_monitor(conn, account, "harbor", retrieval="lexical")
    every = plant_monitor(conn, account, "harbor", retrieval="lexical", collapse_syndicated=False)
    copies = [publish_now(conn, source(conn, f"o{i}"), [Doc("Harbor wire story", now - timedelta(hours=1), BODY)],
                          [unit(0.3)])[0] for i in range(20)]  # fmt: skip
    group(conn, copies, copies[5])
    sweep(db)
    assert docs_of(matches(conn, collapsed)) == [copies[0]]  # the first member by ingest_seq
    assert docs_of(matches(conn, every)) == copies
    bump(conn, copies[0])  # re-embedded: a new ingest_seq; the seen-set stops a second match
    bump(conn, copies[7])  # another member of a group that already matched: the collapse stops it
    sweep(db)
    assert docs_of(matches(conn, collapsed)) == [copies[0]]
    assert len(matches(conn, every)) == 20
    [late] = publish_now(conn, source(conn, "late"), [Doc("Harbor wire story", now - timedelta(hours=1), BODY)])
    group_id = conn.execute("SELECT syndication_group_id FROM documents WHERE document_id = %s", [copies[0]])
    with conn.transaction():  # dedup's join of a later copy, with the mirror in the same transaction
        conn.execute("UPDATE documents SET syndication_group_id = %s, is_group_canonical = false "
                     "WHERE document_id = %s", [group_id.fetchone()[0], late])  # fmt: skip
        conn.execute("SELECT sync_search_rows(%s::uuid[])", [[late]])
    bump(conn, late)
    sweep(db)
    assert docs_of(matches(conn, collapsed)) == [copies[0]]  # a copy joining later is collapsed too
    assert docs_of(matches(conn, every))[-1] == late


# ---- AC4: replay, re-bump, late ingest, no secret column (REQ-C1-25, REQ-A3-18) ----------------------------------


def test_a_replayed_evaluation_adds_nothing_and_a_late_match_is_made_once(
    db: Database, conn: Any, account: UUID, now: datetime
) -> None:
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    o = source(conn)
    old = publish_now(conn, o, [Doc(f"Harbor {i}", now - timedelta(hours=3), BODY) for i in range(3)])
    sweep(db)
    first = matches(conn, monitor)
    conn.execute("UPDATE instance_state SET value = '0' WHERE key = 'monitor_eval_through'")  # a replay from 0
    sweep(db)
    assert matches(conn, monitor) == first
    bump(conn, old[0])  # an old, re-bumped document
    [late] = publish_now(conn, o, [Doc("Harbor late", now - timedelta(days=2), BODY)])  # ingested late
    sweep(db)
    sweep(db)
    assert docs_of(matches(conn, monitor)) == [*old, late]  # the late one once; the re-bumped one not again


def test_no_secret_column_exists(db: Database, conn: Any) -> None:
    columns = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name IN ('monitors', 'monitor_matches', 'webhook_deliveries', 'instance_state') "
        "AND column_name LIKE '%%secret%%' ORDER BY 1, 2"
    ).fetchall()
    assert columns == [("monitors", "prev_secret_valid_until"), ("monitors", "secret_prefix"),
                       ("monitors", "secret_version")]  # fmt: skip  # the version, a prefix and a time: no secret


# ---- the kind-H rows of M4a.1: the cap, no Voyage call, no match in a suspended time -----------------------------


def test_a_broad_monitor_stops_at_the_daily_cap(db: Database, conn: Any, account: UUID, now: datetime) -> None:
    """D-M4a.1-1 (REQ-C5-04): 205 matches in one UTC day keep 200, in arrival order, and count 5 dropped."""
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    ids = publish_now(conn, source(conn), [Doc(f"Harbor {i}", now - timedelta(hours=1), BODY) for i in range(205)])
    sweep(db)
    assert docs_of(matches(conn, monitor)) == ids[:200]
    row = conn.execute("SELECT day_match_date = (now() AT TIME ZONE 'UTC')::date, day_match_count, "
                       "day_matches_dropped FROM monitors WHERE monitor_id = %s", [monitor]).fetchone()  # fmt: skip
    assert row == (True, 200, 5)
    more = publish_now(conn, source(conn), [Doc("Harbor more", now - timedelta(hours=1), BODY)])
    sweep(db)
    assert more[0] not in docs_of(matches(conn, monitor))
    assert conn.execute("SELECT day_matches_dropped FROM monitors WHERE monitor_id = %s",
                        [monitor]).fetchone() == (6,)  # fmt: skip


def test_the_cap_is_configured_per_plan(db: Database, conn: Any, account: UUID, now: datetime, tmp_path: Any) -> None:
    monitor = plant_monitor(conn, account, "harbor", retrieval="lexical")
    publish_now(conn, source(conn), [Doc(f"Harbor {i}", now - timedelta(hours=1), BODY) for i in range(12)])
    sweep(db, quotas_with(tmp_path, monitor_matches_daily=10))
    assert len(matches(conn, monitor)) == 10
    counters = conn.execute("SELECT day_match_date, day_match_count, day_matches_dropped FROM monitors "
                            "WHERE monitor_id = %s", [monitor]).fetchone()  # fmt: skip
    assert caps.DayCounters(*counters).dropped == 2


def test_the_sweep_makes_no_voyage_call(db: Database, conn: Any, account: UUID, now: datetime,
                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """D-M4a.1-2 (REQ-C5-07, I-4): an evaluation over semantic, hybrid and lexical monitors calls no Voyage client."""
    from es.monitors import embedding
    from es.vendors import voyage

    calls: list[str] = []

    def refuse(*_: Any, **__: Any) -> Any:
        calls.append("voyage")
        raise AssertionError("the sweep built a Voyage client")

    monkeypatch.setattr(voyage, "voyage_client", refuse)
    monkeypatch.setattr(embedding, "embed_monitor_query", refuse)
    monkeypatch.setattr(httpx.Client, "send", refuse)  # and no HTTP request of any client, however it was built
    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    set_theta(conn, 0.5)
    for mode in ("lexical", "hybrid", "semantic"):
        plant_monitor(conn, account, "harbor", retrieval=mode, query_embedding=unit(1.0))
    plant_monitor(conn, account, "harbor", retrieval="hybrid")  # pending: no stored vector, nothing fetched
    publish_now(conn, source(conn), [Doc("Harbor quay", now - timedelta(hours=1), BODY)], [unit(0.9)])
    sweep(db)
    assert calls == [] and conn.execute("SELECT count(*) FROM monitor_matches").fetchone()[0] == 4


def test_no_document_of_a_suspended_time_is_matched(db: Database, conn: Any, account: UUID, now: datetime) -> None:
    """D-M4a.1-3 (REQ-C5-08): documents ingested while a monitor was paused or its account suspended never match after
    the resume or the unsuspension, whether or not a sweep ran in between; later ones do."""
    o, hour = source(conn), now - timedelta(hours=1)
    paused = plant_monitor(conn, account, "harbor", retrieval="lexical")
    held = plant_monitor(conn, account, "harbor", retrieval="lexical")
    failing = plant_monitor(conn, account, "harbor", retrieval="lexical", status="suspended",
                            status_reason="webhook_failing")  # fmt: skip

    async def in_tx(step: Any, *args: Any) -> None:
        async with await psycopg.AsyncConnection.connect(as_worker(db.dsn), autocommit=True) as c, c.transaction():
            await step(c, *args)

    async def suspend(c: Any, who: UUID) -> None:
        await c.execute("UPDATE accounts SET status = 'suspended' WHERE account_id = %s", [who])
        await lifecycle.account_suspended(c, who)

    async def unsuspend(c: Any, who: UUID) -> None:
        await c.execute("UPDATE accounts SET status = 'active' WHERE account_id = %s", [who])
        await lifecycle.account_unsuspended(c, who)

    sweep(db)
    through = lifecycle.EVAL_THROUGH
    pause = f"UPDATE monitors SET status = 'paused', watch_from = greatest(watch_from, {through}) WHERE monitor_id = %s"  # noqa: S608
    conn.execute(pause, [paused])
    run(in_tx(suspend, account))
    during = publish_now(conn, o, [Doc(f"Harbor during {i}", hour, BODY) for i in range(3)])
    sweep(db)  # evaluates nothing of the account: both are held
    assert all(matches(conn, m) == [] for m in (paused, held, failing))
    more = publish_now(conn, o, [Doc("Harbor during, not swept", hour, BODY)])
    run(in_tx(unsuspend, account))
    conn.execute(f"UPDATE monitors SET status = 'active', watch_from = {lifecycle.CLOCK} "  # noqa: S608
                 "WHERE monitor_id = %s", [paused])  # fmt: skip  # EP-11's resume
    after = publish_now(conn, o, [Doc("Harbor after", hour, BODY)])
    sweep(db)
    for monitor in (paused, held, failing):
        assert docs_of(matches(conn, monitor)) == after, monitor
        assert not set(during + more) & set(docs_of(matches(conn, monitor)))


# ---- AC6: θ unset (REQ-C5-06) -----------------------------------------------------------------------------------


def test_with_theta_unset_hybrid_matches_on_the_head_alone(db: Database, conn: Any, account: UUID,
                                                           now: datetime) -> None:  # fmt: skip
    set_theta(conn, None)
    hybrid = plant_monitor(conn, account, "harbor", query_embedding=unit(1.0))
    head, close = publish_now(conn, source(conn), [Doc("Harbor head", now - timedelta(hours=1), BODY),
                                                   Doc("Ocean liner", now - timedelta(hours=1), BODY)],
                              [unit(0.1), unit(0.99)])  # fmt: skip
    sweep(db)
    assert docs_of(matches(conn, hybrid)) == [head]  # the cosine of 0.99 matches nothing while the leg is off
    assert close not in docs_of(matches(conn, hybrid))
