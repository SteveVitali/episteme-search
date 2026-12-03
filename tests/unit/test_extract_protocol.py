"""The worker-to-``extract`` protocol (spec Part 04 §4.6 "Sandbox": "the worker trusts nothing in an ``Observation``
beyond its types and bounds"; REQ-C3-09; ADR-007)."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from copy import deepcopy
from functools import cache
from typing import Any

import pytest

from es.extract import protocol
from es.extract.client import ExtractClient, ExtractUnavailable
from es.sources.ccnews.observe import observe
from es.sources.ccnews.records import Extracted, RecordInput, Skipped
from tests.support.s4records import s4_records

VID = "trafilatura-2.0.0/default-v1"


@cache
def good() -> tuple[RecordInput, dict[str, Any]]:
    record = s4_records()["rights-tdm"]
    result = observe(record)
    assert isinstance(result, Extracted)
    return record, protocol.encode_result(result)


def test_frames_round_trip_and_refuse_over_their_limit() -> None:
    stream = io.BytesIO()
    protocol.write_frame(stream, b"abc")
    protocol.write_json(stream, {"v": 1})
    stream.seek(0)
    assert protocol.read_frame(stream, 3) == b"abc"
    assert protocol.read_json(stream) == {"v": 1}
    with pytest.raises(EOFError):
        protocol.read_frame(stream, 10)
    big = io.BytesIO()
    protocol.write_frame(big, b"x" * 11)
    big.seek(0)
    with pytest.raises(protocol.ProtocolError, match="over the 10-byte limit"):
        protocol.read_frame(big, 10)
    truncated = io.BytesIO(b"\x00\x00\x00\x05ab")
    with pytest.raises(EOFError):
        protocol.read_frame(truncated, 10)


def test_a_frame_nested_past_the_parser_is_a_protocol_error() -> None:
    stream = io.BytesIO()
    protocol.write_frame(stream, b"[" * 100_000 + b"]" * 100_000)
    stream.seek(0)
    with pytest.raises(protocol.ProtocolError):
        protocol.read_json(stream)


def test_a_record_header_round_trips() -> None:
    record = s4_records()["snippet-max"]
    header = json.loads(json.dumps(protocol.record_header(record)))
    assert protocol.record_input(header, record.payload) == record


def test_a_good_result_decodes_to_the_same_observation() -> None:
    record, encoded = good()
    decoded = protocol.decode_result(json.loads(json.dumps(encoded)), record, VID)
    want = observe(record)
    assert isinstance(decoded, Extracted) and isinstance(want, Extracted)
    assert (decoded.observation, decoded.guard_failed, decoded.extraction_vid) == (
        want.observation,
        want.guard_failed,
        want.extraction_vid,
    )
    assert decoded.observation.page_signals  # the signals crossed with their channels and times


def _mutate(path: list[Any], value: Any) -> Callable[[dict[str, Any]], None]:
    def apply(result: dict[str, Any]) -> None:
        target = result
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return apply


def _replace(result: dict[str, Any], value: dict[str, Any]) -> None:
    result.clear()
    result.update(value)


OUT_OF_BOUNDS: dict[str, Callable[[dict[str, Any]], None]] = {
    "a title over 300 characters": _mutate(["ok", "title"], "t" * 301),
    "an empty title": _mutate(["ok", "title"], " "),
    "eleven authors": _mutate(["ok", "authors"], [f"Name {i}" for i in range(11)]),
    "an author over 100 characters": _mutate(["ok", "authors"], ["a" * 101]),
    "a description over 300 characters": _mutate(["ok", "description"], "d" * 301),
    "a section that is not a slug": _mutate(["ok", "section"], "Local News"),
    "an unknown date basis": _mutate(["ok", "published_at_basis"], "byline"),
    "a naive published_at": _mutate(["ok", "published_at"], "2026-01-30T07:00:00"),
    "an unknown access": _mutate(["ok", "access"], "maybe"),
    "a negative snippet": _mutate(["ok", "snippet_directive"], -1),
    "a snippet over smallint": _mutate(["ok", "snippet_directive"], 40000),
    "a boolean as an int": _mutate(["ok", "snippet_directive"], True),
    "an unknown signal kind": _mutate(["ok", "page_signals"], [["robotz", "noai", "meta", "2026-01-31T23:50:00Z"]]),
    "an unknown channel": _mutate(["ok", "page_signals"], [["robots", "noai", "smoke", "2026-01-31T23:50:00Z"]]),
    "an observation of another record": _mutate(["ok", "origin"], [1, ["other.warc.gz", 0], 0]),
    "another adapter": _mutate(["ok", "origin", 0], 2),
    "another URL": _mutate(["ok", "fetched_url"], "https://elsewhere.example/a"),
    "another crawl time": _mutate(["ok", "crawled_at"], "2026-01-01T00:00:00Z"),
    "another extraction_vid": _mutate(["extraction_vid"], "trafilatura-2.4.0/default-v1"),
    "a missing field": lambda r: r["ok"].pop("host"),
    "a string guard flag": _mutate(["guard_failed"], "false"),
    "a registry-channel signal": _mutate(
        ["ok", "page_signals"], [["robots", "noai", "registry", "2026-01-31T23:50:00Z"]]
    ),
    "an adapter's kind": _mutate(
        ["ok", "page_signals"], [["adapter_rights", "ai_input=deny", "meta", "2026-01-31T23:50:00Z"]]
    ),
    "a signal observed at another time": _mutate(
        ["ok", "page_signals"], [["robots", "noai", "meta", "2026-01-01T00:00:00Z"]]
    ),
    "another host": _mutate(["ok", "host"], "elsewhere.example"),
    "a date more than 24 h after the crawl": _mutate(["ok", "published_at"], "2026-02-02T00:00:00Z"),
    "a crawl basis with another date": lambda r: r["ok"].update(
        published_at_basis="crawl", published_at="2026-01-30T00:00:00Z"
    ),
    "a wire marker without its signal": _mutate(["ok", "wire_markers"], ["Associated Press:byline"]),
    "a time out of range once converted": _mutate(["ok", "published_at"], "0001-01-01T00:00:00+05:00"),
    "a skip of another offset": lambda r: _replace(r, {"skipped": "parse_fail", "offset": 1}),
    "an unknown skip": lambda r: _replace(r, {"skipped": "lost", "offset": good()[0].offset}),
}


@pytest.mark.parametrize("case", sorted(OUT_OF_BOUNDS))
def test_a_result_outside_its_types_and_bounds_is_refused(case: str) -> None:
    record, encoded = good()
    result = deepcopy(encoded)
    OUT_OF_BOUNDS[case](result)
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_result(result, record, VID)


def test_skips_decode() -> None:
    record, _ = good()
    for reason in ("parse_fail", "extract_error"):
        assert protocol.decode_result({"skipped": reason, "offset": record.offset}, record, VID) == Skipped(
            reason, record.offset
        )


def test_the_client_counts_a_refused_result_as_that_records_extract_error() -> None:
    record, encoded = good()
    bad = deepcopy(encoded)
    bad["ok"]["title"] = "t" * 301
    client = ExtractClient()
    batch = client._decode({"extraction_vid": VID, "results": [encoded, bad]}, [record, record])
    assert isinstance(batch.results[0], Extracted)
    assert batch.results[1] == Skipped("extract_error", record.offset)
    assert batch.counters["extract_error"] == 1


@pytest.mark.parametrize(
    "response",
    [
        {"v": 1, "error": "a batch over its payload bound"},
        {"extraction_vid": VID, "results": []},  # another number of results
        {"results": [None]},  # no vid
    ],
)
def test_a_response_outside_the_protocol_fails_the_batch(response: dict[str, Any]) -> None:
    record, _ = good()
    with pytest.raises(ExtractUnavailable):
        ExtractClient()._decode(response, [record])


def test_the_client_refuses_a_batch_over_its_bounds_before_sending() -> None:
    record, _ = good()
    client = ExtractClient()
    with pytest.raises(ValueError, match="empty"):
        client.extract([])
    with pytest.raises(ValueError, match="more than"):
        client.extract([record] * (protocol.MAX_BATCH_RECORDS + 1))
