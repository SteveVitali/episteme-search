"""The judge and labeler clients on fakes (spec Part 10 §10.8, §10.10, §10.14, §10.15; REQ-D3-07, REQ-D3-12,
REQ-D3-26, REQ-F3-16; M1.8a AC-1, AC-3, AC-4, AC-6, AC-7; M1.8c AC-4, AC-5). Tier 1: no network, no key, no real
client.

Every session here gets a passing stand-in vendor record (``tests/support/eval_record.py``), its prices, a ledger and
a calibration book in a temporary directory, and a fake transport from ``es_eval.fakes``.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from es_eval import judges, spend, vendors
from es_eval.audit import (
    AuditedPayload,
    AuthoredItem,
    ClaudeOutput,
    Purpose,
    answer_label_payload,
    drafting_payload,
    faithfulness_payload,
    relevance_payload,
)
from es_eval.fakes import FakeOpenAI
from es_eval.fingerprint import CalibrationBook, CalibrationRefusedError, JudgeChangedError, JudgeKey, Prompt
from es_eval.judges import BatchDeletionError, BatchFailedError, open_session
from es_eval.spend import PlannedCall, SpendLedger, SpendRefusedError
from es_eval.vendors import VendorRefusedError

from es.clock import FakeClock
from es.vendors.factory import RealClientRefusedError
from tests.support.eval_record import write_passing_record

CLOCK = FakeClock(datetime(2026, 9, 25, 12, 0, tzinfo=UTC))
REL = Prompt("rel-1", "Grade each document 0 to 3 for the query.")
FAITH = Prompt("faith-1", "Label each sentence of the answer against its citations.")
LABEL = Prompt("lab-1", "Label each sentence: supported, partial, unsupported or contradicted.")
DRAFT = Prompt("draft-1", "Draft one query these documents answer.")
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["grades"],
    "properties": {
        "grades": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "grade"],
                "properties": {"id": {"type": "string"}, "grade": {"type": "integer"}},
            },
        }
    },
}
QUERY = AuthoredItem("gs-t-001", "harbor ferry schedule")
ANSWER = ClaudeOutput("ask-001", "The ferry runs hourly.")
LUNA = "gpt-6-luna-2026-11-01"


def _grades(_request: Any) -> Any:
    return {"grades": [{"id": "d1", "grade": 3}]}


class Env:
    """A run's surroundings in ``tmp_path``: record, prices, ledger, book; ``connected`` counts transports built."""

    def __init__(self, tmp_path: Path) -> None:
        self.record = vendors.load_record(write_passing_record(tmp_path))
        self.prices = spend.read_prices(write_passing_record(tmp_path))
        self.ledger = SpendLedger(tmp_path / "ledger.jsonl")
        self.book = CalibrationBook(tmp_path / "calibration.jsonl")
        self.connected = 0

    def connect(self, transport: Any) -> Callable[[], Any]:
        def build() -> Any:
            self.connected += 1
            return transport

        return build

    def calibrate(self, role: str, prompt: Prompt, returned: str, effort: str | None = None) -> None:
        the_role = judges.ROLES[role]
        key = JudgeKey.of(role, the_role.model, prompt, effort or the_role.efforts[0])
        self.book.append(CLOCK, key, model_returned=returned, verdict="pass", run_id="cal-1")

    def plan(self, role: str, *, count: int = 4, batch: bool = False, line: str = "2") -> PlannedCall:
        the_role = judges.ROLES[role]
        return PlannedCall(line, the_role.provider, the_role.model, 4_000, 800, count=count, batch=batch)

    def session(
        self, role: str, prompt: Prompt, transport: Any, *, calibrated: bool = True, plan: PlannedCall | None = None,
        **kw: Any,
    ) -> judges.JudgeSession:  # fmt: skip
        """A session; a calibrated role is first given a passing record for the fake's returned string."""
        if calibrated and judges.ROLES[role].calibrated and not kw.get("calibrating"):
            self.calibrate(role, prompt, transport.returned, kw.get("effort"))
        return open_session(
            run_id="run-1", role=role, prompt=prompt, schema_name="grades", schema=SCHEMA,
            plan=plan or self.plan(role), connect=self.connect(transport), record=self.record, book=self.book,
            ledger=self.ledger, prices=self.prices, clock=CLOCK, **kw,
        )  # fmt: skip


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def _rel() -> AuditedPayload:
    return relevance_payload(REL, QUERY, [])


