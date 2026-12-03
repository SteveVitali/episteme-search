"""The convention every fake follows to record its inputs (spec §11.4.5: "Every fake records its inputs, which the
canary suite scans"; REQ-E1-06; M0.8 owns it, ADR-009).

A fake inherits ``Recording`` and calls ``record(operation, **inputs)`` first thing in each operation, before it
answers or raises a fault, so a call that fails is recorded too. ``calls`` keeps every ``Call`` in order;
``texts()`` flattens every string an input holds (nested sequences and mappings included), which is what a canary scan
reads: a canary word found there reached the fake. Inputs are kept as given, never truncated or redacted, because the
scan must see exactly what crossed the seam. Fakes live under ``tests/``, which no image ships.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = ["Call", "Recording"]


@dataclass(frozen=True, slots=True)
class Call:
    """One operation on a fake and the inputs it was given."""

    operation: str
    inputs: Mapping[str, Any]


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, bytes):
        yield value.decode("utf-8", "replace")
    elif isinstance(value, Mapping):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, Sequence | set | frozenset):
        for v in value:
            yield from _strings(v)


@dataclass
class Recording:
    """The recording half of a fake."""

    calls: list[Call] = field(default_factory=list)

    def record(self, operation: str, **inputs: Any) -> None:
        self.calls.append(Call(operation, dict(inputs)))

    def calls_to(self, operation: str) -> list[Call]:
        return [c for c in self.calls if c.operation == operation]

    def texts(self) -> list[str]:
        """Every string any recorded input holds."""
        return [s for c in self.calls for s in _strings(c.inputs)]

    def saw(self, word: str) -> bool:
        """Whether ``word`` (a canary) reached this fake in any input."""
        return any(word in s for s in self.texts())
