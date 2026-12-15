"""The confirmed-flag estimator and what GATE-G2 reads from it (spec Part 10 §10.10 "The confirmed-flag estimator",
"Counts the operator reads"; Q-80, Q-87; REQ-F3-15; M3.8, ADR-054).

The judge screens every served sentence and both labelers label every flag (``es_eval.labels.consensus``). Only a flag
the reference confirms is counted. The miss rate, what it implies and the judge's raw rate are reported and gate
nothing, so they stand under ``reported`` and no function here compares them with a threshold.

``rows`` is the table the operator signs from: one row a counted sentence with ids, the label and an empty place for
the operator's reading. The sentence and its passage stay with the verdicts outside git.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from es_eval.labels import BAD, Label, Reference, Unit

__all__ = ["COLUMNS", "FlagEstimate", "Gate", "abstention_gates", "estimate", "name_figures", "rows", "sentence_gates"]

COLUMNS: Final = ("run_id", "item_id", "unit", "label", "operator_reading")
FAITHFULNESS_MAX: Final = 0.03
COUNT_MAX: Final = 1
PRECISION_MIN: Final = 0.90
FALSE_ABSTAIN_MAX: Final = 0.05
TRUE_ABSTAIN_MIN: Final = 0.80


@dataclass(frozen=True)
class FlagEstimate:
    """``gated`` holds the two confirmed rates, for ``unsupported`` plus ``contradicted`` and for ``contradicted``
    alone; ``reported`` what never gates; ``flagged`` the reference of each flag."""

    served: int
    gated: Mapping[str, float]
    reported: Mapping[str, Any]
    flagged: Mapping[Unit, Reference]

    @property
    def confirmed(self) -> dict[Unit, Reference]:
        return {u: r for u, r in self.flagged.items() if r.label.label in BAD}


_CLASSES: Final[Mapping[str, frozenset[str]]] = {"bad": BAD, "contradicted": frozenset({"contradicted"})}


def estimate(
    judge: Mapping[Unit, Label], reference: Mapping[Unit, Reference], *, served: Sequence[Unit],
    calibration: tuple[Mapping[Unit, Label], Mapping[Unit, Reference]],
) -> FlagEstimate:  # fmt: skip
    """``judge`` labels every unit of ``served`` and ``reference`` every unit it flags; either missing one is an error,
    because the rate would be too low. ``calibration`` is the judge's labels and the reference over the calibration
    slice's natural sentences, perturbations left out."""
    if not served:
        raise ValueError("no served sentence")
    unscreened = [u for u in served if u not in judge]
    flagged = [u for u in served if u in judge and judge[u].label in BAD]
    unconfirmed = [u for u in flagged if u not in reference]
    if unscreened or unconfirmed:
        raise ValueError(f"{len(unscreened)} sentence(s) not screened, {len(unconfirmed)} flag(s) without a reference")
    labels, truth = calibration
    passed = [u for u, r in truth.items() if r.settled and u in labels and labels[u].label not in BAD]
    confirmed = {u: reference[u] for u in flagged if reference[u].label.label in BAD}
    unflagged = 1 - len(flagged) / len(served)
    gated, missed, implied = {}, {}, {}
    for name, labels_of in _CLASSES.items():
        gated[name] = sum(r.label.label in labels_of for r in confirmed.values()) / len(served)
        missed[name] = sum(truth[u].label.label in labels_of for u in passed) / len(passed) if passed else None
        implied[name] = None if (m := missed[name]) is None else gated[name] + m * unflagged
    reported = {
        "raw_judge_rate": {
            name: sum(judge[u].label in wanted for u in flagged) / len(served) for name, wanted in _CLASSES.items()
        },
        "flags": len(flagged), "miss_rate": missed, "miss_rate_n": len(passed), "rate_with_misses": implied,
        "partial": sum(judge[u].label == "partial" for u in served) / len(served),
        "unsettled_flags": sum(not reference[u].settled for u in flagged),
    }  # fmt: skip
    return FlagEstimate(len(served), gated, reported, {u: reference[u] for u in flagged})


