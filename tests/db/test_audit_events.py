"""One test per event type of Part 02 §2.9's audit table (REQ-B2-39; M4b.4 deliverable 6): each change writes its
``audit_log`` row with the documented object, ``new_value`` carrying the reason, and no row holds the URL of a
suppressed document (§2.9 "Audit": ids and hashes, never URLs or article text).

| Event | Object |
|---|---|
| ``policy.set`` | a ``policy_config`` key |
| ``registry.load``; ``outlet.rights`` | a registry version; an outlet whose ``in_scope``, ``rights_class`` or a flag
  changed |
| ``suppression.apply``; ``suppression.lift``; ``suppression.erase_pointer`` | a suppression id |
| ``legal.decide`` | a ``legal_requests`` id with the old and new state |
| ``ai_output.purge`` | a document id |
| account and key operations | Part 08 §8.12 |

The commands run through ``es-admin`` as ``es_api``; a registry version is loaded as the loader is called. Data are
synthetic over the test registry's reserved names.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pytest

from es.ids import IdPrefix, format_id
from es.registry import loader
from es.registry.data import RegistryFile
from tests.db.jobs import connect
from tests.db.test_es_admin_commands import (
    ACTOR,
    DOCUMENTS,
    GAZETTE,
    Conn,
    audits_since,
    doc_ref,
    es_admin,
    last_audit_id,
    legal_row,
    new_account,
    stored_documents,
)
from tests.db.test_registry_load import variant
from tests.support.database import Database
from tests.support.pipeline import run
from tests.support.registry import fixture_registry
from tests.support.search import scalar


@pytest.fixture
def docs(db: Database, conn: Conn) -> dict[str, UUID]:
    return stored_documents(db, conn)


def _no_url(rows: list[tuple[Any, ...]]) -> None:
    text = json.dumps([[str(v) for v in r] for r in rows])
    for _, key in DOCUMENTS.values():
        assert key not in text, text
    assert "https://" not in text


def _load(db: Database, registry: RegistryFile) -> None:
    async def body() -> None:
        async with await connect(db.dsn) as aconn:
            await loader.load_registry(aconn, registry, actor="registry-operator")

    run(body())


# ---- policy.set -----------------------------------------------------------------------------------------------------


def test_policy_set_names_the_policy_config_key_with_old_and_new_value_and_the_reason(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = conn.execute("SELECT value, version FROM policy_config WHERE key = 'blurb_cap_chars'").fetchone()
    assert old is not None
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "policy", "set", "blurb_cap_chars", "111", "--reason", "tighter blurbs") == 0
    [row] = audits_since(conn, before)
    assert row[:5] == (ACTOR, "policy.set", "policy_config", "blurb_cap_chars", {"value": old[0], "version": old[1]})
    assert (row[5]["value"], row[5]["version"], row[5]["reason"]) == (111, old[1] + 1, "tighter blurbs")


# ---- registry.load, outlet.rights ---------------------------------------------------------------------------------


def test_registry_load_names_the_version_and_outlet_rights_each_new_or_rights_changed_outlet(
    db: Database, conn: Conn
) -> None:
    """One ``registry.load`` per version (object ``registry_version``); ``outlet.rights`` for a new outlet and for one
    whose ``rights_class`` changed; a change to other columns only is ``registry.update``, not ``outlet.rights``."""
    _load(db, fixture_registry())
    rows = audits_since(conn, 0)
    loads = [r for r in rows if r[1] == "registry.load"]
    assert [(r[0], r[2], r[3]) for r in loads] == [("registry-operator", "registry_version", "1")]
    outlets = {r[3] for r in rows if r[1] == "outlet.rights"}
    assert outlets == set(fixture_registry().by_domain())
    assert {r[2] for r in rows if r[1] == "outlet.rights"} == {"outlet"}

    before = last_audit_id(conn)
    _load(db, variant(2, gazette_example={"rights_class": "metadata_only"}))
    rows = audits_since(conn, before)
    assert [(r[1], r[2], r[3]) for r in rows] == [
        ("outlet.rights", "outlet", GAZETTE), ("registry.load", "registry_version", "2"),
    ]  # fmt: skip
    assert rows[0][4]["rights_class"] != "metadata_only" and rows[0][5]["rights_class"] == "metadata_only"

    before = last_audit_id(conn)
    _load(db, variant(3, gazette_example={"rights_class": "metadata_only", "outlet_name": "Renamed Gazette"}))
    rows = audits_since(conn, before)
    assert [(r[1], r[3]) for r in rows] == [("registry.update", GAZETTE), ("registry.load", "3")]


def test_outlet_flag_writes_outlet_rights_with_the_flag_old_and_new_and_the_reason(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "outlet", "flag", GAZETTE, "blurb_off", "on", "--reason", "publisher asked") == 0
    [row] = audits_since(conn, before)
    assert row[:6] == (ACTOR, "outlet.rights", "outlet", GAZETTE, {"blurb_off": False},
                       {"blurb_off": True, "reason": "publisher asked"})  # fmt: skip


# ---- suppression.apply, suppression.lift, suppression.erase_pointer -------------------------------------------------


@pytest.mark.parametrize("effect", ["remove", "ai_off", "blurb_off"])
def test_suppression_apply_names_the_suppression_id_and_holds_no_url(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch, effect: str
) -> None:
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "suppression", "apply", "--document", doc_ref(docs["a"]), "--effect", effect,
                    "--basis", "policy", "--reason", "policy review") == 0  # fmt: skip
    rows = audits_since(conn, before)
    sid = scalar(conn, "SELECT suppression_id::text FROM suppressions")
    assert [r[:5] for r in rows] == [(ACTOR, "suppression.apply", "suppression", sid, None)]
    assert rows[0][5]["reason"] == "policy review" and rows[0][5]["scope"] == "document"
    _no_url(rows)
    _no_url(conn.execute("SELECT object_id, old_value, new_value FROM audit_log WHERE actor = %s", [ACTOR]).fetchall())


def test_suppression_lift_names_the_lift_row_and_the_rows_it_lifts(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert es_admin(db, monkeypatch, "suppression", "apply", "--document", doc_ref(docs["a"]), "--effect", "remove",
                    "--basis", "policy", "--reason", "first") == 0  # fmt: skip
    sid = str(scalar(conn, "SELECT suppression_id FROM suppressions"))
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "suppression", "lift", sid, "--reason", "reviewed again") == 0
    [row] = audits_since(conn, before)
    lift = str(scalar(conn, "SELECT suppression_id FROM suppressions WHERE is_lift"))
    assert row[:5] == (ACTOR, "suppression.lift", "suppression", lift, None)
    assert (row[5]["lifts"], row[5]["reason"]) == ([sid], "reviewed again")
    _no_url([row])


def test_suppression_erase_pointer_names_each_erased_row_and_the_privacy_request_that_erased_it(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q-73 through ``suppression apply``: a ``privacy_request`` over a hash whose earlier row kept a WARC pointer
    erases it with one ``suppression.erase_pointer`` row (§2.7)."""
    assert es_admin(db, monkeypatch, "suppression", "apply", "--document", doc_ref(docs["a"]), "--effect", "remove",
                    "--basis", "policy", "--reason", "first") == 0  # fmt: skip
    first = str(scalar(conn, "SELECT suppression_id FROM suppressions"))
    assert scalar(conn, "SELECT origin_path IS NOT NULL FROM suppressions") is True
    ref = legal_row(conn, "privacy_request")
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "suppression", "apply", "--url", "https://" + DOCUMENTS["a"][1], "--effect",
                    "remove", "--basis", "privacy_request", "--reason", "erasure", "--request", ref) == 0  # fmt: skip
    second = str(scalar(conn, "SELECT suppression_id FROM suppressions WHERE basis = 'privacy_request'"))
    rows = audits_since(conn, before)
    assert [(r[1], r[3]) for r in rows] == [("suppression.erase_pointer", first), ("suppression.apply", second)]
    assert rows[0][:6] == (ACTOR, "suppression.erase_pointer", "suppression", first, {"pointer": True},
                           {"pointer": False, "erased_by": second})  # fmt: skip
    assert (rows[1][5]["erased"], rows[1][5]["request_ref"]) == (1, ref)
    assert scalar(conn, "SELECT origin_path FROM suppressions WHERE suppression_id = %s", [first]) is None
    _no_url(rows)


