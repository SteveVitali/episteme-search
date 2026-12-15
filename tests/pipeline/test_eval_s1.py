"""S1's tools on Postgres and the loopback archive (spec Part 10 §10.6; REQ-D3-01, served; I-4; M1.8b AC-1, AC-4).

``es-eval s1 create`` makes a fresh evaluation database and a rerun changes nothing, an opt-out date written between
the runs included; ``s1 build`` refuses before any read of the archive while the date is unset (FakeVoyage sees no
call); with the date, the product's ingest and embed stage build S1 from the synthetic WARC files at the pinned
versions, inside the evaluation window (the fixtures are dated 2026-01, not aged); the manifest is text-free; a
re-materialization by ranged reads reproduces the ``url_key`` set and the body hashes, and a changed hash is caught.
Synthetic pages (I-6); no network, no real client.
"""

from __future__ import annotations

import functools
import json
import subprocess
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from es_eval import cli, s1
from es_eval.s1 import NotEvaluationDatabaseError, OptOutUnsetError, Pins, S1BuildError

from es.clock import FakeClock
from es.ingest import embed
from es.ingest.embed import EmbedStage
from es.ops.copy_cache import CopyCache
from es.ops.policy import set_policy
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.extraction import EXTRACTION_VID
from es.worker import queue
from tests.db.jobs import connect
from tests.fakes.voyage import FakeVoyage
from tests.lint.evaluation import TEXT_FIELDS
from tests.support.database import Database, PgServer, migration_lock
from tests.support.fixture_server import FixtureServer
from tests.support.pipeline import in_process_extract, load_fixture_registry, run, test_pipeline
from tests.support.warcgen import FIXTURES, PIPELINE_FILES

FIRST_DAY = date(2026, 1, 12)  # synthetic: S1's 21 days end with the fixtures' last capture day (W 2026-02-02)
COMMIT = "0" * 40
PINS = Pins(COMMIT, EXTRACTION_VID, 1, 1)
OPT_OUT = "2026-01-05T00:00:00Z"  # synthetic: the test's stand-in for the operator's H3 record


@pytest.fixture
def eval_dsn(pg_server: PgServer, pg_template: str) -> Iterator[str]:
    """A database name nothing has created yet; dropped after the test. ``s1.create`` migrates it, so the test holds the
    migration lock (taken once ``pg_template`` is ready)."""
    name = f"es_eval_s1_{uuid.uuid4().hex[:12]}"
    with migration_lock(pg_server):
        yield pg_server.dsn_for(name)
    with pg_server.connect() as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _state(dsn: str) -> dict[str, Any]:
    with psycopg.connect(dsn) as conn:
        return {
            "policy": conn.execute(
                "SELECT key, value::text, changed_at, changed_by FROM policy_config ORDER BY key"
            ).fetchall(),
            "migrations": conn.execute("SELECT version, checksum, applied_at FROM schema_migrations").fetchall(),
            "window": conn.execute(
                "SELECT xmin::text, prosrc, obj_description(oid, 'pg_proc') FROM pg_proc "
                "WHERE proname = 'search_window'"
            ).fetchall(),
            "spaces": conn.execute("SELECT * FROM embedding_spaces ORDER BY space_id").fetchall(),
        }


async def _record_opt_out(dsn: str) -> None:
    async with await connect(dsn) as conn:
        await set_policy(conn, "voyage_training_opt_out_at", OPT_OUT, actor="operator", reason="H3 (test)",
                         clock=FakeClock(datetime(2026, 1, 6, tzinfo=UTC)))  # fmt: skip


# ---- AC-1: create -------------------------------------------------------------------------------------------------


