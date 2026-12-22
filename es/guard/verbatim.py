"""The shared guard normalizer and the set form of ``violates()`` (spec Part 10 §10.11; Part 02 §2.2; REQ-D3-20).

One function serves the product guard (M3.5's Ask units, M3.7's summaries), evaluation and the tests. The transform is
§10.11's, step for step::

    NFKC → unescape HTML entities → map U+2018, U+2019, U+201C, U+201D to ASCII → case-fold
    → remove apostrophes → every other punctuation character (Unicode category P) becomes a space
    → collapse whitespace → split into words

A generated text violates the guard when it shares a run of ``k`` consecutive normalized words with the body or the
declared description of any document in the call's pack, cited or not, unless that run lies wholly inside the same
document's title (§2.2). A body and a description are tested separately, so no window spans the two; sentence ends do
not split the word sequence. Names, official titles and lists get no exemption (G10).

What is tested is the served text (§2.2): an Ask unit is tested as the last ``k - 1`` words already served in that
turn followed by the unit, so a copied run split over two units is caught on the second (G12); a summary is tested as
its lines joined with one space.

Evaluation holds an independent second implementation (``es_eval.guard_check``) that shares no code with this module;
both give one verdict on G1 to G12 (``tests/unit/test_guard.py``). ``NORMALIZER_VERSION`` changes with any change to
the transform. ``guard_version_string`` names it with k and with ``GATE_RULES_VERSION``, the version of the output
gate's other rules (Part 06 §6.5: cue list, URL rule, number rule, summary cap). That string is the ``guard``
component's ``pipeline_versions`` row (§2.2 "Versioning"), registered when the ``api`` starts and when k is changed.
"""

from __future__ import annotations

import html
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

__all__ = [
    "GATE_RULES_VERSION",
    "GUARD_COMPONENT",
    "NORMALIZER_VERSION",
    "STEPS",
    "K",
    "PackDocument",
    "forbidden_grams",
    "grams",
    "guard_version_string",
    "normalize",
    "summary_text",
    "violates",
    "violates_ask_unit",
    "violates_summary",
    "words",
]

GUARD_COMPONENT = "guard"  # the component of its `pipeline_versions` rows
# Part 02 §2.2: k = 10 (Q-53). The product reads `verbatim_guard_k` from policy_config; this is its seed.
K = 10
# Bumped by any change to STEPS or to the word split; a new value is a new `guard` pipeline version (§2.2).
NORMALIZER_VERSION = "1"
# Bumped by any change to the output gate's cue list, URL rule, number rule or summary cap (``es.llm.gate``,
# ``es.llm.cues``): a cached summary that passed other rules is then no longer current (Part 06 §6.5, §6.8).
# "2" (Q-106, spec v1.5): the number rule also reads a cited document's outlet name.
GATE_RULES_VERSION = "2"

_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


class _PunctuationToSpace(dict[int, int | str]):
    """A ``str.translate`` table: every Unicode category P character becomes a space; the rest map to themselves."""

    def __missing__(self, codepoint: int) -> int | str:
        value: int | str = " " if unicodedata.category(chr(codepoint)).startswith("P") else codepoint
        self[codepoint] = value
        return value


_PUNCTUATION = _PunctuationToSpace()


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _map_quotes(text: str) -> str:
    return text.translate(_QUOTES)


def _remove_apostrophes(text: str) -> str:
    return text.replace("'", "")


def _punctuation_to_space(text: str) -> str:
    return text.translate(_PUNCTUATION)


# §10.11's transform, in order, up to the word split. Named so a test can drop or reorder one and see a fixture fail.
STEPS: tuple[tuple[str, Callable[[str], str]], ...] = (
    ("nfkc", _nfkc),
    ("unescape-html", html.unescape),
    ("map-quotes", _map_quotes),
    ("casefold", str.casefold),
    ("remove-apostrophes", _remove_apostrophes),
    ("punctuation-to-space", _punctuation_to_space),
)


def _split(text: str) -> list[str]:
    """Collapse whitespace and split into words (``str.split`` with no argument does both)."""
    return text.split()


def words(text: str) -> list[str]:
    """The normalized word sequence of ``text`` (§10.11)."""
    for _, step in STEPS:
        text = step(text)
    return _split(text)


def normalize(text: str) -> str:
    """The normalized text: its words joined by one space."""
    return " ".join(words(text))


def grams(word_sequence: Sequence[str], k: int = K) -> frozenset[tuple[str, ...]]:
    """The set of ``k``-word windows of a word sequence (§2.2 ``grams``)."""
    if k < 1:
        raise ValueError(f"k must be at least 1, not {k}")
    return frozenset(tuple(word_sequence[i : i + k]) for i in range(len(word_sequence) - k + 1))


@dataclass(frozen=True)
class PackDocument:
    """What the guard reads of one pack document: its title, its body and its declared description (§2.2)."""

    title: str
    body: str | None = None
    publisher_description: str | None = None


def forbidden_grams(pack: Iterable[PackDocument], k: int = K) -> frozenset[tuple[str, ...]]:
    """Every k-word window that a text over ``pack`` may not hold: each body's and description's, less the windows of
    that document's own title. A text violates the guard exactly when it holds one of them, so a turn computes the set
    once and tests each unit against it."""
    found: set[tuple[str, ...]] = set()
    for document in pack:
        sources = [grams(words(s), k) for s in (document.body, document.publisher_description) if s]
        found |= frozenset().union(*sources) - grams(words(document.title), k)
    return frozenset(found)


def _violates_words(
    text_words: Sequence[str], pack: Iterable[PackDocument], k: int, to_words: Callable[[str], list[str]] = words
) -> bool:
    text_grams = grams(text_words, k)
    if not text_grams:
        return False
    for document in pack:
        title_grams = grams(to_words(document.title), k)
        for source in (document.body, document.publisher_description):
            if source and (text_grams & grams(to_words(source), k)) - title_grams:
                return True
    return False


def violates(text: str, pack: Iterable[PackDocument], k: int = K) -> bool:
    """§2.2: ``text`` shares a k-word window with a pack document's body or description, outside that document's
    title."""
    return _violates_words(words(text), pack, k)


def violates_ask_unit(unit: str, served: Sequence[str], pack: Iterable[PackDocument], k: int = K) -> bool:
    """§2.2's served-text rule for an Ask unit: the last ``k - 1`` words already served in the turn (``served``, the
    units that passed, in order), followed by ``unit``. Every window tested holds at least one word of ``unit``."""
    prior = words(" ".join(served))[-(k - 1) :] if k > 1 and served else []
    return _violates_words([*prior, *words(unit)], pack, k)


def summary_text(lines: Sequence[str]) -> str:
    """§2.2: a summary is tested as its lines joined with one space."""
    return " ".join(lines)


def violates_summary(lines: Sequence[str], document: PackDocument, k: int = K) -> bool:
    """A summary's served text against its one document (§2.2; Part 06 §6.8)."""
    return violates(summary_text(lines), (document,), k)


def guard_version_string(k: int = K) -> str:
    """The ``guard`` component's version string: k, the normalizer version and the gate rules version (§2.2
    "Versioning"; Part 06 §6.5 "Versioning", O1)."""
    if k < 1:
        raise ValueError(f"k must be at least 1, not {k}")
    return f"k{k}-norm{NORMALIZER_VERSION}-gate{GATE_RULES_VERSION}"
