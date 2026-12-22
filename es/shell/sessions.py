"""Console sessions: the mint (spec Part 08 §8.2 "Session"; REQ-C6-06's mint half). M4b.2 completes sessions:
validation with the idle and absolute lifetimes, ``last_seen_at``, sign-out, "sign out everywhere", the deletion
hooks and ``purge_sessions``.

A session is a row, not a signed value: ``__Host-es_session`` carries 32 random bytes (base64url), and
``console_sessions`` keeps only ``session_hash`` = SHA-256 of the token, with ``expires_at = created_at + 8 h``.
There is no session-signing key; signing everyone out is ``DELETE FROM console_sessions`` (RB-6).

``mint_session`` runs at every sign-in, in one transaction: it deletes the session the old cookie names, if any (O1),
and inserts the new row. ``session_cookie`` is the ``Set-Cookie`` value: ``Secure; HttpOnly; SameSite=Lax; Path=/``
and no ``Max-Age``.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any, Final
from uuid import UUID

import psycopg

from es.shell.oauth import b64url

__all__ = [
    "SESSION_COOKIE",
    "TOKEN_BYTES",
    "mint_session",
    "session_cookie",
    "session_hash",
]

SESSION_COOKIE: Final = "__Host-es_session"
TOKEN_BYTES: Final = 32


def session_hash(token: str) -> bytes:
    """``console_sessions.session_hash``: SHA-256 of the cookie's token."""
    return hashlib.sha256(token.encode("ascii", "replace")).digest()


async def mint_session(conn: psycopg.AsyncConnection[Any], account_id: UUID, *, old_token: str | None) -> str:
    """A new session for ``account_id``; the session ``old_token`` named, if any, is deleted. Returns the token."""
    token = b64url(secrets.token_bytes(TOKEN_BYTES))
    async with conn.transaction():
        if old_token:
            await conn.execute("DELETE FROM console_sessions WHERE session_hash = %s", [session_hash(old_token)])
        await conn.execute(
            "INSERT INTO console_sessions (session_hash, account_id, created_at, last_seen_at, expires_at) "
            "VALUES (%s, %s, now(), now(), now() + interval '8 hours')",  # §8.2: created_at + 8 h
            [session_hash(token), account_id],
        )
    return token


def session_cookie(token: str) -> str:
    return f"{SESSION_COOKIE}={token}; Secure; HttpOnly; SameSite=Lax; Path=/"
