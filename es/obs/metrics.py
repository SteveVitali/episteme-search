"""The metrics registry (spec Part 09 §9.11; M0.8 owns it, first used for the ingest counters of Part 04 §4.13).

One process-wide registry of monotonic counters. A counter is declared once, with its help text, and only declared
names can be added to, so a typo fails loudly instead of exporting a stray series. Values are integers; nothing that
could carry text is a label or a value (I-1). ``render`` writes the Prometheus text exposition format, which §9.11's
scrape reads when M4c wires it; ``snapshot`` is what tests and the per-file log read.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable, Mapping

__all__ = ["METRICS", "MetricsRegistry"]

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