def test_create_makes_migrates_seeds_and_stops_and_a_rerun_changes_nothing(eval_dsn: str) -> None:
    lines = s1.create(eval_dsn, FIRST_DAY)
    assert lines[0].endswith(": created") and any(line.startswith("migrate: applied 0001, 0002") for line in lines)
    assert any("voyage_training_opt_out_at unset" in line and "HUMAN-H3" in line for line in lines)
    first = _state(eval_dsn)
    assert "voyage_training_opt_out_at" not in {row[0] for row in first["policy"]}
    assert first["window"][0][2] == f"{s1.MARK} W=2026-02-02T00:00:00Z"

    run(_record_opt_out(eval_dsn))  # HUMAN-H3, through M1.3's audited command, between the runs
    written = _state(eval_dsn)
    again = s1.create(eval_dsn, FIRST_DAY)
    assert again[0].endswith(": exists") and any("already in place" in line for line in again)
    assert any("voyage_training_opt_out_at recorded (2026-01-05T00:00:00Z)" in line for line in again)
    assert _state(eval_dsn) == written  # byte for byte: no key reset, no migration, the window untouched
    assert next(row for row in written["policy"] if row[0] == "voyage_training_opt_out_at")[1] == f'"{OPT_OUT}"'


def test_the_create_command_prints_its_steps_and_stops(eval_dsn: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["s1", "create", "--dsn", eval_dsn, "--first-day", FIRST_DAY.isoformat()]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("s1 create: ") and out[0].endswith(": created")
    assert out[-1].startswith("s1 create: stopped: S1 days 2026-01-12 to 2026-02-01")
    assert any("HUMAN-H3" in line and "es-admin policy set" in line for line in out)


def test_the_evaluation_window_is_the_window_as_of_w(eval_dsn: str) -> None:
    s1.create(eval_dsn, FIRST_DAY)
    with psycopg.connect(eval_dsn) as conn:
        start = conn.execute("SELECT now() - search_window()").fetchone()
        assert start is not None and start[0] == datetime(2026, 2, 2, tzinfo=UTC) - timedelta(days=90)
        assert s1.evaluation_w(conn) == datetime(2026, 2, 2, tzinfo=UTC)


def test_create_refuses_a_product_database_and_another_range(db: Database, eval_dsn: str) -> None:
    with pytest.raises(NotEvaluationDatabaseError, match="no evaluation database"):
        s1.create(db.dsn, FIRST_DAY)
    with db.connect() as conn:  # the product's function is untouched
        assert conn.execute("SELECT obj_description('search_window()'::regprocedure)").fetchone() == (None,)
        with pytest.raises(NotEvaluationDatabaseError):
            s1.evaluation_w(conn)
    s1.create(eval_dsn, FIRST_DAY)
    with pytest.raises(NotEvaluationDatabaseError, match="not 2026-02-03"):
        s1.create(eval_dsn, FIRST_DAY + timedelta(days=1))


# ---- AC-1, AC-4: build, manifest, re-materialization -------------------------------------------------------------


def _serve(archive: FixtureServer) -> list[str]:
    for name, path in PIPELINE_FILES.items():
        archive.put(path, (FIXTURES / "warc" / name).read_bytes())
    return sorted(PIPELINE_FILES.values())


def _build(dsn: str, client: CcNewsClient, fake: FakeVoyage, tmp_path: Path, pins: Pins = PINS) -> s1.BuildResult:
    return s1.build(
        dsn, _serve_paths, pins, commit=COMMIT, client=client, extract=in_process_extract, pipeline=test_pipeline,
        voyage=lambda _gate: fake, digests=tmp_path / "digests.jsonl",
    )  # fmt: skip


_serve_paths = sorted(PIPELINE_FILES.values())


def _created(dsn: str) -> None:
    s1.create(dsn, FIRST_DAY)

    async def registry() -> None:
        async with await connect(dsn) as conn:
            await load_fixture_registry(conn)

    run(registry())


def test_build_refuses_before_reading_the_archive_while_the_opt_out_is_unset(
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path
) -> None:
    _serve(archive)
    _created(eval_dsn)
    fake = FakeVoyage()
    with pytest.raises(OptOutUnsetError, match="HUMAN-H3"):
        _build(eval_dsn, client, fake, tmp_path)
    assert fake.calls == [] and archive.requests() == []
    with psycopg.connect(eval_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM ingest_files").fetchone() == (0,)


def test_build_refuses_a_database_that_is_not_s1(db: Database, client: CcNewsClient, tmp_path: Path) -> None:
    with pytest.raises(NotEvaluationDatabaseError):
        _build(db.dsn, client, FakeVoyage(), tmp_path)


@pytest.mark.parametrize(
    ("pins", "commit", "message"),
    [
        (PINS, "1" * 40, "not the pinned commit"),
        (Pins(COMMIT, EXTRACTION_VID, 2, 1), COMMIT, "registry 1, not the pinned 2"),
        (Pins(COMMIT, EXTRACTION_VID, 1, 2), COMMIT, "not the pinned space_id 2"),
        (Pins(COMMIT, "trafilatura-0.0.0", 1, 1), COMMIT, "is not the pinned trafilatura-0.0.0"),
    ],
)
def test_build_refuses_what_is_not_pinned(  # noqa: PLR0917 -- pytest fixtures
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path, pins: Pins, commit: str, message: str
) -> None:
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))
    fake = FakeVoyage()
    with pytest.raises(S1BuildError, match=message):
        s1.build(eval_dsn, _serve_paths, pins, commit=commit, client=client, extract=in_process_extract,
                 pipeline=test_pipeline, voyage=lambda _gate: fake, digests=tmp_path / "d.jsonl")  # fmt: skip
    with psycopg.connect(eval_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM documents").fetchone() == (0,)  # refused before any write
    assert fake.calls == []


def test_build_manifest_and_rematerialization_reproduce_s1(
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path
) -> None:
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))
    fake = FakeVoyage()
    result = _build(eval_dsn, client, fake, tmp_path)
    assert result.files_run == _serve_paths and result.documents > 0 and result.embed_jobs > 0
    with psycopg.connect(eval_dsn) as conn:
        states = conn.execute("SELECT DISTINCT status::text FROM documents").fetchall()
        embedded = conn.execute("SELECT count(*) FROM documents d JOIN doc_embeddings e USING (document_id)").fetchone()
        header = s1.write_manifest(conn, tmp_path / "digests.jsonl", tmp_path / "s1.jsonl", PINS)
    assert states == [("live",)] and embedded is not None and embedded[0] > 0 and fake.calls

    # A rerun skips the finished files and changes no document.
    again = _build(eval_dsn, client, FakeVoyage(), tmp_path)
    assert again.files_run == [] and again.files_skipped == _serve_paths and again.documents == result.documents

    (tmp_path / "pins.json").write_text(json.dumps(PINS.__dict__), encoding="utf-8")  # as ``s1 build`` writes it
    command = ["s1", "manifest", "--dsn", eval_dsn, "--work", str(tmp_path), "--out", str(tmp_path / "cli.jsonl")]
    assert cli.main(command) == 0
    assert (tmp_path / "cli.jsonl").read_bytes() == (tmp_path / "s1.jsonl").read_bytes()  # the same manifest

    head, rows = s1.read_manifest(tmp_path / "s1.jsonl")
    assert head == header and header["documents"] == len(rows) == result.documents
    assert (header["first_day"], header["last_day"], header["w"]) == (
        "2026-01-12",
        "2026-02-01",
        "2026-02-02T00:00:00Z",
    )
    assert (header["commit"], header["extraction_vid"], header["registry_version"], header["space_id"]) == (
        COMMIT, EXTRACTION_VID, 1, 1,
    )  # fmt: skip
    assert header["read_model_watermark"] >= len(rows)
    keys = {"url_key", "warc", "offset", "length", "payload_sha256", "outlet_id", "published_at", "group_key",
            "content_class", "ai_input", "body_sha256"}  # fmt: skip
    assert all(set(row) == keys for row in rows)
    assert not {key for row in [header, *rows] for key in row} & TEXT_FIELDS  # text-free (I-6)
    assert [row["url_key"] for row in rows] == sorted(row["url_key"] for row in rows)

    cache = CopyCache(tmp_path / "text", FakeClock(datetime.now(UTC)))
    before = len(archive.requests())
    redone = s1.rematerialize(rows, client, cache, in_process_extract, test_pipeline())
    assert redone.reproduced and redone.checked == len(rows) == redone.fetched
    reads = archive.requests()[before:]
    assert len(reads) == len(rows) and all(r.headers.get("Range", "").startswith("bytes=") for r in reads)

    planted = [dict(row) for row in rows]
    planted[0]["body_sha256"] = "0" * 64
    planted[1]["url_key"] = "altered.example/not-in-the-archive"
    caught = s1.rematerialize(planted, client, cache, in_process_extract, test_pipeline())
    assert caught.body_mismatch == [rows[0]["url_key"]] and not caught.reproduced
    assert caught.url_keys_missing == ["altered.example/not-in-the-archive"]
    assert caught.url_keys_extra == [rows[1]["url_key"]]  # the record keys as it did at build time
    assert caught.fetched == 0  # the copies are reused inside 97 days