# --------------------------------------------------------------------------------------------------------------
# AC-1: request snapshots, Batch deletion, returned model strings


@pytest.mark.parametrize(
    ("role", "prompt", "build"),
    [
        ("relevance", REL, lambda p: relevance_payload(p, QUERY, [])),
        ("faithfulness", FAITH, lambda p: faithfulness_payload(p, QUERY, ANSWER, [])),
    ],
)
def test_a_judge_request_is_store_false_strict_and_effort_low(
    env: Env, role: str, prompt: Prompt, build: Callable[[Prompt], Any]
) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades)
    call = env.session(role, prompt, fake).judge(build(prompt))
    (request,) = fake.requests
    assert request["store"] is False
    assert request["reasoning"] == {"effort": "low"}
    assert request["text"]["format"] == {"type": "json_schema", "name": "grades", "schema": SCHEMA, "strict": True}
    assert request["model"] == judges.ROLES[role].model and request["instructions"] == prompt.text
    assert request["max_output_tokens"] == 800
    assert call is not None and call.output == {"grades": [{"id": "d1", "grade": 3}]}
    assert (call.model_requested, call.model_returned, call.prompt_version) == (request["model"], LUNA, prompt.version)


def test_the_drafter_runs_at_low_and_the_labelers_at_their_highest_level(env: Env) -> None:
    draft = FakeOpenAI(answer=_grades)
    env.session("drafting", DRAFT, draft).judge(drafting_payload(DRAFT, []))
    sol = FakeOpenAI(returned="gpt-6.2-sol", answer=_grades)
    env.session("label-sol", LABEL, sol).judge(answer_label_payload(LABEL, QUERY, ANSWER, []))
    astra = FakeOpenAI(returned="gpt-6.2-astra", answer=_grades)
    env.session("label-astra", LABEL, astra).judge(answer_label_payload(LABEL, QUERY, ANSWER, []))
    assert draft.requests[0]["reasoning"] == {"effort": "low"} and draft.requests[0]["store"] is False
    assert sol.requests[0]["reasoning"] == {"effort": "xhigh"} and sol.requests[0]["store"] is False
    assert astra.requests[0]["reasoning"] == {"effort": "xhigh"} and astra.requests[0]["store"] is False


def test_the_two_answer_labelers_are_distinct_openai_models_neither_the_judge_nor_claude() -> None:
    """§10.8 "Roles", §10.10 (Q-104): Sol and Astra label answers, both on OpenAI; Terra judges and labels nothing."""
    labelers = {name: role for name, role in judges.ROLES.items() if role.purpose is Purpose.ANSWER_LABEL}
    assert set(labelers) == {"label-sol", "label-astra"}
    assert {role.provider for role in labelers.values()} == {"openai"}
    models = [role.model for role in labelers.values()]
    assert len(set(models)) == 2 and judges.ROLES["faithfulness"].model not in models
    assert not any(model.startswith("claude") for model in models)
    assert all(role.calibrated for role in labelers.values())
    assert not any(role.provider == "google" for role in judges.ROLES.values())


