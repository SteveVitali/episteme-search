"""Metadata and named clocks (spec Part 04 §4.7, Part 02 §2.7; REQ-A1-03, REQ-A3-25, REQ-C3-10; M0.6 AC 6 and 7).

Each fixture is a synthetic page of ``extract.warc.gz`` read through M0.5's reader (``parse_member``) and turned into
an observation by S4 (``observe``) in process; the service tests run the same records through the sandbox.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from functools import cache

import pytest

from es.domain.rights import Channel, RightsSignal
from es.extract import protocol
from es.ingest.admission import Candidate, Reason, WindowBounds, first_failure
from es.ingest.signals import Kind
from es.sources.ccnews.metadata import MAX_DESCRIPTION_CHARS, MAX_TITLE_CHARS, parse_date, read_metadata
from es.sources.ccnews.observe import blurb_max_chars, observe
from es.sources.ccnews.page import parse_page
from es.sources.ccnews.records import MAX_SECTION_CHARS, Extracted, RecordInput, Skipped
from tests.support.registry import fixture_outlet
from tests.support.s4pages import s4_page
from tests.support.s4records import s4_records

CRAWL = datetime(2026, 1, 31, 23, 50, tzinfo=UTC)  # the fixtures' synthetic capture time


@cache
def extracted(key: str) -> Extracted:
    result = observe(s4_records()[key])
    assert isinstance(result, Extracted), result
    return result


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


# ---- the date rungs (REQ-A1-03, REQ-A3-25, REQ-C3-10) --------------------------------------------------------------

DATES = [
    ("date-jsonld", "2026-01-30T13:15:00Z", "metadata", "jsonld:datePublished=2026-01-30T08:15:00-05:00"),
    ("date-og", "2026-01-29T20:00:00Z", "metadata", "meta:article:published_time=2026-01-29T22:00:00+02:00"),
    ("date-itemprop", "2026-01-28T09:00:00Z", "metadata", "meta:itemprop=datePublished=2026-01-28T09:00:00Z"),
    ("date-pubdate", "2026-01-27T10:30:00Z", "metadata", "meta:pubdate=2026-01-27T10:30:00Z"),
    ("date-parsely", "2026-01-26T11:45:00Z", "metadata", "meta:parsely-pub-date=2026-01-26T11:45:00Z"),
    ("date-sailthru", "2026-01-25T12:00:00Z", "metadata", "meta:sailthru.date=2026-01-25T12:00:00Z"),
    ("date-naive", "2026-01-30T07:00:00Z", "metadata", "meta:article:published_time=2026-01-30T07:00:00"),
    ("date-only", "2026-01-24T00:00:00Z", "metadata", "jsonld:datePublished=2026-01-24"),
    ("date-future-skipped", "2026-01-30T18:00:00Z", "metadata", "meta:article:published_time=2026-01-30T18:00:00Z"),
    ("date-near-future", "2026-02-01T23:00:00Z", "metadata", "jsonld:datePublished=2026-02-01T23:00:00Z"),
    ("date-url-slash", "2026-01-23T00:00:00Z", "url", "url=/2026/01/23/"),
    ("date-url-dash", "2026-01-22T00:00:00Z", "url", "url=/2026-01-22"),
    ("date-url-compact", "2026-01-21T00:00:00Z", "url", "url=/20260121/"),
    ("date-url-future", "2026-01-31T23:50:00Z", "crawl", "crawl:warc-date"),
    ("date-none", "2026-01-31T23:50:00Z", "crawl", "crawl:warc-date"),
    ("date-backfill", "2025-10-19T15:00:00Z", "metadata", "jsonld:datePublished=2025-10-19T15:00:00Z"),
]


@pytest.mark.parametrize(("key", "published", "basis", "evidence"), DATES)
def test_each_date_source_gives_its_date_and_basis(key: str, published: str, basis: str, evidence: str) -> None:
    o = extracted(key).observation
    assert (o.published_at, o.published_at_basis, o.published_at_evidence) == (at(published), basis, evidence)
    assert o.published_at is not None and o.published_at.tzinfo is UTC  # never null, always UTC


def test_a_rung_more_than_24_hours_after_the_crawl_is_skipped_and_the_next_tried() -> None:
    skipped = extracted("date-future-skipped").observation  # JSON-LD 2026-02-02T00:00Z: 24 h 10 min after the crawl
    assert skipped.published_at_evidence.startswith("meta:article:published_time=")
    near = extracted("date-near-future").observation  # 23 h 10 min after the crawl: kept
    assert near.published_at == at("2026-02-01T23:00:00Z") > CRAWL
    url = extracted("date-url-future").observation  # a URL date in March: skipped, so the crawl date
    assert url.published_at_basis == "crawl"


def test_a_no_date_page_falls_to_the_crawl_date_and_never_reads_last_modified_or_time_elements() -> None:
    record = s4_records()["date-none"]
    assert ("Last-Modified", "Wed, 21 Jan 2026 07:28:00 GMT") in record.http_headers
    assert b'<time datetime="2026-01-20T09:00:00Z">' in record.payload
    o = extracted("date-none").observation
    assert (o.published_at, o.published_at_basis) == (CRAWL, "crawl")


def test_naive_and_date_only_values_follow_the_time_zone_rules() -> None:
    naive = extracted("date-naive").observation
    flags = [s for s in naive.page_signals if s.kind == Kind.PUBLISHED_PRECISION]
    assert Kind.PUBLISHED_PRECISION.value == "published_precision"  # §4.7: rights_signals.published_precision
    assert [(s.value, s.channel, s.observed_at) for s in flags] == [("naive", Channel.META, CRAWL)]
    date_only = extracted("date-only").observation
    assert date_only.published_at == datetime(2026, 1, 24, tzinfo=UTC)
    assert not [s for s in date_only.page_signals if s.kind == Kind.PUBLISHED_PRECISION]  # midnight UTC, not naive
    zoned = extracted("date-jsonld").observation
    assert not [s for s in zoned.page_signals if s.kind == Kind.PUBLISHED_PRECISION]


@pytest.mark.parametrize(
    ("raw", "expected", "naive"),
    [
        ("2026-01-30T08:15:00-05:00", "2026-01-30T13:15:00+00:00", False),
        ("2026-01-30T08:15:00-0500", "2026-01-30T13:15:00+00:00", False),  # an offset without its colon (ported)
        ("2026-01-30T08:15:00Z", "2026-01-30T08:15:00+00:00", False),
        ("2026-01-30T08:15:00", "2026-01-30T08:15:00+00:00", True),
        ("2026-01-30 08:15", "2026-01-30T08:15:00+00:00", True),
        ("2026-01-30", "2026-01-30T00:00:00+00:00", False),
        ("20260130", "2026-01-30T00:00:00+00:00", False),
    ],
)
def test_parse_date(raw: str, expected: str, naive: bool) -> None:
    assert parse_date(raw) == (datetime.fromisoformat(expected), naive)


@pytest.mark.parametrize(
    "raw",
    ["", "yesterday", "Jan 30 2026", "2026-13-01", "2026-01", "2026-W05-1", "2026-030", "0001-01-01T00:00:00+05:00"],
)
def test_parse_date_refuses_what_is_not_iso_8601(raw: str) -> None:
    assert parse_date(raw) is None


def test_the_crawl_clock_is_the_records_warc_date_and_a_backfill_keeps_it() -> None:
    o = extracted("date-backfill").observation
    assert o.crawled_at == at("2025-10-20T06:00:00Z") == at(s4_records()["date-backfill"].warc_date)
    assert extracted("date-jsonld").observation.crawled_at == CRAWL


def test_modified_at_reads_its_own_rungs_and_may_be_null() -> None:
    assert extracted("date-jsonld").observation.modified_at == at("2026-01-30T15:00:00Z")
    assert extracted("date-og").observation.modified_at is None


# ---- admission reads the window date (REQ-A1-03) --------------------------------------------------------------------

NOW = datetime(2026, 2, 1, 0, 20, tzinfo=UTC)
LOADED = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("key", "domain", "days", "expected"),
    [
        ("date-backfill", "gazette.example", 90, Reason.STALE),  # published 105 days before now
        ("date-backfill", "gazette.example", 60, Reason.STALE),
        ("date-backfill-recent", "tribune.test", 90, None),  # 74 days: inside 90
        ("date-backfill-recent", "tribune.test", 60, Reason.STALE),  # outside 60
        ("date-jsonld", "gazette.example", 60, None),
    ],
)
def test_admission_uses_the_window_date_at_window_days_90_and_60(
    key: str, domain: str, days: int, expected: Reason | None
) -> None:
    o = extracted(key).observation
    assert o.published_at is not None
    candidate = Candidate(o, fixture_outlet(domain, LOADED), o.published_at)
    assert first_failure(candidate, WindowBounds(NOW, timedelta(days=days))) is expected


# ---- the other fields (REQ-C3-10; §2.7) -----------------------------------------------------------------------------


def test_jsonld_fields_win_with_their_limits() -> None:
    o = extracted("fields-jsonld").observation
    assert o.title.startswith("Council approves the footbridge plan") and len(o.title) == MAX_TITLE_CHARS
    # names only: the e-mail, the URL and the digits-only values are dropped; at most ten names
    assert o.authors == ("Avery Quill", "Rowan Ember", *(f"Reporter Number {n}" for n in range(1, 9)))
    assert o.section == "local-news-notes"  # the first articleSection, as a lower-case slug
    assert o.description is not None and len(o.description) <= MAX_DESCRIPTION_CHARS
    assert s4_page("fields-jsonld").description not in o.description  # the description meta lost to JSON-LD
    assert o.language == "en"  # inLanguage en-US, after <html lang="en">
    assert o.canonical_url == "https://gazette.example/news/fields-jsonld?ref=canonical"


def test_the_jsonld_description_is_cut_at_a_word() -> None:
    o = extracted("fields-jsonld").observation
    assert o.description is not None
    record = s4_records()["fields-jsonld"].payload.decode()
    full = record.split('"description": "', 1)[1].split('"', 1)[0]
    assert len(full) > MAX_DESCRIPTION_CHARS and full.startswith(o.description)
    assert full[len(o.description)] == " "  # the cut falls between words


def test_opengraph_fields_and_a_filtered_byline_source_falls_through() -> None:
    o = extracted("fields-og").observation
    assert o.title == "Harbor plan wins approval"
    assert o.authors == ("Avery Quill",)  # article:author is a URL, dropped; the author meta follows
    assert o.section == "town-hall"
    assert o.description == "The harbor plan won approval on Tuesday evening."


def test_a_title_suffix_equal_to_the_site_name_is_stripped() -> None:
    assert extracted("fields-title-suffix").observation.title == "Pool hours extended"


def test_no_title_is_parse_fail() -> None:
    assert observe(s4_records()["fields-no-title"]) == Skipped("parse_fail", s4_records()["fields-no-title"].offset)


def test_the_description_is_never_taken_from_the_body() -> None:
    o = extracted("fields-no-description").observation
    assert o.description is None and o.body_text


def test_an_author_over_100_characters_is_dropped() -> None:
    assert extracted("fields-long-author").observation.authors == ("Rowan Ember",)


@pytest.mark.parametrize(
    ("key", "expected"),
    [("snippet-nosnippet", 0), ("snippet-max", 20), ("snippet-unlimited", None), ("snippet-named-bot", None)],
)
def test_blurb_max_chars_from_the_snippet_directives(key: str, expected: int | None) -> None:
    """nosnippet → 0; the most restrictive max-snippet of meta robots and X-Robots-Tag; -1 → no limit; a named bot's
    directive is recorded only."""
    assert extracted(key).observation.snippet_directive == expected


# ---- pages at the edges of the worker's bounds (the review of M0.6; ADR-007) ---------------------------------------


def _page(head: str, body: str = "<article><p>Short text.</p></article>") -> str:
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8">{head}</head><body>{body}</body></html>'


def _record(html: str) -> RecordInput:
    payload = html.encode()
    return dataclasses.replace(s4_records()["date-og"], payload=payload, length=len(payload))


def test_a_date_out_of_range_once_converted_falls_to_the_next_rung() -> None:
    ld = json.dumps({"@type": "NewsArticle", "datePublished": "0001-01-01T00:00:00+05:00"})
    head = (
        f'<title>Edge</title><script type="application/ld+json">{ld}</script>'
        '<meta property="article:published_time" content="2026-01-29T10:00:00Z">'
    )
    page = parse_page(_page(head))
    assert page is not None
    published = read_metadata(page, "https://gazette.example/news/edge", CRAWL).published
    assert (published.at, published.evidence) == (
        at("2026-01-29T10:00:00Z"),
        "meta:article:published_time=2026-01-29T10:00:00Z",
    )


def test_a_long_section_is_cut_to_its_bound_and_a_large_max_snippet_to_a_smallint() -> None:
    head = f'<title>Edge</title><meta property="article:section" content="{"Harbor news " * 40}">'
    o = observe(_record(_page(head)))
    assert isinstance(o, Extracted) and o.observation.section is not None
    assert len(o.observation.section) <= MAX_SECTION_CHARS and not o.observation.section.endswith("-")
    signal = RightsSignal(Kind.ROBOTS, "max-snippet:50000", Channel.META, CRAWL)
    assert blurb_max_chars([signal]) == 32767  # any limit at or above it allows every blurb


def test_a_lone_surrogate_in_the_page_is_replaced_and_the_result_encodes() -> None:
    ld = '{"@type": "NewsArticle", "headline": "Ferry \\ud800 dock"}'  # JSON's escape for a lone surrogate
    head = f'<title>Edge</title><script type="application/ld+json">{ld}</script>'
    o = observe(_record(_page(head)))
    assert isinstance(o, Extracted) and o.observation.title == "Ferry \ufffd dock"
    protocol.json_bytes(protocol.encode_result(o))  # no UnicodeEncodeError


def test_a_page_without_a_body_is_observed_without_running_the_guard() -> None:
    o = observe(_record(_page("<title>Video only</title>", body="")))
    assert isinstance(o, Extracted)
    assert o.observation.body_text is None and not o.guard_failed
    assert not [s for s in o.observation.page_signals if s.kind == Kind.EXTRACTION_GUARD]
