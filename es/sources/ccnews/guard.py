"""The content-quality guard (spec Part 04 §4.6 "Content-quality guard"; REQ-C3-08).

A port of Episteme-r2's ``extraction/ContentQualityGuard.scala`` at the commit HUMAN-H21 pins: its three checks, their
measures and thresholds, and the verdict rule.

| Check | Passes when |
|---|---|
| lede agreement | at least 0.3 of the description's character 4-grams occur in the body's first 1,000 characters |
| link density | at most 0.3 of body characters lie in paragraphs that are one link's whole text |
| boilerplate | at most 0.2 of body characters are copied from comment, related, newsletter, promo, sidebar or share
  containers (outermost container only, a container text of at least 80 characters) |

A check without input (no description) neither passes nor fails. The guard passes when at least one check passes and
none fails; a failure makes the document ``teaser_only`` with reason ``extraction`` (P3 and P5 apply it from the stored
``extraction_guard`` signal, M0.4's resolver).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from es.sources.ccnews.page import ParsedPage, text_of

__all__ = [
    "CONTAINERS",
    "MAX_BOILERPLATE",
    "MAX_LINK_DENSITY",
    "MIN_LEDE_AGREEMENT",
    "QualityCheck",
    "QualityVerdict",
    "check",
]

MIN_LEDE_AGREEMENT = 0.3
MAX_LINK_DENSITY = 0.3
MAX_BOILERPLATE = 0.2
LEDE_CHARS = 1000
MIN_CONTAINER_CHARS = 80

# A class or id token that is one of the prefixes, whole or followed by "-"/"_" ("related-stories", never
# "commentary", "shareable" or "has-sidebar"): the ported classTokens rule with Java's ASCII \w.
CONTAINERS = re.compile(
    r"(?i)(^|\s)(comments?|related|recommend(ed|ations)?|more-stories|newsletter|promo|outbrain|taboola|sidebar|share)"
    r"([-_][A-Za-z0-9_-]*)?(\s|$)"
)
_SPACES = re.compile(r"\s+")
_NON_WORD = re.compile(r"[\W_]+")


@dataclass(frozen=True, slots=True)
class QualityCheck:
    """One check: its measure, and whether it passed (None when it had no input)."""

    name: str
    value: float
    passed: bool | None


@dataclass(frozen=True, slots=True)
class QualityVerdict:
    checks: tuple[QualityCheck, ...]

    @property
    def failed(self) -> bool:
        return any(c.passed is False for c in self.checks)

    @property
    def passes(self) -> bool:
        return any(c.passed is True for c in self.checks) and not self.failed


def _norm(text: str) -> str:
    return _SPACES.sub(" ", text.lower()).strip()


def _grams(text: str) -> set[str]:
    t = _NON_WORD.sub(" ", text.lower()).strip()
    return {t[i : i + 4] for i in range(len(t) - 3)}


def _containment(of: set[str], within: set[str]) -> float:
    return len(of & within) / len(of) if of else 0.0


def check(body: str, page: ParsedPage, description: str | None) -> QualityVerdict:
    """The guard's verdict on one extracted body and the page it came from."""
    chars = float(max(len(body), 1))
    paragraphs = [p for p in (_norm(x) for x in re.split(r"\n+", body)) if p]
    linked = sum(len(p) for p in paragraphs if p in page.anchor_texts) / chars
    flat = _norm(body)
    boxes = page.elements_with_token(CONTAINERS)
    box_set = set(boxes)
    outermost = [b for b in boxes if not any(a in box_set for a in b.iterancestors())]
    copied = {t for t in (_norm(text_of(b)) for b in outermost) if len(t) >= MIN_CONTAINER_CHARS and t in flat}
    boilerplate = sum(len(t) for t in copied) / chars
    lede = _containment(_grams(description), _grams(body[:LEDE_CHARS])) if description else None
    return QualityVerdict(
        (
            QualityCheck("lede_agreement", lede or 0.0, None if lede is None else lede >= MIN_LEDE_AGREEMENT),
            QualityCheck("link_density", linked, linked <= MAX_LINK_DENSITY),
            QualityCheck("boilerplate_containers", min(boilerplate, 1.0), boilerplate <= MAX_BOILERPLATE),
        )
    )
