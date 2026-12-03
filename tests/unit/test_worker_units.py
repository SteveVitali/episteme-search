"""Pure parts of the queue and worker (spec Part 03 §3.4, §3.8, §3.8.1; M0.3): ``last_error`` codes, the backoff,
the lock-order guard, the slot table and the kind registry, and schedule keys."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import ClassVar
from zoneinfo import ZoneInfo

import psycopg.errors
import pytest

from es.worker import queue
from es.worker.kinds import SLOTS, JobKind, Registry
from es.worker.queue import (
    ClaimedJob,
    FencedStep,
    LockOrderError,
    LockStage,
    PermanentJobError,
    QueueConfig,
    RetryableJobError,
    backoff,
    error_code,
)
from es.worker.schedules import period_key
from es.worker.worker import JobContext

CANARY = "qelvorintast"


class _Coded(RetryableJobError):
    code: ClassVar[str | None] = "upstream_429"


class _BadCode(PermanentJobError):
    code: ClassVar[str | None] = "has spaces and " + CANARY


def test_error_code_is_the_class_and_its_declared_code_never_the_message() -> None:
    assert error_code(_Coded(f"refused {CANARY}")) == f"{__name__}._Coded:upstream_429"
    assert error_code(ValueError(CANARY)) == "builtins.ValueError"
    assert error_code(psycopg.errors.UniqueViolation(f"Key (v)=({CANARY}) exists")) == (
        "psycopg.errors.UniqueViolation:23505"
    )
    assert error_code(_BadCode()) == f"{__name__}._BadCode"  # a code outside the pattern is dropped
    instance = _Coded("x")
    instance.code = CANARY  # type: ignore[misc]  # an instance attribute is runtime data: never read
    assert CANARY not in error_code(instance)


def test_backoff_doubles_from_thirty_seconds_to_an_hour() -> None:
    assert [backoff(n).total_seconds() for n in range(1, 9)] == [30, 60, 120, 240, 480, 960, 1920, 3600]
    assert backoff(40) == timedelta(hours=1)


@pytest.mark.parametrize(
    "bad",
    [
        {"lease": timedelta(0)},
        {"backoff_cap": timedelta(seconds=1)},
        {"retry_jitter": 1.0},
        {"poll_interval": timedelta(0)},
    ],
)
def test_queue_config_refuses_nonsense(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        QueueConfig(**bad)  # type: ignore[arg-type]


def test_queue_config_defaults_are_section_3_8s() -> None:
    config = QueueConfig()
    assert (config.lease, config.backoff_base, config.backoff_cap) == (
        timedelta(minutes=5),
        timedelta(seconds=30),
        timedelta(hours=1),
    )
    assert (config.retry_jitter, config.poll_interval, config.reaper_interval) == (
        0.2,
        timedelta(seconds=5),
        timedelta(seconds=15),
    )


def _step() -> FencedStep:
    job = ClaimedJob(1, "k", "key", {}, 1, 1, 8, timedelta(minutes=5))
    return FencedStep(conn=None, job=job)  # type: ignore[arg-type]  # take() never touches the connection


def test_a_step_takes_locks_in_section_3_4s_order_only() -> None:
    step = _step()
    for stage in (LockStage.RIGHTS, LockStage.CLOCK, LockStage.ROWS, LockStage.ROWS):
        step.take(stage)
    with pytest.raises(LockOrderError, match="CLOCK after ROWS"):
        step.take(LockStage.CLOCK)
    skipping = _step()
    skipping.take(LockStage.CLOCK)  # a step need not take every lock
    with pytest.raises(LockOrderError):
        skipping.take(LockStage.RIGHTS)
    assert list(LockStage) == [LockStage.FENCE, LockStage.RIGHTS, LockStage.CLOCK, LockStage.ROWS]


def test_the_slots_are_section_3_8_1s() -> None:
    assert {name: (slot.size, slot.claims_jobs) for name, slot in SLOTS.items()} == {
        "ingest": (1, True),
        "embed": (1, True),
        "monitors": (1, True),
        "deliveries": (4, False),
        "maintenance": (1, True),
    }


async def _noop(ctx: JobContext) -> None:
    return None


def test_the_registry_refuses_a_second_row_an_unknown_slot_and_the_deliveries_slot() -> None:
    reg = Registry()
    row = reg.add(JobKind("ingest_file", "ingest", _noop, priority=10))
    assert reg.get("ingest_file") is row and len(reg) == 1
    with pytest.raises(ValueError, match="twice"):
        reg.add(JobKind("ingest_file", "ingest", _noop))
    with pytest.raises(ValueError, match="no slot"):
        reg.add(JobKind("x", "nowhere", _noop))
    with pytest.raises(ValueError, match="claims no jobs"):
        reg.add(JobKind("deliver", "deliveries", _noop))
    with pytest.raises(ValueError, match="positive"):
        reg.add(JobKind("y", "ingest", _noop, lease=timedelta(0)))
    reg.add(JobKind("retention", "maintenance", _noop, lease=timedelta(minutes=15)))
    assert {slot.name: [k.name for k in kinds] for slot, kinds in reg.by_slot().items()} == {
        "ingest": ["ingest_file"],
        "maintenance": ["retention"],
    }


def test_period_key_is_rfc3339_utc() -> None:
    instant = datetime(2026, 3, 8, 3, 20, tzinfo=ZoneInfo("America/New_York"))
    assert period_key("ccnews_list", instant) == "ccnews_list:2026-03-08T07:20:00Z"
    assert period_key("x", instant + timedelta(microseconds=5)) == "x:2026-03-08T07:20:00.000005Z"
    assert period_key("y", datetime(2026, 1, 1, tzinfo=UTC)) == "y:2026-01-01T00:00:00Z"


def test_terminal_states_are_the_four_that_end_a_job() -> None:
    assert set(queue.TERMINAL_STATES) == {"succeeded", "failed", "dead", "cancelled"}
