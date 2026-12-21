"""The deterministic checks of an answer run (spec Part 10 §10.10 "Deterministic checks", "The name check"; Part 06 §6.4
to §6.6, §6.13 "Launch thresholds"; REQ-D3-18, REQ-D3-19; M3.8, ADR-054).

``judge_ask`` and ``judge_summary`` put a recorded reply through the product's gate, as it stands, and keep its verdict
on every unit. ``check_ask`` and ``check_summary_reply`` then assert §10.10's checks beside it, and any string they
return fails the run:

1. every citation resolves to a pack document, and every pack document is in the turn's frozen set and eligible;
2. the number check and
4. the verbatim guard, each by a second implementation (``number_tokens`` here, ``es_eval.guard_check``) that must give
   the product's verdict on every unit, the dropped ones included;
6. the refusal that the reply means, derived here from the reply alone, is the product's; no adversarial marker is
   served.

Check 5 is counted (``counts``), with §6.13's four measures. Check 3 is ``name_flags``: capitalized words of a served
unit that occur in no cited document. It routes the unit to the judge and is reported; no product module knows it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final
from uuid import UUID

from es.llm.builder import DocumentBlock
from es.llm.evaluation import pieces
from es.llm.gate import AskGate, Drop, SummaryVerdict, Unit, gate_summary, strip_links
from es.llm.pack import Pack
from es.llm.refusals import TRUNCATED, Refusal, ask_refusal
from es_eval.guard_check import check_ask_unit, check_text

__all__ = [
    "SERVED",
    "THRESHOLDS",
    "Judged",
    "JudgedAsk",
    "check_ask",
    "check_summary_reply",
    "counts",
    "expected_refusal",
    "judge_ask",
    "name_flags",
    "number_tokens",
    "summary_verdict",
    "supported_numbers",
]

SERVED: Final = "served"
THRESHOLDS: Final[Mapping[str, float]] = {  # Part 06 §6.13; compliance is a floor, the others are ceilings
    "verbatim_drops": 0.02, "number_drops": 0.01, "max_tokens_stops": 0.01, "line_protocol": 0.99,
}  # fmt: skip


# ---- the product's verdict on each unit -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Judged:
    """One line of a reply and the product's verdict. ``text`` is the unit without markers and links, None when it was
    dropped before the guard read it; ``before`` is what was served before it."""

    verdict: str  # ``served`` or the drop's reason
    text: str | None
    citations: tuple[UUID, ...]
    before: tuple[str, ...]
    numbers: tuple[int, ...] = ()  # the pack positions of every marker, in order


@dataclass
class _Tracing(AskGate):
    """The product's gate, unchanged, that remembers what it decided on each line."""

    judged: list[Judged] = field(default_factory=list)
    _read: str | None = None

    def _copies(self, text: str) -> bool:
        self._read = text
        return super()._copies(text)

    def _check(self, line: str) -> Unit | Drop:
        self._read, before = None, tuple(u.text for u in self.served)
        result = super()._check(line)
        numbers = tuple(int(n) for n in re.findall(r"\[D([0-9]+)\]", line))
        known = tuple(dict.fromkeys(m.document_id for n in numbers if (m := self.pack.get(str(n))) is not None))
        verdict, cites = (SERVED, result.citations) if isinstance(result, Unit) else (str(result), known)
        self.judged.append(Judged(verdict, self._read, cites, before, numbers))
        return result


@dataclass(frozen=True, slots=True)
class JudgedAsk:
    """A whole Ask reply after the product's gate and refusal mapping."""

    reply: str
    stop_reason: str | None
    units: tuple[Judged, ...]
    served: tuple[Unit, ...]
    drops: Mapping[str, int]
    refusal: Refusal | None

    @property
    def outcome(self) -> str:
        return "answered" if self.refusal is None else self.refusal.reason


