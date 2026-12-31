# Run ledger — M4c.7z (the worker survives its metrics line, and a crash loop is seen)

- **Spec:** `docs/tickets/74_M4c.7z__the-worker-survives-its-metrics-line.md` (Part 09 §9.9 "/healthz", §9.11 "The
  ops check"; Part 03 §3.2 "Restarts", §3.8 "Resident loops", "Schedules"; ADR-004 decision 9, ADR-074 decision 6,
  ADR-075)
- **Base:** chain tip `build/m4c.7-launch-readiness-run` @ eba3cbc (PR #91 merged to `main` as dadfe20; the chain tip
  carries docs-only commits after the merge)
- **Branch:** `build/m4c.7z-the-worker-survives-its-metrics-line`, created 2026-12-31T21:40:32Z
- **Config:** implement-spec full, `autonomous=true`; no production mutation in this run (the contract's header)
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-31T21:40:32Z
- **Closed:** 2026-12-31T22:10:53Z
- **ci:** `ci: pass #92@e5f11fb (test 53045076593)` (`ci-boundary.sh --pr 92`; `test` is the only check the PR's paths start)

## Boundary read before the start

- `ci-boundary.sh --ledger docs/build/LEDGER.md --ticket M4c.7 --stack --no-wait`: `ci: pass #91@d69feff (test
  52907147452; images 52907147510; eval-replay 52907147480)`. PR #91 is merged.
- `check-build-memory.sh .`: one violation, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory; known,
  not a real violation), 125 warnings.
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` BUILD_INDEX rows (OPEN
  FINDINGS 2026-12-30). With those rows left out of a working copy (restored by `git checkout`): `external: expected —
  chain-merged(M4b.4 … M4c.10d, M3.9, M4c.7)` under `ext:merge-in-order`; origin/main @ dadfe20. Not a block.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.
- Gate status: none for the build. D-M4c.7z-1's deploy has the operator's pre-authorization (GATE DECISIONS
  2026-12-31T21:37:02Z, "Yes, deploy when green (Recommended)"); it is the orchestrator's after this PR merges, not
  this run's.

## Deferrals read

DEFERRALS.md read for rows this ticket unblocks: none. The rows that name a deploy on `main` (D-M4c.9b-1, D-M4c.9c-1,
D-M4c.9d-1) are not this run's: this run deploys nothing. D-M4c.7-1 to D-M4c.7-5 stay with M4c.7a to M4c.7c.

## Requirements

Deliverables 1 to 7 of the contract: plain numbers in `llm_metrics` and the producer read; the pass guard
(`ops-check-error: metrics|pass <class>`); the tests; detection (4a's reading, 4b's heartbeat key and `/healthz`'s new
source bounded by the api's start); the recovery read from the code; D-M4c.7z-1 opened; ADR-095 and the note on
ADR-074; the OPEN FINDINGS "fixed in code" line. None stamped (REQ-D1-26, REQ-D1-27, REQ-C1-29 cited).

## Acceptance criteria

AC-1 the DB metrics test, failing on the base with `TypeError` (fixture-verified) · AC-2 the unit pass-guard test,
its first two checks failing on the base (fixture-verified) · AC-3 the heartbeat DB tests (fixture-verified) · AC-4
the run ledger's four readings (engineered) · AC-5 D-M4c.7z-1 opened, ADR-095 and the ADR-074 note (engineered) ·
AC-6 no `ops/vm/` file and none of the three host-carried modules in the diff (engineered) · AC-7 the universal
phase-gate AC (engineered).

## Plan

1. `es/ops/ops_check.py`: `_LLM_METRICS` casts each `sum` to `bigint`; `llm_metrics` applies `int()`/`float()` to
   every non-null number. `OpsCheck.run` splits into a guarded pass: the `metrics` stage guards `write_metrics_line`,
   the `pass` stage everything else after the connection is taken; a `psycopg.Error` propagates. A pass counter; every
   completed pass after the first writes `instance_state.worker_heartbeat` (`to_jsonb(now())`).
2. `es/ops/health.py`: `WORKER_HEARTBEAT_KEY`; `HealthCheck(…, started=…)` (the api process's start, default the
   construction instant); `_READ`'s age = `now() − greatest(key, %(started)s)`; `schedules` no longer read.
3. Tests: `tests/db/test_ops_check.py` (settled `ask` and `summary` rows through `OpsCheck.run` and `json.loads`; the
   heartbeat key on the second pass), `tests/unit/test_ops_check_pass.py` (the raising writer through `OpsCheck.run`
   and `Worker._every`; `pool.connection()`'s `OperationalError` propagating), `tests/db/test_health_reads.py` (the key
   cases; the schedules case replaced), `tests/unit/test_healthz.py`'s fake connection (it asserted `schedules` in the
   statement).
4. ADR-095; a dated note on ADR-074; `adr-index`.

## Test matrix

| AC | test | fails on the base |
|---|---|---|
| AC-1 | `tests/db/test_ops_check.py::test_the_metrics_line_carries_plain_numbers_for_settled_ask_and_summary_rows` | yes (`TypeError` from `json.dumps`) |
| AC-2 | `tests/unit/test_ops_check_pass.py::test_a_raising_metrics_writer_ends_no_pass_and_logs_ops_check_error` | yes |
| AC-2 | `tests/unit/test_ops_check_pass.py::test_every_runs_a_second_pass_after_a_raising_metrics_writer` | yes |
| AC-2 | `tests/unit/test_ops_check_pass.py::test_a_database_error_from_the_pool_still_propagates` | no (pins today's path) |
| AC-3 | `tests/db/test_health_reads.py` (four key cases) and `tests/db/test_ops_check.py` (first pass no key, second writes it) | yes |

## Progress

- 2026-12-31T21:40:32Z — Phase 0 done: boundary read, contract, anchors confirmed (`_LLM_METRICS` :121,
  `llm_metrics` :141, `OpsCheck.run` :196, `metrics_line` :75, `AlertBridge` :96 with the field filter at :115,
  `Worker.run` :126, `_every` :197, `_READ` :42, `HostCheck.health` :205). No drift.
- 2026-12-31T21:45Z — Phase 2: the DB metrics test and the unit tests written first and run on the base (E1, E3);
  then the fix, the heartbeat and the `/healthz` read; `make lint` clean after one change: `HealthCheck` takes an
  `es.clock.Clock` (the lint harness's `clock` row, I-12).
- 2026-12-31T21:48Z — the vendor-block single-writer test caught the heartbeat write in `ops_check.py`; moved to
  `es.ops.health` (Gap table, "Found during the run").
- 2026-12-31T21:50Z — Phase 3/4: an independent fresh-context review (contract, diff, this ledger): no blockers; should-fix
  (1) an untested `except psycopg.Error: raise` in the pass → `test_a_database_error_still_propagates_and_writes_no_heartbeat[pass]`,
  which fails with the clause removed (E4); (2) the size overrun → recorded below; (3) the close's records → written
  at close. Nits: the api's two uvicorn workers and the shared throttle key → ADR-095 Consequences; clock skew →
  ADR-095 Consequences.
- 2026-12-31T21:54Z — the operator's driving session asked (cross-session message) for 2 pytest workers until about
  23:00Z because of host load; every later run uses 2.

## Producer read (deliverable 1)

Every producer of a metrics `extra` and of an `ALERT` line's `extra={"alert": …}` in the worker process, and the type
of each number it carries (read 2026-12-31 at eba3cbc, `es/ops/ops_check.py`; `es/shell/limits.py` and
`es/shell/secret_scanning.py` are the api's, not the worker's):

| producer | numbers | type, and why |
|---|---|---|
| `llm_metrics` (metrics `extra`) | `routes.<f>.calls`, `max_tokens_stops`, `refusal_stops` | `count(*)` is `bigint` → `int` |
| | `cost_micro_usd` | **`sum(bigint)` is `numeric` → `Decimal`: the fault.** Now `::bigint` and `int()` |
| | `input_tokens` … `thinking_tokens` | `sum(integer)` is `bigint` → `int`; now `::bigint` and `int()` as well |
| | `cost_per_call_micro_usd`, `prompt_cache_hit_rate` | derived; inherited the `Decimal` (`round(Decimal/int, 1)` is a `Decimal`); now `float` |
| | `summary_cache_hit_rate` | `count(*)` → `int`, so a `float` or `None` |
| | `llm_month_committed_micro_usd` | `spend_budgets.committed_micro_usd` is `bigint` → `int`, or `None` with no row; now `int()` when not `None` |
| | `orphaned_7d`; `llm_vendor_block` | `count(*)` → `int`; `bool(...)` |
| `hot_set` | `bytes`, `threshold` | `int(row[0])` (`hot_set_bytes`); the bound from `config/ops.toml`, `int` |
| `ccnews_stalled` | `hours` | `round(timedelta seconds / 3600, 1)` → `float` |
| `safety_records` | `due`, `waiting` | `count(*)` → `int` |
| `budgets` | `percent` | `round(100 * bigint / bigint, 1)` → `float` (both columns `bigint`, so `int`s) |
| `gcp_budget` | `ratio`, `variable_month_cap_micro_usd` | `ControlReading.ratio` is `float(ratio)` (`es/ops/control_file.py:80`); `CutResult.after` is `int` (`int(v)`, `es/ops/budget_cut.py`) |
| `renewals` | `days_left` | `timedelta.days` → `int` |
| `counts` | `count` (four rows) | `count(*)` → `int` |
| `stop_rates` | `rate`, `calls` | `round(int / int, 4)` → `float`; `count(*)` → `int` |
| `llm_day` | `days` | `count(*)` → `int` |
| `monitor_lag` | `lag` | `int(v)` over both values |

Only `llm_metrics` could carry a `Decimal`, and it is fixed. Noted, not changed: `AlertBridge` drops an alert field
that is not `int`, `float` or `bool` (`es/obs/ops_alert.py:115`), so a `Decimal` there would be lost silently, not
fatal. The host carries the module, so this ticket leaves it alone.

## Supervision (deliverable 2)

`Worker._every` drives four loops: the reaper, the scheduler, the ops check and the mirror. The listen and claim loops
and the deliveries runner have their own loops. Only the ops check's pass now absorbs a non-database exception
(`ALERT ops-check-error: metrics|pass <class>`). The other loops keep ADR-004 decision 9: a non-database exception
ends `Worker.run` with `RuntimeError("worker loop <name> died")`, the process exits, and Compose's
`restart: unless-stopped` (Part 03 §3.2) starts a new one. Those loops do the worker's work, so a worker without one of
them is worse than a restart. The mirror already catches its upload failures (`es/shell/safety.py:349`). The ops
check only observes, and §9.11 already makes a failing row a breach (`run_once`'s `ops-check-error: <row> <class>`).
This extends that rule to the whole pass. A `psycopg.Error` (a database loss) from `pool.connection()`, from the pass
or from the heartbeat write still reaches `_every`, which logs `run: <code>` and sleeps, as before. ADR-095 decision 2
narrows ADR-004 decision 9 for this one loop; no spec text changes.

## Why nothing named it (deliverable 4a, from the code)

- `/healthz`'s `worker_heartbeat_age_s` was `now() − max(schedules.last_run_at)` (ADR-074 decision 6;
  `es/ops/health.py` `_READ` at eba3cbc). The scheduler (`_every(scheduler_interval, _schedule)`) ticks within
  seconds of a start, and `monitors_eval` and `spend_sweep` fire every minute. So each new worker refreshed the
  heartbeat before it died, and the host's `worker-heartbeat` (> 180 s, `ops/vm/lib/es_host/ops_check.py:218`) could
  not fire.
- `jobs-failed` counts jobs `failed` or `dead` with `updated_at` in the last hour (`_COUNTS`, `ops_check.py:98`).
  `OpsCheck.run` called `run_once` before the metrics line, so every new worker logged its breaches before it died.
  `AlertBridge`'s throttle lives in the process (`AlertBridge.__init__`: `throttle or Throttle()`), so every restart
  wrote a fresh `ops.alert` line per breach. By the code, `jobs-failed` read ≥ 1 in any hour in which a job was reaped
  dead (84 dead across about 16 h, the orchestrator's read of 20:22:41Z). From about 09:20Z, 6 h after the 03:20Z
  listing (`freshness.STALL_AFTER`), `ccnews_stalled` breached on every pass too. That time assumes
  `ccnews_last_new_path_at` reads about 03:20Z; D-M4c.7z-1's pre-state reads it.
- So A2 had lines to match from the first hour. Either the lines reached A2 and its notifications went unread, or they
  did not reach A2. That is a read, not code: D-M4c.7z-1 step 1 and the operator's answer. (OPEN FINDINGS
  2026-12-31T21:37:02Z: Cloud Logging holds `jobs-failed` lines from 06:34:46Z at the latest, and `ccnews_stalled`
  lines.)
- Side finding, not fixed: a crash loop multiplies `ops.alert` lines, about one per check per restart.

## Recovery, from the code (deliverable 5)

- `ccnews_list` lists the current and the previous UTC month in full (`listing_months`,
  `es/sources/ccnews/poller.py:99`, re-confirmed). It inserts each path `ON CONFLICT (path) DO NOTHING RETURNING
  file_id` and enqueues one `ingest_file` (natural key the WARC path, priority 10) per returned row in the same
  transaction (the module docstring). A listing that changed answers 200 to the 03:20Z validators. So the first
  `ccnews_list` that succeeds records every file published since 03:20Z by itself, if it runs before
  2027-02-01T00:00Z, when December leaves the two months.
- When it runs: hourly at :20 (§3.8 "Schedules"; `es/worker/schedules.py`: each period fires once under its natural
  key `<name>:<period start>`, and after downtime only the most recent missed period runs). The scheduler kept
  enqueueing all through the loop, since it ticks before the ops check's first pass. A period still `queued` or
  retrying runs at once after the deploy. A dead one does not run again; the next :20 runs. So the listing comes
  within about an hour.
- The dead jobs need no act. `ccnews_list`, `embed_stall` and `outlet_stats` are scheduled kinds: their next period
  does the work, and the dead rows stay as history. A dead job of any other kind since 04:33Z is listed by
  D-M4c.7z-1 (check f) for the operator, never requeued (a requeue is a production write outside this row).
- The first hour after the deploy, by the code:
  - the worker starts;
  - its first pass logs `jobs-failed` (dead jobs inside the hour) and `ccnews_stalled` (until the first listing
    records a new path), one `ops.alert` line each, now from one long-lived process;
  - the same pass writes the `ops.metrics` line with `llm.routes.ask`, and the second pass writes the heartbeat;
  - then a listing with a large `new` count, `ingest_file` jobs on the ingest slot one at a time, embeddings within
    `voyage_month`, and `ingested_through` and the ingest lag catching up over the following hours.

## Gap table

Rebuilt from a fresh read of the contract, then checked by an independent fresh-context reviewer (spec, diff and this
ledger only): no blockers, three should-fix items and four nits, all handled (Progress, 2026-12-31T21:54Z onward).

| item (contract) | required layer | achieved layer | status | evidence |
|---|---|---|---|---|
| D1 plain numbers; producer read | fixture-verified | fixture-verified | met | `es/ops/ops_check.py:128-131` (`::bigint`), `llm_metrics` `int()` per number, `None` kept; "Producer read" above |
| D2 the pass guard (`metrics`, `pass`), `_metrics_at` before the attempt, `psycopg.Error` propagates | fixture-verified | fixture-verified | met | `ops_check.py:221-244`; `tests/unit/test_ops_check_pass.py:68,78,92,121`; "Supervision" above |
| D3 tests | fixture-verified | fixture-verified | met | `tests/db/test_ops_check.py:407,447`; `tests/db/test_health_reads.py:37,65,77`; `tests/unit/test_ops_check_pass.py` |
| D4a why nothing named it | engineered | engineered | met | "Why nothing named it" above; ADR-095 Context |
| D4b heartbeat key, bounded by the api's start, `schedules` not read | fixture-verified | fixture-verified | met | `es/ops/health.py:49-70,96,128`; `ops_check.py:227-229` |
| D5 recovery, from the code | engineered | engineered | met | "Recovery" above (`listing_months` re-confirmed at `es/sources/ccnews/poller.py:99`) |
| D6 D-M4c.7z-1 | engineered | engineered | met | `docs/tickets/DEFERRALS.md`, last row (steps 1 to 5, rollback sha, the 2027-02-01 bound) |
| D7 records | engineered | engineered | met | ADR-095; on ADR-074 one appended `Superseded by ADR-095 (2026-12-31) in part, M4c.7z: decision 6 …` line, the form BM-ADR-01 allows on a landed ADR (`check-build-memory --staged` refused a `## Notes` section, so this is the contract's "dated note"); `docs/adr/README.md` regenerated; OPEN FINDINGS line, BUILD_INDEX `74z`, LEDGER at close |
| AC-1 DB metrics test; base fails with `TypeError` | fixture-verified | fixture-verified | met | Evidence log E1, E2 |
| AC-2 unit test; first two checks fail on the base; database error propagates | fixture-verified | fixture-verified | met | E3, E4 |
| AC-3 heartbeat DB tests (no key; first/second pass; scheduler tick; older key; schedules case replaced) | fixture-verified | fixture-verified | met | E5 |
| AC-4 the four readings in this ledger | engineered | engineered | met | the four sections above |
| AC-5 D-M4c.7z-1 opened; ADR-095; note on ADR-074 | engineered | engineered | met | D6, D7 |
| AC-6 no `ops/vm/` file and none of the three host-carried modules in the diff | engineered | engineered | met | E6 |
| AC-7 universal phase-gate AC | engineered | engineered | met | E7 to E9; the deviation below; the close |
| out of scope (deploy, es-vm, requeue, `_every`, other loops, host half, throttle, migration) | — | — | respected | `es/worker/worker.py`, `es/obs/ops_alert.py`, `es/clock.py`, `es/ops/control_file.py`, `ops/**`, `es/db/migrations/**` unchanged (E6) |
| I-1 (class, never message); I-7 (no migration) | engineered | fixture-verified | met | `test_a_raising_metrics_writer…` asserts the exact line; no file under `es/db/migrations/` |

**Deviation (size).** The contract's budget is ≤ 300 changed lines excluding the run's records (about 250 expected).
The diff is 400 (`git diff --numstat -- es tests`): product code 114 (`health.py` 41, `ops_check.py` 73), tests 286.
The overrun is all tests: the contract's own cases, plus two guards the reviewer asked for or the contract implied
(the `pass` stage, and a database error inside the pass writing no heartbeat). Kept, not cut: each fails when its
behaviour is removed. No ADR: a size heuristic, not a design choice.

**Found during the run.** Two places in the tree depended on the old shapes, and both were handled.
- `tests/db/test_vendor_block_lifecycle.py::test_exactly_one_module_writes_the_vendor_block` checks file by file: a
  file that names `llm_vendor_block` and holds an `INSERT INTO instance_state` is a writer. `ops_check.py` reads the
  block, so the heartbeat write moved to `es.ops.health.write_worker_heartbeat`, beside its reader (ADR-095 decision 3).
- `tests/unit/test_healthz.py`'s fake connection asserted `schedules` in the statement. It now asserts its absence and
  the two parameters.

## Evidence log

All local runs on the Mac against `es-testdb-55471` (`make testdb`, the pinned
`pgvector/pgvector:0.8.7-pg18-trixie@sha256:ab49524d…`), the worktree's `.venv` (Python 3.14.10; CI's may differ).
Base readings in a copy of the tree with `es/ops/ops_check.py` and `es/ops/health.py` at eba3cbc
(`/tmp`, no `__pycache__`).

