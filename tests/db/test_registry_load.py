"""The registry load against a migrated clone (es.registry.loader; M0.4 AC 1, 2, 3, 4, 5; REQ-A2-01, REQ-A2-07,
REQ-B2-13, REQ-C1-10, REQ-C3-21)."""

from __future__ import annotations

import asyncio
import csv
import dataclasses
import hashlib
import io
from collections.abc import Coroutine
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from es import ids
from es.db.rights_lock import RIGHTS_LOCK_KEY, take_rights_lock
from es.domain.rights import AiInput, AiInputBasis, RightsClass
from es.ingest import rights
from es.ingest.rights import RIGHTS_COMPONENT, RIGHTS_VERSION
from es.ingest.signals import meta_signals
from es.registry import data, hosts, loader
from es.registry.data import RegistryFile, RegistryRefusedError
from tests.db.jobs import connect
from tests.db.rights_rows import document_state, store_document
from tests.support.database import Database
from tests.support.registry import TEST_REGISTRY_PATH, fixture_registry

AT = datetime(2026, 1, 1, tzinfo=UTC)
ACTOR = "test-operator"


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


async def _load(db: Database, registry: RegistryFile) -> loader.LoadResult:
    async with await connect(db.dsn) as conn:
        return await loader.load_registry(conn, registry, actor=ACTOR)


def load(db: Database, registry: RegistryFile) -> loader.LoadResult:
    return asyncio.run(_load(db, registry))


def scalar(conn: psycopg.Connection[Any], sql: str, params: Any = None) -> Any:
    row = conn.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


def variant(version: int, **changes: dict[str, str]) -> RegistryFile:
    """The test registry with some rows changed, as ``version``."""
    rows = list(csv.DictReader(io.StringIO(TEST_REGISTRY_PATH.read_text(encoding="utf-8"))))
    for row in rows:
        row.update(changes.get(row["domain"].replace(".", "_").replace("-", "_"), {}))
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=data.COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return data.parse_registry(out.getvalue().encode(), version, baseline_in_scope=fixture_registry().in_scope_domains)


# ---- AC 1, 2, 3: the real registry -------------------------------------------------------------------------------


def test_version_1_round_trips_into_outlets(db: Database, conn: psycopg.Connection[Any]) -> None:
    v1 = data.read_registry(1)
    result = load(db, v1)
    assert (len(result.inserted), result.changed, result.tightened) == (439, [], [])
    assert scalar(conn, "SELECT count(*) FROM outlets") == 439
    assert scalar(conn, "SELECT count(*) FROM outlets WHERE in_scope") == 426
    assert scalar(conn, "SELECT count(*) FROM outlets WHERE crawl_blocked") == 64
    assert scalar(conn, "SELECT count(*) FROM outlets WHERE crawl_blocked <> (ccbot_disallowed = 'yes')") == 0
    version = conn.execute("SELECT file_sha256, row_count FROM outlet_registry_versions").fetchall()
    assert version == [(hashlib.sha256(data.registry_path(1).read_bytes()).digest(), 439)]
    stored = {
        r[0]: r[1:]
        for r in conn.execute(
            "SELECT domain, outlet_id, source_key, name, scope::text, language, in_scope, rights_class::text, "
            "rights_evidence, robots_checked_at, ai_crawlers_disallowed, content_signal, rsl_license, registry_version "
            "FROM outlets"
        ).fetchall()
    }
    for row in v1.rows:
        assert stored[row.domain] == (
            ids.outlet_id(row.domain), "domain:" + row.domain, row.name, row.scope.value, row.language, row.in_scope,
            row.rights_class.value, row.rights_evidence, row.robots_checked_at, list(row.ai_crawlers_disallowed),
            row.content_signal, row.rsl_license, 1,
        )  # fmt: skip
    # The suffix-list snapshot and the rules version are registered (AC 2).
    components = dict(conn.execute("SELECT component, version FROM pipeline_versions").fetchall())
    assert components[hosts.PSL_COMPONENT] == hosts.psl_snapshot_version()
    assert components[RIGHTS_COMPONENT] == RIGHTS_VERSION
    # One `outlet.rights` row per inserted outlet and one `registry.load` for the version (§2.9's table; M4b.4).
    assert scalar(conn, "SELECT count(*) FROM audit_log WHERE action = 'outlet.rights' AND actor = %s", [ACTOR]) == 439
    assert conn.execute("SELECT object_kind, object_id FROM audit_log WHERE action = 'registry.load'").fetchall() == [
        ("registry_version", "1")
    ]


