"""``/healthz``'s one statement as ``es_api`` on a migrated database (Part 09 §9.9; REQ-D1-26; M4c.3a).

The unit tests (``tests/unit/test_healthz.py``) run the route on a fake pool; this runs the statement itself, so the
role's grants and the stored shapes (``serving_gate``'s object, ``ingested_through``'s JSON string) are the real ones.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta

from psycopg_pool import AsyncConnectionPool

from es.ops.health import WORKER_HEARTBEAT_KEY, HealthCheck, Reading
from tests.support.database import Database
from tests.support.shell import api_dsn, db_now, owner

RELEASE = "sha256:" + "b" * 64


def _read(db: Database, started: datetime | None = None) -> Reading:
    async def body() -> Reading:
        async with AsyncConnectionPool(api_dsn(db), min_size=1, open=False) as pool:
            check = HealthCheck(pool.connection, RELEASE, started)
            check.ready = True
            return await check.read()

    return asyncio.run(body())


def _heartbeat(db: Database, ago: str) -> None:
    owner(db, f"INSERT INTO instance_state (key, value) VALUES ('{WORKER_HEARTBEAT_KEY}', to_jsonb(now() - interval "  # noqa: S608
              f"'{ago}')) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")  # fmt: skip


def test_the_check_reads_the_gate_the_heartbeat_and_the_lag_as_es_api(db: Database) -> None:
    started = db_now(db) - timedelta(seconds=30)
    reading = _read(db, started)  # no heartbeat key yet: the age counts from the api's start (ADR-095)
    assert reading.worker_heartbeat_age_s is not None and 30 <= reading.worker_heartbeat_age_s < 60
    assert reading == Reading("ok", reading.worker_heartbeat_age_s, None)  # migrate opened the gate (§3.11.2; M4c.5b)
    owner(db, "DELETE FROM instance_state WHERE key = 'serving_gate'")  # as before the gate ever ran
    reading = _read(db, started)
    assert (reading.state, reading.ingest_lag_s) == ("starting", None)  # nothing written yet: no gate, no ingest
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('serving_gate', %s)",
          [json.dumps({"state": "closed", "reason": "restored", "at": "2026-12-23T00:00:00Z"})])  # fmt: skip
    assert _read(db).state == "gate closed"
    owner(db, "UPDATE instance_state SET value = %s WHERE key = 'serving_gate'",
          [json.dumps({"state": "open", "reason": "", "at": "2026-12-23T00:00:00Z"})])  # fmt: skip
    _heartbeat(db, "90 seconds")
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('ingested_through', to_jsonb(now() - interval "
              "'1 hour')) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")  # fmt: skip
    reading = _read(db, db_now(db) - timedelta(hours=2))
    assert reading.state == "ok"
    assert reading.worker_heartbeat_age_s is not None and 90 <= reading.worker_heartbeat_age_s < 120
    assert reading.ingest_lag_s is not None and 3600 <= reading.ingest_lag_s < 3630


def _age(db: Database, started: datetime) -> int:
    age = _read(db, started).worker_heartbeat_age_s
    assert age is not None
    return age


def test_the_worker_heartbeat_counts_from_the_later_of_the_key_and_the_apis_start(db: Database) -> None:
    """M4c.7z (ADR-095; §9.9, §9.11's ``worker-heartbeat`` > 3 min): the age is the seconds since the later of
    ``instance_state.worker_heartbeat`` and the api process's start, in the database's clock."""
    now = db_now(db)
    assert 100 <= _age(db, now - timedelta(seconds=100)) < 130  # no key: from the api's start
    _heartbeat(db, "10 minutes")
    assert 100 <= _age(db, now - timedelta(seconds=100)) < 130  # a key older than the start: from the start
    assert 600 <= _age(db, now - timedelta(hours=1)) < 630  # a key newer than the start: from the key
    _heartbeat(db, "5 seconds")
    assert 5 <= _age(db, now - timedelta(hours=1)) < 35


def test_a_scheduler_tick_does_not_refresh_the_worker_heartbeat(db: Database) -> None:
    """The crash loop of 2026-12-31: each new worker ticked the scheduler within seconds of its start and died on its
    first ops-check pass. The age no longer reads ``schedules``, so it keeps growing past 180 s."""
    owner(db, "INSERT INTO schedules (name, kind, every, next_run_at, last_run_at) VALUES "
              "('monitors_eval', 'monitors_eval', '1 minute', now(), now())")  # fmt: skip
    _heartbeat(db, "20 minutes")
    assert _age(db, db_now(db) - timedelta(hours=1)) >= 1200
