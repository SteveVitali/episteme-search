"""S4's values (spec Part 04 §4.6): what the reader hands the ``extract`` service for one record, and what comes back.

Kept apart from the parse (``observe``) so the worker side (``es.extract.client``) loads them without ``lxml`` or
``trafilatura``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from es.domain.observation import Observation

if TYPE_CHECKING:
    from es.sources.ccnews.reader import CaptureRecord

__all__ = [
    "CCNEWS_ADAPTER_ID",
    "MAX_SECTION_CHARS",
    "MAX_SNIPPET_CHARS",
    "SKIP_AFTER_CRAWL",
    "Extracted",
    "RecordInput",
    "Skipped",
    "from_capture",
    "host_of",
    "parse_warc_date",
]

CCNEWS_ADAPTER_ID = 1
# Bounds S4 applies and the worker checks (ADR-007): the section slug's length, and the largest snippet limit a
# document can record (``documents.blurb_max_chars`` is a smallint; any limit at or above it allows every blurb).
MAX_SECTION_CHARS = 300
MAX_SNIPPET_CHARS = 32767
SKIP_AFTER_CRAWL = timedelta(hours=24)  # §4.7: a date more than 24 h after crawled_at is skipped


def host_of(url: str) -> str:
    """The URL's host as S4 records it: lower-cased by ``urlsplit``, without a trailing dot; empty if unparseable."""
    try:
        return (urlsplit(url).hostname or "").rstrip(".")
    except ValueError:
        return ""


@dataclass(frozen=True, slots=True)
class RecordInput:
    """What the reader passes to S4 (§4.6 "Sandbox": ``(uri, headers, payload)``) plus the record's place: its file
    path, offset, length, WARC-Record-ID and WARC-Date, and its position in the unit (``source_seq``)."""

    path: str
    offset: int
    length: int
    record_id: str
    target_uri: str
    warc_date: str
    http_headers: tuple[tuple[str, str], ...]
    payload: bytes
    source_seq: int


@dataclass(frozen=True, slots=True)
class Extracted:
    """S4's output for one record: the observation, the ``extraction_vid`` it was extracted with, whether the guard
    failed, and the CPU it cost (the ``cpu_extract_ms`` and ``cpu_guard_ms`` counters of §4.13)."""

    observation: Observation
    extraction_vid: str
    guard_failed: bool
    cpu_extract_ms: int
    cpu_guard_ms: int


@dataclass(frozen=True, slots=True)
class Skipped:
    """A record S4 produced no observation for: ``parse_fail`` (not HTML, or no title) or ``extract_error`` (the child
    crashed or hung on it twice, §4.6). ``offset`` locates it in its file."""

    reason: str
    offset: int


def parse_warc_date(value: str) -> datetime:
    """A WARC-Date (ISO 8601, ``Z``) as an aware UTC datetime."""
    parsed = datetime.fromisoformat(value.strip())
    if parsed.tzinfo is None:
        raise ValueError(f"WARC-Date without a zone: {value!r}")
    return parsed.astimezone(UTC)


def from_capture(record: CaptureRecord, source_seq: int) -> RecordInput:
    """S2's capture as S4's input (the reader holds it in memory only; nothing is written)."""
    return RecordInput(
        path=record.path,
        offset=record.offset,
        length=record.length,
        record_id=record.record_id,
        target_uri=record.target_uri,
        warc_date=record.warc_date,
        http_headers=record.http_headers,
        payload=record.payload,
        source_seq=source_seq,
    )