def test_reloading_a_version_changes_nothing_and_version_2_adds_one_denylist_row(
    db: Database, conn: psycopg.Connection[Any]
) -> None:
    load(db, data.read_registry(1))
    audits = scalar(conn, "SELECT count(*) FROM audit_log")
    assert load(db, data.read_registry(1)).already_loaded
    assert scalar(conn, "SELECT count(*) FROM audit_log") == audits
    v2 = load(db, data.read_registry(2))
    assert (v2.inserted, v2.changed, v2.tightened) == (["marketbeat.com"], [], [])
    assert scalar(conn, "SELECT count(*) FROM outlets WHERE in_scope") == 426
    assert scalar(conn, "SELECT in_scope FROM outlets WHERE domain = 'marketbeat.com'") is False
    assert scalar(conn, "SELECT count(*) FROM audit_log") == audits + 2  # the new outlet's outlet.rights, registry.load
    # Every row now carries version 2; the matcher over the stored rows denylists the new host.
    assert scalar(conn, "SELECT count(DISTINCT registry_version) FROM outlets") == 1
    rows = {r[0]: r for r in conn.execute("SELECT domain, in_scope, crawl_blocked FROM outlets").fetchall()}

    class Stored:
        def __init__(self, r: tuple[Any, ...]) -> None:
            self.in_scope, self.crawl_blocked = r[1], r[2]

    matcher = hosts.HostMatcher({d: Stored(r) for d, r in rows.items()})
    assert hosts.prefilter_outcome(matcher.match("www.marketbeat.com")) is hosts.PrefilterOutcome.DENYLISTED
    assert hosts.prefilter_outcome(matcher.match("unlisted.example")) is hosts.PrefilterOutcome.UNLISTED


def test_refused_loads_change_nothing(db: Database, conn: psycopg.Connection[Any]) -> None:
    v1, v2 = data.read_registry(1), data.read_registry(2)
    load(db, v1)
    load(db, RegistryFile(3, v2.sha256, v2.rows))  # version 2's rows as version 3
    before = conn.execute("SELECT * FROM outlets ORDER BY domain").fetchall()
    audits = scalar(conn, "SELECT count(*) FROM audit_log")
    with pytest.raises(RegistryRefusedError, match="version 1 is stored with a different SHA-256"):
        load(db, RegistryFile(1, b"\x00" * 32, v1.rows))
    with pytest.raises(RegistryRefusedError, match="version 2 is older than stored version 3"):
        load(db, v2)
    loosened_rows = tuple(
        dataclasses.replace(r, explicit_class=RightsClass.LLM_INPUT_OK, content_signal=None)
        if r.domain == "theatlantic.com"
        else r
        for r in v2.rows
    )
    with pytest.raises(RegistryRefusedError, match=r"theatlantic\.com: loosens metadata_only to llm_input_ok"):
        load(db, RegistryFile(4, b"\x04" * 32, loosened_rows))
    assert conn.execute("SELECT * FROM outlets ORDER BY domain").fetchall() == before
    assert scalar(conn, "SELECT max(registry_version) FROM outlet_registry_versions") == 3
    assert scalar(conn, "SELECT count(*) FROM audit_log") == audits


# ---- AC 5: tightening reloads ------------------------------------------------------------------------------------


