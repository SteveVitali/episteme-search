"""Host match and the pre-filter outcome (es.registry.hosts; M0.4 AC 2, 4, 18; REQ-A2-01, REQ-A2-02, REQ-A2-07)."""

from __future__ import annotations

import re

import pytest

from es.registry import data, hosts
from es.registry.hosts import HostMatcher, PrefilterOutcome
from tests.support.registry import fixture_matcher, fixture_registry


@pytest.fixture(scope="module")
def v1_matcher() -> HostMatcher[data.Row]:
    return HostMatcher(data.read_registry(1).by_domain())


def test_the_three_steps_over_reserved_names() -> None:
    rows = {"example.com": "A", "www2.example.net": "B", "news.example.org": "C"}
    m = HostMatcher(rows)
    assert m.match("example.com") == "A"  # exact
    assert m.match("EXAMPLE.COM.") == "A"  # normalized
    assert m.match("www.example.com") == "A"  # without www.
    assert m.match("metro.example.com") == "A"  # registrable domain
    assert m.match("www2.example.net") == "B"  # exact beats the registrable domain
    assert m.match("www.www2.example.net") == "B"  # without www.
    assert m.match("other.example.net") is None  # its registrable domain example.net is not listed
    assert m.match("news.example.org") == "C"
    assert m.match("example.org") is None  # a listed subdomain never matches its parent
    assert m.match("sports.news.example.org") is None  # registrable domain example.org, not listed
    assert m.match("") is None


def test_the_registrable_domain_follows_the_public_suffix_list() -> None:
    m = HostMatcher({"example.co.uk": "uk"})
    assert m.match("www.news.example.co.uk") == "uk"  # co.uk is a public suffix
    assert HostMatcher({"co.uk": "suffix"}).match("example.co.uk") is None


def test_every_registry_row_resolves_by_each_step(v1_matcher: HostMatcher[data.Row]) -> None:
    for row in data.read_registry(1).rows:
        assert v1_matcher.match(row.domain) == row
        assert v1_matcher.match("www." + row.domain) == row


def test_an_unknown_host_is_unlisted(v1_matcher: HostMatcher[data.Row]) -> None:
    for host in ("unlisted.example", "news.unlisted.test", "localhost", "127.0.0.1"):
        assert v1_matcher.match(host) is None
        assert hosts.prefilter_outcome(v1_matcher.match(host)) is PrefilterOutcome.UNLISTED


def test_the_snapshot_identity_names_the_release_and_the_file_digest() -> None:
    assert re.fullmatch(r"tldextract-\d+\.\d+\.\d+/sha256:[0-9a-f]{64}", hosts.psl_snapshot_version())


def test_the_production_extractor_never_fetches_or_caches() -> None:
    extractor = hosts.psl_extractor()
    assert extractor.suffix_list_urls == ()
    assert extractor._cache.enabled is False


@pytest.mark.parametrize(
    ("host", "outcome"),
    [
        ("gazette.example", PrefilterOutcome.ALLOWLISTED),
        ("www.tribune.test", PrefilterOutcome.ALLOWLISTED),
        ("metro.gazette.example", PrefilterOutcome.ALLOWLISTED),
        ("aggregator.example", PrefilterOutcome.DENYLISTED),
        ("noticias.example", PrefilterOutcome.DENYLISTED),
        ("blocked-courier.test", PrefilterOutcome.CRAWL_BLOCKED),
        ("unlisted.example", PrefilterOutcome.UNLISTED),
    ],
)
def test_test_registry_outcomes(host: str, outcome: PrefilterOutcome) -> None:
    assert hosts.prefilter_outcome(fixture_matcher().match(host)) is outcome


def test_real_registry_outcomes(v1_matcher: HostMatcher[data.Row]) -> None:
    v2 = HostMatcher(data.read_registry(2).by_domain())
    registry = data.read_registry(1)
    for row in registry.rows:
        got = hosts.prefilter_outcome(v1_matcher.match(row.domain))
        if not row.in_scope:
            assert got is PrefilterOutcome.DENYLISTED
        elif row.ccbot_disallowed == "yes":
            assert got is PrefilterOutcome.CRAWL_BLOCKED
        else:
            assert got is PrefilterOutcome.ALLOWLISTED
    assert hosts.prefilter_outcome(v1_matcher.match("marketbeat.com")) is PrefilterOutcome.UNLISTED
    assert hosts.prefilter_outcome(v2.match("www.marketbeat.com")) is PrefilterOutcome.DENYLISTED


def test_an_out_of_scope_crawl_blocked_row_counts_as_denylisted() -> None:
    blocked_out = [r for r in data.read_registry(1).rows if not r.in_scope and r.crawl_blocked]
    assert blocked_out  # msn.com, news.yahoo.com and one more
    assert {hosts.prefilter_outcome(r) for r in blocked_out} == {PrefilterOutcome.DENYLISTED}


def test_the_test_registry_uses_reserved_names_only() -> None:
    assert all(re.fullmatch(r"[a-z0-9-]+\.(example|test)", r.domain) for r in fixture_registry().rows)
    assert not HostMatcher(fixture_registry().by_domain()).match("metro.gazette.example")  # production PSL
