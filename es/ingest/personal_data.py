"""A scanner for personal data in stored metadata (spec Part 02 §2.7; REQ-B2-16).

No code extracts an email address, telephone number or postal address from article text into any field, and no profile
of a person is built. This scanner is the check: it reads the metadata values a pipeline stage is about to store (or a
stored-metadata fixture, M0.8) and reports each field that holds one of the three patterns. A finding names the field
and the kind, never the matched text, so a report or a log line carries no personal data itself (I-1).

The patterns are deliberately broad (a false positive costs a look; a miss stores personal data): an email address;
a North American telephone number in its common written forms, with or without +1; a US street address (a house
number, one to four capitalized words, a street suffix), a PO box, or a "City, ST 12345" line.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

__all__ = ["Finding", "PersonalDataKind", "scan_metadata", "scan_text"]


class PersonalDataKind(enum.StrEnum):
    EMAIL = "email"
    TELEPHONE = "telephone"
    POSTAL_ADDRESS = "postal_address"


_STREET_SUFFIXES = (
    "Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|Place|Pl|Terrace|Ter|Parkway|Pkwy|"
    "Highway|Hwy|Circle|Cir|Square|Sq"
)
_PATTERNS: tuple[tuple[PersonalDataKind, re.Pattern[str]], ...] = (
    (PersonalDataKind.EMAIL, re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    (
        PersonalDataKind.TELEPHONE,
        re.compile(r"(?<![\w.])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?!\d)"),
    ),
    (
        PersonalDataKind.POSTAL_ADDRESS,
        re.compile(
            rf"\b\d{{1,6}}\s+(?:[A-Z][A-Za-z]*\.?\s+){{1,4}}(?:{_STREET_SUFFIXES})\b"
            r"|\bP\.?\s?O\.?\s+Box\s+\d+"
            r"|\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)*,\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?\b"
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Finding:
    """One field that holds one kind of personal data (the value itself is never kept)."""

    field: str
    kind: PersonalDataKind


def scan_text(text: str) -> set[PersonalDataKind]:
    """The kinds of personal data ``text`` contains."""
    return {kind for kind, pattern in _PATTERNS if pattern.search(text)}


def scan_metadata(fields: Mapping[str, str | Iterable[str] | None]) -> list[Finding]:
    """Scan named metadata values (a string, a list of strings such as ``authors``, or None); one finding per field and
    kind, sorted."""
    found: set[Finding] = set()
    for name, value in fields.items():
        values = [value] if isinstance(value, str) else list(value or [])
        for v in values:
            found |= {Finding(name, kind) for kind in scan_text(v)}
    return sorted(found, key=lambda f: (f.field, f.kind.value))
