"""The monitor lifecycle of spec Part 07 §7.4, and §7.2's "API fields" (REQ-C5-08; ADR-061).

**States** (``STATES``): ``active``; ``paused``; ``suspended`` with ``webhook_failing``, ``secret_reset_required`` or
``account_suspended``. A monitor is *evaluated* when it is ``active`` or ``webhook_failing`` and its account is active
(``EVALUATED``, the sweep's predicate); *delivered* only when ``active`` (the delivery claim's predicate, §7.5).

**Frozen fields.** A transition out of an evaluated state sets ``watch_from`` = max(``watch_from``,
``monitor_eval_through``) and ``last_evaluated_at`` = ``monitor_eval_at`` (null when not later than ``created_at``,
the evaluated rule's own), so the API fields (``API_FIELDS``) read the same before and after it.

**EP-11** (``plan_patch``): the client sets ``active`` or ``paused`` only. The plan is made from the row read before
any network work (URL guard, Voyage, ping); one transaction then locks the row, re-checks the state the plan started
from (``started``) and applies it (``apply_patch``).

**Transition functions** for later tickets, each one statement set inside the caller's transaction:
``suspend_for_failure`` (M4a.4: the failure threshold or a 410), ``master_replaced`` (M4a.4), ``account_suspended``
and ``account_unsuspended`` (M4b.4). Open deliveries (``pending`` and ``delivering``) are ``cancelled`` where §7.4 says
so; a held delivery is left as it is, and the claim (which needs ``active``) holds it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from es.api.problems import InvalidParam, ProblemError, invalid_request
from es.monitors import metrics

__all__ = [
    "ACCOUNT_SUSPENDED",
    "API_FIELDS",
    "CLOCK",
    "EVALUATED",
    "NEWEST_MATCH",
    "SECRET_RESET",
    "STATES",
    "WEBHOOK_FAILING",
    "Plan",
    "Row",
    "State",
    "account_suspended",
    "account_unsuspended",
    "assignments",
    "cancel_open",
    "master_replaced",
    "patch_assignments",
    "plan_patch",
    "suspend_for_failure",
]

type AsyncConn = psycopg.AsyncConnection[Any]

WEBHOOK_FAILING, SECRET_RESET, ACCOUNT_SUSPENDED = "webhook_failing", "secret_reset_required", "account_suspended"


@dataclass(frozen=True, slots=True)
class State:
    """One row of §7.4's status table."""

    status: str
    reason: str | None
    evaluated: bool  # while the account is active
    delivered: bool
    left_by: str


STATES = (
    State("active", None, evaluated=True, delivered=True, left_by="pause, suspension, delete"),
    State("paused", None, evaluated=False, delivered=False, left_by="resume"),
    State("suspended", WEBHOOK_FAILING, evaluated=True, delivered=False, left_by="a successful ping"),
    State("suspended", SECRET_RESET, evaluated=False, delivered=False, left_by="EP-14"),
    State("suspended", ACCOUNT_SUSPENDED, evaluated=False, delivered=False, left_by="account unsuspension"),
)

# The ingest clock, the sweep's cursor and time (instance_state, jsonb), and a monitor's newest match.
CLOCK = "(SELECT seq FROM ingest_clock)"
EVAL_THROUGH = "(SELECT (value #>> '{}')::bigint FROM instance_state WHERE key = 'monitor_eval_through')"
EVAL_AT = "(SELECT (value #>> '{}')::timestamptz FROM instance_state WHERE key = 'monitor_eval_at')"
NEWEST_MATCH = "(SELECT coalesce(max(x.match_seq), 0) FROM monitor_matches x WHERE x.monitor_id = m.monitor_id)"
# §7.2's evaluated monitors, over ``m`` (monitors) and ``a`` (its account).
EVALUATED = (
    "(a.status = 'active' AND (m.status = 'active' "
    f"OR (m.status = 'suspended' AND m.status_reason = '{WEBHOOK_FAILING}')))"
)
_EVAL_AT_AFTER_CREATE = f"CASE WHEN {EVAL_AT} > m.created_at THEN {EVAL_AT} END"
# §7.2 "API fields": derived while evaluated, the frozen columns otherwise.
API_FIELDS = (
    f"CASE WHEN {EVALUATED} THEN greatest(m.watch_from, {EVAL_THROUGH}) ELSE m.watch_from END AS evaluated_through, "
    f"CASE WHEN {EVALUATED} THEN {_EVAL_AT_AFTER_CREATE} ELSE m.last_evaluated_at END AS last_evaluated_at"
)
_CLEARED = {"failing_since": "NULL", "consecutive_failures": "0", "last_failure_reason": "NULL"}


