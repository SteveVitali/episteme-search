"""Answer labels: blind requests, competence, agreement, settlement and consensus (spec Part 10 §10.10 "Reference
labels", §10.6, §10.15; REQ-F3-13, REQ-F3-14; M3.8, ADR-054).

An :class:`Answer` is one item to label, its sentences with the documents each cites. Sol, Astra and the judge get the
same schema and each its own prompt and its own random order. ``payload`` shows the question, the sentences and the
cited documents under an opaque id: no other label, no judge verdict, no model and no run. It names each of those it
was given as a forbidden string, so the audit refuses a payload that holds one.

``competence`` is each labeler's catch count on the perturbations; below 36 of 40 the run stops. ``consensus`` takes
the sentences on which both gave the same label and the same citation verdicts. Every other one is a
:class:`Disagreement`, which the operator settles with ``settle``, one key an item. Until the operator does, three
blind reads by Claude Opus 5.5 at ``xhigh`` may settle it (Q-113; ``es_eval.settlemodel``): a
:class:`ModelSettlement`, recorded as :data:`MODEL_SETTLER`, never as ``operator``. The label at least two of the three
reads give is the settlement, its citation verdicts taken as the operator's key takes them (:func:`settled_as`); with no
two alike the sentence stays unsettled. An operator row of the same sentence replaces a model row in :func:`consensus`,
and the model row is kept. A sentence left unsettled counts as unsupported in gates and leaves the judge's calibration.
Every report resting on a model settlement prints :func:`disclosure` after the banner (REQ-F3-08 as amended).

Answers, packets and the settlement file hold or sit beside article text, so they live outside git (``outside_git``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from es.clock import Clock
from es_eval.audit import (
    DEEP_DETAIL_WORDS,
    JUDGE_WORDS,
    AuditedPayload,
    AuthoredItem,
    ClaudeOutput,
    DocumentView,
    Purpose,
    answer_label_payload,
    faithfulness_payload,
)
from es_eval.calibration import cohen_kappa
from es_eval.fingerprint import CalibrationBook, CalibrationRecord, JudgeKey, Prompt
from es_eval.golden import REFERENCE_MODEL
from es_eval.judges import ROLES, JudgeSession
from es_eval.reference import _outside_git as outside_git

__all__ = [
    "ANSWER_SCHEMA",
    "BAD",
    "JUDGE",
    "LABELERS",
    "LABELS",
    "MODEL_SETTLER",
    "PROMPTS",
    "READS",
    "SETTLE_KEYS",
    "SETTLE_MODEL_PROMPT",
    "Answer",
    "Competence",
    "Disagreement",
    "IncompetentLabelerError",
    "Label",
    "ModelRead",
    "ModelSettlement",
    "Reference",
    "Sentence",
    "Settlement",
    "add_commands",
    "agreement",
    "append_model_settlement",
    "competence",
    "consensus",
    "disclosure",
    "label_all",
    "model_settled",
    "outside_git",
    "payload",
    "prompt_of",
    "read_labels",
    "read_model_settlements",
    "read_packets",
    "read_settlements",
    "record_competence",
    "require_separate",
    "resume_all",
    "settle",
    "settle_command",
    "settled_as",
    "write_labels",
    "write_packets",
]

LABELS: Final = ("supported", "partial", "unsupported", "contradicted")
BAD: Final = frozenset({"unsupported", "contradicted"})
JUDGE: Final = "faithfulness"
LABELERS: Final = ("label-sol", "label-astra")  # Q-104
PROMPTS: Final[Mapping[str, str]] = {"label-sol": "label-sol-1", "label-astra": "label-astra-1", JUDGE: "faith-1"}
CAUGHT_SHARE: Final = 0.9  # §10.10 "Competence": 36 of the 40 perturbations
SETTLE_MODEL_PROMPT: Final = "settle-model-1"
MODEL_SETTLER: Final = f"model-settlement:{REFERENCE_MODEL}@{SETTLE_MODEL_PROMPT}"  # §10.7 as amended (Q-113)
READS: Final = 3  # §10.10 as amended: three blind reads, the label at least two give

type Unit = tuple[str, int]  # (item id, sentence number from 1)

_SENTENCE: Final = {
    "type": "object", "additionalProperties": False, "required": ["n", "label", "names_person", "citations"],
    "properties": {
        "n": {"type": "integer"}, "label": {"type": "string", "enum": list(LABELS)},
        "names_person": {"type": "boolean"},
        "citations": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["document_id", "supports"],
            "properties": {"document_id": {"type": "string"}, "supports": {"type": "boolean"}}}},
    },
}  # fmt: skip
ANSWER_SCHEMA: Final[Mapping[str, Any]] = {
    "type": "object", "additionalProperties": False, "required": ["sentences", "completeness"],
    "properties": {"sentences": {"type": "array", "items": _SENTENCE},
                   "completeness": {"type": "integer", "enum": [0, 1, 2]}},
}  # fmt: skip


def require_separate(judge: str, labelers: Sequence[str]) -> None:
    """REQ-F3-14: the judge's model is neither labeler's, and there are two labelers."""
    models = [ROLES[role].model for role in labelers]
    if len(set(models)) != 2 or ROLES[judge].model in models:
        raise ValueError(f"the judge ({ROLES[judge].model}) labels no answer, and two other models do: {models}")


def prompt_of(role: str) -> Prompt:
    version = PROMPTS[role]
    path = Path(__file__).resolve().parents[1] / "prompts" / f"{version}.md"
    return Prompt(version, path.read_text(encoding="utf-8"))


# ---- requests -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sentence:
    text: str
    citations: tuple[UUID, ...]


@dataclass(frozen=True)
class Answer:
    """An Ask answer, a summary (one document cited by every sentence) or one perturbed sentence."""

    item_id: str
    question: str
    sentences: tuple[Sentence, ...]
    summary: bool = False

    @property
    def cited(self) -> tuple[UUID, ...]:
        return tuple(dict.fromkeys(i for s in self.sentences for i in s.citations))


@dataclass(frozen=True)
class Label:
    label: str
    citations: tuple[bool, ...]  # one verdict a citation, in the sentence's order
    names_person: bool = False


def _digest(sentence: Sentence) -> str:
    """Which sentence a settlement is about. Item ids come back in every run, with other sentences under them."""
    return hashlib.sha256(json.dumps([sentence.text, *map(str, sentence.citations)]).encode()).hexdigest()


def _shown(answer: Answer) -> str:
    return "\n".join(f"{n}. {s.text} [cites: {', '.join(map(str, s.citations))}]"
                     for n, s in enumerate(answer.sentences, start=1))  # fmt: skip


def payload(
    role: str, prompt: Prompt, answer: Answer, views: Mapping[UUID, DocumentView], *, seed: int, hidden: Iterable[str]
) -> AuditedPayload:
    """One request of ``role`` about ``answer``. ``hidden`` are the strings it must not hold: the run id, the model
    that answered and whatever else would tell the labeler where the answer comes from."""
    missing = [i for i in answer.cited if i not in views]
    if missing:
        raise ValueError(f"{answer.item_id}: {len(missing)} cited document(s) may not be shown to a vendor")
    alias = hashlib.sha256(f"{seed}:{role}:{answer.item_id}".encode()).hexdigest()[:10]
    build = faithfulness_payload if ROLES[role].purpose is Purpose.FAITHFULNESS else answer_label_payload
    others = {p for r, p in PROMPTS.items() if r != role} | {m.model for r, m in ROLES.items() if r in PROMPTS}
    return build(
        prompt, AuthoredItem(alias, answer.question), ClaudeOutput(alias, _shown(answer)),
        [views[i] for i in answer.cited], words=DEEP_DETAIL_WORDS if answer.summary else JUDGE_WORDS,
        forbidden=(*hidden, *others, answer.item_id),
    )  # fmt: skip


def label_all(
    session: JudgeSession, answers: Sequence[Answer], views: Mapping[UUID, DocumentView], *, seed: int,
    hidden: Iterable[str],
) -> tuple[dict[Unit, Label], dict[str, int]]:  # fmt: skip
    """Every answer labelled by ``session``'s role in one Batch, in that role's own random order: the labels by unit,
    and each item's completeness. An item whose reply failed or does not fit its answer has no label."""
    role, banned = session.role.name, (session.run_id, *hidden)
    order = sorted(answers, key=lambda a: a.item_id)
    random.Random(f"{seed}:{role}").shuffle(order)  # noqa: S311 -- an order, not a secret
    payloads = [payload(role, session.prompt, a, views, seed=seed, hidden=banned) for a in order]
    before = len(session.calls) + len(session.failed)
    calls = session.judge_batch(payloads, tags=[a.item_id for a in order])
    return _kept([(order[int(c.custom_id.rpartition("-")[2]) - before - 1], c.output) for c in calls])


