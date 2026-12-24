"""S2, the ranged reader (spec Part 04 §4.4; REQ-C3-03).

One WARC file is read in byte-range segments: each ``GET`` carries ``Range: bytes=<resume_offset>-`` and
``If-Range: <etag>`` and is streamed through ``warcio.ArchiveIterator``. Each record is its own gzip member, so each
record offset is a restart point. A segment ends at the first record boundary after 64 MiB of compressed input or 200
admitted documents; the caller then commits its batch with ``Segment.resume_offset`` (the batch transaction is M0.8's,
REQ-C3-16) and asks for the next segment, which resumes from that offset with a new request.

- **A body that breaks** (a dropped connection or a timeout after the headers) is resumed (``_ranged_body``; ADR-049):
  the broken response is closed, the failure counts as one of §4.3's 8 tries of the read, and after the client's
  backoff one request asks for the missing bytes, pinned by ``If-Range`` and checked against the first answer's
  ``ETag`` and total length. A spent count is ``ReadInterruptedError``, as is a break in a read whose first answer
  gives nothing to pin it by.
- **200 instead of 206**: the object changed; ``ObjectChangedError`` (``state_reason = object_changed``), and nothing
  of that response is used.
- **Memory**: only the current record is held. A payload over 16 MiB is skipped and counted (``payload_too_large``).
- **Disk**: nothing. No temporary file, no WARC copy, no HTML: records stream from the socket into memory.
- **Corrupt member**: the reader rescans the next 1 MiB for a gzip member that opens a WARC record and resumes there
  (counted ``corrupt_member``); with none, the file ends ``done`` with ``state_reason = corrupt_tail``.
- **End of file**: a clean end, or ``resume_offset = size_bytes``.
- **Single record**: ``read_record`` reads ``bytes=<offset>-<offset + length - 1>`` (§4.11), one gzip member.

Parallel ranges are never used (Common Crawl answers bursts with 503). Only ``response`` records are captures; other
record types advance the offset and are not yielded.
"""

from __future__ import annotations

import io
import logging
import re
import zlib
from collections.abc import Generator, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from typing import ClassVar

import httpx
from warcio.archiveiterator import ArchiveIterator
from warcio.exceptions import ArchiveLoadFailed
from warcio.recordloader import ArcWarcRecord
from warcio.statusandheaders import StatusAndHeadersParserException

from es.sources.ccnews.client import CcNewsClient, FileHead, Tries
from es.worker.queue import PermanentJobError, RetryableJobError

__all__ = [
    "CORRUPT_TAIL",
    "OBJECT_CHANGED",
    "CaptureRecord",
    "ObjectChangedError",
    "ReadCounters",
    "ReadInterruptedError",
    "ReaderLimits",
    "Segment",
    "SegmentReader",
    "parse_member",
    "read_record",
]

log = logging.getLogger(__name__)

OBJECT_CHANGED = "object_changed"
CORRUPT_TAIL = "corrupt_tail"
_GZIP_MAGIC = b"\x1f\x8b\x08"
_CONTENT_RANGE = re.compile(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)")
_MiB = 2**20


class ObjectChangedError(PermanentJobError):
    """A ranged ``GET`` answered 200 instead of 206, or the rest of a broken read came from an object with another
    ``ETag`` or length: the object changed. The file fails."""

    code: ClassVar[str | None] = OBJECT_CHANGED


class ReadInterruptedError(RetryableJobError):
    """A body broke and the read's tries are spent, or nothing pins the object to resume it, or a body ended short.
    The job retries from the last committed ``resume_offset``."""

    code: ClassVar[str | None] = "ccnews_read_interrupted"


class UnexpectedResponseError(RetryableJobError):
    """A ranged read answered with neither 206 nor 200 (nor 416 at the end of the object), or the rest of a broken
    read came without what shows that it is the rest of the same object."""

    code: ClassVar[str | None] = "ccnews_unexpected_status"


@dataclass(frozen=True)
class ReaderLimits:
    segment_bytes: int = 64 * _MiB
    segment_docs: int = 200
    payload_max: int = 16 * _MiB
    corrupt_scan: int = _MiB


@dataclass(frozen=True, slots=True)
class CaptureRecord:
    """One ``response`` record: one capture. ``offset`` and ``length`` locate its gzip member in the file;
    ``payload`` is the HTTP body as captured (transfer and content encodings removed), never written anywhere."""

    path: str
    offset: int
    length: int
    record_id: str
    target_uri: str
    warc_date: str
    http_status: int | None
    http_headers: tuple[tuple[str, str], ...]
    payload: bytes

    @property
    def end(self) -> int:
        return self.offset + self.length


