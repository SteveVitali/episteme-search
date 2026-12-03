"""The worker-to-``extract`` socket protocol, and the child pipe protocol (spec Part 04 §4.6 "Sandbox"; ADR-007).

Both links carry frames: a 4-byte big-endian length, then that many bytes. A JSON frame is UTF-8 JSON; a payload
frame is raw bytes.

Worker → service, one request per connection turn:
    JSON ``{"v": 1, "records": [<record header>, ...]}``, then one payload frame per record, in order.
Service → worker:
    JSON ``{"v": 1, "extraction_vid": ..., "results": [<result>, ...], "counters": {...}}``.
Service → child, per record: the record header frame and its payload frame; child → service: one result frame.

A record header is ``RecordInput`` without its payload. A result is ``{"ok": <observation>, "guard_failed": bool,
"cpu_extract_ms": int, "cpu_guard_ms": int}`` or ``{"skipped": "parse_fail" | "extract_error", "offset": int}``.

The worker trusts nothing in a result beyond its types and bounds (§4.6): ``decode_result`` rebuilds the
``Observation`` field by field, refuses any value of the wrong type or outside its bound, and refuses an observation
that does not describe the record it was asked about (its origin, URL and WARC-Date). This module imports neither
``lxml`` nor ``trafilatura``: the worker side loads it.
"""

from __future__ import annotations

import json
import re
import struct
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import IO, Any, Protocol

from es.domain.observation import Observation, Origin
from es.domain.rights import Channel, RightsSignal
from es.ingest.signals import Kind
from es.sources.ccnews.records import (
    CCNEWS_ADAPTER_ID,
    MAX_SECTION_CHARS,
    MAX_SNIPPET_CHARS,
    SKIP_AFTER_CRAWL,
    Extracted,
    RecordInput,
    Skipped,
    host_of,
    parse_warc_date,
)

__all__ = [
    "MAX_BATCH_PAYLOAD_BYTES",
    "MAX_BATCH_RECORDS",
    "MAX_JSON_FRAME",
    "MAX_PAYLOAD_BYTES",
    "ProtocolError",
    "decode_result",
    "encode_result",
    "json_bytes",
    "read_frame",
    "read_json",
    "record_header",
    "record_input",
    "write_frame",
    "write_json",
]

PROTOCOL_VERSION = 1
MAX_PAYLOAD_BYTES = 16 * 2**20  # §4.4: a payload over 16 MiB is skipped by the reader before S4
MAX_BATCH_RECORDS = 256
MAX_BATCH_PAYLOAD_BYTES = 64 * 2**20
MAX_JSON_FRAME = 2 * MAX_BATCH_PAYLOAD_BYTES  # a response carries at most the batch's bodies, plus fields
_LENGTH = struct.Struct(">I")

# Bounds of an Observation a child may return (§4.7's limits, 0001's column types, the §4.10 vocabularies).
_MAX_URL = 8192
_MAX_TITLE = 300
_MAX_AUTHORS = 10
_MAX_AUTHOR = 100
_MAX_SECTION = MAX_SECTION_CHARS
_MAX_DESCRIPTION = 300
_MAX_EVIDENCE = 200
_MAX_SIGNALS = 512
_MAX_SIGNAL_VALUE = 4096
_MAX_WIRE_MARKERS = 16
_MAX_SNIPPET = MAX_SNIPPET_CHARS  # smallint
_ACCESS = frozenset(("free", "metered", "registration", "hard"))
_BASES = frozenset(("metadata", "url", "crawl"))
# What a page can carry (§4.10): the registry's and an adapter's kinds and channels never come from a parse.
_PAGE_KINDS = frozenset(Kind) - {
    Kind.AI_CRAWLER_GROUP,
    Kind.CCBOT_DISALLOWED,
    Kind.RIGHTS_CLASS,
    Kind.ADAPTER_RIGHTS,
    Kind.ADAPTER_TEASER,
}
_PAGE_CHANNELS = frozenset((Channel.HEADER, Channel.META, Channel.JSONLD, Channel.DOM))
_SECTION = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_LANGUAGE = re.compile(r"[a-z]{2,3}")
_SKIP_REASONS = frozenset(("parse_fail", "extract_error"))


class ProtocolError(Exception):
    """A frame or a value outside the protocol: the peer is not trusted past this point."""


# ---- frames ---------------------------------------------------------------------------------------------------------


class Readable(Protocol):
    """What the readers need: a file, a socket's file or the service's deadline-bounded pipe."""

    def read(self, n: int, /) -> bytes: ...


def write_frame(stream: IO[bytes], data: bytes) -> None:
    stream.write(_LENGTH.pack(len(data)))
    stream.write(data)