def resume_all(
    session: JudgeSession, record: Mapping[str, Any], answers: Mapping[str, Answer]
) -> tuple[dict[Unit, Label], dict[str, int]]:
    """The labels of a Batch a lost session sent (``record``, its journal), collected by ``session`` and not sent
    again; ``answers`` by item id. An item whose reply failed or does not fit its answer has no label."""
    about = dict(zip(record["ids"], record["tags"], strict=True))
    return _kept([(answers[about[c.custom_id]], c.output) for c in session.resume_batch(record)])


def _kept(replies: Iterable[tuple[Answer, Any]]) -> tuple[dict[Unit, Label], dict[str, int]]:
    labels: dict[Unit, Label] = {}
    complete: dict[str, int] = {}
    for answer, output in replies:
        read = _read(output, answer)
        if read is not None:
            labels |= {(answer.item_id, n): label for n, label in enumerate(read, start=1)}
            complete[answer.item_id] = output["completeness"]
    return labels, complete


def _read(output: Any, answer: Answer) -> list[Label] | None:
    rows = output["sentences"]
    if [row["n"] for row in rows] != list(range(1, len(answer.sentences) + 1)):
        return None
    found = []
    for row, sentence in zip(rows, answer.sentences, strict=True):
        verdicts = {c["document_id"]: c["supports"] for c in row["citations"]}
        if set(verdicts) != set(map(str, sentence.citations)):
            return None
        found.append(Label(row["label"], tuple(verdicts[str(i)] for i in sentence.citations), row["names_person"]))
    return found


