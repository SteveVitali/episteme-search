"""API keys (spec Part 08 §8.3, Part 03 §3.9.6; 17_F2 D1; REQ-C6-09, REQ-C6-10, REQ-C6-12, REQ-F2-11).

**Format.** ``esk_`` + 43 base62 characters drawn from 256 random bits (alphabet ``0-9A-Za-z`` in value order,
left-padded with ``0``) + a 6-character checksum, the CRC32 of the 43 ASCII characters in base62, left-padded: 53
characters, matched by the scanner regex ``\\besk_[0-9A-Za-z]{49}\\b``. ``display_prefix`` is the first 12
characters; ``secret_sha256`` is SHA-256 of the UTF-8 bytes of the whole key (prefix included, never normalized; no
pepper, no slow hash: the secret has full entropy). Only the hash and the prefix are stored; the key itself exists
once, in the answer to its creation.

**Lookup.** ``PgKeyStore.lookup`` runs §8.3's one statement, by hash, joined to the account and the successor's
prefix. Nothing caches keys, so a revocation holds from the next request. ``well_formed`` runs first and reads no
database: a malformed key or a wrong checksum never costs a statement.

**Mint.** ``mint_key`` is the one create path (the console reuses it at M4b.2; before it, ``es-admin key create``):
a name of 1 to 40 characters, a non-empty subset of the six scopes (all six by default), an optional expiry of 30, 90
or 365 days, refused at the account's ``keys_active`` keys in ``active`` (read through M0.2's ``config/quotas.toml``
loader, by ``accounts.plan``) under ``SELECT … FOR UPDATE`` on the account row, so two concurrent creations cannot
pass the cap together. A creation that passes the cap is charged to the account's ``key_mint`` GCRA class (§8.3, §8.5
class 2; M1.2b) inside the same transaction, so a creation refused or rolled back later gives its charge back.

**Rotate** (M4b.2, §8.3 "Operations"): ``rotate_key`` takes an ``active``, unexpired key of a non-suspended account
and, in one transaction, charges ``key_mint``, inserts the successor (same name, scopes and ``expires_at``) first,
then ``UPDATE … SET status = 'rotating', grace_until = now() + 7 days, replaced_by = <successor> … WHERE status =
'active'``; 0 rows rolls back. Both keys work through the grace (authentication refuses ``rotating`` at or past
``grace_until``, and the daily ``key_expiry`` job ends it); the successor counts toward ``keys_active``, the rotating
key does not, so a rotation needs no cap check. The successor's secret is returned once, as a creation's is.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import psycopg
from psycopg_pool import AsyncConnectionPool

from es.api.registry import Scope
from es.config.quotas import Quotas, load_quotas

__all__ = [
    "ALL_SCOPES",
    "ALPHABET",
    "EXPIRY_DAYS",
    "KEY_LENGTH",
    "LOOKUP_SQL",
    "SCANNER_REGEX",
    "KeyRecord",
    "KeyStore",
    "MintError",
    "MintedKey",
    "PgKeyStore",
    "checksum",
    "display_prefix",
    "generate_key",
    "mint_key",
    "rotate_key",
    "secret_sha256",
    "well_formed",
]

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
PREFIX = "esk_"
BODY_LENGTH = 43
CHECKSUM_LENGTH = 6
KEY_LENGTH = len(PREFIX) + BODY_LENGTH + CHECKSUM_LENGTH  # 53
DISPLAY_PREFIX_LENGTH = 12
SCANNER_REGEX = re.compile(r"\besk_[0-9A-Za-z]{49}\b")
_KEY = re.compile(r"esk_(?P<body>[0-9A-Za-z]{43})(?P<checksum>[0-9A-Za-z]{6})")
ALL_SCOPES: tuple[str, ...] = tuple(s.value for s in Scope)  # §1.3.2's closed list, in its order
EXPIRY_DAYS = frozenset({30, 90, 365})
NAME_MAX = 40


def _base62(value: int, width: int) -> str:
    digits: list[str] = []
    while value:
        value, digit = divmod(value, 62)
        digits.append(ALPHABET[digit])
    text = "".join(reversed(digits))
    if len(text) > width:
        raise ValueError(f"{width} base62 characters cannot hold the value")
    return text.rjust(width, "0")


def checksum(body: str) -> str:
    """The CRC32 of the 43 ASCII characters, in base62, left-padded with ``0`` to 6 characters."""
    return _base62(zlib.crc32(body.encode("ascii")), CHECKSUM_LENGTH)


def generate_key() -> str:
    """A new key: 256 bits from the operating system's CSPRNG as 43 base62 characters, then the checksum."""
    body = _base62(int.from_bytes(secrets.token_bytes(32), "big"), BODY_LENGTH)
    return PREFIX + body + checksum(body)


def well_formed(key: str) -> bool:
    """The format and the checksum hold (no database read; §8.3)."""
    match = _KEY.fullmatch(key)
    return match is not None and checksum(match["body"]) == match["checksum"]