def test_an_astra_batch_is_store_false_strict_at_its_recorded_effort_and_deletes_its_files(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1.8c AC-4: Astra's labels go by Batch over /v1/responses, under a record that passes Astra (the stand-in)."""
    fake = FakeOpenAI(returned="gpt-6.2-astra", answer=_grades)
    uploaded: list[bytes] = []
    upload = fake.upload_batch_input

    def recording_upload(content: bytes) -> str:
        uploaded.append(content)
        return upload(content)

    monkeypatch.setattr(fake, "upload_batch_input", recording_upload)
    session = env.session("label-astra", LABEL, fake, plan=env.plan("label-astra", batch=True, line="11"))
    calls = session.judge_batch([answer_label_payload(LABEL, QUERY, ANSWER, [])] * 2)
    assert [c.model_returned for c in calls] == ["gpt-6.2-astra"] * 2 and all(c.batch for c in calls)
    for request in fake.requests:
        assert request["model"] == "gpt-6.2-astra" and request["store"] is False
        assert request["reasoning"] == {"effort": judges.ROLES["label-astra"].efforts[0]} == {"effort": "xhigh"}
        assert request["text"]["format"] == {"type": "json_schema", "name": "grades", "schema": SCHEMA, "strict": True}
        assert request["instructions"] == LABEL.text
    (content,) = uploaded
    assert {line["url"] for line in map(json.loads, content.decode("utf-8").splitlines())} == {"/v1/responses"}
    assert fake.files == {} and fake.deleted == ["file-in-1", "file-out-2"]
    assert {(r.provider, r.model_requested, r.line, r.batch) for r in env.ledger.rows()} == {
        ("openai", "gpt-6.2-astra", "11", True)
    }


def test_a_role_on_another_provider_is_refused_before_any_transport(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Q-104: every evaluation call is OpenAI's. A role naming Google (planted here) is refused by ``open_session``
    before ``connect``, and by the request builder of a session made by hand."""
    planted = judges.Role("label-google", "google", "gemini-x", ("xhigh",), Purpose.ANSWER_LABEL, calibrated=False)
    monkeypatch.setitem(judges.ROLES, "label-google", planted)
    with pytest.raises(ValueError, match="only OpenAI, not google"):
        open_session(
            run_id="r", role="label-google", prompt=LABEL, schema_name="s", schema=SCHEMA,
            plan=PlannedCall("11", "google", "gemini-x", 10, 10), connect=env.connect(None), record=env.record,
            book=env.book, ledger=env.ledger, prices=env.prices,
        )  # fmt: skip
    assert env.connected == 0
    session = env.session("label-sol", LABEL, FakeOpenAI(returned="gpt-6.2-sol", answer=_grades))
    session.role = planted
    with pytest.raises(ValueError, match="only OpenAI, not google"):
        session.request(answer_label_payload(LABEL, QUERY, ANSWER, []))


def test_the_faithfulness_judge_may_be_tried_at_medium_and_nothing_else(env: Env) -> None:
    fake = FakeOpenAI(returned="gpt-6.1-terra", answer=_grades)
    env.session("faithfulness", FAITH, fake, effort="medium").judge(faithfulness_payload(FAITH, QUERY, ANSWER, []))
    assert fake.requests[0]["reasoning"] == {"effort": "medium"}
    with pytest.raises(ValueError, match="runs at low"):
        env.session("relevance", REL, fake, effort="medium")


def test_a_batch_deletes_its_input_and_output_files_after_download(env: Env) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades)
    calls = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True)).judge_batch([_rel()] * 3)
    assert [c.custom_id for c in calls] == ["run-1-1", "run-1-2", "run-1-3"]
    assert all(c.batch and c.model_returned == LUNA for c in calls)
    assert fake.files == {} and fake.deleted == ["file-in-1", "file-out-2"]
    assert all(r["store"] is False for r in fake.requests) and len(fake.requests) == 3
    assert [r.batch for r in env.ledger.rows()] == [True] * 3


def test_a_batch_whose_files_cannot_be_deleted_fails_the_run_after_ledgering_its_calls(env: Env) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades, fail_delete=True)
    session = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True))
    with pytest.raises(BatchDeletionError, match="2 Batch file"):
        session.judge_batch([_rel()] * 2)
    assert len(env.ledger.rows()) == 2  # the calls were paid for: their rows stand


def test_an_expired_batch_ledgers_what_it_finished_and_still_deletes_its_files(env: Env) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades, batch_end="expired", answered=2)
    session = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True))
    with pytest.raises(BatchFailedError, match="expired"):
        session.judge_batch([_rel()] * 3)
    assert fake.deleted == ["file-in-1", "file-out-2"] and fake.files == {}
    assert len(env.ledger.rows()) == 2  # the two answered calls are billed and ledgered
    assert session.failed == ["run-1-3"]


def test_a_batch_lost_while_waiting_is_cancelled_and_named(env: Env) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades, lose_status=True)
    session = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True))
    with pytest.raises(BatchFailedError, match=r"batch-1 lost while waiting \(ConnectionError\)"):
        session.judge_batch([_rel()])
    assert fake.cancelled == ["batch-1"] and fake.deleted == ["file-in-1"]


def test_a_batch_is_journalled_while_it_waits_and_the_journal_dropped_once_ledgered(env: Env, tmp_path: Path) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades)
    journal, seen, status = tmp_path / "journal.json", list[Any](), fake.batch_status

    def watching(batch_id: str) -> Any:
        seen.append(json.loads(journal.read_text(encoding="utf-8")))
        return status(batch_id)

    fake.batch_status = watching  # type: ignore[method-assign]
    session = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True), journal=journal)
    session.judge_batch([_rel()] * 2, tags=["q-1", "q-2"])
    assert seen == [{"batch_id": "batch-1", "input_file_id": "file-in-1", "ids": ["run-1-1", "run-1-2"],
                     "tags": ["q-1", "q-2"]}]  # fmt: skip
    assert not journal.exists() and len(env.ledger.rows()) == 2


def test_a_batch_lost_while_waiting_keeps_its_journal_and_the_next_session_ledgers_it(env: Env, tmp_path: Path) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades, lose_status=True)
    journal = tmp_path / "journal.json"
    session = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True), journal=journal)
    with pytest.raises(BatchFailedError, match="lost while waiting"):
        session.judge_batch([_rel()])
    assert journal.exists() and env.ledger.rows() == []  # a cancelled Batch bills what it finished
    fake.lose_status = False
    again = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True), journal=journal)
    calls = again.resume_batch(json.loads(journal.read_text(encoding="utf-8")))
    assert [c.custom_id for c in calls] == ["run-1-1"] and len(fake.requests) == 1  # collected, not sent again
    assert len(env.ledger.rows()) == 1 and not journal.exists() and fake.files == {}


@pytest.mark.parametrize(
    "first",
    ['{"grades": [{"id": "d1", "gra', ""],  # cut off at the output cap; a refusal (no output text)
)
def test_a_cut_off_or_empty_answer_is_a_failed_call_whose_row_stands_and_the_batch_goes_on(
    env: Env, first: str
) -> None:
    answers = iter([first, '{"grades": []}', '{"grades": []}'])
    fake = FakeOpenAI(returned=LUNA, text=lambda _body: next(answers))
    session = env.session("relevance", REL, fake, plan=env.plan("relevance", batch=True))
    calls = session.judge_batch([_rel()] * 3)
    assert [c.custom_id for c in calls] == ["run-1-2", "run-1-3"]
    assert session.failed == ["run-1-1"] and len(env.ledger.rows()) == 3


def test_an_incomplete_answer_or_one_naming_no_model_is_a_failed_call(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOpenAI(returned=LUNA, answer=_grades)
    session = env.session("drafting", DRAFT, fake, plan=env.plan("drafting", count=3))
    real = fake._response
    monkeypatch.setattr(fake, "_response", lambda body: {**real(body), "status": "incomplete"})
    assert session.judge(drafting_payload(DRAFT, [])) is None
    monkeypatch.setattr(fake, "_response", lambda body: {**real(body), "model": None})
    assert session.judge(drafting_payload(DRAFT, [])) is None
    monkeypatch.setattr(fake, "_response", real)
    assert session.judge(drafting_payload(DRAFT, [])) is not None
    assert session.failed == ["run-1-1", "run-1-2"] and len(env.ledger.rows()) == 3


def test_reports_and_ledger_rows_carry_the_returned_model_strings(env: Env) -> None:
    fake = FakeOpenAI(returned="gpt-6.2-astra-2026-11-20", answer=_grades)
    session = env.session("label-astra", LABEL, fake, plan=env.plan("label-astra", batch=True, line="11"))
    session.judge_batch([answer_label_payload(LABEL, QUERY, ANSWER, [])] * 2)
    report = session.report()
    assert report["model_requested"] == "gpt-6.2-astra" and report["model_returned"] == ["gpt-6.2-astra-2026-11-20"]
    assert report["prompt_version"] == "lab-1" and report["prompt_sha256"] == LABEL.sha256
    assert (report["calls"], report["input_tokens"], report["output_tokens"]) == (2, 200, 40)
    rows = env.ledger.rows()
    assert {(r.model_requested, r.model_returned, r.priced_as) for r in rows} == {
        ("gpt-6.2-astra", "gpt-6.2-astra-2026-11-20", "gpt-6.2-astra")
    }
    assert Decimal(report["usd"]) == sum(Decimal(r.usd) for r in rows) > 0


def test_a_report_counts_only_its_own_sessions_calls(env: Env) -> None:
    """Relevance and drafting both ask Luna in one run: each report holds its own rows only."""
    rel = env.session("relevance", REL, FakeOpenAI(returned=LUNA, answer=_grades))
    draft = env.session("drafting", DRAFT, FakeOpenAI(returned=LUNA, answer=_grades))
    rel.judge(_rel())
    draft.judge(drafting_payload(DRAFT, []))
    draft.judge(drafting_payload(DRAFT, []))
    assert (rel.report()["input_tokens"], draft.report()["input_tokens"]) == (100, 200)
    assert Decimal(rel.report()["usd"]) * 2 == Decimal(draft.report()["usd"])


def test_a_session_sends_no_more_calls_than_it_planned_in_the_mode_it_planned(env: Env) -> None:
    session = env.session("drafting", DRAFT, FakeOpenAI(answer=_grades), plan=env.plan("drafting", count=2))
    session.judge(drafting_payload(DRAFT, []))
    with pytest.raises(SpendRefusedError, match="planned without Batch"):  # Batch is half price: not what was priced
        session.judge_batch([drafting_payload(DRAFT, [])])
    session.judge(drafting_payload(DRAFT, []))
    with pytest.raises(SpendRefusedError, match="3 calls, 2 planned"):
        session.judge(drafting_payload(DRAFT, []))
    batch = env.session("drafting", DRAFT, FakeOpenAI(answer=_grades), plan=env.plan("drafting", batch=True))
    with pytest.raises(SpendRefusedError, match="planned as Batch"):
        batch.judge(drafting_payload(DRAFT, []))


def test_a_call_past_the_planned_tokens_stops_the_session(env: Env) -> None:
    plan = PlannedCall("1", "openai", "gpt-6-luna", 50, 800, count=3)  # the fake bills 100 input tokens a call
    session = env.session("drafting", DRAFT, FakeOpenAI(answer=_grades), plan=plan)
    with pytest.raises(SpendRefusedError, match="past the planned tokens"):
        session.judge(drafting_payload(DRAFT, []))
    assert len(env.ledger.rows()) == 1
    with pytest.raises(SpendRefusedError, match="past the planned tokens"):
        session.judge(drafting_payload(DRAFT, []))
    assert len(env.ledger.rows()) == 1  # nothing more was sent


def test_a_session_sends_only_payloads_audited_for_its_purpose_and_prompt(env: Env) -> None:
    session = env.session("drafting", DRAFT, FakeOpenAI(answer=_grades))
    with pytest.raises(ValueError, match="audited for drafting"):
        session.judge(_rel())
    sealed = drafting_payload(DRAFT, [])
    with pytest.raises(ValueError, match="audited for drafting"):  # built by hand: not sealed by the audit
        session.judge(AuditedPayload(Purpose.DRAFTING, DRAFT, sealed.text, sealed.document_ids))
    with pytest.raises(ValueError, match="with its prompt"):
        session.judge(drafting_payload(REL, []))


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},  # open
        {"type": "object", "additionalProperties": False, "properties": {"a": {"type": "string"}}, "required": []},
        {"type": "object", "additionalProperties": False, "required": ["a"], "properties": {"a": {
            "type": "array", "items": {"type": "object", "properties": {"b": {"type": "string"}}, "required": ["b"]}}}},
    ],
)  # fmt: skip
def test_a_schema_that_is_not_strict_is_refused(env: Env, schema: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="strict schema"):
        open_session(
            run_id="r", role="drafting", prompt=DRAFT, schema_name="s", schema=schema,
            plan=PlannedCall("1", "openai", "gpt-6-luna", 10, 10), connect=env.connect(None), record=env.record,
            book=env.book, ledger=env.ledger, prices=env.prices,
        )  # fmt: skip
    assert env.connected == 0


# --------------------------------------------------------------------------------------------------------------
# AC-3: the fingerprint refusal and the invalidation, through the clients


@pytest.mark.parametrize(("role", "prompt"), [("relevance", REL), ("faithfulness", FAITH), ("label-sol", LABEL)])
def test_a_judge_or_labeler_without_a_passing_calibration_is_refused_before_any_client(
    env: Env, role: str, prompt: Prompt
) -> None:
    with pytest.raises(CalibrationRefusedError):
        env.session(role, prompt, FakeOpenAI(), calibrated=False)
    assert env.connected == 0
    env.session(role, prompt, FakeOpenAI(), calibrating=True)  # the calibration run itself
    assert env.connected == 1


@pytest.mark.parametrize(("role", "prompt"), [("relevance", REL), ("label-astra", LABEL)])
def test_a_call_answered_by_another_model_string_stops_the_run_and_invalidates_the_record(
    env: Env, role: str, prompt: Prompt
) -> None:
    env.calibrate(role, prompt, "calibrated-snapshot")
    fake = FakeOpenAI(returned="new-snapshot", answer=_grades)
    payload = _rel() if role == "relevance" else answer_label_payload(LABEL, QUERY, ANSWER, [])
    with pytest.raises(JudgeChangedError):
        env.session(role, prompt, fake, calibrated=False).judge(payload)
    assert [r.model_returned for r in env.ledger.rows()] == ["new-snapshot"]  # paid, so ledgered
    assert env.book.records()[-1].verdict == "invalidated"
    with pytest.raises(CalibrationRefusedError):
        env.session(role, prompt, fake, calibrated=False)


# --------------------------------------------------------------------------------------------------------------
# AC-4 and AC-6: the vendor gate and the stop rule come before any client


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["openai"].update(verdict="pending"),
        lambda r: r["openai"]["models"]["gpt-6-luna"].update(verdict="pending"),
        lambda r: r.pop("openai"),
    ],
)
def test_an_unrecorded_vendor_is_refused_before_any_client_is_built(env: Env, change: Callable[[Any], Any]) -> None:
    change(env.record)
    with pytest.raises(VendorRefusedError, match="no recorded pass"):
        env.session("drafting", DRAFT, FakeOpenAI())
    assert env.connected == 0


def test_astra_pending_in_the_record_is_refused_before_any_client_is_built(env: Env) -> None:
    """The committed record holds Astra ``pending`` until the operator confirms it (D-M1.8c-1): no Astra call."""
    env.record["openai"]["models"]["gpt-6.2-astra"]["verdict"] = "pending"
    with pytest.raises(VendorRefusedError, match=r"gpt-6\.2-astra: no recorded pass"):
        env.session("label-astra", LABEL, FakeOpenAI(returned="gpt-6.2-astra"))
    assert env.connected == 0


def test_an_estimate_past_the_stop_rule_is_refused_before_any_client_is_built(env: Env) -> None:
    past = spend.CAP_USD - spend.HELD_RESERVE_USD - Decimal("0.25")  # past + 3.25 held leaves $0.25 under the cap
    env.ledger.path.write_text(
        '{"at": "2026-09-25T12:00:00Z", "batch": false, "input_tokens": 1, "line": "4", "model_requested": '
        '"gpt-6.1-terra", "model_returned": "gpt-6.1-terra", "output_tokens": 1, "priced_as": "gpt-6.1-terra", '
        f'"prompt_version": "faith-1", "provider": "openai", "run_id": "past", "usd": "{past}"}}\n',
        encoding="utf-8",
    )
    # A drafting call at 4,000 input and 800 output tokens at the stand-in Luna price costs $0.0008.
    env.session("drafting", DRAFT, FakeOpenAI(), plan=env.plan("drafting", count=312))  # $0.2496
    assert env.connected == 1
    with pytest.raises(SpendRefusedError, match=rf"> \${re.escape(str(spend.CAP_USD))}"):
        env.session("drafting", DRAFT, FakeOpenAI(), plan=env.plan("drafting", count=313))  # $0.2504
    assert env.connected == 1
    with pytest.raises(ValueError, match="all to openai/gpt-6-luna"):
        env.session("drafting", DRAFT, FakeOpenAI(), plan=PlannedCall("1", "openai", "gpt-6.2-sol", 1, 1))
    assert env.connected == 1


# --------------------------------------------------------------------------------------------------------------
# AC-7: no real client in tests, and the SDKs stay under eval/


def test_no_real_client_is_built_in_test_mode() -> None:
    environment = {"ES_EVAL_OPENAI_API_KEY": "k-eval"}
    with pytest.raises(RealClientRefusedError, match="ES_MODE=test"):
        judges.openai_transport(environment)
    with pytest.raises(RealClientRefusedError, match="ES_MODE=drill"):
        judges.openai_transport(environment, mode_source={"ES_MODE": "drill"})
    assert "openai" not in sys.modules and "google.genai" not in sys.modules


def test_no_evaluation_module_exports_a_gemini_symbol() -> None:
    """M1.8c AC-5: the Gemini transport, fake, key and model list are gone, not merely unused (Q-104)."""
    from es_eval import fakes, keys

    for module in (judges, vendors, fakes, keys):
        names = [*getattr(module, "__all__", ()), *vars(module)]
        assert not [n for n in names if "gemini" in n.lower() or "carbon" in n.lower()], module.__name__
    assert not [name for name, role in judges.ROLES.items() if role.provider != "openai"]
