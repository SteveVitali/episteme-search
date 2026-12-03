"""S3, the pre-filter (spec Part 04 §4.5; REQ-A1-02, REQ-C3-04; M0.5 AC 4): on the mixed synthetic WARC, only
allowlisted captures reach the extractor, and each outcome is counted per file."""

from __future__ import annotations

import json
from collections import Counter

import lxml.etree
import lxml.html
import pytest

from es.registry.hosts import PrefilterOutcome
from es.sources.ccnews.client import CcNewsClient
from es.sources.ccnews.prefilter import Prefilter, captures, record_host
from es.sources.ccnews.reader import CaptureRecord, ReaderLimits, SegmentReader
from tests.fakes.extract import RecordingExtractor
from tests.support.registry import fixture_matcher
from tests.support.warcgen import FILES, FIXTURES, MANIFEST

MIXED = FILES["mixed.warc.gz"]


def _manifest_responses() -> list[dict[str, str]]:
    records = json.loads((FIXTURES / MANIFEST).read_text())["files"]["warc/mixed.warc.gz"]["records"]
    return [r for r in records if r["type"] == "response"]


def _no_html_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("HTML was parsed before or during the pre-filter")

    # lxml is the HTML parser of the product's stack (trafilatura parses through it).
    for module, name in ((lxml.html, "fromstring"), (lxml.html, "document_fromstring"), (lxml.etree, "fromstring"),
                         (lxml.etree, "HTML"), (lxml.html, "HTMLParser"), (lxml.etree, "HTMLParser")):  # fmt: skip
        monkeypatch.setattr(module, name, refuse)


def test_the_extractor_is_called_exactly_the_allowlisted_count_and_never_for_another_domain(
    client: CcNewsClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_html_parse(monkeypatch)
    expected = Counter(r["prefilter"] for r in _manifest_responses())
    assert expected == {"allowlisted": 7, "denylisted": 2, "crawl_blocked": 1, "unlisted": 2}  # the mixed fixture

    extractor = RecordingExtractor()
    prefilter = Prefilter(fixture_matcher())
    reader = SegmentReader(client, MIXED, client.head(MIXED), limits=ReaderLimits(segment_docs=4))
    observed = []
    while (segment := reader.next_segment()) is not None:
        for _record, _row, observation in captures(segment, prefilter, extractor):
            observed.append(observation)
            segment.admitted()

    assert len(extractor.calls) == expected["allowlisted"] == len(observed)
    allowlisted_hosts = {r["host"] for r in _manifest_responses() if r["prefilter"] == "allowlisted"}
    refused_hosts = {r["host"] for r in _manifest_responses() if r["prefilter"] != "allowlisted"}
    assert {record_host(c) for c in extractor.calls} == allowlisted_hosts
    assert not {record_host(c) for c in extractor.calls} & refused_hosts
    assert prefilter.counters() == {outcome.value: expected[outcome.value] for outcome in PrefilterOutcome}


def test_the_three_step_host_match_admits_www_and_subdomains_of_listed_outlets() -> None:
    prefilter = Prefilter(fixture_matcher())

    def outcome(uri: str) -> PrefilterOutcome:
        record = CaptureRecord("p", 0, 1, "", uri, "", 200, (), b"")
        return prefilter.classify(record)[0]

    assert outcome("https://gazette.example/a") is PrefilterOutcome.ALLOWLISTED  # exact
    assert outcome("https://www.gazette.example/a") is PrefilterOutcome.ALLOWLISTED  # without www.
    assert outcome("https://news.tribune.test/a") is PrefilterOutcome.ALLOWLISTED  # registrable domain
    assert outcome("https://GAZETTE.example./a") is PrefilterOutcome.ALLOWLISTED  # case and a trailing dot
    assert outcome("https://gazette.example.evil.test/a") is PrefilterOutcome.UNLISTED
    assert outcome("not a url") is PrefilterOutcome.UNLISTED
    assert outcome("https://[::1/") is PrefilterOutcome.UNLISTED  # unparsable: no host


def test_no_ledger_of_unlisted_domains_is_kept(client: CcNewsClient) -> None:
    prefilter = Prefilter(fixture_matcher())
    reader = SegmentReader(client, MIXED, client.head(MIXED))
    while (segment := reader.next_segment()) is not None:
        list(captures(segment, prefilter, RecordingExtractor()))
    unlisted = {r["host"] for r in _manifest_responses() if r["prefilter"] == "unlisted"}
    state = repr(vars(prefilter)) + repr(prefilter.counters())
    assert prefilter.counts[PrefilterOutcome.UNLISTED] == 2
    assert not any(host in state for host in unlisted)
