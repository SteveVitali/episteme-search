"""The monitor metrics of spec Part 07 §7.8 under a soak (M4a.2 AC7; REQ-C5-17; I-9).

Rounds of ingest and sweep over 60 monitors, one broad enough to reach a lowered daily cap and some suspended, report
every §7.8 series: evaluation lag and the age of ``monitor_eval_at``, sweep and window durations, pairs checked,
matches and drops, deliveries by outcome (the series M4a.4 adds to) and suspended monitors by reason. The counters
agree with the rows the sweep wrote, and no series name or value carries ``q``, a URL or an account id. "The alert
policy of Part 09 §9.11 names them" closes at M4c.3b (§11.1).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from es.ingest.embed import seed_space_sync
from es.monitors import metrics
from es.obs.metrics import METRICS
from tests.db.jobs import connect
from tests.support.database import Database
from tests.support.monitors import FIXTURE_HOOK
from tests.support.pipeline import run
from tests.support.search import scalar
from tests.support.shell import db_now, make_keys, quotas_with
from tests.support.sweep import Doc, plant_monitor, publish_now, source, sweep

QUERY = "quayside0canary"  # a monitor's q, which no series may carry
ROUNDS, PER_ROUND, MONITORS = 6, 25, 60


def _report(db: Database) -> dict[str, int]:
    async def body() -> dict[str, int]:
        async with await connect(db.dsn) as conn:
            return await metrics.report(conn)

    return run(body())  # type: ignore[no-any-return]


def test_a_soak_reports_every_section_7_8_metric(
    db: Database, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="es.monitors")
    quotas = quotas_with(tmp_path, monitor_matches_daily=40)
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        seed_space_sync(conn)
        account = make_keys(db, 8101)[0]
        broad = plant_monitor(conn, account, f"harbor or {QUERY}", retrieval="lexical")
        for i in range(MONITORS - 1):
            plant_monitor(conn, account, f"harbor {i}", retrieval="lexical")
        for reason in ("webhook_failing", "secret_reset_required", "secret_reset_required"):
            plant_monitor(conn, account, "harbor", status="suspended", status_reason=reason)
        evaluated = MONITORS + 1  # webhook_failing is evaluated
        before, now = METRICS.snapshot(), db_now(db)
        sweep(db, quotas)
        for r in range(ROUNDS):
            publish_now(conn, source(conn), [Doc(f"Harbor {r} {i}", now - timedelta(hours=1), "A synthetic note.")
                                             for i in range(PER_ROUND)])  # fmt: skip
            lagging = _report(db)
            assert lagging["monitor_eval_lag_seq"] == PER_ROUND  # ingested, not yet evaluated
            sweep(db, quotas)
        for outcome in ("succeeded", "timeout", "http_503", "dropped", "cancelled"):  # M4a.4's calls, defined here
            metrics.delivery_outcome(outcome)
        stored = scalar(conn, "SELECT count(*) FROM monitor_matches")
        dropped = scalar(conn, "SELECT sum(day_matches_dropped) FROM monitors")
        broad_dropped = scalar(conn, "SELECT day_matches_dropped FROM monitors WHERE monitor_id = %s", [broad])
    report = _report(db)
    delta = {k: report[k] - before.get(k, 0) for k in report if k in before}
    total = ROUNDS * PER_ROUND

    assert report["monitor_eval_lag_seq"] == 0 and 0 <= report["monitor_eval_age_s"] < 60
    assert delta["monitor_sweeps_total"] == ROUNDS + 1 and delta["monitor_sweep_ms_total"] >= 0
    assert delta["monitor_windows_total"] >= ROUNDS + 1 and delta["monitor_window_ms_total"] >= 0
    assert delta["monitor_windows_over_30s_total"] == 0
    assert delta["monitor_pairs_checked_total"] == total * evaluated
    assert delta["monitor_matches_total"] == stored and broad_dropped == total - 40 > 0
    assert delta["monitor_matches_dropped_total"] == dropped
    for outcome in metrics.DELIVERY_OUTCOMES:
        assert f"monitor_deliveries_{outcome}_total" in report
    assert delta["monitor_deliveries_failed_http_5xx_total"] == 1 and delta["monitor_deliveries_succeeded_total"] == 1
    assert {k: report[k] for k in report if k.startswith("monitor_suspended_")} == {
        "monitor_suspended_webhook_failing": 1, "monitor_suspended_secret_reset_required": 2,
        "monitor_suspended_account_suspended": 0,
    }  # fmt: skip
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("monitors_eval done:")]
    assert len(lines) == ROUNDS + 1  # §9.11: one log line a sweep
    assert sum(int(line.split("matches=")[1].split()[0]) for line in lines) == stored
    exposed = repr(report) + METRICS.render() + " ".join(lines)
    for word in (QUERY, "harbor", FIXTURE_HOOK, "https://", str(account), account.hex):
        assert word not in exposed, word


def test_gauges_before_the_first_sweep(db: Database) -> None:
    with psycopg.connect(db.dsn, autocommit=True) as conn:
        conn.execute("UPDATE ingest_clock SET seq = seq + 7")
    gauges: dict[str, Any] = _report(db)
    assert gauges["monitor_eval_lag_seq"] == 7 and gauges["monitor_eval_age_s"] == -1
