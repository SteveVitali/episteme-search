"""The window on every read path present at M1, the window command, and the missing key (M1.7a AC-2's reads, AC-3,
AC-4; REQ-C1-13, REQ-F2-16, REQ-F2-17, REQ-F3-03; spec Part 03 §3.5.3, §3.5.4; 17_F2 A4).

The read paths at M1: EP-01 in each retrieval mode (both legs, the candidates bounded by the request's one reading of
``now() - (SELECT search_window())``), a later page of an older frozen set, hydration and the read by id
(``listable_documents``), the prompt view (``llm_eligible_documents``), the stored count (``outlet_window_stats``) and
EP-07, which reads it. Documents are aged by ``published_at``; the database clock is never moved (§11.3).
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import socket
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
import uvicorn
from fastapi.testclient import TestClient

from es.api import __main__ as api_main
from es.api.app import create_app, production_app
from es.api.projection import OFF, load_cards, load_document
from es.clock import FakeClock
from es.config.policy import POLICY_DEFAULTS
from es.config.secrets import SecretFiles
from es.config.settings import Settings
from es.db.window import WindowUnsetError
from es.ops import admin
from es.ops.migrate_and_gate import Inputs, prepare
from es.ops.policy import PolicyError, set_window
from es.worker.retention import outlet_stats
from tests.db.jobs import connect
from tests.db.retention_rows import BODY, db_now
from tests.db.search_rows import Doc, outlet
from tests.db.test_retention import _retention
from tests.db.test_search_pipeline import put
from tests.fakes.voyage import FakeVoyage
from tests.support.api import NOW, client, fixture_keys
from tests.support.database import Database
from tests.support.pipeline import as_worker, job, record_opt_out, run
from tests.support.search import rows_of, scalar, search_services

type Conn = psycopg.Connection[Any]

app_module = importlib.import_module("es.api.app")  # the module; ``es.api.app`` as an attribute is the ASGI app

AGES = (59, 61, 89, 91, 98)
TITLE = "Orchard frost cherry report"


@dataclass
class Corpus:
    db: Database
    app: Any
    docs: dict[int, UUID]  # age in days → id
    outlet_id: UUID

    def search(self, **params: Any) -> dict[str, Any]:
        response = client(self.app).get("/v1/search", params={"q": "orchard frost cherry", **params})
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    def ids(self, body: dict[str, Any]) -> set[UUID]:
        return {UUID(e["node"]["document_id"].removeprefix("doc_")) for e in body["edges"]}

    def ages(self, found: set[UUID]) -> list[int]:
        return sorted(age for age, d in self.docs.items() if d in found)


@pytest.fixture
def corpus(db: Database) -> Corpus:
    run(record_opt_out(db.dsn))
    with db.connect() as conn:
        o = outlet(conn, "window.example")
        now = db_now(conn)
        docs = {age: put(conn, o, [Doc(f"{TITLE} {age}", now - timedelta(days=age), BODY)])[0] for age in AGES}
        conn.execute("REFRESH MATERIALIZED VIEW outlet_window_stats")
    app = create_app(
        clock=FakeClock(NOW),
        keys=fixture_keys(),
        services=search_services(db.dsn, clock=FakeClock(NOW), embed=FakeVoyage(), rerank=FakeVoyage()),
    )
    return Corpus(db, app, docs, o)


def _paths(c: Corpus, conn: Conn) -> dict[str, list[int]]:
    """What each read path shows, as ages, in a transaction of its own."""
    shown: dict[str, list[int]] = {}
    for mode in ("lexical", "semantic", "hybrid"):
        shown[f"EP-01 {mode}"] = c.ages(c.ids(c.search(retrieval=mode)))
    ids = list(c.docs.values())

    async def hydrate() -> tuple[set[UUID], set[UUID]]:
        async with await connect(c.db.dsn_as("es_api")) as aconn:
            cards = await load_cards(aconn, ids, OFF)
            singles = {d for d in ids if await load_document(aconn, d, OFF) is not None}
        return {UUID(card.document_id.removeprefix("doc_")) for card in cards}, singles

    hydrated, by_id = run(hydrate())
    shown["hydration"], shown["by id"] = c.ages(hydrated), c.ages(by_id)
    for view in ("listable_documents", "llm_eligible_documents"):
        shown[view] = c.ages({r[0] for r in rows_of(conn, f"SELECT document_id FROM {view}")})  # noqa: S608
    return shown


def _row_versions(conn: Conn) -> dict[str, list[tuple[Any, ...]]]:
    """Each row's physical version (``ctid``, ``xmin``): a rewrite changes both."""
    return {
        t: rows_of(conn, f"SELECT document_id, ctid::text, xmin::text FROM {t} ORDER BY document_id")  # noqa: S608
        for t in ("documents", "search_docs", "search_text")
    }


