"""``es-admin registry load|show``, the ``registry_missing`` guard and the backfill commands' refusals (M4c.10b; spec
Part 02 §2.4 "The operator's load", Part 04 §4.14 "Seeding", Part 08 §8.12, Part 09 §9.11's ``jobs-failed``; Q-110;
ADR-088). The commands run through ``admin.main`` as ``es_api``, the role ``es-admin`` connects as; checks read as the
owner. A malformed or loosening file reaches the command through its directory (``admin.REGISTRY_DIR``, pointed at a
temporary one holding test files); the committed CSVs are never edited."""

from __future__ import annotations

import asyncio
import csv
import io
import time
from pathlib import Path
from typing import Any

import psycopg
import pytest

from es.ops import admin
from es.registry import data
from es.sources.ccnews import adapter
from es.sources.ccnews.client import ClientDisabledError
from es.worker import queue
from es.worker.queue import PermanentJobError, error_code
from tests.db.jobs import connect
from tests.db.test_es_admin_commands import es_admin
from tests.db.test_ops_check import checker
from tests.db.test_ops_check import run as run_check
from tests.support.database import Database
from tests.support.pipeline import job, load_fixture_registry, run
from tests.support.registry import TEST_REGISTRY_PATH
from tests.support.search import scalar

type Conn = psycopg.Connection[Any]

WARC = "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260101000000-00001.warc.gz"
WRITTEN = ("outlet_registry_versions", "outlets", "audit_log", "ingest_files", "jobs", "schedules")


def _written(conn: Conn) -> dict[str, Any]:
    """What a refused command must leave as it was: each table's rows, as text, in a stable order."""
    sql = "SELECT coalesce(array_agg(x::text ORDER BY x::text), '{{}}') FROM {} x"  # WRITTEN's names only
    return {t: conn.execute(sql.format(t)).fetchone() for t in WRITTEN}


def _fixture_rows() -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(TEST_REGISTRY_PATH.read_text(encoding="utf-8"))))


def _write(directory: Path, version: int, rows: list[dict[str, str]]) -> None:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=data.COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    (directory / f"us-outlets-v{version}.csv").write_text(out.getvalue(), encoding="utf-8")


def _changed(domain: str, **values: str) -> list[dict[str, str]]:
    rows = _fixture_rows()
    for row in rows:
        if row["domain"] == domain:
            row.update(values)
    return rows


@pytest.fixture
def registry_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The command's registry directory: the test registry as version 1."""
    _write(tmp_path, 1, _fixture_rows())
    monkeypatch.setattr(admin, "REGISTRY_DIR", tmp_path)
    return tmp_path


def _err(capfd: pytest.CaptureFixture[str]) -> str:
    return capfd.readouterr().err


# ---- registry load and show (AC-1) ---------------------------------------------------------------------------------


def test_the_committed_versions_load_in_order_through_the_command_and_show_lists_both(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """Production's order (§2.4; L-9): ``registry load 1`` then ``2`` from the image's committed files, actor
    ``es-admin``, the reason as each version's note; v2 adds ``marketbeat.com`` (denylisted, out of scope, Q-31).
    The load of v1 as ``es_api`` is timed (the run ledger records it against the role's 5 s statement timeout)."""
    started = time.perf_counter()
    assert es_admin(db, monkeypatch, "registry", "load", "1", "--reason", "first load") == 0
    elapsed = time.perf_counter() - started
    assert "registry version 1: 439 inserted, 0 changed, 0 tightened" in _err(capfd)
    assert es_admin(db, monkeypatch, "registry", "load", "2", "--reason", "second load") == 0
    assert "registry version 2: 1 inserted, 0 changed, 0 tightened" in _err(capfd)
    versions = conn.execute("SELECT registry_version, row_count, note FROM outlet_registry_versions "
                            "ORDER BY 1").fetchall()  # fmt: skip
    assert versions == [(1, 439, "first load"), (2, 440, "second load")]
    assert conn.execute("SELECT in_scope, exclusion_reason IS NOT NULL FROM outlets "
                        "WHERE domain = 'marketbeat.com'").fetchall() == [(False, True)]  # fmt: skip
    loads = conn.execute("SELECT actor, object_id, new_value->>'note' FROM audit_log WHERE action = 'registry.load' "
                         "ORDER BY audit_id").fetchall()  # fmt: skip
    assert loads == [("es-admin", "1", "first load"), ("es-admin", "2", "second load")]
    assert es_admin(db, monkeypatch, "registry", "show") == 0
    out = capfd.readouterr().out
    for version in (1, 2):
        sha = data.read_registry(version).sha256.hex()[:12]
        assert f"image: version {version}  sha256 {sha}  stored" in out
    assert "stored: version 1  sha256" in out and "note: second load" in out
    print(f"registry load 1 as es_api: {elapsed:.3f} s")  # the measured time, for the run ledger (-s)


def test_a_same_sha_reload_exits_0_and_writes_no_row(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], registry_dir: Path
) -> None:
    assert es_admin(db, monkeypatch, "registry", "load", "1", "--reason", "first") == 0
    before = _written(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "registry", "load", "1", "--reason", "again") == 0
    assert "registry version 1: already loaded, nothing changed" in _err(capfd)
    assert _written(conn) == before


