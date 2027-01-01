"""The capper's rule (Part 09 §9.2's table; REQ-D1-03; REQ-D2-06's stop at 120%).

| Notification | Action |
|---|---|
| ``costIntervalStart`` is not the current UTC month | ignore |
| any other | replace ``control/gcp-budget.json`` = ``{"month","ratio","written_at"}`` |
| ratio >= the stop ratio (1.2) | the above; stop the target VM if it runs; log ``capper.stopped`` |

The ratio is the notification's ``costAmount`` over its ``budgetAmount`` (actual spend): a forecast threshold changes
nothing here. Amounts are compared as decimals, so $76.80 of $64 is exactly 1.2. Every current-month notification
rewrites the file (a silent feed shows as an old file, §9.11), so a duplicate changes only ``written_at``. The rule
never touches billing, never starts, deletes or creates anything but the one object, and alerting on
``capper.stopped`` is policy A7's (M4c.3b; A2's until M4c.7y split it, Q-117).

A message that is not a budget notification is logged and dropped: it would fail every retry. A failed write or stop
is logged and raised after the other step has run, so the trigger retries the event; a retry is idempotent, and one
that arrives after the month turned is ignored by the month rule.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Protocol

from es.clock import Clock

__all__ = [
    "CONTROL_OBJECT",
    "CapperError",
    "Gcp",
    "Notification",
    "NotificationError",
    "Outcome",
    "Target",
    "handle",
    "parse",
    "render",
]

CONTROL_OBJECT = "control/gcp-budget.json"
RUNNING = "RUNNING"  # Compute Engine's status of a running instance; any other status is left as it is
ENV = ("ES_CAPPER_PROJECT", "ES_CAPPER_ZONE", "ES_CAPPER_INSTANCE", "ES_CAPPER_BUCKET", "ES_CAPPER_STOP_RATIO")

type Log = Callable[..., None]


class NotificationError(ValueError):
    """The message is not a budget notification this rule can read."""


class CapperError(RuntimeError):
    """A write or a stop failed; raised so that the trigger retries the event."""


@dataclass(frozen=True, slots=True)
class Notification:
    month: str  # YYYY-MM of costIntervalStart, in UTC
    cost: Decimal
    budget: Decimal

    @property
    def ratio(self) -> Decimal:
        return self.cost / self.budget


@dataclass(frozen=True, slots=True)
class Target:
    """Where the capper acts. The program sets these as the function's environment (``ops/infra``)."""

    project: str
    zone: str
    instance: str  # es-vm; es-drill only for the live capper test (§9.13)
    bucket: str  # <project>-es-control
    stop_ratio: Decimal  # [budgets] capper_stop_ratio

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Target:
        missing = [name for name in ENV if not env.get(name)]
        if missing:
            raise CapperError(f"the function's environment lacks {', '.join(missing)}")
        try:
            ratio = Decimal(env["ES_CAPPER_STOP_RATIO"])
        except InvalidOperation:
            raise CapperError("ES_CAPPER_STOP_RATIO is not a number") from None
        if not ratio.is_finite() or ratio <= 0:
            raise CapperError("ES_CAPPER_STOP_RATIO is not a positive number")
        return cls(env["ES_CAPPER_PROJECT"], env["ES_CAPPER_ZONE"], env["ES_CAPPER_INSTANCE"],
                   env["ES_CAPPER_BUCKET"], ratio)  # fmt: skip


class Gcp(Protocol):
    """The only three calls the capper makes (``es_capper.gcp.GcpRest``; fakes in the tests)."""

    def write_object(self, bucket: str, name: str, body: bytes) -> None: ...

    def instance_status(self, target: Target) -> str: ...

    def stop_instance(self, target: Target) -> None: ...


class Outcome(StrEnum):
    IGNORED = "ignored"
    WRITTEN = "written"
    STOPPED = "stopped"  # written, and the VM was running and is being stopped
    NOT_RUNNING = "not-running"  # written, at the stop ratio, and the VM was not running