# ---- legal.decide -------------------------------------------------------------------------------------------------


def test_legal_decide_names_the_request_with_the_old_and_new_state(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """Intake (no old state), then each transition with its old and new state and the reason; the requester's
    details never enter the row."""
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "legal", "add", "--kind", "other", "--name", "Fixture Requester", "--email",
                    "requester@example.org") == 0  # fmt: skip
    request = str(scalar(conn, "SELECT request_id FROM legal_requests"))
    assert es_admin(db, monkeypatch, "legal", "state", request, "accepted", "--reason", "order verified") == 0
    assert es_admin(db, monkeypatch, "legal", "state", request, "closed", "--reason", "done") == 0
    rows = audits_since(conn, before)
    assert [r[:5] for r in rows] == [
        (ACTOR, "legal.decide", "legal_request", request, None),
        (ACTOR, "legal.decide", "legal_request", request, {"state": "received"}),
        (ACTOR, "legal.decide", "legal_request", request, {"state": "accepted"}),
    ]
    assert rows[0][5]["state"] == "received"
    assert rows[1][5] == {"state": "accepted", "reason": "order verified"}
    assert rows[2][5] == {"state": "closed", "reason": "done"}
    assert "Fixture Requester" not in str(rows) and "requester@example.org" not in str(rows)
    capfd.readouterr()
    assert (
        es_admin(db, monkeypatch, "legal", "state", request, "received", "--reason", "reopen") == 1
    )  # closed is final
    assert len(audits_since(conn, before)) == 3