def _stats(conn: Conn, outlet_id: UUID) -> int:
    return int(scalar(conn, "SELECT coalesce(sum(document_count), 0) FROM outlet_window_stats WHERE outlet_id = %s",
                      [outlet_id]))  # fmt: skip


def _sources_count(c: Corpus) -> int:
    response = client(c.app).get("/v1/sources", params={"first": 100})
    assert response.status_code == 200, response.text
    found = [e["node"] for e in response.json()["edges"] if e["node"]["domain"] == "window.example"]
    return int(found[0]["document_count"]) if found else 0


async def _window(dsn: str, days: int) -> None:
    async with await connect(dsn) as aconn:
        await set_window(aconn, days, actor="test", reason="window fixture")


# ---- AC-2, AC-3, REQ-C1-13, REQ-F2-16, REQ-F3-03 ------------------------------------------------------------------


def test_every_read_path_drops_the_61_and_89_day_rows_at_60_in_the_next_transaction_with_no_row_rewritten(
    corpus: Corpus, conn: Conn
) -> None:
    """17_F2 A4's checks: at 90, 59, 61 and 89 show and 91 and 98 do not, on every path; the window command sets 60
    and, in the next transaction, every path (a later page of a set frozen at 90 included) shows 59 alone; no
    ``documents``, ``search_docs`` or ``search_text`` row is rewritten; the stored count follows in the same
    transaction. Lengthening back to 90 shows the rows again until retention deletes them, and not after."""
    c = corpus
    shown = _paths(c, conn)
    assert shown == {k: [59, 61, 89] for k in shown}, shown
    assert _stats(conn, c.outlet_id) == 3 and _sources_count(c) == 3
    first = c.search(retrieval="lexical", first=1)  # a set frozen at 90; its later pages are read after the change
    assert c.ages(c.ids(first)) == [59]
    before = _row_versions(conn)

    run(_window(c.db.dsn_as("es_api"), 60))
    shown = _paths(c, conn)
    assert shown == {k: [59] for k in shown}, shown
    later = c.search(retrieval="lexical", first=10, after=first["page_info"]["end_cursor"])
    assert c.ids(later) == set()  # 61 and 89 were frozen in the set; hydration drops them
    assert _row_versions(conn) == before  # one policy row changed; no document or search row rewritten
    assert _stats(conn, c.outlet_id) == 1 and _sources_count(c) == 1  # refreshed in the command's transaction

    run(_window(c.db.dsn_as("es_api"), 90))
    shown = _paths(c, conn)
    assert shown == {k: [59, 61, 89] for k in shown}, shown

    run(_window(c.db.dsn_as("es_api"), 60))
    report = _retention(c.db)  # REQ-F3-03: deleted by the daily job, well before day 67
    assert report.documents == 4
    run(_window(c.db.dsn_as("es_api"), 90))
    shown = _paths(c, conn)
    assert shown == {k: [59] for k in shown}, shown  # deleted ones do not return
    assert _stats(conn, c.outlet_id) == 1


def test_a_document_at_exactly_window_days_is_excluded_and_one_microsecond_later_included(conn: Conn) -> None:
    """REQ-C1-13: reads exclude a document at exactly ``window_days`` x 24 h after ``published_at``, and include one
    1 µs younger; both in one transaction, so ``now()`` is one instant."""
    o = outlet(conn, "edge.example")
    with conn.transaction():
        now = db_now(conn)
        edge, inside = put(
            conn,
            o,
            [Doc(f"{TITLE} edge", now - timedelta(days=90), BODY),
             Doc(f"{TITLE} inside", now - timedelta(days=90) + timedelta(microseconds=1), BODY)],
        )  # fmt: skip
        listed = {r[0] for r in rows_of(conn, "SELECT document_id FROM listable_documents")}
        assert inside in listed and edge not in listed
        expires = scalar(conn, "SELECT window_expires_at FROM listable_documents WHERE document_id = %s", [inside])
        assert expires == now + timedelta(microseconds=1)  # the API field, computed, never stored


