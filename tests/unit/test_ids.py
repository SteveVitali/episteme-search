"""Restore-stable ids (spec Part 03 §3.3; REQ-C1-04) and the typed prefixes of Part 01 §1.5.1 (``es/ids.py``)."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from es import ids
from es.ids import IdPrefix, InvalidIdError
from tests.support.pins import REPO_ROOT

SPEC = (REPO_ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")
SECTION_3_3 = SPEC.split("## 3.3 Document identity and restore-stable ids", 1)[1].split("**Merge.**", 1)[0]
SECTION_1_5_1 = SPEC.split("### 1.5.1 Ids", 1)[1].split("### 1.5.2", 1)[0]

CRAWLED = datetime(2026, 12, 1, tzinfo=UTC)  # the vector's crawl time, as §3.3 states it
MONITOR = UUID("01a23267-e780-7a59-a3ff-0238e38acf3f")


def vector(label: str) -> str:
    """A value of §3.3's test-vector table, read from the spec (so the test follows the spec, not a copy)."""
    for row in SECTION_3_3.splitlines():
        cells = [c.strip() for c in row.strip("|").split("|")]
        if len(cells) == 2 and cells[0].startswith(label):
            return cells[1].strip("`")
    raise AssertionError(f"no §3.3 vector row starting {label!r}")


def test_url_key_hash_vector() -> None:
    assert ids.url_key_hash(vector("`url_key`")).hex() == vector("`url_key_hash`")


def test_document_outlet_and_match_vectors() -> None:
    url_key = vector("`url_key`")
    assert "crawled 2026-12-01T00:00:00Z" in SECTION_3_3
    document = ids.document_id(url_key, CRAWLED)
    assert str(document) == vector("`document_id`, crawled")
    assert str(ids.outlet_id("example.com")) == vector("`outlet_id` for `example.com`")
    assert f"monitor `{MONITOR}`" in SECTION_3_3
    assert str(ids.match_id(MONITOR, document)) == vector("`match_id` of monitor")


def test_outlet_epoch_is_section_3_3s_constant() -> None:
    assert f"{ids.OUTLET_EPOCH_MS:d}" in SECTION_3_3.replace(",", "")
    assert datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ids.OUTLET_EPOCH_MS) == CRAWLED


def test_construction_against_an_independent_reading_of_section_3_3() -> None:
    """Rebuilt bit by bit from the text: 48 ms bits, version 7, 12 bits, variant 10, 62 bits of SHA-256."""
    name = "doc:example.com/a"
    bits = "".join(f"{b:08b}" for b in hashlib.sha256(name.encode()).digest())[:74]
    ms = f"{1_796_083_200_000:048b}"
    assembled = ms + "0111" + bits[:12] + "10" + bits[12:]
    assert ids.derived_uuid7(1_796_083_200_000, name) == UUID(int=int(assembled, 2))


@given(st.integers(0, 2**48 - 1), st.text())
def test_version_variant_and_millisecond_field(milliseconds: int, name: str) -> None:
    value = ids.derived_uuid7(milliseconds, name)
    assert value.version == 7
    assert value.variant == "specified in RFC 4122"  # the RFC 9562 variant, bits 10
    assert value.int >> 80 == milliseconds
    assert ids.derived_uuid7(milliseconds, name) == value  # deterministic: the same capture, the same id


# hypothesis bounds naive datetimes; each is made aware (UTC) before use.
NAIVE_MIN, NAIVE_MAX = datetime(1971, 1, 1), datetime(9999, 1, 1)  # noqa: DTZ001


@given(st.text(min_size=1), st.datetimes(min_value=NAIVE_MIN, max_value=NAIVE_MAX))
def test_document_id_carries_the_crawl_millisecond(url_key: str, naive: datetime) -> None:
    crawled = naive.replace(tzinfo=UTC)
    value = ids.document_id(url_key, crawled)
    assert value.int >> 80 == (crawled - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)


