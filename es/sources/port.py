"""The document-source port (spec Part 03 §3.12, Part 04 §4.2; REQ-A3-29, REQ-C1-20, REQ-C3-01; ADR-009).

A source is anything that yields observations. Both adapters implement ``DocumentSource``, so the API, the schema and
the index do not change with the source (CC-NEWS; the second adapter is withdrawn, Q-114). M0.4 owns the values that
cross the port (``Observation``, ``Tombstone``, the rights types); this module owns the protocol around them.

- **Idempotence**: applying an observation twice changes nothing: keyed on ``(adapter_id, origin_ref)``, an upsert
  by ``url_key_hash``; an Episteme version not newer than the stored ``origin_version`` is a no-op.
- **Progress**: a unit's ``cursor_after`` is written to ``source_cursors`` in the transaction that commits its last
  batch; ``resume_token`` resumes inside a unit.
- **Restart**: ``read`` from the same unit and token yields the same observations in the same order.
- **Purity**: ``discover`` writes nothing; adapters never touch pipeline tables.

**Checkpoints.** ``read`` yields a ``Checkpoint`` after the observations of each batch: the token that resumes after
them, the adapter's own counters for them (§4.13's reading, pre-filter, content and cost keys), whether the unit is
done, the ``extraction_vid`` they were extracted with and, for CC-NEWS, each record's pointer. The pipeline commits
one batch per checkpoint (§4.13), so a unit's progress is exactly the last committed checkpoint. Every token carries
``next_seq``: the first source sequence not yet applied. An observation whose ``origin.source_seq`` is below the
unit's committed ``next_seq`` has been applied and is dropped (§4.2 "Adapter contract").
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from es.domain.observation import Observation, Tombstone

__all__ = [
    "Checkpoint",
    "Discovered",
    "DocumentSource",
    "Item",
    "RecordPointer",
    "WorkUnit",
    "cursor_advances",
    "next_seq",
]


@dataclass(frozen=True)
class WorkUnit:
    """One unit of work: a WARC file for CC-NEWS, one page of a scope's change feed for Episteme."""

    adapter_id: int
    scope: str
    unit_key: str
    cursor_after: dict[str, Any]
    resume_token: dict[str, Any] | None


@dataclass(frozen=True)
class Discovered:
    units: list[WorkUnit]
    next_cursor: dict[str, Any]
    truncated: bool


@dataclass(frozen=True)
class RecordPointer:
    """The rest of a CC-NEWS origin pointer (§4.11): the record's gzip-member length and its WARC-Record-ID. The
    observation carries the path and offset (``origin_ref``) and the WARC-Date (``crawled_at``)."""

    length: int
    record_id: str


@dataclass(frozen=True)
class Checkpoint:
    """The end of one batch of a unit's observations (see the module docstring)."""

    resume_token: dict[str, Any]
    counters: Mapping[str, int] = field(default_factory=dict)
    done: bool = False
    state_reason: str | None = None
    extraction_vid: str | None = None
    records: Mapping[int, RecordPointer] = field(default_factory=dict)  # by ``source_seq``


type Item = Observation | Tombstone | Checkpoint


class DocumentSource(Protocol):
    @property
    def adapter_id(self) -> int: ...  # 1 = CC-NEWS, 2 = Episteme

    def scopes(self) -> list[str]: ...  # [""] for CC-NEWS; source scopes or ["corpus"] for Episteme

    def discover(self, scope: str, cursor: dict[str, Any] | None, limit: int) -> Discovered: ...  # a pure read

    def read(self, unit: WorkUnit) -> Iterator[Item]: ...  # restartable


def next_seq(token: Mapping[str, Any] | None) -> int:
    """The first source sequence a resume token has not applied (0 for a fresh unit)."""
    value = (token or {}).get("next_seq", 0)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"resume token next_seq {value!r}")
    return value


def _position(adapter_id: int, cursor: Mapping[str, Any]) -> tuple[Any, ...]:
    """A cursor's place in its source's order: CC-NEWS ``{month, last_path}`` by path (a CC-NEWS file name sorts by
    its time), Episteme ``{change_seq}`` by sequence."""
    if adapter_id == 1:
        return (str(cursor["last_path"]),)
    return (int(cursor["change_seq"]),)


def cursor_advances(adapter_id: int, stored: Mapping[str, Any] | None, new: Mapping[str, Any]) -> bool:
    """Whether committing ``new`` moves the stored cursor forward. Units may commit out of order (a backfill runs newest
    first), so a cursor never moves back."""
    return stored is None or _position(adapter_id, new) > _position(adapter_id, stored)