def test_the_manifest_refuses_a_record_without_its_payload_digest(
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path
) -> None:
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))
    _build(eval_dsn, client, FakeVoyage(), tmp_path)
    digests = tmp_path / "digests.jsonl"
    lines = digests.read_text(encoding="utf-8").splitlines()
    with psycopg.connect(eval_dsn) as conn:
        first = conn.execute("SELECT origin_offset FROM documents ORDER BY url_key LIMIT 1").fetchone()
    assert first is not None
    digests.write_text("".join(f"{line}\n" for line in lines if json.loads(line)[1] != first[0]), encoding="utf-8")
    with psycopg.connect(eval_dsn) as conn, pytest.raises(S1BuildError, match="no payload digest"):
        s1.write_manifest(conn, digests, tmp_path / "s1.jsonl", PINS)


def test_build_refuses_an_incomplete_or_foreign_s1(
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path
) -> None:
    """The build ends by proving S1 whole: every ingest and embed job succeeded, one extraction_vid throughout."""
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))
    _build(eval_dsn, client, FakeVoyage(), tmp_path)
    with psycopg.connect(eval_dsn) as conn:
        conn.execute(
            "UPDATE jobs SET state = 'dead' WHERE job_id = (SELECT min(job_id) FROM jobs WHERE kind = 'embed')"
        )
    with pytest.raises(S1BuildError, match="1 ingest or embed job"):
        _build(eval_dsn, client, FakeVoyage(), tmp_path)
    with psycopg.connect(eval_dsn) as conn:
        conn.execute("UPDATE jobs SET state = 'succeeded' WHERE kind = 'embed'")
    _build(eval_dsn, client, FakeVoyage(), tmp_path)  # whole again
    with pytest.raises(S1BuildError, match="documents carry extraction_vid"):
        _build(eval_dsn, client, FakeVoyage(), tmp_path, Pins(COMMIT, "extract-other", 1, 1))