def test_document_id_is_the_same_in_any_time_zone_and_refuses_a_naive_time() -> None:
    shifted = CRAWLED.astimezone(timezone(timedelta(hours=-5)))
    assert ids.document_id("example.com/a", shifted) == ids.document_id("example.com/a", CRAWLED)
    with pytest.raises(ValueError, match="timezone-aware"):
        ids.document_id("example.com/a", datetime(2026, 12, 1))  # noqa: DTZ001 - the naive input under test


def test_match_id_takes_the_documents_millisecond_field() -> None:
    document = ids.document_id("example.com/a", CRAWLED + timedelta(milliseconds=7))
    assert ids.match_id(MONITOR, document).int >> 80 == document.int >> 80


@pytest.mark.parametrize("milliseconds", [-1, 2**48])
def test_the_millisecond_field_holds_48_bits(milliseconds: int) -> None:
    with pytest.raises(ValueError, match="48 bits"):
        ids.derived_uuid7(milliseconds, "x")


# ---- typed prefixes (§1.5.1) ----------------------------------------------------------------------------------------


def test_the_pattern_is_section_1_5_1s() -> None:
    quoted = re.search(r"`(\^\(doc\|[^`]+\$)`", SECTION_1_5_1)
    assert quoted is not None
    assert ids.ID_PATTERN.pattern == quoted.group(1)
    listed = re.findall(r"`([a-z]+)_`", SECTION_1_5_1.split("- An id is", 1)[0])
    assert sorted(p.value for p in IdPrefix) == sorted(listed)


@given(st.sampled_from(list(IdPrefix)), st.integers(0, 2**48 - 1), st.text())
def test_typed_ids_match_the_pattern_and_round_trip(prefix: IdPrefix, milliseconds: int, name: str) -> None:
    value = ids.derived_uuid7(milliseconds, name)
    text = ids.format_id(prefix, value)
    assert ids.ID_PATTERN.fullmatch(text)
    assert ids.parse_id(text, prefix) == value
    assert ids.parse_any_id(text) == (prefix, value)


def test_vector_document_id_in_wire_form() -> None:
    document = ids.document_id("example.com/a", CRAWLED)
    assert ids.format_id(IdPrefix.DOCUMENT, document) == "doc_01a22ee6-b000-7f77-bb69-9cbe1719c2da"


@pytest.mark.parametrize(
    "text",
    [
        "doc_01A22EE6-B000-7F77-BB69-9CBE1719C2DA",  # upper case
        "doc_01a22ee6-b000-4f77-bb69-9cbe1719c2da",  # version 4
        "doc_01a22ee6-b000-7f77-cb69-9cbe1719c2da",  # variant 110
        "doc_01a22ee6b0007f77bb699cbe1719c2da",  # no hyphens
        "pub_01a22ee6-b000-7f77-bb69-9cbe1719c2da",  # unknown prefix
        "doc-01a22ee6-b000-7f77-bb69-9cbe1719c2da",  # wrong separator
        "doc_01a22ee6-b000-7f77-bb69-9cbe1719c2da\n",  # trailing newline
        " doc_01a22ee6-b000-7f77-bb69-9cbe1719c2da",
        "",
    ],
)
def test_malformed_ids_are_refused(text: str) -> None:
    with pytest.raises(InvalidIdError):
        ids.parse_any_id(text)


def test_an_id_of_another_kind_is_refused() -> None:
    text = ids.format_id(IdPrefix.MONITOR, MONITOR)
    with pytest.raises(InvalidIdError, match="expected a doc_ id, got a mon_ id"):
        ids.parse_id(text, IdPrefix.DOCUMENT)


def test_a_plain_prefix_string_works_both_ways() -> None:
    """``format_id`` and ``parse_id`` take ``"doc"`` as they take ``IdPrefix.DOCUMENT`` (a StrEnum value)."""
    text = ids.format_id(IdPrefix("doc"), MONITOR)
    assert ids.parse_id(text, "doc") == MONITOR  # type: ignore[arg-type]
    with pytest.raises(InvalidIdError, match="expected a mon_ id, got a doc_ id"):
        ids.parse_id(text, "mon")  # type: ignore[arg-type]


def test_only_a_uuidv7_is_formatted() -> None:
    with pytest.raises(InvalidIdError):
        ids.format_id(IdPrefix.ACCOUNT, UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8"))  # version 1
