"""The ``ops.alert`` line and the once-an-hour rule (Part 09 §9.11 "The ops check"; REQ-D1-27, REQ-C6-32; ADR-075).

Every alert of the service reaches the operator by one path: a JSON line ``{"event": "ops.alert", "check": <id>,
"half": <host | worker | api | …>, …}`` in the journal, which the Ops Agent ships to ``_Default``, where exactly one of
the log-match policies A2 and A8 to A10 matches it by its check (one notification per 5 min at most per policy;
``ops/infra/es_infra/alerts.py``; M4c.7y, ADR-096). A check writes its line at most once an hour (``Throttle``;
``edge-mode`` once a day), however often it is found breached, and less often the longer the breach lasts: 0, 1, 3, 7,
15, 31 and 55 h, then daily.

- The worker half (``es.ops.ops_check``) and every process's own alerts go through ``AlertBridge``: a record logged as
  ``ALERT <check>[: detail]`` (the form every part already uses) also writes the ``ops.alert`` line, throttled per
  check in that process. The detail stays in the text line; the JSON line carries the check id, the half and the
  numbers a caller passes as ``extra={"alert": {…}}`` (numbers and ids only, never text: I-1). The worker's bridge
  keeps its throttle in a state file in its container, so a worker that restarts keeps it; the api's and ``es-admin``'s
  stay in memory (ADR-075's known limit; ADR-096).
- The host half (``es_host.ops_check``) writes the same line with ``alert_line`` and keeps its ``Throttle`` in its
  state file, because it runs as a fresh process every minute.

Standard library and ``es.clock`` only, so the host carries this module beside ``es/clock.py`` (ADR-071 decision 1).
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
from collections import deque
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any

from es.clock import SYSTEM_CLOCK, Clock

__all__ = [
    "ALERT_PREFIX", "EVENT", "INTERVAL", "AlertBridge", "Throttle", "WindowCount", "alert_line", "check_of",
    "install_alert_bridge",
]  # fmt: skip

EVENT = "ops.alert"
ALERT_PREFIX = "ALERT "
INTERVAL = timedelta(hours=1)  # §9.11: "at most once an hour per check (assumed)"
LONGEST_WAIT = timedelta(days=1)  # the doubling's ceiling: a breach that lasts repeats daily (ADR-096)
BREACH_GAP = timedelta(hours=2)  # no ``due`` call for longer than this: the next one starts a new breach
_TIMES = ("last", "since", "seen")
SAVE_SEEN = timedelta(minutes=1)  # the bridge saves when a check's ``seen`` moved this much since its last save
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
    """When each check may write its line; ``due`` says whether it may write now, and records it if so.

    Per check it keeps ``last`` (the last line), ``since`` (the start of the current breach) and ``seen`` (the last
    ``due`` call). A line is due when ``now - last >= max(interval, min(LONGEST_WAIT, (last - since) + 1 h))``, where
    ``interval`` is the check's own (``edge-mode``: a day) or ``INTERVAL``. So a check breached without a break writes
    at 0, 1, 3, 7, 15, 31 and 55 h, then every 24 h, and no wait is under ``INTERVAL`` (§9.11's "at most once an hour"
    read as a ceiling; ADR-096). A ``due`` call more than ``BREACH_GAP`` after the check's last one starts a new breach,
    and so does a ``last`` or ``since`` later than now (a clock set back): that one is due at once."""

    def __init__(
        self,
        intervals: Mapping[str, timedelta] | None = None,
        state: Mapping[str, tuple[datetime, datetime, datetime]] | None = None,
    ):
        self._intervals = dict(intervals or {})
        self._state: dict[str, tuple[datetime, datetime, datetime]] = dict(state or {})  # check: (last, since, seen)
        self._lock = threading.Lock()

    def due(self, check: str, now: datetime) -> bool:
        with self._lock:
            entry = self._state.get(check)
            if entry is None or entry[0] > now or entry[1] > now:
                self._state[check] = (now, now, now)
                return True
            last, since, seen = entry
            if now - seen > BREACH_GAP:
                since = now
            interval = self._intervals.get(check, INTERVAL)
            wait = max(interval, min(LONGEST_WAIT, (last - since) + INTERVAL))
            if now - last < wait:
                self._state[check] = (last, since, now)
                return False
            self._state[check] = (now, since, now)
            return True

    def dump(self) -> dict[str, dict[str, str]]:
        """``{check: {"last": iso, "since": iso, "seen": iso}}``. A loader from before M4c.7y drops every entry of this
        form (``fromisoformat`` refuses it) and starts empty: extra lines after a rollback, never lost ones."""
        with self._lock:
            return {
                check: {name: at.astimezone(UTC).isoformat() for name, at in zip(_TIMES, times, strict=True)}
                for check, times in sorted(self._state.items())
            }

    @classmethod
    def load(cls, saved: object, intervals: Mapping[str, timedelta] | None = None) -> Throttle:
        """From ``dump``'s mapping, or the older ``{check: iso}`` (all three times equal to it); anything unreadable
        starts empty, entry by entry (an extra line, never a lost one)."""
        state: dict[str, tuple[datetime, datetime, datetime]] = {}
        if isinstance(saved, dict):
            for check, value in saved.items():
                try:
                    if isinstance(value, dict):
                        last, since, seen = (_instant(value[name]) for name in _TIMES)
                    else:
                        last = since = seen = _instant(value)
                except (KeyError, TypeError, ValueError):
                    continue
                state[str(check)] = (last, since, seen)
        return cls(intervals, state)


def _instant(value: object) -> datetime:
    return datetime.fromisoformat(str(value)).astimezone(UTC)


class AlertBridge(logging.Handler):
    """Writes the ``ops.alert`` line for each ``ALERT <check>`` record, throttled per check, on its own stream.

    With ``state``, the throttle is loaded from that file and saved to it after the line, if any, is written: whenever a
    line was due, or the check's ``seen`` moved by ``SAVE_SEEN`` since its last save. The save writes a temporary file
    and replaces the old one, so a process killed mid-write leaves the old file whole. A file that cannot be read loads
    empty, and a save that fails is ignored: the line is already out (ADR-096)."""

    def __init__(
        self,
        half: str,
        stream: IO[str] | None = None,
        clock: Clock = SYSTEM_CLOCK,
        throttle: Throttle | None = None,
        state: Path | None = None,
    ):
        super().__init__(logging.WARNING)
        self.half = half
        self._stream = stream
        self._clock = clock
        self._state = state
        self._saved: dict[str, datetime] = {}  # check: its ``seen`` as last saved
        self.throttle = throttle or (_read_throttle(state) if state is not None else Throttle())

    def emit(self, record: logging.LogRecord) -> None:
        try:
            check = check_of(record.getMessage())
            if check is None:
                return
            now = self._clock.now()
            due = self.throttle.due(check, now)
            if due:
                extra = getattr(record, "alert", None)
                fields = (
                    {k: v for k, v in extra.items() if isinstance(v, int | float | bool)}
                    if isinstance(extra, dict)
                    else {}
                )
                stream = self._stream or sys.stderr
                stream.write(alert_line(check, self.half, fields) + "\n")
                stream.flush()
            saved = self._saved.get(check)
            if self._state is not None and (due or saved is None or not timedelta(0) <= now - saved < SAVE_SEEN):
                self._save(self._state)
                self._saved[check] = now
        except Exception:
            self.handleError(record)

    def _save(self, path: Path) -> None:
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            partial = path.with_name(path.name + ".partial")
            partial.write_text(json.dumps(self.throttle.dump(), sort_keys=True))
            os.replace(partial, path)
        except OSError:
            pass  # the line is already out; the next save tries again


def _read_throttle(path: Path) -> Throttle:
    try:
        saved: object = json.loads(path.read_text())
    except (OSError, ValueError):
        saved = None
    return Throttle.load(saved)


def install_alert_bridge(half: str, stream: IO[str] | None = None, state: Path | None = None) -> AlertBridge:
    """The process's bridge on the root logger (once: a second call returns the first). Only the worker passes
    ``state``, the file that keeps its throttle across a restart (ADR-096)."""
    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler, AlertBridge):
            return handler
    bridge = AlertBridge(half, stream, state=state)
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
