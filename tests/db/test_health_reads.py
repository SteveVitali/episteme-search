"""``/healthz``'s one statement as ``es_api`` on a migrated database (Part 09 §9.9; REQ-D1-26; M4c.3a).

The unit tests (``tests/unit/test_healthz.py``) run the route on a fake pool; this runs the statement itself, so the
role's grants and the stored shapes (``serving_gate``'s object, ``ingested_through``'s JSON string) are the real ones.
"""

from __future__ import annotations

import asyncio
import json

from psycopg_pool import AsyncConnectionPool

from es.ops.health import HealthCheck, Reading
from tests.support.database import Database
from tests.support.shell import api_dsn, owner

RELEASE = "sha256:" + "b" * 64


def _read(db: Database) -> Reading:
    async def body() -> Reading:
        async with AsyncConnectionPool(api_dsn(db), min_size=1, open=False) as pool:
            check = HealthCheck(pool.connection, RELEASE)
            check.ready = True
            return await check.read()

    return asyncio.run(body())


def test_the_check_reads_the_gate_the_heartbeat_and_the_lag_as_es_api(db: Database) -> None:
    assert _read(db) == Reading("ok", None, None)  # the template's migrate opened the gate (§3.11.2 step 7; M4c.5b)
    owner(db, "DELETE FROM instance_state WHERE key = 'serving_gate'")  # as before the gate ever ran
    assert _read(db) == Reading("starting", None, None)  # nothing written yet: no gate, no schedule run, no ingest
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('serving_gate', %s)",
          [json.dumps({"state": "closed", "reason": "restored", "at": "2026-12-23T00:00:00Z"})])  # fmt: skip
    assert _read(db).state == "gate closed"
    owner(db, "UPDATE instance_state SET value = %s WHERE key = 'serving_gate'",
          [json.dumps({"state": "open", "reason": "", "at": "2026-12-23T00:00:00Z"})])  # fmt: skip
    owner(db, "INSERT INTO schedules (name, kind, every, next_run_at, last_run_at) VALUES "
              "('monitors_eval', 'monitors_eval', '1 minute', now(), now() - interval '90 seconds')")  # fmt: skip
    owner(db, "INSERT INTO instance_state (key, value) VALUES ('ingested_through', to_jsonb(now() - interval "
              "'1 hour')) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")  # fmt: skip
    reading = _read(db)
    assert reading.state == "ok"
    assert reading.worker_heartbeat_age_s is not None and 90 <= reading.worker_heartbeat_age_s < 120
    assert reading.ingest_lag_s is not None and 3600 <= reading.ingest_lag_s < 3630
