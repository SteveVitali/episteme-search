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
from typing import TYPE_CHECKING, Any, Final, Literal

from es.config.settings import Settings
from es.ingest import embed
from es.llm import spend, summary_cache
from es.monitors import deliveries, sweep
from es.monitors import embedding as monitor_embedding
from es.search import frozen
from es.search.query_embedding import QueryEmbedder
from es.shell import metering, purge
from es.sources.ccnews import adapter, poller  # the sources import the queue module, never this registry
from es.vendors.voyage import voyage_client
from es.worker import lexeme_df, pacing, removal, retention

if TYPE_CHECKING:
    from es.worker.worker import JobContext

__all__ = ["MONTH", "REGISTRY", "SLOTS", "Handler", "JobKind", "Registry", "Schedule", "Slot"]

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


MONTH: Final = "month"  # a calendar month in UTC: ``retention_monthly`` runs on the 1st (§3.8.1)
_SHORTEST_MONTH = timedelta(days=28)


@dataclass(frozen=True)
class Schedule:
    """A kind's cadence in §3.8.1: every ``every``, at ``offset`` into each period (hourly at :20 is one hour at 20
    minutes); ``every = MONTH`` is the calendar month in UTC, at ``offset`` from its first midnight. The worker inserts
    the ``schedules`` row named after the kind when it is missing, and never changes an existing row (an operator may
    have disabled it)."""

    every: timedelta | Literal["month"]
    offset: timedelta = timedelta(0)

    def __post_init__(self) -> None:
        period = _SHORTEST_MONTH if self.every == MONTH else self.every
        if not isinstance(period, timedelta) or period <= timedelta(0) or not timedelta(0) <= self.offset < period:
            raise ValueError("a schedule needs a positive period (or MONTH) and an offset inside it")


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
    # Part 03 §3.5.1, §3.8.1: the 6-hour sweep, every 15 minutes (assumed), on the same stage: its precheck reads the
    # budget, prices and ledger state the embed handler reads (ADR-048).
    stall = embed.make_embed_stall_handler(stage)
    registry.add(JobKind("embed_stall", "embed", stall, schedule=Schedule(timedelta(minutes=15))))
    # Part 07 §7.1, §3.8.1 (M4a.1): hourly (assumed), a monitor's pending query embedding, on the query encoder and the
    # stage's spend line.
    filler = monitor_embedding.make_monitor_embed(
        lambda: QueryEmbedder(lambda: voyage_client(Settings.from_env(), stage.gate), gate=stage.gate), stage.ledger
    )
    registry.add(JobKind("monitor_embed", "embed", filler, schedule=Schedule(timedelta(hours=1))))
    # Part 07 §7.2, §3.8.1 (M4a.2): the one global sweep, every 60 s in the single monitors slot; its natural key is the
    # UTC minute (the scheduler's period start). M4a.4's outbox step (§7.5) is its after-sweep call.
    evaluate = sweep.make_monitors_eval(after_sweep=deliveries.outbox)
    registry.add(JobKind("monitors_eval", "monitors", evaluate, schedule=Schedule(timedelta(minutes=1))))
    # Part 06 §6.10, Part 05 §5.11, Part 10 §10.4: 00:00 UTC daily, Claude's rows and Voyage's; a cap change applies at
    # its first reader.
    registry.add(JobKind("budget_pacing", "maintenance", pacing.budget_pacing, schedule=Schedule(timedelta(days=1))))
    # Part 06 §6.9, Part 03 §3.8.1 (M3.3): every 60 s (assumed); Claude reservations that nothing settled.
    registry.add(JobKind("spend_sweep", "maintenance", spend.spend_sweep, schedule=Schedule(timedelta(minutes=1))))

    # Part 03 §3.6.1, §3.8.1: hourly; rate_limits rows idle 23 hours (Part 08 §8.5) and expired banned_identities
    # (M4b.1).
    registry.add(JobKind("purge_limits", "maintenance", purge.purge_limits, schedule=Schedule(timedelta(hours=1))))
    # Part 03 §3.6.1, §3.8.1, Part 08 §8.2 (M4b.2): every 15 minutes; expired or idle console_sessions.
    every_15 = Schedule(timedelta(minutes=15))
    registry.add(JobKind("purge_sessions", "maintenance", purge.purge_sessions, schedule=every_15))
    # Part 03 §3.6.1, §3.8.1: every 5 minutes; expired search_sets (M1.6b), idempotency_records (M3.2) and
    # inflight_leases (M3.6).
    registry.add(JobKind("expire_short", "maintenance", frozen.expire_short, schedule=Schedule(timedelta(minutes=5))))

    # Part 05 §5.2.5, Part 03 §3.8.1: daily; the hour is not stated, so 01:00 UTC, clear of the 00:00 budget pacing and
    # the 02:00 to 04:00 maintenance jobs (ADR-016).
    registry.add(
        JobKind(
            "lexeme_df", "maintenance", lexeme_df.lexeme_df, schedule=Schedule(timedelta(days=1), timedelta(hours=1))
        )
    )

    # Part 03 §3.6.1, §3.8.1 (M1.7a): retention daily at 03:00 UTC with a 15-minute lease; retention_monthly on the
    # 1st at 04:00 UTC; outlet_stats hourly (assumed), the scheduled refresh of the window's stored count (§3.5.3).
    registry.add(
        JobKind(
            "retention",
            "maintenance",
            retention.retention,
            lease=timedelta(minutes=15),
            schedule=Schedule(timedelta(days=1), timedelta(hours=3)),
        )
    )
    monthly = Schedule(MONTH, timedelta(hours=4))
    registry.add(JobKind("retention_monthly", "maintenance", retention.retention_monthly, schedule=monthly))
    registry.add(JobKind("outlet_stats", "maintenance", retention.outlet_stats, schedule=Schedule(timedelta(hours=1))))
    # Part 03 §3.8.1, Part 08 §8.6 (M3.1): quota_check at 03:30 UTC, the closed day's counters against the ledger.
    at_0330 = Schedule(timedelta(days=1), timedelta(hours=3, minutes=30))
    registry.add(JobKind("quota_check", "maintenance", metering.quota_check, schedule=at_0330))

    # Part 03 §3.6.1, §3.6.3, §3.8.1 (M1.7b): purge_removed every 15 minutes; suppression_check nightly at 02:00 UTC
    # (assumed); reingest_record, put-back's one record, in the ingest slot, natural key the suppression id.
    registry.add(
        JobKind("purge_removed", "maintenance", removal.purge_removed, schedule=Schedule(timedelta(minutes=15)))
    )
    nightly = Schedule(timedelta(days=1), timedelta(hours=2))
    registry.add(JobKind("suppression_check", "maintenance", removal.suppression_check, schedule=nightly))
    registry.add(JobKind("reingest_record", "ingest", adapter.reingest_record_handler()))

    # Part 03 §3.8.1, Part 06 §6.8 (M3.7): nightly; the hour is not stated, so 04:30 UTC, clear of the jobs above.
    at_0430 = Schedule(timedelta(days=1), timedelta(hours=4, minutes=30))
    registry.add(JobKind("summary_sweep", "maintenance", summary_cache.summary_sweep, schedule=at_0430))


_register_production(REGISTRY)
