"""The monitor limits of spec Part 07 §7.3 (REQ-C5-16; Part 01 §1.12.1; Part 10 §10.5).

Read from ``config/quotas.toml`` through M0.2's loader: ``monitors_active`` and ``monitors_per_account`` per plan,
``monitors_global`` in ``[service]`` (``monitor_matches_daily`` is the sweep's, ``es.monitors.caps``). Only ``active``
monitors count toward ``monitors_active`` and ``monitors_global``; every stored monitor counts toward
``monitors_per_account``.

**Counting.** ``check`` runs inside the creating or activating transaction. It first locks the account row
(``SELECT … FOR NO KEY UPDATE``: it conflicts with M1.2a's key lock and with a suspension's update of the row, not
with a foreign-key insert), so two transactions of one account count in turn and the two per-account limits are exact;
``monitors_global`` is a plain count over every account and may overshoot by the requests in flight (O1). The limits
are checked in the order per account, active, global: the 21st monitor is refused as ``monitors_per_account`` whatever
the states of the other 20. A refusal is 403 ``resource-limit-reached`` with ``limit`` and ``max`` (§1.7).

**A suspended account** is refused under the same lock with 403 ``account-suspended`` (§1.12.1 step 6): admission
read the account before the lock, and a suspension committed in between must not leave an ``active`` monitor on it
(§7.4 "Account suspended"). A suspension takes the account row first too (``es.monitors.lifecycle``).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from es.api.problems import ProblemError
from es.config.quotas import Quotas

__all__ = ["ACTIVE", "GLOBAL", "PER_ACCOUNT", "check", "refused"]

type AsyncConn = psycopg.AsyncConnection[Any]

ACTIVE, PER_ACCOUNT, GLOBAL = "monitors_active", "monitors_per_account", "monitors_global"

_LOCK = "SELECT plan, status FROM accounts WHERE account_id = %s FOR NO KEY UPDATE"
_MINE = "SELECT count(*), count(*) FILTER (WHERE status = 'active') FROM monitors WHERE account_id = %s"
_GLOBAL = "SELECT count(*) FROM monitors WHERE status = 'active'"
_DETAIL = {
    ACTIVE: "This account has as many active monitors as its plan allows.",
    PER_ACCOUNT: "This account has as many monitors as its plan allows.",
    GLOBAL: "The service has as many active monitors as it can evaluate.",
}


def refused(limit: str, maximum: int) -> ProblemError:
    return ProblemError("resource-limit-reached", _DETAIL[limit], extensions={"limit": limit, "max": maximum})


async def check(conn: AsyncConn, account_id: UUID, quotas: Quotas, *, creating: bool) -> None:
    """One more ``active`` monitor for the account (and, when ``creating``, one more stored monitor), or the
    refusal. Holds the account row's lock until the caller's transaction ends."""
    row = await (await conn.execute(_LOCK, [account_id])).fetchone()
    if row is None:
        raise RuntimeError("a monitor limit checked for an account that does not exist")
    if row[1] == "suspended":
        raise ProblemError("account-suspended", "This account is suspended.")
    plan = quotas.plan(row[0])
    counts = await (await conn.execute(_MINE, [account_id])).fetchone()
    stored, active = (int(counts[0]), int(counts[1])) if counts is not None else (0, 0)
    if creating and stored >= (cap := plan.integer(PER_ACCOUNT)):
        raise refused(PER_ACCOUNT, cap)
    if active >= (cap := plan.integer(ACTIVE)):
        raise refused(ACTIVE, cap)
    total = await (await conn.execute(_GLOBAL)).fetchone()
    if total is not None and int(total[0]) >= (cap := quotas.service.integer(GLOBAL)):
        raise refused(GLOBAL, cap)
