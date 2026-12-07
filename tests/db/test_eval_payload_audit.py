"""The payload audit on Postgres, with canaries (spec Part 10 §10.8 "Judge view", §10.15 "Inputs"; Part 02 §2.10;
Part 11 §11.5.2's ``DENY_BODY`` and ``DENY_TEASER`` rows; REQ-D3-09, REQ-F3-16; M1.8a AC-2 and AC-4).

One corpus holds a canary per class: an allowed full-text document (the positive control), a denied full-text document
(``DENY_BODY`` in its body, headline and description), an allowed teaser-only document (its headline and teaser), a
denied teaser-only document (``DENY_TEASER`` in its headline and description), a removed document, a document
published after the evaluation watermark, and user data (an account's login and a monitor's query). Every payload
builder reads them through ``read_documents`` and sends to the fake judges and labelers; the fakes' request snapshots
are then scanned. Only the allowed full text reaches every purpose; the allowed teaser reaches relevance only; nothing
else reaches any. Synthetic text (I-6); no network, no real client.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from es_eval import spend, vendors
from es_eval.audit import (
    AuthoredItem,
    ClaudeOutput,
    DocumentView,
    Payload,
    PayloadRefusedError,
    Purpose,
    answer_label_payload,
    audit,
    drafting_payload,
    faithfulness_payload,
    read_documents,
    relevance_payload,
)
from es_eval.fakes import FakeGemini, FakeOpenAI
from es_eval.fingerprint import CalibrationBook, JudgeKey, Prompt
from es_eval.judges import ROLES, open_session
from es_eval.spend import PlannedCall, SpendLedger

from es.clock import FakeClock
from tests.db.search_rows import Doc, outlet, remove, store
from tests.support.eval_record import write_passing_record

type Conn = psycopg.Connection[Any]

# One invented word per class (§11.5.2): no stemmer or normalizer splits it.
ALLOWED = "evcanaryallow1"
DENY_BODY = "evcanarydenybody2"
TEASER = "evcanaryteaser3"
DENY_TEASER = "evcanarydenyteaser4"
REMOVED = "evcanaryremoved5"
LATE = "evcanarylate6"
USER = "evcanaryuser7"
NEVER = (DENY_BODY, DENY_TEASER, REMOVED, LATE, USER)
FILLER = "Officials met on Monday and spoke with residents for about an hour about the schedule."

REL = Prompt("rel-1", "Grade each document 0 to 3 for the query.")
DRAFT = Prompt("draft-1", "Draft one query these documents answer.")
FAITH = Prompt("faith-1", "Label each sentence of the answer against its citations.")
LABEL = Prompt("lab-1", "Label each sentence: supported, partial, unsupported or contradicted.")
QUERY = AuthoredItem("gs-t-001", "harbor ferry schedule")
ANSWER = ClaudeOutput("ask-001", "The ferry runs hourly.")
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["ok"],
    "properties": {"ok": {"type": "boolean"}},
}


def _now(conn: Conn) -> datetime:
    row = conn.execute("SELECT now()").fetchone()
    assert row is not None
    return row[0]  # type: ignore[no-any-return]


def _corpus(conn: Conn) -> tuple[dict[str, UUID], int]:
    """The documents by class, and the evaluation watermark (taken before the late document is published)."""
    when = _now(conn) - timedelta(days=2)
    source = outlet(conn, "harbor.example")
    allow, deny, teaser, deny_teaser, gone = store(conn, source, [
        Doc(f"Ferry timetable {ALLOWED}", when, f"{ALLOWED} {FILLER}", f"Schedule note {ALLOWED}"),
        Doc(f"Ferry fares {DENY_BODY}", when, f"{DENY_BODY} {FILLER}", f"Fares {DENY_BODY}", ai_input="deny"),
        Doc(f"Ferry strike {TEASER}", when, None, f"Teaser {TEASER}"),
        Doc(f"Ferry repairs {DENY_TEASER}", when, None, f"Teaser {DENY_TEASER}", ai_input="deny"),
        Doc(f"Ferry route {REMOVED}", when, f"{REMOVED} {FILLER}", f"Route {REMOVED}"),
    ])  # fmt: skip
    remove(conn, [gone])
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    watermark = int(row[0])
    [late] = store(conn, source, [Doc(f"Ferry late {LATE}", when, f"{LATE} {FILLER}", f"Late {LATE}")])
    account = conn.execute(
        "INSERT INTO accounts (tos_accepted_at, eligibility_affirmed_at, github_user_id, account_id, github_login, "
        "tos_version) VALUES (now(), now(), 4242, uuidv7(), %s, 'test') RETURNING account_id",
        [USER],
    ).fetchone()
    assert account is not None
    conn.execute(
        "INSERT INTO monitors (watch_from, monitor_id, account_id, channel, name, q, query_tsq) "
        "VALUES (0, uuidv7(), %s, 'poll', 'synthetic', %s, to_tsquery('english', 'ferry'))",
        [account[0], f"ferry {USER}"],
    )
    ids = {"allow": allow, "deny": deny, "teaser": teaser, "deny_teaser": deny_teaser, "removed": gone, "late": late}
    return ids, watermark


class Judges:
    """Fake sessions for every role, on a passing stand-in vendor record, a scratch ledger and book, pinned to the
    run's watermark."""

    def __init__(self, tmp_path: Path, watermark: int) -> None:
        self.watermark = watermark
        self.record = vendors.load_record(write_passing_record(tmp_path))
        self.prices = spend.read_prices(write_passing_record(tmp_path))
        self.ledger = SpendLedger(tmp_path / "ledger.jsonl")
        self.book = CalibrationBook(tmp_path / "calibration.jsonl")
        self.fakes: dict[str, FakeOpenAI | FakeGemini] = {}

    def run(self, role: str, prompt: Prompt, payloads: list[Any]) -> FakeOpenAI | FakeGemini:
        the_role = ROLES[role]
        fake: FakeOpenAI | FakeGemini = (
            FakeGemini(answer=lambda _r: {"ok": True}) if the_role.provider == "google"
            else FakeOpenAI(returned=the_role.model, answer=lambda _r: {"ok": True})
        )  # fmt: skip
        if the_role.calibrated:
            key = JudgeKey.of(role, the_role.model, prompt, the_role.efforts[0])
            self.book.append(_CLOCK, key, model_returned=the_role.model, verdict="pass", run_id="cal")
        session = open_session(
            run_id=f"audit-{role}", role=role, prompt=prompt, schema_name="ok", schema=SCHEMA,
            plan=PlannedCall("2", the_role.provider, the_role.model, 4_000, 100, count=len(payloads), batch=True),
            connect=lambda: fake, watermark=self.watermark, record=self.record, book=self.book, ledger=self.ledger,
            prices=self.prices, clock=_CLOCK,
        )  # fmt: skip
        session.judge_batch(payloads)
        self.fakes[role] = fake
        return fake


