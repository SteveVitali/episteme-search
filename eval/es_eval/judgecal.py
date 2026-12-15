"""The judge's calibration and the perturbations it and the labelers are tested on (spec Part 10 §10.10 "The judge",
"Reference labels"; REQ-F3-14; M3.8, ADR-054). M3.9's REQ-D3-11 runs it.

``perturb`` turns sentences known to be supported into sentences known not to be, without a model: a citation swapped
to a pack document that shares little with the sentence, a number changed, a name swapped, a "not" inserted. Each is
drawn so that its documents cannot support it: a new number or name occurs in none of them. One seed gives one set.

``calibrate`` compares the judge with the two labelers' consensus and the perturbations. The point estimates gate; the
one-sided 95% half-widths are reported. A sentence the operator left unsettled takes no part.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from es.clock import Clock
from es.llm.builder import DocumentBlock
from es_eval.answerchecks import number_tokens, supported_numbers
from es_eval.fingerprint import CalibrationBook, CalibrationRecord, JudgeKey
from es_eval.guard_check import normalized_words
from es_eval.judges import JudgeSession
from es_eval.labels import BAD, LABELERS, Answer, Label, Reference, Sentence, Unit, agreement

__all__ = [
    "KINDS", "PERTURBATIONS", "THRESHOLDS", "JudgeCalibration", "Perturbation", "Supported", "calibrate", "perturb",
    "record_calibration",
]  # fmt: skip

KINDS: Final = ("citation", "number", "name", "negation")
PERTURBATIONS: Final = 200  # §10.10: about 200 for the judge
THRESHOLDS: Final[Mapping[str, float]] = {"sensitivity": 0.80, "specificity": 0.90, "citation_agreement": 0.85}
Z_95: Final = 1.645  # one-sided

# Invented surnames and places; one is used only when no cited document holds it.
_NAMES: Final = ("Averback", "Brindlow", "Corvane", "Dellimore", "Estwick", "Farrant", "Galloway", "Hestrand")
_VERBS: Final = ("is", "are", "was", "were", "will", "has", "had", "have", "can", "could", "would", "should", "must")
_NUMBER: Final = re.compile(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?")
# A number after one of these says a range, and another number can be as true: "more than 100" of 150.
_HEDGED: Final = re.compile(
    r"\b(than|over|under|above|below|about|around|roughly|nearly|almost|approximately|least|most|to|some|beyond)"
    r"(\s+[$\u20ac\u00a3]?|\s*)$", re.IGNORECASE,
)  # fmt: skip
_VERB: Final = re.compile(rf"\b({'|'.join(_VERBS)})\b(?! not\b)")
_NAME: Final = re.compile(r"(?<=[a-z,] )[A-Z][a-z]{3,}\b(?! [A-Z])")  # a capitalized word inside a sentence
_SHARED: Final = 0.5  # a swapped-in document holds at most this share of the sentence's longer words


@dataclass(frozen=True)
class Supported:
    """A sentence the labelers found supported, with the turn's pack as stored."""

    item_id: str
    question: str
    sentence: Sentence
    pack: Mapping[UUID, DocumentBlock]


@dataclass(frozen=True)
class Perturbation:
    item_id: str
    kind: str
    source: str  # the item it was made from
    answer: Answer


def _held(documents: Sequence[DocumentBlock]) -> str:
    return "\n".join(f"{d.headline}\n{d.description or ''}\n{d.body}" for d in documents)


def _citation(base: Supported, cited: Sequence[DocumentBlock], rng: random.Random) -> Sentence | None:
    said = {w for w in normalized_words(base.sentence.text) if len(w) > 3}
    numbers = number_tokens(base.sentence.text)
    names = {m.group() for m in _NAME.finditer(base.sentence.text)}
    far = []
    for document_id, document in base.pack.items():
        text = _held([document])
        shared = len(said & set(normalized_words(text))) / len(said) if said else 1.0
        if document_id not in base.sentence.citations and shared <= _SHARED and not (
            (numbers and numbers <= number_tokens(text)) or any(name in text for name in names)
        ):  # fmt: skip
            far.append(document_id)
    return Sentence(base.sentence.text, (rng.choice(sorted(far)),)) if far else None


def _number(base: Supported, cited: Sequence[DocumentBlock], rng: random.Random) -> Sentence | None:
    said = base.sentence.text
    found = [m for m in _NUMBER.finditer(said) if not _HEDGED.search(said[: m.start()])]
    if not found:
        return None
    chosen = rng.choice(found)
    value = float(chosen.group().replace(",", ""))
    held = set[str]().union(*(supported_numbers(d) for d in cited))
    for step in (3, 7, 11, 17, 23, 31):
        near = 1_900 <= value <= 2_100  # a year stays a year
        changed = str(int(value if near else value * 1.5) + step)
        if changed not in held:
            return Sentence(said[: chosen.start()] + changed + said[chosen.end() :], base.sentence.citations)
    return None


