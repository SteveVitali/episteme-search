"""P2, admission (spec Part 04 §4.5; REQ-C3-05, REQ-A1-02; M0.5 AC 5): one fixture per reason, each counted under its
first failing reason, and the language rule. The window at 90 and 60 days through ``search_window()`` is
``tests/db/test_admission_window.py``."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from es.domain.rights import Channel, RightsSignal, SuppressionEffect
from es.ingest.admission import (
    AdmissionCounters,
    Candidate,
    Reason,
    WindowBounds,
    first_failure,
    is_english,
    language_text,
)
from es.ingest.rights import ActiveSuppression
from es.ingest.signals import Kind
from tests.fakes.extract import observation
from tests.support.registry import fixture_outlet
from tests.support.warcgen import page, pages

NOW = datetime(2026, 2, 1, 0, 20, tzinfo=UTC)
BOUNDS = WindowBounds(NOW, timedelta(days=90))
LOADED = datetime(2026, 1, 1, tzinfo=UTC)
FRESH = NOW - timedelta(days=2)


def _page(key: str):  # type: ignore[no-untyped-def]
    return next(p for p in pages().values() if p.key == key)


def candidate(key: str, domain: str, *, published_at: datetime = FRESH, **changes: object) -> Candidate:
    obs = observation(_page(key))
    if changes:
        obs = replace(obs, **changes)  # type: ignore[arg-type]
    return Candidate(obs, fixture_outlet(domain, LOADED), published_at)


REMOVE = ActiveSuppression(SuppressionEffect.REMOVE, "019400000000700080000000000000a1")
AI_OFF = ActiveSuppression(SuppressionEffect.AI_OFF, "019400000000700080000000000000a2")
PAGE_SEARCH_NO = RightsSignal(Kind.CONTENT_SIGNAL, "search=no", Channel.META, LOADED)

# One fixture per reason (§4.5's table), and the admitted case.
ONE_PER_REASON: dict[Reason | None, Candidate] = {
    None: candidate("gazette-council", "gazette.example"),
    Reason.DENYLISTED: candidate("aggregator-roundup", "aggregator.example"),
    Reason.CRAWL_BLOCKED: candidate("blocked-harbor", "blocked-courier.test"),
    Reason.NOT_ENGLISH: candidate("gazette-feria-es", "gazette.example"),
    Reason.TOO_SHORT: candidate("tribune-brief", "tribune.test"),
    Reason.STALE: candidate("gazette-council", "gazette.example", published_at=NOW - timedelta(days=91)),
    Reason.SUPPRESSED: replace(candidate("tribune-subdomain-transit", "tribune.test"), suppressions=(REMOVE,)),
    Reason.INDEX_NO: candidate("index-optout-library", "index-optout.example"),
}


@pytest.mark.parametrize("reason", list(ONE_PER_REASON), ids=lambda r: r.value if r else "admitted")
def test_one_fixture_per_reason_is_counted_under_it(reason: Reason | None) -> None:
    counters = AdmissionCounters()
    admitted = counters.admit(ONE_PER_REASON[reason], BOUNDS)
    assert admitted is (reason is None)
    expected = {"admitted": int(reason is None), **{r.value: int(r is reason) for r in Reason}}
    assert counters.counters() == expected


def test_every_reason_has_a_fixture_and_the_order_is_the_tables() -> None:
    assert set(ONE_PER_REASON) - {None} == set(Reason)
    assert [r.value for r in Reason] == [
        "denylisted", "crawl_blocked", "not_english", "too_short", "stale", "suppressed", "index_no",
    ]  # fmt: skip


def test_a_document_failing_several_checks_counts_under_the_first_only() -> None:
    spanish = _page("gazette-feria-es")
    stale = NOW - timedelta(days=200)
    aggregator = fixture_outlet("aggregator.example", LOADED)
    cases = [
        # outlet before language, length and the rest
        (Candidate(observation(spanish), aggregator, stale, (REMOVE,)), Reason.DENYLISTED),
        # language before length (a short Spanish body)
        (
            candidate("gazette-feria-es", "gazette.example", body_text="El puente.", published_at=stale),
            Reason.NOT_ENGLISH,
        ),
        # length before window
        (candidate("tribune-brief", "tribune.test", published_at=stale), Reason.TOO_SHORT),
        # window before suppression
        (
            replace(candidate("gazette-council", "gazette.example", published_at=stale), suppressions=(REMOVE,)),
            Reason.STALE,
        ),
        # suppression before the index axis
        (replace(candidate("index-optout-library", "index-optout.example"), suppressions=(REMOVE,)), Reason.SUPPRESSED),
    ]
    counters = AdmissionCounters()
    for cand, reason in cases:
        assert first_failure(cand, BOUNDS) is reason
        counters.admit(cand, BOUNDS)
    assert sum(counters.counters().values()) == len(cases)


def test_the_index_axis_reads_the_page_as_well_as_the_outlet_row() -> None:
    page_optout = candidate("gazette-council", "gazette.example", page_signals=(PAGE_SEARCH_NO,))
    assert first_failure(page_optout, BOUNDS) is Reason.INDEX_NO
    ai_input_no = RightsSignal(Kind.CONTENT_SIGNAL, "search=yes, ai-input=no", Channel.HEADER, LOADED)
    assert first_failure(candidate("gazette-council", "gazette.example", page_signals=(ai_input_no,)), BOUNDS) is None
    # metadata_only outlets with ai-input=no are admitted: that is P3's matter, not P2's
    assert first_failure(candidate("gazette-council", "reserved-signal.example"), BOUNDS) is None


def test_only_a_remove_suppression_rejects() -> None:
    cand = replace(candidate("gazette-council", "gazette.example"), suppressions=(AI_OFF,))
    assert first_failure(cand, BOUNDS) is None


def test_the_window_rule_is_published_plus_window_after_now_plus_one_hour() -> None:
    edge = NOW + timedelta(hours=1) - BOUNDS.window  # published_at + window == now + 1 h: not after it
    assert first_failure(candidate("gazette-council", "gazette.example", published_at=edge), BOUNDS) is Reason.STALE
    inside = edge + timedelta(microseconds=1)
    assert first_failure(candidate("gazette-council", "gazette.example", published_at=inside), BOUNDS) is None
    sixty = WindowBounds(NOW, timedelta(days=60))
    seventy = candidate("gazette-council", "gazette.example", published_at=NOW - timedelta(days=70))
    assert (first_failure(seventy, BOUNDS), first_failure(seventy, sixty)) == (None, Reason.STALE)


# ---- the language rule ---------------------------------------------------------------------------------------------

ENGLISH = _page("gazette-council").body_text
SPANISH = _page("gazette-feria-es").body_text


def test_the_language_text_is_the_body_prefix_or_title_plus_short_body_or_title_plus_description() -> None:
    long_body = "x" * 5000
    assert language_text("T", "D", long_body) == "x" * 2000
    assert language_text("Title", "D", "short body") == "Title\nshort body"
    assert language_text("Title", "Desc", None) == "Title\nDesc"
    assert language_text("Title", None, None) == "Title"


def test_english_is_confirmed_on_the_first_two_thousand_characters() -> None:
    assert is_english(ENGLISH) and not is_english(SPANISH) and not is_english("")
    english_first = (ENGLISH * 3)[:2000] + " " + SPANISH * 5
    spanish_first = (SPANISH * 10)[:2000] + " " + ENGLISH * 5
    assert len(english_first) > 2000 and len(spanish_first) > 2000
    assert first_failure(candidate("gazette-council", "gazette.example", body_text=english_first), BOUNDS) is None
    assert (
        first_failure(candidate("gazette-council", "gazette.example", body_text=spanish_first), BOUNDS)
        is Reason.NOT_ENGLISH
    )


def test_a_null_body_is_judged_on_title_and_description_and_skips_the_length_check() -> None:
    english = page("null-body-en", "https://gazette.example/null")
    obs = replace(observation(english, use_body=False), description="The council approved repairs to the bridge.")
    cand = Candidate(obs, fixture_outlet("gazette.example", LOADED), FRESH)
    assert obs.body_text is None and first_failure(cand, BOUNDS) is None  # no length check without a body
    spanish = replace(obs, title="El puente", description="El ayuntamiento aprobó la reparación del puente viejo.")
    assert first_failure(replace(cand, observation=spanish), BOUNDS) is Reason.NOT_ENGLISH


def test_the_length_check_applies_to_every_content_class() -> None:
    short = " ".join(["word"] * 99) + "."
    assert (
        first_failure(candidate("gazette-council", "gazette.example", body_text=ENGLISH[:600] + " " + short), BOUNDS)
        is None
    )
    ninety_nine = " ".join(ENGLISH.split()[:99])
    assert (
        first_failure(candidate("gazette-council", "gazette.example", body_text=ninety_nine), BOUNDS)
        is Reason.TOO_SHORT
    )
    hundred = " ".join(ENGLISH.split()[:100])
    assert first_failure(candidate("gazette-council", "wire-desk.example", body_text=hundred), BOUNDS) is None
