"""The GCP control file, ``control/gcp-budget.json``, as the VM reads it (Part 09 §9.2, §9.11; REQ-D1-03, REQ-F3-06).

The capper (``ops/capper/``) replaces the file on every budget notification of the current UTC month with
``{"month": "YYYY-MM", "ratio": n, "written_at": "<ISO-8601 UTC>"}``: the month of the notification's cost interval,
actual cost over the budget amount, and when the capper wrote it. The host half of the ops check fetches it every
5 minutes and mounts it read-only at ``CONTROL_FILE`` for the worker and ``api`` (M4c.3b). Its readers:

- the worker half's GCP-ratio row, which raises ``ops.alert`` and applies the cut (``es.ops.budget_cut``) while
  ``over_budget`` holds (M4c.3b);
- ``api``'s request lines, 2xx sampled at 10% while ``over_budget`` holds (M4c.3a);
- the freshness row, through ``age`` (older than 24 h; M4c.3b).

A file of another month, or a ratio below 1.0, changes nothing (§9.2). The module reads only the standard library and
``es.clock``, so a host tool can carry it beside ``es/clock.py`` (ADR-071 decision 1; ADR-072).
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

__all__ = [
    "CONTROL_FILE", "CUT_RATIO", "ControlFileError", "ControlReading", "month_of", "parse_control", "read_control",
]  # fmt: skip

CONTROL_FILE = Path("/run/es/control/gcp-budget.json")
CUT_RATIO = 1.0  # §9.2 "Effects on the VM": a control file for the current month with ratio >= 1.0
_KEYS = frozenset({"month", "ratio", "written_at"})
_MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


class ControlFileError(ValueError):
    """The file is not the capper's shape. The message names the field, never the file's content."""


def month_of(instant: datetime) -> str:
    """``YYYY-MM`` of ``instant``'s UTC month."""
    return instant.astimezone(UTC).strftime("%Y-%m")


@dataclass(frozen=True, slots=True)
class ControlReading:
    month: str  # YYYY-MM
    ratio: float  # actual cost over the budget amount
    written_at: datetime  # timezone-aware UTC

    def is_current(self, now: datetime) -> bool:
        return self.month == month_of(now)

    def over_budget(self, now: datetime) -> bool:
        """The file is in force: it is the current UTC month's and reads 1.0 or more."""
        return self.is_current(now) and self.ratio >= CUT_RATIO

    def age(self, now: datetime) -> timedelta:
        return now - self.written_at


def parse_control(raw: bytes | str) -> ControlReading:
    try:
        body = json.loads(raw)
    except ValueError:
        raise ControlFileError("the control file is not JSON") from None
    if not isinstance(body, dict) or set(body) != _KEYS:
        raise ControlFileError("the control file holds exactly month, ratio and written_at")
    month, ratio, written = body["month"], body["ratio"], body["written_at"]
    if not isinstance(month, str) or not _MONTH.fullmatch(month):
        raise ControlFileError("month is not YYYY-MM")
    if isinstance(ratio, bool) or not isinstance(ratio, int | float) or not math.isfinite(ratio) or ratio < 0:
        raise ControlFileError("ratio is not a finite number >= 0")
    try:
        at = datetime.fromisoformat(written) if isinstance(written, str) else None
    except ValueError:
        at = None
    if at is None or at.utcoffset() is None:
        raise ControlFileError("written_at is not an ISO-8601 time with its offset")
    return ControlReading(month, float(ratio), at.astimezone(UTC))


def read_control(path: Path = CONTROL_FILE) -> ControlReading | None:
    """The file's reading, or None while it is missing (before the first notification, or a failed fetch: the
    freshness row's concern). A malformed file raises ``ControlFileError``."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    return parse_control(raw)