def _frozen(when: str = "true") -> dict[str, str]:
    """The frozen fields, set by a transition out of an evaluated state (``when``: the monitor was evaluated)."""
    return {
        "watch_from": f"CASE WHEN {when} THEN greatest(m.watch_from, {EVAL_THROUGH}) ELSE m.watch_from END",
        "last_evaluated_at": f"CASE WHEN {when} THEN {_EVAL_AT_AFTER_CREATE} ELSE m.last_evaluated_at END",
    }


def assignments(sets: Mapping[str, str]) -> str:
    return ", ".join(f"{column} = {expression}" for column, expression in sets.items())


_CANCEL = """UPDATE webhook_deliveries SET state = 'cancelled', next_attempt_at = NULL
WHERE monitor_id = ANY (%s::uuid[]) AND state = ANY (%s::delivery_state[])"""
_OPEN, _PENDING = ("pending", "delivering"), ("pending",)
_ACCOUNT_LOCK = "SELECT FROM accounts WHERE account_id = %s FOR NO KEY UPDATE"
# The transitions' statements: constants built from the expressions above, with bind parameters only.
_TO_FAILING = f"""UPDATE monitors m SET status = 'suspended', status_reason = '{WEBHOOK_FAILING}', updated_at = now()
WHERE m.monitor_id = %s AND m.status = 'active' RETURNING m.monitor_id"""  # noqa: S608 -- constants only
_TO_RESET = f"""UPDATE monitors m SET status = 'suspended', status_reason = '{SECRET_RESET}',
  prev_secret_valid_until = NULL, updated_at = now(), {assignments(_frozen(EVALUATED))}
FROM accounts a WHERE a.account_id = m.account_id AND m.channel = 'webhook' RETURNING m.monitor_id"""  # noqa: S608
_HOLD = f"""UPDATE monitors m SET status = 'suspended', status_reason = '{ACCOUNT_SUSPENDED}', updated_at = now(),
  {assignments(_frozen())} WHERE m.account_id = %s AND m.status = 'active'"""  # noqa: S608 -- constants only
_HOLD_FAILING = f"""UPDATE monitors m SET {assignments(_frozen())}
WHERE m.account_id = %s AND m.status = 'suspended' AND m.status_reason = '{WEBHOOK_FAILING}'"""  # noqa: S608
_RELEASE = f"""UPDATE monitors m SET status = 'active', status_reason = NULL, watch_from = {CLOCK}, updated_at = now(),
  outbox_through = CASE WHEN m.channel = 'webhook' THEN {NEWEST_MATCH} ELSE m.outbox_through END
WHERE m.account_id = %s AND m.status = 'suspended' AND m.status_reason = '{ACCOUNT_SUSPENDED}'"""  # noqa: S608
_RELEASE_FAILING = f"""UPDATE monitors m SET watch_from = {CLOCK}
WHERE m.account_id = %s AND m.status = 'suspended' AND m.status_reason = '{WEBHOOK_FAILING}'"""  # noqa: S608