def test_the_small_refusals(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="names its database"):
        s1.create("postgresql://es_owner@127.0.0.1:1/", FIRST_DAY)
    (tmp_path / "x.jsonl").write_text('{"kind": "header", "schema": "other"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="not an S1 manifest"):
        s1.read_manifest(tmp_path / "x.jsonl")
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for step in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "s1"]):
        subprocess.run([*git, *step], check=True)
    assert len(s1.current_commit(repo)) == 40
    (repo / "tracked").write_text("a", encoding="utf-8")
    subprocess.run([*git, "add", "tracked"], check=True)
    with pytest.raises(S1BuildError, match="modified tracked files"):
        s1.current_commit(repo)


def test_build_checks_the_opt_out_again_before_the_first_embed(
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path
) -> None:
    """An opt-out withdrawn while the ingest runs stops the build before any embed (I-4)."""
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))

    def withdrawing(batch: Any) -> Any:
        with psycopg.connect(eval_dsn, autocommit=True) as conn:
            conn.execute("DELETE FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
        return in_process_extract(batch)

    fake = FakeVoyage()
    with pytest.raises(OptOutUnsetError, match="HUMAN-H3"):
        s1.build(eval_dsn, _serve_paths, PINS, commit=COMMIT, client=client, extract=withdrawing,
                 pipeline=test_pipeline, voyage=lambda _gate: fake, digests=tmp_path / "d.jsonl")  # fmt: skip
    assert fake.calls == []


def test_a_retryable_failure_stops_the_build_and_a_rerun_resumes(
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Voyage outage queues the embed job again (the worker's rule); the rerun releases its backoff and finishes."""

    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(s1, "EmbedStage", functools.partial(EmbedStage, sleep=no_wait))  # §4.12's retries, unslept
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))
    failing = FakeVoyage()
    failing.fail_next(*["5xx"] * 20)
    with pytest.raises(S1BuildError, match=r"embed job .* \(queued\).*rerun `es-eval s1 build` to resume"):
        _build(eval_dsn, client, failing, tmp_path)
    with psycopg.connect(eval_dsn) as conn:
        assert conn.execute("SELECT state::text FROM jobs WHERE kind = 'embed' AND attempts > 0").fetchall() == [
            ("queued",)
        ]
    resumed = _build(eval_dsn, client, FakeVoyage(), tmp_path)
    assert resumed.files_run == [] and resumed.embed_jobs >= 1 and resumed.documents > 0


def test_a_create_interrupted_before_its_window_is_finished_by_a_rerun(
    eval_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The database is marked when it is created, so a rerun can finish a create that stopped after migrating."""
    install = s1._install_window

    def interrupted(_conn: Any, _w: Any) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(s1, "_install_window", interrupted)
    with pytest.raises(KeyboardInterrupt):
        s1.create(eval_dsn, FIRST_DAY)
    monkeypatch.setattr(s1, "_install_window", install)
    with pytest.raises(NotEvaluationDatabaseError, match="is no evaluation database"):
        s1.create(eval_dsn, FIRST_DAY + timedelta(days=1))  # marked for another range: still refused
    lines = s1.create(eval_dsn, FIRST_DAY)
    assert any(line.startswith("window: search_window() replaced") for line in lines)


# ---- M1.9a: `s1 repair`, the manifest's repair record, the change counts (ADR-031) -----------------------------


def _build_with_the_defect(
    dsn: str, client: CcNewsClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, batches: int = 1
) -> int:
    """S1 built as pass 1 was: the first ``batches`` embed batches are dropped, as the pre-ADR-031 ``enqueue_embed``
    dropped a batch whose key a live job held. Returns how many documents it left pending in no job."""
    from es.ingest import write
    from es.worker.queue import enqueue_embed as real

    dropped: list[Any] = []
    drops = [batches]

    async def drop_first(conn: Any, ids: Any, **kw: Any) -> Any:
        if drops[0] > 0:
            drops[0] -= 1
            dropped.extend(ids)
            return queue.EmbedEnqueue(None, None, tuple(str(i) for i in ids))  # nothing placed: the defect
        return await real(conn, ids, **kw)

    monkeypatch.setattr(write, "enqueue_embed", drop_first)
    _build(dsn, client, FakeVoyage(), tmp_path)
    monkeypatch.setattr(write, "enqueue_embed", real)
    return len(dropped)


def _repair(dsn: str, fake: FakeVoyage, tmp_path: Path, cap: float = s1.REPAIR_MAX_USD) -> s1.RepairResult:
    return s1.repair(dsn, voyage=lambda _gate: fake, commit="f" * 40, work=tmp_path, cap_usd=cap,
                     at=lambda: "2026-02-03T00:00:00Z")  # fmt: skip


def _halt_and_resume_under_one_cap(  # noqa: PLR0917 -- the test's state, passed through
    dsn: str, fake: FakeVoyage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, projected: float, orphans: int
) -> int:
    """A halt after some requests (one document a request), then a resume under the same cap: the cap counts the
    first run's spend too, so the resume stops at once. Returns the calls sent."""
    with psycopg.connect(dsn) as conn:  # the earlier halted run's job holds the orphans; a rerun drains it
        halted = s1.plan_repair(conn)
    assert (halted.orphans, halted.others, halted.held) == (0, 0, orphans)
    monkeypatch.setattr(embed, "MAX_REQUEST_DOCUMENTS", 1)
    cap = projected * s1.ESTIMATE_MARGIN / 2
    with pytest.raises(S1BuildError, match="would take the repair past"):
        _repair(dsn, fake, tmp_path, cap=cap)
    first = len(fake.calls_to("embed"))
    assert 1 <= first < orphans and (tmp_path / s1.REPAIR_PROGRESS).exists()
    with pytest.raises(S1BuildError, match="would take the repair past"):
        _repair(dsn, fake, tmp_path, cap=cap)
    assert len(fake.calls_to("embed")) == first  # nothing more sent: the first run's spend already counts
    started = datetime.fromisoformat(json.loads((tmp_path / s1.REPAIR_PROGRESS).read_text())["started"])
    with psycopg.connect(dsn) as conn:
        spent = conn.execute("SELECT sum(coalesce(settled_micro_usd, reserved_micro_usd)) FROM spend_calls "
                             "WHERE feature = 'embed_documents' AND created_at >= %s",
                             [started]).fetchone()  # fmt: skip
    assert spent is not None and int(spent[0]) <= round(cap * 1e6)
    monkeypatch.setattr(embed, "MAX_REQUEST_DOCUMENTS", 128)
    return first


def test_repair_embeds_the_orphans_and_a_rerun_calls_nothing(  # noqa: PLR0917 -- pytest fixtures
    eval_dsn: str,
    archive: FixtureServer,
    client: CcNewsClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))
    orphans = _build_with_the_defect(eval_dsn, client, tmp_path, monkeypatch, batches=1_000)  # every batch dropped
    assert orphans > 1
    with psycopg.connect(eval_dsn) as conn:
        before = s1.write_manifest(conn, tmp_path / "digests.jsonl", tmp_path / "before.jsonl", PINS)
        plan = s1.plan_repair(conn)
    assert (plan.orphans, plan.others, plan.held) == (orphans, 0, 0) and plan.tokens > 0 and plan.usd > 0
    assert cli.main(["s1", "repair", "--dsn", eval_dsn, "--fix-commit", "HEAD", "--plan"]) == 0
    assert f"s1 repair: {orphans} orphan(s), 0 other document(s)" in capsys.readouterr().out

    fake = FakeVoyage()
    with pytest.raises(S1BuildError, match="is over"):  # a projection over the cap: refused before any call
        cli.main(["s1", "repair", "--dsn", eval_dsn, "--fix-commit", "HEAD", "--max-usd", "1e-9"])
    with pytest.raises(S1BuildError, match="would take the repair past"):  # the cap: stopped before the request
        _repair(eval_dsn, fake, tmp_path, cap=1e-9)
    assert fake.calls == [] and not (tmp_path / s1.REPAIR_FILE).exists()
    first = _halt_and_resume_under_one_cap(eval_dsn, fake, tmp_path, monkeypatch, plan.usd, orphans)

    done = _repair(eval_dsn, fake, tmp_path)
    assert (done.orphans, done.embedded, done.failed) == (orphans, orphans, 0)  # the halted runs' documents counted
    assert done.calls == len(fake.calls_to("embed")) > first and done.tokens == sum(fake.token_counts)
    assert done.usd > 0 and not (tmp_path / s1.REPAIR_PROGRESS).exists()
    with psycopg.connect(eval_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM documents WHERE status = 'pending'").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM jobs WHERE kind = 'embed' AND state IN ('queued', 'running')"
                            ).fetchone() == (0,)  # fmt: skip
        spend = conn.execute("SELECT count(*) FROM spend_calls WHERE feature = 'embed_documents'").fetchone()
        assert spend is not None and spend[0] >= done.calls  # every call a spend_calls row
    record = s1.read_repair(tmp_path)
    assert record == {"commit": "f" * 40, "at": "2026-02-03T00:00:00Z", "embedded": orphans, "failed": 0}

    calls = len(fake.calls)
    again = _repair(eval_dsn, fake, tmp_path)
    assert (again.orphans, again.calls) == (0, 0) and len(fake.calls) == calls  # nothing to do, nothing called
    assert s1.read_repair(tmp_path) == record  # the record is the run's that embedded

    (tmp_path / "pins.json").write_text(json.dumps(PINS.__dict__), encoding="utf-8")
    out = tmp_path / "after.jsonl"
    assert cli.main(["s1", "manifest", "--dsn", eval_dsn, "--work", str(tmp_path), "--out", str(out)]) == 0
    header, rows = s1.read_manifest(out)
    assert header["repair"] == record and header["commit"] == COMMIT  # the ingest pin stays the build's
    assert header["documents"] == before["documents"] + orphans == len(rows)
    assert header["read_model_watermark"] > before["read_model_watermark"]
    plain = {k: v for k, v in header.items() if k != "repair"}  # a header without the record reads the same way
    out.write_text(json.dumps(plain, sort_keys=True) + "\n" + "".join(json.dumps(r, sort_keys=True) + "\n"
                                                                      for r in rows), encoding="utf-8")  # fmt: skip
    assert s1.read_manifest(out)[1] == rows
    _h, old_rows = s1.read_manifest(tmp_path / "before.jsonl")
    changes = s1.manifest_changes(old_rows, rows)
    assert (changes["added"], changes["removed"]) == (orphans, 0)
    assert set(changes["changed_by_field"]) <= {"group_key"}  # a repaired canonical moves only group_key
    assert cli.main(["s1", "compare", str(tmp_path / "before.jsonl"), str(out)]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == changes


def test_repair_refuses_without_the_opt_out_or_the_fix_and_with_another_document_needing_a_vector(
    eval_dsn: str, archive: FixtureServer, client: CcNewsClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _serve(archive)
    _created(eval_dsn)
    run(_record_opt_out(eval_dsn))
    _build_with_the_defect(eval_dsn, client, tmp_path, monkeypatch)
    fake = FakeVoyage()
    with psycopg.connect(eval_dsn) as conn:  # a pending document whose job is dead: not an orphan, stop and ask
        conn.execute("INSERT INTO jobs (kind, natural_key, state, payload) SELECT 'embed', 'embed:planted:0', 'dead', "
                     "jsonb_build_object('document_ids', jsonb_build_array(document_id::text)) FROM documents "
                     "WHERE status = 'pending' ORDER BY document_id LIMIT 1")  # fmt: skip
    with pytest.raises(S1BuildError, match="1 other document"):
        _repair(eval_dsn, fake, tmp_path)
    with psycopg.connect(eval_dsn) as conn:
        conn.execute("DELETE FROM jobs WHERE natural_key = 'embed:planted:0'")
        conn.execute("DELETE FROM policy_config WHERE key = 'voyage_training_opt_out_at'")
    with pytest.raises(OptOutUnsetError):
        _repair(eval_dsn, fake, tmp_path)
    assert fake.calls == []

    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    steps = [["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "fix"], ["branch", "fix"],
             ["checkout", "-q", "--orphan", "other"], ["commit", "-q", "--allow-empty", "-m", "elsewhere"]]  # fmt: skip
    for step in steps:
        subprocess.run([*git, *step], check=True)
    fix = subprocess.run([*git, "rev-parse", "fix"], check=True, capture_output=True, text=True).stdout.strip()
    with pytest.raises(S1BuildError, match="not an ancestor of HEAD"):
        s1.require_fix(repo, fix)
    subprocess.run([*git, "checkout", "-q", "fix"], check=True)
    assert s1.require_fix(repo, fix) == fix
