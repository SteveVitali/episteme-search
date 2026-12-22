"""The AI-output report path through ``es-admin`` as ``es_api`` (spec Part 02 §2.9 "AI-output reports", §2.5, §2.8;
Part 08 §8.12; REQ-B2-36; M4b.4 deliverable 5).

``ai-output purge <doc_id> --reason`` deletes the document's ``summaries`` row and writes one ``ai_output.purge`` audit
row naming the document by its id, never its URL; ``--ai-off`` adds the document-scope ``ai_off`` suppression with
basis ``policy`` in the same transaction; the outlet scope is ``outlet flag <domain> summary_disabled on``. A purge
citing a request that is not accepted, or naming no stored document, is refused and writes nothing. Documents are
synthetic rows over the test registry's reserved names.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pytest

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
    stored_documents,
)
from tests.support.database import Database
from tests.support.search import scalar


@pytest.fixture
def docs(db: Database, conn: Conn) -> dict[str, UUID]:
    return stored_documents(db, conn)


def _summaries(conn: Conn) -> set[UUID]:
    return {r[0] for r in conn.execute("SELECT document_id FROM summaries").fetchall()}


def _suppressions(conn: Conn) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT scope::text, scope_document_id, effect::text, basis::text, actor, reason, request_ref, received_at "
        "FROM suppressions ORDER BY suppression_id"
    ).fetchall()


def _no_url(rows: list[tuple[Any, ...]]) -> None:
    """§2.9 "Audit": rows hold ids and hashes, never the URL of a suppressed document."""
    text = json.dumps([[str(v) for v in r] for r in rows])
    for _, key in DOCUMENTS.values():
        assert key not in text
    assert "https://" not in text


def test_purge_deletes_the_summary_and_writes_one_audit_row_naming_the_document_id(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = last_audit_id(conn)
    assert (
        es_admin(db, monkeypatch, "ai-output", "purge", doc_ref(docs["a"]), "--reason", "report 17: false quote") == 0
    )
    assert _summaries(conn) == {docs["b"], docs["t"]}
    assert _suppressions(conn) == []  # no --ai-off: no suppression
    assert scalar(conn, "SELECT ai_input::text FROM documents WHERE document_id = %s", [docs["a"]]) == "allow"
    rows = audits_since(conn, before)
    assert [r[:5] for r in rows] == [(ACTOR, "ai_output.purge", "document", doc_ref(docs["a"]), None)]
    assert rows[0][5]["reason"] == "report 17: false quote"
    assert (rows[0][5]["summary_deleted"], rows[0][5]["ai_off"]) == (True, False)
    _no_url(rows)


def test_purge_of_a_document_without_a_summary_is_refused_unless_ai_off(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    conn.execute("DELETE FROM summaries WHERE document_id = %s", [docs["a"]])
    before = last_audit_id(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "ai-output", "purge", doc_ref(docs["a"]), "--reason", "report") == 1
    assert "no summary to purge" in capfd.readouterr().err
    assert audits_since(conn, before) == [] and _suppressions(conn) == []

    assert es_admin(db, monkeypatch, "ai-output", "purge", doc_ref(docs["a"]), "--reason", "report", "--ai-off") == 0
    [(scope, document, effect, basis, actor, reason, request_ref, _)] = _suppressions(conn)
    assert (scope, document, effect, basis, actor, reason, request_ref) == (
        "document", docs["a"], "ai_off", "policy", ACTOR, "report", None,
    )  # fmt: skip
    rows = audits_since(conn, before)
    assert [r[1] for r in rows] == ["suppression.apply", "ai_output.purge"]
    assert (rows[1][5]["summary_deleted"], rows[1][5]["ai_off"]) == (False, True)


def test_ai_off_adds_the_document_scope_suppression_with_basis_policy_in_the_same_transaction(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """§2.9: the purge "can add a document-scope ``ai_off`` suppression with basis ``policy``"; one transaction: the
    audit rows share the transaction's ``now()``, and so does the suppression's ``received_at``."""
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "ai-output", "purge", doc_ref(docs["a"]), "--reason", "report 18",
                    "--ai-off") == 0  # fmt: skip
    assert _summaries(conn) == {docs["b"], docs["t"]}
    [(scope, document, effect, basis, actor, _, _, received_at)] = _suppressions(conn)
    assert (scope, document, effect, basis, actor) == ("document", docs["a"], "ai_off", "policy", ACTOR)
    state = conn.execute("SELECT ai_input::text, ai_input_basis::text FROM documents WHERE document_id = %s",
                         [docs["a"]]).fetchone()  # fmt: skip
    assert state == ("deny", "suppression")
    rows = audits_since(conn, before)
    assert [(r[1], r[2]) for r in rows] == [("suppression.apply", "suppression"), ("ai_output.purge", "document")]
    sid = scalar(conn, "SELECT suppression_id::text FROM suppressions")
    assert rows[0][3] == sid and rows[1][3] == doc_ref(docs["a"])
    assert rows[0][5]["scope"] == "document" and rows[0][5]["basis"] == "policy"
    assert rows[0][6] == rows[1][6] == received_at  # one transaction
    _no_url(rows)


def test_both_scopes_the_document_by_ai_off_and_the_outlet_by_summary_disabled(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-B2-36's "both scopes": the document scope (``--ai-off``) and the outlet scope (``outlet flag <domain>
    summary_disabled on``), which re-resolves the outlet's documents and deletes their summaries (§2.5)."""
    assert es_admin(db, monkeypatch, "ai-output", "purge", doc_ref(docs["a"]), "--reason", "doc", "--ai-off") == 0
    assert _summaries(conn) == {docs["b"], docs["t"]}
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "outlet", "flag", GAZETTE, "summary_disabled", "on", "--reason", "outlet") == 0
    assert _summaries(conn) == {docs["t"]}  # the other outlet's summary stays
    assert scalar(conn, "SELECT summary_disabled FROM outlets WHERE domain = %s", [GAZETTE]) is True
    rows = audits_since(conn, before)
    assert [r[:5] for r in rows] == [(ACTOR, "outlet.rights", "outlet", GAZETTE, {"summary_disabled": False})]
    assert rows[0][5] == {"summary_disabled": True, "reason": "outlet"}


