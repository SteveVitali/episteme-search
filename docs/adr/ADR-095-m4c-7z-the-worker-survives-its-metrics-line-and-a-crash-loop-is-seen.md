# ADR-095: M4c.7z: the worker survives its metrics line, and a crash loop is seen

- **Status:** Accepted
- **Date:** 2026-12-31
- **Ticket:** M4c.7z
- **Requirement ids:** none owned; cited: REQ-D1-26, REQ-D1-27, REQ-C1-29
- **Spec:** Part 09 §9.9 "`/healthz`", §9.11 "The ops check"; Part 03 §3.2 "Restarts", §3.8 "Resident loops",
  "Schedules"

## Context

From 2026-12-31T04:33:21Z, `es-worker-1` in production died on the first ops-check pass after every start (OPEN
FINDINGS 2026-12-31T20:20:09Z). `_LLM_METRICS` summed `spend_calls.settled_micro_usd`, a `bigint`. Postgres returns
`numeric` for that sum, and psycopg returns a `Decimal`. `llm_metrics` put it in `routes.<route>.cost_micro_usd`, and
`json.dumps` in `es.obs.metrics.metrics_line` refused it. `OpsCheck.run` wrote the line outside the `try` that guarded
`llm_metrics`. The `TypeError` went through `Worker._every`, which catches only `psycopg.Error`, so the `ops-check` loop
died. ADR-004 decision 9 then ends the process, and Compose restarts it. The first settled `ask` rows were M4c.7's
benchmark Asks (03:33Z to 04:32Z). `tests/db/test_llm_metrics.py` read the value through `llm_metrics` and compared it
with `>`. A `Decimal` compares like an `int`, so no test saw it.

Nothing named the fault for about 16 h. The reading below is from the code. What A2 did with the lines is D-M4c.7z-1's
read, not this record's.
- **The heartbeat could not fire.** `/healthz`'s `worker_heartbeat_age_s` was `now() − max(schedules.last_run_at)`
  (ADR-074 decision 6). The scheduler ticks within seconds of a start, and `monitors_eval` and `spend_sweep` fire every
  minute. So each new worker refreshed the age before it died, and the host's `worker-heartbeat` (> 180 s) stayed
  quiet.
- **Other alerts had lines to match.** `run_once` runs before the metrics line, so each new worker logged its breaches
  before it died. `AlertBridge`'s throttle lives in the process, so each restart wrote a fresh `ops.alert` line per
  breach. `jobs-failed` counts jobs `failed` or `dead` updated in the last hour (`_COUNTS`), and jobs were reaped
  dead all through the loop. From about 09:20Z, 6 h after the 03:20Z listing (`freshness.STALL_AFTER`),
  `ccnews_stalled` breached on every pass too. Either those lines reached A2 and its notifications went unread, or
  they did not reach A2.
- **Side finding, not fixed here.** A crash loop multiplies `ops.alert` lines, about one per check per restart.

## Decision

1. **Plain numbers.** `_LLM_METRICS` casts every `sum` to `bigint`. `llm_metrics` applies `int()` to every count and
   sum, and returns `int` or `float` for every number. `None` stays `None` (`llm_month_committed_micro_usd` with no
   budget row for the month; `summary_cache_hit_rate` with no request). The other producers of the worker's alert
   fields were read and carry no `Decimal` (run ledger, "Producer read"). `AlertBridge` drops a field that is not
   `int`, `float` or `bool` (`es/obs/ops_alert.py:115`), so a `Decimal` there would be lost silently, not fatal. That
   code is unchanged: the host carries the module.
2. **The pass survives.** In `OpsCheck.run`, an exception from a pass that is not a `psycopg.Error` is logged as
   `ALERT ops-check-error: <stage> <class>`, and the pass returns. The stage is `metrics` (a new guard around
   `write_metrics_line`) or `pass` (anything else after the connection is taken). The line names the class, never the
   message (I-1). The existing `try` around `llm_metrics` is unchanged: on any error it still writes the line with
   `llm: null`. `_metrics_at` is set before the attempt, so a failed line is retried the next hour, not every minute.
   A `psycopg.Error` from `pool.connection()`, from the pass, or from the heartbeat write still reaches `_every`,
   which logs it as before.
   **This narrows ADR-004 decision 9 for this one loop.** The reaper, the scheduler, the mirror, the listen and claim
   loops and the deliveries runner keep the rule: a non-database exception ends the process, and Compose's
   `restart: unless-stopped` (§3.2) starts a new one. Those loops do the worker's work, so a worker without one of
   them is worse than a restart. The ops check only observes, and §9.11 already makes a failing row a breach
   (`ops-check-error`). This extends that rule to the whole pass. No spec text changes.
