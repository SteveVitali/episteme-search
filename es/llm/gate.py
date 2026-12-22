"""The line protocol and the per-unit output gate (spec Part 06 §6.4, §6.5; Part 02 §2.2; REQ-C4-07, REQ-C4-08,
REQ-B1-17, REQ-B2-04, REQ-A3-12; I-1).

Claude writes one sentence a line, a **unit**. Nothing it wrote reaches a caller but through this module. The checks are
pure functions of the unit, the pack and the versioned rules, run in §6.5's order; the first that fails drops the unit:

1. the whole reply is one sentinel line of the route (``Sentinel``; §6.6 and §6.8 give its outcome);
2. Ask: ``[Dn]`` markers leave the text and become citations of the pack's documents. No marker, or none that resolves,
   drops the unit (``uncited``, ``unresolvable``). Two ids in one bracket are no marker: they leave the text and cite
   nothing;
3. links go: a Markdown link keeps its text, a URL is removed;
4. the verbatim guard on the served text, against every pack document as stored, cited or not (``verbatim``);
5. normative cues (``normative``; ``es.llm.cues``);
6. every number occurs in a cited document (``number``);
7. the caps (``cap``).

**Ask** (``AskGate``) is fed the reply's text as it streams. ``feed`` and ``finish`` return the units to serve, in
order; the turn re-checks each one's citations and calls ``serve`` or ``withdraw``, so a unit that is withdrawn counts
as dropped and is no part of what a later unit is tested after. **Summary** (``gate_summary``) judges a whole reply at
once: one failure fails it, except that text past the cap is cut at a sentence end. ``es.llm.summarize`` calls it.

Drops count in ``answer_gate_drops_<reason>`` and in the turn's ``citation_health``; no text is logged or counted.
A change to rule 3, 5, 6 or the summary cap is a new ``GATE_RULES_VERSION`` (``es.guard``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final
from uuid import UUID

from es.guard import PackDocument, forbidden_grams, grams, words
from es.llm.builder import DocumentBlock
from es.llm.cues import is_normative, load_cues
from es.llm.pack import Pack, PackMember
from es.obs.metrics import METRICS

__all__ = [
    "ASK_UNITS",
    "ASK_WORDS",
    "SUMMARY_WORDS",
    "AskGate",
    "Drop",
    "Sentinel",
    "SummaryVerdict",
    "Unit",
    "gate_summary",
    "strip_links",
]

ASK_UNITS: Final = 8  # served units of a turn
ASK_WORDS: Final = 200  # served words of a turn
SUMMARY_WORDS: Final = 90


class Drop(StrEnum):
    """``answer_gate_drops{reason}``."""

    UNCITED = "uncited"
    UNRESOLVABLE = "unresolvable"
    VERBATIM = "verbatim"
    NORMATIVE = "normative"
    NUMBER = "number"
    CAP = "cap"


class Sentinel(StrEnum):
    NO_ANSWER = "NO_ANSWER"
    NORMATIVE = "NORMATIVE"
    NO_SUMMARY = "NO_SUMMARY"


_ASK_SENTINELS = frozenset({Sentinel.NO_ANSWER.value, Sentinel.NORMATIVE.value})

URL_STRIPS = "answer_url_strips"
REMOVED_MARKERS = "answer_removed_markers"


def _drops(reason: Drop) -> str:
    return f"answer_gate_drops_{reason.value}"


for _reason in Drop:
    METRICS.declare(_drops(_reason), f"generated units dropped by the output gate, reason {_reason.value}")
METRICS.declare(URL_STRIPS, "links removed from generated units (Part 06 §6.5 check 3)")
METRICS.declare(REMOVED_MARKERS, "citation markers naming no pack document, removed (Part 06 §6.4)")


# ---- the line protocol (§6.4) -------------------------------------------------------------------------------------

_ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'"}
_ENTITY = re.compile("|".join(_ENTITIES))
_MARKER = re.compile(r"\s?\[D([0-9]+)\]")
_COMBINED = re.compile(r"\s?\[D[0-9]+(?:[\s,;&\u2013-]|and|D[0-9]+)+\]")  # ``[D1, D2]``: not the protocol's form


def _unescape(text: str) -> str:
    """The five XML entities, once: ``&amp;lt;`` is the text ``&lt;``."""
    return _ENTITY.sub(lambda m: _ENTITIES[m.group()], text)


# ---- links, numbers -----------------------------------------------------------------------------------------------

_URL = re.compile(r"<?(?:[a-z][a-z0-9+.-]{0,30}://|www\.)\S*", re.I)  # bounded, so a long run of letters costs no more
_AFTER_URL = ".,;:!?'\"\u201d\u2019)]>"  # what closes the sentence around a URL is not part of it
_EMPTY_BRACKETS = re.compile(r"\(\s*\)|\[\s*\]")
_SPACE_BEFORE_MARK = re.compile(r"\s+(?=[.,;:!?])")
_NUMBER = re.compile(r"[0-9][0-9,]*(?:\.[0-9]+)?")


def _without_url(match: re.Match[str]) -> str:
    url = match.group()
    return url[len(url.rstrip(_AFTER_URL)) :].removeprefix(">")


def _unlinked(text: str) -> tuple[str, int]:
    """``text`` with each Markdown link, ``[text](target)``, reduced to its text. Brackets and parentheses nest in both
    parts. Where they do not balance, as an escaped one can look, the widest reading is taken: the first ``[`` and the
    last ``)``. One pass, linear in the text."""
    if "](" not in text:
        return text, 0
    closes: dict[int, int] = {}
    parens: list[int] = []
    for n, ch in enumerate(text):
        if ch == "(":
            parens.append(n)
        elif ch == ")" and parens:
            closes[parens.pop()] = n
    first, last = text.find("["), text.rfind(")")
    cut: list[tuple[int, int]] = []  # half-open spans to leave out
    brackets: list[int] = []
    for n, ch in enumerate(text):
        if ch == "[":
            brackets.append(n)
        elif ch == "]":
            start = brackets.pop() if brackets else first
            end = closes.get(n + 1, last)
            if text.startswith("](", n) and 0 <= start < n < end:
                cut += [(start, start + 1), (n, end + 1)]
    left, at = [], 0
    for start, end in sorted(cut):
        left.append(text[at : max(at, start)])
        at = max(at, end)
    return "".join(left) + text[at:], len(cut) // 2


def strip_links(text: str) -> tuple[str, int]:
    """``text`` without links, and how many were removed. Repeated until none is left, because taking one out, or
    closing the gap it leaves, can join the halves of another."""
    removed = 0
    while True:
        text, links = _unlinked(text)
        text, urls = _URL.subn(_without_url, text)
        if not links + urls:
            return text, removed
        removed += links + urls
        text = _SPACE_BEFORE_MARK.sub("", " ".join(_EMPTY_BRACKETS.sub("", text).split()))


def _numbers(text: str) -> set[str]:
    """The digit tokens of ``text``, commas removed. A digit of any script, and a compatibility form such as a
    full-width one, reads as the ASCII digit of its value."""
    folded = unicodedata.normalize("NFKC", text)
    if not folded.isascii():
        folded = "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in folded)
    return {m.group().replace(",", "") for m in _NUMBER.finditer(folded)}


def _date_numbers(day: date) -> set[str]:
    return {str(day.year), str(day.month), str(day.day), f"{day.month:02d}", f"{day.day:02d}"}


def _document_numbers(stored: DocumentBlock) -> set[str]:
    """The numbers a unit citing ``stored`` may state: its headline, body, date, description and outlet name, the
    registry name the request shows in the document's ``outlet`` attribute (§6.5, Q-106)."""
    found = _numbers(stored.headline) | _numbers(stored.body) | _numbers(stored.outlet)
    found |= _date_numbers(stored.published)
    return found | (_numbers(stored.description) if stored.description else set())