@pytest.mark.parametrize(
    "kind",
    ["file", "loosening", "another-sha", "older"],
    ids=["refusal-1-the-file", "refusal-2-a-loosening-row", "another-sha-under-a-stored-number", "below-the-newest"],
)
def test_each_refusal_of_the_loader_exits_1_with_its_named_message_and_writes_nothing(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], *,
    registry_dir: Path, kind: str,
) -> None:  # fmt: skip
    """§2.4's refusals stay the loader's; the command maps each ``RegistryRefusedError`` to exit 1 with ``registry
    version <n> refused: <problems>``. Nothing is written: versions, outlets and audit rows as before."""
    if kind == "file":  # a row with no explicit rights_class refuses the whole file
        _write(registry_dir, 1, _changed("gazette.example", rights_class=""))
        load, expected = "1", "registry version 1 refused: row "
        needle = "(gazette.example): no explicit rights_class"
    else:
        assert es_admin(db, monkeypatch, "registry", "load", "1", "--reason", "first") == 0
        if kind == "loosening":  # wire-desk.example is metadata_only in version 1
            _write(registry_dir, 2, _changed("wire-desk.example", rights_class="llm_input_ok"))
            load, needle = "2", "wire-desk.example: loosens metadata_only to llm_input_ok"
        elif kind == "another-sha":
            _write(registry_dir, 1, _changed("gazette.example", outlet_name="Gazette, renamed"))
            load, needle = "1", "version 1 is stored with a different SHA-256"
        else:
            _write(registry_dir, 3, _changed("gazette.example", notes="v3"))
            assert es_admin(db, monkeypatch, "registry", "load", "3", "--reason", "third") == 0
            _write(registry_dir, 2, _changed("gazette.example", notes="v2"))
            load, needle = "2", "version 2 is older than stored version 3"
        expected = f"registry version {load} refused: "
    before = _written(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "registry", "load", load, "--reason", "refused") == 1
    err = _err(capfd)
    assert expected in err and needle in err, err
    assert _written(conn) == before


def test_registry_show_names_a_committed_file_stored_with_another_sha_and_one_not_stored(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], registry_dir: Path
) -> None:
    assert es_admin(db, monkeypatch, "registry", "show") == 0
    assert "stored: none" in capfd.readouterr().out
    assert es_admin(db, monkeypatch, "registry", "load", "1", "--reason", "first") == 0
    _write(registry_dir, 1, _changed("gazette.example", outlet_name="Gazette, renamed"))
    _write(registry_dir, 2, _fixture_rows())
    before = _written(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "registry", "show") == 0
    out = capfd.readouterr().out
    assert "  stored with another SHA-256" in out.split("image: version 1")[1].splitlines()[0]
    assert out.split("image: version 2")[1].splitlines()[0].endswith("  not stored")
    assert _written(conn) == before


