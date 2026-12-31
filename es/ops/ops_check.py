"""The worker half of the ops check (Part 09 §9.11 "The ops check"; Part 03 §3.8 "Resident loops"; REQ-D1-27,
REQ-C1-29, REQ-D2-08, REQ-C4-25, REQ-C6-32; ADR-075).

A resident loop of the worker (``Worker(ops_check=…)``), every 60 s, so a busy slot never delays it. Each row reads the
database (or the mounted control file, or ``config/ops.toml``) and returns its breaches; the loop logs each one as
``ALERT <check>: …``, which ``es.obs.ops_alert.AlertBridge`` turns into the ``ops.alert`` line, at most once an hour per
check. A row that raises is itself a breach (``ops-check-error``), and the other rows still run. Rows, in §9.11's
order (the host rows are ``es_host.ops_check``'s):

=========================  ============================================================================================
``hot-set``, ``-ticket``   ``pg_relation_size`` over the hot tier of ``config/ops.toml`` > 4.0 GB; > 3.5 GB (§10.2)
``ccnews_stalled``         6 h without a new CC-NEWS path (Part 04 §4.3; ``es.ingest.freshness``)
``safety-record-unsaved``  an ``ops_journal`` row committed without ``mirrored_at``: at once, or after 5 min for a
                           suspension's ``ban`` (Part 03 §3.11.1, Part 08 §8.12, Q-93; O2)
``<budget>-<pct>``         ``llm_month`` at 50, 80, 100%; ``voyage_month`` at 80, 100% (committed over cap; §6.13)
``gcp-budget``             the control file in force (§9.2); the row also applies the cut (``es.ops.budget_cut``)
``dmca-designation``       60 days or fewer to the designation's end; quiet with no date configured, which means no
                           designation is registered (Q-45, Q-112; REQ-B2-23)
``domain-registration``    < 14 days to the domain's end, or no date configured
other parts' alerts        their own ``ALERT`` lines reach the bridge where they happen; the rows below are the
                           conditions only a count over the database can see (§6.13, §7.8, §8.12, §3.8, §4.3)
=========================  ============================================================================================

``client-ip-lost`` is the api's own ``ALERT`` line (``es.shell.client_ip``): the worker never sees a request.

A pass that fails outside a row is ``ops-check-error`` too, and the worker's heartbeat for ``/healthz`` is written by
the passes themselves (``OpsCheck.run``; M4c.7z, ADR-095).
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg

from es.clock import SYSTEM_CLOCK, Clock
from es.config.ops import HotSet, OpsConfig, load_ops
from es.ingest import freshness
from es.obs.metrics import write_metrics_line
from es.ops.budget_cut import apply_cut
from es.ops.control_file import CONTROL_FILE, read_control
from es.ops.health import write_worker_heartbeat
from es.vendors.factory import CONFIGURATION_REFUSALS

__all__ = [
    "BUDGET_LINES", "DECLINED_RATE", "DMCA_LEAD", "DOMAIN_LEAD", "LEAK_REVOCATIONS_DAY", "MAX_TOKENS_RATE",
    "MONITOR_LAG_FOR", "SIGNUPS_HOUR", "Breach", "OpsCheck", "hot_set_bytes", "llm_metrics",
]  # fmt: skip

log = logging.getLogger("es.ops.check")

DMCA_LEAD = timedelta(days=60)  # §9.11
DOMAIN_LEAD = timedelta(days=14)
BUDGET_LINES = {"llm_month": (50, 80, 100), "voyage_month": (80, 100)}  # §9.11, §6.13
SIGNUPS_HOUR = 50  # §8.12 (assumed): more than 50 accounts in an hour
LEAK_REVOCATIONS_DAY = 5  # §8.12 (assumed): more than 5 in a day
MAX_TOKENS_RATE = 0.01  # §6.13: `max_tokens` stops above 1%, per route
DECLINED_RATE = 0.005  # §6.13: `model_declined` above 0.5% of Ask turns in a week
LLM_DAY_RUN = 3  # §6.13: `llm_day` exhausted three days running
MONITOR_LAG_FOR = timedelta(minutes=15)  # §7.8: the lag above zero for more than 15 min
METRICS_EVERY = timedelta(hours=1)


@dataclass(frozen=True)
class Breach:
    check: str
    detail: str = ""  # the text line's detail: ids and numbers only
    fields: dict[str, int | float] = field(default_factory=dict)  # the ops.alert line's numbers


type Row = Callable[[Any], Awaitable[list[Breach]]]


async def hot_set_bytes(conn: Any, hot: HotSet) -> int:
    """Part 10 §10.2's metric: ``pg_relation_size`` (main fork) of each hot table and every index of it, and of every
    index of ``indexes_of``. A relation the database lacks counts 0."""
    row = await (await conn.execute(_HOT_SET, [list(hot.tables), list(hot.tables) + list(hot.indexes_of)])).fetchone()
    return int(row[0])


_HOT_SET = """
SELECT coalesce((SELECT sum(pg_relation_size(c.oid)) FROM pg_class c
                  WHERE c.relkind IN ('r', 'p') AND c.relnamespace = 'public'::regnamespace AND c.relname = ANY(%s)), 0)
     + coalesce((SELECT sum(pg_relation_size(i.indexrelid)) FROM pg_index i JOIN pg_class t ON t.oid = i.indrelid
                  WHERE t.relnamespace = 'public'::regnamespace AND t.relname = ANY(%s)), 0)