def display_prefix(key: str) -> str:
    return key[:DISPLAY_PREFIX_LENGTH]


def secret_sha256(key: str) -> bytes:
    """SHA-256 of the UTF-8 bytes of the whole key (32 raw bytes; hex equals Episteme's ``ApiKeySecrets.hash``)."""
    return hashlib.sha256(key.encode("utf-8")).digest()


# ---- the lookup -----------------------------------------------------------------------------------------------------

# §8.3's statement, verbatim but for the placeholder's spelling.
LOOKUP_SQL = """SELECT k.key_id, k.account_id, k.status, k.scopes, k.name, k.display_prefix, k.created_at,
       k.last_used_at, k.expires_at, k.grace_until, s.display_prefix AS successor_prefix,
       a.status AS account_status, a.plan, a.tos_version
FROM api_keys k JOIN accounts a USING (account_id) LEFT JOIN api_keys s ON s.key_id = k.replaced_by
WHERE k.secret_sha256 = %s"""


@dataclass(frozen=True)
class KeyRecord:
    """One row of the lookup: the key, its account's state and plan, and its successor's prefix (a rotation)."""

    key_id: UUID
    account_id: UUID
    status: str  # active | rotating | revoked | expired
    scopes: frozenset[str]
    name: str
    display_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    grace_until: datetime | None
    successor_prefix: str | None
    account_status: str  # active | suspended
    plan: str
    tos_version: str

    @classmethod
    def from_row(cls, row: Sequence[Any]) -> KeyRecord:
        values = list(row)
        values[2] = str(values[2])
        values[3] = frozenset(str(s) for s in values[3])
        values[11] = str(values[11])
        return cls(*values)

    def usable_at(self, now: datetime) -> bool:
        """§8.3: authentication does not wait for the daily job. ``revoked`` and ``expired`` are final; a key past
        ``expires_at`` is refused at once, and a ``rotating`` key at or past ``grace_until``."""
        if self.status not in ("active", "rotating"):
            return False
        if self.expires_at is not None and self.expires_at <= now:
            return False
        return self.status == "active" or (self.grace_until is not None and now < self.grace_until)


class KeyStore(Protocol):
    async def lookup(self, secret_hash: bytes) -> KeyRecord | None:
        """The key with this ``secret_sha256``, or ``None``: one statement."""
        ...


class PgKeyStore:
    """The lookup on the API's pool (autocommit connections, so the lookup is the one statement it sends)."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self.pool = pool

    async def lookup(self, secret_hash: bytes) -> KeyRecord | None:
        async with self.pool.connection() as conn:
            row = await (await conn.execute(LOOKUP_SQL, [secret_hash])).fetchone()
        return None if row is None else KeyRecord.from_row(row)


# ---- the mint function ----------------------------------------------------------------------------------------------


class MintError(ValueError):
    """The creation or rotation is refused (nothing was written): a bad name, scopes or expiry, no such account or key,
    the cap, or ``key_mint`` (then ``retry_after`` is the seconds until one more is allowed)."""

    def __init__(self, message: str, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class MintedKey:
    """A created key. ``key`` is the secret, shown once; it is kept out of ``repr`` so no log line carries it."""

    key: str = field(repr=False)
    key_id: UUID
    display_prefix: str
    account_id: UUID
    scopes: tuple[str, ...]
    expires_at: datetime | None


def _checked(name: str, scopes: Sequence[str], expires_days: int | None) -> tuple[str, ...]:
    if not 1 <= len(name) <= NAME_MAX or name != name.strip() or not name.isprintable():
        raise MintError(f"a key's name is 1 to {NAME_MAX} printable characters without outer spaces")
    unknown = sorted(set(scopes) - set(ALL_SCOPES))
    if unknown or not scopes:
        raise MintError(
            f"scopes are a non-empty subset of {', '.join(ALL_SCOPES)}" + (f"; not {unknown}" if unknown else "")
        )
    if expires_days is not None and expires_days not in EXPIRY_DAYS:
        raise MintError(f"an expiry is one of {sorted(EXPIRY_DAYS)} days")
    return tuple(s for s in ALL_SCOPES if s in set(scopes))


_INSERT = """INSERT INTO api_keys (key_id, account_id, secret_sha256, display_prefix, name, scopes, expires_at)
VALUES (uuidv7(), %(account)s, %(hash)s, %(prefix)s, %(name)s, %(scopes)s,
        CASE WHEN %(days)s::integer IS NULL THEN NULL ELSE now() + make_interval(days => %(days)s::integer) END)
