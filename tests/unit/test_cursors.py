"""Cursors and the parameter hash (spec Part 01 §1.6.4, Part 05 §5.7.1; REQ-B1-08, REQ-C1-23; M1.6b), the frozen-set
lifetime (REQ-D2-10) and the CC-NEWS stall condition on a fake clock (Part 04 §4.3; REQ-C3-20)."""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from es.api.cursors import (
    FROZEN_PREFIX,
    KEYSET_PREFIX,
    FrozenCursor,
    InvalidCursorError,
    KeysetCursor,
    invalid_cursor,
    params_hash,
)
from es.api.problems import PROBLEMS
from es.config.quotas import Values, load_quotas
from es.ingest.freshness import STALL_AFTER, stalled
from es.search.frozen import set_lifetime

SET = UUID("01900000-0000-7000-8000-0000000000aa")
HASH = params_hash(1, {"q": "harbor ferry", "sort": "relevance"})


def _raw(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


# ---- the parameter hash ------------------------------------------------------------------------------------------


def test_the_hash_leaves_out_first_and_after_and_binds_every_other_parameter() -> None:
    base = {"q": "harbor ferry", "sort": "relevance", "sources": ["beta.example"], "first": 10, "after": None}
    digest = params_hash(1, base)
    assert len(digest) == 32
    assert params_hash(1, {**base, "first": 25, "after": "abc"}) == digest  # a page size may change while paging
    assert params_hash(1, dict(reversed(base.items()))) == digest  # key order is not part of it
    for change in ({"q": "harbor"}, {"sort": "newest"}, {"sources": ["alpha.example"]}, {"sources": None}):
        assert params_hash(1, {**base, **change}) != digest, change
    assert params_hash(7, base) != digest  # the endpoint is bound


def test_the_hash_reads_instants_and_ids_canonically() -> None:
    at = datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert params_hash(1, {"published_after": at}) == params_hash(1, {"published_after": at.astimezone(UTC)})
    assert params_hash(1, {"published_after": at}) != params_hash(1, {"published_after": at + timedelta(seconds=1)})
    assert params_hash(1, {"sources": [SET]}) == params_hash(1, {"sources": [str(SET)]})


# ---- frozen-set cursors ------------------------------------------------------------------------------------------


@given(st.uuids(), st.integers(1, 999_999), st.binary(min_size=32, max_size=32))
def test_a_frozen_cursor_round_trips(set_id: UUID, rank: int, digest: bytes) -> None:
    cursor = FrozenCursor(set_id, rank, digest)
    encoded = cursor.encode()
    assert "=" not in encoded and FrozenCursor.decode(encoded) == cursor
    assert base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode().startswith(FROZEN_PREFIX)


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not a cursor",
        "djFz",  # "v1s"
        _raw(f"v1s:{SET.hex}.0.{HASH.hex()}"),  # rank 0
        _raw(f"v1s:{SET.hex}.05.{HASH.hex()}"),  # a leading zero
        _raw(f"v1s:{SET.hex}.1000000.{HASH.hex()}"),  # too long a rank
        _raw(f"v1s:{SET.hex}.5.{HASH.hex()[:-2]}"),  # a short hash
        _raw(f"v1s:{SET.hex.upper()}.5.{HASH.hex()}"),  # not the canonical hex
        _raw(f"v1s:{SET}.5.{HASH.hex()}"),  # a dashed UUID
        _raw(f"v1s:{SET.hex}.5.{HASH.hex()}\n"),
        _raw(f"v2s:{SET.hex}.5.{HASH.hex()}"),
        FrozenCursor(SET, 5, HASH).encode() + "=",  # padded
        FrozenCursor(SET, 5, HASH).encode() + "A",  # not the canonical encoding
        KeysetCursor(1, ("x", str(SET)), HASH).encode(),  # a keyset cursor
        "A" * 1025,
    ],
)
def test_a_malformed_frozen_cursor_is_refused(cursor: str) -> None:
    with pytest.raises(InvalidCursorError):
        FrozenCursor.decode(cursor)


