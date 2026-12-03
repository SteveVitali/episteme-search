"""Wire-member declarations of Part 01 §1.4.6, §1.5.2 and §1.9.3 (REQ-B1-10, REQ-B1-14).

Every member of a response model declares its verbatim class (§1.9.3) with ``Field(json_schema_extra=NEVER)`` (or
``LINK``, ``METADATA``, ``PUBLISHER_BLURB``, ``GENERATED``, ``USER``); the OpenAPI document carries it as
``x-episteme-verbatim`` and its lint refuses a member without one (§11.5.1 row 4). A timestamp member is typed by its
clock (``CrawlTime``, ``ServiceTime``, …): RFC 3339 in UTC with ``Z`` and second precision, ``x-episteme-clock`` in the
document. A date-only member is ``DateOnly`` (``YYYY-MM-DD``). An open-set enum (§1.4.4) is
``Annotated[str, open_set(values)]``, which the document marks ``x-episteme-open-set: true``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AwareDatetime, PlainSerializer, StringConstraints, WithJsonSchema

__all__ = [
    "CLOCK",
    "DATE_PATTERN",
    "GENERATED",
    "LINK",
    "METADATA",
    "NAMED_CLOCKS",
    "NEVER",
    "OPEN_SET",
    "PUBLISHER_BLURB",
    "TIMESTAMP_EXCEPTIONS",
    "TIMESTAMP_PATTERN",
    "USER",
    "VERBATIM",
    "CrawlTime",
    "DateOnly",
    "GenerationTime",
    "IndexTime",
    "PublisherTime",
    "ServiceTime",
    "Verbatim",
    "WindowTime",
    "WireClock",
    "open_set",
    "to_rfc3339",
]

VERBATIM = "x-episteme-verbatim"
CLOCK = "x-episteme-clock"
OPEN_SET = "x-episteme-open-set"


class Verbatim(StrEnum):
    """§1.9.3's classes: what a member may contain, from never publisher text to text the caller supplied."""

    NEVER = "never"
    LINK = "link"
    METADATA = "metadata"
    PUBLISHER_BLURB = "publisher_blurb"
    GENERATED = "generated"
    USER = "user"


class WireClock(StrEnum):
    """§1.5.2's clocks (``x-episteme-clock``)."""

    PUBLISHER = "publisher"
    CRAWL = "crawl"
    INDEX = "index"
    GENERATION = "generation"
    WINDOW = "window"
    SERVICE = "service"


# A member's declaration, passed as `Field(json_schema_extra=...)`. Pydantic copies it into the property's schema.
NEVER: dict[str, Any] = {VERBATIM: Verbatim.NEVER.value}
LINK: dict[str, Any] = {VERBATIM: Verbatim.LINK.value}
METADATA: dict[str, Any] = {VERBATIM: Verbatim.METADATA.value}
PUBLISHER_BLURB: dict[str, Any] = {VERBATIM: Verbatim.PUBLISHER_BLURB.value}
GENERATED: dict[str, Any] = {VERBATIM: Verbatim.GENERATED.value}
USER: dict[str, Any] = {VERBATIM: Verbatim.USER.value}

# §1.5.2: "Timestamp members are named `*_at`. Five names are fixed exceptions and carry a clock like the rest."
TIMESTAMP_EXCEPTIONS = frozenset(
    {"ingested_through", "window_start", "quota_reset", "previous_secret_valid_until", "grace_until"}
)

# §1.5.2's table, by member name: the clock each named timestamp declares. `retrieved_at` is the crawl clock on a
# document and the generation clock on generated text, so it may carry either. A name outside the table (another
# `*_at`, or one of the three exceptions the table does not list) may carry any clock.
NAMED_CLOCKS: Mapping[str, frozenset[WireClock]] = {
    "published_at": frozenset({WireClock.PUBLISHER}),
    "modified_at": frozenset({WireClock.PUBLISHER}),
    "newest_published_at": frozenset({WireClock.PUBLISHER}),
    "crawled_at": frozenset({WireClock.CRAWL}),
    "retrieved_at": frozenset({WireClock.CRAWL, WireClock.GENERATION}),
    "ingested_through": frozenset({WireClock.CRAWL}),
    "indexed_at": frozenset({WireClock.INDEX}),
    "generated_at": frozenset({WireClock.GENERATION}),
    "window_expires_at": frozenset({WireClock.WINDOW}),
    "window_start": frozenset({WireClock.WINDOW}),
    **{
        name: frozenset({WireClock.SERVICE})
        for name in ("matched_at", "created_at", "updated_at", "expires_at", "resets_at", "resumes_at", "effective_at")
    },
}  # and `last_*_at`, the service clock too (a pattern, so the lint applies it by name)

TIMESTAMP_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


def to_rfc3339(value: datetime) -> str:
    """§1.5.2's form: RFC 3339 in UTC with ``Z``, to the second (a fraction is truncated). A naive time is refused."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("a timestamp needs a time zone")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_SERIALIZE = PlainSerializer(to_rfc3339, return_type=str)


def _clocked(clock: WireClock) -> WithJsonSchema:
    return WithJsonSchema({"type": "string", "format": "date-time", "pattern": TIMESTAMP_PATTERN, CLOCK: clock.value})


PublisherTime = Annotated[AwareDatetime, _SERIALIZE, _clocked(WireClock.PUBLISHER)]
CrawlTime = Annotated[AwareDatetime, _SERIALIZE, _clocked(WireClock.CRAWL)]
IndexTime = Annotated[AwareDatetime, _SERIALIZE, _clocked(WireClock.INDEX)]
GenerationTime = Annotated[AwareDatetime, _SERIALIZE, _clocked(WireClock.GENERATION)]
WindowTime = Annotated[AwareDatetime, _SERIALIZE, _clocked(WireClock.WINDOW)]
ServiceTime = Annotated[AwareDatetime, _SERIALIZE, _clocked(WireClock.SERVICE)]

# §1.5.2: "Date-only members are named `*_on`." The value is the `YYYY-MM-DD` string itself.
DateOnly = Annotated[
    str,
    StringConstraints(pattern=DATE_PATTERN),
    WithJsonSchema({"type": "string", "format": "date", "pattern": DATE_PATTERN}),
]


def open_set(values: Iterable[str]) -> WithJsonSchema:
    """The schema of a string member whose values are an open set of §1.4.4, as ``Annotated[str, open_set(...)]``:
    documented as an enum marked ``x-episteme-open-set: true``, so a client tolerates a value it does not know.
    Validation stays the owner's (a notice code, for instance, is refused by ``Notices.add`` unless registered)."""
    return WithJsonSchema({"type": "string", "enum": list(values), OPEN_SET: True})
