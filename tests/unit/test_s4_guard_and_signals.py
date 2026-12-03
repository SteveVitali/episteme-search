"""The content-quality guard and the detector feed (spec Part 04 §4.6, §4.10; REQ-C3-08; M0.6 AC 5 and 8).

Guard cases are the ported ``ContentQualityGuard`` rule on synthetic pages; detector cases check that S4 fills
``page_signals``, ``wire_markers`` and ``access`` with exactly what M0.4's detectors and parsers return for the same
inputs, authored here from the page rather than read back from S4's own parse.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import cache

import pytest

from es.domain.rights import Channel, ContentClass, RightsSignal, TeaserReason
from es.ingest.detect import AccessInputs, WireInputs, access_signal, detect_access, detect_wire, wire_signal
from es.ingest.rights import resolve
from es.ingest.signals import Kind, header_signals, meta_signals
from es.sources.ccnews import guard
from es.sources.ccnews.observe import observe
from es.sources.ccnews.page import ParsedPage, parse_page
from es.sources.ccnews.records import Extracted
from tests.support.registry import fixture_outlet
from tests.support.s4records import s4_records

CRAWL = datetime(2026, 1, 31, 23, 50, tzinfo=UTC)
LOADED = datetime(2026, 1, 1, tzinfo=UTC)


@cache
def extracted(key: str) -> Extracted:
    result = observe(s4_records()[key])
    assert isinstance(result, Extracted), result
    return result


# ---- the guard (REQ-C3-08) ------------------------------------------------------------------------------------------


def test_a_menu_only_video_page_fails_the_guard_and_is_teaser_only_by_extraction() -> None:
    result = extracted("guard-menu-video")
    assert result.guard_failed
    o = result.observation
    assert RightsSignal(Kind.EXTRACTION_GUARD, "failed", Channel.DOM, CRAWL) in o.page_signals
    record = resolve(fixture_outlet("gazette.example", LOADED), o.page_signals, rights_vid=1)
    assert (record.content_class, record.teaser_reason) == (ContentClass.TEASER_ONLY, TeaserReason.EXTRACTION)


def test_an_article_passes_the_guard() -> None:
    result = extracted("guard-article")
    assert not result.guard_failed
    assert not [s for s in result.observation.page_signals if s.kind == Kind.EXTRACTION_GUARD]
    page = parse_page(s4_records()["guard-article"].payload)
    assert page is not None and result.observation.body_text is not None
    verdict = guard.check(result.observation.body_text, page, result.observation.description)
    assert verdict.passes and [c.passed for c in verdict.checks] == [True, True, True]


def test_a_check_without_input_neither_passes_nor_fails() -> None:
    result = extracted("fields-no-description")
    page = parse_page(s4_records()["fields-no-description"].payload)
    assert page is not None and result.observation.body_text is not None
    verdict = guard.check(result.observation.body_text, page, None)
    lede = verdict.checks[0]
    assert (lede.name, lede.passed) == ("lede_agreement", None)
    assert verdict.passes and not result.guard_failed  # the other two checks pass and decide


def _page(body: str, head: str = "") -> ParsedPage:
    page = parse_page(f"<html><head>{head}</head><body>{body}</body></html>")
    assert page is not None
    return page


def test_lede_agreement_measures_the_descriptions_4_grams_in_the_first_1000_characters() -> None:
    lede = "The harbor authority opened a new ferry dock on Saturday."
    body = lede + " " + "Filler words follow here. " * 60
    assert guard.check(body, _page("<p>x</p>"), lede).checks[0].passed is True
    late = "Filler words follow here. " * 60 + lede  # the same sentence after the first 1,000 characters
    assert guard.check(late, _page("<p>x</p>"), lede).checks[0].passed is False


def test_link_density_counts_paragraphs_that_are_one_links_whole_text() -> None:
    links = "".join(f'<a href="/{i}">Section {i} stories</a>' for i in range(5))
    body = "\n".join(f"Section {i} stories" for i in range(5)) + "\n" + "Real reporting sentence. " * 4
    check = guard.check(body, _page(links), None).checks[1]
    assert check.name == "link_density" and check.value > 0.3 and check.passed is False
    prose = "Section 1 stories are a phrase inside prose, not a whole paragraph.\n" + "More words. " * 10
    assert guard.check(prose, _page(links), None).checks[1].passed is True


def test_boilerplate_counts_outermost_containers_of_80_characters_copied_into_the_body() -> None:
    copied = "Read more about the harbor festival and the summer schedule in our related coverage section today."
    body = "Short story text. " * 3 + "\n" + copied
    related = f'<aside class="related-stories"><div class="sidebar-inner"><p>{copied}</p></div></aside>'
    check = guard.check(body, _page(related), None).checks[2]
    assert check.name == "boilerplate_containers" and check.passed is False
    assert check.value == pytest.approx(len(copied.lower()) / len(body))  # counted once, from the outermost box
    not_a_box = f'<div class="has-sidebar commentary shareable"><p>{copied}</p></div>'  # no whole-token match
    assert guard.check(body, _page(not_a_box), None).checks[2].passed is True


def test_the_verdict_rule() -> None:
    check = guard.QualityCheck
    assert guard.QualityVerdict((check("a", 0, True), check("b", 0, None))).passes
    assert not guard.QualityVerdict((check("a", 0, True), check("b", 0, False))).passes
    assert not guard.QualityVerdict((check("a", 0, None),)).passes  # nothing evaluated: neither passes
    assert not guard.QualityVerdict((check("a", 0, None),)).failed  # … nor fails


# ---- the detector feed (§4.10; ADR-005's boundary) ------------------------------------------------------------------

BODY_LEAD = "ELM HARBOR (AP) — The harbor authority opened its new ferry dock on Saturday morning."
WIRE = {
    "wire-jsonld": WireInputs(providers=("Associated Press",)),
    "wire-byline": WireInputs(bylines=("By Reuters",)),
    "wire-dateline": WireInputs(lead=BODY_LEAD),
    "wire-footer": WireInputs(footer="Copyright 2026 The Associated Press. All rights reserved."),
}
ACCESS = {
    "access-jsonld": AccessInputs(accessible_for_free=False),
    "access-haspart": AccessInputs(accessible_for_free=True, paywalled_part=True),
    "access-paywall": AccessInputs(dom_attributes=("paywall-banner",)),
    "access-metered": AccessInputs(visible_text="You have 2 free articles remaining this month."),
    "access-registration": AccessInputs(dom_attributes=("regwall",)),
}
PAGE_SIGNALS = {
    "rights-noai-meta": meta_signals([("robots", "noai, noimageai")], CRAWL),
    "rights-noai-header": header_signals([("X-Robots-Tag", "noai")], CRAWL),
    "rights-signal-header": header_signals([("Content-Signal", "search=yes, ai-input=no")], CRAWL),
    "rights-signal-meta": meta_signals([("content-signal", "ai-train=no")], CRAWL),
    "rights-tdm": [
        *header_signals([("tdm-policy", "https://gazette.example/tdm-policy.json")], CRAWL),
        *meta_signals([("tdm-reservation", "1")], CRAWL),
    ],
    "snippet-named-bot": meta_signals([("googlebot", "nosnippet")], CRAWL),
}


@pytest.mark.parametrize("key", sorted(WIRE))
def test_wire_markers_and_signal_are_what_the_detector_returns(key: str) -> None:
    decision = detect_wire(WIRE[key])
    assert decision is not None
    o = extracted(key).observation
    assert o.wire_markers == (f"{decision.agency}:{decision.basis}",)
    assert [s for s in o.page_signals if s.kind == Kind.WIRE] == [wire_signal(decision, CRAWL)]
    assert o.access == "free"


@pytest.mark.parametrize("key", sorted(ACCESS))
def test_access_and_its_signal_are_what_the_detector_returns(key: str) -> None:
    decision = detect_access(ACCESS[key])
    o = extracted(key).observation
    assert o.access == decision.access != "free"
    assert [s for s in o.page_signals if s.kind == Kind.ACCESS] == [access_signal(decision, CRAWL)]
    assert o.wire_markers == ()


@pytest.mark.parametrize("key", sorted(PAGE_SIGNALS))
def test_page_signals_are_what_the_parsers_return_with_channel_and_time(key: str) -> None:
    o = extracted(key).observation
    assert sorted(o.page_signals, key=repr) == sorted(PAGE_SIGNALS[key], key=repr)
    assert all(s.observed_at == CRAWL for s in o.page_signals)


def test_a_plain_page_has_no_signal_and_free_access() -> None:
    o = extracted("guard-article").observation
    assert (o.page_signals, o.wire_markers, o.access) == ((), (), "free")


def test_every_signal_is_observed_at_the_records_warc_date() -> None:
    for key in [*WIRE, *ACCESS, *PAGE_SIGNALS, "guard-menu-video", "date-naive"]:
        assert all(s.observed_at == CRAWL for s in extracted(key).observation.page_signals), key