def test_a_version_the_image_does_not_hold_is_named_with_the_versions_it_holds(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    before = _written(conn)
    assert es_admin(db, monkeypatch, "registry", "load", "7", "--reason", "no such file") == 1
    assert "us-outlets-v7.csv is not in this release (it holds version(s) 1, 2)" in _err(capfd)
    assert _written(conn) == before


def test_a_later_version_without_version_1_beside_it_names_version_1(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Every later version is checked against version 1's in-scope set, so both files must be in the image."""
    _write(tmp_path, 2, _fixture_rows())
    monkeypatch.setattr(admin, "REGISTRY_DIR", tmp_path)
    before = _written(conn)
    assert es_admin(db, monkeypatch, "registry", "load", "2", "--reason", "no version 1") == 1
    assert "us-outlets-v1.csv is not in this release (it holds version(s) 2)" in _err(capfd)
    assert _written(conn) == before


def test_registry_load_requires_a_reason() -> None:
    with pytest.raises(SystemExit):
        admin._parser().parse_args(["registry", "load", "1"])
    with pytest.raises(SystemExit):
        admin._parser().parse_args(["registry", "load", "--reason", "no version"])


# ---- no file is read without a registry (AC-2) ---------------------------------------------------------------------


def _client_recorder(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[str]:
    built: list[str] = []

    def production_client() -> Any:
        built.append("client")
        raise ClientDisabledError("ES_CCNEWS_CONTACT_URL is not set")  # what the real one does here (test mode)

    monkeypatch.setattr(module, "production_client", production_client)
    return built


async def _handle(dsn: str, file_id: int) -> tuple[BaseException, queue.ClaimedJob]:
    """The production ``ingest_file`` handler on a claimed job of ``WARC``, as ``es_worker``; what it raised."""
    async with job(dsn, "ingest_file", WARC, {"file_id": file_id, "path": WARC}) as ctx:
        with pytest.raises(PermanentJobError) as raised:
            await adapter.ingest_file_handler()(ctx)
        async with ctx.pool.connection() as aconn:  # what the worker does with a permanent error (§3.8)
            assert await queue.fail(aconn, ctx.job, raised.value)
        return raised.value, ctx.job


def _listed_file(conn: Conn) -> int:
    return int(scalar(conn, "INSERT INTO ingest_files (adapter_id, path) VALUES (1, %s) RETURNING file_id", [WARC]))


def test_with_no_version_stored_an_ingest_file_job_fails_registry_missing_and_leaves_its_file(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """§2.4 (Q-110): the guard runs before the client is built and before ``run_unit`` reads the file's row; the job
    ends ``failed`` with ``:registry_missing``; the file's state, offset, counters and ``started_at`` are untouched;
    the failed job fires ``jobs-failed`` (ADR-088: not a configuration refusal)."""
    built = _client_recorder(monkeypatch, adapter)
    file_id = _listed_file(conn)
    before = conn.execute("SELECT * FROM ingest_files").fetchall()
    exc, claimed = run(_handle(db.dsn_as("es_worker"), file_id))
    assert isinstance(exc, adapter.RegistryMissingError) and built == []
    assert error_code(exc) == "es.sources.ccnews.adapter.RegistryMissingError:registry_missing"
    assert conn.execute("SELECT * FROM ingest_files").fetchall() == before
    assert conn.execute("SELECT state::text, last_error FROM jobs WHERE job_id = %s", [claimed.job_id]).fetchall() == [
        ("failed", error_code(exc))
    ]
    assert run_check(db, checker(db, tmp_path), lambda c: c.counts) == {"jobs-failed"}


def test_with_a_version_stored_the_handler_gets_past_the_guard_to_the_client(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = _client_recorder(monkeypatch, adapter)

    async def load() -> None:
        async with await connect(db.dsn_as("es_api")) as aconn:
            await load_fixture_registry(aconn)

    run(load())
    exc, _ = run(_handle(db.dsn_as("es_worker"), _listed_file(conn)))
    assert isinstance(exc, ClientDisabledError) and built == ["client"]


# ---- the backfill commands refuse without a registry (AC-3) --------------------------------------------------------


def test_backfill_seed_refuses_before_any_client_or_listing_and_its_message_wins_over_the_contact_url(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    built = _client_recorder(monkeypatch, admin)
    monkeypatch.setattr(admin, "fetch_listings", lambda *_a: pytest.fail("the listing was read"))
    monkeypatch.delenv("ES_CCNEWS_CONTACT_URL", raising=False)
    before = _written(conn)
    assert es_admin(db, monkeypatch, "backfill", "seed", "--reason", "launch") == 1
    err = _err(capfd)
    assert admin.NO_REGISTRY in err and "ES_CCNEWS_CONTACT_URL" not in err
    assert built == [] and _written(conn) == before


@pytest.mark.parametrize(
    "argv",
    [("backfill", "seed", "--file", WARC, "--reason", "re-read"), ("backfill", "reset", "--reason", "re-queue"),
     ("backfill", "reset", "--dry-run")],
    ids=["seed --file", "reset", "reset --dry-run"],
)  # fmt: skip
def test_backfill_file_and_reset_refuse_while_no_version_is_stored(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], argv: tuple[str, ...]
) -> None:
    conn.execute("INSERT INTO ingest_files (adapter_id, path, state) VALUES (1, %s, 'failed')", [WARC])
    before = _written(conn)
    assert es_admin(db, monkeypatch, *argv) == 1
    assert admin.NO_REGISTRY in _err(capfd)
    assert _written(conn) == before


def test_the_seed_function_itself_refuses_in_its_transaction(db: Database, conn: Conn) -> None:
    """A direct caller cannot bypass the command's check: ``backfill_seed`` and ``backfill_file`` check too."""
    before = _written(conn)

    async def body() -> None:
        async with await connect(db.dsn_as("es_api")) as aconn:
            for call in (admin.backfill_seed(aconn, [WARC], reason="direct"),
                         admin.backfill_file(aconn, WARC, reason="direct")):  # fmt: skip
                with pytest.raises(admin.AdminError, match="no outlet registry is loaded"):
                    await call

    asyncio.run(body())
    assert _written(conn) == before
