"""Dated versions of Part 01 §1.4.4 and the data of EP-16 (REQ-B1-06, REQ-A3-20).

``Episteme-Api-Version: YYYY-MM-DD`` selects a version. Absent → the current one; current or N-1 → served; deprecated →
served with ``Deprecation`` (RFC 9745), ``Sunset`` (RFC 8594) and ``Link; rel="deprecation"``; past its sunset → 410
``api-version-retired``; malformed or unknown → 400 ``unsupported-api-version``. Both refusals list
``supported_versions``. ``check_policy`` is the rule set a version table must keep (additive-only aside, which the
wire-shape snapshot of M1.1b checks).

The first version is dated on the public launch day (§1.4.4). The build needs a current version before then, so
``VERSIONS`` holds a build-time identifier, re-dated on launch day by the launch checklist (ADR-011).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime

from es.api.problems import ProblemError
from es.config.brand import BRAND, Brand

__all__ = [
    "MIN_DEPRECATION_TO_SUNSET",
    "VERSIONS",
    "VERSIONS_URL",
    "ApiVersion",
    "Resolution",
    "check_policy",
    "current_version",
    "negotiate",
    "served_versions",
]

MIN_DEPRECATION_TO_SUNSET = timedelta(days=180)  # §1.4.4: "At least 180 days separate deprecation and sunset."
VERSIONS_URL = BRAND.versions_url  # §1.2.1's base URL (config/brand.toml) and EP-16: where the notes live
_FORMAT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class ApiVersion:
    """One dated version: an EP-16 list item (§1.4.5)."""

    version: str
    released_on: date
    deprecated_on: date | None = None
    sunset_on: date | None = None
    notes: str = ""

    def deprecated(self, today: date) -> bool:
        return self.deprecated_on is not None and self.deprecated_on <= today

    def retired(self, today: date) -> bool:
        return self.sunset_on is not None and self.sunset_on <= today


# ADR-011: the build-time identifier (the date this table was written, from the clock), re-dated on launch day.
VERSIONS: tuple[ApiVersion, ...] = (ApiVersion("2026-12-03", date(2026, 12, 3), notes="First version."),)


def current_version(versions: Sequence[ApiVersion] = VERSIONS) -> ApiVersion:
    """The newest version: what an absent header, and a request that fails before its version resolves, are served."""
    return versions[-1]


def served_versions(versions: Sequence[ApiVersion], today: date) -> list[ApiVersion]:
    """The versions answered today: the current one and N-1, less any past its sunset."""
    return [v for v in versions[-2:] if not v.retired(today)]


def check_policy(versions: Sequence[ApiVersion], today: date) -> list[str]:
    """The violations of §1.4.4's rules in ``versions`` on ``today``; empty when the table is sound."""
    found: list[str] = []
    if not versions:
        return ["the version table is empty"]
    for v in versions:
        if _FORMAT.fullmatch(v.version) is None or _parse(v.version) != v.released_on:
            found.append(f"{v.version}: the identifier is not its release date as YYYY-MM-DD")
        if v.sunset_on is not None and v.deprecated_on is None:
            found.append(f"{v.version}: a sunset without a deprecation")
        if v.deprecated_on is not None and v.deprecated_on < v.released_on:
            found.append(f"{v.version}: deprecated before it was released")
        gap = v.sunset_on - v.deprecated_on if v.deprecated_on and v.sunset_on else None
        if gap is not None and gap < MIN_DEPRECATION_TO_SUNSET:
            found.append(f"{v.version}: fewer than 180 days between deprecation and sunset")
    released = [v.released_on for v in versions]
    if released != sorted(set(released)):
        found.append("versions are not in strictly increasing order")
    if versions[-1].deprecated_on is not None:
        found.append(f"{versions[-1].version}: the current version is deprecated")
    for v in versions[:-2]:
        if not v.retired(today):
            found.append(f"{v.version}: older than N-1 but not past its sunset (only current and N-1 are served)")
    return found


@dataclass(frozen=True)
class Resolution:
    """The version a request is served under and the headers that go with it."""

    version: ApiVersion
    headers: dict[str, str]


def _parse(text: str) -> date | None:
    if _FORMAT.fullmatch(text) is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def deprecation_headers(version: ApiVersion, brand: Brand = BRAND) -> dict[str, str]:
    """RFC 9745 ``Deprecation: @<unix seconds>``, RFC 8594 ``Sunset: <HTTP-date>`` and the deprecation link (to
    ``brand``'s versions URL)."""
    if version.deprecated_on is None:
        raise ValueError(f"{version.version} is not deprecated")
    headers = {
        "Deprecation": f"@{int(_midnight(version.deprecated_on).timestamp())}",
        "Link": f'<{brand.versions_url}>; rel="deprecation"; type="application/json"',
    }
    if version.sunset_on is not None:
        headers["Sunset"] = format_datetime(_midnight(version.sunset_on), usegmt=True)
    return headers


def negotiate(header: str | None, versions: Sequence[ApiVersion], today: date, brand: Brand = BRAND) -> Resolution:
    """§1.4.4's table. Raises ``ProblemError`` for the two refusals, each listing the versions served today; a
    deprecated version's headers link to ``brand``'s versions URL."""
    if header is None:
        return Resolution(current_version(versions), {})
    supported = [v.version for v in served_versions(versions, today)]
    match = next((v for v in versions if v.version == header), None) if _parse(header) is not None else None
    if match is None:
        raise ProblemError(
            "unsupported-api-version",
            "The Episteme-Api-Version header names no version of this API.",
            extensions={"supported_versions": supported},
        )
    if match.retired(today) or match not in versions[-2:]:
        raise ProblemError(
            "api-version-retired",
            f"API version {match.version} is past its sunset.",
            extensions={"supported_versions": supported},
        )
    return Resolution(match, deprecation_headers(match, brand) if match.deprecated(today) else {})
