"""``es-admin outlet flag`` against a migrated clone (es.registry.flags; spec Part 02 §2.4, §2.5, §2.8, Part 08 §8.12;
REQ-B2-13's operator clause; M1.3 AC-8). The command runs as ``es_api``; the checks read as the owner."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from es.db.rights_lock import RIGHTS_LOCK_KEY, take_rights_lock
from es.ingest import rights
from es.ingest.rights import RIGHTS_COMPONENT
from es.ingest.signals import meta_signals
from es.ops import admin
from es.registry import loader
from es.registry.flags import FlagError, set_outlet_flag
from tests.db.jobs import connect
from tests.db.rights_rows import document_state, store_document
from tests.support.database import Database
from tests.support.pipeline import run
from tests.support.registry import fixture_registry

AT = datetime(2026, 1, 1, tzinfo=UTC)
DOMAIN = "gazette.example"


def _scalar(conn: psycopg.Connection[Any], sql: str, params: Any = None) -> Any:
    row = conn.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


@pytest.fixture
def stored(db: Database, conn: psycopg.Connection[Any]) -> dict[str, Any]:
    """The test registry loaded; two live documents of gazette.example (plain, a page ``noai``) and one of
    tribune.test, each with a summary."""

    async def load() -> None:
        async with await connect(db.dsn) as aconn:
            await loader.load_registry(aconn, fixture_registry(), actor="test")

    run(load())
    loaded_at = _scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = _scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    by_domain = fixture_registry().by_domain()
    gazette, tribune = (by_domain[d].outlet_rights(1, loaded_at) for d in (DOMAIN, "tribune.test"))
    noai = rights.resolve(gazette, meta_signals([("robots", "noai")], AT), rights_vid=vid)
    return {
        "plain": store_document(conn, DOMAIN, rights.resolve(gazette, [], rights_vid=vid), "plain"),
        "noai": store_document(conn, DOMAIN, noai, "noai"),
        "other": store_document(conn, "tribune.test", rights.resolve(tribune, [], rights_vid=vid), "other"),
    }


def _flag(db: Database, flag: str, on: bool, domain: str = DOMAIN, reason: str = "operator review") -> Any:
    async def body() -> Any:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await set_outlet_flag(conn, domain, flag, on, actor="test-operator", reason=reason)

    return run(body())


def _audits(conn: psycopg.Connection[Any]) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT actor, object_kind, object_id, old_value, new_value FROM audit_log WHERE action = 'outlet.rights' "
        # the flag's rows, not a registry load's
        "AND old_value IS NOT NULL AND NOT new_value ? 'registry_version' ORDER BY audit_id"
    ).fetchall()


def test_crawl_blocked_on_reresolves_deletes_summaries_audits_and_keeps_documents_listable(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]
) -> None:
    before = {k: document_state(conn, d) for k, d in stored.items()}
    assert before["plain"]["ai_input"] == "allow"
    result = _flag(db, "crawl_blocked", True)
    assert (result.documents_reresolved, result.summaries_deleted) == (2, 2)
    for key in ("plain", "noai"):
        after = document_state(conn, stored[key])
        assert (after["status"], after["docs_listable"], after["text_listable"]) == ("live", True, True)
        assert (after["ai_input"], after["summaries"], after["docs_ai_input"]) == ("deny", 0, False)
        assert after["content_class"] == before[key]["content_class"]
    assert document_state(conn, stored["plain"])["basis"] == "outlet"
    assert document_state(conn, stored["other"]) == before["other"]  # another outlet is untouched
    assert _scalar(conn, "SELECT crawl_blocked FROM outlets WHERE domain = %s", [DOMAIN]) is True
    assert _audits(conn) == [
        ("test-operator", "outlet", DOMAIN, {"crawl_blocked": False},
         {"crawl_blocked": True, "reason": "operator review"}),
    ]  # fmt: skip


def test_clearing_the_flag_resolves_afresh_so_the_outlet_loosens_and_a_page_denial_holds(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]
) -> None:
    before = {k: document_state(conn, d) for k, d in stored.items()}
    _flag(db, "crawl_blocked", True)
    result = _flag(db, "crawl_blocked", False, reason="lifted")
    assert (result.documents_reresolved, result.summaries_deleted) == (2, 0)
    plain, noai = document_state(conn, stored["plain"]), document_state(conn, stored["noai"])
    assert plain == before["plain"] | {"summaries": 0}  # back to what it was: allow, the default basis
    assert (noai["ai_input"], noai["basis"]) == (before["noai"]["ai_input"], before["noai"]["basis"]) == (
        "deny", "page_signal",
    )  # fmt: skip
    assert [a[4] for a in _audits(conn)] == [
        {"crawl_blocked": True, "reason": "operator review"}, {"crawl_blocked": False, "reason": "lifted"},
    ]  # fmt: skip


def test_clearing_deletes_the_summary_of_a_document_the_fresh_record_denies(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]
) -> None:
    """§2.5: a document that still denies AI input after the clear (the page's ``noai``) keeps no summary, even one
    written since (here, planted); an allowed document's summary is not touched."""
    _flag(db, "crawl_blocked", True)
    for key in ("plain", "noai"):
        conn.execute(
            "INSERT INTO summaries (document_id, prompt_version, guard_version, state, source_sha256, model, text) "
            "VALUES (%s, 1, 1, 'ready', sha256('x'::bytea), 'synthetic', 'A synthetic summary.')",
            [stored[key]],
        )
    result = _flag(db, "crawl_blocked", False)
    assert (result.documents_reresolved, result.summaries_deleted) == (2, 1)
    assert document_state(conn, stored["noai"])["summaries"] == 0
    assert document_state(conn, stored["plain"])["summaries"] == 1


def test_clearing_keeps_an_active_suppression(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]
) -> None:
    conn.execute(
        "INSERT INTO suppressions (received_at, effective_at, suppression_id, scope, scope_hash, scope_document_id, "
        "effect, basis, actor) SELECT now(), now(), uuidv7(), 'document', url_key_hash, document_id, 'ai_off', "
        "'publisher_request', 'test' FROM documents WHERE document_id = %s",
        [stored["plain"]],
    )
    _flag(db, "summary_disabled", True)
    _flag(db, "summary_disabled", False)
    assert document_state(conn, stored["plain"])["ai_input"] == "deny"


