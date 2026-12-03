"""The observations a document source yields (spec Part 03 §3.12), transcribed field for field.

M0.8 owns the port protocol around them (``DocumentSource``, ``WorkUnit``, ``Discovered``); these are the values that
cross it. No field is added here (ADR-005).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from es.domain.rights import RightsBlock, RightsSignal

__all__ = ["Fingerprints", "Observation", "Origin", "Tombstone"]


@dataclass(frozen=True, slots=True)
class Origin:
    """Where an observation came from: ``adapter_id`` (1 = CC-NEWS, 2 = Episteme); ``origin_ref``, the WARC path and
    record offset for CC-NEWS or the Episteme id and version; ``source_seq``, the record's position in its unit."""

    adapter_id: int
    origin_ref: tuple[str, int]
    source_seq: int


@dataclass(frozen=True, slots=True)
class Fingerprints:
    """A supplied fingerprint pair (recorded, not trusted: 08_C3 D14)."""

    body_sha256: bytes
    simhash64: int


@dataclass(frozen=True, slots=True)
class Observation:
    """One capture of one page. ``body_text`` None: not supplied (wire, paywall, or withheld)."""

    origin: Origin
    fetched_url: str
    canonical_url: str | None
    host: str
    title: str
    authors: tuple[str, ...]
    section: str | None
    language: str
    published_at: datetime | None
    published_at_basis: str
    published_at_evidence: str
    modified_at: datetime | None
    crawled_at: datetime
    description: str | None
    snippet_directive: int | None
    body_text: str | None
    access: str
    wire_markers: tuple[str, ...]
    page_signals: tuple[RightsSignal, ...]
    supplied_rights: RightsBlock | None
    supplied_document_id: UUID | None
    supplied_fingerprints: Fingerprints | None


@dataclass(frozen=True, slots=True)
class Tombstone:
    """A source's statement that a document is gone; it becomes a suppression (M0.8, M1.7b)."""

    origin: Origin
    document_id: UUID | None
    url_key: str | None
    reason: str
