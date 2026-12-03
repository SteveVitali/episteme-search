"""S4: one response record → one ``Observation`` (spec Part 04 §4.2, §4.6, §4.7, §4.10; Part 03 §3.12).

This runs inside the ``extract`` service's child (``es.extract``), never in the worker. One parse feeds every reader:

1. the head parser (§4.7: title, authors, section, description, the named clocks, the declared language and the
   ``rel=canonical`` link);
2. the detector feed (§4.10): the header and ``meta`` pairs go to M0.4's signal parsers, the declared JSON-LD names,
   bylines, the body's lead, the footer, the ``class``/``id`` values and the visible text go to M0.4's wire and access
   detectors; ``blurb_max_chars`` is the most restrictive snippet directive (no rights rule is re-implemented here);
3. the body extractor (trafilatura ``default-v1``) and the content-quality guard; a failed guard is stored as an
   ``extraction_guard`` signal, which P3 turns into ``teaser_only`` with reason ``extraction``.

A page with no title is ``parse_fail``. Every raw signal carries its channel and ``observed_at`` = the record's
WARC-Date. A naive publication date-time is stored as a ``published_precision`` signal (§4.7: "flagged ``naive`` in
``rights_signals.published_precision``"). The body is transient: it is returned, never written.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import datetime

from es.domain.observation import Observation, Origin
from es.domain.rights import Channel, RightsSignal
from es.ingest.detect import (
    AccessInputs,
    WireInputs,
    access_signal,
    detect_access,
    detect_wire,
    wire_signal,
)
from es.ingest.signals import Kind, header_signals, meta_signals
from es.sources.ccnews import guard
from es.sources.ccnews.extraction import EXTRACTION_VID, extract_body
from es.sources.ccnews.metadata import Metadata, read_metadata
from es.sources.ccnews.page import ParsedPage, parse_page
from es.sources.ccnews.records import (
    CCNEWS_ADAPTER_ID,
    MAX_SNIPPET_CHARS,
    Extracted,
    RecordInput,
    Skipped,
    host_of,
    parse_warc_date,
)

__all__ = ["GUARD_FAILED", "NAIVE", "blurb_max_chars", "observe"]

GUARD_FAILED = "failed"
NAIVE = "naive"
LEAD_CHARS = 1000


def blurb_max_chars(signals: Sequence[RightsSignal]) -> int | None:
    """§4.7: ``nosnippet`` → 0, ``max-snippet:N`` → N, ``max-snippet:-1`` → no limit; the most restrictive of the
    meta robots and ``X-Robots-Tag`` directives addressed to every crawler (a named bot's are recorded only)."""
    limits: list[int] = []
    for s in signals:
        if s.kind != Kind.ROBOTS or s.channel not in (Channel.META, Channel.HEADER):
            continue
        # A directive addressed to every crawler is unprefixed; a named bot's is "<bot>:<directive>".
        if s.value == "nosnippet":
            limits.append(0)
        elif s.value.startswith("max-snippet:"):
            n = int(s.value.removeprefix("max-snippet:"))
            if n >= 0:
                limits.append(min(n, MAX_SNIPPET_CHARS))  # any limit at or above it allows every blurb
    return min(limits) if limits else None


def _cpu_ms(start: float) -> int:
    return round((time.process_time() - start) * 1000)


def _signals(
    record: RecordInput, page: ParsedPage, meta: Metadata, body: str | None, at: datetime
) -> list[RightsSignal]:
    signals = header_signals(record.http_headers, at) + meta_signals(page.named_metas, at)
    wire = detect_wire(
        WireInputs(
            providers=meta.providers,
            bylines=meta.bylines,
            lead=body[:LEAD_CHARS] if body else None,
            footer=page.footer_text,
        )
    )
    if wire is not None:
        signals.append(wire_signal(wire, at))
    return signals


def observe(record: RecordInput) -> Extracted | Skipped:
    """One record's observation, or why there is none."""
    started = time.process_time()
    crawled_at = parse_warc_date(record.warc_date)
    page = parse_page(record.payload)
    if page is None:
        return Skipped("parse_fail", record.offset)
    meta = read_metadata(page, record.target_uri, crawled_at)
    if meta.title is None:
        return Skipped("parse_fail", record.offset)
    body = extract_body(page.tree, record.target_uri)
    extract_ms = _cpu_ms(started)

    signals = _signals(record, page, meta, body, crawled_at)
    wire_markers = tuple(s.value for s in signals if s.kind == Kind.WIRE)
    access = detect_access(
        AccessInputs(
            accessible_for_free=meta.accessible_for_free,
            paywalled_part=meta.paywalled_part,
            dom_attributes=page.dom_attributes,
            visible_text=page.visible_text,
        )
    )
    if (evidence := access_signal(access, crawled_at)) is not None:
        signals.append(evidence)

    guard_started = time.process_time()
    guard_failed = body is not None and guard.check(body, page, meta.full_description).failed
    guard_ms = _cpu_ms(guard_started)
    if guard_failed:
        signals.append(RightsSignal(Kind.EXTRACTION_GUARD, GUARD_FAILED, Channel.DOM, crawled_at))
    published = meta.published
    if published.naive:
        signals.append(RightsSignal(Kind.PUBLISHED_PRECISION, NAIVE, _date_channel(published.evidence), crawled_at))

    observation = Observation(
        origin=Origin(CCNEWS_ADAPTER_ID, (record.path, record.offset), record.source_seq),
        fetched_url=record.target_uri,
        canonical_url=meta.canonical_url,
        host=host_of(record.target_uri),
        title=meta.title,
        authors=meta.authors,
        section=meta.section,
        language=meta.language,
        published_at=published.at,
        published_at_basis=published.basis,
        published_at_evidence=published.evidence,
        modified_at=meta.modified_at,
        crawled_at=crawled_at,
        description=meta.description,
        snippet_directive=blurb_max_chars(signals),
        body_text=body,
        access=access.access,
        wire_markers=wire_markers,
        page_signals=tuple(signals),
        supplied_rights=None,
        supplied_document_id=None,
        supplied_fingerprints=None,
    )
    return Extracted(observation, EXTRACTION_VID, guard_failed, extract_ms, guard_ms)


def _date_channel(evidence: str) -> Channel:
    return Channel.JSONLD if evidence.startswith("jsonld:") else Channel.META
