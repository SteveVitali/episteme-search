"""The monitor metrics of spec Part 07 §7.8 (REQ-C5-17; ADR-062).

Counters live in the process registry (``es.obs.metrics``), integers only, under fixed names: nothing here can carry
``q``, a URL or an account id (I-9). Durations are kept as sums in milliseconds with a count beside them, so a scrape
gives the mean, plus a count of windows over §7.8's 30 s alert line.

- evaluation lag: the gauges ``monitor_eval_lag_seq`` (``ingest_clock.seq - monitor_eval_through``) and
  ``monitor_eval_age_s`` (the age of ``monitor_eval_at``);
- sweep and window duration: ``monitor_sweeps_total`` and ``monitor_sweep_ms_total``; ``monitor_windows_total``,
  ``monitor_window_ms_total`` and ``monitor_windows_over_30s_total``;
- pairs checked, matches, matches dropped: ``monitor_pairs_checked_total``, ``monitor_matches_total``,
  ``monitor_matches_dropped_total``;
- deliveries by outcome: ``monitor_deliveries_<outcome>_total`` (``DELIVERY_OUTCOMES``), which M4a.4 adds to through
  ``delivery_outcome``;
- suspended monitors: the gauges ``monitor_suspended_<status_reason>``.

The gauges are read from the database when asked (``gauges``), not stored: lag and suspension are states, not counts.
"""

from __future__ import annotations

from typing import Any, Final

import psycopg

from es.obs.metrics import METRICS, MetricsRegistry

__all__ = [
    "DELIVERY_OUTCOMES",
    "SUSPENDED_REASONS",
    "WINDOW_ALERT_MS",
    "delivery_outcome",
    "gauges",
    "record_conflict",
    "record_sweep",
    "record_window",
    "report",
]

WINDOW_ALERT_MS: Final = 30_000  # §7.8: an alert when a window takes more than 30 s
SUSPENDED_REASONS = ("webhook_failing", "secret_reset_required", "account_suspended")
# §7.8 "deliveries by outcome": succeeded, a failed attempt by §7.5's code, dropped, cancelled. An http_<status> other
# than 410 is counted by its class, so a series name never carries a value the receiver chose.
_FAILED = ("timeout", "connect", "tls", "redirect", "ssrf_refused", "http_410", "http_4xx", "http_5xx", "http_other")
DELIVERY_OUTCOMES = ("succeeded", *(f"failed_{c}" for c in _FAILED), "dropped", "cancelled")

_COUNTERS = {
    "monitor_sweeps_total": "monitors_eval runs that caught up (Part 07 §7.8)",
    "monitor_sweep_ms_total": "milliseconds spent in monitors_eval runs (Part 07 §7.8)",
    "monitor_windows_total": "sweep windows committed (Part 07 §7.2)",
    "monitor_window_ms_total": "milliseconds spent in committed sweep windows (Part 07 §7.8)",
    "monitor_windows_over_30s_total": "sweep windows that took more than 30 s (Part 07 §7.8 alert)",
    "monitor_window_conflicts_total": "sweep windows rolled back on 40001 or 23503 and retried (Part 07 §7.2)",
    "monitor_pairs_checked_total": "new documents crossed with evaluated monitors (Part 07 §7.8)",
    "monitor_matches_total": "matches stored by the sweep (Part 07 §7.8)",
    "monitor_matches_dropped_total": "matches dropped at the daily cap (Part 07 §7.3)",
}
for _name, _help in _COUNTERS.items():
    METRICS.declare(_name, _help)
for _outcome in DELIVERY_OUTCOMES:
    METRICS.declare(f"monitor_deliveries_{_outcome}_total", "webhook deliveries by outcome (Part 07 §7.8)")


def record_window(*, ms: int, pairs: int, matches: int, dropped: int, registry: MetricsRegistry = METRICS) -> None:
    registry.add_all({
        "monitor_windows_total": 1, "monitor_window_ms_total": ms, "monitor_pairs_checked_total": pairs,
        "monitor_matches_total": matches, "monitor_matches_dropped_total": dropped,
        "monitor_windows_over_30s_total": int(ms > WINDOW_ALERT_MS),
    })  # fmt: skip


def record_conflict(registry: MetricsRegistry = METRICS) -> None:
    registry.add("monitor_window_conflicts_total")


def record_sweep(*, ms: int, registry: MetricsRegistry = METRICS) -> None:
    registry.add_all({"monitor_sweeps_total": 1, "monitor_sweep_ms_total": ms})


def delivery_outcome(outcome: str, registry: MetricsRegistry = METRICS) -> None:
    """Count one delivery outcome: ``succeeded``, ``dropped``, ``cancelled`` or a failed attempt's §7.5 code."""
    if outcome in ("succeeded", "dropped", "cancelled"):
        name = outcome
    elif outcome.startswith("http_") and outcome != "http_410":
        status = outcome.removeprefix("http_")
        name = f"failed_http_{status[0]}xx" if status[:1] in ("4", "5") and status.isdigit() else "failed_http_other"
    else:
        name = f"failed_{outcome}" if outcome in _FAILED else "failed_http_other"
    registry.add(f"monitor_deliveries_{name}_total")


_GAUGES = """
SELECT (SELECT seq FROM ingest_clock)
         - (SELECT (value #>> '{}')::bigint FROM instance_state WHERE key = 'monitor_eval_through'),
       extract(epoch FROM now() - (SELECT (value #>> '{}')::timestamptz FROM instance_state
                                    WHERE key = 'monitor_eval_at'))::bigint,
       (SELECT coalesce(jsonb_object_agg(r, n), '{}') FROM (
          SELECT status_reason AS r, count(*) AS n FROM monitors WHERE status = 'suspended' GROUP BY 1) s)
"""


async def gauges(conn: psycopg.AsyncConnection[Any]) -> dict[str, int]:
    """The states of §7.8, read now: the lag in clock values, the age of ``monitor_eval_at`` in seconds (-1 before
    the first sweep), and the suspended monitors by ``status_reason``."""
    row = await (await conn.execute(_GAUGES)).fetchone()
    lag, age, suspended = row if row is not None else (0, None, {})
    out = {"monitor_eval_lag_seq": int(lag or 0), "monitor_eval_age_s": -1 if age is None else int(age)}
    out |= {f"monitor_suspended_{r}": int(suspended.get(r, 0)) for r in SUSPENDED_REASONS}
    return out


async def report(conn: psycopg.AsyncConnection[Any], registry: MetricsRegistry = METRICS) -> dict[str, int]:
    """Every §7.8 series: the monitor counters and the gauges."""
    counters = {k: v for k, v in registry.snapshot().items() if k.startswith("monitor_")}
    return counters | await gauges(conn)