def test_a_frozen_cursor_needs_a_rank_and_a_full_hash() -> None:
    with pytest.raises(ValueError, match="a rank from 1"):
        FrozenCursor(SET, 0, HASH)
    with pytest.raises(ValueError, match="32-byte hash"):
        FrozenCursor(SET, 1, HASH[:16])


# ---- keyset cursors ----------------------------------------------------------------------------------------------


@given(st.text(max_size=100), st.uuids(), st.binary(min_size=32, max_size=32))
def test_a_keyset_cursor_round_trips(name: str, outlet: UUID, digest: bytes) -> None:
    cursor = KeysetCursor(7, (name, str(outlet)), digest)
    assert KeysetCursor.decode(cursor.encode(), endpoint_id=7, key_types=(str, str)) == cursor


def _keyset(payload: str) -> str:
    return _raw(KEYSET_PREFIX + payload)


@pytest.mark.parametrize(
    "cursor",
    [
        KeysetCursor(1, ("a", "b"), HASH).encode(),  # another endpoint
        _keyset(f'[true,["a","b"],"{HASH.hex()}"]'),  # a boolean is not the endpoint id
        _keyset(f'["7",["a","b"],"{HASH.hex()}"]'),
        KeysetCursor(7, ("a",), HASH).encode(),  # another key shape
        KeysetCursor(7, ("a", 3), HASH).encode(),  # another key type
        _keyset(f'[7,"ab","{HASH.hex()}"]'),
        _keyset('[7,["a","b"],"zz"]'),
        _keyset(f'[7,["a","b"],"{HASH.hex()[:-2]}"]'),
        _keyset("[7,"),
        _keyset("{}"),
        FrozenCursor(SET, 5, HASH).encode(),  # a frozen-set cursor
        "%%%",
    ],
)
def test_a_malformed_or_foreign_keyset_cursor_is_refused(cursor: str) -> None:
    with pytest.raises(InvalidCursorError):
        KeysetCursor.decode(cursor, endpoint_id=7, key_types=(str, str))


def test_every_cursor_failure_is_one_problem() -> None:
    problem = invalid_cursor()
    assert problem.spec is PROBLEMS["invalid-cursor"] and problem.status == 400


# ---- the lifetime (REQ-D2-10) -------------------------------------------------------------------------------------


def test_the_set_lifetime_is_the_configured_one() -> None:
    assert (
        set_lifetime()
        == timedelta(seconds=load_quotas().service.integer("search_set_lifetime_s"))
        == timedelta(minutes=30)
    )
    quotas = load_quotas()
    for value in (0, -5):
        changed = replace(quotas, service=Values("service", {**quotas.service, "search_set_lifetime_s": value}))
        with pytest.raises(ValueError, match="search_set_lifetime_s"):
            set_lifetime(changed)


# ---- the stall condition (REQ-C3-20) ------------------------------------------------------------------------------


def test_the_stall_fires_after_six_hours_without_a_new_path() -> None:
    assert timedelta(hours=6) == STALL_AFTER
    assert not stalled(None)  # nothing listed yet: no age
    assert not stalled(timedelta(hours=5, minutes=59))
    assert not stalled(timedelta(hours=6))
    assert stalled(timedelta(hours=6, seconds=1))


def test_a_cursor_with_altered_unused_trailing_bits_is_refused() -> None:
    """Base64 leaves unused bits in a final partial group; a cursor differing only there decodes to the same text and
    is still refused, so every cursor has exactly one spelling."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    for rank in range(1, 50):
        encoded = FrozenCursor(SET, rank, HASH).encode()
        if len(encoded) % 4:
            break
    altered = encoded[:-1] + alphabet[alphabet.index(encoded[-1]) ^ 1]
    assert base64.urlsafe_b64decode(altered + "=" * (-len(altered) % 4)) == base64.urlsafe_b64decode(
        encoded + "=" * (-len(encoded) % 4)
    )
    with pytest.raises(InvalidCursorError, match="canonical"):
        FrozenCursor.decode(altered)