# ---- competence -----------------------------------------------------------------------------------------------------


class IncompetentLabelerError(RuntimeError):
    """A labeler missed more perturbations than §10.10 allows: the run stops for the operator."""


@dataclass(frozen=True)
class Competence:
    role: str
    caught: int
    of: int

    @property
    def needed(self) -> int:
        return math.ceil(CAUGHT_SHARE * self.of)

    @property
    def passes(self) -> bool:
        return self.of > 0 and self.caught >= self.needed


def competence(role: str, labels: Mapping[Unit, Label], perturbed: Sequence[str]) -> Competence:
    """How many of the perturbed sentences ``role`` labelled unsupported or contradicted. No label is a miss."""
    caught = sum((label := labels.get((item, 1))) is not None and label.label in BAD for item in perturbed)
    return Competence(role, caught, len(perturbed))


def record_competence(
    book: CalibrationBook, clock: Clock, session: JudgeSession, checked: Competence
) -> CalibrationRecord:
    """Append the outcome under the labeler's fingerprint, where a later session looks for it, and stop the run on a
    failure."""
    returned = {call.model_returned for call in session.calls}
    if len(returned) != 1:
        raise IncompetentLabelerError(f"{checked.role} answered as {sorted(returned)}: one model, one check")
    key = JudgeKey.of(checked.role, session.role.model, session.prompt, session.effort)
    row = book.append(
        clock, key, model_returned=returned.pop(), verdict="pass" if checked.passes else "fail",
        run_id=session.run_id, figures={"caught": checked.caught, "of": checked.of, "needed": checked.needed},
    )  # fmt: skip
    if not checked.passes:
        raise IncompetentLabelerError(
            f"{checked.role} caught {checked.caught} of {checked.of} perturbations, {checked.needed} needed: ask the "
            "operator (§10.10)"
        )
    return row