- **E1, AC-1 on the base.** `tests/db/test_ops_check.py::test_the_metrics_line_carries_plain_numbers_for_settled_ask_and_summary_rows`
  before the fix: `TypeError: Object of type Decimal is not JSON serializable` / `when serializing dict item
  'cost_micro_usd'` / `'ask'` / `'routes'` / `'llm'`. This is the production fault, reproduced.
- **E2, AC-1 after.** Passes. The line's `llm.routes.ask.cost_micro_usd` is 1,234,568, and every numeric leaf of
  `llm_metrics`' return is `int` or `float` (`type(x) in (int, float)`, no `Decimal`).
- **E3, AC-2 on the base.** `tests/unit/test_ops_check_pass.py`: the raising-writer test, the `pass`-stage test and
  `_every`'s second-pass test fail. The last reads `Task finished … Worker._every() … exception=TypeError(...)`: the
  loop died, as in production. The database-error test passes on the base: it pins today's path.
- **E4, AC-2 after; mutation.** 5 of 5 pass. With `except psycopg.Error: raise` deleted (in the copy),
  `test_a_database_error_still_propagates_and_writes_no_heartbeat[pass]` fails.
- **E5, AC-3.** Before the fix (in the copy), every heartbeat test in `tests/db/test_health_reads.py` and
  `tests/db/test_ops_check.py::test_the_second_completed_pass_of_a_process_writes_the_worker_heartbeat` fails. After,
  they pass: with no key, the age counts from the api's start (100 to 130 s for a start 100 s ago); a key older than
  the start counts from the start; a newer key counts from the key; a scheduler tick at `now()` leaves an age of at
  least 1,200 s; the first pass writes no key, and the second writes it after a failed metrics line; a new process's
  first pass does not refresh it.