"""
_UNMIRRORED = """
SELECT count(*) FILTER (WHERE op <> 'ban' OR at < now() - interval '5 minutes'), count(*)
FROM ops_journal WHERE mirrored_at IS NULL
"""
_BUDGETS = """
SELECT budget, committed_micro_usd, cap_micro_usd FROM spend_budgets
WHERE budget = ANY(%s) AND period_start = (date_trunc('month', now() AT TIME ZONE 'UTC'))::date
"""
_COUNTS = """
SELECT (SELECT count(*) FROM accounts WHERE created_at > now() - interval '1 hour'),
       (SELECT count(*) FROM api_keys WHERE revoked_reason LIKE 'leak\\_%%' AND revoked_at > now() - interval '1 day'),
       (SELECT count(*) FROM jobs WHERE state IN ('failed', 'dead') AND updated_at > now() - interval '1 hour'
          AND NOT (state = 'failed'
                   AND coalesce(substring(last_error FROM ':([A-Za-z0-9_.-]+)$'), '') = ANY(%(refusals)s))),
       (SELECT count(*) FROM spend_calls WHERE state = 'orphaned' AND settled_at > now() - interval '1 hour'),
       (SELECT value FROM instance_state WHERE key = 'llm_vendor_block')
"""
_STOPS = """
SELECT feature::text, count(*), count(*) FILTER (WHERE stop_reason = 'max_tokens'),
       count(*) FILTER (WHERE stop_reason = 'refusal')
FROM spend_calls WHERE provider = 'anthropic' AND state = 'settled' AND created_at > now() - interval '7 days'
GROUP BY feature
"""
_LLM_DAYS = """
SELECT count(*) FROM spend_budgets
WHERE budget = 'llm_day' AND cap_micro_usd > 0 AND committed_micro_usd >= cap_micro_usd
  AND period_start BETWEEN (now() AT TIME ZONE 'UTC')::date - %s AND (now() AT TIME ZONE 'UTC')::date - 1