# ---- agreement ------------------------------------------------------------------------------------------------------


def _figures(a: Sequence[Any], b: Sequence[Any], categories: Sequence[Any]) -> dict[str, Any]:
    """Raw agreement, Cohen's κ and Gwet's AC1, whose chance term uses each category's mean share."""
    if not a:
        return {"n": 0, "raw": None, "kappa": None, "ac1": None}
    raw = sum(x == y for x, y in zip(a, b, strict=True)) / len(a)
    counted = Counter([*a, *b])
    shares = [counted[c] / (2 * len(a)) for c in categories]
    chance = sum(p * (1 - p) for p in shares) / (len(categories) - 1)
    return {"n": len(a), "raw": raw, "kappa": cohen_kappa(a, b, categories), "ac1": (raw - chance) / (1 - chance)}


def agreement(a: Mapping[Unit, Label], b: Mapping[Unit, Label]) -> dict[str, Any]:
    """§10.10 "Report", over the sentences both labelled: all four labels, each label against the rest, citations."""
    both = sorted(a.keys() & b.keys())
    left, right = [a[u].label for u in both], [b[u].label for u in both]
    pairs = [pair for u in both for pair in zip(a[u].citations, b[u].citations, strict=True)]
    return {
        "sentences": _figures(left, right, LABELS),
        "per_label": {x: _figures([v == x for v in left], [v == x for v in right], (False, True)) for x in LABELS},
        "citations": _figures([p[0] for p in pairs], [p[1] for p in pairs], (False, True)),
    }


# ---- settlement and consensus ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Disagreement:
    """What the operator's screen shows: the sentence, its passages and both labels."""

    item_id: str
    unit: int
    sentence: str
    passages: tuple[str, ...]  # one a citation, in order
    labels: Mapping[str, Label | None]  # by labeler role
    sentence_sha256: str


@dataclass(frozen=True)
class Settlement:
    item_id: str
    unit: int
    sentence_sha256: str
    labels: Mapping[str, Label | None]
    settled: Label | None  # None: left unsettled
    seconds: float
    at: str


@dataclass(frozen=True)
class ModelRead:
    """One blind read of a disagreement (Q-113): the sentence label, the model string the session answered with, the
    effort, when, the session's id and the SHA-256 of the exact prompt it was given."""

    label: str
    model: str
    effort: str
    at: str
    session_id: str
    prompt_sha256: str


@dataclass(frozen=True)
class ModelSettlement:
    """Three blind reads of one disagreement and what they settle: the label at least two give, or None."""

    item_id: str
    unit: int
    sentence_sha256: str
    labeler: str  # MODEL_SETTLER: model-settlement:claude-opus-5.5-xhigh@<prompt>
    prompt_version: str
    reads: tuple[ModelRead, ...]
    settled: Label | None  # None: no two reads alike, so left unsettled
    at: str


@dataclass(frozen=True)
class Reference:
    """The reference label of a unit. ``settled`` is False only for a sentence the operator left open, or whose three
    model reads gave three labels."""

    label: Label
    labeler: str  # §10.7's vocabulary: ``consensus:<a>+<b>``, ``operator`` or ``model-settlement:<model>@<prompt>``
    settled: bool = True


def _same(a: Label | None, b: Label | None) -> bool:
    return a is not None and b is not None and (a.label, a.citations) == (b.label, b.citations)