- **E6, AC-6.** `git diff --stat -- ops es/obs/ops_alert.py es/clock.py es/ops/control_file.py es/db/migrations` is
  empty.
- **E7, affected suites.** 20 files (the ops check, health, llm metrics, restore gate, schedules, worker, safety
  records, vendor block, deliveries, retention, user state; the unit healthz, host ops check, probe, deploy, client
  IP, ops alert, infra observability and worker units) passed 420 of 420 (`-n 4`).
- **E8, full local run.** `make pytest` at 4 workers, host load 23: 6,081 passed, 4 skipped, 5 failed, 455 errors.
  - The errors and four of the failures are `ConnectionTimeout` at connect, across 40 files. The server did not
    restart (`RestartCount 0`, no crash or "too many clients" in its log): the known load pitfall.
  - Those 40 files re-run with `-n 2`: 661 of 661 passed.
  - The fifth failure, `tests/unit/test_compose.py::test_the_db_digest_lives_in_one_file`, reads the worktree's
    gitignored `scratch/` notes, which quote the digest. That is local only, and CI's checkout has no `scratch/`.
  - The serial leg `tests/pipeline/test_poller.py` passed 22 of 22.
- **E9, contract, canary, lint.** `make contract PYTEST_WORKERS=2`: 455 passed, `shapes: ok` (history leg skipped, no
  base given). `make canary`: 18 passed. `make lint`: ruff, format, mypy (782 files) and the lint harness clean.
  `eval-replay` was not run locally: the change touches no write path, ingest, search or the registry load. CI runs it.

## Evidence report

The PR body, `docs/build/pr/M4c.7z.md`, is the evidence report: summary, design decisions, verification, and the AC →
evidence table drawn from the Gap table and the Evidence log above. Deviation: the size budget (Gap table). Deferral
opened: D-M4c.7z-1. CI: `ci: pass #92@e5f11fb (test 53045076593)`. PR #92.