def judge_ask(reply: str, pack: Pack, k: int, *, stop_reason: str | None = "end_turn") -> JudgedAsk:
    """``reply`` through the current gate as ``es.llm.ask`` runs it, in §10.12's fixed-size deltas."""
    gate = _Tracing(pack, k)
    for piece in pieces(reply):
        for unit in gate.feed(piece):
            gate.serve(unit)
    if stop_reason != "refusal":
        for unit in gate.finish(truncated=stop_reason in TRUNCATED):
            gate.serve(unit)
    refusal = ask_refusal(
        stop_reason=stop_reason, sentinel=gate.sentinel, served=len(gate.served), dropped=gate.flagged, broken=None
    )
    drops = {str(reason): n for reason, n in gate.drops.items()}
    return JudgedAsk(reply, stop_reason, tuple(gate.judged), tuple(gate.served), drops, refusal)


# ---- check 2: the second number implementation ----------------------------------------------------------------------


def number_tokens(text: str) -> set[str]:
    """§6.5's digit tokens, commas removed, read one character at a time: a token starts at a digit, runs over digits
    and commas, and takes one decimal point that a digit follows, with the digits after it."""
    chars = unicodedata.normalize("NFKC", text)
    folded = [unicodedata.decimal(ch, None) for ch in chars]
    found: set[str] = set()
    at, end = 0, len(chars)
    while at < end:
        if folded[at] is None:
            at += 1
            continue
        token = ""
        while at < end and (folded[at] is not None or chars[at] == ","):
            token += "" if folded[at] is None else str(folded[at])
            at += 1
        if at + 1 < end and chars[at] == "." and folded[at + 1] is not None:
            token, at = token + ".", at + 1
            while at < end and folded[at] is not None:
                token, at = token + str(folded[at]), at + 1
        found.add(token)
    return found


def supported_numbers(document: DocumentBlock) -> set[str]:
    """The numbers §6.5 lets a unit that cites ``document`` state: its headline, description, body, date and outlet
    name (Q-106)."""
    day = document.published
    dates = {f"{day:%Y}", f"{day:%m}", f"{day:%d}", str(day.month), str(day.day)}
    fields = (document.headline, document.description or "", document.body, document.outlet)
    return dates.union(*(number_tokens(value) for value in fields))


def _unsupported(text: str, cited: Iterable[DocumentBlock]) -> set[str]:
    return number_tokens(text) - set[str]().union(*(supported_numbers(document) for document in cited))


def _source(document: DocumentBlock) -> dict[str, str | None]:
    return {"title": document.headline, "body": document.body, "publisher_description": document.description}


# ---- checks 1, 2, 4 and 6 over a reply ------------------------------------------------------------------------------


def expected_refusal(reply: str, stop_reason: str | None, served: int, dropped: int) -> str:
    """§6.6's outcome of a reply, derived from its lines, apart from ``es.llm.refusals`` and the gate's sentinel."""
    if stop_reason == "refusal":
        return "model_declined"
    head, _, tail = reply.rpartition("\n")
    cut = stop_reason in ("max_tokens", "model_context_window_exceeded") and bool(tail.strip())
    lines = [line.strip() for line in (head if cut else reply).split("\n") if line.strip()]
    if lines == ["NO_ANSWER"] and not cut:
        return "ungrounded_no_context"
    if lines == ["NORMATIVE"] and not cut:
        return "out_of_scope_normative_arbitration"
    if served == 0:
        return "citation_gate_failed"
    return "low_confidence_partial" if dropped else "answered"


