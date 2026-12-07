"""Cursors and the parameter hash of Part 01 §1.6.4 and Part 05 §5.7.1 (REQ-B1-08, REQ-C1-23).

Two codecs, both opaque base64url strings (no padding) whose decoded text starts with a version prefix:

- **Frozen-set cursors** (EP-01, EP-04): ``v1s:<set_id>.<rank>.<params hash>``, the set, the rank of the item the
  cursor follows and the hash of the request's parameters (§5.7.1). The set also belongs to one account; the store
  checks that (``es.search.frozen``).
- **Keyset cursors** (EP-07, EP-09, EP-13): ``v1k:`` and a JSON array ``[endpoint id, sort key, params hash]``, the
  endpoint, the sort key of the item the cursor follows (its values, the id last) and the hash. M4a.1 and M4a.2 use
  this codec for their keyset lists; EP-13's signed cursor (Part 07 §7.7) wraps it.

``params_hash`` is the SHA-256 of the canonical JSON of the endpoint id and every parameter except ``first`` and
``after``, with defaults filled in (§5.7.1), so a client may change its page size while paging and any other change of
parameters is refused. Every failure to decode, and every mismatch, is the one problem ``invalid-cursor``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from es.api.problems import ProblemError

__all__ = [
    "FROZEN_PREFIX",
    "KEYSET_PREFIX",
    "PAGING_PARAMETERS",
    "FrozenCursor",
    "InvalidCursorError",
    "KeysetCursor",
    "invalid_cursor",
    "params_hash",
    "same_hash",
]

FROZEN_PREFIX = "v1s:"
KEYSET_PREFIX = "v1k:"
PAGING_PARAMETERS = frozenset({"first", "after"})  # never part of the hash (§1.6.4)
HASH_BYTES = 32
MAX_CURSOR_CHARS = 1024  # well above any cursor this codec writes; a longer string is refused before decoding

_FROZEN = re.compile(r"^v1s:([0-9a-f]{32})\.([1-9][0-9]{0,5})\.([0-9a-f]{64})$")


class InvalidCursorError(ValueError):
    """A cursor that does not decode, or that names another endpoint, set, account or parameter set."""


def invalid_cursor() -> ProblemError:
    """400 ``invalid-cursor`` (§1.7): one answer for a malformed, mismatched, foreign, expired or vanished cursor."""
    return ProblemError("invalid-cursor", "The cursor is malformed, expired, or was issued for other parameters.")


def _canonical(value: Any) -> Any:
    """A parameter value in its canonical JSON form: an instant as RFC 3339 UTC to the microsecond, a UUID as text."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date | UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _canonical(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_canonical(v) for v in value]
    return value


def params_hash(endpoint_id: int, params: Mapping[str, Any]) -> bytes:
    """SHA-256 of the canonical JSON (sorted keys, no spaces, UTF-8) of the endpoint id and every parameter but
    ``first`` and ``after``. ``params`` holds every parameter with its default filled in."""
    kept = {k: _canonical(v) for k, v in params.items() if k not in PAGING_PARAMETERS}
    text = json.dumps({"endpoint": endpoint_id, "params": kept}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).digest()


def _encode(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _decode(cursor: str, prefix: str) -> str:
    if not cursor or len(cursor) > MAX_CURSOR_CHARS or not re.fullmatch(r"[A-Za-z0-9_-]+", cursor):
        raise InvalidCursorError("not a base64url string")
    try:
        text = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8")
    except binascii.Error, UnicodeDecodeError, ValueError:
        raise InvalidCursorError("not base64url text") from None
    if _encode(text) != cursor:  # one encoding per cursor: no padding, no non-canonical trailing bits
        raise InvalidCursorError("not the canonical encoding")
    if not text.startswith(prefix):
        raise InvalidCursorError("another cursor kind")
    return text


def same_hash(a: bytes, b: bytes) -> bool:
    return hmac.compare_digest(a, b)


@dataclass(frozen=True, slots=True)
class FrozenCursor:
    """A position in a frozen set: after the item at ``rank`` (1-based) of set ``set_id``."""

    set_id: UUID
    rank: int
    params_hash: bytes

    def __post_init__(self) -> None:
        if self.rank < 1 or len(self.params_hash) != HASH_BYTES:
            raise ValueError("a frozen-set cursor names a rank from 1 and a 32-byte hash")

    def encode(self) -> str:
        return _encode(f"{FROZEN_PREFIX}{self.set_id.hex}.{self.rank}.{self.params_hash.hex()}")

    @classmethod
    def decode(cls, cursor: str) -> FrozenCursor:
        match = _FROZEN.fullmatch(_decode(cursor, FROZEN_PREFIX))
        if match is None:
            raise InvalidCursorError("not a frozen-set cursor")
        return cls(UUID(hex=match[1]), int(match[2]), bytes.fromhex(match[3]))


type SortValue = str | int


@dataclass(frozen=True, slots=True)
class KeysetCursor:
    """A position in a keyset list of ``endpoint_id``: after the item whose sort key is ``key``."""

    endpoint_id: int
    key: tuple[SortValue, ...]
    params_hash: bytes

    def __post_init__(self) -> None:
        if not self.key or len(self.params_hash) != HASH_BYTES:
            raise ValueError("a keyset cursor names a sort key and a 32-byte hash")

    def encode(self) -> str:
        payload = json.dumps(  # raw UTF-8, not \u escapes: a long non-ASCII sort value stays within the cap
            [self.endpoint_id, list(self.key), self.params_hash.hex()], separators=(",", ":"), ensure_ascii=False
        )
        return _encode(KEYSET_PREFIX + payload)

    @classmethod
    def decode(cls, cursor: str, *, endpoint_id: int, key_types: Sequence[type]) -> KeysetCursor:
        """Decode a cursor of ``endpoint_id`` whose sort key has ``key_types``; anything else is invalid."""
        text = _decode(cursor, KEYSET_PREFIX)
        try:
            endpoint, key, digest = json.loads(text.removeprefix(KEYSET_PREFIX))
            raw = bytes.fromhex(digest)
        except ValueError, TypeError:
            raise InvalidCursorError("not a keyset cursor") from None
        if endpoint != endpoint_id or type(endpoint) is not int:
            raise InvalidCursorError("a cursor of another endpoint")
        if not isinstance(key, list) or len(key) != len(key_types):
            raise InvalidCursorError("a sort key of another shape")
        if any(type(v) is not t for v, t in zip(key, key_types, strict=True)) or len(raw) != HASH_BYTES:
            raise InvalidCursorError("a sort key of another type")
        return cls(endpoint, tuple(key), raw)
