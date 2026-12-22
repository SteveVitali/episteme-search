# M4a.2: the monitor sweep, the match rule, EP-13 polling, the monitor metrics and θ's procedure

Implements `docs/tickets/46_M4a.2__sweep-match-rule-polling.md`. Spec: Part 07 §7.1, §7.2, §7.3, §7.7, §7.8; Part 01
§1.12.4; Part 03 §3.6.1, §3.8.1, §3.10; Part 09 §9.8, §9.11; Part 10 §10.8, §10.15; Part 11 §11.1, §11.5. Decision
record: ADR-062. Base: `main` @ fcc0640 (PR #51 merged); the branch forks from the chain tip cd56d82, which is in it.

**Requirement ids:** REQ-A3-18, REQ-B1-31, REQ-C1-25, REQ-C5-01, REQ-C5-02, REQ-C5-03, REQ-C5-06, REQ-C5-15,
REQ-C5-17.

**Clauses discharged here (owned earlier, named here; spec §11.1):**
- **REQ-C5-04, REQ-C5-07, REQ-C5-08** (kind H, opened by M4a.1): a broad monitor stops at the daily cap of 200 and
  EP-13's notice carries the dropped count; the sweep makes no Voyage call; nothing ingested in a paused or
  suspended time is matched. Closes D-M4a.1-1, D-M4a.1-2 and D-M4a.1-3 (now DONE).
- **REQ-F2-13:** one integration test per monitor query shape of §3.10, in 0001's names, with the query-time window
  bound.
- **REQ-F3-03, REQ-B1-19:** EP-13 reads the one `window_days` function and hides a match whose document left the
  window or was removed after matching.
- **REQ-B2-02:** the body canary never reaches EP-13 (a canary case, and the K4 conformance test now polls EP-13).
- **REQ-B2-19:** the random-suppression property test covers the sweep and EP-13.

## Summary

Monitors now match. One global job, `monitors_eval`, runs every 60 s in the monitors slot. It walks windows of
documents by `ingest_seq`. Each window is one `REPEATABLE READ` transaction that opens with the job fence. The window
runs §7.2's statement, built from M4a.1's rule expressions, inserts matches up to the plan's daily cap, and advances
the cursor in the same transaction. Pollers read the matches through EP-13 with a sealed cursor. The §7.8 metrics are
counters, a log line per sweep and database gauges. θ's calibrate, check and adjust procedure is an `es-eval`
command, tested on fakes.

## What changed

- `es/monitors/sweep.py`: the sweep, its conflict retries (40001, 23503; 3 retries, then a permanent failure) and the
  after-sweep seam for M4a.4's outbox. `es/worker/queue.py`, `es/worker/worker.py`: `fenced_step` and
  `JobContext.step` take an isolation level. `es/worker/kinds.py`: the job's registration.
- `es/monitors/cursor.py`, `es/api/routes/monitors.py`: EP-13 (`GET /v1/monitors/{monitor_id}/matches`) and its
  registry row. The cursor is 52 bytes (`v1k:`, the monitor, `match_seq`, `issued_at`, a 16-byte HMAC tag). It is
  sealed with `cursor_key`, a new `es-app-keys` member (`es/api/app.py`, `compose.yaml`, `Makefile`).
- `es/monitors/metrics.py`: the §7.8 counters, the delivery-outcome series for M4a.4, and the gauges read from the
  database.
- `es/worker/retention.py`: `monitor_matches` and terminal `webhook_deliveries` deleted at 30 days.
- `eval/es_eval/theta.py`, `eval/es_eval/cli.py`: `es-eval theta`; `eval/es_eval/audit.py` exposes its relevance
  admissibility rule as SQL.
- `docs/api/openapi-2026-12-03.json`: EP-13 added (additive).
- Tests:
  - new: `tests/db/test_monitor_{sweep,matches,metrics,shapes,suppression,theta}.py`, `tests/unit/test_monitor_cursor.py`,
    `tests/unit/test_eval_theta.py`, `tests/support/sweep.py`;
  - the canary case and coverage row;
  - EP-13 added to the registry-driven metering, LLM-budget, K4 and secret tests.

## Design decisions (ADR-062)

- **The cursor layout:** fixed length, MAC-sealed and opaque. M4a.4 reuses it for `resume_after` in payloads and in
  the ping, and must mount `cursor_key` in the worker.
- **`resume_after`:**
  - a page with edges returns the cursor of its last edge;
  - an empty page returns a cursor at max(given, `monitor_eval_through`);
  - the matches, the cursor bound and freshness come from one snapshot.
- **The cap is read per plan.** It is 200 on every plan today.
- **Metrics follow §9.11.** A metric is "a log line or a database check":
  - one `monitors_eval done:` line per sweep;
  - a slow-window `ALERT` line;
  - gauges for M4c.3b's ops check.
- **The θ write is audited.** `monitor_theta.set` records the old and new θ and the report's SHA-256, in the same
  transaction as the write. Only on `--write`, after the report is written.
- **Size:** about 2,640 changed lines of product and test code against 1,700. The excess is tests; no scope was added.

## Verification

- Local runs, on the `make testdb` server:
  - `make lint` clean;
  - `make pytest` 4,427 passed, 2 skipped, plus 22;
  - `make contract` 391 passed, `shapes: ok`;
  - `make canary` 10 passed.
- An independent fresh-context review found five issues; each was fixed with a test:
  - θ's draw was cut to each query's nearest 50 documents;
  - θ's admissibility rule was narrower than §10.15;
  - θ's day was read in the session's time zone instead of UTC;
  - five tests were weak;
  - the gauges had no caller.
- 8 mutants were caught (`docs/build/runs/M4a.2.md`, Evidence log).

## Acceptance criteria → evidence

| AC | layer | evidence |
|---|---|---|
| REQ-C5-01 fixtures per mode | fixture-verified | `test_each_mode_matches_by_its_rule` (head, body-only, θ ± 0.01, outlets, removed and expired, teaser-only), the 30-day and `watch_from` tests |
| REQ-C5-02 kill, commit order, `jobs` rows at 10 and 1,000 | fixture-verified | `tests/db/test_monitor_sweep.py` |
| REQ-C5-03 20 outlets → 1 or 20; re-embed adds nothing | fixture-verified | `test_a_20_outlet_story_gives_one_match_or_twenty` |
| REQ-C1-25, REQ-A3-18 replay, late match, no secret column | fixture-verified | `test_a_replayed_evaluation_adds_nothing_and_a_late_match_is_made_once`, `test_no_secret_column_exists` |
| REQ-B1-31, REQ-C5-15 EP-13 | fixture-verified | `tests/db/test_monitor_matches.py`, `tests/unit/test_monitor_cursor.py` |
| REQ-C5-06 θ unset; the procedure on fakes | fixture-verified | the θ-unset sweep and EP-13 tests; `tests/unit/test_eval_theta.py`, `tests/db/test_monitor_theta.py` |
| REQ-C5-17 the soak | fixture-verified | `tests/db/test_monitor_metrics.py` |
| D-M4a.1-1 to -3 | fixture-verified | the cap, no-Voyage and suspended-time tests |
| Late clauses | fixture-verified | shapes, hidden-match, canary, suppression property tests |
| Canary and registry | fixture-verified | `endpoint:EP-13` → `test_monitor_matches_carry_no_canary` |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
