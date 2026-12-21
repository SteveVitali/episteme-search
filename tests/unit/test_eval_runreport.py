"""M3.9's run reports (REQ-D3-30): the estimator is computed only when every flag has a reference; a flag the two
labelers disagree on is the operator's to settle, so the figure is withheld with the reason, never guessed."""

from __future__ import annotations

from es_eval import runreport
from es_eval.labels import Answer, Label, Reference, Sentence

ANSWERS = [Answer("a", "Q?", (Sentence("One.", ()), Sentence("Two.", ()))), Answer("b", "Q?", (Sentence("x", ()),))]
SERVED = runreport.served_units(ANSWERS)
JUDGE = {("a", 1): Label("supported", ()), ("a", 2): Label("unsupported", ()), ("b", 1): Label("supported", ())}
CALIBRATION: tuple[dict[tuple[str, int], Label], dict[tuple[str, int], Reference]] = ({}, {})


def test_served_units_count_every_sentence_of_every_ask_from_one() -> None:
    summary = Answer("s", "Summarize the document.", (Sentence("S.", ()),), summary=True)
    assert runreport.served_units([*ANSWERS, summary]) == [("a", 1), ("a", 2), ("b", 1)]


def test_an_unsettled_flag_withholds_the_estimator_with_the_reason() -> None:
    found, why = runreport.estimator_or_reason(JUDGE, {}, [("a", 2)], SERVED, CALIBRATION)
    assert found is None and why is not None and "the operator settles 1 flag" in why


def test_a_flag_one_labeler_has_not_labelled_withholds_it_too() -> None:
    found, why = runreport.estimator_or_reason(JUDGE, {}, [], SERVED, CALIBRATION)
    assert found is None and why == "1 flag(s) not labelled by both labelers yet"


def test_with_every_flag_referenced_the_confirmed_rate_is_computed() -> None:
    reference = {("a", 2): Reference(Label("unsupported", ()), "consensus")}
    found, why = runreport.estimator_or_reason(JUDGE, reference, [], SERVED, CALIBRATION)
    assert why is None and found is not None and found.gated["bad"] == 1 / 3