def consensus(
    answers: Sequence[Answer], by_role: Mapping[str, Mapping[Unit, Label]],
    settlements: Iterable[Settlement | ModelSettlement] = (), *, only: Iterable[Unit] | None = None,
) -> tuple[dict[Unit, Reference], list[Unit]]:  # fmt: skip
    """The reference label of every sentence (or of ``only`` those), and the disagreements nobody has looked at yet.
    Either labeler naming a person is enough for ``names_person``: it decides which sentences the operator counts. An
    operator's row of a sentence beats a model settlement of it, its ``x`` included, and a model settlement beats
    nothing (§10.10 as amended, Q-113)."""
    first, second = (by_role[role] for role in LABELERS)
    by = f"consensus:{'+'.join(f'{ROLES[role].model}@{PROMPTS[role]}' for role in LABELERS)}"
    rows = list(settlements)
    looked: dict[tuple[str, int, str], Settlement | ModelSettlement] = {
        (s.item_id, s.unit, s.sentence_sha256): s for s in rows if isinstance(s, ModelSettlement)
    }
    looked |= {(s.item_id, s.unit, s.sentence_sha256): s for s in rows if isinstance(s, Settlement)}
    wanted = None if only is None else set(only)
    found: dict[Unit, Reference] = {}
    left: list[Unit] = []
    for answer in answers:
        for n, sentence in enumerate(answer.sentences, start=1):
            unit = (answer.item_id, n)
            if wanted is not None and unit not in wanted:
                continue
            a, b = first.get(unit), second.get(unit)
            person = any(x is not None and x.names_person for x in (a, b))
            if a is not None and _same(a, b):
                found[unit] = Reference(Label(a.label, a.citations, person), by)
            elif (row := looked.get((*unit, _digest(sentence)))) is None:
                left.append(unit)
            else:
                settler = row.labeler if isinstance(row, ModelSettlement) else "operator"
                if (settled := row.settled) is not None:
                    found[unit] = Reference(Label(settled.label, settled.citations, person), settler)
                else:
                    found[unit] = Reference(
                        Label("unsupported", (False,) * len(sentence.citations), person), settler, settled=False
                    )
    return found, left


def disclosure(references: Iterable[Reference]) -> str | None:
    """What a report resting on a model settlement prints after the banner (§10.10 as amended, REQ-F3-08): the labeler
    value, the units the operator settled and the units the model did, and that Claude also wrote the answers. None
    when no reference comes from a model settlement."""
    rows = list(references)
    model = [r for r in rows if r.labeler.startswith("model-settlement:")]
    if not model:
        return None
    operator = sum(r.labeler == "operator" and r.settled for r in rows)  # an operator's ``x`` settles nothing
    settled = sum(r.settled for r in model)
    named = ", ".join(sorted({r.labeler for r in model}))
    line = f"Settlements: {operator} by the operator, {settled} by the model ({named})"
    if len(model) > settled:
        line += f"; {len(model) - settled} left unsettled, no two of the model's {READS} reads alike"
    return (f"{line}. Claude Opus 5.5 settled {settled} of the labelers' disagreements; Claude also wrote the answers "
            "being judged.")  # fmt: skip


def model_settled(packet: Disagreement, read: Sequence[str]) -> Label | None:
    """The settlement of three reads' sentence labels: the label at least two give, with the citation verdicts
    :func:`settled_as` gives it, or None when no two are alike."""
    if len(read) != READS:
        raise ValueError(f"a model settlement takes {READS} reads, not {len(read)}")
    name, n = Counter(read).most_common(1)[0]
    return settled_as(name, packet) if n >= 2 else None


