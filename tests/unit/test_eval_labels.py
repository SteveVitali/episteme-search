"""The labeling protocol (M3.8 AC5, AC6; REQ-F3-13, REQ-F3-14; spec Part 10 §10.10 "Reference labels"; ADR-054): blind
payloads, competence, agreement, the settlement screen and the consensus. No network: ``FakeOpenAI``."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from es_eval import cli, judges, labels
from es_eval.audit import PayloadRefusedError
from es_eval.fakes import FakeOpenAI
from es_eval.fingerprint import CalibrationRefusedError
from es_eval.labels import (
    JUDGE,
    LABELERS,
    Competence,
    IncompetentLabelerError,
    Label,
    Settlement,
    agreement,
    competence,
    consensus,
    label_all,
    payload,
    prompt_of,
    read_packets,
    read_settlements,
    record_competence,
    require_separate,
    settle,
    write_packets,
)

from es.llm.system_prompt import system_prompt
from es.ops.copy_cache import CacheInsideRepositoryError
from tests.support.evaluation import CLOCK, answer, label, labeled, session, view, views
from tests.support.pins import REPO_ROOT

SOL, ASTRA = LABELERS
VIEWS = views(1, 2, 3)
ANSWERS = [
    answer("ga-001", ("The ferry resumes.", (1,)), ("Pier 2 closes.", (2, 3))),
    answer("ga-002", ("Maren Holt spoke.", (3,))),
    answer("ga-003", ("The vote passed.", (1, 2))),
    answer("sum-001", ("The harbor reopens.", (2,)), summary=True),
]
HIDDEN = ("claude-opus-5-5", "R1")


def run_labels(directory: Path, role: str, verdict: Any, answers: Sequence[Any] = ANSWERS) -> Any:
    directory.mkdir(exist_ok=True)
    fake = FakeOpenAI(returned=f"{judges.ROLES[role].model}-dated", answer=labeled(verdict))
    opened = session(directory, role, fake)
    found, complete = label_all(opened, answers, VIEWS, seed=11, hidden=HIDDEN)
    return fake, opened, found, complete


# ---- AC5: what a labeler is shown -----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", [SOL, ASTRA, JUDGE])
def test_a_request_shows_the_question_the_sentences_and_the_cited_documents_only(tmp_path: Path, role: str) -> None:
    fake, opened, found, complete = run_labels(tmp_path, role, lambda *_: ("supported", False))
    assert len(fake.requests) == len(ANSWERS)
    sent = [json.dumps(request) for request in fake.requests]
    others = {r for r in labels.PROMPTS if r != role}
    secret = [*HIDDEN, opened.run_id, *(a.item_id for a in ANSWERS), *(labels.PROMPTS[r] for r in others),
              *(judges.ROLES[r].model for r in others), "low_confidence", "verdict"]  # fmt: skip
    assert not [word for word in secret if any(word in text for text in sent)]
    assert all(request["store"] is False for request in fake.requests)
    for request in fake.requests:
        text = json.dumps(request)
        cited = [a for a in ANSWERS if a.sentences[0].text in text]
        assert len(cited) == 1
        shown = {str(i) for i in VIEWS if f"document {i}" in text}
        assert shown == {str(i) for i in cited[0].cited}
    assert len(found) == 5 and set(complete.values()) == {2}


def test_the_labelers_prompts_and_orders_differ(tmp_path: Path) -> None:
    orders = []
    for role in (SOL, ASTRA):
        fake, *_ = run_labels(tmp_path / role, role, lambda *_: ("supported", False))
        orders.append([next(a.item_id for a in ANSWERS if a.sentences[0].text in json.dumps(r))
                       for r in fake.requests])  # fmt: skip
    assert sorted(orders[0]) == sorted(orders[1]) and orders[0] != orders[1]
    assert len({prompt_of(role).sha256 for role in (SOL, ASTRA, JUDGE)}) == 3
    product = system_prompt().text
    assert all(prompt_of(role).text not in product and product not in prompt_of(role).text for role in labels.PROMPTS)


def test_a_payload_that_names_its_origin_is_refused() -> None:
    told = answer("ga-009", ("The answer of claude-opus-5-5.", (1,)))
    with pytest.raises(PayloadRefusedError, match="forbidden string"):
        payload(SOL, prompt_of(SOL), told, VIEWS, seed=1, hidden=HIDDEN)
    with pytest.raises(PayloadRefusedError, match="forbidden string"):  # the item's own id
        payload(SOL, prompt_of(SOL), answer("ga-009", ("As ga-009 says.", (1,))), VIEWS, seed=1, hidden=())
    with pytest.raises(PayloadRefusedError, match="forbidden string"):  # the other labeler's model
        payload(SOL, prompt_of(SOL), answer("x-1", ("As gpt-6.2-astra said.", (1,))), VIEWS, seed=1, hidden=())


def test_the_run_is_never_named(tmp_path: Path) -> None:
    told = [answer("ga-009", ("It was run-1 that said so.", (1,)))]
    with pytest.raises(PayloadRefusedError, match="forbidden string"):
        label_all(session(tmp_path, SOL, FakeOpenAI()), told, VIEWS, seed=1, hidden=())


def test_a_document_no_vendor_may_see_stops_the_request() -> None:
    with pytest.raises(ValueError, match="1 cited document"):
        payload(SOL, prompt_of(SOL), answer("x-1", ("It opens.", (1, 9))), VIEWS, seed=1, hidden=())


def test_a_summary_is_labelled_on_more_of_its_document() -> None:
    long = views(1)
    (key,) = long
    long[key] = view(1, " ".join(f"w{n}" for n in range(1_000)))
    short = payload(SOL, prompt_of(SOL), answer("x-1", ("It opens.", (1,))), long, seed=1, hidden=())
    whole = payload(SOL, prompt_of(SOL), answer("x-2", ("It opens.", (1,)), summary=True), long, seed=1, hidden=())
    assert "w999" in whole.text and "w999" not in short.text


@pytest.mark.parametrize(
    "broken",
    [lambda rows: rows[:-1], lambda rows: [{**rows[0], "citations": []}, *rows[1:]], lambda rows: rows[::-1]],
)
def test_a_reply_that_does_not_fit_its_answer_labels_nothing(tmp_path: Path, broken: Any) -> None:
    good = labeled(lambda *_: ("supported", False))

    def reply(body: Any) -> Any:
        said = good(body)
        return said if len(said["sentences"]) == 1 else {**said, "sentences": broken(said["sentences"])}

    fake = FakeOpenAI(returned="gpt-6.2-sol-dated", answer=reply)
    found, complete = label_all(session(tmp_path, SOL, fake), ANSWERS, VIEWS, seed=1, hidden=())
    assert {item for item, _ in found} == {"ga-002", "ga-003", "sum-001"} == set(complete)


def test_two_batches_of_one_session_keep_their_items(tmp_path: Path) -> None:
    fake = FakeOpenAI(
        returned="m", answer=labeled(lambda text, _n: ("partial" if "Pier" in text else "supported", False))
    )
    opened = session(tmp_path, SOL, fake)
    label_all(opened, ANSWERS[1:], VIEWS, seed=1, hidden=())
    found, _ = label_all(opened, ANSWERS[:1], VIEWS, seed=1, hidden=())
    assert {u: x.label for u, x in found.items()} == {("ga-001", 1): "supported", ("ga-001", 2): "partial"}


# ---- AC6: the judge labels nothing ----------------------------------------------------------------------------------


def test_the_judge_may_not_label_and_two_models_must() -> None:
    require_separate(JUDGE, LABELERS)
    for labelers in ((SOL, JUDGE), (JUDGE, ASTRA), (SOL, SOL), (SOL,), (SOL, ASTRA, JUDGE)):
        with pytest.raises(ValueError, match="labels no answer"):
            require_separate(JUDGE, labelers)


# ---- competence -----------------------------------------------------------------------------------------------------


def test_a_labeler_must_catch_36_of_the_40_perturbations() -> None:
    items = [f"pert-{n:03d}" for n in range(1, 41)]
    for caught, passes in ((36, True), (35, False)):
        given = {(item, 1): label("unsupported" if n < caught else "supported") for n, item in enumerate(items)}
        assert competence(SOL, given, items) == Competence(SOL, caught, 40)
        assert competence(SOL, given, items).passes is passes
    assert competence(SOL, {}, items).caught == 0  # no label is a miss
    assert not Competence(SOL, 0, 0).passes
    assert Competence(SOL, 18, 20).passes and not Competence(SOL, 17, 20).passes  # the smaller check (§10.14)


def test_the_outcome_is_the_labelers_calibration_and_a_failure_stops_the_run(tmp_path: Path) -> None:
    perturbed = [answer(f"pert-{n:03d}", (f"Sentence {n}.", (1,))) for n in range(1, 11)]
    for bad, passes in ((8, False), (9, True)):
        fake, opened, found, _ = run_labels(
            tmp_path, SOL, lambda text, _n, bad=bad: (
                "unsupported" if int(text.split("Sentence ")[1].split(".")[0]) <= bad else "supported", False
            ), perturbed,
        )  # fmt: skip
        checked = competence(SOL, found, [a.item_id for a in perturbed])
        assert checked.caught == bad
        if passes:
            assert record_competence(opened.book, CLOCK, opened, checked).verdict == "pass"
            session(tmp_path, SOL, fake, calibrating=False)  # a counted run opens now
        else:
            with pytest.raises(IncompetentLabelerError, match="caught 8 of 10"):
                record_competence(opened.book, CLOCK, opened, checked)
            with pytest.raises(CalibrationRefusedError, match="is fail"):
                session(tmp_path, SOL, fake, calibrating=False)


# ---- agreement ------------------------------------------------------------------------------------------------------


def test_agreement_is_raw_kappa_and_ac1_over_labels_and_citations() -> None:
    names = ["supported"] * 8 + ["partial", "contradicted"]
    a = {(f"i{n}", 1): label(name) for n, name in enumerate(names)}
    b = a | {("i0", 1): label("partial"), ("i8", 1): label("partial", False)} | {("other", 1): label("supported")}
    found = agreement(a, b)
    sentences = found["sentences"]
    assert (sentences["n"], sentences["raw"]) == (10, 0.9)
    # kappa: p_e = .8*.7 + .1*.2 + 0 + .1*.1 = .59; AC1: shares .75, .15, 0, .1 -> (.1875+.1275+.09)/3 = .135
    assert sentences["kappa"] == pytest.approx((0.9 - 0.59) / (1 - 0.59))
    assert sentences["ac1"] == pytest.approx((0.9 - 0.135) / (1 - 0.135))
    assert set(found["per_label"]) == set(labels.LABELS) and found["per_label"]["contradicted"]["raw"] == 1.0
    assert found["citations"]["n"] == 10 and found["citations"]["raw"] == 0.9
    assert agreement(a, {})["sentences"] == {"n": 0, "raw": None, "kappa": None, "ac1": None}


# ---- AC5: the settlement screen --------------------------------------------------------------------------------------

BY_ROLE = {
    SOL: {("ga-001", 1): label("supported"), ("ga-001", 2): label("partial", True, False),
          ("ga-002", 1): label("unsupported", person=True), ("ga-003", 1): label("supported", True, True)},
    ASTRA: {("ga-001", 1): label("supported"), ("ga-001", 2): label("partial", True, True),
            ("ga-002", 1): label("contradicted"), ("ga-003", 1): label("supported", True, True),
            ("sum-001", 1): label("supported")},
}  # fmt: skip


def keys(pressed: str) -> Any:
    left: Iterator[str] = iter(pressed)
    return lambda: next(left)


class Ticking:
    def __init__(self) -> None:
        self.at = 0.0

    def __call__(self) -> float:
        self.at += 4.0
        return self.at


def test_the_screen_shows_both_labels_and_stores_one_key_and_the_time_an_item(tmp_path: Path) -> None:
    _, left = consensus(ANSWERS, BY_ROLE)
    assert left == [("ga-001", 2), ("ga-002", 1), ("sum-001", 1)]  # labels or citations differ, or one is missing
    packets = read_packets(write_packets(tmp_path, ANSWERS, BY_ROLE, left, VIEWS))
    path, shown = tmp_path / "settlements.jsonl", list[str]()
    assert settle(packets, path, CLOCK, read_key=keys("?1q"), show=shown.append, now=Ticking()) == 1
    assert "SENTENCE: Pier 2 closes." in shown[0] and "Headline 2" in shown[0] and "Headline 3" in shown[0]
    assert f"{SOL}: partial; [1] supports, [2] does not" in shown[0]
    assert f"{ASTRA}: partial; [1] supports, [2] supports" in shown[0]
    assert settle(packets, path, CLOCK, read_key=keys("c1x"), show=shown.append, now=Ticking()) == 2  # goes on
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [(r["item_id"], r["unit"], r["seconds"]) for r in rows] == [
        ("ga-001", 2, 4.0), ("ga-002", 1, 4.0), ("sum-001", 1, 4.0)]  # fmt: skip
    assert all(set(r["labels"]) == {SOL, ASTRA} for r in rows)
    assert rows[1]["labels"][SOL]["label"] == "unsupported" and rows[1]["labels"][ASTRA]["label"] == "contradicted"
    assert settle(packets, path, CLOCK, read_key=keys(""), show=shown.append) == 0  # nothing left
    assert not {"sentence", "passages"} & rows[0].keys()


def test_the_reference_is_the_consensus_then_the_operators_label(tmp_path: Path) -> None:
    _, left = consensus(ANSWERS, BY_ROLE)
    path = tmp_path / "settlements.jsonl"
    packets = read_packets(write_packets(tmp_path, ANSWERS, BY_ROLE, left, VIEWS))
    settle(packets, path, CLOCK, read_key=keys("scx"), show=lambda _t: None)
    found, open_ = consensus(ANSWERS, BY_ROLE, read_settlements(path))
    assert open_ == []
    agreed = found[("ga-001", 1)]
    assert agreed.labeler == "consensus:gpt-6.2-sol@label-sol-1+gpt-6.2-astra@label-astra-1" and agreed.settled
    # "supported": both agree on the first citation, and the second takes the label's side
    assert found[("ga-001", 2)].label == Label("supported", (True, True)) and found[("ga-001", 2)].labeler == "operator"
    assert found[("ga-002", 1)].label == Label("contradicted", (False,), True)  # Sol named a person
    unsettled = found[("sum-001", 1)]
    assert (unsettled.label, unsettled.settled) == (Label("unsupported", (False,)), False)


def test_a_settlement_is_about_one_sentence_and_not_about_its_number(tmp_path: Path) -> None:
    """Item ids come back in the next run, with another sentence under the same number."""
    path = tmp_path / "settlements.jsonl"
    unit = [("ga-002", 1)]
    settle(read_packets(write_packets(tmp_path, ANSWERS, BY_ROLE, unit, VIEWS)), path, CLOCK,
           read_key=keys("s"), show=lambda _t: None)  # fmt: skip
    later = [answer("ga-002", ("Maren Holt resigned.", (3,)))]
    found, left = consensus(later, BY_ROLE, read_settlements(path))
    assert found == {} and left == unit
    packets = read_packets(write_packets(tmp_path, later, BY_ROLE, left, VIEWS))
    assert settle(packets, path, CLOCK, read_key=keys("c"), show=lambda _t: None) == 1
    assert consensus(later, BY_ROLE, read_settlements(path))[0][unit[0]].label.label == "contradicted"
    assert consensus(ANSWERS, BY_ROLE, read_settlements(path), only=unit)[0][unit[0]].label.label == "supported"


def test_a_roles_labels_are_kept_for_a_later_pass(tmp_path: Path) -> None:
    labels.write_labels(tmp_path / "sol.json", BY_ROLE[SOL], {"ga-001": 2})
    assert labels.read_labels(tmp_path / "sol.json") == (BY_ROLE[SOL], {"ga-001": 2})
    with pytest.raises(CacheInsideRepositoryError):
        labels.write_labels(REPO_ROOT / "eval" / "sol.json", {}, {})


def test_only_the_flagged_sentences_are_asked_about() -> None:
    found, left = consensus(ANSWERS, BY_ROLE, only=[("ga-001", 1), ("ga-002", 1)])
    assert set(found) == {("ga-001", 1)} and left == [("ga-002", 1)]


def test_a_label_that_is_missing_cannot_be_taken(tmp_path: Path) -> None:
    packets = read_packets(write_packets(tmp_path, ANSWERS, BY_ROLE, [("sum-001", 1)], VIEWS))
    settle(packets, tmp_path / "s.jsonl", CLOCK, read_key=keys("12"), show=lambda _t: None)
    (row,) = read_settlements(tmp_path / "s.jsonl")
    assert isinstance(row, Settlement) and row.settled == label("supported")


def test_packets_and_settlements_stay_outside_git(tmp_path: Path) -> None:
    inside = REPO_ROOT / "eval" / "packets"
    with pytest.raises(CacheInsideRepositoryError):
        write_packets(inside, ANSWERS, BY_ROLE, [("ga-001", 2)], VIEWS)
    with pytest.raises(CacheInsideRepositoryError):
        settle([], inside / "settlements.jsonl", CLOCK, read_key=keys(""))
    assert not inside.exists()


def test_the_settle_command_reads_the_packets_and_writes_beside_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["settle", "--dir", str(tmp_path)], CLOCK) == 1
    write_packets(tmp_path, ANSWERS, BY_ROLE, [("ga-001", 2), ("ga-002", 1)], VIEWS)
    monkeypatch.setattr(labels, "_one_key", keys("2q"))
    assert cli.main(["settle", "--dir", str(tmp_path)], CLOCK) == 0
    assert "1 of 2 settled" in capsys.readouterr().out
    assert read_settlements(tmp_path / "settlements.jsonl")[0].settled == label("partial", True, True)


# ---- a lost session's Batch (M4c.7c, ADR-094 amendment) -------------------------------------------------------------


class Killed(BaseException):
    """The session's process ends while its Batch waits (no handler runs but ``finally``)."""