@pytest.fixture
def stored(db: Database, conn: psycopg.Connection[Any]) -> dict[str, Any]:
    """The test registry loaded as version 1, with three live documents of gazette.example (plain, page noai, AP
    wire) and one of tribune.test, each with a summary."""
    load(db, fixture_registry())
    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    gazette = fixture_registry().by_domain()["gazette.example"].outlet_rights(1, loaded_at)
    tribune = fixture_registry().by_domain()["tribune.test"].outlet_rights(1, loaded_at)
    from es.ingest.detect import WireBasis, WireDecision, wire_signal

    docs = {
        "plain": store_document(conn, "gazette.example", rights.resolve(gazette, [], rights_vid=vid), "plain"),
        "noai": store_document(
            conn, "gazette.example", rights.resolve(gazette, meta_signals([("robots", "noai")], AT), rights_vid=vid),
            "noai",
        ),
        "wire": store_document(
            conn, "gazette.example",
            rights.resolve(gazette, [wire_signal(WireDecision("AP", WireBasis.DATELINE), AT)], rights_vid=vid), "wire",
        ),
        "other": store_document(conn, "tribune.test", rights.resolve(tribune, [], rights_vid=vid), "other"),
    }  # fmt: skip
    return {"docs": docs, "vid": vid}


TIGHTENINGS: dict[str, tuple[dict[str, str], AiInput, AiInputBasis | None]] = {
    "metadata_only": ({"rights_class": "metadata_only"}, AiInput.DENY, AiInputBasis.OUTLET),
    "crawl_blocked": ({"ccbot_disallowed": "yes"}, AiInput.DENY, AiInputBasis.OUTLET),
    "in_scope false": ({"in_scope": "no"}, AiInput.ALLOW, None),
}


@pytest.mark.parametrize("change", TIGHTENINGS, ids=str)
def test_a_tightening_reload_reresolves_deletes_summaries_audits_and_keeps_documents_listable(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any], change: str
) -> None:
    values, plain_ai_input, basis = TIGHTENINGS[change]
    docs = stored["docs"]
    before = {k: document_state(conn, d) for k, d in docs.items()}
    audits = scalar(conn, "SELECT count(*) FROM audit_log")
    result = load(db, variant(2, gazette_example=values))
    assert (result.tightened, result.changed, result.documents_reresolved, result.summaries_deleted) == (
        ["gazette.example"], ["gazette.example"], 3, 3,
    )  # fmt: skip
    for key in ("plain", "noai", "wire"):
        after = document_state(conn, docs[key])
        assert (after["status"], after["docs_listable"], after["text_listable"]) == ("live", True, True)
        assert after["summaries"] == 0
        assert after["registry_version"] == 2
        assert after["content_class"] == before[key]["content_class"]  # the class axis is independent
        if basis is None:
            assert (after["ai_input"], after["basis"]) == (before[key]["ai_input"], before[key]["basis"])
        else:
            assert (after["ai_input"], after["basis"]) == ("deny", basis.value)
        assert after["docs_ai_input"] is (after["ai_input"] == "allow")  # sync_search_rows ran
    assert document_state(conn, docs["noai"])["ai_input"] == "deny"  # nothing loosened
    # The stored registry evidence is version 2's alone, so a replay at version 2 reproduces each record.
    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 2")
    v2_outlet = variant(2, gazette_example=values).by_domain()["gazette.example"].outlet_rights(2, loaded_at)
    with conn.cursor(row_factory=dict_row) as cur:
        for key in ("plain", "noai", "wire"):
            cols = cur.execute(
                "SELECT content_class::text, teaser_reason::text, ai_input::text, ai_input_basis::text, blurb_allowed,"
                " blurb_max_chars, rights_signals, registry_version, rights_vid FROM documents WHERE document_id = %s",
                [docs[key]],
            ).fetchone()
            assert cols is not None
            stored_record = rights.record_from_columns(cols)
            assert {s.observed_at for s in stored_record.rights_signals if s.channel.value == "registry"} == {loaded_at}
            replayed = rights.replay(v2_outlet, stored_record.rights_signals, rights_vid=cols["rights_vid"])
            assert (replayed.ai_input.value, replayed.content_class.value) == (cols["ai_input"], cols["content_class"])
    assert plain_ai_input.value == document_state(conn, docs["plain"])["ai_input"]
    assert document_state(conn, docs["other"]) == before["other"]  # another outlet's document is untouched
    audit = conn.execute(
        "SELECT action, object_id, old_value, new_value FROM audit_log ORDER BY audit_id OFFSET %s", [audits]
    ).fetchall()
    assert [(a[0], a[1]) for a in audit] == [("outlet.rights", "gazette.example"), ("registry.load", "2")]
    assert audit[0][3]["registry_version"] == 2