3. **The heartbeat's new source.** Every completed `OpsCheck.run` pass after the process's first writes
   `instance_state.worker_heartbeat` (`to_jsonb(now())`, the database's clock; `es.ops.health.write_worker_heartbeat`).
   A pass that logged `ops-check-error` still writes it, since the worker is alive and its alert names what failed.
   §3.2 lists no closed set of `instance_state` keys, and `ccnews_last_new_path_at` is the precedent. No migration
   (I-7), so a rollback stays clean. The writer lives in `es.ops.health`, beside its one reader. Two reasons: the key
   has one module, and `ops_check.py` reads `llm_vendor_block`, whose single-writer test works file by file.
4. **`/healthz` reads it, bounded by the api's start.** `worker_heartbeat_age_s` is now the seconds since the later
   of that key and the api process's own start. With no key, it counts from the api's start. The start is
   `HealthCheck.started`, the clock's reading when the check is built (`production_app`, at process start). It is
   passed to the one statement as a parameter, and the age is computed in the database's clock as before.
   `schedules.last_run_at` is no longer read. §9.9 names the field and §9.11 alerts on it above 3 min; neither says
   what refreshes it.
   - **Why the api's start.** The stack stops and starts together for a deploy, an RB-10, the Sunday reboot, a VM
     start after a budget stop (RB-7), a restore, or `systemctl restart es-stack`. Each time, the api's start gives
     the new worker 180 s to reach its second pass. A stale key left by a long stop, or by a rollback and a later
     roll-forward, does not page.
   - **A crash loop is seen.** A worker-only crash loop leaves the api's start old. A worker whose processes each die
     within their first minute (this fault, and most start-up faults) never writes the key. Its age passes 180 s,
     and the existing host row fires. Nothing else changes: no host file, no new check id, no §9.11 row, no change to
     A2.
   - **A normal deploy.** The computed worst case is about 70 s, under 180: the api's start, then the worker's second
     pass about 60 s later. D-M4c.7z-1 records the largest age it reads in production.

## Consequences

- A worker whose `ops.metrics` line cannot be written logs `ops-check-error: metrics <class>` once an hour and keeps
  running. Ingest, the scheduler and the claims are not stopped by an observer's bug.
- **The limit.** Two kinds of crash loop are not seen. One is a loop whose processes each live longer than one pass:
  the second pass writes the key before the process dies. The other is a loop that starts within 3 min of the api's
  start and ends then. The api runs two uvicorn workers, and each takes its own start. So when uvicorn restarts one of
  them, that process's answers count from its new start, and they can hide a worker crash loop for up to 180 s.
  The `worker-restarts` host row (the ticket's Notes, drafted for the operator) would see all of these. It is a §9.11
  amendment and a ticket of its own.
- `worker_heartbeat_age_s` is no longer `null` once the api reads the database: with no key it counts from the api's
  start. The host check's `age is None` branch now fires only on a body without the field.
- The pass-level `ops-check-error` lines (`metrics`, `pass`) share `AlertBridge`'s hourly throttle key with the rows'
  own `ops-check-error`. In an hour with both, the `ops.alert` line names whichever came first, and the text `ALERT`
  lines in the journal still carry each one. The module is host-carried, so it is unchanged here.
- The api's start comes from its own clock, and the age is computed in the database's. `db` and `api` share the VM's
  kernel clock, so the skew is negligible.
- A second worker process during a deploy overlap writes the same key, and the later write wins. That is harmless:
  either process being alive is what the field reports.
- The production crash loop ends only with a deploy of this change. That deploy is D-M4c.7z-1, on the operator's
  recorded yes (GATE DECISIONS 2026-12-31T21:37:02Z). The rollback target, 59d4adc, holds the same fault.

## Alternatives considered

- **A `default=` hook on `json.dumps` in `metrics_line`.** Refused. It would hide a wrong type at the one place every
  process writes through, and the bug is the producer's. The pass guard already keeps the worker alive if a new
  producer gets it wrong.
- **Catching every exception in `_every`.** Refused. The reaper, the scheduler and the mirror do the worker's work,
  and ADR-004 decision 9's restart is the right answer when they break.
- **The heartbeat from the scheduler's tick, or from the first ops-check pass.** Refused: both happen before a
  start-up fault kills the process, which is how this fault hid.
- **The worker's own start time as the bound.** Refused: a crash-looping worker restarts every minute, so its start
  would keep the age young.
- **A `worker-restarts` host row now.** Deferred to the operator (the ticket's Notes). It changes host files (RB-10
  step 2), needs the host check's access to Docker re-confirmed, and needs a §9.11 amendment. This fix does not wait
  for it.

## Revisit trigger

Reopen if any of these happens:
- a crash loop of the kind the limit names happens, or the operator takes up the `worker-restarts` row (Q-116);
- D-M4c.7z-1 or a later deploy reads `worker_heartbeat_age_s` above 120 s in the first 10 minutes after a deploy;
- the ops check gains work that changes state beyond its budget cut, which would make a swallowed failure costly;
- §9.9 or §9.11 is amended to say what refreshes the worker heartbeat.
