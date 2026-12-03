"""S3, the pre-filter (spec Part 04 §4.5; REQ-A1-02, REQ-C3-04), and the adapter's S2 → S3 → S4 glue.

The pre-filter runs on the record's target host, before any HTML is parsed: M0.4's host match (exact host, then
without ``www.``, then the registrable domain under the bundled suffix list) gives the outlet row, and the row gives one
of four outcomes. Only ``allowlisted`` captures reach the extractor. Each outcome is counted per file; nothing else is
kept about a host, so no ledger of unlisted domains exists (Q-51).

``captures`` runs a segment's records through the pre-filter and hands each allowlisted one to the extractor (S4, the
``extract`` service of M0.6; a recording fake in tests). It never reads a payload itself.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from urllib.parse import urlsplit

from es.domain.observation import Observation
from es.registry.hosts import HostMatcher, PrefilterOutcome, RegistryRowLike, prefilter_outcome
from es.sources.ccnews.reader import CaptureRecord

__all__ = ["Extractor", "Prefilter", "captures", "record_host"]

type Extractor[R] = Callable[[CaptureRecord, R], Observation | None]


def record_host(record: CaptureRecord) -> str:
    """The target URI's host, lower case; empty when the URI has none."""
    try:
        return (urlsplit(record.target_uri).hostname or "").rstrip(".")
    except ValueError:
        return ""


class Prefilter[R: RegistryRowLike]:
    """The pre-filter of one file: classifies each capture by host and counts the outcomes."""

    def __init__(self, matcher: HostMatcher[R]) -> None:
        self._matcher = matcher
        self.counts: Counter[PrefilterOutcome] = Counter({outcome: 0 for outcome in PrefilterOutcome})

    def classify(self, record: CaptureRecord) -> tuple[PrefilterOutcome, R | None]:
        host = record_host(record)
        row = self._matcher.match(host) if host else None
        outcome = prefilter_outcome(row)
        self.counts[outcome] += 1
        return outcome, row

    def counters(self) -> dict[str, int]:
        """The per-file counts, by outcome name (stored with the file's counters by M0.8's batch)."""
        return {outcome.value: self.counts[outcome] for outcome in PrefilterOutcome}


def captures[R: RegistryRowLike](
    records: Iterable[CaptureRecord], prefilter: Prefilter[R], extract: Extractor[R]
) -> Iterator[tuple[CaptureRecord, R, Observation]]:
    """S3 then S4: each allowlisted record is extracted; the others are counted and dropped unread."""
    for record in records:
        outcome, row = prefilter.classify(record)
        if outcome is not PrefilterOutcome.ALLOWLISTED or row is None:
            continue
        observation = extract(record, row)
        if observation is not None:
            yield record, row, observation
