"""A broken read resumed against the fixture server (M3.4b; ADR-049; spec Part 04 §4.4; REQ-C3-03): a segment's
captures, offsets and counters are those of an unbroken read, its responses never overlap, and the digest check still
decides what the locator tool keeps. The body itself is tested in ``tests/unit/test_ranged_body.py``."""

from __future__ import annotations

import gc
import json
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from warcio.exceptions import ArchiveLoadFailed

from es.clock import FakeClock
from es.ops.copy_cache import CopyCache
from es.sources.ccnews.adapter import CcNewsSource, unit_of
from es.sources.ccnews.client import CcNewsClient, FileHead, TokenBucket
from es.sources.ccnews.locator import LocatorEntry, LocatorMismatchError, materialize
from es.sources.ccnews.reader import (
    CaptureRecord,
    ObjectChangedError,
    ReaderLimits,
    ReadInterruptedError,
    SegmentReader,
)
from es.sources.port import Checkpoint
from tests.pipeline.conftest import POLL_AT, Sleeps, make_client
from tests.pipeline.test_reader import _key, no_disk_writes  # noqa: F401 -- the fixture
from tests.support.fixture_server import Fault, FixtureServer
from tests.support.pipeline import in_process_extract
from tests.support.registry import fixture_matcher
from tests.support.warcgen import FILES, FIXTURES, MANIFEST, S4_FILES

SEGMENTS = FILES["segments.warc.gz"]
EXTRACT = S4_FILES["extract.warc.gz"]
LONG = (FIXTURES / "warc" / "extract.warc.gz").read_bytes()  # 42 KB: warcio reads ahead in blocks of 16 KiB


@pytest.fixture
def replace(archive: FixtureServer, test_clock: FakeClock, sleeps: Sleeps) -> Iterator[Callable[..., CcNewsClient]]:
    """A client whose first backoff wait replaces the object at ``path``: after the break, before the rest is asked
    for."""
    clients: list[CcNewsClient] = []

    def build(path: str, body: bytes, etag: str | None = None) -> CcNewsClient:
        def wait(seconds: float) -> None:
            if archive.resource(path).body != body:
                archive.put(path, body, etag=etag)
            sleeps(seconds)

        client = make_client(archive, test_clock, sleeps)
        client._sleep = wait
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.close()


def _segments(reader: SegmentReader) -> tuple[list[tuple[int, int, str, str]], list[tuple[int, int, bool]]]:
    """Every capture's key, and each segment's (start, resume_offset, eof)."""
    keys, bounds = [], []
    while (segment := reader.next_segment()) is not None:
        for record in segment:
            keys.append(_key(record))
            segment.admitted()
        bounds.append((segment.start, segment.resume_offset, segment.eof))
    return keys, bounds


def test_a_segment_broken_twice_reads_as_an_unbroken_one(
    archive: FixtureServer,
    client: CcNewsClient,
    no_disk_writes: list[str],  # noqa: F811
) -> None:
    head, limits = client.head(SEGMENTS), ReaderLimits(segment_docs=5)
    unbroken = SegmentReader(client, SEGMENTS, head, limits=limits)
    expected = _segments(unbroken)
    assert len(expected[1]) == 3
    before = len(archive.requests(SEGMENTS, "GET"))
    # The first segment breaks inside a record (bytes 1,211 to 2,054), again inside a later one, and is answered 503.
    archive.inject(SEGMENTS, Fault(kill_after=1500), Fault(status=503), Fault(kill_after=1600))
    broken = SegmentReader(client, SEGMENTS, head, limits=limits)
    assert _segments(broken) == expected
    assert broken.counters == unbroken.counters and broken.resume_offset == unbroken.resume_offset == head.size_bytes
    asked = [(r.headers["Range"], r.headers["If-Range"]) for r in archive.requests(SEGMENTS, "GET")[before:]]
    first = [
        ("bytes=0-", head.etag),
        ("bytes=1500-", head.etag),
        ("bytes=1500-", head.etag),
        ("bytes=3100-", head.etag),
    ]
    assert asked == first + [(f"bytes={start}-", head.etag) for start, _, _ in expected[1][1:]]
    assert no_disk_writes == []