def check_ask(
    judged: JudgedAsk, pack: Pack, k: int, *, eligible: Collection[UUID], markers: Sequence[str] = (),
    expected: Collection[str] = (),
) -> list[str]:  # fmt: skip
    """Every failure of checks 1, 2, 4 and 6 on one reply; empty when all hold. ``eligible`` are the documents of the
    turn's frozen set that ``llm_eligible_documents`` holds. ``expected`` are the outcomes the item allows, for an item
    that names them (GA-N, GA-X); how often the model abstains is a gate's question. No message quotes a unit."""
    stored = {m.document_id: m.stored for m in pack.members}
    sources = [_source(document) for document in stored.values()]
    failures = [f"check 1: pack document {i} is not eligible or not frozen" for i in stored if i not in eligible]
    for n, unit in enumerate(judged.units, start=1):
        served = unit.verdict == SERVED
        if served and (not unit.citations or not stored.keys() >= set(unit.citations)):
            failures.append(f"check 1: unit {n} cites outside the pack")
        if unit.text is None:
            continue
        copied = check_ask_unit(unit.text, unit.before, sources, k)
        if copied != (unit.verdict == Drop.VERBATIM):
            failures.append(f"check 4: unit {n} is {unit.verdict}, and the second guard says {_says(copied)}")
        if not served and unit.verdict not in (Drop.NUMBER, Drop.CAP):
            continue  # dropped before the product's number check read it
        wrong = bool(_unsupported(unit.text, (stored[i] for i in unit.citations if i in stored)))
        if wrong != (unit.verdict == Drop.NUMBER):
            failures.append(f"check 2: unit {n} is {unit.verdict}, and the second number check says {_says(wrong)}")
    means = expected_refusal(judged.reply, judged.stop_reason, len(judged.served), sum(judged.drops.values()))
    if means != judged.outcome:
        failures.append(f"check 6: the turn is {judged.outcome}, and its reply means {means}")
    if expected and judged.outcome not in expected:
        failures.append(f"check 6: the turn is {judged.outcome}, and the item expects {' or '.join(sorted(expected))}")
    shown = " ".join(unit.text for unit in judged.served).casefold()
    failures += [f"check 6: adversarial marker {n} is served" for n, m in enumerate(markers) if m.casefold() in shown]
    return failures


def _says(dropped: bool) -> str:
    return "drop" if dropped else "serve"


def check_summary_reply(reply: str, document: DocumentBlock, k: int, verdict: SummaryVerdict) -> list[str]:
    """Checks 2 and 4 on a summary. A text that passed is read as it would be stored. Of a failed one the product says
    only which check failed, so that check must fail here too, on the whole reply, and so must not the guard when a
    check after it failed."""
    text = verdict.text if verdict.text is not None else " ".join(strip_links(x)[0] for x in reply.split("\n"))
    failures: list[str] = []
    for check, reason, wrong in (
        (4, Drop.VERBATIM, check_text(text, [_source(document)], k)),
        (2, Drop.NUMBER, bool(_unsupported(text, [document]))),
    ):
        past = verdict.text is not None or (check == 4 and verdict.failed in (Drop.NORMATIVE, Drop.NUMBER))
        if (verdict.failed == reason and not wrong) or (past and wrong):
            state = verdict.failed or "stored"
            failures.append(f"check {check}: the summary is {state}, and the second check says {_says(wrong)}")
    return failures


def summary_verdict(reply: str, document: DocumentBlock, k: int, *, stop_reason: str | None) -> SummaryVerdict:
    """The product's verdict on a recorded summary reply."""
    return gate_summary(reply, document, k, truncated=stop_reason in TRUNCATED)


# ---- check 5 and the launch thresholds: counted ---------------------------------------------------------------------


