"""Dated versions (spec Part 01 §1.4.4; REQ-B1-06, REQ-A3-20): the policy check and the negotiation table."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from email.utils import parsedate_to_datetime

import pytest

from es.api.problems import ProblemError
from es.api.versioning import VERSIONS, ApiVersion, check_policy, current_version, negotiate, served_versions
from tests.support.api import FIXTURE_VERSIONS, NOW

TODAY = NOW.date()
RETIRED, N_1, CURRENT = FIXTURE_VERSIONS


def test_the_real_table_and_the_fixture_table_keep_the_policy() -> None:
    assert check_policy(VERSIONS, VERSIONS[-1].released_on) == []
    assert check_policy(VERSIONS, VERSIONS[-1].released_on + timedelta(days=3650)) == []
    assert check_policy(FIXTURE_VERSIONS, TODAY) == []


@pytest.mark.parametrize(
    ("versions", "violation"),
    [
        ((), "empty"),
        ((ApiVersion("2026-1-2", date(2026, 1, 2)),), "not its release date"),
        ((ApiVersion("2026-01-02", date(2026, 1, 3)),), "not its release date"),
        ((replace(N_1, deprecated_on=None), CURRENT), "a sunset without a deprecation"),
        ((replace(N_1, deprecated_on=date(2026, 5, 1)), CURRENT), "deprecated before it was released"),
        ((replace(N_1, sunset_on=date(2027, 4, 29)), CURRENT), "fewer than 180 days"),
        ((CURRENT, N_1), "strictly increasing"),
        ((N_1, replace(CURRENT, deprecated_on=date(2026, 12, 1), sunset_on=date(2027, 7, 1))), "current version is"),
        (
            (replace(RETIRED, sunset_on=date(2027, 1, 1), deprecated_on=date(2026, 7, 1)), N_1, CURRENT),
            "older than N-1",
        ),
    ],
)
def test_the_policy_check_finds_each_violation(versions: tuple[ApiVersion, ...], violation: str) -> None:
    assert any(violation in v for v in check_policy(versions, TODAY))


def test_exactly_180_days_is_enough() -> None:
    assert N_1.deprecated_on is not None
    edge = replace(N_1, sunset_on=N_1.deprecated_on + timedelta(days=180))
    assert check_policy((edge, CURRENT), TODAY) == []


def test_absent_and_current_on_the_real_version() -> None:
    today = VERSIONS[-1].released_on
    assert negotiate(None, VERSIONS, today).version == current_version(VERSIONS)
    served = negotiate(VERSIONS[-1].version, VERSIONS, today)
    assert (served.version, served.headers) == (VERSIONS[-1], {})


@pytest.mark.parametrize("header", ["2020-01-01", "2026-12-3", "yesterday", "", "2026-02-30", " 2026-12-03x"])
def test_unknown_or_malformed_is_400_with_supported_versions(header: str) -> None:
    with pytest.raises(ProblemError) as caught:
        negotiate(header, VERSIONS, VERSIONS[-1].released_on)
    assert caught.value.spec.slug == "unsupported-api-version"
    assert caught.value.extensions["supported_versions"] == [v.version for v in VERSIONS[-2:]]


def test_n_minus_1_deprecated_is_served_with_rfc_9745_and_8594_headers() -> None:
    resolution = negotiate(N_1.version, FIXTURE_VERSIONS, TODAY)
    assert resolution.version == N_1
    assert resolution.headers["Deprecation"] == "@1793491200"  # 2026-11-01T00:00:00Z
    assert parsedate_to_datetime(resolution.headers["Sunset"]).date() == date(2027, 6, 1)
    assert resolution.headers["Link"].endswith('rel="deprecation"; type="application/json"')


def test_n_minus_1_before_its_deprecation_is_served_plain() -> None:
    assert negotiate(N_1.version, FIXTURE_VERSIONS, date(2026, 10, 31)).headers == {}


def test_past_its_sunset_is_410_with_supported_versions() -> None:
    with pytest.raises(ProblemError) as caught:
        negotiate(RETIRED.version, FIXTURE_VERSIONS, TODAY)
    assert caught.value.spec.slug == "api-version-retired"
    assert caught.value.extensions["supported_versions"] == [N_1.version, CURRENT.version]
    # N-1 itself retires on its sunset day and leaves the supported list.
    later = N_1.sunset_on
    assert later is not None
    with pytest.raises(ProblemError, match="api-version-retired"):
        negotiate(N_1.version, FIXTURE_VERSIONS, later)
    assert served_versions(FIXTURE_VERSIONS, later) == [CURRENT]


def test_only_current_and_n_minus_1_are_served() -> None:
    old = replace(RETIRED, sunset_on=date(2030, 1, 1))  # a table that breaks the policy is still answered safely
    with pytest.raises(ProblemError, match="api-version-retired"):
        negotiate(old.version, (old, N_1, CURRENT), TODAY)
