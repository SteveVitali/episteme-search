"""Accounts: the sign-in decision, the sign-up gates and the ban list (spec Part 08 §8.1; Part 02 §2.11; Part 03
§3.6.1; REQ-C6-03, REQ-C6-04, REQ-C6-05, REQ-B2-28, REQ-B2-44).

**The decision** (§8.1 callback step 5, in this order): a ``type`` other than ``User`` is refused; a live ``abuse`` ban
is refused; an account with the GitHub id signs in (``github_login`` and ``last_sign_in_at`` refreshed: the account
key is the numeric id, the login a display value that follows renames); a live ``deletion_cooldown`` ban is refused,
naming the reopening time; anything else goes to the sign-up gates. ``decide`` is that table.

**The sign-up gates** (§8.1's table): 1 ``signup_open``; 2 ``type == "User"``; 3 no live ban; 4 the GitHub account's
age, ``now - created_at >= signup_min_github_age_days`` (``eligible_at`` names the date; the GitHub date is never
stored); 5 the two boxes; 6 and 7 the GCRA classes ``signup_ip`` and ``signup_global``, charged at submit in that order
(``charge_signup``), with their values from ``config/quotas.toml``'s ``[service]`` table through M0.2's loader. Only
then does ``create_account`` insert the row: ``tos_version`` (the terms version in force), ``tos_accepted_at`` and
``eligibility_affirmed_at``, and nothing from GitHub but the id and the login. It relies on
``accounts.github_user_id`` being unique: a lost race signs in to the existing row.

**The pending identity** (``__Host-es_signup``, 15 minutes): ``base64url(payload) "." base64url(HMAC-SHA-256(cookie_key,
"signup|" ‖ payload))``, payload being JSON ``{github_id, login, issued_at, nonce}``. The nonce is the sign-up form's
CSRF binding (§8.2).

**Bans** (``banned_identities``): keyed by ``identity_hash`` = ``HMAC-SHA-256(identity_key, "gh:" ‖ decimal id)``; live
means ``expires_at > now()`` on the database clock. ``upsert_ban`` is the one writer (M4b.2's self-deletion and M4b.4's
``account terminate`` call it): a cooldown expires at the next 00:00 UTC, an ``abuse`` ban 12 months on (Part 02
§2.12); a second ban on one identity keeps the later ``expires_at``, and ``abuse`` replaces ``deletion_cooldown``,
never the reverse. An expired row (not yet purged) counts for nothing: the new ban replaces it whole. Expired rows are
deleted hourly by ``purge_limits`` (``es.shell.purge``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

import psycopg

from es.config.quotas import Quotas
from es.shell.client_ip import ClientAddress
from es.shell.limits import (
    GLOBAL_SIGNUP_SUBJECT,
    SIGNUP_GLOBAL,
    SIGNUP_IP,
    gcra,
    signup_global_limit,
    signup_ip_limit,
)
from es.shell.oauth import b64url

__all__ = [
    "MIN_AGE_KEY",
    "OPEN_KEY",
    "SIGNUP_COOKIE",
    "SIGNUP_COOKIE_MAX_AGE_S",
    "TERMS_KEY",
    "Ban",
    "BanReason",
    "Decision",
    "PendingIdentity",
    "SignupPolicy",
    "SignupRefusal",
    "charge_signup",
    "create_account",
    "decide",
    "decode_pending",
    "eligible_at",
    "encode_pending",
    "identity_hash",
    "live_ban",
    "refresh_sign_in",
    "signup_policy",
    "terms_in_force",
    "upsert_ban",
]

SIGNUP_COOKIE: Final = "__Host-es_signup"
SIGNUP_COOKIE_MAX_AGE_S: Final = 900  # §8.1: refused 15 minutes after issued_at
OPEN_KEY: Final = "signup_open"
MIN_AGE_KEY: Final = "signup_min_github_age_days"
TERMS_KEY: Final = "terms_version"
_NONCE_BYTES: Final = 16
_SKEW: Final = timedelta(seconds=60)  # an issued_at this far ahead of the clock is still taken (two API workers)


# ---- bans -------------------------------------------------------------------------------------------------------


class BanReason(StrEnum):
    ABUSE = "abuse"
    DELETION_COOLDOWN = "deletion_cooldown"


@dataclass(frozen=True, slots=True)
class Ban:
    reason: BanReason
    expires_at: datetime


def identity_hash(identity_key: bytes, github_id: int) -> bytes:
    """``banned_identities.github_id_hash``: ``HMAC-SHA-256(identity_key, "gh:" ‖ decimal id)``."""
    if not identity_key:
        raise ValueError("identity_key is empty")
    if github_id <= 0:
        raise ValueError("a GitHub id is a positive integer")
    return hmac.new(identity_key, b"gh:" + str(github_id).encode("ascii"), hashlib.sha256).digest()


async def live_ban(conn: psycopg.AsyncConnection[Any], github_id_hash: bytes) -> Ban | None:
    """The identity's live ban, or ``None`` (live: ``expires_at > now()``)."""
    row = await (
        await conn.execute(
            "SELECT reason, expires_at FROM banned_identities WHERE github_id_hash = %s AND expires_at > now()",
            [github_id_hash],
        )
    ).fetchone()
    return None if row is None else Ban(BanReason(row[0]), row[1])