def test_blurb_off_is_read_through_the_outlet_and_leaves_ai_input(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]
) -> None:
    result = _flag(db, "blurb_off", True)
    assert result.documents_reresolved == 2
    assert document_state(conn, stored["plain"])["ai_input"] == "allow"
    assert _scalar(conn, "SELECT blurb_off FROM outlets WHERE domain = %s", [DOMAIN]) is True


@pytest.mark.parametrize(
    ("domain", "flag", "on", "reason", "message"),
    [
        ("nowhere.test", "crawl_blocked", True, "x", "no outlet 'nowhere.test'"),
        (DOMAIN, "crawl_blocked", False, "x", "crawl_blocked is already off"),
        (DOMAIN, "rights_class", True, "x", "unknown flag"),
        (DOMAIN, "crawl_blocked", True, " ", "needs --reason"),
    ],
)
def test_a_refused_flag_writes_nothing(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any],
    *, domain: str, flag: str, on: bool, reason: str, message: str,
) -> None:  # fmt: skip
    before = conn.execute("SELECT * FROM outlets ORDER BY domain").fetchall()
    with pytest.raises(FlagError, match=message):
        _flag(db, flag, on, domain=domain, reason=reason)
    assert conn.execute("SELECT * FROM outlets ORDER BY domain").fetchall() == before
    assert _audits(conn) == []


def test_the_command_takes_the_rights_lock_exclusively_before_touching_a_table(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]
) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as holder, await connect(db.dsn) as watcher:
            async with holder.transaction():
                await take_rights_lock(holder, exclusive=False)  # an ingest batch holds it shared
                task = asyncio.create_task(asyncio.to_thread(_flag, db, "crawl_blocked", True))
                waiting: list[tuple[int]] = []
                for _ in range(300):
                    waiting = await (
                        await watcher.execute(
                            "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                            "AND mode = 'ExclusiveLock' AND ((classid::bigint << 32) | objid::bigint) = %s",
                            [RIGHTS_LOCK_KEY],
                        )
                    ).fetchall()
                    if waiting:
                        break
                    await asyncio.sleep(0.01)
                assert len(waiting) == 1, "the command did not wait on the rights lock"
                touched = await (
                    await watcher.execute(
                        "SELECT relation::regclass::text FROM pg_locks WHERE pid = %s AND locktype = 'relation' "
                        "AND relation IS NOT NULL",
                        [waiting[0][0]],
                    )
                ).fetchall()
                assert touched == []
                assert not task.done()
            result = await asyncio.wait_for(task, 10)
            assert result.documents_reresolved == 2

    asyncio.run(body())


def test_the_cli_flags_an_outlet_and_logs_the_counts(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.setenv("ES_DATABASE_URL", db.dsn_as("es_api"))
    monkeypatch.setattr(admin.log, "handlers", [])  # main installs its handler on this test's standard error
    assert admin.main(["outlet", "flag", DOMAIN, "crawl_blocked", "on", "--reason", "takedown review"]) == 0
    assert (
        f"outlet {DOMAIN}: crawl_blocked on; documents re-resolved: 2; summaries deleted: 2" in capfd.readouterr().err
    )
    assert _audits(conn)[0][:3] == ("es-admin", "outlet", DOMAIN)
    assert admin.main(["outlet", "flag", DOMAIN, "crawl_blocked", "on", "--reason", "again"]) == 1
    assert "already on" in capfd.readouterr().err
    with pytest.raises(SystemExit) as exit_info:
        admin.main(["outlet", "flag", DOMAIN, "crawl_blocked", "on"])
    assert exit_info.value.code == 2
