"""API key format, checksum, vector and states (spec Part 08 §8.3, Part 03 §3.9.6; REQ-C6-09, REQ-C6-10, REQ-F2-11)."""

from __future__ import annotations

import string
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from es.shell.keys import (
    ALL_SCOPES,
    ALPHABET,
    KEY_LENGTH,
    SCANNER_REGEX,
    KeyRecord,
    MintedKey,
    checksum,
    display_prefix,
    generate_key,
    secret_sha256,
    well_formed,
)

# §8.3 / §3.9.6's test vector (synthetic; it can never be issued).
VECTOR_BODY = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefg"
VECTOR_CHECKSUM = "37cCQ0"
VECTOR_PREFIX = "esk_01234567"
VECTOR_HASH = "043a463f15aa19828c3dcb5552e37f1c146e54c2fdf3de2c9b867037a6a67af5"
VECTOR_KEY = "esk_" + VECTOR_BODY + VECTOR_CHECKSUM
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_the_vector_reproduces_byte_for_byte() -> None:
    assert checksum(VECTOR_BODY) == VECTOR_CHECKSUM
    assert display_prefix(VECTOR_KEY) == VECTOR_PREFIX
    assert secret_sha256(VECTOR_KEY).hex() == VECTOR_HASH  # REQ-C6-10: equals Episteme's ApiKeySecrets.hash
    assert len(VECTOR_KEY) == KEY_LENGTH == 53
    assert well_formed(VECTOR_KEY)


def test_the_alphabet_is_base62_in_value_order() -> None:
    assert string.digits + string.ascii_uppercase + string.ascii_lowercase == ALPHABET


def test_generated_keys_match_the_scanner_regex_and_are_well_formed() -> None:
    keys = {generate_key() for _ in range(500)}
    assert len(keys) == 500
    for key in keys:
        assert len(key) == KEY_LENGTH
        assert SCANNER_REGEX.fullmatch(key)
        assert SCANNER_REGEX.search(f"leaked in a log: {key}.")  # the scanner finds it inside text
        assert well_formed(key)


def test_values_are_left_padded_with_zero() -> None:
    from es.shell.keys import _base62

    assert _base62(0, 6) == "000000" and _base62(61, 6) == "00000z" and _base62(62, 6) == "000010"
    assert _base62(2**256 - 1, 43)[0] != "0"  # 256 bits fill the 43 characters (62^43 ≈ 2^256.03)
    with pytest.raises(ValueError, match="cannot hold"):
        _base62(62**6, 6)


@pytest.mark.parametrize("position", [4, 20, 46, 47, 52])
def test_a_one_character_mutation_fails_the_checksum(position: int) -> None:
    for replacement in "0aZ":
        mutated = VECTOR_KEY[:position] + replacement + VECTOR_KEY[position + 1 :]
        if mutated != VECTOR_KEY:
            assert not well_formed(mutated)


@given(st.text(min_size=0, max_size=60))
def test_arbitrary_text_is_well_formed_only_with_a_valid_checksum(text: str) -> None:
    if well_formed(text):
        assert text.startswith("esk_") and checksum(text[4:47]) == text[47:]


@pytest.mark.parametrize(
    "bad",
    [
        "", "esk_", VECTOR_KEY[:-1], VECTOR_KEY + "0", "ESK_" + VECTOR_KEY[4:], " " + VECTOR_KEY, VECTOR_KEY + "\n",
        VECTOR_KEY.replace("A", "-"), "esk_" + "\uff10" * 49,  # fullwidth digits are not base62
    ],
)  # fmt: skip
def test_malformed_keys_are_refused(bad: str) -> None:
    assert not well_formed(bad)


def test_the_hash_input_is_the_whole_key_unnormalized() -> None:
    assert secret_sha256(VECTOR_KEY) != secret_sha256(VECTOR_KEY.lower())
    assert len(secret_sha256(VECTOR_KEY)) == 32


def test_a_minted_keys_repr_never_shows_the_secret() -> None:
    minted = MintedKey(VECTOR_KEY, UUID(int=1), VECTOR_PREFIX, UUID(int=2), ALL_SCOPES, None)
    assert VECTOR_KEY not in repr(minted) and VECTOR_PREFIX in repr(minted)


def _record(**changes: object) -> KeyRecord:
    base = KeyRecord(
        key_id=UUID(int=1), account_id=UUID(int=2), status="active", scopes=frozenset(ALL_SCOPES), name="k",
        display_prefix=VECTOR_PREFIX, created_at=NOW, last_used_at=None, expires_at=None, grace_until=None,
        successor_prefix=None, account_status="active", plan="free", tos_version="pre-launch",
    )  # fmt: skip
    return replace(base, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("changes", "usable"),
    [
        ({}, True),
        ({"status": "revoked"}, False),
        ({"status": "expired"}, False),
        ({"expires_at": NOW + timedelta(seconds=1)}, True),
        ({"expires_at": NOW}, False),  # §8.3: refused at expires_at <= now(), without waiting for the daily job
        ({"status": "rotating", "grace_until": NOW + timedelta(days=7)}, True),
        ({"status": "rotating", "grace_until": NOW}, False),  # at or past grace_until
        ({"status": "rotating", "grace_until": None}, False),
        ({"status": "rotating", "grace_until": NOW + timedelta(days=1), "expires_at": NOW}, False),
    ],
)
def test_key_states_at_authentication(changes: dict[str, object], usable: bool) -> None:
    assert _record(**changes).usable_at(NOW) is usable
