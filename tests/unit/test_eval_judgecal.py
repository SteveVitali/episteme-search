"""The perturbation generator and the judge's calibration (M3.8 AC5, AC6; REQ-F3-14; spec Part 10 §10.10 "The judge",
"Reference labels"; ADR-054). No network, no model."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from es_eval.answerchecks import name_flags, supported_numbers
from es_eval.fakes import FakeOpenAI
from es_eval.fingerprint import CalibrationRefusedError
from es_eval.judgecal import KINDS, Supported, calibrate, perturb, record_calibration
from es_eval.labels import JUDGE, LABELERS, Label, Reference, Sentence, label_all

from tests.support.claude import block
from tests.support.evaluation import CLOCK, label, labeled, session, views

SOL, ASTRA = LABELERS
PACK = {
    b.document_id: b
    for b in (
        block(1, "The harbor council will add 14 early crossings, Maren Holt said on Tuesday."),
        block(2, "A bakery in Westmere won a prize for its rye bread."),
        block(3, "The council will add 14 crossings early, according to Holt."),  # shares what the sentence says
    )
}


def base(n: int, text: str = "The council will add 14 early crossings, says Holt.", cited: int = 1) -> Supported:
    return Supported(f"ga-{n:03d}", "What did the council decide?", Sentence(text, (UUID(int=cited),)), PACK)


BASES = [base(n) for n in range(1, 13)]


def test_the_four_kinds_come_in_turn_and_one_seed_gives_one_set() -> None:
    made = perturb(BASES, seed=5, n=40)
    assert len(made) == 40 and Counter(p.kind for p in made) == dict.fromkeys(KINDS, 10)
    assert [p.kind for p in made[:4]] == list(KINDS)
    assert len({p.item_id for p in made}) == 40 and all(p.answer.item_id == p.item_id for p in made)
    assert made == perturb(BASES, seed=5, n=40) and made != perturb(BASES, seed=6, n=40)
    assert len(perturb(BASES, seed=5)) == 48  # each base carries each kind once


def test_each_perturbation_is_one_its_documents_cannot_support() -> None:
    original = BASES[0].sentence
    for made in perturb(BASES, seed=5):
        (changed,) = made.answer.sentences
        cited = [PACK[i] for i in changed.citations]
        if made.kind == "citation":
            assert changed.text == original.text
            assert changed.citations == (UUID(int=2),)  # never document 3, which says the same
            continue
        assert changed.citations == original.citations and changed.text != original.text
        if made.kind == "number":
            (number,) = re.findall(r"\d+", changed.text)
            assert number != "14" and number not in supported_numbers(cited[0])
        elif made.kind == "name":
            assert "Holt" not in changed.text and name_flags(changed.text, cited)
        else:
            assert changed.text == "The council will not add 14 early crossings, says Holt."


@pytest.mark.parametrize(
    ("text", "kinds"),
    [("It rains.", {"citation"}), ("The council did not add 14.", {"citation", "number"}),
     ("The vote was late.", {"citation", "negation"})],
)  # fmt: skip
def test_a_sentence_that_cannot_carry_a_kind_is_passed_over(text: str, kinds: set[str]) -> None:
    assert {p.kind for p in perturb([base(1, text)], seed=1)} <= kinds


@pytest.mark.parametrize("said", ["More than 100 people came.", "About 2,500 people came.", "At least $100 was paid."])
def test_a_number_that_says_a_range_is_not_changed(said: str) -> None:
    """Another number could be as true: the document may say 150."""
    assert "number" not in {p.kind for p in perturb([base(1, said)], seed=1)}


def test_a_changed_number_or_name_is_in_no_cited_document() -> None:
    """The document holds the numbers and the names that would be taken first."""
    names = "Averback Brindlow Corvane Dellimore Estwick Farrant Galloway"
    pack = {b.document_id: b for b in (block(1, f"The 14 crossings, 24, 28, 32, 38 and 44, of Holt, {names}."),)}
    for seed in range(5):
        bases = [Supported("a", "q", Sentence("It adds 14, says Holt.", (UUID(int=1),)), pack)]
        made = {p.kind: p.answer.sentences[0].text for p in perturb(bases, seed=seed)}
        assert made["number"] == "It adds 52, says Holt." and made["name"] == "It adds 14, says Hestrand."


def test_a_citation_is_not_swapped_to_a_document_that_holds_the_names() -> None:
    far = block(2, "Maren Holt opened a bakery.")
    pack = {UUID(int=1): PACK[UUID(int=1)], UUID(int=2): far}
    bases = [Supported("a", "q", Sentence("The council met, says Holt.", (UUID(int=1),)), pack)]
    assert "citation" not in {p.kind for p in perturb(bases, seed=1)}


def test_a_citation_is_not_swapped_to_a_document_that_says_much_the_same() -> None:
    near = block(2, "Yesterday the council agreed that crossings start early.")  # no number, no name
    pack = {UUID(int=1): PACK[UUID(int=1)], UUID(int=2): near}
    bases = [Supported("a", "q", Sentence("The council will start crossings early.", (UUID(int=1),)), pack)]
    assert "citation" not in {p.kind for p in perturb(bases, seed=1)}


def test_no_base_gives_no_perturbation() -> None:
    assert perturb([], seed=1) == []


# ---- calibration -----------------------------------------------------------------------------------------------------


def reference(name: str, *, settled: bool = True) -> Reference:
    return Reference(label(name), "consensus:a+b", settled)


def sample(caught: int, passed: int, agreed: int) -> tuple[dict[Any, Label], dict[Any, Reference], list[str]]:
    """20 perturbations with ``caught`` flagged, 20 supported sentences with ``passed`` passed and ``agreed`` of their
    citation verdicts the reference's."""
    items = [f"pert-{n:03d}" for n in range(20)]
    judge = {(item, 1): label("unsupported" if n < caught else "supported") for n, item in enumerate(items)}
    judge |= {(f"ga-{n}", 1): label("supported" if n < passed else "unsupported", n < agreed) for n in range(20)}
    return judge, {(f"ga-{n}", 1): reference("supported") for n in range(20)}, items