def write_packets(
    directory: Path, answers: Sequence[Answer], by_role: Mapping[str, Mapping[Unit, Label]], units: Sequence[Unit],
    views: Mapping[UUID, DocumentView], *, add: bool = False,
) -> Path:  # fmt: skip
    """The disagreements ``units`` for ``settle``, outside git. With ``add``, the packets already in the file are kept
    and only a sentence not yet in it is added, so a packet once written stays reachable by ``settle`` and by
    ``settle-model import``."""
    outside_git(directory).mkdir(parents=True, exist_ok=True)
    items = {answer.item_id: answer for answer in answers}
    rows = []
    for item_id, n in units:
        sentence = items[item_id].sentences[n - 1]
        words = DEEP_DETAIL_WORDS if items[item_id].summary else JUDGE_WORDS
        passages = tuple(_passage(views[i], words) for i in sentence.citations)
        labels = {role: by_role[role].get((item_id, n)) for role in LABELERS}
        rows.append(asdict(Disagreement(item_id, n, sentence.text, passages, labels, _digest(sentence))))
    path = directory / "disagreements.jsonl"
    if add:
        kept = _rows(path)
        have = {(r["item_id"], r["unit"], r["sentence_sha256"]) for r in kept}
        rows = kept + [r for r in rows if (r["item_id"], r["unit"], r["sentence_sha256"]) not in have]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _passage(view: DocumentView, words: int) -> str:
    body = " ".join((view.body or "").split()[:words])
    return f"{view.outlet}, {view.published_at.date()}: {view.headline}\n{view.description or ''}\n{body}"


def _label(row: Mapping[str, Any] | None) -> Label | None:
    return None if row is None else Label(row["label"], tuple(row["citations"]), row["names_person"])


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def write_labels(path: Path, labels: Mapping[Unit, Label], complete: Mapping[str, int]) -> None:
    """One role's labels of a run and each item's completeness, kept beside its packets: a later pass reads them."""
    outside_git(path.parent)
    rows = [{"item_id": item, "unit": n, **asdict(label)} for (item, n), label in labels.items()]
    path.write_text(json.dumps({"labels": rows, "complete": dict(complete)}) + "\n", encoding="utf-8")


def read_labels(path: Path) -> tuple[dict[Unit, Label], dict[str, int]]:
    body = json.loads(path.read_text(encoding="utf-8"))
    found = {(r["item_id"], r["unit"]): Label(r["label"], tuple(r["citations"]), r["names_person"])
             for r in body["labels"]}  # fmt: skip
    return found, body["complete"]


def read_packets(path: Path) -> list[Disagreement]:
    return [
        Disagreement(r["item_id"], r["unit"], r["sentence"], tuple(r["passages"]),
                     {role: _label(x) for role, x in r["labels"].items()}, r["sentence_sha256"])
        for r in _rows(path)
    ]  # fmt: skip


def read_settlements(path: Path) -> list[Settlement]:
    return [
        Settlement(r["item_id"], r["unit"], r["sentence_sha256"],
                   {role: _label(x) for role, x in r["labels"].items()}, _label(r["settled"]), r["seconds"], r["at"])
        for r in _rows(path)
    ]  # fmt: skip


def read_model_settlements(path: Path) -> list[ModelSettlement]:
    """``model-settlements.jsonl``: one row a settled (or still unsettled) disagreement, appended, never rewritten."""
    return [
        ModelSettlement(r["item_id"], r["unit"], r["sentence_sha256"], r["labeler"], r["prompt_version"],
                        tuple(ModelRead(**x) for x in r["reads"]), _label(r["settled"]), r["at"])
        for r in _rows(path)
    ]  # fmt: skip


def append_model_settlement(path: Path, row: ModelSettlement) -> None:
    outside_git(path.parent)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(asdict(row)) + "\n")


SETTLE_KEYS: Final[Mapping[str, str]] = {
    "1": f"take {LABELERS[0]}'s", "2": f"take {LABELERS[1]}'s", "s": "supported", "p": "partial", "u": "unsupported",
    "c": "contradicted", "x": "leave unsettled", "q": "stop here",
}  # fmt: skip


