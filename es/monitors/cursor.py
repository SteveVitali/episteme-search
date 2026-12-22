"""EP-13's signed cursor (spec Part 07 §7.7; Part 01 §1.6.4; Part 09 §9.8 ``cursor_key``; REQ-C5-15; ADR-062).

The layout (§7.7's table, O1 settled here) is 52 bytes, encoded as base64url without padding:

| Field | Bytes |
|---|---|
| the prefix ``v1k:`` | 4 |
| ``monitor_id`` (the UUID's 16 bytes) | 16 |
| ``match_seq`` (unsigned, big-endian) | 8 |
| ``issued_at`` (Unix seconds, unsigned, big-endian) | 8 |
| tag: the first 16 bytes of HMAC-SHA256(``cursor_key``, the 36 bytes before it) | 16 |

A cursor of another length, prefix or tag, of another monitor, or whose ``issued_at`` is more than 30 days before the
reading's clock is refused with the one ``InvalidCursorError`` (400 ``invalid-cursor``). The clock is the database's
(I-12), read in EP-13's snapshot. Rotating ``cursor_key`` invalidates every open cursor (S-78); the client restarts
without one. ``resume_after`` of a delivery (M4a.4) and of the ping use the same codec.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import struct
from dataclasses import dataclass
from uuid import UUID

from es.api.cursors import KEYSET_PREFIX, InvalidCursorError
from es.config.secrets import SecretFiles

__all__ = ["CURSOR_KEY_FILE", "LIFETIME_S", "MatchCursor", "load_cursor_key"]

CURSOR_KEY_FILE = "es-app-keys.cursor_key"  # §9.8: its own member file, mounted in the api
LIFETIME_S = 30 * 86_400  # §7.7: an issued_at more than 30 days old is invalid-cursor
_PREFIX = KEYSET_PREFIX.encode("ascii")
_BODY = struct.Struct(">16sQQ")  # monitor, match_seq, issued_at
_TAG = 16
_LENGTH = len(_PREFIX) + _BODY.size + _TAG  # 52 bytes
_CHARS = -(-_LENGTH * 4 // 3)  # 70 characters without padding
_ALPHABET = re.compile(r"[A-Za-z0-9_-]+")


def load_cursor_key(files: SecretFiles) -> bytes:
    """``cursor_key``; ``SecretMissingError`` when its file is absent (the api refuses to start)."""
    return files.require(CURSOR_KEY_FILE)


def _tag(key: bytes, signed: bytes) -> bytes:
    return hmac.new(key, signed, hashlib.sha256).digest()[:_TAG]


@dataclass(frozen=True, slots=True)
class MatchCursor:
    """A position in one monitor's matches: after ``match_seq``; ``issued_at`` in Unix seconds."""

    monitor_id: UUID
    match_seq: int
    issued_at: int

    def encode(self, key: bytes) -> str:
        signed = _PREFIX + _BODY.pack(self.monitor_id.bytes, self.match_seq, self.issued_at)
        return base64.urlsafe_b64encode(signed + _tag(key, signed)).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, key: bytes, cursor: str, *, monitor_id: UUID, now: int) -> MatchCursor:
        """The cursor ``cursor`` names, checked against ``monitor_id`` and the clock ``now`` (Unix seconds)."""
        if len(cursor) != _CHARS or not _ALPHABET.fullmatch(cursor):
            raise InvalidCursorError("not a match cursor")
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        except binascii.Error, ValueError:
            raise InvalidCursorError("not base64url") from None
        if len(raw) != _LENGTH or base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != cursor:
            raise InvalidCursorError("not the canonical encoding")
        signed, tag = raw[:-_TAG], raw[-_TAG:]
        if not signed.startswith(_PREFIX):
            raise InvalidCursorError("another cursor kind")
        if not hmac.compare_digest(tag, _tag(key, signed)):
            raise InvalidCursorError("a bad tag")
        monitor, match_seq, issued_at = _BODY.unpack(signed[len(_PREFIX) :])
        if UUID(bytes=monitor) != monitor_id:
            raise InvalidCursorError("a cursor of another monitor")
        if issued_at < now - LIFETIME_S:
            raise InvalidCursorError("older than 30 days")
        return cls(monitor_id, match_seq, issued_at)