@pytest.mark.parametrize(
    "head_of_file",
    [b"", (FIXTURES / "warc" / "corrupt.warc.gz").read_bytes()],
    ids=["the segment ends at its bound", "the segment meets a corrupt member"],
)
def test_a_resumed_segments_response_is_closed_before_the_next_request(
    archive: FixtureServer, client: CcNewsClient, head_of_file: bytes
) -> None:
    """Closed by the body, not by garbage collection: warcio's iterator holds a reference cycle. The file is longer
    than warcio's block, so the response still has bytes to give when the segment ends."""
    archive.put(EXTRACT, head_of_file + LONG)
    head, limits = client.head(EXTRACT), ReaderLimits(segment_docs=4)
    unbroken = SegmentReader(client, EXTRACT, head, limits=limits)
    expected = _segments(unbroken)
    assert unbroken.counters.corrupt_member == (1 if head_of_file else 0)
    responses: list[httpx.Response] = []
    overlaps: list[str] = []

    def sent(request: httpx.Request) -> None:
        if not all(r.is_closed for r in responses):
            overlaps.append(request.headers["Range"])

    client.http.event_hooks = {"request": [sent], "response": [responses.append]}
    archive.inject(EXTRACT, Fault(kill_after=700), Fault(kill_after=900))
    gc.disable()
    try:
        assert _segments(SegmentReader(client, EXTRACT, head, limits=limits)) == expected
    finally:
        gc.enable()
    assert len(responses) > len(expected[1]) and overlaps == [] and all(r.is_closed for r in responses)


def test_a_consumer_that_stops_early_closes_the_resumed_response(archive: FixtureServer, client: CcNewsClient) -> None:
    archive.put(EXTRACT, LONG)
    head = client.head(EXTRACT)
    responses: list[httpx.Response] = []
    client.http.event_hooks = {"response": [responses.append]}
    archive.inject(EXTRACT, Fault(kill_after=700))
    segment = SegmentReader(client, EXTRACT, head).next_segment()
    assert segment is not None
    records = iter(segment)
    next(records)
    assert [r.is_closed for r in responses] == [True, False]
    records.close()  # type: ignore[attr-defined]
    assert responses[1].is_closed


def test_a_segment_whose_tries_are_spent_resumes_from_its_last_finished_record(
    archive: FixtureServer, client: CcNewsClient
) -> None:
    archive.put(EXTRACT, LONG)
    head = client.head(EXTRACT)
    expected, _ = _segments(SegmentReader(client, EXTRACT, head))
    archive.inject(EXTRACT, Fault(kill_after=30_000), *[Fault(kill_after=0)] * 7)
    segment = SegmentReader(client, EXTRACT, head).next_segment()
    assert segment is not None
    read: list[CaptureRecord] = []
    with pytest.raises(ReadInterruptedError, match="8 tries"):
        read.extend(segment)
    assert 0 < segment.resume_offset == read[-1].end < 30_000 and not segment.eof
    rest, _ = _segments(SegmentReader(client, EXTRACT, head, resume_offset=segment.resume_offset))
    assert [_key(r) for r in read] + rest == expected


@pytest.mark.parametrize("cuts", [(20_000,), (10_000, 15_000)], ids=["at the clamp", "past the clamp, after a resume"])
def test_a_break_at_the_end_of_a_clamped_segment_is_not_the_end_of_the_file(
    test_clock: FakeClock, sleeps: Sleeps, cuts: tuple[int, ...]
) -> None:
    """The first answer stops at byte 19,999 of a longer object. The broken stream must not pass for a clean end: that
    would cut the record there and end the file."""
    breaks = list(cuts)

    def answer(request: httpx.Request) -> httpx.Response:
        first = int(request.headers["Range"].removeprefix("bytes=").removesuffix("-"))
        last = 19_999 if first == 0 else len(LONG) - 1
        cut = breaks.pop(0)

        def body() -> Iterator[bytes]:
            yield LONG[first : first + cut]
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

        headers = {"ETag": '"long"', "Content-Range": f"bytes {first}-{last}/{len(LONG)}"}
        return httpx.Response(206, headers=headers, content=body())

    http = httpx.Client(transport=httpx.MockTransport(answer), base_url="https://data.commoncrawl.org")
    client = CcNewsClient(http, bucket=TokenBucket(clock=test_clock, sleep=sleeps), sleep=sleeps)
    reader = SegmentReader(client, EXTRACT, FileHead(len(LONG), '"long"'))
    segment = reader.next_segment()
    assert segment is not None
    read: list[CaptureRecord] = []
    with pytest.raises(ReadInterruptedError):
        read.extend(segment)
    assert breaks == [] and reader.counters.corrupt_member == 0 and not reader.done
    assert segment.resume_offset == read[-1].end <= sum(cuts)


