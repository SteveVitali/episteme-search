"""P2, admission (spec Part 04 §4.5 "Admission"; REQ-C3-05, REQ-A1-02).

The checks run in this order, and a document is counted under the first that fails:

1. **outlet**: the pre-filter outcome re-checked against the current registry version (``denylisted``,
   ``crawl_blocked``);
2. **language**: ``py3langid`` returns ``en`` on the first 2,000 characters of the body; on the title plus the body
   when the body has fewer than 200 characters; on the title plus the description when ``body_text`` is null
   (``not_english``);
3. **length**: at least 100 words of extracted body, for every content class; not applied when ``body_text`` is null
   (``too_short``);
4. **window**: ``published_at + search_window() > now() + interval '1 hour'`` (``stale``);
5. **suppression**: no active ``remove`` suppression covers the ``url_key_hash``, the host or the id (``suppressed``);
6. **index axis**: no ``Content-Signal`` ``search=no`` or ``index=no`` on the outlet row or the page (``index_no``).

The window is read with ``window_bounds`` inside the transaction that commits the batch, so it is ``search_window()``
at the value current when the batch commits and ``now()`` is that transaction's clock (Part 03 §3.4, §3.5); a later
shortening hides documents at query time and needs no work here. Identity, dates and rights come from their owners:
the candidate's ``published_at`` is M0.6's, the suppressions are already matched to the document (M1.7's read
predicate; the re-check under the rights lock is M0.8's batch), and the outlet is the current registry row.
"""

from __future__ import annotations

import enum
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg
import py3langid

from es.domain.observation import Observation
from es.domain.rights import RightsSignal, SuppressionEffect
from es.ingest.rights import ActiveSuppression, OutletRights, index_optout
from es.registry.hosts import PrefilterOutcome, prefilter_outcome

__all__ = [
    "LANGUAGE_PREFIX_CHARS",
    "MIN_WORDS",
    "SHORT_BODY_CHARS",
    "AdmissionCounters",
    "Candidate",
    "Reason",
    "WindowBounds",
    "first_failure",
    "is_english",
    "language_text",
    "window_bounds",
]

LANGUAGE_PREFIX_CHARS = 2000
SHORT_BODY_CHARS = 200
MIN_WORDS = 100
WINDOW_MARGIN = timedelta(hours=1)


class Reason(enum.StrEnum):
    """The counters of §4.5's table, in check order."""

    DENYLISTED = "denylisted"
    CRAWL_BLOCKED = "crawl_blocked"
    NOT_ENGLISH = "not_english"
    TOO_SHORT = "too_short"
    STALE = "stale"
    SUPPRESSED = "suppressed"
    INDEX_NO = "index_no"


@dataclass(frozen=True, slots=True)
class WindowBounds:
    """``now()`` and ``search_window()`` as one transaction reads them."""

    now: datetime
    window: timedelta


async def window_bounds(conn: psycopg.AsyncConnection[Any]) -> WindowBounds:
    """Read the window in the caller's (committing) transaction: ``search_window()`` is the only reader of
    ``window_days`` (§4.5)."""
    row = await (await conn.execute("SELECT now(), search_window()")).fetchone()
    if row is None or row[1] is None:
        raise RuntimeError("search_window() is null: policy_config has no window_days")
    return WindowBounds(row[0], row[1])


@dataclass(frozen=True, slots=True)
class Candidate:
    """One capture at P2: its observation, the outlet's current registry row, its window date (M0.6) and the active
    suppressions that cover its ``url_key_hash``, host or id."""

    observation: Observation
    outlet: OutletRights
    published_at: datetime
    suppressions: Sequence[ActiveSuppression] = ()


def language_text(title: str, description: str | None, body_text: str | None) -> str:
    """The text the language rule reads (§4.5 check 2)."""
    if body_text is None:
        return f"{title}\n{description or ''}".strip()
    if len(body_text) < SHORT_BODY_CHARS:
        return f"{title}\n{body_text}".strip()
    return body_text[:LANGUAGE_PREFIX_CHARS]


def is_english(text: str) -> bool:
    if not text.strip():
        return False
    language, _score = py3langid.classify(text)
    return bool(language == "en")


def _word_count(text: str) -> int:
    return len(text.split())


def _outlet_reason(outlet: OutletRights) -> Reason | None:
    outcome = prefilter_outcome(outlet)
    if outcome is PrefilterOutcome.DENYLISTED:
        return Reason.DENYLISTED
    if outcome is PrefilterOutcome.CRAWL_BLOCKED:
        return Reason.CRAWL_BLOCKED
    return None


def _failures(candidate: Candidate, bounds: WindowBounds) -> Iterator[Reason]:
    """The failing checks in §4.5's order, each evaluated only when every earlier one passed."""
    observation = candidate.observation
    if (reason := _outlet_reason(candidate.outlet)) is not None:
        yield reason
    if not is_english(language_text(observation.title, observation.description, observation.body_text)):
        yield Reason.NOT_ENGLISH
    if observation.body_text is not None and _word_count(observation.body_text) < MIN_WORDS:
        yield Reason.TOO_SHORT
    if not candidate.published_at + bounds.window > bounds.now + WINDOW_MARGIN:
        yield Reason.STALE
    if any(s.effect is SuppressionEffect.REMOVE for s in candidate.suppressions):
        yield Reason.SUPPRESSED
    page: tuple[RightsSignal, ...] = observation.page_signals
    if index_optout(candidate.outlet, page) is not None:
        yield Reason.INDEX_NO


def first_failure(candidate: Candidate, bounds: WindowBounds) -> Reason | None:
    """The first failing check of §4.5's order, or None when the candidate is admitted."""
    return next(_failures(candidate, bounds), None)


class AdmissionCounters:
    """Admitted and rejected counts of one batch, each rejection under its first failing reason."""

    def __init__(self) -> None:
        self.admitted = 0
        self.rejected: Counter[Reason] = Counter({reason: 0 for reason in Reason})

    def admit(self, candidate: Candidate, bounds: WindowBounds) -> bool:
        reason = first_failure(candidate, bounds)
        if reason is None:
            self.admitted += 1
            return True
        self.rejected[reason] += 1
        return False

    def counters(self) -> dict[str, int]:
        return {"admitted": self.admitted, **{reason.value: self.rejected[reason] for reason in Reason}}
