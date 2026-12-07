"""Wire and access detection (spec Part 02 §2.6, Part 04 §4.10; REQ-A2-03, REQ-B2-15).

Pure functions over pre-parsed inputs. M0.6's head and DOM parse supplies them (the declared JSON-LD names, the
bylines, the start of the extracted body, the page footer's text, the ``class`` and ``id`` attribute values and the
visible text) and re-implements no rule (the detector-input boundary, ADR-005). Nothing here parses HTML or imports
``warcio`` or ``lxml``.

Ported rules, values unchanged (the source HUMAN-H21 pins): the 14 wire agencies and the names that identify them, the
byline split, the dateline pattern, the access markers (first match wins) and the decision order (declared JSON-LD
access first, then DOM markers). The content-quality guard's class-token rule gives the marker token rule. The AP
copyright footer, which the spec adds to the port (§4.10, REQ-A2-03), is the one rule not in the ported rules (ADR-005).
"""

from __future__ import annotations

import enum
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from es.domain.rights import Channel, RightsSignal, TeaserReason
from es.ingest.signals import Kind

__all__ = [
    "WIRE_AGENCIES",
    "AccessBasis",
    "AccessDecision",
    "AccessInputs",
    "WireBasis",
    "WireDecision",
    "WireInputs",
    "access_signal",
    "detect_access",
    "detect_wire",
    "wire_signal",
]

# ---- wire -----------------------------------------------------------------------------------------------------------

# Wire services by the names a byline, credit or dateline carries (ported table; values unchanged).
WIRE_AGENCIES: dict[str, tuple[str, ...]] = {
    "AP": ("associated press", "ap"),
    "Reuters": ("reuters", "thomson reuters"),
    "AFP": ("agence france-presse", "agence france presse", "afp"),
    "UPI": ("united press international", "upi"),
    "dpa": ("deutsche presse-agentur", "dpa"),
    "PTI": ("press trust of india", "pti"),
    "IANS": ("indo-asian news service", "ians"),
    "ANI": ("asian news international", "ani"),
    "Xinhua": ("xinhua", "xinhua news agency"),
    "Kyodo": ("kyodo", "kyodo news"),
    "EFE": ("efe", "agencia efe"),
    "ANSA": ("ansa",),
    "CP": ("the canadian press", "canadian press"),
    "PA": ("pa media", "press association"),
}
_WIRE_BY_NAME: dict[str, str] = {name: agency for agency, names in WIRE_AGENCIES.items() for name in names}

# "PLACE (AGENCY) —": an upper-case letter, 1 to 60 letters, digits, spaces or . , ' -, the agency in parentheses,
# then a dash. The port keeps Java's ASCII \w for the agency and ASCII \s before the dash.
_DATELINE = re.compile(r"(?:[^\W_]|[ .,'-]){1,60}\(([A-Za-z0-9_]+)\)[ \t\n\x0b\f\r]*[—–-]")  # noqa: RUF001

# AP's copyright footer ("Copyright 2026 The Associated Press. All rights reserved."): §4.10's addition to the port.
_AP_FOOTER = re.compile(r"(?:copyright|©|\(c\))\s*(?:\d{4}\s+)?(?:the\s+)?associated\s+press\b", re.IGNORECASE)


class WireBasis(enum.StrEnum):
    """What showed the wire copy, in the detector's order."""

    JSONLD = "jsonld"
    BYLINE = "byline"
    DATELINE = "dateline"
    FOOTER = "footer"


@dataclass(frozen=True, slots=True)
class WireInputs:
    """``providers``: the names in JSON-LD ``sourceOrganization``, ``provider`` and ``copyrightHolder``; ``bylines``:
    the byline and credit strings; ``lead``: the start of the extracted body (the dateline); ``footer``: the text of
    the page footer."""

    providers: tuple[str, ...] = ()
    bylines: tuple[str, ...] = ()
    lead: str | None = None
    footer: str | None = None


@dataclass(frozen=True, slots=True)
class WireDecision:
    agency: str
    basis: WireBasis


def _strip_prefix(text: str, prefix: str) -> str:
    return text[len(prefix) :] if text.startswith(prefix) else text


def wire_of(name: str) -> str | None:
    """A byline or credit naming a wire service: the whole name, or one of its ``,;/``-separated parts ("By The
    Associated Press", "Jane Roe, Reuters")."""
    for part in re.split(r"[,;/]", name.lower()):
        n = _strip_prefix(_strip_prefix(part.strip(), "by "), "the ").strip()
        agency = _WIRE_BY_NAME.get(n) or _WIRE_BY_NAME.get("the " + n)
        if agency:
            return agency
    return None


def _dateline_agency(lead: str) -> str | None:
    text = lead.strip()
    if not text or not (text[0].isupper() and text[0].isalpha()):
        return None
    match = _DATELINE.match(text, 1)
    return wire_of(match.group(1)) if match else None