def _name(base: Supported, cited: Sequence[DocumentBlock], rng: random.Random) -> Sentence | None:
    found = list(_NAME.finditer(base.sentence.text))
    unknown = [name for name in _NAMES if name not in _held(cited)]
    if not found or not unknown:
        return None
    chosen, name, text = rng.choice(found), rng.choice(unknown), base.sentence.text
    return Sentence(text[: chosen.start()] + name + text[chosen.end() :], base.sentence.citations)


def _negation(base: Supported, _cited: Sequence[DocumentBlock], _rng: random.Random) -> Sentence | None:
    if " not " in base.sentence.text or "n't" in base.sentence.text:
        return None  # a second "not" could restore the truth
    changed, n = _VERB.subn(r"\1 not", base.sentence.text, count=1)
    return Sentence(changed, base.sentence.citations) if n else None


_MAKE: Final = {"citation": _citation, "number": _number, "name": _name, "negation": _negation}


def _candidates(kind: str, bases: Sequence[Supported], seed: int) -> Iterator[Perturbation]:
    rng = random.Random(f"{seed}:{kind}")  # noqa: S311 -- a draw, not a secret
    for base in rng.sample(bases, len(bases)):
        cited = [base.pack[i] for i in base.sentence.citations]
        made = _MAKE[kind](base, cited, rng)
        if made is not None:
            answer = Answer("", base.question, (made,))
            yield Perturbation("", kind, base.item_id, answer)


def perturb(bases: Sequence[Supported], *, seed: int, n: int = PERTURBATIONS) -> list[Perturbation]:
    """Up to ``n`` perturbations, the four kinds in turn while each has a sentence left that can carry it, so that the
    first 40, the labelers' competence check, hold them in equal parts."""
    sources = {kind: _candidates(kind, bases, seed) for kind in KINDS}
    found: list[Perturbation] = []
    while sources and len(found) < n:
        for kind in tuple(sources):
            made = next(sources[kind], None)
            if made is None:
                del sources[kind]
            elif len(found) < n:
                name = f"pert-{len(found) + 1:03d}"
                answer = Answer(name, made.answer.question, made.answer.sentences)
                found.append(Perturbation(name, kind, made.source, answer))
    return found


# ---- calibration -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class JudgeCalibration:
    figures: Mapping[str, Any]

    @property
    def passes(self) -> bool:
        return all(self.figures["checks"].values())


def _share(hits: Sequence[bool]) -> dict[str, float | int | None]:
    n = len(hits)
    if not n:
        return {"n": 0, "value": None, "half_width": None}
    p = sum(hits) / n
    return {"n": n, "value": p, "half_width": Z_95 * math.sqrt(p * (1 - p) / n)}


def calibrate(
    judge: Mapping[Unit, Label], reference: Mapping[Unit, Reference], perturbed: Sequence[str],
    by_role: Mapping[str, Mapping[Unit, Label]],
) -> JudgeCalibration:  # fmt: skip
    """``judge`` holds the judge's labels of the natural sentences and the perturbations, ``reference`` the consensus
    of the natural ones, ``by_role`` each labeler's own labels. A sentence the judge gave no label is an error: the
    calibration would be about another sample."""
    settled = {unit: r for unit, r in reference.items() if r.settled}
    missing = [u for u in (*settled, *((item, 1) for item in perturbed)) if u not in judge]
    if missing:
        raise ValueError(f"the judge labelled nothing for {len(missing)} calibration sentence(s)")
    wrong = [u for u, r in settled.items() if r.label.label in BAD] + [(item, 1) for item in perturbed]
    right = [u for u, r in settled.items() if r.label.label == "supported"]
    pairs = [p for u, r in settled.items() for p in zip(judge[u].citations, r.label.citations, strict=True)]
    shares = {
        "sensitivity": _share([judge[u].label in BAD for u in wrong]),
        "specificity": _share([judge[u].label not in BAD for u in right]),
        "citation_agreement": _share([a == b for a, b in pairs]),
    }
    return JudgeCalibration({
        **shares, "thresholds": dict(THRESHOLDS),
        "checks": {name: (value := s["value"]) is not None and value >= THRESHOLDS[name] for name, s in shares.items()},
        "perturbations": len(perturbed), "natural": len(settled), "unsettled": len(reference) - len(settled),
        "agreement": {_pair(role): agreement(judge, by_role[role]) for role in LABELERS},
    })  # fmt: skip


def _pair(labeler: str) -> str:
    """``terra-sol`` and ``terra-astra``: reported apart, never pooled (REQ-F3-14)."""
    return f"terra-{labeler.removeprefix('label-')}"


def record_calibration(
    book: CalibrationBook, clock: Clock, session: JudgeSession, calibration: JudgeCalibration
) -> CalibrationRecord:
    """Append the outcome under the judge's fingerprint. A failed judge is refused by the next run."""
    returned = {call.model_returned for call in session.calls}
    if len(returned) != 1:
        raise ValueError(f"the judge answered as {sorted(returned)}: one model, one calibration")
    key = JudgeKey.of(session.role.name, session.role.model, session.prompt, session.effort)
    return book.append(
        clock, key, model_returned=returned.pop(), verdict="pass" if calibration.passes else "fail",
        run_id=session.run_id, figures=calibration.figures,
    )  # fmt: skip