@pytest.mark.parametrize("state", ["received", "needs_info", "rejected"])
@pytest.mark.parametrize("ai_off", [False, True])
def test_a_purge_citing_a_request_that_is_not_accepted_is_refused_and_writes_nothing(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch, *,
    capfd: pytest.CaptureFixture[str], state: str, ai_off: bool,
) -> None:  # fmt: skip
    """§8.10: a ``request_ref`` names an ``accepted`` request (REQ-B2-22)."""
    ref = legal_row(conn, "ai_output_report", state)
    before = last_audit_id(conn)
    capfd.readouterr()
    argv = ["ai-output", "purge", doc_ref(docs["a"]), "--reason", "report", "--request", ref]
    assert es_admin(db, monkeypatch, *argv, *(["--ai-off"] if ai_off else [])) == 1
    assert "only an accepted request is acted on" in capfd.readouterr().err
    assert _summaries(conn) == set(docs.values())
    assert audits_since(conn, before) == [] and _suppressions(conn) == []


def test_a_purge_citing_an_accepted_report_records_it(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = legal_row(conn, "ai_output_report")
    before = last_audit_id(conn)
    assert es_admin(db, monkeypatch, "ai-output", "purge", doc_ref(docs["a"]), "--reason", "report", "--request", ref,
                    "--ai-off") == 0  # fmt: skip
    [*_, purge] = audits_since(conn, before)
    assert purge[5]["request_ref"] == ref
    sid = scalar(conn, "SELECT suppression_id FROM suppressions")
    assert scalar(conn, "SELECT request_ref FROM suppressions") == ref
    assert scalar(conn, "SELECT suppression_ids FROM legal_requests WHERE request_id = %s", [ref]) == [sid]


@pytest.mark.parametrize(
    ("target", "message"),
    [("doc_01900000-0000-7000-8000-00000000abcd", "no stored document"), ("doc_not-an-id", ""),
     ("acc_01900000-0000-7000-8000-000000000000", "")],
)  # fmt: skip
def test_an_unknown_or_malformed_document_id_is_refused(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch, *,
    capfd: pytest.CaptureFixture[str], target: str, message: str,
) -> None:  # fmt: skip
    before = last_audit_id(conn)
    capfd.readouterr()
    assert es_admin(db, monkeypatch, "ai-output", "purge", target, "--reason", "report", "--ai-off") == 1
    assert message in capfd.readouterr().err
    assert _summaries(conn) == set(docs.values())
    assert audits_since(conn, before) == [] and _suppressions(conn) == []
