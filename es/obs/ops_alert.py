"""The ``ops.alert`` line and the once-an-hour rule (Part 09 §9.11 "The ops check"; REQ-D1-27, REQ-C6-32; ADR-075).

Every alert of the service reaches the operator by one path: a JSON line ``{"event": "ops.alert", "check": <id>,
"half": <host | worker | api | …>, …}`` in the journal, which the Ops Agent ships to ``_Default`` and policy A2 matches
on ``jsonPayload.event`` (one notification per 5 min at most; ``ops/infra/es_infra/alerts.py``). A check writes its line
at most once an hour (``Throttle``; ``edge-mode`` once a day), however often it is found breached.

- The worker half (``es.ops.ops_check``) and every process's own alerts go through ``AlertBridge``: a record logged as
  ``ALERT <check>[: detail]`` (the form every part already uses) also writes the ``ops.alert`` line, throttled per
  check in that process. The detail stays in the text line; the JSON line carries the check id, the half and the
  numbers a caller passes as ``extra={"alert": {…}}`` (numbers and ids only, never text: I-1).
- The host half (``es_host.ops_check``) writes the same line with ``alert_line`` and keeps its ``Throttle`` in its
  state file, because it runs as a fresh process every minute.

Standard library and ``es.clock`` only, so the host carries this module beside ``es/clock.py`` (ADR-071 decision 1).
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
from collections import deque
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import IO, Any

from es.clock import SYSTEM_CLOCK, Clock

__all__ = [
    "ALERT_PREFIX", "EVENT", "INTERVAL", "AlertBridge", "Throttle", "WindowCount", "alert_line", "check_of",
    "install_alert_bridge",
]  # fmt: skip

EVENT = "ops.alert"
ALERT_PREFIX = "ALERT "
INTERVAL = timedelta(hours=1)  # §9.11: "at most once an hour per check (assumed)"
_CHECK = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
type Scalar = int | float | bool | None


def check_of(message: str) -> str | None:
    """The check id of an ``ALERT <check>[: detail]`` message, or None for any other message."""
    rest = message[len(ALERT_PREFIX) :].split(None, 1) if message.startswith(ALERT_PREFIX) else []
    head = rest[0].rstrip(":") if rest else ""
    return head if _CHECK.fullmatch(head) else None


def alert_line(check: str, half: str, fields: Mapping[str, Scalar | str] | None = None) -> str:
    """One ``ops.alert`` JSON line. ``fields`` hold numbers, booleans and ids (short strings with no spaces)."""
    if not _CHECK.fullmatch(check):
        raise ValueError(f"check id {check!r}")
    body: dict[str, object] = {"severity": "ERROR", "event": EVENT, "check": check, "half": half}
    for name, value in (fields or {}).items():
        if isinstance(value, str) and not _CHECK.fullmatch(value):
            raise ValueError(f"field {name} of {check} is not an id")  # no free text in the line (I-1)
        body[name] = value
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


class Throttle:
    """When each check last wrote its line; ``due`` says whether it may write now, and records it if so."""

    def __init__(self, intervals: Mapping[str, timedelta] | None = None, last: Mapping[str, datetime] | None = None):
        self._intervals = dict(intervals or {})
        self._last: dict[str, datetime] = dict(last or {})
        self._lock = threading.Lock()

    def due(self, check: str, now: datetime) -> bool:
        with self._lock:
            last = self._last.get(check)
            if last is not None and now - last < self._intervals.get(check, INTERVAL):
                return False
            self._last[check] = now
            return True

    def dump(self) -> dict[str, str]:
        with self._lock:
            return {check: at.astimezone(UTC).isoformat() for check, at in sorted(self._last.items())}

    @classmethod
    def load(cls, saved: object, intervals: Mapping[str, timedelta] | None = None) -> Throttle:
        """From ``dump``'s mapping; anything unreadable starts empty (an extra line, never a lost one)."""
        last: dict[str, datetime] = {}
        if isinstance(saved, dict):
            for check, at in saved.items():
                try:
                    last[str(check)] = datetime.fromisoformat(str(at)).astimezone(UTC)
                except ValueError:
                    continue
        return cls(intervals, last)


class AlertBridge(logging.Handler):
    """Writes the ``ops.alert`` line for each ``ALERT <check>`` record, throttled per check, on its own stream."""

    def __init__(
        self, half: str, stream: IO[str] | None = None, clock: Clock = SYSTEM_CLOCK, throttle: Throttle | None = None
    ):
        super().__init__(logging.WARNING)
        self.half = half
        self._stream = stream
        self._clock = clock
        self.throttle = throttle or Throttle()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            check = check_of(record.getMessage())
            if check is None or not self.throttle.due(check, self._clock.now()):
                return
            extra = getattr(record, "alert", None)
            fields = (
                {k: v for k, v in extra.items() if isinstance(v, int | float | bool)} if isinstance(extra, dict) else {}
            )
            stream = self._stream or sys.stderr
            stream.write(alert_line(check, self.half, fields) + "\n")
            stream.flush()
        except Exception:
            self.handleError(record)


def install_alert_bridge(half: str, stream: IO[str] | None = None) -> AlertBridge:
    """The process's bridge on the root logger (once: a second call returns the first)."""
    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler, AlertBridge):
            return handler
    bridge = AlertBridge(half, stream)
    root.addHandler(bridge)
    return bridge


class WindowCount:
    """Events in a sliding window, in one process; ``add`` returns the count within the window after this one.

    Counted in one-minute buckets, so its memory is bounded by the window (61 integers for an hour), not by the
    traffic: the events it counts are refusals, which a flood makes by the million. An event leaves the count within
    a minute of its window's end."""

    BUCKET = timedelta(minutes=1)

    def __init__(self, window: timedelta, clock: Clock = SYSTEM_CLOCK) -> None:
        self._window = window
        self._clock = clock
        self._buckets: deque[list[Any]] = deque()  # [minute start, count], oldest first
        self._total = 0
        self._lock = threading.Lock()

    def add(self) -> int:
        now = self._clock.now()
        minute = now.replace(second=0, microsecond=0)
        with self._lock:
            if self._buckets and self._buckets[-1][0] == minute:
                self._buckets[-1][1] += 1
            else:
                self._buckets.append([minute, 1])
            self._total += 1
            while self._buckets and now - self._buckets[0][0] >= self._window + self.BUCKET:
                self._total -= self._buckets.popleft()[1]
            return self._total

    def __len__(self) -> int:  # the buckets held
        return len(self._buckets)