# The new ban's expiry by reason: the next 00:00 UTC for a cooldown (§8.1), 12 months for abuse (Part 02 §2.12).
_EXPIRY = {
    BanReason.DELETION_COOLDOWN: "date_trunc('day', now(), 'UTC') + interval '24 hours'",
    BanReason.ABUSE: "now() + interval '12 months'",
}
# §8.1 "Ban upsert" (O1): a live row keeps the later expires_at, and abuse wins over a cooldown in either order; an
# expired row is replaced whole. banned_at is the time the row's current reason began.
_UPSERT = """INSERT INTO banned_identities AS b (github_id_hash, reason, banned_at, expires_at)
VALUES (%(hash)s, %(reason)s, now(), {expiry})
ON CONFLICT (github_id_hash) DO UPDATE SET
  reason = CASE WHEN b.expires_at <= now() THEN excluded.reason
                WHEN 'abuse' IN (b.reason, excluded.reason) THEN 'abuse'
                ELSE 'deletion_cooldown' END,
  banned_at = CASE WHEN b.expires_at <= now() OR (excluded.reason = 'abuse' AND b.reason <> 'abuse') THEN now()
                   ELSE b.banned_at END,
  expires_at = CASE WHEN b.expires_at <= now() THEN excluded.expires_at
                    ELSE greatest(b.expires_at, excluded.expires_at) END
RETURNING reason, expires_at"""


async def upsert_ban(conn: psycopg.AsyncConnection[Any], github_id_hash: bytes, reason: BanReason) -> Ban:
    """Write a ban by §8.1's upsert rule; the identity's ban as it now stands."""
    sql = _UPSERT.format(expiry=_EXPIRY[BanReason(reason)])
    row = await (await conn.execute(sql, {"hash": github_id_hash, "reason": str(reason)})).fetchone()
    if row is None:  # pragma: no cover - an upsert with RETURNING always returns its row
        raise RuntimeError("the ban upsert returned no row")
    return Ban(BanReason(row[0]), row[1])


# ---- the decision -----------------------------------------------------------------------------------------------


class Decision(StrEnum):
    REFUSED_TYPE = "refused-type"
    REFUSED_ABUSE = "refused-abuse"
    SIGN_IN = "sign-in"
    REFUSED_COOLDOWN = "refused-cooldown"
    SIGN_UP = "sign-up"


def decide(user_type: str, ban: Ban | None, *, account_exists: bool) -> Decision:
    """§8.1 callback step 5's table, in its order."""
    if user_type != "User":
        return Decision.REFUSED_TYPE
    if ban is not None and ban.reason is BanReason.ABUSE:
        return Decision.REFUSED_ABUSE
    if account_exists:
        return Decision.SIGN_IN
    if ban is not None:
        return Decision.REFUSED_COOLDOWN
    return Decision.SIGN_UP


async def refresh_sign_in(conn: psycopg.AsyncConnection[Any], github_id: int, login: str) -> UUID | None:
    """An existing account signs in: its ``github_login`` follows the GitHub login and ``last_sign_in_at`` is now.
    ``None`` when no account has the id."""
    row = await (
        await conn.execute(
            "UPDATE accounts SET github_login = %s, last_sign_in_at = now() WHERE github_user_id = %s "
            "RETURNING account_id",
            [login, github_id],
        )
    ).fetchone()
    return None if row is None else row[0]


# ---- the sign-up policy -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SignupPolicy:
    """Gates 1 and 4's ``policy_config`` values and the terms version gate 5 records. ``open`` is false when sign-up
    cannot proceed: ``signup_open`` false or unset, or the age or the terms version unset (no default is guessed)."""

    open: bool
    min_age_days: int | None
    terms_version: str | None


def terms_in_force(value: Any, now: datetime) -> str | None:
    """The Terms version an acceptance records now (§8.8): ``next`` from ``next_effective_at`` on, else ``current``.
    ``None`` for a value that is not §8.8's object (M4b.3 owns its writer)."""
    if not isinstance(value, dict):
        return None
    current, upcoming, effective = value.get("current"), value.get("next"), value.get("next_effective_at")
    if isinstance(upcoming, str) and upcoming and isinstance(effective, str):
        try:
            at = datetime.fromisoformat(effective)
        except ValueError:
            at = None
        if at is not None and at.tzinfo is not None and now >= at:
            return upcoming
    return current if isinstance(current, str) and current else None


async def signup_policy(conn: psycopg.AsyncConnection[Any], now: datetime) -> SignupPolicy:
    rows = await (
        await conn.execute(
            "SELECT key, value FROM policy_config WHERE key = ANY(%s)", [[OPEN_KEY, MIN_AGE_KEY, TERMS_KEY]]
        )
    ).fetchall()
    values = dict(rows)
    min_age = values.get(MIN_AGE_KEY)
    if not isinstance(min_age, int) or isinstance(min_age, bool) or min_age < 0:
        min_age = None
    terms = terms_in_force(values.get(TERMS_KEY), now)
    is_open = values.get(OPEN_KEY) is True and min_age is not None and terms is not None
    return SignupPolicy(is_open, min_age, terms)