def test_the_window_is_hours_so_its_length_does_not_move_with_the_session_time_zone(conn: Conn) -> None:
    """§3.5.3: ``search_window()`` is ``window_days`` x 24 hours; across a daylight-saving change the bound is the
    same instant in any session time zone."""
    with conn.transaction():
        conn.execute("SET LOCAL TimeZone = 'America/New_York'")
        ny = scalar(conn, "SELECT timestamptz '2027-03-20 12:00:00+00' - (SELECT search_window())")
        conn.execute("SET LOCAL TimeZone = 'UTC'")
        utc = scalar(conn, "SELECT timestamptz '2027-03-20 12:00:00+00' - (SELECT search_window())")
    assert ny == utc and scalar(conn, "SELECT search_window()") == timedelta(hours=90 * 24)


# ---- the window command (REQ-F2-16, I-15's audited path) ------------------------------------------------------------


def test_the_window_command_is_audited_and_commits_with_its_refresh_or_not_at_all(db: Database, conn: Conn) -> None:
    """``set_window`` (M1.3's audited write): the value, its version, one ``audit_log`` row and the refresh commit
    together; when the refresh fails, nothing commits."""
    run(_window(db.dsn_as("es_api"), 60))
    assert rows_of(conn, "SELECT value, version, changed_by FROM policy_config WHERE key = 'window_days'") == [
        (60, 2, "test")
    ]
    audits = rows_of(conn, "SELECT actor, action, object_id, old_value, new_value FROM audit_log "
                           "WHERE object_kind = 'policy_config'")  # fmt: skip
    assert len(audits) == 1 and audits[0][:3] == ("test", "policy.set", "window_days")
    assert audits[0][3] == {"value": 90, "version": 1} and audits[0][4]["value"] == 60
    assert audits[0][4]["reason"] == "window fixture"

    conn.execute("REVOKE MAINTAIN ON outlet_window_stats FROM es_api")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        run(_window(db.dsn_as("es_api"), 45))
    assert scalar(conn, "SELECT value FROM policy_config WHERE key = 'window_days'") == 60
    assert scalar(conn, "SELECT count(*) FROM audit_log WHERE object_kind = 'policy_config'") == 1


@pytest.mark.parametrize("days", [29, 91, 0, -60])
def test_the_command_refuses_a_value_outside_30_to_90(db: Database, conn: Conn, days: int) -> None:
    with pytest.raises(PolicyError, match="30 to 90"):
        run(_window(db.dsn_as("es_api"), days))
    assert scalar(conn, "SELECT value FROM policy_config WHERE key = 'window_days'") == 90


@pytest.mark.parametrize("value", ["29", "91", "0", "-60", '"60"', "true", "null", "[60]", '{"days": 60}'])
def test_the_check_refuses_a_value_outside_30_to_90_or_not_a_number(conn: Conn, value: str) -> None:
    """REQ-F2-17, 17_F2 A4: 29, 91, 0, -60 and every non-number are refused by the CHECK, whoever writes."""
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE policy_config SET value = %s::jsonb WHERE key = 'window_days'", [value])


