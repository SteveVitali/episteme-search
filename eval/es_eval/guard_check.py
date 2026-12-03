"""Evaluation's independent second implementation of the verbatim guard (spec Part 02 §2.2; Part 10 §10.11; REQ-D3-20).

Written from the spec's text, not from ``es/guard/``, and importing nothing from it (a test checks the imports): the
set form of §2.2 is normative so that two separately written implementations give one verdict (O1). Where the product
applies §10.11's steps as whole-string passes, this one walks the text once, character by character, after NFKC and
HTML unescaping, and keys windows as joined strings rather than tuples.
"""

from __future__ import annotations

import html
import unicodedata
from collections.abc import Iterable, Mapping, Sequence

__all__ = ["check_ask_unit", "check_summary", "check_text", "normalized_words"]

_SINGLE_QUOTES = frozenset("\u2018\u2019")
_DOUBLE_QUOTES = frozenset("\u201c\u201d")
_SEPARATOR = "\x1f"  # never a word character after normalization (category Cc, not P, but whitespace-free)


def normalized_words(text: str) -> list[str]:
    """§10.11, read as one pass: NFKC and HTML unescaping first, then for each character the quote mapping, case
    folding, apostrophe removal and punctuation to space; whitespace runs separate words."""
    prepared = html.unescape(unicodedata.normalize("NFKC", text))
    result: list[str] = []
    current: list[str] = []
    for original in prepared:
        character = "'" if original in _SINGLE_QUOTES else '"' if original in _DOUBLE_QUOTES else original
        for folded in character.casefold():
            if folded == "'":
                continue  # an apostrophe joins its neighbours (a curly or a straight one: "Trump's" gives "trumps")
            if unicodedata.category(folded)[0] == "P" or folded.isspace():
                if current:
                    result.append("".join(current))
                    current = []
            else:
                current.append(folded)
    if current:
        result.append("".join(current))
    return result


def _windows(sequence: Sequence[str], k: int) -> set[str]:
    return {_SEPARATOR.join(sequence[start : start + k]) for start in range(len(sequence) - k + 1)}


def _hit(text_words: Sequence[str], pack: Iterable[Mapping[str, str | None]], k: int) -> bool:
    if k <= 0:
        raise ValueError("k is a positive word count")
    mine = _windows(text_words, k)
    for document in pack:
        title_windows = _windows(normalized_words(document.get("title") or ""), k)
        for field in ("body", "publisher_description"):
            source = document.get(field)
            if not source:
                continue
            shared = mine & _windows(normalized_words(source), k)
            if any(window not in title_windows for window in shared):
                return True
    return False


def check_text(text: str, pack: Iterable[Mapping[str, str | None]], k: int) -> bool:
    """True when ``text`` violates the guard against the pack (documents as mappings with ``title``, ``body`` and
    ``publisher_description``)."""
    return _hit(normalized_words(text), pack, k)


def check_ask_unit(unit: str, served: Sequence[str], pack: Iterable[Mapping[str, str | None]], k: int) -> bool:
    """§2.2 for an Ask unit: the last k - 1 words already served in the turn, followed by the unit."""
    carried: list[str] = []
    if k > 1:
        for earlier in served:
            carried.extend(normalized_words(earlier))
        carried = carried[len(carried) - (k - 1) :] if len(carried) > k - 1 else carried
    return _hit(carried + normalized_words(unit), pack, k)


def check_summary(lines: Sequence[str], document: Mapping[str, str | None], k: int) -> bool:
    """§2.2 for a summary: its lines joined with one space, against its document."""
    return check_text(" ".join(lines), [document], k)
