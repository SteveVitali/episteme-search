"""Account deletion and export (spec Part 08 §8.11; Part 02 §2.11; Part 03 §3.11.1; REQ-B2-29, REQ-C6-24; M4b.2).

**Deletion** (``delete_account``) is the one path: the console's self-deletion runs it, and M4b.4's
``account terminate`` reuses it before writing its own ``abuse`` ban. In one transaction (a savepoint inside the
caller's), §8.11's steps:

1. every live key revoked with ``account_deleted`` through ``revoke_key`` (each with its audit row and its
   ``revoke_key`` safety-record call), then the deletion's own safety record (``delete_account``); a ``save`` that
   raises (a failed upload, from M4c.5a) aborts the whole deletion;
2. the account's ``usage_daily``, ``quota_counters``, ``search_sets`` and ``inflight_leases`` rows deleted, and
   ``spend_calls.account_id`` and ``key_id`` set to NULL;
3. the ``accounts`` row deleted: keys, sessions, monitors with their matches and deliveries, and idempotency records go
   with it by their foreign keys' cascade;
4. the ``deletion_cooldown`` ban upserted through M4b.1's helper, for a suspended account too (it gets no 12-month
   ban, Q-88), with its own ``ban`` safety-record call.

Afterwards the live database holds the account id only in ``usage_events`` (35 days) and ``audit_log`` (3 years);
``rate_limits`` holds only HMACs, which age out within 48 hours. The nightly check, the rebuild and the roll-up join
``accounts``, so they skip it.

**Export** (``export_account``): one JSON document of the account row, its keys' metadata without hashes, its monitors
(``q`` included: a monitor is the query's allowed store, I-9; the derived ``query_tsq`` and embedding are left out) and
13 months of ``usage_daily``. The columns are those ``config/store_table.toml`` lists for the four tables, less the
source's ``export_omits``; a schema test holds the two together.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final
from uuid import UUID

import psycopg

from es.config.store_table import load_store_table
from es.ids import IdPrefix, format_id
from es.shell.accounts import BanReason, identity_hash, upsert_ban
from es.shell.revoke import revoke_key
from es.shell.safety import JOURNAL, SafetyRecords, save_record

__all__ = [
    "DELETION_ACTOR",
    "DeletedAccount",
    "delete_account",
    "delete_account_rows",
    "export_account",
    "save_ban_record",
]

DELETION_ACTOR: Final = "user:console"  # the audit actor of a revocation the account holder makes in the console

_STEP_2: Final = (
    "DELETE FROM usage_daily WHERE account_id = %(a)s",
    "DELETE FROM quota_counters WHERE account_id = %(a)s",
    "DELETE FROM search_sets WHERE account_id = %(a)s",
    "DELETE FROM inflight_leases WHERE subject = %(a)s",
    "UPDATE spend_calls SET account_id = NULL, key_id = NULL WHERE account_id = %(a)s",
)


@dataclass(frozen=True, slots=True)
class DeletedAccount:
    account_id: UUID
    keys_revoked: int
    was_suspended: bool
    ban_expires_at: datetime


async def delete_account(
    conn: psycopg.AsyncConnection[Any],
    account_id: UUID,
    *,
    identity_key: bytes,
    actor: str = DELETION_ACTOR,
    safety: SafetyRecords = JOURNAL,
) -> DeletedAccount | None:
    """§8.11's self-deletion, steps 1 to 4, in one transaction; ``None`` when the account does not exist."""
    async with conn.transaction():
        row = await (
            await conn.execute(
                "SELECT github_user_id, status::text FROM accounts WHERE account_id = %s FOR UPDATE", [account_id]
            )
        ).fetchone()
        if row is None:
            return None
        github_id, status = int(row[0]), str(row[1])
        revoked = await delete_account_rows(conn, account_id, actor=actor, safety=safety)  # steps 1 to 3
        github_hash = identity_hash(identity_key, github_id)
        ban = await upsert_ban(conn, github_hash, BanReason.DELETION_COOLDOWN)  # step 4
        await save_ban_record(safety, conn, github_hash)
    return DeletedAccount(account_id, revoked, status == "suspended", ban.expires_at)


