"""``python -m es.ops.triggers``: the trigger-values report of Part 11 §11.11.1 (REQ-E1-14; ADR-075 decision 6).

One line per row of §11.11.1's trigger table, in its order: the component, its current value (or ``no data``), and how
the trigger is wired, an ``ops.alert`` check id (A2 pages on it) or a policy, or ``report`` where only this report and
the named source carry it. GATE-G3's readout quotes the output (M4c.7); §11.11.3's first-month fold reads it again on
real traffic. It runs where ``es-admin`` runs, in the ``api`` container over the operator's SSH path
(``docker compose exec api python -m es.ops.triggers``), as ``es_api``, and writes nothing. The database rows are read
in one snapshot; the host's are the host half's last readings (``es_host.ops_check.READINGS``, mounted read-only).
Values only: no query text, URL or account id (I-1, I-9).
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from es.config.ops import load_ops
from es.config.secrets import SecretFiles, database_conninfo
from es.config.settings import Settings
from es.ops.ops_check import DECLINED_RATE, hot_set_bytes

__all__ = ["HOST_READINGS", "NO_DATA", "TriggerValue", "main", "render", "trigger_values"]

HOST_READINGS = Path("/run/es/ops/host.json")
NO_DATA = "no data"
GIB = 1 << 30

_DB = """
SELECT (SELECT coalesce(sum(document_count), 0) FROM outlet_window_stats),
       (SELECT count(*) FROM spend_budgets WHERE budget = 'llm_day' AND cap_micro_usd > 0
          AND committed_micro_usd >= cap_micro_usd
          AND period_start >= (date_trunc('month', now() AT TIME ZONE 'UTC'))::date),
       (SELECT percentile_cont(0.99) WITHIN GROUP (ORDER BY extract(epoch FROM settled_at - created_at))
          FROM spend_calls WHERE feature = 'ask' AND state = 'settled' AND created_at > now() - interval '30 days'),
       (SELECT count(*) FILTER (WHERE stop_reason = 'refusal')::float8 / nullif(count(*), 0) FROM spend_calls
          WHERE feature = 'ask' AND state = 'settled' AND created_at > now() - interval '7 days'),
       (SELECT seq FROM ingest_clock)
         - coalesce((SELECT (value #>> '{}')::bigint FROM instance_state WHERE key = 'monitor_eval_through'), 0)
"""


@dataclass(frozen=True)
class TriggerValue:
    component: str
    value: str  # the reading, or NO_DATA
    wired: str  # the ops.alert check ids or policy that carry it, or "report: <source>"


def _host(readings: dict[str, Any], key: str, fmt: str) -> str:
    value = readings.get(key)
    return fmt.format(value) if isinstance(value, int | float) and not isinstance(value, bool) else NO_DATA


def _fmt(value: object, fmt: str) -> str:
    return fmt.format(value) if isinstance(value, int | float) else NO_DATA


async def trigger_values(conn: Any, host: dict[str, Any]) -> list[TriggerValue]:
    """§11.11.1's rows over ``conn`` and the host half's readings."""
    hot = load_ops().hot_set
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        corpus, llm_days, ask_p99, declined, lag = await (await conn.execute(_DB)).fetchone()
        hot_bytes = await hot_set_bytes(conn, hot)
    egress = host.get("egress_month_bytes")
    return [
        TriggerValue("Dense leg", f"corpus {corpus} documents; VM p95 and rho: {NO_DATA}",
                     "report: Part 10 §10.13's benchmark (M4c.7)"),
        TriggerValue("Lexical leg", NO_DATA, "report: VM p95 and the BM25 gap, Part 10 §10.9 and §10.13 (M4c.7)"),
        TriggerValue("Rescoring", NO_DATA, "report: rho of Part 10 §10.13 (M4c.7)"),
        TriggerValue("Hot set", f"{hot_bytes} bytes ({hot_bytes / 1e9:.2f} GB)",
                     "hot-set-ticket (3.5 GB), hot-set (4.0 GB)"),
        TriggerValue("Disk", _host(host, "data_disk_used", "data disk {:.1%} used"), "data-disk (70%); A5 (85%)"),
        TriggerValue("CPU", _host(host, "cpu_load_15m", "15-minute load {:.1%} of the vCPUs"),
                     "A3 (90% for 30 min); report: sustained > 70%"),
        TriggerValue("Rerank money", NO_DATA,
                     "report: the api's ops.metrics lines, rerank_budget_refused_pages_total over "
                     "rerank_eligible_pages_total"),
        TriggerValue("LLM budget", f"llm_day exhausted on {llm_days} day(s) this month", "llm_day-exhausted; report"),
        TriggerValue("Ask latency", _fmt(ask_p99, "p99 {:.1f} s (Claude call, 30 days)"), "report"),
        TriggerValue("Declines",
                     _fmt(declined, "{:.2%} of Ask turns in 7 days") + f" (alert above {DECLINED_RATE:.1%})",
                     "model_declined"),
        TriggerValue("Monitors", f"evaluation lag {lag}", "monitors-lag; monitors_eval_window_slow"),
        TriggerValue("Floods", _host(host, "floods_30d", "{} flood episode(s) in 30 days"), "edge-flood; RB-3 notes"),
        TriggerValue("Egress", f"{egress / GIB:.2f} GiB this month" if isinstance(egress, int) else NO_DATA,
                     "egress-half (30 GiB), egress-shut (60 GiB); report: > 20 GiB"),
    ]  # fmt: skip


def render(rows: Sequence[TriggerValue]) -> str:
    width = max(len(r.component) for r in rows)
    return "\n".join(f"{r.component:<{width}}  {r.value}  [{r.wired}]" for r in rows) + "\n"


def _read_host(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text())
    except OSError, ValueError:
        return {}
    return found if isinstance(found, dict) else {}


async def _run(conninfo: str, host: dict[str, Any]) -> str:
    async with await psycopg.AsyncConnection.connect(conninfo, application_name="es-triggers") as conn:
        return render(await trigger_values(conn, host))


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - the operator's entry; tests call the above
    settings = Settings.from_env()
    conninfo = database_conninfo(settings, SecretFiles.from_settings(settings))
    sys.stdout.write(asyncio.run(_run(conninfo, _read_host(HOST_READINGS))))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
