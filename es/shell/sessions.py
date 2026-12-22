"""Console sessions (spec Part 08 §8.2 "Session"; REQ-C6-06): the mint (M4b.1), validation, the deletions and
``purge_sessions`` (M4b.2).

A session is a row, not a signed value: ``__Host-es_session`` carries 32 random bytes (base64url), and
``console_sessions`` keeps only ``session_hash`` = SHA-256 of the token, with ``expires_at = created_at + 8 h``.
There is no session-signing key; signing everyone out is ``DELETE FROM console_sessions`` (RB-6).

``mint_session`` runs at every sign-in, in one transaction: it deletes the session the old cookie names, if any (O1),
and inserts the new row. ``session_cookie`` is the ``Set-Cookie`` value: ``Secure; HttpOnly; SameSite=Lax; Path=/``
and no ``Max-Age``.

``validate_session`` reads the row the cookie's hash names, with its account, on the database clock: valid while
``now() < expires_at`` (absolute, 8 h) and ``now() < last_seen_at + 30 min`` (idle). It writes ``last_seen_at`` at
most once a minute. The cookie carries the token, never the hash, so a stolen ``session_hash`` hashes to nothing.

The deletions (§8.2 "Deleted"): ``end_session`` (sign-out, one row) and ``end_account_sessions`` (all of an account's
rows: "sign out everywhere", and the hook that M4b.4's ``account suspend`` calls). Account deletion removes them by the
foreign key's cascade. ``PURGE_SESSIONS_SQL`` is the 15-minute ``purge_sessions`` job's statement (Part 03 §3.6.1;
``es.shell.purge``): expired or idle rows.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

import psycopg

from es.shell.oauth import b64url

__all__ = [
    "ABSOLUTE",
    "IDLE",
    "PURGE_SESSIONS_SQL",
    "SESSION_COOKIE",
    "TOKEN_BYTES",
    "SessionAccount",
    "end_account_sessions",
    "end_session",
    "mint_session",
    "session_cookie",
    "session_hash",
    "validate_session",
]

SESSION_COOKIE: Final = "__Host-es_session"
TOKEN_BYTES: Final = 32
# §8.2's lifetimes, as the statements below spell them: absolute 8 h (expires_at = created_at + 8 h), idle 30 min
# (valid while now() < last_seen_at + 30 min), and last_seen_at written at most once a minute.
ABSOLUTE: Final = "8 hours"
IDLE: Final = "30 minutes"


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
            "VALUES (%s, %s, now(), now(), now() + interval '8 hours')",
            [session_hash(token), account_id],
        )
    return token


def session_cookie(token: str) -> str:
    return f"{SESSION_COOKIE}={token}; Secure; HttpOnly; SameSite=Lax; Path=/"


@dataclass(frozen=True, slots=True)
class SessionAccount:
    """A valid session and the account it signs in: what every signed-in page reads."""

    session_hash: bytes
    account_id: UUID
    login: str
    status: str  # active | suspended
    suspended_at: datetime | None
    suspended_reason: str | None
    plan: str
    created_at: datetime
    tos_version: str = "pre-launch"  # the Terms version the account accepted (§8.8; M4b.3's acceptance page)

    @property
    def suspended(self) -> bool:
        return self.status == "suspended"


_VALIDATE = """SELECT s.session_hash, a.account_id, a.github_login, a.status::text, a.suspended_at, a.suspended_reason,
       a.plan, a.created_at, s.last_seen_at < now() - interval '60 seconds', a.tos_version
FROM console_sessions s JOIN accounts a USING (account_id)
WHERE s.session_hash = %s AND now() < s.expires_at AND now() < s.last_seen_at + interval '30 minutes'"""
_SEEN = """UPDATE console_sessions SET last_seen_at = now()
WHERE session_hash = %s AND last_seen_at < now() - interval '60 seconds'"""
PURGE_SESSIONS_SQL: Final = (
    "DELETE FROM console_sessions WHERE expires_at <= now() OR last_seen_at + interval '30 minutes' <= now()"
)


async def validate_session(conn: psycopg.AsyncConnection[Any], token: str | None) -> SessionAccount | None:
    """The session ``token`` names and its account, or ``None`` (no cookie, no row, expired or idle). A valid
    session's ``last_seen_at`` moves to ``now()`` when it is more than a minute old."""
    if not token:
        return None
    digest = session_hash(token)
    row = await (await conn.execute(_VALIDATE, [digest])).fetchone()
    if row is None:
        return None
    if row[8]:
        await conn.execute(_SEEN, [digest])
    return SessionAccount(bytes(row[0]), row[1], str(row[2]), str(row[3]), row[4], row[5], str(row[6]), row[7],
                          str(row[9]))  # fmt: skip


async def end_session(conn: psycopg.AsyncConnection[Any], token: str | None) -> None:
    """Sign-out: the one row the cookie names."""
    if token:
        await conn.execute("DELETE FROM console_sessions WHERE session_hash = %s", [session_hash(token)])


async def end_account_sessions(conn: psycopg.AsyncConnection[Any], account_id: UUID) -> int:
    """Every session of the account: "sign out everywhere", and suspension's hook (M4b.4's ``account suspend`` calls
    it in its own transaction). Returns the number of rows deleted."""
    cur = await conn.execute("DELETE FROM console_sessions WHERE account_id = %s", [account_id])
    return max(cur.rowcount, 0)