def test_a_segment_whose_object_is_replaced_after_the_break_fails_and_commits_nothing(
    archive: FixtureServer, replace: Callable[..., CcNewsClient]
) -> None:
    client = replace(SEGMENTS, (FIXTURES / "warc" / "mixed.warc.gz").read_bytes())
    archive.inject(SEGMENTS, Fault.none(), Fault.none(), Fault(kill_after=700))  # the HEAD, segment 1, then the break
    source = CcNewsSource(client, fixture_matcher(), in_process_extract, limits=ReaderLimits(segment_docs=2), chunk=1)
    checkpoints: list[Checkpoint] = []
    with pytest.raises(ObjectChangedError):
        checkpoints.extend(item for item in source.read(unit_of(SEGMENTS)) if isinstance(item, Checkpoint))
    assert len(checkpoints) == 1 and not checkpoints[0].done  # segment 1's; none for the segment that broke


# ---- AC-6: the digest still decides --------------------------------------------------------------------------------


def _entry() -> LocatorEntry:
    records = json.loads((FIXTURES / MANIFEST).read_text())["files"]["warc/mixed.warc.gz"]["records"]
    record = next(r for r in records if r["type"] == "response")
    return LocatorEntry(FILES["mixed.warc.gz"], record["offset"], record["length"], record["payload_sha256"])


def _other_member(member: bytes) -> bytes:
    """A valid gzip member of the same length whose record has another payload of the same size."""
    record = zlib.decompress(member, wbits=31)
    cut = record.index(b"\r\n\r\n", record.index(b"\r\n\r\n") + 4) + 4  # after the WARC and the HTTP headers
    changed = record[:cut] + b"x" * (len(record) - cut - 4) + record[-4:]
    deflate = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    data = deflate.compress(changed) + deflate.flush()
    trailer = zlib.crc32(changed).to_bytes(4, "little") + len(changed).to_bytes(4, "little")
    name = b"n" * (len(member) - 10 - 1 - len(data) - len(trailer)) + b"\0"  # the header's file name pads it
    return b"\x1f\x8b\x08\x08" + bytes(6) + name + data + trailer


@pytest.mark.parametrize(
    ("kill_after", "error"),
    [(0, LocatorMismatchError), (300, (ArchiveLoadFailed, zlib.error))],
    ids=["the member still parses", "the member is broken"],
)
def test_a_continuation_of_wrong_bytes_is_never_cached(
    archive: FixtureServer,
    replace: Callable[..., CcNewsClient],
    tmp_path: Path,
    kill_after: int,
    error: type[Exception] | tuple[type[Exception], ...],
) -> None:
    """The same ``ETag`` and length over other bytes: nothing in the answers shows it, the whole-record check does."""
    entry = _entry()
    original = archive.resource(entry.path)
    end = entry.offset + entry.length
    other = _other_member(original.body[entry.offset : end])
    body = original.body[: entry.offset] + other + original.body[end:]
    assert len(body) == len(original.body) and body != original.body
    client = replace(entry.path, body, original.etag)
    archive.inject(entry.path, Fault(kill_after=kill_after))
    cache = CopyCache(tmp_path / "c", FakeClock(POLL_AT))
    with pytest.raises(error):
        materialize(client, cache, [entry])
    assert len(archive.requests(entry.path, "GET")) == 2 and cache.keys() == []