def test_a_lost_sessions_batch_is_labelled_by_the_next_session_without_sending_it_again(tmp_path: Path) -> None:
    verdict = labeled(lambda *_: ("partial", True))
    _, _, control, whole = run_labels(tmp_path / "control", SOL, lambda *_: ("partial", True))
    fake = FakeOpenAI(returned="gpt-6.2-sol-dated", answer=verdict)
    status = fake.batch_status

    def killed(_batch_id: str) -> Any:
        raise Killed

    (tmp_path / "run").mkdir()
    lost = session(tmp_path / "run", SOL, fake)
    lost.journal = tmp_path / "run" / "journal.json"
    fake.batch_status = killed  # type: ignore[method-assign,assignment]
    with pytest.raises(Killed):
        label_all(lost, ANSWERS, VIEWS, seed=11, hidden=HIDDEN)
    record = json.loads(lost.journal.read_text(encoding="utf-8"))
    assert sorted(record["tags"]) == sorted(a.item_id for a in ANSWERS) and lost.ledger.rows() == []
    assert not any(a.sentences[0].text in json.dumps(record) for a in ANSWERS)  # ids only, no text

    fake.batch_status = status  # type: ignore[method-assign]
    sent = len(fake.requests)
    again = session(tmp_path / "run", SOL, fake, run_id="run-2")
    again.journal = lost.journal
    with pytest.raises(judges.BatchFailedError, match="collect it first"):
        label_all(again, ANSWERS, VIEWS, seed=11, hidden=HIDDEN)
    found, complete = labels.resume_all(again, record, {a.item_id: a for a in ANSWERS})
    assert (found, complete) == (control, whole)
    assert len(fake.requests) == sent  # nothing sent again
    assert len(again.ledger.rows()) == len(ANSWERS) and not lost.journal.exists()
    assert fake.files == {}  # the input file and the output file are deleted at the vendor
