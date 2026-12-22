"""Console banners, derived from state at render (spec Part 08 §8.8 "Console banners"; §8.4's leak banner; Part 07
§7.4; M4b.2 owns the set).

A banner is never stored: each page that shows banners calls ``banners``, which runs every source of ``SOURCES`` in
order on the signed-in account and the database clock. §8.8's list, less the pending-terms banner (M4b.3 adds its
source to ``SOURCES``):

- ``leak``: a key revoked for a leak (``leak_github``, ``leak_reported``, ``leak_url``, ``leak_http``) in the last 30
  days, with its display prefix (§8.4: "shows a console banner with the key's display prefix for 30 days");
- ``key-rotating``: a key in its grace, with the successor's prefix and the end of the grace;
- ``key-expiring``: a live key whose ``expires_at`` is within 7 days;
- ``monitor-suspended``: a suspended monitor with its reason (§7.4);
- ``account-suspended``: the account's suspension, with its reason and time (the console is read-only, §8.12);
- ``llm-suspended``: Ask or summaries suspended by the budgets (Part 06 §6.10's test, the provider EP-15 reads);
- ``service``: ``console_banner``'s message, when it is set (``{"message": string}``; ``es-admin banner`` is M4b.3's).

The text of a banner is plain; the page escapes it. A banner names keys by display prefix only (I-8).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

import psycopg

from es.llm.suspension import AlwaysAvailable, LlmSuspension
from es.shell.sessions import SessionAccount

__all__ = ["LEAK_REASONS", "SOURCES", "Banner", "BannerContext", "banners"]

LEAK_REASONS: Final = ("leak_github", "leak_reported", "leak_url", "leak_http")
_LEAK_WHERE: Final = {
    "leak_github": "in a public place found by GitHub secret scanning",
    "leak_reported": "in a report by someone who found it",
    "leak_url": "in a request URL",
    "leak_http": "in a request sent over plain HTTP",
}
_MONITOR_REASONS: Final = {
    "webhook_failing": "its webhook kept failing",
    "secret_reset_required": "its webhook secret must be reset",
    "account_suspended": "the account is suspended",
}


@dataclass(frozen=True, slots=True)
class Banner:
    kind: str
    message: str


@dataclass(frozen=True, slots=True)
class BannerContext:
    conn: psycopg.AsyncConnection[Any]
    account: SessionAccount
    llm: LlmSuspension


type BannerSource = Callable[[BannerContext], Awaitable[list[Banner]]]


def _at(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


async def _leaks(ctx: BannerContext) -> list[Banner]:
    rows = await (
        await ctx.conn.execute(
            "SELECT display_prefix, revoked_reason, revoked_at FROM api_keys WHERE account_id = %s "
            "AND status = 'revoked' AND revoked_reason = ANY(%s) AND revoked_at > now() - interval '30 days' "
            "ORDER BY revoked_at DESC, key_id",
            [ctx.account.account_id, list(LEAK_REASONS)],
        )
    ).fetchall()
    return [
        Banner("leak", f"Key {prefix} was revoked on {_at(at)} because it was found {_LEAK_WHERE[str(reason)]}. "
                       "Create a new key to replace it.")
        for prefix, reason, at in rows
    ]  # fmt: skip


async def _keys(ctx: BannerContext) -> list[Banner]:
    rows = await (
        await ctx.conn.execute(
            "SELECT * FROM (SELECT k.display_prefix, k.grace_until, k.expires_at, s.display_prefix AS successor, "
            "k.status = 'rotating' AND k.grace_until > now() AS in_grace, k.status IN ('active', 'rotating') "
            "AND k.expires_at > now() AND k.expires_at <= now() + interval '7 days' AS expiring, "
            "k.created_at, k.key_id "
            "FROM api_keys k LEFT JOIN api_keys s ON s.key_id = k.replaced_by WHERE k.account_id = %s) b "
            "WHERE in_grace OR expiring ORDER BY created_at, key_id",
            [ctx.account.account_id],
        )
    ).fetchall()
    out: list[Banner] = []
    for prefix, grace_until, expires_at, successor, in_grace, expiring, _, _ in rows:
        if in_grace:
            out.append(Banner("key-rotating", f"Key {prefix} was rotated: it stops working at {_at(grace_until)}. "
                                              f"Move your clients to {successor}."))  # fmt: skip
        if expiring:
            out.append(Banner("key-expiring", f"Key {prefix} expires at {_at(expires_at)}."))
    return out


async def _monitors(ctx: BannerContext) -> list[Banner]:
    rows = await (
        await ctx.conn.execute(
            "SELECT name, status_reason FROM monitors WHERE account_id = %s AND status = 'suspended' "
            "ORDER BY created_at, monitor_id",
            [ctx.account.account_id],
        )
    ).fetchall()
    return [
        Banner("monitor-suspended", f"Monitor “{name}” is suspended: "
                                    f"{_MONITOR_REASONS.get(str(reason), str(reason))}.")
        for name, reason in rows
    ]  # fmt: skip


async def _account(ctx: BannerContext) -> list[Banner]:
    account = ctx.account
    if not account.suspended:
        return []
    when = f" on {_at(account.suspended_at)}" if account.suspended_at else ""
    reason = f" Reason: {account.suspended_reason}" if account.suspended_reason else ""
    return [Banner("account-suspended", f"This account was suspended{when}. Its keys do not work and this console is "
                                        f"read-only; you can still sign out, export your data or delete the account."
                                        f"{reason}")]  # fmt: skip


async def _llm(ctx: BannerContext) -> list[Banner]:
    out = []
    features: tuple[tuple[Literal["ask", "summary"], str], ...] = (("ask", "Ask"), ("summary", "Summaries"))
    for feature, label in features:
        state = await ctx.llm.state(feature)
        if state.status == "suspended":
            until = f" until {_at(state.resumes_at)}" if state.resumes_at else ""
            out.append(Banner("llm-suspended", f"{label} are paused for everyone{until}: the service's budget for "
                                               f"them is spent."))  # fmt: skip
    return out


async def _service(ctx: BannerContext) -> list[Banner]:
    row = await (await ctx.conn.execute("SELECT value FROM policy_config WHERE key = 'console_banner'")).fetchone()
    value = None if row is None else row[0]
    if isinstance(value, dict) and isinstance(value.get("message"), str) and value["message"].strip():
        return [Banner("service", value["message"].strip())]
    return []


# §8.8's list in its order, less the pending-terms banner (M4b.3 inserts its source after "monitor-suspended").
SOURCES: list[BannerSource] = [_leaks, _keys, _monitors, _account, _llm, _service]


async def banners(
    conn: psycopg.AsyncConnection[Any], account: SessionAccount, llm: LlmSuspension | None = None
) -> list[Banner]:
    ctx = BannerContext(conn, account, llm or AlwaysAvailable())
    out: list[Banner] = []
    for source in SOURCES:
        out.extend(await source(ctx))
    return out