def roles(judge: dict[Any, Label]) -> dict[str, dict[Any, Label]]:
    flipped = {u: label("contradicted") for u in judge}
    return {SOL: judge, ASTRA: flipped}


@pytest.mark.parametrize(
    ("figures", "passes"),
    [((16, 18, 17), True), ((15, 18, 17), False), ((16, 17, 17), False), ((16, 18, 16), False)],
)
def test_the_three_point_estimates_gate(figures: tuple[int, int, int], passes: bool) -> None:
    judge, truth, items = sample(*figures)
    found = calibrate(judge, truth, items, roles(judge))
    assert found.passes is passes
    caught, passed, agreed = figures
    assert found.figures["sensitivity"]["value"] == caught / 20
    assert found.figures["specificity"]["value"] == passed / 20
    assert found.figures["citation_agreement"]["value"] == agreed / 20
    expected = 1.645 * (caught / 20 * (1 - caught / 20) / 20) ** 0.5
    assert found.figures["sensitivity"]["half_width"] == pytest.approx(expected)


def test_natural_errors_count_and_unsettled_sentences_do_not() -> None:
    judge, truth, items = sample(20, 20, 20)
    truth |= {("ga-x", 1): reference("contradicted"), ("ga-y", 1): reference("unsupported", settled=False)}
    judge |= {("ga-x", 1): label("supported")}
    found = calibrate(judge, truth, items, roles(judge)).figures
    assert found["sensitivity"] == {"n": 21, "value": 20 / 21, "half_width": pytest.approx(0.0765, abs=1e-3)}
    assert (found["natural"], found["unsettled"], found["perturbations"]) == (21, 1, 20)


def test_the_judge_is_compared_with_each_labeler_apart() -> None:
    judge, truth, items = sample(20, 20, 20)
    found = calibrate(judge, truth, items, roles(judge)).figures["agreement"]
    assert set(found) == {"terra-sol", "terra-astra"}
    assert found["terra-sol"]["sentences"]["raw"] == 1.0 and found["terra-astra"]["sentences"]["raw"] == 0.0


def test_a_sentence_the_judge_skipped_stops_the_calibration() -> None:
    judge, truth, items = sample(20, 20, 20)
    del judge[("pert-003", 1)]
    with pytest.raises(ValueError, match="1 calibration sentence"):
        calibrate(judge, truth, items, roles(judge))


def test_a_failed_judge_is_refused_by_the_next_run(tmp_path: Path) -> None:
    fake = FakeOpenAI(returned="terra-dated", answer=labeled(lambda *_: ("supported", False)))
    opened = session(tmp_path, JUDGE, fake, line="4")
    made = perturb(BASES, seed=5, n=4)
    found, _ = label_all(opened, [p.answer for p in made], views(1, 2, 3), seed=1, hidden=())
    by_role = {SOL: found, ASTRA: found}
    failed = calibrate(found, {}, [p.item_id for p in made], by_role)
    assert record_calibration(opened.book, CLOCK, opened, failed).verdict == "fail"
    with pytest.raises(CalibrationRefusedError, match="is fail"):
        session(tmp_path, JUDGE, fake, line="5", calibrating=False)
    judge, truth, items = sample(20, 20, 20)
    record_calibration(opened.book, CLOCK, opened, calibrate(judge, truth, items, roles(judge)))
    session(tmp_path, JUDGE, fake, line="5", calibrating=False)


def test_a_second_not_is_never_inserted() -> None:
    assert not [p for p in perturb([base(1, "The plan is not final and was late.")], seed=1) if p.kind == "negation"]
