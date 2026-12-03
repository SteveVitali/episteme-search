"""Envelopes, freshness and notices (spec Part 01 §1.6.1 to §1.6.3; REQ-B1-09)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import BaseModel, ValidationError

from es.api.envelope import (
    Connection,
    Edge,
    EnvelopeKind,
    Freshness,
    Notices,
    PageInfo,
    PublicEnvelope,
    SingleEnvelope,
    envelope_violations,
)


class Item(BaseModel):
    n: int


def test_two_causes_of_one_notice_yield_one_entry_carrying_both() -> None:
    notices = Notices()
    notices.add("unknown-source", "A source matched nothing.", path="sources", details={"values": ["a.example"]})
    notices.add("unknown-source", "A source matched nothing.", path="exclude_sources", details={"values": ["b.test"]})
    notices.add("ai-input-excluded", "Left out.", details={"count": 2})
    notices.add("ai-input-excluded", "Left out.", details={"count": 3})
    (unknown, excluded) = notices.as_list()
    assert unknown.code == "unknown-source" and unknown.details == {"values": ["a.example", "b.test"]}
    assert unknown.path is None  # two parameters: the entry names neither, its details carry both
    assert excluded.details == {"count": 5}
    assert len(notices) == 2


def test_a_repeated_cause_is_not_listed_twice_and_one_parameter_keeps_its_path() -> None:
    notices = Notices()
    for _ in range(2):
        notices.add("ids-not-found", "Some ids were not found.", path="ids", details={"ids": ["doc_x"]})
    assert notices.as_list()[0].model_dump(mode="json") == {
        "code": "ids-not-found", "message": "Some ids were not found.", "path": "ids", "details": {"ids": ["doc_x"]},
    }  # fmt: skip


def test_an_unregistered_code_or_disagreeing_details_are_refused() -> None:
    notices = Notices()
    with pytest.raises(ValueError, match="unregistered"):
        notices.add("made-up", "x")
    notices.add("terms-update", "New terms.", details={"version": "2027-01-01"})
    with pytest.raises(ValueError, match="disagree"):
        notices.add("terms-update", "New terms.", details={"version": "2027-02-01"})


def test_optional_members_are_left_out_not_null() -> None:
    body = SingleEnvelope[Item](data=Item(n=1), read_model_watermark=4, notices=[]).model_dump(mode="json")
    assert body == {"data": {"n": 1}, "read_model_watermark": 4, "notices": []}
    notices = Notices()
    notices.add("service-notice", "Maintenance tonight.")
    assert notices.as_list()[0].model_dump(mode="json") == {"code": "service-notice", "message": "Maintenance tonight."}


def test_the_list_shape_is_a_snake_case_relay_connection_with_null_cursors_on_an_empty_page() -> None:
    page = Connection[Item](
        edges=[Edge[Item](node=Item(n=1), cursor="c1")],
        page_info=PageInfo(has_next_page=True, has_previous_page=False, start_cursor="c1", end_cursor="c1"),
        read_model_watermark=9, notices=[],
    )  # fmt: skip
    assert set(page.model_dump(mode="json")) == {"edges", "page_info", "read_model_watermark", "notices"}
    empty = {"edges": [], "page_info": {"start_cursor": "c", "end_cursor": None}, "notices": []}
    assert envelope_violations(EnvelopeKind.LIST, False, empty) == ["an empty page has a cursor"]


def test_the_watermark_is_a_non_negative_integer_and_members_are_closed() -> None:
    with pytest.raises(ValidationError):
        SingleEnvelope[Item](data=Item(n=1), read_model_watermark=-1, notices=[])
    with pytest.raises(ValidationError):
        SingleEnvelope[Item].model_validate({"data": {"n": 1}, "read_model_watermark": 1, "notices": [], "extra": 1})


def test_freshness_is_present_exactly_on_responses_that_carry_documents() -> None:
    fresh = {"freshness": {"ingested_through": "x", "window_start": "y"}, "notices": []}
    assert envelope_violations(EnvelopeKind.SINGLE, True, fresh) == []
    assert envelope_violations(EnvelopeKind.SINGLE, True, {"notices": []}) == [
        "a response that carries documents lacks freshness"
    ]
    assert envelope_violations(EnvelopeKind.SINGLE, False, fresh) == [
        "a response that carries no documents has freshness"
    ]
    twice = {"notices": [{"code": "service-notice"}, {"code": "service-notice"}]}
    assert "a notice code appears more than once" in envelope_violations(EnvelopeKind.SINGLE, False, twice)
    assert envelope_violations(EnvelopeKind.PUBLIC, False, {"data": {}}) == []


def test_freshness_timestamps_are_rfc_3339_utc_seconds() -> None:
    eastern = timezone(timedelta(hours=-5))
    f = Freshness(ingested_through=datetime(2026, 12, 3, 7, 0, 1, 999, tzinfo=eastern),
                  window_start=datetime(2026, 9, 4, tzinfo=UTC))  # fmt: skip
    assert f.model_dump(mode="json") == {
        "ingested_through": "2026-12-03T12:00:01Z",
        "window_start": "2026-09-04T00:00:00Z",
    }
    naive = datetime(2026, 12, 3)  # noqa: DTZ001 -- the naive time the model refuses
    with pytest.raises(ValidationError):
        Freshness(ingested_through=naive, window_start=datetime(2026, 9, 4, tzinfo=UTC))


def test_the_public_envelope_is_data_only() -> None:
    assert PublicEnvelope[Item](data=Item(n=2)).model_dump(mode="json") == {"data": {"n": 2}}