@dataclass
class ReadCounters:
    """Per-file counts of S2 (stored with the file's other counters by M0.8's batch)."""

    records: int = 0
    responses: int = 0
    payload_too_large: int = 0
    corrupt_member: int = 0


@dataclass(frozen=True, slots=True)
class _Pin:
    """What the first 206 of a read fixes: the object (its strong ``ETag`` and total length) and the last byte."""

    etag: str
    last: int
    total: int


def _strong(etag: str | None) -> str | None:
    return etag if etag and not etag.startswith("W/") else None


def _content_range(response: httpx.Response) -> tuple[int, int, int] | None:
    """(first, last, total) of the ``Content-Range``; None when it is missing, invalid or gives no numeric total."""
    match = _CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
    if match is None:
        return None
    first, last, total = int(match[1]), int(match[2]), int(match[3])
    return (first, last, total) if first <= last < total else None


def _pinned(response: httpx.Response, first: int, etag: str | None) -> _Pin | None:
    """The pin the first 206 gives (``etag`` is the caller's, which wins), or None: such a read is not resumed. An
    answer that names another object than the caller's pins nothing, so two versions are never joined."""
    named = _strong(response.headers.get("ETag"))
    strong = named if etag is None else _strong(etag)
    span = _content_range(response)
    if strong is None or (named is not None and named != strong) or span is None or span[0] != first:
        return None
    return _Pin(strong, span[1], span[2])


def _check_partial(path: str, response: httpx.Response) -> None:
    """206 streams. 200 means the range was not honoured (the object changed, or the server ignored the range);
    anything else is unexpected. Nothing of either is read."""
    if response.status_code == 200:
        raise ObjectChangedError(path)
    if response.status_code != 206:
        raise UnexpectedResponseError(f"{path}: {response.status_code}")


def _check_continuation(path: str, response: httpx.Response, first: int, pin: _Pin) -> None:
    """The answer is the rest, from ``first``, of the object ``pin`` names, or nothing of it is read."""
    _check_partial(path, response)
    etag, span = _strong(response.headers.get("ETag")), _content_range(response)
    if (etag is not None and etag != pin.etag) or (span is not None and span[2] != pin.total):
        raise ObjectChangedError(path)
    if etag is None or span is None or span[0] != first:
        raise UnexpectedResponseError(f"{path}: a continuation without a strong ETag or the range asked for")


def _raw(response: httpx.Response) -> Iterator[bytes]:
    """The body as it comes off the socket (no content decoding). A response its transport has already read, as an
    in-memory one has, gives its content."""
    return iter((response.content,)) if response.is_stream_consumed else response.iter_raw()


def _ranged_body(client: CcNewsClient, path: str, first: int, last: int | None, etag: str | None) -> Generator[bytes]:
    """The body of one ranged read, ``bytes=<first>-<last>`` (``last`` None: to the end of the object), as one unbroken
    run of raw chunks. The only code that resumes (ADR-049).

    A body that breaks after its headers is one failed try of the read (``Tries``: one count with its 503s). The broken
    response is closed, the client waits its backoff, and one request asks for the bytes still missing, so one range is
    in flight at any time (§4.4: no parallel ranges). Use it under ``closing``: that closes the open response on every
    exit, before the caller's next request."""
    tries = Tries()
    pin: _Pin | None = None
    received = 0
    asked = f"bytes={first}-{'' if last is None else last}"
    validator = etag
    while True:
        headers = {"Range": asked} | ({} if validator is None else {"If-Range": validator})
        with client.open("GET", path, headers, tries=tries) as response:
            if pin is None:
                _check_partial(path, response)
                pin = _pinned(response, first, etag)
            else:
                _check_continuation(path, response, first + received, pin)
            try:
                for chunk in _raw(response):
                    received += len(chunk)
                    yield chunk
                return
            except httpx.TransportError as exc:  # timeouts included
                broken = exc
        if pin is None:
            raise ReadInterruptedError(path) from broken
        missing = pin.last - first + 1 - received
        if missing <= 0:
            if last is None and first + received < pin.total:  # a clamped answer: the object goes on past it
                raise ReadInterruptedError(path) from broken
            return
        if not client.back_off(tries):
            raise ReadInterruptedError(f"{path}: {tries.failed} tries") from broken
        log.warning(
            "ccnews read resumed: %s: %d bytes held, %d missing, %d tries used", path, received, missing, tries.failed
        )
        asked = f"bytes={first + received}-{'' if last is None else pin.last}"
        validator = pin.etag