_CLOCK = FakeClock(datetime.fromisoformat("2026-09-25T12:00:00+00:00"))


def test_only_eligible_text_and_relevance_teasers_reach_any_evaluation_vendor(conn: Conn, tmp_path: Path) -> None:
    ids, watermark = _corpus(conn)
    every = list(ids.values())
    relevance = read_documents(conn, every, watermark, Purpose.RELEVANCE)
    eligible = read_documents(conn, every, watermark, Purpose.FAITHFULNESS)
    assert set(relevance) == {ids["allow"], ids["teaser"]}
    assert set(eligible) == {ids["allow"]}
    assert relevance[ids["teaser"]].body is None and relevance[ids["teaser"]].teaser_only

    judges = Judges(tmp_path, watermark)
    cited = list(eligible.values())
    runs = {
        "relevance": judges.run("relevance", REL, [relevance_payload(REL, QUERY, list(relevance.values()))]),
        "drafting": judges.run("drafting", DRAFT, [drafting_payload(DRAFT, cited)]),
        "faithfulness": judges.run("faithfulness", FAITH, [faithfulness_payload(FAITH, QUERY, ANSWER, cited)]),
        "label-sol": judges.run("label-sol", LABEL, [answer_label_payload(LABEL, QUERY, ANSWER, cited)]),
        "label-carbon": judges.run("label-carbon", LABEL, [answer_label_payload(LABEL, QUERY, ANSWER, cited)]),
    }
    for role, fake in runs.items():
        assert fake.requests, role
        assert fake.saw(ALLOWED), role  # the positive control: eligible text reaches every purpose
        assert not [word for word in NEVER if fake.saw(word)], role
        assert fake.saw(TEASER) is (role == "relevance"), role  # teaser text: relevance only
    teaser_part = runs["relevance"].requests[0]["input"]
    assert f"Headline: Ferry strike {TEASER}\nTeaser: Teaser {TEASER}" in teaser_part


def test_a_document_list_read_for_another_purpose_never_holds_teaser_text(conn: Conn) -> None:
    ids, watermark = _corpus(conn)
    for purpose in (Purpose.DRAFTING, Purpose.FAITHFULNESS, Purpose.ANSWER_LABEL):
        views = read_documents(conn, list(ids.values()), watermark, purpose)
        assert all(not view.teaser_only for view in views.values()), purpose


