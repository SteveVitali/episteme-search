"""A registry version that newly opts a stored outlet out of the index (es.registry.loader step 6; spec Part 02 §2.4
"Loading", §2.5, §2.8 "Automatic rows"; REQ-B2-12; closes D-M0.4-1).

The load writes, in its own transaction and under the rights lock it already holds exclusively, one host-scope
``remove`` with basis ``signal_optout`` for each outlet whose row now says ``search=no`` or ``index=no`` and did not
before; the outlet's stored documents are removed with it, and ``purge_removed`` deletes them (its lag is
``test_purge_removed.py::test_req_b2_12_…``). Synthetic outlets over reserved names (I-6).
"""

from __future__ import annotations

import dataclasses
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.ingest import rights
from es.ingest.rights import RIGHTS_COMPONENT
from es.registry import loader
from es.registry.data import RegistryFile
from tests.db.jobs import connect
from tests.db.rights_rows import document_state, store_document
from tests.support.database import Database
from tests.support.pipeline import run
from tests.support.registry import fixture_registry
from tests.support.search import scalar

type Conn = psycopg.Connection[Any]

GAZETTE, TRIBUNE, OPTOUT = "gazette.example", "tribune.test", "index-optout.example"


def _load(db: Database, registry: RegistryFile) -> loader.LoadResult:
    async def body() -> loader.LoadResult:
        async with await connect(db.dsn_as("es_api")) as conn:
            return await loader.load_registry(conn, registry, actor="test-operator")

    result: loader.LoadResult = run(body())
    return result


def _opting_out(version: int, *domains: str) -> RegistryFile:
    """The test registry as ``version``, with ``domains`` given the index opt-out's ``Content-Signal`` line."""
    base = fixture_registry()
    signal = base.by_domain()[OPTOUT].content_signal
    assert signal is not None
    rows = tuple(dataclasses.replace(r, content_signal=signal) if r.domain in domains else r for r in base.rows)
    return RegistryFile(version, bytes([version]) * 32, rows)


@pytest.fixture
def stored(db: Database, conn: Conn) -> dict[str, UUID]:
    _load(db, fixture_registry())
    loaded_at = scalar(conn, "SELECT loaded_at FROM outlet_registry_versions WHERE registry_version = 1")
    vid = scalar(conn, "SELECT version_id FROM pipeline_versions WHERE component = %s", [RIGHTS_COMPONENT])
    by_domain = fixture_registry().by_domain()

    def doc(domain: str, key: str, url_key: str | None = None) -> UUID:
        record = rights.resolve(by_domain[domain].outlet_rights(1, loaded_at), [], rights_vid=vid)
        return store_document(conn, domain, record, key, url_key=url_key)

    return {
        "g1": doc(GAZETTE, "g1"),
        "g2": doc(GAZETTE, "g2", url_key="www.gazette.example/g2"),
        "t1": doc(TRIBUNE, "t1"),
        "o1": doc(OPTOUT, "o1"),  # stored under v1's opt-out (a fixture shortcut): not newly opted out by v2
    }


def test_a_version_that_newly_opts_an_outlet_out_removes_its_documents_with_a_signal_optout_row(
    db: Database, conn: Conn, stored: dict[str, UUID]
) -> None:
    result = _load(db, _opting_out(2, GAZETTE))
    assert (result.opted_out, result.documents_removed) == ([GAZETTE], 2)
    assert "opted out of the index: 1; documents removed: 2" in loader.summary(result)
    for key in ("g1", "g2"):
        state = document_state(conn, stored[key])
        assert (state["status"], state["docs_listable"], state["text_listable"], state["summaries"]) == (
            "removed", False, False, 0,
        )  # fmt: skip
    for key in ("t1", "o1"):
        assert document_state(conn, stored[key])["status"] == "live"
    rows = conn.execute(
        "SELECT scope::text, scope_host, effect::text, basis::text, actor, reason, origin_path, is_lift "
        "FROM suppressions ORDER BY effective_at"
    ).fetchall()
    assert rows == [("host", GAZETTE, "remove", "signal_optout", "test-operator",
                     "registry version 2: Content-Signal search=no or index=no", None, False)]  # fmt: skip
    [audit] = conn.execute("SELECT actor, new_value FROM audit_log WHERE action = 'suppression.apply'").fetchall()
    assert audit[0] == "test-operator"
    assert audit[1]["host"] == GAZETTE and audit[1]["documents"] == 2
    assert "registry version 2" in audit[1]["reason"]
    update = scalar(conn, "SELECT new_value FROM audit_log WHERE action = 'registry.update' AND object_id = %s",
                    [GAZETTE])  # fmt: skip
    assert update["registry_version"] == 2


def test_a_later_version_that_keeps_the_opt_out_writes_no_second_row(
    db: Database, conn: Conn, stored: dict[str, UUID]
) -> None:
    _load(db, _opting_out(2, GAZETTE))
    again = _load(db, _opting_out(3, GAZETTE))
    assert (again.opted_out, again.documents_removed) == ([], 0)
    assert scalar(conn, "SELECT count(*) FROM suppressions") == 1


def test_the_row_blocks_a_document_of_the_outlet_stored_later(
    db: Database, conn: Conn, stored: dict[str, UUID]
) -> None:
    """The host row is active: it covers a later key of the outlet and its subdomains (ingest refuses them, §2.8)."""
    _load(db, _opting_out(2, GAZETTE))

    async def body() -> list[str]:
        from es import ids
        from es.db.suppressions import active_suppressions

        async with await connect(db.dsn_as("es_api")) as aconn:
            out = []
            for key in ("gazette.example/later", "news.gazette.example/later", "tribune.test/later"):
                found = await active_suppressions(aconn, key, ids.url_key_hash(key), None)
                out.append(",".join(s.effect.value for s in found))
            return out

    assert run(body()) == ["remove", "remove", ""]