class _ChunkStream(io.RawIOBase):
    """A read-only file over an iterator of byte chunks (the response body), holding at most one chunk."""

    def __init__(self, chunks: Iterator[bytes]) -> None:
        self._chunks = chunks
        self._buffer = b""

    def readable(self) -> bool:
        return True

    def readinto(self, target: memoryview) -> int:  # type: ignore[override]
        while not self._buffer:
            try:
                self._buffer = next(self._chunks)
            except StopIteration:
                return 0
        n = min(len(target), len(self._buffer))
        target[:n] = self._buffer[:n]
        self._buffer = self._buffer[n:]
        return n


_CORRUPT = (ArchiveLoadFailed, StatusAndHeadersParserException, zlib.error, EOFError)


def _capture(path: str, offset: int, length: int, record: ArcWarcRecord, payload: bytes) -> CaptureRecord:
    headers = record.rec_headers
    http = record.http_headers
    status = http.get_statuscode() if http is not None else None
    return CaptureRecord(
        path=path,
        offset=offset,
        length=length,
        record_id=headers.get_header("WARC-Record-ID") or "",
        target_uri=headers.get_header("WARC-Target-URI") or "",
        warc_date=headers.get_header("WARC-Date") or "",
        http_status=int(status) if status and status.isdigit() else None,
        http_headers=tuple(http.headers) if http is not None else (),
        payload=payload,
    )


def _bounded_payload(record: ArcWarcRecord, limit: int) -> bytes | None:
    """The payload, or None when it is over ``limit`` (read in blocks; at most ``limit`` + one block is held)."""
    stream = record.content_stream()
    parts: list[bytes] = []
    size = 0
    while chunk := stream.read(65536):
        size += len(chunk)
        if size > limit:
            return None
        parts.append(chunk)
    return b"".join(parts)


@dataclass
class Segment:
    """One ranged read from ``start``. Iterate it for its captures; call ``admitted`` for each capture the pipeline
    admits (the 200-document bound). After iteration, ``resume_offset`` is where the next segment starts and ``eof``
    says whether the file is finished (``state_reason`` names a corrupt tail)."""

    reader: SegmentReader
    start: int
    resume_offset: int = field(init=False)
    eof: bool = False
    state_reason: str | None = None
    _admitted: int = 0

    def __post_init__(self) -> None:
        self.resume_offset = self.start

    def admitted(self, n: int = 1) -> None:
        self._admitted += n

    def __iter__(self) -> Iterator[CaptureRecord]:
        try:
            yield from self._records()
        finally:
            self.reader.resume_offset = self.resume_offset

    def _records(self) -> Iterator[CaptureRecord]:
        reader = self.reader
        with closing(_ranged_body(reader.client, reader.path, self.start, None, reader.head.etag)) as chunks:
            whole = yield from self._stream(chunks)
        if not whole:
            self._skip_corrupt()

    def _stream(self, chunks: Iterator[bytes]) -> Generator[CaptureRecord, None, bool]:
        """The segment's captures. Returns True when it ended at a bound or at the end of the object, False when the
        member at ``resume_offset`` does not decode (or the stream ended short of the object)."""
        reader, limits = self.reader, self.reader.limits
        archive = ArchiveIterator(io.BufferedReader(_ChunkStream(chunks)), check_digests=False)
        consumed = 0  # relative end of the last whole record
        try:
            for record in archive:
                payload = _bounded_payload(record, limits.payload_max) if record.rec_type == "response" else b""
                archive.read_to_end(record)  # before the offset: warcio's offset getter reads past the payload
                relative, length = archive.get_record_offset(), archive.get_record_length()
                consumed = relative + length
                reader.counters.records += 1
                if record.rec_type == "response" and payload is None:
                    reader.counters.payload_too_large += 1
                elif record.rec_type == "response" and payload is not None:
                    reader.counters.responses += 1
                    yield _capture(reader.path, self.start + relative, length, record, payload)
                self.resume_offset = self.start + consumed
                if self._bound(consumed):
                    break
        except _CORRUPT:
            self.resume_offset = self.start + consumed  # the member there does not decode
            return False
        if self.resume_offset >= reader.head.size_bytes:
            self._finish(None)
            return True
        return consumed > 0 and self._bound(consumed)

    def _bound(self, consumed: int) -> bool:
        """The segment ends here: 64 MiB, 200 admitted documents, or the rerun's counted prefix (``cut_at``), so that no
        batch of a rerun straddles what the failed run counted (D-M0.8-5)."""
        limits, cut = self.reader.limits, self.reader.cut_at
        return (consumed >= limits.segment_bytes or self._admitted >= limits.segment_docs
                or self.start < cut <= self.start + consumed)  # fmt: skip

    def _skip_corrupt(self) -> None:
        """§4.4 "Corrupt member": resume at the next member boundary within 1 MiB, or end the file as a corrupt tail."""
        self.reader.counters.corrupt_member += 1
        boundary = self.reader.next_member(self.resume_offset)
        if boundary is None:
            self._finish(CORRUPT_TAIL)
        else:
            self.resume_offset = boundary

    def _finish(self, reason: str | None) -> None:
        self.eof = True
        self.state_reason = reason
        self.reader.done = True
        self.reader.state_reason = reason