def eligible_at(created_at: datetime, min_age_days: int) -> datetime:
    """Gate 4: the first instant the GitHub account is old enough."""
    return created_at + timedelta(days=min_age_days)


# ---- the pending identity ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PendingIdentity:
    github_id: int
    login: str
    issued_at: int  # seconds since the epoch
    nonce: str

    @classmethod
    def issue(cls, github_id: int, login: str, now: datetime) -> PendingIdentity:
        return cls(github_id, login, int(now.timestamp()), b64url(secrets.token_bytes(_NONCE_BYTES)))


def _mac(cookie_key: bytes, payload: bytes) -> bytes:
    if not cookie_key:
        raise ValueError("cookie_key is empty")
    return hmac.new(cookie_key, b"signup|" + payload, hashlib.sha256).digest()


def encode_pending(cookie_key: bytes, pending: PendingIdentity) -> str:
    payload = json.dumps(
        {
            "github_id": pending.github_id,
            "login": pending.login,
            "issued_at": pending.issued_at,
            "nonce": pending.nonce,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return f"{b64url(payload)}.{b64url(_mac(cookie_key, payload))}"


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def decode_pending(  # noqa: PLR0911 -- one return per reason the cookie is refused
    cookie_key: bytes, value: str | None, now: datetime
) -> PendingIdentity | None:
    """The cookie's identity when its MAC holds and it is less than 15 minutes old; otherwise ``None``."""
    if not value or value.count(".") != 1:
        return None
    body, mac = value.split(".")
    try:
        payload, sent = _unb64(body), _unb64(mac)
    except ValueError:
        return None
    if not hmac.compare_digest(sent, _mac(cookie_key, payload)):
        return None
    try:
        data = json.loads(payload)
        pending = PendingIdentity(data["github_id"], data["login"], data["issued_at"], data["nonce"])
    except ValueError, KeyError, TypeError:
        return None
    fields = (pending.github_id, pending.issued_at, pending.login, pending.nonce)
    if not (isinstance(fields[0], int) and isinstance(fields[1], int) and isinstance(fields[2], str)):
        return None
    if not isinstance(fields[3], str) or not fields[3] or isinstance(fields[0], bool) or fields[0] <= 0:
        return None
    issued = datetime.fromtimestamp(pending.issued_at, UTC)
    if issued > now + _SKEW or now - issued >= timedelta(seconds=SIGNUP_COOKIE_MAX_AGE_S):
        return None
    return pending


# ---- gates 6 and 7, and the insert ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SignupRefusal:
    """Gate 6 (``signup_ip``) or 7 (``signup_global``) refused; ``retry_after`` in seconds."""

    gate: int
    retry_after: int


async def charge_signup(
    conn: psycopg.AsyncConnection[Any], address: ClientAddress | None, ip_key: bytes, quotas: Quotas
) -> SignupRefusal | None:
    """Charge gate 6, then gate 7, each one autocommitted GCRA statement (§8.5). A non-global caller (``address`` is
    ``None``) is not a client: the per-IP gate skips it, the global one does not. A gate-7 refusal keeps gate 6's
    charge: both are charged at submit, in that order."""
    if conn.autocommit is not True:
        raise RuntimeError("sign-up charges need an autocommit connection (§8.5)")
    if address is not None:
        result = await gcra(conn, address.subject(ip_key), SIGNUP_IP, signup_ip_limit(quotas.service))
        if not result.admitted:
            return SignupRefusal(6, result.retry_after or 1)
    result = await gcra(conn, GLOBAL_SIGNUP_SUBJECT, SIGNUP_GLOBAL, signup_global_limit(quotas.service))
    if not result.admitted:
        return SignupRefusal(7, result.retry_after or 1)
    return None


async def create_account(
    conn: psycopg.AsyncConnection[Any], *, github_id: int, login: str, tos_version: str
) -> tuple[UUID, bool]:
    """Insert the account (gate 5's three fields; no GitHub date); ``(account_id, True)``. A lost race signs in to the
    row that won (``(account_id, False)``)."""
    row = await (
        await conn.execute(
            "INSERT INTO accounts (account_id, github_user_id, github_login, tos_version, tos_accepted_at, "
            "eligibility_affirmed_at) VALUES (uuidv7(), %s, %s, %s, now(), now()) "
            "ON CONFLICT (github_user_id) DO NOTHING RETURNING account_id",
            [github_id, login, tos_version],
        )
    ).fetchone()
    if row is not None:
        return row[0], True
    existing = await refresh_sign_in(conn, github_id, login)
    if existing is None:  # pragma: no cover - the conflicting row cannot vanish before the update in practice
        raise RuntimeError("the account that won the race is gone")
    return existing, False