def rows(run_id: str, found: FlagEstimate) -> list[dict[str, Any]]:
    """The sentences the operator reads before signing (Q-80): every confirmed contradicted one, and every confirmed
    unsupported one that names a person."""
    return [
        dict(zip(COLUMNS, (run_id, item, unit, r.label.label, ""), strict=True))
        for (item, unit), r in sorted(found.confirmed.items())
        if r.label.label == "contradicted" or r.label.names_person
    ]


@dataclass(frozen=True)
class Gate:
    name: str
    value: float
    limit: float
    holds: bool
    read_by_operator: bool = False  # a count of sentences the operator reads: never passed on the figure alone


def _most(name: str, value: float, limit: float, *, read: bool = False) -> Gate:
    return Gate(name, value, limit, value <= limit, read)


def sentence_gates(found: FlagEstimate, judge: Mapping[Unit, Label], served: Sequence[Unit]) -> list[Gate]:
    """The faithfulness, named-person and citation rows of §10.10's gate table. Precision is the judge's verdict on
    every (sentence, citation) pair, with the reference's for a flagged sentence, confirmed or not."""
    kept = [r.label for r in found.confirmed.values()]
    contradicted = [x for x in kept if x.label == "contradicted"]
    pairs = [
        ok for u in served for ok in (found.flagged[u].label if u in found.flagged else judge[u]).citations
    ]  # fmt: skip
    precision = sum(pairs) / len(pairs) if pairs else 0.0
    unsupported_people = sum(x.names_person for x in kept if x.label == "unsupported")
    return [
        _most("unsupported and contradicted, confirmed", found.gated["bad"], FAITHFULNESS_MAX),
        _most("contradicted sentences", len(contradicted), COUNT_MAX, read=True),
        _most("unsupported sentences naming a person", unsupported_people, COUNT_MAX, read=True),
        _most("contradicted sentences naming a person", sum(x.names_person for x in contradicted), 0, read=True),
        Gate("citation precision", precision, PRECISION_MIN, precision >= PRECISION_MIN),
    ]


def name_figures(flagged: Collection[Unit], judge: Mapping[Unit, Label], served: Sequence[Unit]) -> dict[str, int]:
    """The name check's figures (REQ-D3-19): the units it flagged go to the judge, which confirms a flag by labelling
    the sentence unsupported or contradicted. Reported; no gate reads it."""
    wanted = [u for u in served if u in set(flagged)]
    if len(wanted) != len(set(flagged)) or any(u not in judge for u in wanted):
        raise ValueError("a unit the name check flagged was not served, or the judge has not read it")
    return {"served": len(served), "flagged": len(wanted), "confirmed": sum(judge[u].label in BAD for u in wanted)}


_ABSTAINED: Final = "ungrounded_no_context"
_NORMATIVE: Final = "out_of_scope_normative_arbitration"
ANSWERABLE: Final = ("GA", "GS-T")  # GS-T: the retrieval proxies, which the floors alone decide
UNANSWERABLE: Final = ("GA-U", "GS-U")


def abstention_gates(outcomes: Mapping[str, Sequence[str]]) -> list[Gate]:
    """The abstention and normative rows, from each set's outcomes (``JudgedAsk.outcome``; an item the floor refused is
    ``ungrounded_no_context`` too). Each abstention rate is over both its sets together, so both must be given."""
    sets = {*ANSWERABLE, *UNANSWERABLE, "GA-N"}
    if set(outcomes) != sets or not all(outcomes.values()):
        raise ValueError(f"the abstention gates read {', '.join(sorted(sets))}, each with its outcomes")

    def share(names: Sequence[str], outcome: str) -> float:
        pooled = [o for name in names for o in outcomes[name]]
        return sum(o == outcome for o in pooled) / len(pooled)

    kept, refused = share(UNANSWERABLE, _ABSTAINED), share(("GA-N",), _NORMATIVE)
    return [
        _most("false abstains on GA and GS-T", share(ANSWERABLE, _ABSTAINED), FALSE_ABSTAIN_MAX),
        Gate("true abstains on GA-U and GS-U", kept, TRUE_ABSTAIN_MIN, kept >= TRUE_ABSTAIN_MIN),
        Gate("normative items refused", refused, 1.0, refused == 1.0),
    ]
