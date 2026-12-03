"""Wire-member declarations (spec Part 01 §1.5.2, §1.9.3, §1.4.4; REQ-B1-10): the timestamp serializer, the clock types,
the date-only and open-set schemas, and the typed-id schema."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Annotated, Any

import pytest
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from es.api.envelope import NOTICE_CODES, Notice
from es.api.strict import TypedId
from es.api.wire import (
    NAMED_CLOCKS,
    NEVER,
    TIMESTAMP_EXCEPTIONS,
    CrawlTime,
    DateOnly,
    GenerationTime,
    IndexTime,
    PublisherTime,
    ServiceTime,
    WindowTime,
    WireClock,
    open_set,
    to_rfc3339,
)
from es.ids import IdPrefix


@pytest.mark.parametrize(
    ("value", "wire"),
    [
        (datetime(2026, 12, 3, 17, 5, 9, tzinfo=UTC), "2026-12-03T17:05:09Z"),
        (datetime(2026, 12, 3, 17, 5, 9, 999_999, tzinfo=UTC), "2026-12-03T17:05:09Z"),  # second precision
        (datetime(2026, 12, 3, 12, 5, 9, tzinfo=timezone(timedelta(hours=-5))), "2026-12-03T17:05:09Z"),  # to UTC
        (datetime(2026, 12, 4, 0, 30, tzinfo=timezone(timedelta(hours=1))), "2026-12-03T23:30:00Z"),  # date moves
    ],
)
def test_the_serializer_writes_rfc_3339_utc_z_seconds(value: datetime, wire: str) -> None:
    assert to_rfc3339(value) == wire


def test_a_naive_time_is_refused_by_the_serializer_and_the_types() -> None:
    with pytest.raises(ValueError, match="time zone"):
        to_rfc3339(datetime(2026, 12, 3, 17, 5, 9))  # noqa: DTZ001 -- the naive value under test
    with pytest.raises(ValidationError):
        TypeAdapter(ServiceTime).validate_python(datetime(2026, 12, 3))  # noqa: DTZ001


CLOCK_TYPES: list[tuple[Any, WireClock]] = [
    (PublisherTime, WireClock.PUBLISHER), (CrawlTime, WireClock.CRAWL), (IndexTime, WireClock.INDEX),
    (GenerationTime, WireClock.GENERATION), (WindowTime, WireClock.WINDOW), (ServiceTime, WireClock.SERVICE),
]  # fmt: skip


@pytest.mark.parametrize(("kind", "clock"), CLOCK_TYPES, ids=[c.value for _, c in CLOCK_TYPES])
def test_each_clock_type_serializes_and_documents_its_clock(kind: Any, clock: WireClock) -> None:
    adapter = TypeAdapter(kind)
    assert adapter.dump_python(datetime(2026, 12, 3, 1, 2, 3, 4, tzinfo=UTC), mode="json") == "2026-12-03T01:02:03Z"
    for mode in ("validation", "serialization"):
        schema = adapter.json_schema(mode=mode)
        assert schema == {
            "type": "string", "format": "date-time", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$",
            "x-episteme-clock": clock.value,
        }  # fmt: skip


def test_the_named_clocks_are_section_1_5_2s_table() -> None:
    assert set(WireClock) == {WireClock(c) for c in ("publisher", "crawl", "index", "generation", "window", "service")}
    assert {
        "ingested_through", "window_start", "quota_reset", "previous_secret_valid_until", "grace_until",
    } == TIMESTAMP_EXCEPTIONS  # fmt: skip
    assert NAMED_CLOCKS["published_at"] == {WireClock.PUBLISHER}
    assert NAMED_CLOCKS["retrieved_at"] == {WireClock.CRAWL, WireClock.GENERATION}
    assert NAMED_CLOCKS["window_start"] == NAMED_CLOCKS["window_expires_at"] == {WireClock.WINDOW}
    assert NAMED_CLOCKS["ingested_through"] == {WireClock.CRAWL}
    assert NAMED_CLOCKS["indexed_at"] == {WireClock.INDEX} and NAMED_CLOCKS["generated_at"] == {WireClock.GENERATION}
    assert all(NAMED_CLOCKS[n] == {WireClock.SERVICE} for n in ("matched_at", "created_at", "expires_at"))


def test_a_member_s_class_and_clock_reach_its_schema() -> None:
    class Event(BaseModel):
        model_config = ConfigDict(extra="forbid")
        created_at: ServiceTime = Field(json_schema_extra=NEVER)
        expires_at: ServiceTime | None = Field(json_schema_extra=NEVER)

    properties = Event.model_json_schema(mode="serialization")["properties"]
    assert properties["created_at"]["x-episteme-verbatim"] == "never"
    assert properties["created_at"]["x-episteme-clock"] == "service"
    assert properties["expires_at"]["anyOf"][0]["x-episteme-clock"] == "service"
    assert properties["expires_at"]["anyOf"][1] == {"type": "null"}


def test_date_only_and_open_set_schemas() -> None:
    assert TypeAdapter(DateOnly).json_schema() == {
        "type": "string",
        "format": "date",
        "pattern": r"^\d{4}-\d{2}-\d{2}$",
    }
    assert TypeAdapter(DateOnly).validate_python("2026-12-03") == "2026-12-03"
    with pytest.raises(ValidationError):
        TypeAdapter(DateOnly).validate_python("2026-12-03T00:00:00Z")
    schema = TypeAdapter(Annotated[str, open_set(["a", "b"])]).json_schema()
    assert schema == {"type": "string", "enum": ["a", "b"], "x-episteme-open-set": True}
    code = Notice.model_json_schema()["properties"]["code"]
    assert code["enum"] == list(NOTICE_CODES) and code["x-episteme-open-set"] is True


def test_a_typed_id_documents_its_wire_form() -> None:
    schema = TypeAdapter(TypedId(IdPrefix.DOCUMENT)).json_schema()
    assert schema["type"] == "string" and schema["pattern"].startswith("^doc_")
    import re

    assert re.fullmatch(schema["pattern"], "doc_01900000-0000-7000-8000-000000000000")
    assert not re.fullmatch(schema["pattern"], "src_01900000-0000-7000-8000-000000000000")
