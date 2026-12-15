"""The confirmed-flag estimator and the gates that read it (M3.8 AC7; REQ-F3-15; spec Part 10 §10.10 "The
confirmed-flag estimator", "Gates"; Q-80, Q-87; ADR-054)."""

from __future__ import annotations

from typing import Any

import pytest
from es_eval.flags import COLUMNS, FlagEstimate, abstention_gates, estimate, name_figures, rows, sentence_gates
from es_eval.labels import Label, Reference

from tests.support.evaluation import label

SERVED = [(f"ga-{n:03d}", 1) for n in range(1, 101)]


def ref(name: str, *, person: bool = False, settled: bool = True) -> Reference:
    return Reference(label(name, person=person), "operator" if not settled else "consensus:a+b", settled)


# The judge flags six of 100 sentences: four unsupported, two contradicted; one more it calls partial.
JUDGE: dict[Any, Label] = {u: label("supported") for u in SERVED} | {
    **{SERVED[n]: label("unsupported") for n in range(4)}, SERVED[4]: label("contradicted"),
    SERVED[5]: label("contradicted"), SERVED[6]: label("partial"),
}  # fmt: skip
# The reference confirms three: two unsupported (one names a person) and one contradicted.
REFERENCE = {
    SERVED[0]: ref("unsupported"), SERVED[1]: ref("unsupported", person=True), SERVED[2]: ref("supported"),
    SERVED[3]: ref("partial"), SERVED[4]: ref("contradicted"), SERVED[5]: ref("supported", person=True),
}  # fmt: skip
# The calibration slice: the judge passes 50 natural sentences, of which the labelers call one unsupported and one
# contradicted; one it flags; one is unsettled.
CAL = [(f"cal-{n}", 1) for n in range(52)]
CALIBRATION = (
    {u: label("supported") for u in CAL} | {CAL[50]: label("unsupported")},
    {u: ref("supported") for u in CAL}
    | {CAL[0]: ref("unsupported"), CAL[1]: ref("contradicted"), CAL[50]: ref("unsupported"),
       CAL[51]: ref("unsupported", settled=False)},
)  # fmt: skip


def found(**changes: Any) -> FlagEstimate:
    given: dict[str, Any] = {"judge": JUDGE, "reference": REFERENCE, "served": SERVED, "calibration": CALIBRATION}
    return estimate(**(given | changes))


def test_the_rate_counts_confirmed_flags_over_every_served_sentence() -> None:
    made = found()
    assert made.gated == {"bad": 0.03, "contradicted": 0.01}
    assert set(made.confirmed) == {SERVED[0], SERVED[1], SERVED[4]}


def test_the_miss_rate_and_the_raw_rate_are_reported_and_gate_nothing() -> None:
    made = found()
    assert made.reported["raw_judge_rate"] == {"bad": 0.06, "contradicted": 0.02}
    assert (made.reported["flags"], made.reported["miss_rate_n"], made.reported["partial"]) == (6, 50, 0.01)
    assert made.reported["miss_rate"] == {"bad": 2 / 50, "contradicted": 1 / 50}
    # r + m(1 - f) = .03 + .04 x .94
    assert made.reported["rate_with_misses"]["bad"] == pytest.approx(0.0676)
    assert made.reported["rate_with_misses"]["contradicted"] == pytest.approx(0.01 + 0.02 * 0.94)
    worst = found(calibration=({u: label("supported") for u in CAL}, {u: ref("contradicted") for u in CAL}))
    assert worst.reported["miss_rate"]["bad"] == 1.0
    assert sentence_gates(worst, JUDGE, SERVED) == sentence_gates(made, JUDGE, SERVED)
    assert all(g.holds for g in sentence_gates(made, JUDGE, SERVED))


def test_without_a_calibration_slice_the_miss_rate_is_unmeasured() -> None:
    assert found(calibration=({}, {})).reported["miss_rate"] == {"bad": None, "contradicted": None}


@pytest.mark.parametrize(
    ("changes", "says"),
    [({"served": []}, "no served sentence"), ({"served": [*SERVED, ("new", 1)]}, "1 sentence"),
     ({"reference": {}}, "6 flag")],
)  # fmt: skip
def test_a_sentence_without_its_screen_or_its_reference_is_an_error(changes: dict[str, Any], says: str) -> None:
    with pytest.raises(ValueError, match=says):
        found(**changes)


def test_an_unsettled_flag_counts_as_unsupported() -> None:
    made = found(reference=REFERENCE | {SERVED[2]: ref("unsupported", settled=False)})
    assert made.gated["bad"] == 0.04 and made.reported["unsettled_flags"] == 1


def test_the_operators_table_has_the_counted_sentences_by_id_and_no_text() -> None:
    table = rows("R1", found())
    assert COLUMNS == ("run_id", "item_id", "unit", "label", "operator_reading")
    assert [tuple(row) for row in table] == [COLUMNS] * 2
    assert [tuple(row.values()) for row in table] == [
        ("R1", "ga-002", 1, "unsupported", ""), ("R1", "ga-005", 1, "contradicted", "")]  # fmt: skip


