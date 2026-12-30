"""The account, key and sign-up commands of ``es-admin`` (spec Part 08 §8.12; Part 07 §7.4; Part 03 §3.11.1;
REQ-C6-31; M4b.4, ADR-070).

Each runs as ``es_api`` and writes its ``audit_log`` row (actor ``es-admin``) in the transaction of its change:

- ``account show <login or acc_id>``: the account, its key prefixes, today's quotas and 7 days of usage (no audit row:
  it changes nothing). Text the person chose (the login, key names) is escaped for the terminal.
- ``account suspend --reason``: ``status``, ``suspended_at`` and ``suspended_reason``; every session ended (M4b.2's
  hook); the account's monitors held (M4a.1's ``account_suspended``). The REST API and MCP then answer 403
  ``account-suspended`` (admission step 6). The ``ban`` safety record is saved at its call point, and a suspension
  commits even when its upload fails (Q-93): the row waits with its image and the worker uploads it.
- ``account unsuspend --reason``: back to ``active``, monitors released; no safety record (a lift restricts nothing).
- ``account plan <plan> --reason`` (Q-111; M4c.10c, ADR-089): ``accounts.plan`` set to a plan of
  ``config/quotas.toml`` (Part 10 §10.5; §10.13's ``bench`` and back to ``free``), guarded on the plan it read, with
  one ``account.plan`` audit row; an unknown plan is refused and the plan the account already has writes nothing. A
  suspended account may be moved (a plan is not a status). The next request reads the new plan (§8.3's lookup reads
  ``a.plan`` each time; nothing caches it); today's quota counters and the rate state carry over under its limits. No
  safety record: a plan is a capacity, not a restriction §3.11.1 lists, and the hourly user-state copy holds it.
- ``account terminate --reason``: §8.11's deletion path (keys revoked, the account deleted, its safety records), then
  the ``abuse`` ban for 12 months through M4b.1's upsert, which replaces the deletion's cooldown.
- ``key revoke <prefix or key_id> [--mirror-later]``: reason ``operator`` through the one revocation function; a prefix
  that names more than one key is refused with the matches listed.
- ``signup pause`` / ``signup resume``: ``signup_open`` through the audited policy write.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

import psycopg

from es.config.quotas import Quotas, QuotasError, load_quotas
from es.db.audit import write_audit
from es.ids import IdPrefix, InvalidIdError, format_id, parse_id
from es.monitors import lifecycle
from es.ops.policy import PolicyError, set_policy
from es.shell.accounts import BanReason, identity_hash, upsert_ban
from es.shell.deletion import delete_account, save_ban_record
from es.shell.keys import DISPLAY_PREFIX_LENGTH
from es.shell.legal import escape
from es.shell.revoke import RevokedKey, revoke_key
from es.shell.safety import JOURNAL, SafetyRecords, Upload, save_record
from es.shell.sessions import end_account_sessions

__all__ = [
    "AccountCommandError",
    "PlanChange",
    "Suspension",
    "account_plan",
    "account_show",
    "account_suspend",
    "account_terminate",
    "account_unsuspend",
    "find_account",
    "key_revoke",
    "signup_set",
]

log = logging.getLogger("es.ops.accounts")

type AsyncConn = psycopg.AsyncConnection[Any]

ACTOR: Final = "es-admin"
SIGNUP_KEY: Final = "signup_open"
USAGE_DAYS: Final = 7
REASON_MAX: Final = 200  # suspended_reason is shown to the person (§8.12): one short line


class AccountCommandError(ValueError):
    """The command refused: nothing was written."""


def _reason(reason: str) -> str:
    text = reason.strip()
    if not text or len(text) > REASON_MAX or not text.isprintable():
        raise AccountCommandError(f"--reason is one printable line of 1 to {REASON_MAX} characters")
    return text


async def find_account(conn: AsyncConn, account: str) -> UUID:
    """An ``acc_`` id, or a GitHub login naming exactly one account."""
    if account.startswith(f"{IdPrefix.ACCOUNT.value}_"):
        try:
            return parse_id(account, IdPrefix.ACCOUNT)
        except InvalidIdError as exc:
            raise AccountCommandError(str(exc)) from None
    rows = await (
        await conn.execute("SELECT account_id FROM accounts WHERE lower(github_login) = lower(%s)", [account])
    ).fetchall()
    if len(rows) != 1:
        raise AccountCommandError(f"{escape(account)!r} names {len(rows)} accounts; give its acc_ id")
    return UUID(str(rows[0][0]))


_SHOW = """SELECT account_id, github_login, status::text, plan, created_at, last_sign_in_at, tos_version, suspended_at,
       suspended_reason FROM accounts WHERE account_id = %s"""
_KEYS = """SELECT display_prefix, status::text, name, expires_at FROM api_keys WHERE account_id = %s
 ORDER BY created_at, key_id"""
_QUOTAS = """SELECT quota::text, used FROM quota_counters
 WHERE account_id = %s AND window_start = date_trunc('day', now(), 'UTC') ORDER BY quota"""
_USAGE = """SELECT day, endpoint_class::text, sum(calls), sum(units) FROM usage_daily
 WHERE account_id = %s AND day > (now() AT TIME ZONE 'UTC')::date - %s GROUP BY 1, 2 ORDER BY 1, 2"""


async def account_show(conn: AsyncConn, account: str) -> list[str]:
    """``account show``: the lines it prints. Read in one repeatable-read snapshot."""
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        account_id = await find_account(conn, account)
        row = await (await conn.execute(_SHOW, [account_id])).fetchone()
        if row is None:
            raise AccountCommandError(f"no account {format_id(IdPrefix.ACCOUNT, account_id)}")
        keys = await (await conn.execute(_KEYS, [account_id])).fetchall()
        quotas = await (await conn.execute(_QUOTAS, [account_id])).fetchall()
        usage = await (await conn.execute(_USAGE, [account_id, USAGE_DAYS])).fetchall()
    lines = [
        f"account {format_id(IdPrefix.ACCOUNT, row[0])} login {escape(row[1])} status {row[2]} plan {row[3]}",
        f"  created {row[4]:%Y-%m-%dT%H:%MZ} last sign-in {row[5]:%Y-%m-%dT%H:%MZ} terms {escape(row[6])}",
    ]
    if row[7] is not None:
        lines.append(f"  suspended {row[7]:%Y-%m-%dT%H:%MZ}: {escape(row[8])}")
    lines.append(f"keys ({len(keys)}):")
    lines += [f"  {k[0]} {k[1]} {escape(k[2])!r}" + (f" expires {k[3]:%Y-%m-%d}" if k[3] else "") for k in keys]
    lines.append("quotas today: " + (", ".join(f"{q} {used}" for q, used in quotas) or "none used"))
    lines.append(f"usage, last {USAGE_DAYS} days (folded days):")
    lines += [f"  {day} {cls} calls {calls} units {units}" for day, cls, calls, units in usage] or ["  none"]
    return lines


@dataclass(frozen=True, slots=True)
class Suspension:
    account_id: UUID
    sessions_ended: int
    record_saved: bool  # False: the safety record could not be saved; the suspension committed all the same (Q-93)


async def account_suspend(conn: AsyncConn, account: str, *, reason: str, safety: SafetyRecords = JOURNAL) -> Suspension:
    """§8.12 ``account suspend``: one transaction; its safety record never blocks it (O2, Q-93)."""
    text = _reason(reason)
    async with conn.transaction():
        account_id = await find_account(conn, account)
        row = await (
            await conn.execute(
                "UPDATE accounts SET status = 'suspended', suspended_at = now(), suspended_reason = %s "
                "WHERE account_id = %s AND status = 'active' RETURNING suspended_at",
                [text, account_id],
            )
        ).fetchone()
        if row is None:
            raise AccountCommandError(f"{format_id(IdPrefix.ACCOUNT, account_id)} is not an active account")
        ended = await end_account_sessions(conn, account_id)
        await lifecycle.account_suspended(conn, account_id)
        account_ref = format_id(IdPrefix.ACCOUNT, account_id)
        try:
            async with conn.transaction():  # a savepoint: a failed save leaves the suspension standing
                image = {"account_id": account_ref, "reason": text}
                saved = await save_record(safety, conn, op="ban", table_name="accounts", pk=account_ref, image=image,
                                          upload=Upload.TRY)  # fmt: skip
        except Exception:
            saved = False
            log.error("ALERT safety-record-unsaved: ban for %s; the suspension stands, the upload waits", account_ref)
        await write_audit(
            conn, actor=ACTOR, action="account.suspend", object_kind="account", object_id=account_ref,
            old={"status": "active"},
            new={"status": "suspended", "reason": text, "sessions_ended": ended, "safety_record": saved},
        )  # fmt: skip
    return Suspension(account_id, ended, saved)


async def account_unsuspend(conn: AsyncConn, account: str, *, reason: str) -> UUID:
    """§8.12 ``account unsuspend``: back to ``active``; the monitors resume from now (Part 07 §7.4)."""
    text = _reason(reason)
    async with conn.transaction():
        account_id = await find_account(conn, account)
        row = await (
            await conn.execute(
                "UPDATE accounts SET status = 'active', suspended_at = NULL, suspended_reason = NULL "
                "WHERE account_id = %s AND status = 'suspended' RETURNING account_id",
                [account_id],
            )
        ).fetchone()
        if row is None:
            raise AccountCommandError(f"{format_id(IdPrefix.ACCOUNT, account_id)} is not a suspended account")
        await lifecycle.account_unsuspended(conn, account_id)
        await write_audit(
            conn, actor=ACTOR, action="account.unsuspend", object_kind="account",
            object_id=format_id(IdPrefix.ACCOUNT, account_id), old={"status": "suspended"},
            new={"status": "active", "reason": text},
        )  # fmt: skip
    return account_id


@dataclass(frozen=True, slots=True)
class PlanChange:
    account_id: UUID
    old: str
    new: str

    @property
    def changed(self) -> bool:
        return self.old != self.new


async def account_plan(
    conn: AsyncConn, account: str, plan: str, *, reason: str, quotas: Quotas | None = None
) -> PlanChange:
    """§8.12 ``account plan`` (Q-111): the plan of ``config/quotas.toml`` set and audited in one transaction; the plan
    the account already has writes nothing. The update is guarded on the plan read before it, so a concurrent change
    makes it match no row: refused, nothing written."""
    text = _reason(reason)
    try:
        (quotas or load_quotas()).plan(plan)
    except QuotasError as exc:
        raise AccountCommandError(exc.args[0]) from None  # it names the plans of quotas.toml
    async with conn.transaction():
        account_id = await find_account(conn, account)
        ref = format_id(IdPrefix.ACCOUNT, account_id)
        row = await (await conn.execute("SELECT plan FROM accounts WHERE account_id = %s", [account_id])).fetchone()
        if row is None:
            raise AccountCommandError(f"no account {ref}")
        old = str(row[0])
        if old == plan:
            return PlanChange(account_id, old, plan)
        updated = await (
            await conn.execute(
                "UPDATE accounts SET plan = %s WHERE account_id = %s AND plan = %s RETURNING plan",
                [plan, account_id, old],
            )
        ).fetchone()
        if updated is None:
            raise AccountCommandError(f"{ref}: its plan changed from {old} while this ran; nothing was written")
        # As account_create's row: no login or GitHub id (the row outlives the account, §8.11).
        await write_audit(
            conn, actor=ACTOR, action="account.plan", object_kind="account", object_id=ref, old={"plan": old},
            new={"plan": plan, "reason": text},
        )  # fmt: skip
    return PlanChange(account_id, old, plan)


async def account_terminate(
    conn: AsyncConn, account: str, *, reason: str, identity_key: bytes, safety: SafetyRecords = JOURNAL
) -> UUID:
    """§8.12 ``account terminate``: M4b.2's deletion path, then the ``abuse`` ban (12 months) with its safety record,
    in one transaction; a failed record rolls it all back (§8.11 step 1)."""
    text = _reason(reason)
    async with conn.transaction():
        account_id = await find_account(conn, account)
        row = await (
            await conn.execute("SELECT github_user_id FROM accounts WHERE account_id = %s FOR UPDATE", [account_id])
        ).fetchone()
        if row is None:
            raise AccountCommandError(f"no account {format_id(IdPrefix.ACCOUNT, account_id)}")
        deleted = await delete_account(conn, account_id, identity_key=identity_key, actor=ACTOR, safety=safety)
        assert deleted is not None  # noqa: S101 -- the row is locked above
        github_hash = identity_hash(identity_key, int(row[0]))
        ban = await upsert_ban(conn, github_hash, BanReason.ABUSE)
        await save_ban_record(safety, conn, github_hash)
        await write_audit(
            conn, actor=ACTOR, action="account.terminate", object_kind="account",
            object_id=format_id(IdPrefix.ACCOUNT, account_id),
            new={"reason": text, "keys_revoked": deleted.keys_revoked, "ban": str(ban.reason),
                 "ban_expires_at": ban.expires_at.isoformat()},
        )  # fmt: skip
    return account_id


async def key_revoke(
    conn: AsyncConn, key: str, *, mirror_later: bool = False, safety: SafetyRecords = JOURNAL
) -> RevokedKey:
    """§8.12 ``key revoke <prefix or key_id>``: reason ``operator``. A display prefix (``esk_`` and 8 characters, or
    fewer characters as a prefix of it) must name exactly one key; more is refused, listing them."""
    async with conn.transaction():
        if key.startswith(f"{IdPrefix.KEY.value}_"):
            try:
                key_id = parse_id(key, IdPrefix.KEY)
            except InvalidIdError as exc:
                raise AccountCommandError(str(exc)) from None
        else:
            if not key.startswith("esk_") or len(key) > DISPLAY_PREFIX_LENGTH or not key[4:].isalnum():
                raise AccountCommandError("give a key_ id or a display prefix (esk_ and up to 8 characters)")
            rows = await (
                await conn.execute(
                    "SELECT key_id, display_prefix, status::text FROM api_keys WHERE left(display_prefix, %s) = %s "
                    "AND status IN ('active', 'rotating') ORDER BY display_prefix, key_id",
                    [len(key), key],
                )
            ).fetchall()
            if len(rows) != 1:
                listed = "; ".join(f"{p} {format_id(IdPrefix.KEY, k)} {s}" for k, p, s in rows) or "none"
                raise AccountCommandError(f"{key} names {len(rows)} live keys: {listed}")
            key_id = rows[0][0]
        revoked = await revoke_key(conn, reason="operator", actor=ACTOR, key_id=key_id, safety=safety,
                                   details={"mirror_later": mirror_later}, mirror_later=mirror_later)  # fmt: skip
        if revoked is None:
            raise AccountCommandError(f"{format_id(IdPrefix.KEY, key_id)} is not a live key")
    return revoked


async def signup_set(conn: AsyncConn, *, open_: bool, reason: str | None = None) -> int:
    """``signup resume`` (``open_``) or ``signup pause``: ``signup_open`` through the audited write; its version."""
    async with conn.transaction():
        row = await (
            await conn.execute("SELECT value FROM policy_config WHERE key = %s FOR UPDATE", [SIGNUP_KEY])
        ).fetchone()
        if row is not None and row[0] is open_:
            raise AccountCommandError(f"sign-up is already {'open' if open_ else 'paused'}")
        try:
            change = await set_policy(conn, SIGNUP_KEY, open_, actor=ACTOR,
                                      reason=reason or ("signup resume" if open_ else "signup pause"))  # fmt: skip
        except PolicyError as exc:
            raise AccountCommandError(str(exc)) from None
    return change.version
