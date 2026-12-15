"""S2, the ranged reader (spec Part 04 §4.4; REQ-C3-03; M0.5 AC 3), against the fixture server."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Iterator
from typing import Any

import pytest

from es.sources.ccnews.client import CcNewsClient, FileHead, MissingEtagError
from es.sources.ccnews.reader import (
    CORRUPT_TAIL,
    CaptureRecord,
    ObjectChangedError,
    ReaderLimits,
    ReadInterruptedError,
    SegmentReader,
    UnexpectedResponseError,
    parse_member,
    read_range,
    read_record,
)
from es.worker.queue import PermanentJobError, RetryableJobError
from tests.support.fixture_server import Fault, FixtureServer
from tests.support.warcgen import FILES, FIXTURES, MANIFEST

MiB = 2**20


def _manifest(name: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = json.loads((FIXTURES / MANIFEST).read_text())["files"][f"warc/{name}"]["records"]
    return records


def _key(record: CaptureRecord) -> tuple[int, int, str, str]:
    return record.offset, record.length, record.record_id, hashlib.sha256(record.payload).hexdigest()


def _read_all(reader: SegmentReader) -> tuple[list[CaptureRecord], int]:
    records: list[CaptureRecord] = []
    segments = 0
    while (segment := reader.next_segment()) is not None:
        segments += 1
        for record in segment:
            records.append(record)
            segment.admitted()
    return records, segments


# ---- writes to disk: an audit hook sees every open() for writing while it is armed ---------------------------------

_WRITES: list[str] = []
_ARMED: list[bool] = []
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _hook(event: str, args: tuple[Any, ...]) -> None:
    if not _ARMED or event not in {"open", "os.mkdir", "os.rename", "shutil.copyfile", "tempfile.mkstemp"}:
        return
    if event == "open":
        path, mode, flags = args
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & _WRITE_FLAGS
        ):
            _WRITES.append(f"open {path!r} {mode!r}")
    else:
        _WRITES.append(f"{event} {args[0]!r}")


sys.addaudithook(_hook)


@pytest.fixture
def no_disk_writes() -> Iterator[list[str]]:
    _WRITES.clear()
    _ARMED.append(True)
    try:
        yield _WRITES
    finally:
        _ARMED.clear()


def test_the_write_detector_sees_a_temporary_file(no_disk_writes: list[str], tmp_path: Any) -> None:
    (tmp_path / "x").write_bytes(b"x")  # pytest may first record the mkdir of tmp_path itself
    assert any(event.startswith("open ") and str(tmp_path / "x") in event for event in no_disk_writes)
    no_disk_writes.clear()


# ---- AC 3 --------------------------------------------------------------------------------------------------------


def test_a_reader_killed_after_segment_two_resumes_to_the_identical_record_stream(
    archive: FixtureServer, client: CcNewsClient, no_disk_writes: list[str]
) -> None:
    path = FILES["segments.warc.gz"]
    limits = ReaderLimits(segment_docs=3)
    head = client.head(path)
    baseline, segments = _read_all(SegmentReader(client, path, head, limits=limits))
    assert segments == 4 and len(baseline) == 12

    # GET 1 and GET 2 pass; GET 3 dies, and so does every continuation of it (M3.4b: one drop alone is resumed).
    archive.inject(path, Fault.none(), Fault.none(), Fault(kill_after=700), *[Fault(kill_after=0)] * 7)
    reader = SegmentReader(client, path, head, limits=limits)
    committed: list[CaptureRecord] = []
    committed_offset = 0
    for _ in range(2):
        segment = reader.next_segment()
        assert segment is not None
        batch = []
        for record in segment:
            batch.append(record)
            segment.admitted()
        committed += batch  # the batch commits with segment.resume_offset (M0.8's transaction)
        committed_offset = segment.resume_offset
    third = reader.next_segment()
    assert third is not None
    partial: list[CaptureRecord] = []  # a partial batch never commits
    with pytest.raises(ReadInterruptedError):
        partial.extend(third)
    resumed, _ = _read_all(SegmentReader(client, path, head, resume_offset=committed_offset, limits=limits))
    assert [_key(r) for r in committed + resumed] == [_key(r) for r in baseline]
    assert committed_offset == committed[-1].end
    assert no_disk_writes == []


def test_a_segment_ends_at_the_first_record_boundary_after_the_byte_bound(client: CcNewsClient) -> None:
    path = FILES["segments.warc.gz"]
    reader = SegmentReader(client, path, client.head(path), limits=ReaderLimits(segment_bytes=2500))
    ends: list[tuple[int, int, list[int]]] = []
    while (segment := reader.next_segment()) is not None:
        records = list(segment)
        ends.append((segment.start, segment.resume_offset, [r.end for r in records]))
    for start, end, record_ends in ends[:-1]:
        assert end - start >= 2500
        assert all(e - start < 2500 for e in record_ends[:-1])  # the boundary is the first one past the bound
    assert ends[-1][1] == reader.head.size_bytes and reader.done and reader.state_reason is None


def test_a_segment_ends_after_two_hundred_admitted_documents_by_default() -> None:
    assert ReaderLimits() == ReaderLimits(64 * MiB, 200, 16 * MiB, MiB)


def test_a_changed_etag_fails_the_file_with_object_changed_and_uses_nothing(
    archive: FixtureServer, client: CcNewsClient
) -> None:
    path = FILES["mixed.warc.gz"]
    head = client.head(path)
    stale = FileHead(head.size_bytes, '"an-older-object"')
    reader = SegmentReader(client, path, stale)
    segment = reader.next_segment()
    assert segment is not None
    seen: list[CaptureRecord] = []
    with pytest.raises(ObjectChangedError) as raised:
        seen.extend(segment)
    assert seen == [] and isinstance(raised.value, PermanentJobError) and raised.value.code == "object_changed"
    assert archive.requests(path, "GET")[-1].status == 200  # the server sent the whole object; none of it was read


def test_an_object_replaced_between_segments_fails_the_file(archive: FixtureServer, client: CcNewsClient) -> None:
    path = FILES["segments.warc.gz"]
    reader = SegmentReader(client, path, client.head(path), limits=ReaderLimits(segment_docs=4))
    first = reader.next_segment()
    assert first is not None
    for _ in first:
        first.admitted()
    archive.put(path, (FIXTURES / "warc" / "mixed.warc.gz").read_bytes())  # a new object, a new ETag
    second = reader.next_segment()
    assert second is not None
    with pytest.raises(ObjectChangedError):
        list(second)


def test_an_oversize_payload_is_skipped_and_counted(client: CcNewsClient, no_disk_writes: list[str]) -> None:
    path = FILES["oversize.warc.gz"]
    records, _ = _read_all(SegmentReader(client, path, client.head(path)))
    manifest = [r for r in _manifest("oversize.warc.gz") if r["type"] == "response"]
    assert [r.target_uri for r in records] == [manifest[0]["target_uri"], manifest[2]["target_uri"]]
    assert [hashlib.sha256(r.payload).hexdigest() for r in records] == [
        manifest[0]["payload_sha256"],
        manifest[2]["payload_sha256"],
    ]
    reader = SegmentReader(client, path, client.head(path))
    _read_all(reader)
    assert (reader.counters.payload_too_large, reader.counters.responses) == (1, 2)
    assert no_disk_writes == []


def test_a_corrupt_member_is_skipped_to_the_next_member_boundary(client: CcNewsClient) -> None:
    path = FILES["corrupt.warc.gz"]
    reader = SegmentReader(client, path, client.head(path))
    records, segments = _read_all(reader)
    manifest = _manifest("corrupt.warc.gz")
    good = [r for r in manifest if r["type"] == "response"]
    assert [(r.offset, r.length) for r in records] == [(r["offset"], r["length"]) for r in good]
    assert reader.counters.corrupt_member == 1 and segments == 2
    assert reader.done and reader.state_reason is None and reader.resume_offset == reader.head.size_bytes


def test_a_corrupt_member_with_no_boundary_within_the_scan_ends_the_file_as_corrupt_tail(client: CcNewsClient) -> None:
    path = FILES["corrupt-tail.warc.gz"]
    reader = SegmentReader(client, path, client.head(path))
    records, _ = _read_all(reader)
    corrupt = next(r for r in _manifest("corrupt-tail.warc.gz") if r["type"] == "corrupt")
    assert len(records) == 2
    assert (reader.done, reader.state_reason, reader.resume_offset) == (True, CORRUPT_TAIL, corrupt["offset"])

    # The 1 MiB window, shrunk: the next member of corrupt.warc.gz is beyond 64 bytes, so that file ends there too.
    path = FILES["corrupt.warc.gz"]
    narrow = SegmentReader(client, path, client.head(path), limits=ReaderLimits(corrupt_scan=64))
    records, _ = _read_all(narrow)
    assert len(records) == 2 and narrow.state_reason == CORRUPT_TAIL


def test_a_file_already_at_its_end_is_done_without_a_request(archive: FixtureServer, client: CcNewsClient) -> None:
    path = FILES["mixed.warc.gz"]
    head = client.head(path)
    before = len(archive.requests(path))
    reader = SegmentReader(client, path, head, resume_offset=head.size_bytes)
    assert reader.done and reader.next_segment() is None
    assert len(archive.requests(path)) == before
    with pytest.raises(ValueError, match="outside"):
        SegmentReader(client, path, head, resume_offset=head.size_bytes + 1)


def test_only_response_records_are_captures(client: CcNewsClient) -> None:
    path = FILES["mixed.warc.gz"]
    reader = SegmentReader(client, path, client.head(path))
    records, _ = _read_all(reader)
    manifest = _manifest("mixed.warc.gz")
    assert reader.counters.records == len(manifest)  # warcinfo and request records advance the offset
    assert [(r.offset, r.target_uri) for r in records] == [
        (m["offset"], m["target_uri"]) for m in manifest if m["type"] == "response"
    ]
    assert all(r.http_status == 200 and r.warc_date for r in records)


def test_a_single_record_read_returns_one_member(archive: FixtureServer, client: CcNewsClient) -> None:
    path = FILES["mixed.warc.gz"]
    for entry in (m for m in _manifest("mixed.warc.gz") if m["type"] == "response"):
        member = read_record(client, path, entry["offset"], entry["length"])
        capture = parse_member(path, entry["offset"], member)
        assert capture is not None and hashlib.sha256(capture.payload).hexdigest() == entry["payload_sha256"]
        last = archive.requests(path, "GET")[-1]
        assert last.headers["Range"] == f"bytes={entry['offset']}-{entry['offset'] + entry['length'] - 1}"
    with pytest.raises(ValueError, match="positive length"):
        read_record(client, path, 0, 0)


def test_a_head_without_a_strong_etag_refuses_the_file(archive: FixtureServer, client: CcNewsClient) -> None:
    path = FILES["mixed.warc.gz"]
    archive.inject(path, Fault(omit=("ETag",)))
    with pytest.raises(MissingEtagError, match="no ETag") as raised:
        client.head(path)
    assert isinstance(raised.value, PermanentJobError)
    archive.put("weak.warc.gz", b"x", etag='W/"abc"')
    with pytest.raises(MissingEtagError, match="weak ETag"):
        client.head("weak.warc.gz")
    assert client.head(path).etag == archive.resource(path).etag


def test_a_segment_answered_with_another_status_is_retried_by_the_queue(
    archive: FixtureServer, client: CcNewsClient
) -> None:
    path = FILES["segments.warc.gz"]
    reader = SegmentReader(client, path, client.head(path))
    archive.inject(path, Fault(status=403))
    segment = reader.next_segment()
    assert segment is not None
    with pytest.raises(UnexpectedResponseError, match="403") as raised:
        list(segment)
    assert isinstance(raised.value, RetryableJobError) and reader.resume_offset == 0 and not reader.done


def test_a_range_read_shorter_than_asked_is_an_interrupted_read(archive: FixtureServer, client: CcNewsClient) -> None:
    path = FILES["mixed.warc.gz"]
    size = len(archive.resource(path).body)
    assert len(read_range(client, path, size - 10, size - 1)) == 10
    with pytest.raises(ReadInterruptedError, match="short range"):
        read_range(client, path, size - 10, size + 10)  # the server clamps to the object's end