async def delete_account_rows(
    conn: psycopg.AsyncConnection[Any], account_id: UUID, *, actor: str, safety: SafetyRecords
) -> int:
    """§8.11 steps 1 to 3 in the caller's transaction (the account row locked): the live keys revoked, the
    ``delete_account`` record, the rows of step 2, the account with its cascades. The restore gate applies a
    ``delete_account`` record through it with a recorder that saves nothing. Returns the keys revoked."""
    live = await (
        await conn.execute(
            "SELECT key_id FROM api_keys WHERE account_id = %s AND status IN ('active', 'rotating') ORDER BY key_id",
            [account_id],
        )
    ).fetchall()
    revoked = 0
    for (key_id,) in live:  # step 1
        done = await revoke_key(conn, reason="account_deleted", actor=actor, key_id=key_id, account_id=account_id,
                                safety=safety)  # fmt: skip
        revoked += done is not None
    account_ref = format_id(IdPrefix.ACCOUNT, account_id)
    await save_record(safety, conn, op="delete_account", table_name="accounts", pk=account_ref,
                      image={"account_id": account_ref})  # fmt: skip
    for statement in _STEP_2:  # step 2
        await conn.execute(statement, {"a": account_id})
    await conn.execute("DELETE FROM accounts WHERE account_id = %s", [account_id])  # step 3, with its cascades
    return revoked


_BAN_ROW: Final = "SELECT to_jsonb(b) FROM banned_identities b WHERE github_id_hash = %s"


async def save_ban_record(safety: SafetyRecords, conn: psycopg.AsyncConnection[Any], github_hash: bytes) -> None:
    """The ``ban`` record of a new or extended ``banned_identities`` row: its image is the row (§3.11.1)."""
    row = await (await conn.execute(_BAN_ROW, [github_hash])).fetchone()
    assert row is not None  # noqa: S101 -- written just before, in this transaction
    await save_record(safety, conn, op="ban", table_name="banned_identities", pk=github_hash.hex(), image=row[0])


# ---- export --------------------------------------------------------------------------------------------------------

_EXPORT_TABLES: Final = ("accounts", "api_keys", "monitors", "usage_daily")
_ORDER: Final = {"api_keys": "created_at, key_id", "monitors": "created_at, monitor_id",
                 "usage_daily": "day, key_id, endpoint_class"}  # fmt: skip
_IDS: Final = {
    "account_id": IdPrefix.ACCOUNT, "key_id": IdPrefix.KEY, "replaced_by": IdPrefix.KEY, "monitor_id": IdPrefix.MONITOR,
    "sources": IdPrefix.SOURCE, "exclude_sources": IdPrefix.SOURCE,
}  # fmt: skip
USAGE_MONTHS: Final = 13


def export_columns() -> dict[str, tuple[str, ...]]:
    """The columns the export carries, per table: the store table's for each of the four, less its omissions."""
    table = load_store_table()
    return {name: table.export_columns(name) for name in _EXPORT_TABLES}


def _value(column: str, value: Any) -> Any:  # noqa: PLR0911 -- one return per wire type
    if value is None:
        return None
    if column in _IDS and isinstance(value, UUID):
        return format_id(_IDS[column], value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, bytes | memoryview):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, list | tuple):
        return [_value(column, v) for v in value]
    return value


async def _rows(
    conn: psycopg.AsyncConnection[Any], table: str, columns: tuple[str, ...], where: str, params: Mapping[str, Any]
) -> list[dict[str, Any]]:
    select = ", ".join(f'"{c}"' for c in columns)
    order = f" ORDER BY {_ORDER[table]}" if table in _ORDER else ""
    cur = await conn.execute(f"SELECT {select} FROM {table} WHERE {where}{order}", params)  # noqa: S608 -- names from the committed store table
    return [{c: _value(c, v) for c, v in zip(columns, row, strict=True)} for row in await cur.fetchall()]


async def export_account(conn: psycopg.AsyncConnection[Any], account_id: UUID) -> dict[str, Any] | None:
    """§8.11 "Export": the account, its keys without hashes, its monitors and 13 months of ``usage_daily``, read in one
    repeatable-read snapshot. ``None`` when the account does not exist."""
    columns = export_columns()
    params = {"a": account_id, "months": USAGE_MONTHS}
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        accounts = await _rows(conn, "accounts", columns["accounts"], "account_id = %(a)s", params)
        if not accounts:
            return None
        keys = await _rows(conn, "api_keys", columns["api_keys"], "account_id = %(a)s", params)
        monitors = await _rows(conn, "monitors", columns["monitors"], "account_id = %(a)s", params)
        usage = await _rows(
            conn, "usage_daily", columns["usage_daily"],
            "account_id = %(a)s AND day >= ((now() AT TIME ZONE 'UTC') - make_interval(months => %(months)s))::date",
            params,
        )  # fmt: skip
        exported_at = await (await conn.execute("SELECT now()")).fetchone()
    assert exported_at is not None  # noqa: S101 -- a SELECT without FROM returns its row
    return {
        "exported_at": exported_at[0].isoformat(),
        "account": accounts[0],
        "api_keys": keys,
        "monitors": monitors,
        "usage_daily": usage,
    }