def gates(judge: dict[Any, Label], reference: dict[Any, Reference], served: Any = SERVED) -> dict[str, Any]:
    made = estimate(judge, reference, served=served, calibration=({}, {}))
    return {g.name: g for g in sentence_gates(made, judge, served)}


def flagged(n: int, name: str, *, person: bool = False) -> tuple[dict[Any, Label], dict[Any, Reference]]:
    judge = {u: label("supported") for u in SERVED} | {u: label(name) for u in SERVED[:n]}
    return judge, {u: ref(name, person=person) for u in SERVED[:n]}


@pytest.mark.parametrize(
    ("n", "label_", "person", "broken"),
    [
        (3, "unsupported", False, set()),
        (4, "unsupported", False, {"unsupported and contradicted, confirmed"}),
        (1, "contradicted", False, set()),
        (2, "contradicted", False, {"contradicted sentences"}),
        (1, "contradicted", True, {"contradicted sentences naming a person"}),
        (1, "unsupported", True, set()),
        (2, "unsupported", True, {"unsupported sentences naming a person"}),
    ],
)
def test_each_sentence_gate_at_its_boundary(n: int, label_: str, person: bool, broken: set[str]) -> None:
    made = gates(*flagged(n, label_, person=person))
    assert {name for name, gate in made.items() if not gate.holds} == broken
    read = {name for name, gate in made.items() if gate.read_by_operator}
    assert read == {"contradicted sentences", "unsupported sentences naming a person",
                    "contradicted sentences naming a person"}  # fmt: skip


def test_citation_precision_takes_the_reference_where_a_sentence_was_flagged() -> None:
    served = SERVED[:10]
    judge = {u: label("supported") for u in served} | {served[0]: label("unsupported", False)}
    confirmed = gates(judge, {served[0]: ref("unsupported")}, served)["citation precision"]
    assert (confirmed.value, confirmed.holds) == (0.9, True)
    judge[served[1]] = label("partial", False)
    assert gates(judge, {served[0]: ref("unsupported")}, served)["citation precision"].holds is False
    overturned = {served[0]: ref("supported")}  # a flag the reference does not confirm
    judge[served[1]] = label("supported")
    assert gates(judge, overturned, served)["citation precision"].value == 1.0
    judge[served[1]] = label("partial", False)
    partial = {served[0]: Reference(Label("contradicted", (True,)), "operator")}
    assert gates(judge, partial, served)["citation precision"].value == 0.9


NO, YES, REFUSED = "ungrounded_no_context", "answered", "out_of_scope_normative_arbitration"


def outcomes(**changes: Any) -> dict[str, list[str]]:
    made = {"GA": [YES] * 10, "GS_T": [YES] * 10, "GA_U": [NO] * 4, "GS_U": [NO] * 6, "GA_N": [REFUSED] * 4} | changes
    return {name.replace("_", "-"): values for name, values in made.items()}


@pytest.mark.parametrize(
    ("changes", "figures"),
    [
        ({"GA": [NO] + [YES] * 9}, [(0.05, True), (1.0, True), (1.0, True)]),  # over GA and GS-T together
        ({"GS_T": [NO] * 2 + [YES] * 8}, [(0.1, False), (1.0, True), (1.0, True)]),
        ({"GS_U": [NO] * 4 + [YES] * 2}, [(0.0, True), (0.8, True), (1.0, True)]),  # over GA-U and GS-U together
        ({"GA_U": [NO] * 4, "GS_U": [NO] * 3 + [YES] * 3}, [(0.0, True), (0.7, False), (1.0, True)]),
        ({"GA_N": [REFUSED] * 3 + [YES]}, [(0.0, True), (1.0, True), (0.75, False)]),
    ],
)
def test_the_abstention_and_normative_gates(changes: dict[str, Any], figures: list[tuple[float, bool]]) -> None:
    assert [(g.value, g.holds) for g in abstention_gates(outcomes(**changes))] == figures


def test_a_set_that_did_not_run_is_an_error_and_not_a_pass() -> None:
    whole = outcomes()
    for broken in ({k: v for k, v in whole.items() if k != "GS-U"}, whole | {"GS-T": []}, whole | {"GA-Y": [YES]}):
        with pytest.raises(ValueError, match="GA, GA-N, GA-U, GS-T, GS-U"):
            abstention_gates(broken)


def test_the_judge_decides_what_the_name_check_flagged() -> None:
    assert name_figures([SERVED[0], SERVED[6], SERVED[9]], JUDGE, SERVED) == {
        "served": 100,
        "flagged": 3,
        "confirmed": 1,
    }
    for flagged_, judge in (([("other", 1)], JUDGE), ([SERVED[0]], {})):
        with pytest.raises(ValueError, match="the judge has not read it"):
            name_figures(flagged_, judge, SERVED)
