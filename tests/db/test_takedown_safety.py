"""A decided takedown's timing, and the safety-record call points of M4b.4's commands (spec Part 02 §2.9 "Targets";
Part 08 §8.12; Part 03 §3.11.1; REQ-B2-21, REQ-C6-31; M4b.4, ADR-070; D-M4b.4-4).

- **Timing** (REQ-B2-21's "a decided suppression applies on every path within 60 s"): a DMCA notice entered, accepted
  and applied through ``es-admin``; the very next read, with no wait, answers 404 for the document, and the whole
  sequence takes far less than 60 s. A suppression is effective at its commit (§2.8 "Read").
- **Call points**: each command saves its safety record inside its transaction through ``save_record``. A failure
  rolls back ``suppression apply``, ``ai-output purge`` and ``account terminate`` with nothing written; ``account
  suspend`` commits all the same (Q-93) and reports the record unsaved. The function is ``UNWIRED`` until M4c.5a; a
  recording double stands in for it here.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import UUID

import psycopg
import pytest

from es.ops import accounts, content
from es.ops.accounts import AccountCommandError
from es.ops.content import ContentCommandError
from tests.db.test_es_admin_commands import (
    DOCUMENTS,
    Conn,
    as_api,
    doc_ref,
    es_admin,
    new_account,
    stored_documents,
)
from tests.support.database import Database
from tests.support.search import scalar


class _Recording:
    """A safety-record function that records each call, or fails every call."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    async def save(
        self, conn: psycopg.AsyncConnection[Any], *, op: str, table_name: str, pk: str, image: Any, **_: Any
    ) -> bool:
        self.calls.append((op, table_name))
        if self.fail:
            raise RuntimeError("upload failed")
        return True


@pytest.fixture
def docs(db: Database, conn: Conn) -> dict[str, UUID]:
    return stored_documents(db, conn)


def test_a_decided_dmca_notice_is_gone_on_the_next_read_well_within_60_s(
    db: Database, conn: Conn, docs: dict[str, UUID], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """Every read path hydrates through ``listable_documents`` (§2.8 "Enforcement points"; M1.7b's property test covers
    REST and MCP over that view), so the view and the summary are what this reads."""

    def listable(name: str) -> int:
        return int(scalar(conn, "SELECT count(*) FROM listable_documents WHERE document_id = %s", [docs[name]]))

    assert (listable("a"), listable("b")) == (1, 1)
    started = time.monotonic()
    url = "https://" + DOCUMENTS["a"][1]
    elements = [arg for e in ("i", "ii", "iii", "iv", "v", "vi") for arg in ("--element", e)]
    assert es_admin(db, monkeypatch, "legal", "add", "--kind", "dmca_notice", "--url", url, *elements) == 0
    request_id = str(scalar(conn, "SELECT request_id FROM legal_requests"))
    assert es_admin(db, monkeypatch, "legal", "state", request_id, "accepted", "--reason", "valid notice") == 0
    assert es_admin(db, monkeypatch, "suppression", "apply", "--document", doc_ref(docs["a"]), "--effect", "remove",
                    "--basis", "dmca_notice", "--reason", "notice", "--request", request_id) == 0  # fmt: skip
    assert listable("a") == 0  # the next read, no wait
    assert time.monotonic() - started < 60
    assert scalar(conn, "SELECT count(*) FROM summaries WHERE document_id = %s", [docs["a"]]) == 0
    assert listable("b") == 1  # only what the notice lists
    capfd.readouterr()


def test_suppression_apply_and_ai_output_purge_save_their_records_and_roll_back_when_the_save_fails(
    db: Database, conn: Conn, docs: dict[str, UUID]
) -> None:
    ok = _Recording()
    scope = content.parse_scope(document=doc_ref(docs["a"]))
    as_api(db, lambda c: content.suppression_apply(c, scope, "ai_off", "policy", reason="r", safety=ok))
    as_api(db, lambda c: content.ai_output_purge(c, doc_ref(docs["b"]), reason="r", safety=ok))
    assert ok.calls == [("suppress", "suppressions"), ("purge_output", "summaries")]
    before = (scalar(conn, "SELECT count(*) FROM suppressions"), scalar(conn, "SELECT count(*) FROM summaries"),
              scalar(conn, "SELECT count(*) FROM audit_log"))  # fmt: skip
    failing = _Recording(fail=True)
    scope_t = content.parse_scope(document=doc_ref(docs["t"]))
    with pytest.raises(Exception, match=r"safety record|upload"):
        as_api(db, lambda c: content.suppression_apply(c, scope_t, "remove", "policy", reason="r", safety=failing))
    with pytest.raises(Exception, match=r"safety record|upload"):
        as_api(db, lambda c: content.ai_output_purge(c, doc_ref(docs["t"]), reason="r", safety=failing))
    after = (scalar(conn, "SELECT count(*) FROM suppressions"), scalar(conn, "SELECT count(*) FROM summaries"),
             scalar(conn, "SELECT count(*) FROM audit_log"))  # fmt: skip
    assert after == before


def test_a_suspension_commits_without_its_record_and_a_termination_does_not(db: Database, conn: Conn) -> None:
    account, _ = new_account(db, 7_000_001, keys=1)
    ref = f"fixture-{7_000_001}"
    done = as_api(db, lambda c: accounts.account_suspend(c, ref, reason="abuse", safety=_Recording(fail=True)))
    assert (done.account_id, done.record_saved) == (account, False)
    assert scalar(conn, "SELECT status::text FROM accounts WHERE account_id = %s", [account]) == "suspended"
    audit = scalar(conn, "SELECT new_value FROM audit_log WHERE action = 'account.suspend'")
    assert audit["safety_record"] is False
    with pytest.raises(Exception, match=r"safety record|upload"):
        as_api(db, lambda c: accounts.account_terminate(c, ref, reason="abuse", identity_key=b"k" * 32,
                                                        safety=_Recording(fail=True)))  # fmt: skip
    assert scalar(conn, "SELECT count(*) FROM accounts WHERE account_id = %s", [account]) == 1
    assert scalar(conn, "SELECT count(*) FROM banned_identities") == 0
    with pytest.raises(AccountCommandError):
        as_api(db, lambda c: accounts.account_suspend(c, ref, reason="again"))  # already suspended
    with pytest.raises(ContentCommandError):
        as_api(db, lambda c: content.ai_output_purge(c, "doc_not-an-id", reason="r"))
