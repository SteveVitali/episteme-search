"""The worker's slots and the job-kind registry (spec Part 03 §3.8.1).

A slot is a concurrency limit, not a priority: the worker runs at most ``size`` jobs of a slot's kinds at once, and
claims within a slot by ``priority, run_after``. Every kind has a row naming its slot ("A new kind needs a row here").
The tickets that own a kind add its row to ``REGISTRY`` with its handler (``ccnews_list`` M0.5, ``ingest_file`` and
``embed`` M0.8, the maintenance kinds their M1+ owners); a kind with a cadence carries its ``Schedule``. The
deliveries slot claims ``webhook_deliveries`` rather than jobs (M4a.4), so no kind names it.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from es.config.settings import Settings
from es.ingest import embed
from es.search import budget, frozen
from es.shell import purge
from es.sources.ccnews import adapter, poller  # the sources import the queue module, never this registry
from es.vendors.voyage import voyage_client
from es.worker import lexeme_df

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = ["REGISTRY", "SLOTS", "Handler", "JobKind", "Registry", "Schedule", "Slot"]

type Handler = Callable[["JobContext"], Coroutine[Any, Any, None]]


@dataclass(frozen=True)
class Slot:
    name: str
    size: int
    claims_jobs: bool = True  # False for deliveries: they claim webhook_deliveries rows (Part 07 §7.5)


# §3.8.1's slots and sizes.
SLOTS: Mapping[str, Slot] = MappingProxyType(
    {
        "ingest": Slot("ingest", 1),
        "embed": Slot("embed", 1),
        "monitors": Slot("monitors", 1),
        "deliveries": Slot("deliveries", 4, claims_jobs=False),
        "maintenance": Slot("maintenance", 1),
    }
)


@dataclass(frozen=True)
class Schedule:
    """A kind's cadence in §3.8.1: every ``every``, at ``offset`` into each period (hourly at :20 is one hour at 20
    minutes). The worker inserts the ``schedules`` row named after the kind when it is missing, and never changes an
    existing row (an operator may have disabled it)."""

    every: timedelta
    offset: timedelta = timedelta(0)

    def __post_init__(self) -> None:
        if self.every <= timedelta(0) or not timedelta(0) <= self.offset < self.every:
            raise ValueError("a schedule needs a positive period and an offset inside it")


@dataclass(frozen=True)
class JobKind:
    """One row of §3.8.1: the kind, its slot, its handler, its default priority and its lease (5 min, or 15 min for
    ``retention``; ``None`` takes the queue's configured lease)."""

    name: str
    slot: str
    handler: Handler = field(compare=False)
    priority: int = 100
    lease: timedelta | None = None
    schedule: Schedule | None = None


class Registry:
    """Kind → row. Refuses a kind twice, an unknown slot, and a slot that claims no jobs."""

    def __init__(self, slots: Mapping[str, Slot] = SLOTS) -> None:
        self._slots = slots
        self._kinds: dict[str, JobKind] = {}

    def add(self, kind: JobKind) -> JobKind:
        slot = self._slots.get(kind.slot)
        if slot is None:
            raise ValueError(f"kind {kind.name!r}: no slot {kind.slot!r} in §3.8.1")
        if not slot.claims_jobs:
            raise ValueError(f"kind {kind.name!r}: the {slot.name} slot claims no jobs")
        if kind.name in self._kinds:
            raise ValueError(f"kind {kind.name!r} is registered twice")
        if kind.lease is not None and kind.lease <= timedelta(0):
            raise ValueError(f"kind {kind.name!r}: a lease must be positive")
        self._kinds[kind.name] = kind
        return kind

    def get(self, name: str) -> JobKind | None:
        return self._kinds.get(name)

    def __iter__(self) -> Iterator[JobKind]:
        return iter(self._kinds.values())

    def __len__(self) -> int:
        return len(self._kinds)

    @property
    def slots(self) -> Mapping[str, Slot]:
        return self._slots

    def by_slot(self) -> dict[Slot, list[JobKind]]:
        """The slots that have at least one kind, each with its kinds."""
        grouped: dict[Slot, list[JobKind]] = {}
        for kind in self._kinds.values():
            grouped.setdefault(self._slots[kind.slot], []).append(kind)
        return grouped


# The production registry: each kind's owning ticket adds its row here.
REGISTRY = Registry()


def _register_production(registry: Registry) -> None:
    # Part 04 §4.3: hourly at :20 UTC (uploads land at about :05), priority 10.
    registry.add(
        JobKind(
            "ccnews_list",
            "ingest",
            poller.make_handler(poller.production_client),
            priority=10,
            schedule=Schedule(timedelta(hours=1), timedelta(minutes=20)),
        )
    )

    # Part 04 §4.2: natural key the WARC path; priority 10 live, 100 backfill (set by the enqueuer).
    registry.add(JobKind("ingest_file", "ingest", adapter.ingest_file_handler(), priority=10))

    # Part 04 §4.12 (M1.5): the embed stage on the real Voyage client, built lazily, at the first batch that needs a
    # call, so no client exists while the opt-out is unset; the real-client rule refuses one in test and drill modes.
    stage = embed.EmbedStage(lambda: voyage_client(Settings.from_env(), stage.gate))
    registry.add(JobKind("embed", "embed", embed.make_embed_handler(stage.client_factory, stage=stage)))
    # Part 03 §3.5.1, §3.8.1: the 6-hour sweep, every 15 minutes (assumed).
    registry.add(JobKind("embed_stall", "embed", embed.embed_stall, schedule=Schedule(timedelta(minutes=15))))
    # Part 06 §6.10, Part 05 §5.11, Part 10 §10.4: 00:00 UTC daily; a cap change applies at its first reader.
    registry.add(JobKind("budget_pacing", "maintenance", budget.budget_pacing, schedule=Schedule(timedelta(days=1))))

    # Part 03 §3.6.1, §3.8.1: hourly; rate_limits rows idle 23 hours (Part 08 §8.5). M4b.1 adds banned_identities.
    registry.add(JobKind("purge_limits", "maintenance", purge.purge_limits, schedule=Schedule(timedelta(hours=1))))
    # Part 03 §3.6.1, §3.8.1: every 5 minutes; expired search_sets (M1.6b). M3.2 adds idempotency_records, M3.6 the
    # expired inflight_leases.
    registry.add(JobKind("expire_short", "maintenance", frozen.expire_short, schedule=Schedule(timedelta(minutes=5))))

    # Part 05 §5.2.5, Part 03 §3.8.1: daily; the hour is not stated, so 01:00 UTC, clear of the 00:00 budget pacing and
    # the 02:00 to 04:00 maintenance jobs (ADR-016).
    registry.add(
        JobKind(
            "lexeme_df", "maintenance", lexeme_df.lexeme_df, schedule=Schedule(timedelta(days=1), timedelta(hours=1))
        )
    )


_register_production(REGISTRY)