# ---- ai_output.purge ----------------------------------------------------------------------------------------------


def test_ai_output_purge_names_the_document_id(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "ai-output", "purge", doc_ref(docs["b"]), "--reason", "report 3") == 0
    [row] = audits_since(conn, before)
    assert row[:5] == (ACTOR, "ai_output.purge", "document", doc_ref(docs["b"]), None)
    assert row[5]["reason"] == "report 3"
    _no_url([row])


# ---- account and key operations (§8.12) ---------------------------------------------------------------------------


def test_account_and_key_operations_name_the_account_or_key(
    db: Database, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    account, [first, second] = new_account(db, 4701, keys=2)
    acc = format_id(IdPrefix.ACCOUNT, account)
    keys = [format_id(IdPrefix.KEY, k.key_id) for k in (first, second)]
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "key", "revoke", keys[0]) == 0
    assert es_admin(db, monkeypatch, "account", "suspend", acc, "--reason", "abuse report") == 0
    assert es_admin(db, monkeypatch, "account", "unsuspend", acc, "--reason", "appeal") == 0
    assert es_admin(db, monkeypatch, "account", "terminate", acc, "--reason", "repeat infringer") == 0
    rows = audits_since(conn, before)
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        (ACTOR, "key_revoke", "api_key", keys[0]),
        (ACTOR, "account.suspend", "account", acc),
        (ACTOR, "account.unsuspend", "account", acc),
        (ACTOR, "key_revoke", "api_key", keys[1]),
        (ACTOR, "account.terminate", "account", acc),
    ]
    assert [r[5]["reason"] for r in rows] == ["operator", "abuse report", "appeal", "account_deleted",
                                              "repeat infringer"]  # fmt: skip
    assert rows[0][4] == {"status": "active"} and rows[0][5]["status"] == "revoked"
    assert (rows[1][4], rows[2][4]) == ({"status": "active"}, {"status": "suspended"})
    assert "fixture-4701" not in str(rows) and "4701" not in json.dumps([r[4:6] for r in rows])
