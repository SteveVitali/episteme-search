# M4c.7z: the worker survives its metrics line, and a crash loop is seen

Implements `docs/tickets/74_M4c.7z__the-worker-survives-its-metrics-line.md`, a run-time insert after M4c.7 and before
M4c.7a. Spec: Part 09 §9.9 "`/healthz`" and §9.11 "The ops check", unchanged. Decision record: ADR-095, which narrows
ADR-004 decision 9 for the ops-check loop and replaces ADR-074 decision 6's heartbeat source (ADR-074 gains a `Superseded by ADR-095 (2026-12-31) in part` line).

Base: `main`. PR #91 was merged as dadfe20. The branch also carries the chain tip's docs-only commits after that
merge: the M4c.7a block, the M4c.7z insert and the gate answers.

- **Requirement ids:** none owned. Cited: REQ-D1-26, REQ-D1-27, REQ-C1-29.
- **DEFERRALS:** opened D-M4c.7z-1 (V): the production deploy of this fix, its checks (a) to (f), and the pre-state
  reads, including whether A2 notified. Owner: the orchestrator, on the operator's recorded yes (GATE DECISIONS
  2026-12-31T21:37:02Z). Trigger: this PR merged to `main` with green checks. Closed none.
- **Production:** none in this PR. No deploy, no RB-10, no restart, no read or write on es-vm. `es-worker-1` keeps
  crash-looping until D-M4c.7z-1's deploy.
- **Landing:** the operator lands this PR by hand. The merge tool leaves the newest chain PR alone, and M4c.7a waits on
  this fix.

## Summary

Since 2026-12-31T04:33:21Z, production's worker has died on the first ops-check pass after every start, about once a
minute (OPEN FINDINGS 2026-12-31T20:20:09Z).
- **The cause.** `sum(settled_micro_usd)` is a sum over `bigint`, so Postgres returns `numeric` and psycopg a
  `Decimal`. `llm_metrics` put it in the hourly `ops.metrics` line, and `json.dumps` refused it.
- **Why it ended the worker.** The write sat outside the pass's guard. `Worker._every` catches only database errors, so
  the loop died, and ADR-004 decision 9 ended the process.
- **Why it started then.** M4c.7's benchmark Asks were the first settled `ask` rows in the 7-day window.

Nothing named the fault. `/healthz`'s worker heartbeat was `now() − max(schedules.last_run_at)`, and each new worker
ticked the scheduler before it died.

This PR:
1. **Plain numbers.** `_LLM_METRICS` casts every `sum` to `bigint`, and `llm_metrics` returns `int`, `float` or
   `None` for every number. The other producers of the worker's alert fields were read, and none can carry a
   `Decimal` (run ledger, "Producer read").
2. **The pass survives.** In `OpsCheck.run`, a failure that is not a `psycopg.Error` is logged as
   `ALERT ops-check-error: metrics|pass <class>`, and the pass returns. A database error still reaches `_every`. The
   other resident loops keep ADR-004 decision 9.
3. **A crash loop is seen.**
   - Every completed ops-check pass after a process's first writes `instance_state.worker_heartbeat`, in the
     database's clock. There is no migration.
   - `/healthz`'s `worker_heartbeat_age_s` is now the seconds since the later of that key and the api process's start.
     `schedules` is no longer read.
   - A worker that dies within a minute of each start never writes the key, so its age passes 180 s and the existing
     host row `worker-heartbeat` fires.
   - The api's start keeps a stale key from paging after the stack starts together (a deploy, a reboot, a restore).
4. **Records.**
   - ADR-095 holds the reading of why nothing named the fault, from the code, and the limit of the new signal.
   - The run ledger holds the recovery read from the code: the first `ccnews_list` that succeeds re-lists December's
     files, if it runs before 2027-02-01.
   - D-M4c.7z-1 is opened (see DEFERRALS above).

## What changed

- `es/ops/ops_check.py`: the casts, `llm_metrics`' conversion, the guarded pass (`run` and `_pass`), and the pass
  counter and the heartbeat call.
- `es/ops/health.py`:
  - `WORKER_HEARTBEAT_KEY` and `write_worker_heartbeat`, kept beside the one reader;
  - `HealthCheck(…, started, clock)`;
  - `_READ`'s `greatest(key, started)`.
- Tests:
  - `tests/db/test_ops_check.py`: plain numbers through `json.loads`, and the heartbeat from the second pass;
  - `tests/unit/test_ops_check_pass.py` (new): the pass guard through `Worker._every`, and database errors;
  - `tests/db/test_health_reads.py`: the key cases, with the schedules case replaced;
  - `tests/unit/test_healthz.py`: the fake connection takes the parameters.
- Records: ADR-095, the in-part supersession line on ADR-074, the ADR index, the D-M4c.7z-1 row, and `docs/build/runs/M4c.7z.md`.

No file under `ops/vm/`, none of the host-carried modules (`es/obs/ops_alert.py`, `es/clock.py`,
`es/ops/control_file.py`), and no migration: `host_files` stays `match` for the deploy.

## Design decisions

- **The writer lives in `es.ops.health`, not `ops_check.py`.** `tests/db/test_vendor_block_lifecycle.py`'s
  single-writer check works file by file, and `ops_check.py` reads `llm_vendor_block`. The key's reader and writer
  are now in one module.
- **The bound is the api's start, not the worker's.** A crash-looping worker restarts every minute, so the worker's
  own start would keep the age young.
- **Only the ops-check loop absorbs failures.** The reaper, the scheduler and the mirror do the worker's work, and a
  restart is the right answer when they break.

## Verification

All local runs used the pinned test database and Python 3.14.10.
- **Base failures.** On the base, the new metrics test reproduces the production `TypeError`
  (`cost_micro_usd` / `ask` / `routes` / `llm`). The pass-guard tests and the heartbeat tests fail on the base too.
- **Mutation.** Removing the `psycopg.Error` re-raise fails the new database-error test.
- **Affected suites.** 20 files, 420 passed.
- **Full `make pytest`.** It hit connection timeouts at host load 23 (no server restart). The 40 files involved
  re-ran green with `-n 2`, 661 of 661. One local-only failure read the gitignored `scratch/` notes. The serial
  poller leg passed 22 of 22.
- **The other targets.** `make contract`: 455 passed, shapes ok. `make canary`: 18 passed. `make lint`: clean.
- **Not run locally:** `eval-replay`. CI runs it, and no write path, ingest or search changed.

## Acceptance criteria → evidence

| AC | layer | status | evidence |
|---|---|---|---|
| DB test: plain numbers; fails on the base with `TypeError` | fixture-verified | met | run ledger E1, E2 |
| Unit: a raising metrics writer ends no pass or loop; a database error propagates | fixture-verified | met | E3, E4 |
| Heartbeat DB tests (no key; first/second pass; scheduler tick; older key; schedules case replaced) | fixture-verified | met | E5 |
| Run ledger: producer read, supervision, 4a, recovery | engineered | met | `docs/build/runs/M4c.7z.md` |
| D-M4c.7z-1 opened; ADR-095; ADR-074 note | engineered | met | DEFERRALS, last row; `docs/adr/` |
| No `ops/vm/` or host-carried module in the diff | engineered | met | E6 |
| Universal phase-gate AC | engineered | met | E7 to E9; the size deviation is recorded in the run ledger |

Production's reading is D-M4c.7z-1's, live-executed when it closes.

**Deviation:** the diff is 400 changed lines against a budget of ≤ 300, excluding records. Product code is 114 of
those lines, and the overrun is all tests (run ledger, Gap table).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