def _amount(body: Mapping[str, Any], key: str) -> Decimal:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        raise NotificationError(f"{key} is not a number")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise NotificationError(f"{key} is not a finite amount >= 0")
    return amount


def parse(data: Mapping[str, Any]) -> Notification:
    """The budget notification inside a Pub/Sub CloudEvent's data (``{"message": {"data": <base64 JSON>, ...}}``)."""
    try:
        encoded = data["message"]["data"]
        body = json.loads(base64.b64decode(encoded, validate=True), parse_float=Decimal)
        start = datetime.fromisoformat(body["costIntervalStart"])
    except KeyError, TypeError, ValueError, binascii.Error:
        raise NotificationError("not a budget notification (message.data, costIntervalStart)") from None
    if start.utcoffset() is None:
        raise NotificationError("costIntervalStart has no offset")
    budget = _amount(body, "budgetAmount")
    if budget == 0:
        raise NotificationError("budgetAmount is 0")
    return Notification(start.astimezone(UTC).strftime("%Y-%m"), _amount(body, "costAmount"), budget)


def render(note: Notification, now: datetime) -> bytes:
    """The control file of §9.2: the month, the ratio and when it was written."""
    body = {"month": note.month, "ratio": float(note.ratio), "written_at": now.astimezone(UTC).strftime("%FT%TZ")}
    return json.dumps(body, separators=(",", ":")).encode()


def _log(event: str, severity: str = "INFO", **fields: object) -> None:
    """One structured line on stdout, which Cloud Run turns into a log entry (``jsonPayload.event``)."""
    print(json.dumps({"severity": severity, "message": event, "event": event, **fields}, sort_keys=True), flush=True)


def _why(exc: Exception) -> dict[str, object]:
    """The ``capper.failed`` fields: the failure's class and, for an HTTP error, its status, never its text. The error
    raised after it chains the first failure, whose message for urllib's ``HTTPError`` is the status and reason."""
    code = getattr(exc, "code", None)
    return {"reason": type(exc).__name__} | ({"http_status": code} if isinstance(code, int) else {})


def handle(data: Mapping[str, Any], gcp: Gcp, clock: Clock, target: Target, log: Log = _log) -> Outcome:
    """Apply §9.2's table to one event."""
    try:
        note = parse(data)
    except NotificationError as exc:
        log("capper.ignored", "WARNING", reason=str(exc))
        return Outcome.IGNORED
    now = clock.now()
    current = now.astimezone(UTC).strftime("%Y-%m")
    if note.month != current:
        log("capper.ignored", reason="another month", month=note.month, current=current)
        return Outcome.IGNORED
    ratio = float(note.ratio)
    failed: list[tuple[str, Exception]] = []
    try:
        gcp.write_object(target.bucket, CONTROL_OBJECT, render(note, now))
    except Exception as exc:  # the stop below still runs
        failed.append(("write", exc))
        log("capper.failed", "ERROR", step="write", **_why(exc))
    else:
        log("capper.written", month=note.month, ratio=ratio)
    outcome = Outcome.WRITTEN
    if note.ratio >= target.stop_ratio:
        try:
            status = gcp.instance_status(target)
            if status == RUNNING:
                gcp.stop_instance(target)
                outcome = Outcome.STOPPED
                log("capper.stopped", "ALERT", instance=target.instance, month=note.month, ratio=ratio)
            else:
                outcome = Outcome.NOT_RUNNING
                log("capper.not_running", instance=target.instance, status=status, ratio=ratio)
        except Exception as exc:
            failed.append(("stop", exc))
            log("capper.failed", "ERROR", step="stop", instance=target.instance, **_why(exc))
    if failed:
        steps = ", ".join(step for step, _ in failed)
        raise CapperError(f"capper step(s) failed: {steps}") from failed[0][1]
    return outcome
