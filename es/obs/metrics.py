"""The metrics registry (spec Part 09 §9.11; M0.8 owns it, first used for the ingest counters of Part 04 §4.13).

One process-wide registry of monotonic counters. A counter is declared once, with its help text, and only declared
names can be added to, so a typo fails loudly instead of exporting a stray series. Values are integers; nothing that
could carry text is a label or a value (I-1). ``render`` writes the Prometheus text exposition format; ``snapshot`` is
what tests and the per-file log read. §9.11 bills no custom series, so a process carries its counters as a log line
instead: ``metrics_line`` (``{"event": "ops.metrics", "process": …, "counters": {…}}``), which the api and the worker
write once an hour (``log_metrics_every``; M4c.3b). ``write_metrics_line`` writes it bare on standard error, never
through a log formatter, so the Ops Agent's ``parse_json`` makes it a ``jsonPayload`` (as the ``ops.alert`` line).
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import threading
from collections.abc import Iterable, Mapping
from typing import IO

__all__ = ["METRICS", "METRICS_EVENT", "MetricsRegistry", "log_metrics_every", "metrics_line", "write_metrics_line"]

METRICS_EVENT = "ops.metrics"

_NAME = re.compile(r"[a-z_][a-z0-9_]*")


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._help: dict[str, str] = {}
        self._values: dict[str, int] = {}

    def declare(self, name: str, help_text: str) -> None:
        """Declare a counter; declaring the same name again with the same help is a no-op."""
        if not _NAME.fullmatch(name):
            raise ValueError(f"metric name {name!r}")
        with self._lock:
            if self._help.setdefault(name, help_text) != help_text:
                raise ValueError(f"metric {name} declared twice with different help")
            self._values.setdefault(name, 0)

    def declare_all(self, names: Iterable[str], help_text: str) -> None:
        for name in names:
            self.declare(name, help_text)

    def add(self, name: str, value: int = 1) -> None:
        if value < 0:
            raise ValueError(f"counter {name} cannot decrease")
        with self._lock:
            if name not in self._values:
                raise KeyError(f"metric {name} is not declared")
            self._values[name] += value

    def add_all(self, values: Mapping[str, int]) -> None:
        for name, value in values.items():
            self.add(name, value)

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._values)

    def render(self) -> str:
        with self._lock:
            lines: list[str] = []
            for name in sorted(self._values):
                lines += [f"# HELP {name} {self._help[name]}", f"# TYPE {name} counter", f"{name} {self._values[name]}"]
            return "\n".join(lines) + "\n"


METRICS = MetricsRegistry()


def metrics_line(process: str, registry: MetricsRegistry = METRICS, extra: Mapping[str, object] | None = None) -> str:
    """The process's counters as one JSON line (numbers only), with ``extra``'s database readings when given."""
    body = {"severity": "INFO", "event": METRICS_EVENT, "process": process, "counters": registry.snapshot(),
            **(extra or {})}  # fmt: skip
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def write_metrics_line(
    process: str, registry: MetricsRegistry = METRICS, extra: Mapping[str, object] | None = None,
    stream: IO[str] | None = None,
) -> None:  # fmt: skip
    """``metrics_line`` as one bare line on ``stream`` (standard error by default)."""
    out = stream or sys.stderr
    out.write(metrics_line(process, registry, extra) + "\n")
    out.flush()


async def log_metrics_every(process: str, interval_s: float = 3600.0, registry: MetricsRegistry = METRICS) -> None:
    """Write ``metrics_line`` every ``interval_s`` until cancelled (the api's lifespan task)."""
    while True:
        await asyncio.sleep(interval_s)
        write_metrics_line(process, registry)
