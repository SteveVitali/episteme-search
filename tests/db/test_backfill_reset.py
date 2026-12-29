"""``es-admin backfill reset`` (M4c.10b; spec Part 04 §4.14 "Reset", Part 03 §3.11.3 step 4, §3.4's lock order, §3.8;
Q-110; ADR-088): its selection, its exclusions, the window split, its effect on each file and job, the audit rows, the
dry run, the lock order and the timeout, and its repeat. The command runs through ``admin.main`` as ``es_api``; the
states are written and read as the owner. File names are CC-NEWS-shaped and dated relative to the database's
``now()`` (rows are aged, the clock is not moved)."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from es.ingest import rights
from es.ingest.rights import RIGHTS_COMPONENT
from es.ops import admin
from es.registry import loader
from tests.db.rights_rows import store_document
from tests.db.test_es_admin_commands import as_api, es_admin
from tests.support.database import Database
from tests.support.registry import fixture_registry
from tests.support.search import scalar

type Conn = psycopg.Connection[Any]

WINDOW_DAYS = 30
ERROR = "es.sources.ccnews.adapter.RegistryMissingError:registry_missing"


def _path(at: datetime, n: int) -> str:
    return f"crawl-data/CC-NEWS/{at:%Y/%m}/CC-NEWS-{at:%Y%m%d%H%M%S}-{n:05d}.warc.gz"


class World:
    """A clone with the test registry loaded (as ``es_api``) and a 30-day window; ``file`` writes one file and its
    job as the owner. ``before`` files were read before the registry's ``loaded_at``, the others at it."""

    def __init__(self, db: Database, conn: Conn) -> None:
        self.db, self.conn = db, conn
        conn.execute("UPDATE policy_config SET value = %s WHERE key = 'window_days'", [json.dumps(WINDOW_DAYS)])
        as_api(db, lambda aconn: loader.load_registry(aconn, fixture_registry(), actor="test"))
        self.loaded_at: datetime = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions")
        self.now: datetime = scalar(conn, "SELECT now()").astimezone(UTC).replace(microsecond=0)
        self.start = self.now - timedelta(days=WINDOW_DAYS)
        self._n = 0

    def file(
        self, state: str, *, age: timedelta = timedelta(days=1), before: bool = False, job: str | None = None,
        live: bool = False, error: str | None = None, priority: int = 100, document: bool = False,
    ) -> str:  # fmt: skip
        self._n += 1
        path = _path(self.now - age, self._n)
        started = None if state == "listed" else self.loaded_at - timedelta(hours=1) if before else self.loaded_at
        file_id = scalar(
            self.conn,
            "INSERT INTO ingest_files (adapter_id, path, state, started_at, finished_at, resume_offset, counters, "
            "etag, size_bytes) VALUES (1, %s, %s, %s, CASE WHEN %s IN ('done', 'failed') THEN now() END, %s, %s, %s, "
            "%s) RETURNING file_id",
            [path, state, started, state, 0 if state == "listed" else 4096,
             json.dumps({} if state == "listed" else {"captures": 7, "unlisted": 7}),
             None if state == "listed" else '"e1"', None if state == "listed" else 9000],
        )  # fmt: skip
        if job is not None:
            lease = "5 minutes" if live else "-1 minute"
            self.conn.execute(
                "INSERT INTO jobs (kind, natural_key, state, priority, payload, generation, attempts, lease_owner, "
                "lease_expires_at, last_error, finished_at) VALUES ('ingest_file', %s, %s, %s, %s, 3, 2, "
                "CASE WHEN %s = 'running' THEN 'w-1' END, CASE WHEN %s = 'running' THEN now() + %s::interval END, "
                "%s, "
                "CASE WHEN %s IN ('succeeded', 'failed', 'dead', 'cancelled') THEN now() END)",
                [path, job, priority,
                 json.dumps({"file_id": file_id, "path": path, "counted_through": 4096, "counted_etag": '"e1"'}),
                 job, job, lease, error, job],
            )  # fmt: skip
        if document:
            self.document(file_id, path)
        return path

    def document(self, file_id: int, path: str) -> None:
        vid = scalar(self.conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
        outlet = fixture_registry().by_domain()["gazette.example"].outlet_rights(1, self.loaded_at)
        record = rights.resolve(outlet, [], rights_vid=vid)
        doc = store_document(self.conn, "gazette.example", record, f"d{file_id}", summary=False)
        self.conn.execute("UPDATE documents SET origin_file_id = %s, origin_offset = 100, origin_length = 50 "
                          "WHERE document_id = %s", [file_id, doc])  # fmt: skip

    def snapshot(self) -> list[Any]:
        return [
            self.conn.execute("SELECT * FROM ingest_files ORDER BY file_id").fetchall(),
            self.conn.execute("SELECT * FROM jobs ORDER BY job_id").fetchall(),
            self.conn.execute("SELECT * FROM audit_log ORDER BY audit_id").fetchall(),
        ]


@pytest.fixture
def world(db: Database, conn: Conn) -> World:
    return World(db, conn)


def _dry_run(world: World, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> dict[str, str]:
    capfd.readouterr()
    assert es_admin(world.db, monkeypatch, "backfill", "reset", "--dry-run") == 0
    lines = capfd.readouterr().out.splitlines()
    return {line.split("  ")[0]: line.split("  ", 1)[1] for line in lines[:-1]} | {"totals": lines[-1]}


def test_each_clause_selects_and_each_exclusion_holds_in_a_dry_run_that_writes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    w = world
    selected = {
        w.file("done", before=True, job="succeeded", document=True): "done  before the registry (succeeded)  requeue",
        w.file("done", job="succeeded"): "done  no stored document (succeeded)  requeue",
        w.file("failed", job="failed"): "failed  no stored document (failed)  requeue",
        w.file("processing", before=True, job="running"):
            "processing  before the registry (running)  requeue",  # a stopped worker's expired lease
        w.file("listed", job="failed", error=ERROR):
            "listed  listed without a live job (failed registry_missing)  requeue",
        w.file("listed", job="dead"): "listed  listed without a live job (dead)  requeue",
        w.file("listed"): "listed  listed without a live job (no job)  requeue",  # purged, or a restored copy's row
        w.file("processing", before=True, job="running", live=True):
            "processing  before the registry (running)  in flight, not reset",
    }  # fmt: skip
    left = [
        w.file("skipped", job="cancelled"),
        w.file("listed", job="queued"),
        w.file("done", job="cancelled"),  # an operator's act
        w.file("done", job="succeeded", document=True),  # read after the first load, and stored a document
        w.file("listed", job="running"),  # claimed, nothing committed: the reaper's (§3.8)
    ]
    odd = "crawl-data/CC-NEWS/odd.warc.gz"  # no name time: never selected, and it does not abort the reset
    w.conn.execute("INSERT INTO ingest_files (adapter_id, path, state, started_at) VALUES (1, %s, 'done', %s)",
                   [odd, w.loaded_at - timedelta(hours=1)])  # fmt: skip
    left.append(odd)
    before = w.snapshot()
    found = _dry_run(w, monkeypatch, capfd)
    totals = found.pop("totals")
    assert found == selected and not set(found) & set(left)
    assert totals == ("reset 7 files (before the registry 2, no stored document 2, listed without a live job 3); "
                      "0 outside the window skipped; 1 in flight left")  # fmt: skip
    assert w.snapshot() == before


def test_outside_the_window_an_unfinished_candidate_is_skipped_and_its_job_cancelled_a_finished_one_is_left(
    world: World, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    w = world
    just_inside = w.file("listed", job="failed", error=ERROR, age=timedelta(days=WINDOW_DAYS) - timedelta(hours=1))
    just_outside = w.file("processing", before=True, job="queued", age=timedelta(days=WINDOW_DAYS, hours=1))
    listed_outside = w.file("listed", age=timedelta(days=WINDOW_DAYS + 5))
    done_outside = w.file("done", job="succeeded", age=timedelta(days=WINDOW_DAYS + 5))
    in_flight = w.file("processing", before=True, job="running", live=True)
    untouched = w.conn.execute("SELECT * FROM ingest_files WHERE path = ANY (%s) ORDER BY file_id",
                               [[done_outside, in_flight]]).fetchall()  # fmt: skip
    leased = w.conn.execute("SELECT * FROM jobs WHERE natural_key = %s", [in_flight]).fetchall()
    capfd.readouterr()
    assert es_admin(w.db, monkeypatch, "backfill", "reset", "--reason", "registry loaded") == 0
    assert "reset 1 files (before the registry 0, no stored document 0, listed without a live job 1); 2 outside the " \
           "window skipped; 1 in flight left" in capfd.readouterr().err  # fmt: skip
    states = dict(w.conn.execute("SELECT path, state::text || ':' || coalesce(state_reason, '') FROM ingest_files"))
    assert states[just_inside] == "listed:"
    assert states[just_outside] == states[listed_outside] == "skipped:before_window"
    jobs = dict(w.conn.execute("SELECT natural_key, state::text FROM jobs").fetchall())
    assert jobs[just_inside] == "queued" and jobs[just_outside] == "cancelled" and listed_outside not in jobs
    assert w.conn.execute("SELECT * FROM ingest_files WHERE path = ANY (%s) ORDER BY file_id",
                          [[done_outside, in_flight]]).fetchall() == untouched  # fmt: skip
    assert w.conn.execute("SELECT * FROM jobs WHERE natural_key = %s", [in_flight]).fetchall() == leased
    audit = w.conn.execute("SELECT object_id, new_value FROM audit_log WHERE action = 'backfill_reset'").fetchall()
    skipped = {path: new for path, new in audit if new["state"] == "skipped"}
    assert set(skipped) == {just_outside, listed_outside} and in_flight not in {path for path, _ in audit}
    assert skipped[just_outside]["cancelled_job"] is not None and skipped[listed_outside]["cancelled_job"] is None
    assert {new["state_reason"] for new in skipped.values()} == {"before_window"}


def test_each_requeued_file_and_job_start_afresh_with_listed_at_and_priority_kept_newest_first(
    world: World, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """The effect of §4.14 "Reset" on each job state it starts from: the file listed, offset 0, counters ``{}``, its
    read's columns cleared, ``listed_at`` kept (``backfill_state`` selects by it); the job queued at attempts 0 and
    generation + 1, lease and error cleared, the payload a seed writes (no counted prefix), its priority kept (a poll
    file stays at 10), ``run_after`` newest first; a missing job created at 100. One audit row per file."""
    w = world
    paths = {
        "succeeded": w.file("done", job="succeeded", age=timedelta(days=5)),
        "failed": w.file("failed", job="failed", age=timedelta(days=4)),
        "dead": w.file("processing", before=True, job="dead", age=timedelta(days=3)),
        "running": w.file("processing", before=True, job="running", age=timedelta(days=2)),
        "poll": w.file("listed", job="failed", error=ERROR, priority=10, age=timedelta(hours=3)),
        "absent": w.file("listed", age=timedelta(days=1)),
    }
    listed_at = dict(w.conn.execute("SELECT path, listed_at FROM ingest_files").fetchall())
    reason = "registry loaded 2026-12-29"
    assert es_admin(w.db, monkeypatch, "backfill", "reset", "--reason", reason) == 0
    files = w.conn.execute(
        "SELECT path, file_id, state::text, state_reason, etag, size_bytes, started_at, finished_at, resume_offset, "
        "counters, listed_at FROM ingest_files"
    ).fetchall()
    for path, _id, *cleared, offset, counters, listed in files:
        assert cleared == ["listed", None, None, None, None, None] and (offset, counters) == (0, {}), path
        assert listed == listed_at[path], path
    ids = {path: file_id for path, file_id, *_ in files}
    jobs = {r[0]: r[1:] for r in w.conn.execute(
        "SELECT natural_key, state::text, attempts, generation, lease_owner, lease_expires_at, last_error, "
        "finished_at, payload, priority, run_after FROM jobs").fetchall()}  # fmt: skip
    for name, path in paths.items():
        state, attempts, generation, owner, lease, error, finished, payload, priority, _ = jobs[path]
        assert (state, attempts, owner, lease, error, finished) == ("queued", 0, None, None, None, None), name
        assert generation == (0 if name == "absent" else 4), name  # every inserted job here starts at generation 3
        assert payload == {"file_id": ids[path], "path": path}, name
        assert priority == (10 if name == "poll" else 100), name
    by_run_after = sorted(paths.values(), key=lambda p: jobs[p][-1])
    assert by_run_after == sorted(paths.values(), key=admin.name_time, reverse=True)  # newest first
    audit = w.conn.execute("SELECT actor, object_kind, object_id, old_value, new_value FROM audit_log "
                           "WHERE action = 'backfill_reset' ORDER BY audit_id").fetchall()  # fmt: skip
    assert sorted(r[2] for r in audit) == sorted(paths.values())
    for actor, kind, path, old, new in audit:
        assert (actor, kind, new) == ("es-admin", "ingest_file", {"state": "listed", "reason": reason}), path
        assert set(old) == {"state", "resume_offset", "counters", "clause", "job_state"}, path
    old = {r[2]: r[3] for r in audit}
    assert old[paths["running"]] == {
        "state": "processing",
        "resume_offset": 4096,
        "job_state": "running",
        "counters": {"captures": 7, "unlisted": 7},
        "clause": "before the registry",
    }


def test_a_second_reset_right_after_the_first_selects_nothing_and_writes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    w = world
    w.file("done", job="succeeded")
    w.file("listed", job="failed", error=ERROR)
    w.file("processing", age=timedelta(days=WINDOW_DAYS + 2), job="queued")
    assert es_admin(w.db, monkeypatch, "backfill", "reset", "--reason", "first") == 0
    after = w.snapshot()
    capfd.readouterr()
    assert es_admin(w.db, monkeypatch, "backfill", "reset", "--reason", "again") == 0
    assert "reset: nothing selected, nothing written" in capfd.readouterr().err
    assert w.snapshot() == after


def test_reset_needs_a_reason_or_a_dry_run_and_not_both(world: World) -> None:
    for argv in (["backfill", "reset"], ["backfill", "reset", "--dry-run", "--reason", "both"]):
        with pytest.raises(SystemExit):
            admin._parser().parse_args(argv)
    with pytest.raises(admin.AdminError, match="needs --reason"):
        as_api(world.db, admin.backfill_reset)  # no reason, no dry run


def _waiting(conn: Conn, query: str) -> bool:
    return bool(scalar(conn, "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'es-admin' AND "
                       "wait_event_type = 'Lock' AND position(%s IN query) > 0", [query]))  # fmt: skip


def test_the_reset_locks_the_jobs_before_the_files(
    world: World, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """§3.4: a worker's batch takes its job's row (the fence) before its file's row. The reset takes every job row,
    then the file rows; so while a file row is held elsewhere, the reset waits on it already holding the jobs."""
    w = world
    path = w.file("done", job="succeeded")
    holder = w.db.connect(autocommit=False)
    try:
        holder.execute("SELECT FROM ingest_files WHERE path = %s FOR UPDATE", [path])
        codes: list[int] = []
        command = threading.Thread(target=lambda: codes.append(
            es_admin(w.db, monkeypatch, "backfill", "reset", "--reason", "lock order")))  # fmt: skip
        command.start()
        deadline = time.monotonic() + 2  # well inside the reset's 5 s lock wait
        while not _waiting(w.conn, "FROM ingest_files WHERE file_id = ANY") and time.monotonic() < deadline:
            time.sleep(0.02)
        assert _waiting(w.conn, "FROM ingest_files WHERE file_id = ANY"), "the reset is not waiting on the file row"
        probe = w.db.connect(autocommit=False)
        try:
            with pytest.raises(psycopg.errors.LockNotAvailable):
                probe.execute("SELECT FROM jobs WHERE natural_key = %s FOR UPDATE NOWAIT", [path])
        finally:
            probe.close()
    finally:
        holder.rollback()
        holder.close()
    command.join(10)
    assert codes == [0]
    assert scalar(w.conn, "SELECT state::text FROM ingest_files WHERE path = %s", [path]) == "listed"


def test_a_lock_wait_past_es_apis_statement_timeout_exits_1_and_writes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """A worker step holding a job row longer than ``es_api``'s 5 s ``statement_timeout`` (0003): the reset's lock
    statement is cancelled, the transaction rolls back, and the command exits 1 naming the error; it can run again."""
    w = world
    path = w.file("done", job="succeeded")
    w.file("listed", job="failed", error=ERROR)
    before = w.snapshot()
    holder = w.db.connect(autocommit=False)
    try:
        holder.execute("SELECT FROM jobs WHERE natural_key = %s FOR UPDATE", [path])
        capfd.readouterr()
        assert es_admin(w.db, monkeypatch, "backfill", "reset", "--reason", "held") == 1
        assert "canceling statement due to statement timeout" in capfd.readouterr().err
    finally:
        holder.rollback()
        holder.close()
    assert w.snapshot() == before
    assert es_admin(w.db, monkeypatch, "backfill", "reset", "--reason", "again") == 0