RETURNING key_id, expires_at"""


async def mint_key(
    conn: psycopg.AsyncConnection[Any],
    *,
    account_id: UUID,
    name: str,
    scopes: Sequence[str] = ALL_SCOPES,
    expires_days: int | None = None,
    quotas: Quotas | None = None,
    ip_key: bytes,
) -> MintedKey:
    """Create a key in one transaction (a savepoint inside the caller's). Returns the secret once. ``ip_key`` keys the
    account's ``key_mint`` row (``es-app-keys.ip_key``, through the secret-file reader)."""
    from es.shell.limits import KeyMintRefused, charge_key_mint  # noqa: PLC0415 -- es.shell.limits imports this module

    chosen = _checked(name, scopes, expires_days)
    quotas = quotas or load_quotas()
    async with conn.transaction():
        row = await (
            await conn.execute("SELECT plan FROM accounts WHERE account_id = %s FOR UPDATE", [account_id])
        ).fetchone()
        if row is None:
            raise MintError("no such account")
        plan = str(row[0])
        cap = quotas.plan(plan).integer("keys_active")
        count = await (
            await conn.execute(
                "SELECT count(*) FROM api_keys WHERE account_id = %s AND status = 'active'", [account_id]
            )
        ).fetchone()
        if count is not None and int(count[0]) >= cap:
            raise MintError(f"the account already has {cap} active keys (keys_active)")
        try:
            await charge_key_mint(conn, ip_key, account_id, quotas, plan)
        except KeyMintRefused as exc:
            raise MintError(str(exc), retry_after=exc.retry_after) from None
        key = generate_key()
        inserted = await (
            await conn.execute(
                _INSERT,
                {
                    "account": account_id,
                    "hash": secret_sha256(key),
                    "prefix": display_prefix(key),
                    "name": name,
                    "scopes": list(chosen),
                    "days": expires_days,
                },
            )
        ).fetchone()
    if inserted is None:  # pragma: no cover - RETURNING of a successful INSERT always has a row
        raise RuntimeError("api_keys insert returned no row")
    return MintedKey(key, inserted[0], display_prefix(key), account_id, chosen, inserted[1])


_SUCCESSOR = """INSERT INTO api_keys (key_id, account_id, secret_sha256, display_prefix, name, scopes, expires_at)
SELECT uuidv7(), account_id, %(hash)s, %(prefix)s, name, scopes, expires_at FROM api_keys WHERE key_id = %(old)s
RETURNING key_id, expires_at, scopes"""
_ROTATING = """UPDATE api_keys SET status = 'rotating', grace_until = now() + interval '7 days', replaced_by = %(new)s
WHERE key_id = %(old)s AND status = 'active'"""


class _RolledBack(Exception):
    """The guarded update found no ``active`` row: the transaction rolls back (§8.3)."""


async def rotate_key(
    conn: psycopg.AsyncConnection[Any],
    *,
    account_id: UUID,
    key_id: UUID,
    quotas: Quotas | None = None,
    ip_key: bytes,
) -> MintedKey:
    """Rotate the account's ``active``, unexpired key ``key_id`` in one transaction (a savepoint inside the caller's):
    ``key_mint`` charged, the successor inserted first, then the old key ``rotating`` for 7 days. Returns the
    successor with its secret, once."""
    from es.shell.limits import KeyMintRefused, charge_key_mint  # noqa: PLC0415 -- es.shell.limits imports this module

    quotas = quotas or load_quotas()
    try:
        async with conn.transaction():
            account = await (
                await conn.execute(
                    "SELECT plan, status::text FROM accounts WHERE account_id = %s FOR UPDATE", [account_id]
                )
            ).fetchone()
            if account is None:
                raise MintError("no such account")
            if account[1] != "active":
                raise MintError("a suspended account's keys cannot be rotated")
            old = await (
                await conn.execute(
                    "SELECT 1 FROM api_keys WHERE key_id = %s AND account_id = %s AND status = 'active' "
                    "AND (expires_at IS NULL OR expires_at > now()) FOR UPDATE",
                    [key_id, account_id],
                )
            ).fetchone()
            if old is None:
                raise MintError("only an active, unexpired key can be rotated")
            try:
                await charge_key_mint(conn, ip_key, account_id, quotas, str(account[0]))
            except KeyMintRefused as exc:
                raise MintError(str(exc), retry_after=exc.retry_after) from None
            key = generate_key()
            inserted = await (
                await conn.execute(
                    _SUCCESSOR, {"hash": secret_sha256(key), "prefix": display_prefix(key), "old": key_id}
                )
            ).fetchone()
            if inserted is None:  # pragma: no cover - the old row is locked above
                raise RuntimeError("api_keys successor insert returned no row")
            updated = await conn.execute(_ROTATING, {"new": inserted[0], "old": key_id})
            if updated.rowcount != 1:  # pragma: no cover - the old row is locked and checked above
                raise _RolledBack
    except _RolledBack:  # pragma: no cover
        raise MintError("the key is no longer active") from None
    scopes = tuple(s for s in ALL_SCOPES if s in set(inserted[2]))
    return MintedKey(key, inserted[0], display_prefix(key), account_id, scopes, inserted[1])