def _guarded(stored: DocumentBlock) -> PackDocument:
    return PackDocument(stored.headline, stored.body, stored.description)


def _has_words(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


# ---- Ask ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Unit:
    """One sentence that passed every check, with the documents it cites in first-appearance order."""

    text: str
    citations: tuple[UUID, ...]


@dataclass
class AskGate:
    """One turn's parser and gate over ``pack``, with ``k`` from ``verbatim_guard_k``."""

    pack: Pack
    k: int
    served: list[Unit] = field(default_factory=list)
    drops: dict[Drop, int] = field(default_factory=dict)
    sentinel: Sentinel | None = None
    _buffer: str = ""
    _held: str | None = None  # a first line that is a sentinel, until more follows or the reply ends
    _started: bool = False
    _finished: bool = False

    def __post_init__(self) -> None:
        self._forbidden = forbidden_grams([_guarded(m.stored) for m in self.pack.members], self.k)
        self._numbers: dict[UUID, set[str]] = {}
        self._cues = load_cues()

    @property
    def checked(self) -> int:
        return len(self.served) + self.flagged

    @property
    def flagged(self) -> int:
        return sum(self.drops.values())

    def feed(self, delta: str) -> Iterable[Unit]:
        """The units that ``delta`` completes and that pass. Consume each, and ``serve`` or ``withdraw`` it, before
        the next: a unit is tested after the ones served before it."""
        self._buffer += delta
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            yield from self._line(line)

    def finish(self, *, truncated: bool = False) -> Iterable[Unit]:
        """The end of the reply. ``truncated`` (``max_tokens``, a broken stream): an unfinished last unit is dropped as
        ``cap``. A reply that was one sentinel line sets ``sentinel``."""
        rest, self._buffer, self._finished = self._buffer, "", True
        if truncated and rest.strip():
            if self._held is not None:
                yield from self._judge(self._held)
                self._held = None
            self._started = True
            self.drop(Drop.CAP)
        else:
            yield from self._line(rest)
        if self._held is not None:
            self.sentinel, self._held = Sentinel(self._held), None

    def serve(self, unit: Unit) -> None:
        self.served.append(unit)

    def withdraw(self) -> None:
        """A passed unit cites a document removed during the turn (§6.5 "Streaming"): dropped as ``unresolvable``."""
        self.drop(Drop.UNRESOLVABLE)

    def retract(self, present: Collection[UUID]) -> None:
        """Every served unit that cites a document outside ``present`` (it was removed after the unit passed) becomes
        a dropped one, so each citation left names a document the response holds. What is left is the served text, so
        the guard reads it again: units that now meet may hold a copied run between them."""
        passed, self.served = self.served, []
        for unit in passed:
            if not set(unit.citations) <= set(present):
                self.withdraw()
            elif self._copies(unit.text):
                self.drop(Drop.VERBATIM)
            else:
                self.served.append(unit)

    def drop(self, reason: Drop) -> None:
        self.drops[reason] = self.drops.get(reason, 0) + 1
        METRICS.add(_drops(reason))

    def _line(self, raw: str) -> Iterable[Unit]:
        line = _unescape(raw.strip()).strip()
        if not line:
            return
        if not self._started and line in _ASK_SENTINELS:
            self._started, self._held = True, line
            return
        self._started = True
        if self._held is not None:  # more content follows, so the first line was no sentinel reply
            held, self._held = self._held, None
            yield from self._judge(held)
        yield from self._judge(line)

    def _judge(self, line: str) -> Iterable[Unit]:
        result = self._check(line)
        if isinstance(result, Drop):
            self.drop(result)
        else:
            yield result

    def _check(self, line: str) -> Unit | Drop:  # noqa: PLR0911 -- one return per check, in §6.5's order
        markers = _MARKER.findall(line)
        if not markers:
            return Drop.UNCITED
        found = [(number, self.pack.get(number)) for number in markers]
        METRICS.add(REMOVED_MARKERS, sum(member is None for _, member in found))
        cited: dict[UUID, PackMember] = {m.document_id: m for _, m in found if m is not None}
        if not cited:
            return Drop.UNRESOLVABLE
        text, combined = _COMBINED.subn("", _MARKER.sub("", line))
        METRICS.add(REMOVED_MARKERS, combined)
        text, links = strip_links(text.strip())
        METRICS.add(URL_STRIPS, links)
        if not _has_words(text) or text.strip(" .") in _ASK_SENTINELS:
            return Drop.UNCITED
        if self._copies(text):
            return Drop.VERBATIM
        if is_normative(words(text), self._cues):
            return Drop.NORMATIVE
        if not _numbers(text) <= set().union(*(self._supported(m) for m in cited.values())):
            return Drop.NUMBER
        if len(self.served) >= ASK_UNITS or self._words_served() + len(text.split()) > ASK_WORDS:
            return Drop.CAP
        return Unit(text, tuple(cited))

    def _copies(self, text: str) -> bool:
        """§2.2's served-text rule: the last k - 1 words served, then the unit."""
        before = words(" ".join(u.text for u in self.served))[-(self.k - 1) :] if self.k > 1 else []
        return not self._forbidden.isdisjoint(grams([*before, *words(text)], self.k))

    def _supported(self, member: PackMember) -> set[str]:
        if member.document_id not in self._numbers:
            self._numbers[member.document_id] = _document_numbers(member.stored)
        return self._numbers[member.document_id]

    def _words_served(self) -> int:
        return sum(len(u.text.split()) for u in self.served)


# ---- summary ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SummaryVerdict:
    """A summary reply judged whole: ``text`` to store, or the ``sentinel``, or the check that failed it."""

    text: str | None = None
    sentinel: Sentinel | None = None
    failed: Drop | None = None


_SENTENCE = re.compile(r"[.!?…][\"'\u201d\u2019)\]]*(?=\s|$)")


def _cut_to_cap(text: str) -> str | None:
    """``text`` in at most 90 words, cut at a sentence end; None when its first sentence is longer."""
    if len(text.split()) <= SUMMARY_WORDS:
        return text
    best = None
    for end in _SENTENCE.finditer(text):
        if len(text[: end.end()].split()) > SUMMARY_WORDS:
            break
        best = text[: end.end()]
    return best


def gate_summary(reply: str, document: DocumentBlock, k: int, *, truncated: bool = False) -> SummaryVerdict:
    """§6.5's summary column over a whole reply about one ``document``, as stored: the verbatim guard runs on the text
    that would be stored, its lines joined with one space. ``truncated`` drops the unfinished last line."""
    body = reply.rsplit("\n", 1)[0] if truncated and "\n" in reply else "" if truncated else reply
    lines = [line for raw in body.split("\n") if (line := _unescape(raw.strip()).strip())]
    if lines == [Sentinel.NO_SUMMARY.value]:
        return SummaryVerdict(sentinel=Sentinel.NO_SUMMARY)
    verdict = _judge_summary(lines, document, k)
    if verdict.failed is not None:
        METRICS.add(_drops(verdict.failed))
    return verdict


def _judge_summary(  # noqa: PLR0911 -- one return per check, in §6.5's order
    lines: Sequence[str], document: DocumentBlock, k: int
) -> SummaryVerdict:
    if Sentinel.NO_SUMMARY.value in lines:  # a sentinel with more content is no sentinel reply (§6.5 "Sentinel")
        return SummaryVerdict(failed=Drop.UNCITED)
    stripped = [strip_links(line) for line in lines]
    METRICS.add(URL_STRIPS, sum(links for _, links in stripped))
    kept = [text for text, _ in stripped if _has_words(text)]
    if not kept:
        return SummaryVerdict(failed=Drop.UNCITED)
    text = _cut_to_cap(" ".join(kept))
    if text is None:
        return SummaryVerdict(failed=Drop.CAP)
    if not forbidden_grams([_guarded(document)], k).isdisjoint(grams(words(text), k)):
        return SummaryVerdict(failed=Drop.VERBATIM)
    if is_normative(words(text), load_cues()):
        return SummaryVerdict(failed=Drop.NORMATIVE)
    if not _numbers(text) <= _document_numbers(document):
        return SummaryVerdict(failed=Drop.NUMBER)
    return SummaryVerdict(text=text)
