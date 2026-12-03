"""Restore-stable ids (spec Part 03 §3.3; REQ-C1-04) and the typed id prefixes of Part 01 §1.5.1.

An id a client may hold must come out the same when the same capture is ingested again (after a restore, say), so
those ids are *derived*: a UUIDv7 whose 48-bit millisecond field comes from the record and whose 74 free bits are the
first 74 bits of SHA-256 of a name. Every other id is the database's ``uuidv7()``. An Episteme document keeps
Episteme's own id unchanged, so it has no constructor here.

| Id | Milliseconds field | Hashed name (UTF-8) |
|---|---|---|
| ``document_id`` (CC-NEWS) | ``crawled_at`` of the first capture | ``"doc:" + url_key`` |
| ``match_id`` | the first 48 bits of ``document_id`` | ``"mtc:" + monitor_id + document_id`` (text forms) |
| ``outlet_id`` | ``OUTLET_EPOCH_MS`` (2026-12-01T00:00:00Z) | ``"src:" + domain`` |

On the wire an id is its prefix, an underscore and the lowercase UUID (§1.5.1); ``format_id`` and ``parse_id`` are
the one implementation of that form (M1.1a's API layer uses them).
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

__all__ = [
    "ID_PATTERN",
    "OUTLET_EPOCH_MS",
    "IdPrefix",
    "InvalidIdError",
    "derived_uuid7",
    "document_id",
    "format_id",
    "match_id",
    "outlet_id",
    "parse_any_id",
    "parse_id",
    "url_key_hash",
]

# §3.3: the outlet ids' millisecond field, 2026-12-01T00:00:00Z.
OUTLET_EPOCH_MS = 1_796_083_200_000

_MS_BITS = 48
_MS_LIMIT = 1 << _MS_BITS
_RAND_A_BITS = 12
_RAND_B_BITS = 62
_FREE_BITS = _RAND_A_BITS + _RAND_B_BITS  # 74
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class IdPrefix(StrEnum):
    """The typed prefixes of Part 01 §1.5.1."""

    DOCUMENT = "doc"
    SOURCE = "src"
    MONITOR = "mon"
    MATCH = "mtc"
    DELIVERY = "dlv"
    TURN = "turn"
    ACCOUNT = "acc"
    KEY = "key"
    SYNDICATION_GROUP = "syn"


# §1.5.1, verbatim: a prefix and a lowercase RFC 9562 UUIDv7.
ID_PATTERN = re.compile(
    r"^(doc|src|mon|mtc|dlv|turn|acc|key|syn)_[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


class InvalidIdError(ValueError):
    """A string that is not a typed id of §1.5.1, or not of the expected kind."""


def derived_uuid7(milliseconds: int, name: str) -> UUID:
    """The UUIDv7 of §3.3's construction: 48 bits of ``milliseconds``, version 7, 12 bits, variant ``10``, 62 bits,
    where the 74 free bits are the first 74 bits of SHA-256(``name`` as UTF-8), most significant first."""
    if not 0 <= milliseconds < _MS_LIMIT:
        raise ValueError(f"the millisecond field holds 48 bits, got {milliseconds}")
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    free = int.from_bytes(digest[:10], "big") >> (80 - _FREE_BITS)
    rand_a = free >> _RAND_B_BITS
    rand_b = free & ((1 << _RAND_B_BITS) - 1)
    value = (milliseconds << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return UUID(int=value)


def url_key_hash(url_key: str) -> bytes:
    """``documents.url_key_hash``: the first 16 bytes of SHA-256(``url_key``), the document's identity (§3.3)."""
    return hashlib.sha256(url_key.encode("utf-8")).digest()[:16]


def _unix_milliseconds(instant: datetime) -> int:
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("crawled_at must be timezone-aware")
    return (instant - _EPOCH) // timedelta(milliseconds=1)


def document_id(url_key: str, crawled_at: datetime) -> UUID:
    """A CC-NEWS document's id: ``crawled_at`` of its first stored capture, and ``"doc:" + url_key``."""
    return derived_uuid7(_unix_milliseconds(crawled_at), "doc:" + url_key)


def outlet_id(domain: str) -> UUID:
    """An outlet's id: the constant ``OUTLET_EPOCH_MS`` and ``"src:" + domain``."""
    return derived_uuid7(OUTLET_EPOCH_MS, "src:" + domain)


def match_id(monitor_id: UUID, document_id: UUID) -> UUID:
    """A monitor match's id: the document id's first 48 bits, and ``"mtc:" + monitor_id + document_id`` in their
    lowercase hyphenated text forms."""
    return derived_uuid7(document_id.int >> 80, f"mtc:{monitor_id}{document_id}")


def _require_uuid7(value: UUID) -> None:
    if value.version != 7 or (value.int >> 62) & 0b11 != 0b10:
        raise InvalidIdError(f"{value} is not an RFC 9562 UUIDv7")


def format_id(prefix: IdPrefix, value: UUID) -> str:
    """The wire form of §1.5.1: ``<prefix>_<lowercase UUIDv7>``."""
    _require_uuid7(value)
    return f"{IdPrefix(prefix).value}_{value}"


def parse_any_id(text: str) -> tuple[IdPrefix, UUID]:
    """Split a typed id into its prefix and UUID; refuse anything §1.5.1's pattern does not match."""
    if ID_PATTERN.fullmatch(text) is None:
        raise InvalidIdError(f"not a typed id: {text!r}")
    prefix, _, rest = text.partition("_")
    return IdPrefix(prefix), UUID(rest)


def parse_id(text: str, prefix: IdPrefix) -> UUID:
    """The UUID of a typed id of kind ``prefix``; refuse a malformed id or one of another kind."""
    expected = IdPrefix(prefix)  # a plain "doc" works as format_id's does
    found, value = parse_any_id(text)
    if found != expected:
        raise InvalidIdError(f"expected a {expected.value}_ id, got a {found.value}_ id")
    return value