"""
_MONITOR_LAG = """
SELECT (SELECT seq FROM ingest_clock),
       coalesce((SELECT (value #>> '{}')::bigint FROM instance_state WHERE key = 'monitor_eval_through'), 0)
"""


_LLM_METRICS = """
SELECT feature::text, count(*), coalesce(sum(settled_micro_usd), 0)::bigint, coalesce(sum(input_tokens), 0)::bigint,
       coalesce(sum(cache_read_tokens), 0)::bigint, coalesce(sum(cache_write_tokens), 0)::bigint,
       coalesce(sum(output_tokens), 0)::bigint, coalesce(sum(thinking_tokens), 0)::bigint,
       count(*) FILTER (WHERE stop_reason = 'max_tokens'), count(*) FILTER (WHERE stop_reason = 'refusal')
FROM spend_calls WHERE provider = 'anthropic' AND state = 'settled' AND created_at > now() - interval '7 days'
GROUP BY feature ORDER BY feature
"""
_SUMMARY_REQUESTS = """
SELECT count(*) FROM usage_events
WHERE endpoint_id = 5 AND status BETWEEN 200 AND 299 AND called_at > now() - interval '7 days'
"""
_LLM_STATE = """
SELECT (SELECT committed_micro_usd FROM spend_budgets WHERE budget = 'llm_month'
          AND period_start = (date_trunc('month', now() AT TIME ZONE 'UTC'))::date),
       (SELECT count(*) FROM spend_calls WHERE state = 'orphaned' AND created_at > now() - interval '7 days'),
       (SELECT count(*) FROM instance_state WHERE key = 'llm_vendor_block')
"""


async def llm_metrics(conn: Any) -> dict[str, Any]:
    """Part 06 §6.13's database metrics over 7 days, per route (``spend_calls.feature``): calls, cost, tokens (input,
    cache read, cache write, output, thinking), stop-reason counts and the prompt-cache hit rate; the summary-cache hit
    rate (EP-05's 2xx requests that made no call); ``llm_month`` committed, orphaned settlements, the vendor block. The
    in-process ones (first sentence, gate drops, URL strips, removed markers) are the api's ``ops.metrics`` counters.

    Every number is a plain ``int`` or ``float``: the line is ``json.dumps``'d, which refuses the driver's ``Decimal``
    (a ``sum`` over ``bigint`` is ``numeric``; the statement casts each sum back, and the values are converted here
    too, so no driver type reaches the line; ADR-095). ``None`` stays ``None``."""
    routes: dict[str, dict[str, int | float]] = {}
    for feature, *numbers in await (await conn.execute(_LLM_METRICS)).fetchall():
        calls, cost, inp, read, write, out, thinking, max_tokens, refused = (int(v) for v in numbers)
        prompt = inp + read + write
        routes[feature] = {
            "calls": calls, "cost_micro_usd": cost, "cost_per_call_micro_usd": round(cost / calls, 1),
            "input_tokens": inp, "cache_read_tokens": read, "cache_write_tokens": write, "output_tokens": out,
            "thinking_tokens": thinking, "max_tokens_stops": max_tokens, "refusal_stops": refused,
            "prompt_cache_hit_rate": round(read / prompt, 4) if prompt else 0.0,
        }  # fmt: skip
    (requests,) = await (await conn.execute(_SUMMARY_REQUESTS)).fetchone()
    requests = int(requests)
    summary_calls = int(routes.get("summary", {}).get("calls", 0))
    committed, orphaned, blocked = await (await conn.execute(_LLM_STATE)).fetchone()
    return {
        "routes": routes,
        "summary_cache_hit_rate": round(max(0, requests - summary_calls) / requests, 4) if requests else None,
        "llm_month_committed_micro_usd": None if committed is None else int(committed),
        "orphaned_7d": int(orphaned), "llm_vendor_block": bool(blocked),
    }  # fmt: skip


class OpsCheck:
    """The worker half. ``control`` is the mounted control file; ``config`` is read once, at construction."""

    def __init__(self, clock: Clock = SYSTEM_CLOCK, control: Path = CONTROL_FILE, config: OpsConfig | None = None):
        self._clock = clock
        self._control = control
        self.config = config or load_ops()
        self._metrics_at: datetime | None = None
        self._passes = 0  # completed passes of this process: the heartbeat is written from the second on
        self._seqs: deque[tuple[datetime, int]] = deque()  # (when, ingest_clock.seq) samples, for the monitor lag

    @property
    def rows(self) -> Sequence[Row]:
        return (
            self.hot_set, self.ccnews_stalled, self.safety_records, self.budgets, self.gcp_budget, self.renewals,
            self.counts, self.stop_rates, self.llm_day, self.monitor_lag,
        )  # fmt: skip

    async def run_once(self, conn: Any) -> list[Breach]:
        """Every row on ``conn`` (autocommit); each breach logged as its ``ALERT`` line. Returns the breaches."""
        found: list[Breach] = []
        for row in self.rows:
            try:
                found += await row(conn)
            except Exception as exc:
                found.append(Breach("ops-check-error", f"{row.__name__} {type(exc).__name__}"))
        for breach in found:
            log.error("ALERT %s: %s", breach.check, breach.detail, extra={"alert": breach.fields})
        return found

    async def run(self, pool: Any) -> None:
        """One pass on a pooled connection (the worker's ``_every`` loop calls it every 60 s); once an hour, also the
        worker's counters as an ``ops.metrics`` line (§9.11: a log line, never a billed series).

        The ops check only observes, so a failure inside a pass is never the worker's end (ADR-095, narrowing ADR-004
        decision 9 for this loop): one that is not a database error is ``ALERT ops-check-error: <stage> <class>``
        (``metrics`` for the line, ``pass`` for anything else) and the pass returns. A ``psycopg.Error`` from taking
        the connection, from the pass, or from the heartbeat write reaches ``_every``, which logs it, as before.

        Every completed pass after the process's first writes ``instance_state.worker_heartbeat`` (the database's
        ``now()``), which ``/healthz``'s ``worker_heartbeat_age_s`` reads: a worker that dies within a minute of each
        start never writes it, so the host's ``worker-heartbeat`` row sees a crash loop (§9.9, §9.11)."""
        async with pool.connection() as conn:  # the worker's pool is autocommit: each row reads its own snapshot
            try:
                await self._pass(conn)
            except psycopg.Error:
                raise
            except Exception as exc:
                log.error("ALERT ops-check-error: pass %s", type(exc).__name__)
            self._passes += 1
            if self._passes > 1:
                await write_worker_heartbeat(conn)

    async def _pass(self, conn: Any) -> None:
        await self.run_once(conn)
        now = self._clock.now()
        if self._metrics_at is None or now - self._metrics_at >= METRICS_EVERY:
            self._metrics_at = now  # set before the attempt: a failed line is retried the next hour, not every minute
            try:
                llm = await llm_metrics(conn)
            except Exception as exc:  # never the loop's end: the worker would stop with it
                log.error("ALERT ops-check-error: llm_metrics %s", type(exc).__name__)
                llm = None
            try:
                write_metrics_line("worker", extra={"llm": llm})
            except Exception as exc:
                log.error("ALERT ops-check-error: metrics %s", type(exc).__name__)

    async def hot_set(self, conn: Any) -> list[Breach]:
        hot = self.config.hot_set
        size = await hot_set_bytes(conn, hot)
        for check, bound in (("hot-set", hot.alert_bytes), ("hot-set-ticket", hot.ticket_bytes)):
            if size > bound:
                return [Breach(check, f"{size} bytes over {bound}", {"bytes": size, "threshold": bound})]
        return []

    async def ccnews_stalled(self, conn: Any) -> list[Breach]:
        stall = await freshness.read_stall(conn, self._clock)
        if not stall.stalled or stall.age is None:
            return []
        hours = round(stall.age.total_seconds() / 3600, 1)
        return [Breach(freshness.STALL_EVENT, f"no new CC-NEWS path for {hours} h", {"hours": hours})]

    async def safety_records(self, conn: Any) -> list[Breach]:
        due, waiting = await (await conn.execute(_UNMIRRORED)).fetchone()
        if not due:
            return []
        return [Breach("safety-record-unsaved", f"{due} record(s) not uploaded", {"due": due, "waiting": waiting})]

    async def budgets(self, conn: Any) -> list[Breach]:
        found: list[Breach] = []
        for budget, committed, cap in await (await conn.execute(_BUDGETS, [list(BUDGET_LINES)])).fetchall():
            if cap <= 0:
                continue
            crossed = [p for p in BUDGET_LINES[budget] if committed * 100 >= p * cap]
            if crossed:
                pct = round(100 * committed / cap, 1)
                found.append(Breach(f"{budget}-{crossed[-1]}", f"{pct}% committed", {"percent": pct}))
        return found

    async def gcp_budget(self, conn: Any) -> list[Breach]:
        reading = read_control(self._control)
        cut = await apply_cut(conn, reading, self._clock)  # changes nothing unless the file is in force
        if reading is None or not cut.applies:
            return []
        fields: dict[str, int | float] = {"ratio": reading.ratio}
        if cut.after is not None:
            fields["variable_month_cap_micro_usd"] = cut.after
        return [Breach("gcp-budget", f"ratio {reading.ratio:.4f} for {reading.month}", fields)]

    async def renewals(self, conn: Any) -> list[Breach]:
        today = self._clock.now().date()
        found: list[Breach] = []
        for check, end, lead, on_the_day, unset_alerts in (
            # REQ-B2-23's "60 days before the three-year expiry": the 60th day before alerts (ADR-080 decision 8). No
            # date means no designation is registered (Q-112, ADR-090): nothing to renew, so the row is quiet.
            ("dmca-designation", self.config.dmca_expires, DMCA_LEAD, True, False),
            ("domain-registration", self.config.domain_expires, DOMAIN_LEAD, False, True),  # §9.11: < 14 days
        ):
            if end is None:
                if unset_alerts:
                    found.append(Breach(check, "no date in config/ops.toml"))
            elif (end - today) < lead or (on_the_day and end - today == lead):
                found.append(Breach(check, f"{(end - today).days} days left", {"days_left": (end - today).days}))
        return found

    async def counts(self, conn: Any) -> list[Breach]:
        # A failed job refused a client disabled by configuration is not a failure to alert on (ADR-087); the job's
        # own state stays failed (Part 03 §3.8), and dead jobs and every other failed job count.
        params = {"refusals": sorted(CONFIGURATION_REFUSALS)}
        signups, leaks, failed_jobs, orphaned, block = await (await conn.execute(_COUNTS, params)).fetchone()
        found: list[Breach] = []
        if signups > SIGNUPS_HOUR:
            found.append(Breach("signups-hour", f"{signups} accounts in an hour", {"count": signups}))
        if leaks > LEAK_REVOCATIONS_DAY:
            found.append(Breach("leak-revocations", f"{leaks} leak revocations in a day", {"count": leaks}))
        if failed_jobs:
            found.append(
                Breach("jobs-failed", f"{failed_jobs} job(s) failed or dead in an hour", {"count": failed_jobs})
            )
        if orphaned:
            found.append(Breach("llm-orphaned", f"{orphaned} orphaned settlement(s) in an hour", {"count": orphaned}))
        if block is not None:
            found.append(Breach("llm-vendor-block", "the vendor block is set"))
        return found

    async def stop_rates(self, conn: Any) -> list[Breach]:
        found: list[Breach] = []
        for route, calls, max_tokens, declined in await (await conn.execute(_STOPS)).fetchall():
            if max_tokens > MAX_TOKENS_RATE * calls:
                rate = round(max_tokens / calls, 4)
                found.append(Breach(f"max_tokens-{route}", f"rate {rate} over 7 days", {"rate": rate, "calls": calls}))
            if route == "ask" and declined > DECLINED_RATE * calls:
                rate = round(declined / calls, 4)
                found.append(Breach("model_declined", f"rate {rate} over 7 days", {"rate": rate, "calls": calls}))
        return found

    async def llm_day(self, conn: Any) -> list[Breach]:
        (days,) = await (await conn.execute(_LLM_DAYS, [LLM_DAY_RUN])).fetchone()
        if days < LLM_DAY_RUN:
            return []
        return [Breach("llm_day-exhausted", f"llm_day exhausted {LLM_DAY_RUN} days running", {"days": days})]

    async def monitor_lag(self, conn: Any) -> list[Breach]:
        """§7.8: the lag stays above zero for more than 15 min, i.e. the sweep has not reached the clock value that was
        current more than 15 min ago (a sample a minute cannot see the lag touch zero between samples)."""
        seq, through = (int(v) for v in await (await conn.execute(_MONITOR_LAG)).fetchone())
        now = self._clock.now()
        self._seqs.append((now, seq))
        past: tuple[datetime, int] | None = None
        while self._seqs and now - self._seqs[0][0] > MONITOR_LAG_FOR:
            past = self._seqs.popleft()
        if past is None:
            return []
        self._seqs.appendleft(past)  # the newest sample older than the window stays the reference
        if through >= past[1]:
            return []
        return [Breach("monitors-lag", f"lag {seq - through} for over 15 min", {"lag": seq - through})]