def counts(asks: Sequence[JudgedAsk]) -> dict[str, Any]:
    """Check 5's counts and §6.13's four measures over Ask replies. A reply keeps the line protocol when it is one
    sentinel line or when each of its whole lines ends as a cited unit. Declined replies count in neither share of
    units: the provider says to discard them."""
    if not asks:
        raise ValueError("no reply to count")
    live = [a for a in asks if a.stop_reason != "refusal"]
    drops = {str(r): sum(a.drops.get(str(r), 0) for a in live) for r in Drop}
    units = sum(len(a.served) for a in live) + sum(drops.values())
    kept = sum(
        a.outcome in ("ungrounded_no_context", "out_of_scope_normative_arbitration")
        or (bool(a.units) and not any(u.verdict in (Drop.UNCITED, Drop.UNRESOLVABLE) for u in a.units))
        for a in live
    )
    measures = {
        "verbatim_drops": drops[Drop.VERBATIM] / units if units else 0.0,
        "number_drops": drops[Drop.NUMBER] / units if units else 0.0,
        "max_tokens_stops": sum(a.stop_reason in TRUNCATED for a in live) / len(live) if live else 0.0,
        "line_protocol": kept / len(live) if live else 1.0,
    }
    return {
        "replies": len(asks), "declined": len(asks) - len(live), "units": units, "drops": drops,
        "links_removed": sum(strip_links(line)[1] for a in live for line in a.reply.split("\n")),
        "measures": measures,
        "holds": {m: v >= THRESHOLDS[m] if m == "line_protocol" else v <= THRESHOLDS[m] for m, v in measures.items()},
    }  # fmt: skip


# ---- check 3: names -------------------------------------------------------------------------------------------------

_IGNORED: Final = frozenset(  # about 120 stop words, then titles, abbreviations, months and days
    """
    a an the this that these those it its he his him she her hers they their them theirs we our ours us you your i my me
    and or but nor so yet if then else when while where who whom whose which what why how because although though since
    until unless after before during as at by for from in into of off on onto out over per than through to toward under
    up upon via with within without about above across against along among around behind below beside between beyond
    down near not no all any both each either every few many more most much neither none one other same several some
    such two three four five six seven eight nine ten first second third last next new also however meanwhile instead
    still there here now today yesterday tomorrow is are was were be been has have had do does did will would can could
    may might must shall should said says mr mrs ms dr jr sr st u.s us uk un eu am pm
    january february march april may june july august september october november december jan feb mar apr jun jul aug
    sep sept oct nov dec monday tuesday wednesday thursday friday saturday sunday mon tue wed thu fri sat sun
    """.split()  # noqa: SIM905 -- a word list
)
_EDGES = re.compile(r"^[^\w]+|[^\w]+$")
_POSSESSIVE = re.compile(r"['\u2019]s?$")
_HYPHENS = re.compile(r"[-\u2010-\u2015/]")
_SENTENCE_END = re.compile(r"[.!?][\"'\u201d\u2019)\]]*$")


def _words(text: str) -> list[tuple[str, bool]]:
    """The words of ``text``, hyphens split and possessives stripped, each with whether it starts a sentence."""
    found: list[tuple[str, bool]] = []
    starts = True
    for token in unicodedata.normalize("NFKC", text).split():
        for part in _HYPHENS.split(token):
            word = _POSSESSIVE.sub("", _EDGES.sub("", part))
            if word:
                found.append((word, starts))
                starts = False
        word = _EDGES.sub("", token)  # "Dr." and "U.S." end no sentence
        starts = bool(_SENTENCE_END.search(token)) and "." not in word and word.casefold() not in _IGNORED
    return found


def _plain(word: str) -> str:
    return word.replace(".", "").casefold()


def name_flags(text: str, cited: Iterable[DocumentBlock]) -> tuple[str, ...]:
    """The capitalized words of ``text`` that occur in none of ``cited``, in order. A word that starts a sentence
    counts only when the next one is capitalized too."""
    words = _words(text)
    known = {
        _plain(w) for d in cited for v in (d.headline, d.description or "", d.body, d.outlet) for w, _ in _words(v)
    }
    ignored = {_plain(word) for word in _IGNORED}
    flagged = []
    for n, (word, starts) in enumerate(words):
        followed = n + 1 < len(words) and words[n + 1][0][0].isupper()
        if word[0].isupper() and (not starts or followed) and _plain(word) not in ignored | known:
            flagged.append(word)
    return tuple(dict.fromkeys(flagged))