async def cancel_open(conn: AsyncConn, monitor_ids: list[UUID], states: tuple[str, ...] = _OPEN) -> None:
    """Open deliveries (``pending`` and ``delivering``) become ``cancelled``; an attempt in flight then finishes and its
    outcome update, guarded by ``delivering``, touches no row. Each row counts in §7.8's ``cancelled`` (M4a.4) when the
    statement runs, in the process that runs it (ADR-064)."""
    if monitor_ids:
        cancelled = (await conn.execute(_CANCEL, [monitor_ids, list(states)])).rowcount
        for _ in range(max(cancelled, 0)):
            metrics.delivery_outcome("cancelled")


# ---- transition functions for M4a.4 and M4b.4 ---------------------------------------------------------------


async def suspend_for_failure(conn: AsyncConn, monitor_id: UUID) -> bool:
    """The failure threshold or a 410 (§7.5): an ``active`` monitor becomes ``webhook_failing`` (still evaluated, so
    no field is frozen) and its ``pending`` deliveries are cancelled (§7.4's event row). A ``delivering`` row is left to
    its attempt: M4a.4 calls this after writing the triggering attempt's outcome. False when it was not ``active``."""
    row = await (await conn.execute(_TO_FAILING, [monitor_id])).fetchone()
    if row is not None:
        await cancel_open(conn, [monitor_id], _PENDING)
    return row is not None


async def master_replaced(conn: AsyncConn) -> int:
    """§7.5's master replacement: every webhook monitor becomes ``secret_reset_required`` (frozen fields for those
    evaluated until now); open deliveries cancelled; the old secrets are dead, so no overlap remains."""
    ids = [r[0] for r in await (await conn.execute(_TO_RESET)).fetchall()]
    await cancel_open(conn, ids)
    return len(ids)


async def account_suspended(conn: AsyncConn, account_id: UUID) -> None:
    """Part 08 §8.12: the account's ``active`` monitors become ``account_suspended`` with frozen fields; the others keep
    their state (a ``webhook_failing`` one stops being evaluated, so its fields are frozen too). Deliveries are held.
    Call it in the transaction that suspends the account. It locks the account row first, the order EP-08, EP-11 and
    EP-14 take (account, then monitor), so the suspension and an activation run in turn and cannot deadlock; an
    activation after it sees the account ``suspended`` (``es.monitors.limits``)."""
    await conn.execute(_ACCOUNT_LOCK, [account_id])
    await conn.execute(_HOLD, [account_id])
    await conn.execute(_HOLD_FAILING, [account_id])


async def account_unsuspended(conn: AsyncConn, account_id: UUID) -> None:
    """``account_suspended`` monitors become ``active`` with ``watch_from`` = the clock and, on a webhook,
    ``outbox_through`` = the newest match; their failure state is kept. ``webhook_failing`` ones stay so, with
    ``watch_from`` = the clock (no document of the suspended time is matched). The account row is locked first."""
    await conn.execute(_ACCOUNT_LOCK, [account_id])
    await conn.execute(_RELEASE, [account_id])
    await conn.execute(_RELEASE_FAILING, [account_id])


# ---- EP-11 ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """What a plan reads of the monitor (and re-checks under the lock)."""

    monitor_id: UUID
    status: str
    reason: str | None
    channel: str
    webhook_url: str | None
    secret_version: int | None

    @property
    def started(self) -> tuple[str, str | None, str, str | None]:
        return self.status, self.reason, self.channel, self.webhook_url


@dataclass(frozen=True, slots=True)
class Plan:
    """An EP-11 change, decided before the network work."""

    started: tuple[str, str | None, str, str | None]
    pause: bool = False
    resume: bool = False
    reactivate: bool = False
    to_webhook: bool = False
    to_poll: bool = False
    new_url: str | None = None

    @property
    def guard_url(self) -> str | None:
        """The URL the guard checks: a new one, or the stored one on a re-activation."""
        return self.new_url if self.new_url is not None else (self.started[3] if self.reactivate else None)

    @property
    def activates(self) -> bool:
        """Both caps apply (§7.3: resume, re-activation)."""
        return self.resume or self.reactivate