def detect_wire(inputs: WireInputs) -> WireDecision | None:
    """The first wire agency the page shows: JSON-LD, then a byline, then the dateline, then AP's footer."""
    for provider in inputs.providers:
        if agency := wire_of(provider):
            return WireDecision(agency, WireBasis.JSONLD)
    for byline in inputs.bylines:
        if agency := wire_of(byline):
            return WireDecision(agency, WireBasis.BYLINE)
    if inputs.lead and (agency := _dateline_agency(inputs.lead)):
        return WireDecision(agency, WireBasis.DATELINE)
    if inputs.footer and _AP_FOOTER.search(inputs.footer):
        return WireDecision("AP", WireBasis.FOOTER)
    return None


_WIRE_CHANNEL = {
    WireBasis.JSONLD: Channel.JSONLD,
    WireBasis.BYLINE: Channel.META,
    WireBasis.DATELINE: Channel.DOM,
    WireBasis.FOOTER: Channel.DOM,
}


def wire_signal(decision: WireDecision, at: datetime) -> RightsSignal:
    """The stored evidence of a wire decision (``kind`` wire, value ``<agency>:<basis>``)."""
    return RightsSignal(Kind.WIRE, f"{decision.agency}:{decision.basis}", _WIRE_CHANNEL[decision.basis], at)


# ---- access ---------------------------------------------------------------------------------------------------------


class AccessBasis(enum.StrEnum):
    JSONLD = "jsonld"
    DOM = "dom"
    NO_MARKER = "no_marker"


# (access, class-token prefixes, visible-text phrases), first match wins (ported table; values unchanged).
_MARKERS: tuple[tuple[str, str, str], ...] = (
    ("metered", "metered|tp-modal", r"free articles? (remaining|left)|article limit"),
    ("registration", "regwall|registration-wall", r"register to continue reading"),
    ("hard", "paywall|subscriber-only|premium-content|locked-content", r"subscribe to continue"),
)
# A class or id token matches whole or as a "-"/"_" prefix ("paywall-banner", never "no-paywall"): the classTokens
# rule, with Java's ASCII \w.
_COMPILED_MARKERS = tuple(
    (
        access,
        re.compile(rf"(?i)(^|\s)({tokens})([-_][A-Za-z0-9_-]*)?(\s|$)"),
        re.compile(phrases),
    )
    for access, tokens, phrases in _MARKERS
)
_TEASER_REASON = {
    "hard": TeaserReason.PAYWALL,
    "metered": TeaserReason.METERED,
    "registration": TeaserReason.REGISTRATION,
}


@dataclass(frozen=True, slots=True)
class AccessInputs:
    """``accessible_for_free``: JSON-LD ``isAccessibleForFree`` (None when not declared); ``paywalled_part``: a
    ``hasPart`` declared not free; ``dom_attributes``: every ``class`` and ``id`` attribute value; ``visible_text``:
    the page's visible text."""

    accessible_for_free: bool | None = None
    paywalled_part: bool = False
    dom_attributes: tuple[str, ...] = ()
    visible_text: str = ""


@dataclass(frozen=True, slots=True)
class AccessDecision:
    """``access`` is ``free``, ``metered``, ``registration`` or ``hard``."""

    access: str
    basis: AccessBasis

    @property
    def teaser_reason(self) -> TeaserReason | None:
        return _TEASER_REASON.get(self.access)


def _marked(attributes: Sequence[str], text: str) -> str | None:
    lowered = text.lower()
    for access, token, phrase in _COMPILED_MARKERS:
        if any(token.search(a) for a in attributes) or phrase.search(lowered):
            return access
    return None


def detect_access(inputs: AccessInputs) -> AccessDecision:
    """Declared JSON-LD access first; else the DOM markers; else free with no marker."""
    marked = _marked(inputs.dom_attributes, inputs.visible_text)
    if inputs.accessible_for_free is False or inputs.paywalled_part:
        return AccessDecision(marked or "hard", AccessBasis.JSONLD)
    if inputs.accessible_for_free is True:
        return AccessDecision("free", AccessBasis.JSONLD)
    if marked:
        return AccessDecision(marked, AccessBasis.DOM)
    return AccessDecision("free", AccessBasis.NO_MARKER)


def access_signal(decision: AccessDecision, at: datetime) -> RightsSignal | None:
    """The stored evidence of an access decision that makes a page teaser-only (None for a free page)."""
    if decision.teaser_reason is None:
        return None
    channel = Channel.JSONLD if decision.basis is AccessBasis.JSONLD else Channel.DOM
    return RightsSignal(Kind.ACCESS, f"{decision.access}:{decision.basis}", channel, at)