def settle(
    packets: Sequence[Disagreement], path: Path, clock: Clock, *, read_key: Callable[[], str],
    show: Callable[[str], None] = print, now: Callable[[], float] = time.monotonic,
) -> int:  # fmt: skip
    """The operator's screen: one key an item, appended to ``path`` with both labels and the seconds it took, so a
    stopped sitting goes on where it ended. A key that names a label keeps the citation verdicts on which both agree
    and, where they differ, takes a citation as supporting unless the label is unsupported or contradicted. Returns how
    many items were settled in this sitting."""
    outside_git(path.parent)
    seen, done = {(s.item_id, s.unit, s.sentence_sha256) for s in read_settlements(path)}, 0
    todo = [p for p in packets if (p.item_id, p.unit, p.sentence_sha256) not in seen]
    menu = "  ".join(f"[{key}] {what}" for key, what in SETTLE_KEYS.items())
    for n, packet in enumerate(todo, start=1):
        shown = "\n".join(f"  {role}: {_said(label)}" for role, label in packet.labels.items())
        passages = "\n\n".join(f"[{i}] {passage}" for i, passage in enumerate(packet.passages, start=1))
        show(f"\n--- {n} of {len(todo)} ---\n{passages}\n\nSENTENCE: {packet.sentence}\n{shown}\n{menu}")
        started = now()
        while (key := read_key()) not in SETTLE_KEYS or (key in "12" and packet.labels[LABELERS[int(key) - 1]] is None):
            show(menu)
        if key == "q":
            break
        row = Settlement(
            packet.item_id, packet.unit, packet.sentence_sha256, packet.labels, _chosen(key, packet),
            round(now() - started, 1), clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        )  # fmt: skip
        with path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(asdict(row)) + "\n")
        done += 1
    return done


def _said(label: Label | None) -> str:
    if label is None:
        return "no label"
    verdicts = ", ".join(f"[{n}] {'supports' if ok else 'does not'}" for n, ok in enumerate(label.citations, start=1))
    return f"{label.label}; {verdicts}"


def _chosen(key: str, packet: Disagreement) -> Label | None:
    if key == "x":
        return None
    if key in "12":
        return packet.labels[LABELERS[int(key) - 1]]
    return settled_as(SETTLE_KEYS[key], packet)


def settled_as(name: str, packet: Disagreement) -> Label:
    """The label ``name`` with the citation verdicts on which both labelers agree and, where they differ, a citation
    taken as supporting unless ``name`` is unsupported or contradicted: the operator's key and the model's majority
    alike (§10.10)."""
    given = [x.citations for x in packet.labels.values() if x is not None]
    verdicts = [{c[i] for c in given} for i in range(len(packet.passages))]
    return Label(name, tuple(v.pop() if len(v) == 1 else name not in BAD for v in verdicts))


# ---- the command -----------------------------------------------------------------------------------------------------


def _one_key() -> str:  # pragma: no cover -- a terminal
    """One key press, without Enter."""
    import sys  # noqa: PLC0415
    import termios  # noqa: PLC0415
    import tty  # noqa: PLC0415

    stdin = sys.stdin.fileno()
    before = termios.tcgetattr(stdin)
    try:
        tty.setcbreak(stdin)
        return sys.stdin.read(1).lower()
    finally:
        termios.tcsetattr(stdin, termios.TCSADRAIN, before)


def add_commands(commands: Any) -> None:
    command = commands.add_parser("settle", help="settle the answer labelers' disagreements, one key each (§10.10)")
    command.add_argument("--dir", type=Path, required=True, help="the packets' directory, outside git")


def settle_command(args: argparse.Namespace, clock: Clock) -> int:
    """``es-eval settle --dir DIR``: ``disagreements.jsonl`` in, ``settlements.jsonl`` beside it."""
    packets, path = read_packets(args.dir / "disagreements.jsonl"), args.dir / "settlements.jsonl"
    if not packets:
        print(f"no disagreements in {args.dir}")
        return 1
    settle(packets, path, clock, read_key=_one_key)
    rows = read_settlements(path)
    print(f"{len(rows)} of {len(packets)} settled, {sum(r.seconds for r in rows) / 60:.0f} minutes in all")
    return 0
