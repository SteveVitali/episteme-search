"""S2, the ranged reader (spec Part 04 §4.4; REQ-C3-03).

One WARC file is read in byte-range segments: each ``GET`` carries ``Range: bytes=<resume_offset>-`` and
``If-Range: <etag>`` and is streamed through ``warcio.ArchiveIterator``. Each record is its own gzip member, so each
record offset is a restart point. A segment ends at the first record boundary after 64 MiB of compressed input or 200
admitted documents; the caller then commits its batch with ``Segment.resume_offset`` (the batch transaction is M0.8's,
REQ-C3-16) and asks for the next segment, which resumes from that offset with a new request.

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
import zlib
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
from typing import ClassVar

import httpx
from warcio.archiveiterator import ArchiveIterator
from warcio.exceptions import ArchiveLoadFailed
from warcio.recordloader import ArcWarcRecord
from warcio.statusandheaders import StatusAndHeadersParserException

from es.sources.ccnews.client import CcNewsClient, FileHead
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

OBJECT_CHANGED = "object_changed"
CORRUPT_TAIL = "corrupt_tail"
_GZIP_MAGIC = b"\x1f\x8b\x08"
_MiB = 2**20


class ObjectChangedError(PermanentJobError):
    """A ranged ``GET`` answered 200 instead of 206: the object changed since its ``HEAD``. The file fails."""

    code: ClassVar[str | None] = OBJECT_CHANGED


class ReadInterruptedError(RetryableJobError):
    """The connection broke inside a segment; the job retries from the last committed ``resume_offset``."""

    code: ClassVar[str | None] = "ccnews_read_interrupted"


class UnexpectedResponseError(RetryableJobError):
    """A ranged read answered with neither 206 nor 200 (nor 416 at the end of the object)."""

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
    """One ranged ``GET`` from ``start``. Iterate it for its captures; call ``admitted`` for each capture the pipeline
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
        headers = {"Range": f"bytes={self.start}-", "If-Range": reader.head.etag}
        with reader.client.open("GET", reader.path, headers) as response:
            if not self._accepted(response):
                return
            whole = yield from self._stream(response)
        if not whole:
            self._skip_corrupt()

    def _accepted(self, response: httpx.Response) -> bool:
        """206 streams; 200 means the object changed (nothing of it is read); anything else is unexpected (a segment
        always starts inside the object: ``next_segment`` returns None at its end)."""
        reader = self.reader
        if response.status_code == 200:
            raise ObjectChangedError(reader.path)
        if response.status_code != 206:
            raise UnexpectedResponseError(f"{reader.path}: {response.status_code}")
        return True

    def _stream(self, response: httpx.Response) -> Generator[CaptureRecord, None, bool]:
        """The segment's captures. Returns True when it ended at a bound or at the end of the object, False when the
        member at ``resume_offset`` does not decode (or the stream ended short of the object)."""
        reader, limits = self.reader, self.reader.limits
        archive = ArchiveIterator(io.BufferedReader(_ChunkStream(response.iter_raw())), check_digests=False)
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
                if consumed >= limits.segment_bytes or self._admitted >= limits.segment_docs:
                    break
        except httpx.TransportError as exc:
            raise ReadInterruptedError(reader.path) from exc
        except _CORRUPT:
            self.resume_offset = self.start + consumed  # the member there does not decode
            return False
        if self.resume_offset >= reader.head.size_bytes:
            self._finish(None)
            return True
        return consumed > 0 and (consumed >= limits.segment_bytes or self._admitted >= limits.segment_docs)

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
    ) -> None:
        if not 0 <= resume_offset <= head.size_bytes:
            raise ValueError(f"{path}: resume_offset {resume_offset} outside 0..{head.size_bytes}")
        self.client = client
        self.path = path
        self.head = head
        self.limits = limits
        self.counters = ReadCounters()
        self.resume_offset = resume_offset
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
    """``bytes=<first>-<last>``, exactly that many bytes; 200 means the range was not honoured (the object changed, or
    the server ignored the range) and nothing of it is used."""
    headers = {"Range": f"bytes={first}-{last}"}
    if etag is not None:
        headers["If-Range"] = etag
    with client.open("GET", path, headers) as response:
        if response.status_code == 200:
            raise ObjectChangedError(path)
        if response.status_code != 206:
            raise UnexpectedResponseError(f"{path}: {response.status_code}")
        try:
            data = response.read()
        except httpx.TransportError as exc:
            raise ReadInterruptedError(path) from exc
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