def _bad(name: str, reason: str) -> ProblemError:
    return invalid_request(
        "The change is not allowed in the monitor's state.", [InvalidParam(name=name, reason=reason)]
    )


_TO_EP14 = "the webhook secret must be reset: POST /v1/monitors/{monitor_id}/rotate-secret (EP-14)"
_BY_ACCOUNT = "the monitor resumes when the account is unsuspended"


def _blocked_reason(reason: str | None) -> str:
    return _TO_EP14 if reason == SECRET_RESET else _BY_ACCOUNT


def plan_patch(row: Row, present: Mapping[str, Any]) -> Plan:  # noqa: PLR0912 -- one branch per row of §7.4
    """§7.4's EP-11 rows for the members sent (``present``: the body's members that were set, ``None`` for a JSON
    null), with their 400s. ``query`` and ``name`` need no state."""
    status, reason, editable = row.status, row.reason, row.status in ("active", "paused")
    channel = present.get("channel", row.channel)
    to_webhook, to_poll = row.channel == "poll" and channel == "webhook", row.channel == "webhook" and channel == "poll"
    url_sent, url = "webhook_url" in present, present.get("webhook_url")
    new_url: str | None = None
    if (to_webhook or to_poll) and not editable:
        raise _bad("channel", "the channel changes only while the monitor is active or paused")
    if to_poll and url is not None:
        raise _bad("webhook_url", "a poll monitor has no webhook_url")
    if to_webhook:
        if url is None:
            raise _bad("webhook_url", "required when channel is webhook")
        new_url = url
    elif row.channel == "webhook" and not to_poll and url_sent:
        if url is None:
            raise _bad("webhook_url", "required while channel is webhook")
        new_url = url if url != row.webhook_url else None
    elif row.channel == "poll" and not to_webhook and url is not None:
        raise _bad("webhook_url", "a poll monitor has no webhook_url")
    pause = resume = reactivate = False
    wanted = present.get("status")
    if wanted == "paused" and status != "paused":
        if status != "active":
            raise _bad("status", "a suspended monitor cannot be paused")
        pause = True
    elif wanted == "active" and status != "active":
        if status == "paused":
            resume = True
        elif reason == WEBHOOK_FAILING:
            reactivate = True
        else:
            raise _bad("status", _blocked_reason(reason))
    if new_url is not None and status == "suspended" and not to_webhook:
        if reason != WEBHOOK_FAILING:
            raise _bad("webhook_url", _blocked_reason(reason))
        reactivate = True
    return Plan(row.started, pause, resume, reactivate, to_webhook, to_poll, new_url)


def patch_assignments(plan: Plan) -> dict[str, str]:
    """The plan's state, channel and URL changes as ``column: expression`` (the caller adds the query and the name;
    a query change's ``watch_from`` = the clock replaces a pause's frozen one, which it never precedes)."""
    sets: dict[str, str] = {}
    if plan.pause:
        sets |= {"status": "'paused'", **_frozen()}
    if plan.resume:
        sets |= {"status": "'active'", "watch_from": CLOCK}
    if plan.reactivate:
        sets |= {"status": "'active'", "status_reason": "NULL", "outbox_through": NEWEST_MATCH, **_CLEARED}
    if plan.new_url is not None:
        sets |= {"webhook_url": "%(url)s", **_CLEARED}
    if plan.to_webhook:
        sets |= {"channel": "'webhook'", "secret_version": "%(version)s", "secret_prefix": "%(prefix)s",
                 "outbox_through": NEWEST_MATCH}  # fmt: skip
    if plan.to_poll:
        sets |= {"channel": "'poll'", "webhook_url": "NULL", "secret_prefix": "NULL", "prev_secret_valid_until": "NULL",
                 **_CLEARED}  # fmt: skip
    return sets