def test_the_audit_refuses_teaser_text_outside_relevance(conn: Conn) -> None:
    ids, watermark = _corpus(conn)
    teaser = read_documents(conn, [ids["teaser"]], watermark, Purpose.RELEVANCE)[ids["teaser"]]
    with pytest.raises(PayloadRefusedError, match="teaser part is not an input of faithfulness"):
        faithfulness_payload(FAITH, QUERY, ANSWER, [teaser])
    with pytest.raises(PayloadRefusedError, match="teaser part is not an input of answer_label"):
        answer_label_payload(LABEL, QUERY, ANSWER, [teaser])
    with pytest.raises(PayloadRefusedError, match="teaser part is not an input of drafting"):
        drafting_payload(DRAFT, [teaser])
    with pytest.raises(PayloadRefusedError, match="claude part is not an input of relevance"):
        audit(Payload(Purpose.RELEVANCE, REL, (QUERY, ANSWER)))


def test_the_audit_refuses_a_view_it_did_not_read_or_that_changed_since(conn: Conn) -> None:
    ids, watermark = _corpus(conn)
    view = read_documents(conn, [ids["allow"]], watermark, Purpose.FAITHFULNESS)[ids["allow"]]
    faithfulness_payload(FAITH, QUERY, ANSWER, [view])  # as read: admitted
    tampered = replace(view, body=f"{view.body} {USER}")
    with pytest.raises(PayloadRefusedError, match="was not read by read_documents"):
        faithfulness_payload(FAITH, QUERY, ANSWER, [tampered])
    forged = DocumentView(ids["deny"], False, "x", view.published_at, DENY_BODY, None, DENY_BODY, watermark, "")
    with pytest.raises(PayloadRefusedError, match="was not read by read_documents"):
        faithfulness_payload(FAITH, QUERY, ANSWER, [forged])
    with pytest.raises(PayloadRefusedError, match="a canary reached it"):
        audit(Payload(Purpose.DRAFTING, DRAFT, (view,)), forbidden=[ALLOWED])


def test_the_judge_view_shows_the_first_600_words_or_2000_for_deep_detail(conn: Conn) -> None:
    source = outlet(conn, "long.example")
    when = _now(conn) - timedelta(days=1)
    words = [f"w{i}" for i in range(2_500)]
    [doc] = store(conn, source, [Doc("Long report", when, " ".join(words), "A long one")])
    row = conn.execute("SELECT max(ingest_seq) FROM documents").fetchone()
    assert row is not None
    view = read_documents(conn, [doc], int(row[0]), Purpose.RELEVANCE)[doc]
    text = relevance_payload(REL, QUERY, [view]).text
    assert "w599" in text and "w600" not in text
    deep = relevance_payload(REL, QUERY, [view], words=2_000).text
    assert "w1999" in deep and "w2000" not in deep
    with pytest.raises(PayloadRefusedError, match="600 or 2000"):
        relevance_payload(REL, QUERY, [view], words=900)


def test_user_data_named_as_forbidden_is_refused_in_any_part(conn: Conn) -> None:
    """User data has no reader here; a caller that wraps it in a typed part anyway is stopped by the canary scan,
    which every builder takes."""
    ids, watermark = _corpus(conn)
    cited = list(read_documents(conn, [ids["allow"]], watermark, Purpose.FAITHFULNESS).values())
    leaked = ClaudeOutput("ask-002", f"Your monitor ferry {USER} matched.")
    with pytest.raises(PayloadRefusedError, match="a canary reached it"):
        faithfulness_payload(FAITH, QUERY, leaked, cited, forbidden=NEVER)
    with pytest.raises(PayloadRefusedError, match="a canary reached it"):
        relevance_payload(REL, AuthoredItem("gs-t-002", f"ferry {USER}"), cited, forbidden=NEVER)
    faithfulness_payload(FAITH, QUERY, ANSWER, cited, forbidden=NEVER)  # the clean payload passes


def test_one_run_reads_its_documents_at_one_watermark(conn: Conn, tmp_path: Path) -> None:
    ids, watermark = _corpus(conn)
    at_run = read_documents(conn, [ids["allow"]], watermark, Purpose.FAITHFULNESS)[ids["allow"]]
    later = read_documents(conn, [ids["allow"]], watermark + 1, Purpose.FAITHFULNESS)[ids["allow"]]
    with pytest.raises(PayloadRefusedError, match="several watermarks"):
        faithfulness_payload(FAITH, QUERY, ANSWER, [at_run, later])
    assert faithfulness_payload(FAITH, QUERY, ANSWER, [at_run]).watermark == watermark
    judges = Judges(tmp_path, watermark)
    with pytest.raises(ValueError, match=f"not the run's {watermark}"):
        judges.run("faithfulness", FAITH, [faithfulness_payload(FAITH, QUERY, ANSWER, [later])])
