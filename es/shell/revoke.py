"""The one revocation function (spec Part 08 §8.3 "States" and "Revoke", §8.4; Part 03 §3.9.6; REQ-C6-15, REQ-F1-12).

``revoke_key`` is the library call every revocation path makes: the URL and plain-HTTP leak paths here (M1.2b), the
GitHub secret-scanning endpoint and the report form (M4b.2, M4b.4), ``es-admin key revoke`` (M4b.4) and the console.
It revokes a **live** key (``active`` or ``rotating``; ``revoked`` and ``expired`` are final), found by its
``secret_sha256`` or its ``key_id``, with one of §3.9.6's reasons, and writes one ``audit_log`` row in the same
transaction, so the two commit together. A key that is not live is left as it is and ``None`` comes back: a repeated
leak or delivery is a no-op. Nothing caches keys, so the revocation holds from the next request.

The safety record (Part 03 §3.11.1, ``op = 'revoke_key'``) is saved inside this function's transaction, after the update
and before the audit row, through ``safety`` (``es.shell.safety.JOURNAL`` by default): a failed upload rolls the
revocation back (§8.4 "Upload failure"), unless ``mirror_later`` (``es-admin key revoke --mirror-later``), which
commits and leaves the upload to the worker. ``account_id``, when given,
limits the match to that account's keys: the console revokes only the signed-in account's own (M4b.2).

The audit row holds the key's ``key_`` id, its display prefix, the previous status, the reason and the caller's
details (a leak's ``source`` and position): never the key, a URL or a query, because the row outlives the request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from es.db.audit import write_audit
from es.ids import IdPrefix, format_id
from es.shell.safety import JOURNAL, SafetyRecords, Upload, save_record

__all__ = ["LIVE_STATUSES", "REVOKED_REASONS", "RevokedKey", "revoke_key"]

# §3.9.6: the CHECK list of api_keys.revoked_reason; "rotation_end" is the daily job's expiry, never a revocation.
REVOKED_REASONS = frozenset(
    {"user", "operator", "leak_github", "leak_reported", "leak_url", "leak_http", "account_deleted"}
)
LIVE_STATUSES = ("active", "rotating")
_FIXED_FIELDS = frozenset({"status", "reason", "display_prefix", "account"})  # the audit row's own; details add to them


@dataclass(frozen=True)
class RevokedKey:
    key_id: UUID
    account_id: UUID
    display_prefix: str
    previous_status: str  # active | rotating


_LOCK_BY_HASH = """SELECT key_id, account_id, display_prefix, status::text FROM api_keys
WHERE secret_sha256 = %(match)s AND status IN ('active', 'rotating')
  AND (%(account)s::uuid IS NULL OR account_id = %(account)s::uuid) FOR UPDATE"""
_LOCK_BY_ID = """SELECT key_id, account_id, display_prefix, status::text FROM api_keys
WHERE key_id = %(match)s AND status IN ('active', 'rotating')
  AND (%(account)s::uuid IS NULL OR account_id = %(account)s::uuid) FOR UPDATE"""
_REVOKE = """UPDATE api_keys SET status = 'revoked', revoked_at = now(), revoked_reason = %(reason)s
WHERE key_id = %(key)s RETURNING revoked_at"""


async def revoke_key(
    conn: psycopg.AsyncConnection[Any],
    *,
    reason: str,
    actor: str,
    secret_hash: bytes | None = None,
    key_id: UUID | None = None,
    details: Mapping[str, Any] | None = None,
    account_id: UUID | None = None,
    safety: SafetyRecords = JOURNAL,
    mirror_later: bool = False,
) -> RevokedKey | None:
    """Revoke the live key named by ``secret_hash`` or ``key_id`` (exactly one), of ``account_id`` when given, with
    ``reason``; save its safety record and write its audit row as ``actor``. Returns the key, or ``None`` when no live
    key matches. Runs in one transaction (a savepoint inside the caller's)."""
    if reason not in REVOKED_REASONS:
        raise ValueError(f"{reason!r} is not a revocation reason ({', '.join(sorted(REVOKED_REASONS))})")
    if details and _FIXED_FIELDS & details.keys():
        raise ValueError(f"details may not replace {', '.join(sorted(_FIXED_FIELDS & details.keys()))}")
    if (secret_hash is None) == (key_id is None):
        raise ValueError("name the key by exactly one of secret_hash and key_id")
    if secret_hash is not None and len(secret_hash) != 32:
        raise ValueError("secret_hash is a SHA-256 digest (32 bytes)")
    lock, match = (_LOCK_BY_HASH, secret_hash) if secret_hash is not None else (_LOCK_BY_ID, key_id)
    async with conn.transaction():
        row = await (await conn.execute(lock, {"match": match, "account": account_id})).fetchone()
        if row is None:
            return None
        revoked = RevokedKey(row[0], row[1], str(row[2]), str(row[3]))
        done = await (await conn.execute(_REVOKE, {"reason": reason, "key": revoked.key_id})).fetchone()
        assert done is not None  # noqa: S101 -- the row is locked above
        key_ref = format_id(IdPrefix.KEY, revoked.key_id)
        await save_record(safety, conn, op="revoke_key", table_name="api_keys", pk=key_ref,
                          image={"key_id": key_ref, "reason": reason, "at": done[0].isoformat()},
                          upload=Upload.LATER if mirror_later else Upload.NOW)  # fmt: skip
        await write_audit(
            conn, actor=actor, action="key_revoke", object_kind="api_key",
            object_id=key_ref,
            old={"status": revoked.previous_status},
            new={
                "status": "revoked", "reason": reason, "display_prefix": revoked.display_prefix,
                "account": format_id(IdPrefix.ACCOUNT, revoked.account_id), **dict(details or {}),
            },
        )  # fmt: skip
    return revoked