def _read_exact(stream: Readable, n: int) -> bytes:
    chunks: list[bytes] = []
    while n:
        chunk = stream.read(n)
        if not chunk:
            raise EOFError("the peer closed the stream mid-frame")
        chunks.append(chunk)
        n -= len(chunk)
    return b"".join(chunks)


def read_frame(stream: Readable, limit: int) -> bytes:
    header = stream.read(_LENGTH.size)
    if not header:
        raise EOFError("the peer closed the stream")
    if len(header) < _LENGTH.size:
        header += _read_exact(stream, _LENGTH.size - len(header))
    (length,) = _LENGTH.unpack(header)
    if length > limit:
        raise ProtocolError(f"frame of {length} bytes over the {limit}-byte limit")
    return _read_exact(stream, length)


def json_bytes(value: Mapping[str, Any]) -> bytes:
    """``value`` as one frame's UTF-8 JSON; ``UnicodeEncodeError`` for a string no encoder accepts (a lone
    surrogate)."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def write_json(stream: IO[bytes], value: Mapping[str, Any]) -> None:
    write_frame(stream, json_bytes(value))


def read_json(stream: Readable, limit: int = MAX_JSON_FRAME) -> dict[str, Any]:
    try:
        value = json.loads(read_frame(stream, limit))
    except (ValueError, RecursionError) as e:  # RecursionError: a frame nested deeper than the parser goes
        raise ProtocolError("a JSON frame that does not parse") from e
    if not isinstance(value, dict):
        raise ProtocolError("a JSON frame that is not an object")
    return value


# ---- records --------------------------------------------------------------------------------------------------------


def record_header(record: RecordInput) -> dict[str, Any]:
    return {
        "path": record.path,
        "offset": record.offset,
        "length": record.length,
        "record_id": record.record_id,
        "target_uri": record.target_uri,
        "warc_date": record.warc_date,
        "http_headers": [list(h) for h in record.http_headers],
        "source_seq": record.source_seq,
    }


def record_input(header: Mapping[str, Any], payload: bytes) -> RecordInput:
    try:
        return RecordInput(
            path=_str(header["path"], _MAX_URL),
            offset=_int(header["offset"]),
            length=_int(header["length"]),
            record_id=_str(header["record_id"], 256),
            target_uri=_str(header["target_uri"], _MAX_URL),
            warc_date=_str(header["warc_date"], 64),
            http_headers=tuple((_str(k, 1024), _str(v, 65536)) for k, v in header["http_headers"]),
            payload=payload,
            source_seq=_int(header["source_seq"]),
        )
    except (KeyError, TypeError, ValueError) as e:
        raise ProtocolError(f"a malformed record header: {e}") from e


# ---- results --------------------------------------------------------------------------------------------------------


def _time(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def encode_result(result: Extracted | Skipped) -> dict[str, Any]:
    if isinstance(result, Skipped):
        return {"skipped": result.reason, "offset": result.offset}
    o = result.observation
    return {
        "ok": {
            "origin": [o.origin.adapter_id, list(o.origin.origin_ref), o.origin.source_seq],
            "fetched_url": o.fetched_url,
            "canonical_url": o.canonical_url,
            "host": o.host,
            "title": o.title,
            "authors": list(o.authors),
            "section": o.section,
            "language": o.language,
            "published_at": _time(o.published_at),
            "published_at_basis": o.published_at_basis,
            "published_at_evidence": o.published_at_evidence,
            "modified_at": _time(o.modified_at),
            "crawled_at": _time(o.crawled_at),
            "description": o.description,
            "snippet_directive": o.snippet_directive,
            "body_text": o.body_text,
            "access": o.access,
            "wire_markers": list(o.wire_markers),
            "page_signals": [[s.kind, s.value, s.channel.value, _time(s.observed_at)] for s in o.page_signals],
        },
        "extraction_vid": result.extraction_vid,
        "guard_failed": result.guard_failed,
        "cpu_extract_ms": result.cpu_extract_ms,
        "cpu_guard_ms": result.cpu_guard_ms,
    }


def _str(value: object, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"a string of at most {limit} characters expected")
    return value


def _opt_str(value: object, limit: int) -> str | None:
    return None if value is None else _str(value, limit)


def _int(value: object, low: int = 0, high: int = 2**63 - 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"an integer in [{low}, {high}] expected")
    return value


def _aware(value: object) -> datetime:
    parsed = datetime.fromisoformat(_str(value, 64))
    if parsed.tzinfo is None:
        raise ValueError("a timezone-aware time expected")
    return parsed.astimezone(UTC)


def _opt_aware(value: object) -> datetime | None:
    return None if value is None else _aware(value)


def _list(value: object, limit: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"a list of at most {limit} items expected")
    return value


def _signal(value: object, crawled_at: datetime) -> RightsSignal:
    kind, raw, channel, observed_at = _list(value, 4)
    signal = RightsSignal(Kind(_str(kind, 64)), _str(raw, _MAX_SIGNAL_VALUE), Channel(channel), _aware(observed_at))
    if signal.kind not in _PAGE_KINDS or signal.channel not in _PAGE_CHANNELS or signal.observed_at != crawled_at:
        raise ValueError("a signal a page cannot carry")
    return signal


def _observation(ok: Mapping[str, Any], record: RecordInput) -> Observation:
    adapter_id, origin_ref, source_seq = _list(ok["origin"], 3)
    path, offset = _list(origin_ref, 2)
    origin = Origin(_int(adapter_id), (_str(path, _MAX_URL), _int(offset)), _int(source_seq))
    if origin != Origin(CCNEWS_ADAPTER_ID, (record.path, record.offset), record.source_seq):
        raise ValueError("an observation of another record")
    fetched_url = _str(ok["fetched_url"], _MAX_URL)
    crawled_at = _aware(ok["crawled_at"])
    if fetched_url != record.target_uri or crawled_at != parse_warc_date(record.warc_date):
        raise ValueError("an observation of another capture")
    authors = tuple(_str(a, _MAX_AUTHOR) for a in _list(ok["authors"], _MAX_AUTHORS))
    section = _opt_str(ok["section"], _MAX_SECTION)
    language = _str(ok["language"], 3)
    basis = _str(ok["published_at_basis"], 16)
    access = _str(ok["access"], 16)
    snippet = ok["snippet_directive"]
    title = _str(ok["title"], _MAX_TITLE)
    body = _opt_str(ok["body_text"], MAX_PAYLOAD_BYTES)
    host = _str(ok["host"], 255)
    published_at = _aware(ok["published_at"])
    signals = tuple(_signal(s, crawled_at) for s in _list(ok["page_signals"], _MAX_SIGNALS))
    wire_markers = tuple(_str(w, 128) for w in _list(ok["wire_markers"], _MAX_WIRE_MARKERS))
    if (
        host != host_of(fetched_url)
        or (basis == "crawl" and published_at != crawled_at)
        or published_at > crawled_at + SKIP_AFTER_CRAWL
        or wire_markers != tuple(s.value for s in signals if s.kind == Kind.WIRE)
    ):
        raise ValueError("an observation inconsistent with its capture")
    if (
        not title.strip()
        or (section is not None and not _SECTION.fullmatch(section))
        or not (language == "und" or _LANGUAGE.fullmatch(language))
        or basis not in _BASES
        or access not in _ACCESS
        or not all(a.strip() for a in authors)
    ):
        raise ValueError("a field outside its vocabulary")
    return Observation(
        origin=origin,
        fetched_url=fetched_url,
        canonical_url=_opt_str(ok["canonical_url"], _MAX_URL),
        host=host,
        title=title,
        authors=authors,
        section=section,
        language=language,
        published_at=published_at,
        published_at_basis=basis,
        published_at_evidence=_str(ok["published_at_evidence"], _MAX_EVIDENCE),
        modified_at=_opt_aware(ok["modified_at"]),
        crawled_at=crawled_at,
        description=_opt_str(ok["description"], _MAX_DESCRIPTION),
        snippet_directive=None if snippet is None else _int(snippet, 0, _MAX_SNIPPET),
        body_text=body,
        access=access,
        wire_markers=wire_markers,
        page_signals=signals,
        supplied_rights=None,
        supplied_document_id=None,
        supplied_fingerprints=None,
    )


def decode_result(value: object, record: RecordInput, extraction_vid: str) -> Extracted | Skipped:
    """A child's result for ``record``, checked for types and bounds only; ProtocolError when it is out of either."""
    try:
        if not isinstance(value, dict):
            raise TypeError("a result object expected")
        if "skipped" in value:
            reason = _str(value["skipped"], 32)
            if reason not in _SKIP_REASONS or _int(value["offset"]) != record.offset:
                raise ValueError("a skip of another record")
            return Skipped(reason, record.offset)
        if _str(value["extraction_vid"], 128) != extraction_vid:
            raise ValueError("an observation of another extraction_vid")
        guard_failed = value["guard_failed"]
        if not isinstance(guard_failed, bool):
            raise TypeError("guard_failed must be a boolean")
        return Extracted(
            observation=_observation(value["ok"], record),
            extraction_vid=extraction_vid,
            guard_failed=guard_failed,
            cpu_extract_ms=_int(value["cpu_extract_ms"]),
            cpu_guard_ms=_int(value["cpu_guard_ms"]),
        )
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        raise ProtocolError(f"a result outside its types and bounds: {e}") from e