def test_the_operator_flags_reresolve_through_the_same_path(
    db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]
) -> None:
    """summary_disabled and blurb_off are not columns of a registry file; M1.3's audited command sets them and reuses
    this re-resolution (and a load never clears them, below)."""
    docs = stored["docs"]

    async def flag(column: str) -> tuple[int, int]:
        async with await connect(db.dsn) as aconn, aconn.transaction():
            await take_rights_lock(aconn, exclusive=True)
            await aconn.execute(f"UPDATE outlets SET {column} = true WHERE domain = 'gazette.example'")  # noqa: S608
            row = await (
                await aconn.execute(
                    "SELECT o.*, v.loaded_at FROM outlets o JOIN outlet_registry_versions v USING (registry_version) "
                    "WHERE domain = 'gazette.example'"
                )
            ).fetchone()
            assert row is not None
            cols = [c.name for c in (await aconn.execute("SELECT * FROM outlets LIMIT 0")).description or []]
            as_dict = dict(zip([*cols, "loaded_at"], row, strict=True))
            outlet = loader.outlet_rights_from_row(as_dict, as_dict["registry_version"], as_dict["loaded_at"])
            return await loader.reresolve_outlet(aconn, outlet, as_dict["outlet_id"], stored["vid"])

    assert run(flag("blurb_off")) == (3, 3)
    assert document_state(conn, docs["plain"])["ai_input"] == "allow"  # blurb_off is read through the join
    assert run(flag("summary_disabled")) == (3, 0)
    for key in ("plain", "wire"):
        assert (document_state(conn, docs[key])["ai_input"], document_state(conn, docs[key])["basis"]) == (
            "deny", "operator",
        )  # fmt: skip
    assert document_state(conn, docs["noai"])["basis"] == "operator"  # §2.5's order: operator before page_signal


def test_a_load_never_clears_a_flag(db: Database, conn: psycopg.Connection[Any], stored: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE outlets SET crawl_blocked = true, blurb_off = true, summary_disabled = true "
        "WHERE domain IN ('tribune.test', 'blocked-courier.test')"
    )
    load(
        db,
        variant(2, blocked_courier_test={"ccbot_disallowed": "no"}, tribune_test={"outlet_name": "Test Tribune Two"}),
    )
    flags = conn.execute(
        "SELECT domain, crawl_blocked, blurb_off, summary_disabled, ccbot_disallowed FROM outlets "
        "WHERE domain IN ('tribune.test', 'blocked-courier.test') ORDER BY domain"
    ).fetchall()
    assert flags == [
        ("blocked-courier.test", True, True, True, "no"),
        ("tribune.test", True, True, True, "no"),
    ]


# ---- the rights lock: exclusive, first ---------------------------------------------------------------------------


def test_the_load_takes_the_rights_lock_exclusively_before_anything_else(
    db: Database, conn: psycopg.Connection[Any]
) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as holder, await connect(db.dsn) as watcher:
            async with holder.transaction():
                await take_rights_lock(holder, exclusive=False)  # an ingest batch holds it shared
                task = asyncio.create_task(_load(db, fixture_registry()))
                waiting: list[tuple[int]] = []
                for _ in range(200):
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
                assert len(waiting) == 1, "the load did not wait on the rights lock"
                # It waits before touching any table: its backend holds no relation lock (a read, a FOR UPDATE or
                # a write before the rights lock would show here as a lock on that table).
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
            assert len(result.inserted) == len(fixture_registry().rows)

    asyncio.run(body())


def test_the_variant_helper_keeps_untouched_rows() -> None:
    assert variant(2).rows == fixture_registry().rows
    assert loader.summary(loader.LoadResult(1, already_loaded=True)) == [
        "registry version 1: already loaded, nothing changed"
    ]