class SegmentReader:
    """Reads one file from ``resume_offset`` (0 for a new file, or the offset its last batch committed)."""

    def __init__(
        self,
        client: CcNewsClient,
        path: str,
        head: FileHead,
        *,
        resume_offset: int = 0,
        limits: ReaderLimits = ReaderLimits(),
        cut_at: int = 0,
    ) -> None:
        if not 0 <= resume_offset <= head.size_bytes:
            raise ValueError(f"{path}: resume_offset {resume_offset} outside 0..{head.size_bytes}")
        self.client = client
        self.path = path
        self.head = head
        self.limits = limits
        self.counters = ReadCounters()
        self.resume_offset = resume_offset
        self.cut_at = cut_at  # a segment also ends at the first record boundary at or past it (0: none)
        self.done = resume_offset == head.size_bytes
        self.state_reason: str | None = None

    def next_segment(self) -> Segment | None:
        """The next segment, or None once the file is done. Call it again only after the previous segment's batch has
        committed its ``resume_offset``."""
        if self.done:
            return None
        return Segment(self, self.resume_offset)

    def next_member(self, offset: int) -> int | None:
        """The first gzip member after ``offset`` and within ``corrupt_scan`` bytes that opens a WARC record."""
        first = offset + 1
        last = min(offset + self.limits.corrupt_scan, self.head.size_bytes - 1)
        if first > last:
            return None
        window = read_range(self.client, self.path, first, min(last + 4096, self.head.size_bytes - 1), self.head.etag)
        position = window.find(_GZIP_MAGIC)
        while 0 <= position <= last - first:
            if _opens_warc(window[position:]):
                return first + position
            position = window.find(_GZIP_MAGIC, position + 1)
        return None


def _opens_warc(data: bytes) -> bool:
    try:
        head = zlib.decompressobj(wbits=31).decompress(data, 16)
    except zlib.error:
        return False
    return head.startswith(b"WARC/")


def read_range(client: CcNewsClient, path: str, first: int, last: int, etag: str | None = None) -> bytes:
    """``bytes=<first>-<last>``, exactly that many bytes, resumed when the body breaks; a 200 means the range was not
    honoured (the object changed, or the server ignored the range) and nothing of it is used."""
    with closing(_ranged_body(client, path, first, last, etag)) as chunks:
        data = b"".join(chunks)
    if len(data) != last - first + 1:
        raise ReadInterruptedError(f"{path}: short range")
    return data


def read_record(client: CcNewsClient, path: str, offset: int, length: int, etag: str | None = None) -> bytes:
    """§4.4 "Single record": one gzip member, ``Range: bytes=<offset>-<offset + length - 1>``."""
    if offset < 0 or length <= 0:
        raise ValueError("a record has a non-negative offset and a positive length")
    return read_range(client, path, offset, offset + length - 1, etag)


def parse_member(path: str, offset: int, member: bytes, payload_max: int = 16 * _MiB) -> CaptureRecord | None:
    """The capture in one gzip member read by ``read_record`` (None when it is not a ``response`` record)."""
    archive = ArchiveIterator(io.BytesIO(member), check_digests=False)
    for record in archive:
        if record.rec_type != "response":
            return None
        payload = _bounded_payload(record, payload_max)
        archive.read_to_end(record)
        if payload is None:
            return None
        return _capture(path, offset, archive.get_record_length(), record, payload)
    return None