def test_es_admin_window_set_changes_the_window_and_policy_set_still_refuses_the_key(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def es_admin(*argv: str) -> int:
        monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
        monkeypatch.setattr(admin.log, "handlers", [])
        return admin.main(list(argv))

    assert es_admin("window", "set", "75", "--reason", "capacity") == 0
    assert "window set to 75 days (was 90" in capfd.readouterr().err
    assert es_admin("window", "set", "29", "--reason", "x") == 1
    assert "30 to 90" in capfd.readouterr().err
    assert es_admin("policy", "set", "window_days", "60", "--reason", "x") == 1
    assert "set by the `window` command" in capfd.readouterr().err
    with pytest.raises(SystemExit):
        es_admin("window", "set", "60")  # --reason is required
    assert scalar(conn, "SELECT value FROM policy_config WHERE key = 'window_days'") == 75
    assert scalar(conn, "SELECT count(*) FROM audit_log WHERE object_kind = 'policy_config'") == 1


def test_the_outlet_stats_job_refreshes_the_stored_count(db: Database, conn: Conn) -> None:
    """§3.5.3, §3.8.1: the hourly ``outlet_stats`` job is the scheduled refresh of ``outlet_window_stats``."""
    o = outlet(conn, "stats.example")
    put(conn, o, [Doc(f"{TITLE} {i}", db_now(conn) - timedelta(days=i), BODY) for i in (1, 2)], vectors=False)
    assert _stats(conn, o) == 0  # stale until refreshed

    async def body() -> None:
        async with job(as_worker(db.dsn), "outlet_stats", "outlet_stats:test") as ctx:
            await outlet_stats(ctx)
            assert ctx.finished

    asyncio.run(body())
    assert _stats(conn, o) == 2


# ---- AC-4, REQ-F2-17: the key missing ------------------------------------------------------------------------------


def test_with_the_key_missing_reads_show_nothing(corpus: Corpus, conn: Conn) -> None:
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
    shown = _paths(corpus, conn)
    assert shown == {k: [] for k in shown}, shown
    body = corpus.search(retrieval="hybrid")
    assert body["edges"] == [] and body["search"]["total_results"] == 0


def test_migrate_refuses_to_finish_when_the_seed_leaves_the_key_missing(db: Database, tmp_path: Path) -> None:
    """REQ-F2-17: ``migrate``'s last step refuses a database without ``window_days``. Seeding is ``ON CONFLICT DO
    NOTHING``, so with the shipped defaults a deleted key is seeded again (90) and the start proceeds; a defaults file
    without the key leaves it missing, and the start fails (ADR-021 §3)."""
    with db.connect() as owner:
        owner.execute("DELETE FROM policy_config WHERE key = 'window_days'")
        defaults = tmp_path / "policy_defaults.toml"
        defaults.write_text(
            "\n".join(line for line in POLICY_DEFAULTS.read_text().splitlines() if not line.startswith("window_days"))
        )
        with pytest.raises(WindowUnsetError, match="search_window\\(\\) is null"):
            for _ in prepare(owner, Inputs(policy_defaults=defaults)):
                pass
        assert scalar(owner, "SELECT search_window()") is None
        steps = dict(prepare(owner))
        assert steps["window"] == "search_window() is 90 days"
        owner.execute("UPDATE policy_config SET value = '60' WHERE key = 'window_days'")
        assert dict(prepare(owner))["window"] == "search_window() is 60 days"  # never overwritten


def test_the_api_refuses_to_start_with_the_key_deleted(
    db: Database, conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-F2-17: ``python -m es.api`` refuses before uvicorn starts, and ``production_app`` refuses when its pool
    opens."""
    conn.execute("DELETE FROM policy_config WHERE key = 'window_days'")
    settings = Settings(database_url=db.dsn_as("es_api"), mode="test")
    with pytest.raises(WindowUnsetError):
        api_main.require_window_at_start(settings, SecretFiles("test", tmp_path))
    with pytest.raises(WindowUnsetError), TestClient(production_app(settings)):
        pass

    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
    monkeypatch.setenv("ES_MODE", "test")
    started: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: started.append(a))
    assert api_main.main() == 2 and started == []
    assert "search_window() is null" in capsys.readouterr().err

    conn.execute("INSERT INTO policy_config (key, value, changed_by) VALUES ('window_days', '90', 'seed')")
    assert api_main.main() == 0 and len(started) == 1  # with the key, the start proceeds to uvicorn


def test_a_worker_starts_while_the_database_is_down_and_refuses_only_a_missing_key(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The pool-open check is fatal only for a NULL window: a worker uvicorn respawns while the database does not
    answer starts (and answers 503 until it does) instead of failing its start in a loop."""
    monkeypatch.setattr(app_module, "START_CHECK_TIMEOUT_S", 0.5)
    with socket.socket() as probe:  # a loopback port nothing listens on
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    down = Settings(database_url=f"postgresql://es_api@127.0.0.1:{port}/{db.name}", mode="test")
    caplog.set_level(logging.WARNING, logger="es.api")
    with TestClient(production_app(down, SecretFiles("test", tmp_path))):
        pass
    assert "window check at start skipped: database unavailable" in caplog.text
