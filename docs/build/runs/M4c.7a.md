# Run ledger — M4c.7a (ρ on the production corpus, the read-only production path, and two small fixes)

- **Spec:** `docs/tickets/74a_M4c.7a__rho-on-the-production-corpus-and-two-small-fixes.md`
- **Base:** chain tip `build/m4c.7-launch-readiness-run` @ 1278ea5 (PR #91 merged to `main` at 2026-12-31T05:27:10Z;
  the chain tip carries docs-only commits after the merge)
- **Branch:** `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes`, not created (the run stopped at the
  boundary read, before Phase 0.2)
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line), its two dispatch questions answered in
  GATE DECISIONS 2026-12-31T20:14:13Z
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-31T20:15:15Z
- **Closed:** 2026-12-31T20:19:36Z (blocked)
- **ci:** `ci: pass #91@d69feff (test 52907147452; images 52907147510; eval-replay 52907147480)` (the base's; this
  attempt pushed no code)

## Boundary read before the start

- `ci-boundary.sh --ledger docs/build/LEDGER.md --ticket M4c.7 --stack --no-wait`: `ci: pass #91@d69feff (test
  52907147452; images 52907147510; eval-replay 52907147480)`. PR #91 is merged (2026-12-31T05:27:10Z).
- `check-build-memory.sh .`: one violation, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory, known;
  not a real violation), 122 warnings.
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` BUILD_INDEX rows (OPEN
  FINDINGS 2026-12-30). With those rows left out of a working copy (restored by `git checkout`): `external: expected —
  chain-merged(M4b.4 … M4c.10d, M3.9, M4c.7)` under `ext:merge-in-order`; origin/main @ dadfe20. Not a block.
- `pauseRequested: false`; `blockedOn` empty; no uncommitted LEDGER edit; the ledger's `harness:` names this session:
  no switch.
- Gate status: both dispatch questions answered (GATE DECISIONS 2026-12-31T20:14:13Z): D-M4c.7-5 by (b), the runbook;
  R-1 on es-vm.

## Evidence log

- 2026-12-31T20:18:05Z — es-vm (IAP SSH under the operator's login, read only): load 0.45; `es-api-1`, `es-db-1`
  (healthy), `es-extract-1`, `es-proxy-1` up 17 hours; **`es-worker-1` `Restarting (1)`**.
- `docker inspect es-worker-1`: RestartCount **926**, state `restarting`, exit code 1, container created
  2026-12-31T02:43:02Z (M4c.7's mutation 1, the restart).
- `docker logs es-worker-1` (read 2026-12-31T20:18:50Z): **927** `RuntimeError: worker loop ops-check died`, the first
  at **2026-12-31T04:33:21Z**, then about once a minute to now. Between restarts the other loops run (e.g. job 35668
  `monitors_eval` succeeded at 20:13:37Z). The cause, read from the traceback:
  `es/ops/ops_check.py:209` `write_metrics_line("worker", extra={"llm": llm})` → `es/obs/metrics.py:79`
  `json.dumps(body, …)` fails "when serializing dict item 'cost_micro_usd'" in `llm.routes.ask`.
- The defect, read in the code at the chain tip: `_LLM_METRICS` (`es/ops/ops_check.py:121`) returns
  `coalesce(sum(settled_micro_usd), 0)`, and a `sum` over `bigint` is `numeric`, so the driver hands back a `Decimal`;
  `llm_metrics` puts it in `routes[feature]["cost_micro_usd"]` (`:152`), and `json.dumps` refuses a `Decimal`. The
  first `ask` spend rows in production are the benchmark's (2026-12-31T03:33Z to 04:32Z); the first metrics line after
  them is the first crash. `ops_check.run` writes the metrics line on the first pass after every start
  (`_metrics_at` is `None`), outside the `try` that guards `llm_metrics`, so each new worker dies on its first pass.
  It stays this way while a settled `ask` or `summary` row is inside the 7-day window (at least to 2027-01-07).
- No record holds it: M4c.7's journald scan ran at 2026-12-31T04:34:18Z for eight patterns (0 matches), a minute after
  the first crash, and its PHASE LOG entry reads the VM as up. OPEN FINDINGS has no line for it.

## Outcome

**Blocked before Phase 0.2.** Production contradicts its records: the worker has crash-looped for about 15.75 hours,
and its fix is a product change plus a deploy, which this ticket may not make (Production mutations: none; out of
scope). R-1 would add a three-hour read load to a production stack in an unexplained degraded state. The orchestrate-build
§4 stop rule ("production contradicts a record") applies. No branch, no code, no read of `doc_embeddings`, no statement
on the database. Nothing was written on es-vm.

What would unblock (the operator's choice):
1. a fix ticket (insert before M4c.7a, or a scoped addition to M4c.7a on the operator's words): `llm_metrics` returns
   plain numbers (`int(...)` on the sums, or `::bigint` in `_LLM_METRICS`), `ops_check.run` keeps the metrics line
   from ending the loop, and a DB test with a settled row; then a deploy on the operator's yes;
2. or the operator's word that R-1 may run while the worker restarts.

Then clear `blockedOn` (PHASE LOG `repair`), and a fresh worker runs M4c.7a from Phase 0.2, appending an "Attempt 2"
section here.

## Evidence report

Blocked at the boundary read: no AC was attempted. ci: the base's `pass #91@d69feff`; this attempt pushed no code.

## Attempt 2

- **Base:** chain tip `build/m4c.7z-the-worker-survives-its-metrics-line` @ 625bb55 (PR #92 merged to `main` as
  0189eb2; D-M4c.7z-1 DONE, the worker fix deployed 2026-12-31T22:39Z)
- **Branch:** `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes`, created from 625bb55
- **Config:** implement-spec full; `autonomous=false` read with GATE DECISIONS 2026-12-31T20:14:13Z as the go (both
  dispatch questions answered: D-M4c.7-5 by (b), "Just document it (Recommended)"; R-1 on es-vm, the contract's default)
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2027-01-01T00:03:41Z

### Boundary read before the start (2027-01-01T00:05Z)

- `ci-boundary.sh --ticket M4c.7z --stack --no-wait`: `ci: pass #92@bfd5064 (test 53046621382)`; #92 merged.
- `check-build-memory.sh .`: one violation, the loop's own `LEDGER.md.drive-lock` (known false), 128 warnings.
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` rows (seq 73, 73a). With
  both left out of a working copy (restored by `git checkout`): `external: expected — chain-merged(M4b.4 … M4c.7,
  M4c.7z)` under `ext:merge-in-order`; origin/main @ 0189eb2.
- `pauseRequested: false`, `blockedOn` empty, no uncommitted LEDGER edit, `harness:` names this session.
- es-vm read only (00:09Z): load 0.13; every container up; `es-worker-1` up 2 h with 0 restarts (the M4c.7z fix live).

### Deferrals read

Read first (2027-01-01T00:04Z). This ticket unblocks D-M4c.7-2 (ρ on the production corpus) and D-M4c.7-5 (the
loopback page, by (b)); both are closed by this run. It opens D-M4c.7a-1 (the `backfill_state` fix's production read,
after a deploy). D-M4c.7-1, -3 and -4 are M4c.7c's and the operator's; not touched.

### Requirements

REQ-C2-09 and REQ-D3-14 (late clauses: ρ on the production corpus); cited REQ-C3-18 (`backfill_state`), REQ-F1-08 and
REQ-C6-16 (client IP; (b) leaves them unchanged), REQ-D3-25 (the bench job's runbook).

### Plan

1. `backfill_state`: its own REPEATABLE READ, READ ONLY transaction with a transaction-local `statement_timeout` of 60 s.
2. `es-eval rho-prod prepare | run | rescore` (`eval/es_eval/rhoprod.py`): vectors from the query cache only (a miss
   or a reserve item refuses; no Voyage call), statements rendered from `es.search.dense` (`scan_sql`) and
   `searchruns._EXACT`'s filter, R-1 over IAP SSH with `psql` in the `db` container, calibration, per-pass pauses equal
   to the pass, 10-minute reads, the stop rule, the 3-hour cap; S1's grades carried by `url_key`, the 90% bar and the
   labelled fallback; `rescore` from the recorded lists.
3. (b): `eval/README.md` names the expected `client-ip-lost` page. No product change, Q-115 not applied.
4. Validate on S1 first (the whole run against `es-s1-db`), then the production run in the quietest hour.
5. Records: report, ADR-092, DEFERRALS, OPEN FINDINGS, the M4c-EXIT addendum.

### Test matrix

| AC | Test | Layer |
|---|---|---|
| 1 | `eval/reports/rho-prod-2027-01-01.json` + `rescore` byte-identical; `tests/unit/test_eval_rhoprod.py::test_rescore_reproduces_the_report_from_the_recorded_lists` | live-executed |
| 2 | the pass table below; `measure` tests (limit, pauses, reads, cancels, stop rule, cap) on a fake host | live-executed |
| 3 | `tests/unit/test_eval_rhoprod.py` (20): rendering from `es.search.dense`, exact filters, digest refusal, cache miss, reserve, coverage and fallback, window end, scoring against `rho_values` (GS-T condensed, GS-K served); `tests/db/test_eval_rhoprod.py` (2): the statements equal `SqlDenseRetriever` and `ExactDenseRetriever` per query on Postgres | fixture-verified |
| 4 | `tests/db/test_backfill_state.py` (6, 2 new): as `es_api`, the transaction's limit 1min, the session's 5s before and after, a write refused | fixture-verified |
| 5 | (b): `eval/README.md`'s paragraph (no code) | fixture-verified |
| 6 | M4c-EXIT addendum, DEFERRALS rows, OPEN FINDINGS line, ADR-092 | live-executed |

### Progress

- 00:03Z to 00:20Z — deliverables 1 to 3 written and tested; S1 validation: scoring M1.9's own recorded lists gives
  ρ 0.991530118948632, M1.9's figure exactly; the full R-1 path against the local S1 container (`docker exec psql`):
  532 queries in 82 s, ρ 0.9918 (GS-T 1.0045, GS-K 0.9833). Batched exact equals `_EXACT`, shipped equals
  `SqlDenseRetriever`, on 30 of 30 S1 queries.
- 00:22:30Z — a first production run started; stopped by this session at 00:26:22Z (`pkill` of the local process)
  because the lint harness then flagged the statements (a `documents` read and a `window_days` name). The run had read
  only; at ~00:26:36Z `pg_stat_activity` showed no `es-rho` backend left. Its partial lists were discarded. The
  statements were changed to `listable_documents` and `(SELECT search_window())`, re-checked 30 of 30 on S1, and the
  run restarted.
- 00:27:47Z to 00:48:25Z — the production run (below). 00:49Z — report written; `rescore` reproduces it byte for byte.

### Evidence log — the production R-1 run

Pre-state (00:27:51Z): `/healthz` 200 in 0.429 s, release `sha256:90b14d78970a…`; load 0.66, 0.51, 0.32; watermark
800118; active space 1, digest dc457d0421a2 = SPACE_1's; `lo` 2026-10-03T00:27:51Z (90-day window); `pg_stat_statements`
mean for `es_api` 18.024 ms; `search_docs` buffer hits 201,182,491 of 201,595,985; `search_text` 45,941,565 of
47,168,899. The request log (journald, 7 days) put hour 00 UTC among the hours with no routed request.

Statement limit: calibration exact passes 18,181, 14,754 and 15,057 ms (under the 60 s calibration cap) → limit
72.7 s (4 × the slowest, set per session as `statement_timeout`). Every statement ran inside `BEGIN READ ONLY`
(`session_script`; the tests assert it).

| # | batch | kind | statements | pass s | slowest statement ms | limit s | pause s | cancel |
|---|---|---|---|---|---|---|---|---|
| 1 | 0 | shipped | 32 | 14.19 | 421 | 60.0 | 14.19 | none |
| 2 | 0 | exact | 1 | 21.38 | 18,181 | 60.0 | 21.38 | none |
| 3 | 1 | shipped | 32 | 15.08 | 438 | 60.0 | 15.08 | none |
| 4 | 1 | exact | 1 | 18.00 | 14,754 | 60.0 | 18.00 | none |
| 5 | 2 | shipped | 32 | 16.66 | 538 | 60.0 | 16.66 | none |
| 6 | 2 | exact | 1 | 23.81 | 15,057 | 60.0 | 23.81 | none |
| 7 | 3 | shipped | 32 | 18.42 | 482 | 72.7 | 18.42 | none |
| 8 | 3 | exact | 1 | 18.43 | 14,527 | 72.7 | 18.43 | none |
| 9 | 4 | shipped | 32 | 14.66 | 547 | 72.7 | 14.66 | none |
| 10 | 4 | exact | 1 | 20.49 | 17,404 | 72.7 | 20.49 | none |
| 11 | 5 | shipped | 32 | 15.60 | 494 | 72.7 | 15.60 | none |
| 12 | 5 | exact | 1 | 22.13 | 18,599 | 72.7 | 22.13 | none |
| 13 | 6 | shipped | 32 | 15.10 | 458 | 72.7 | 15.10 | none |
| 14 | 6 | exact | 1 | 21.35 | 17,893 | 72.7 | 21.35 | none |
| 15 | 7 | shipped | 32 | 14.72 | 462 | 72.7 | 14.72 | none |
| 16 | 7 | exact | 1 | 20.09 | 16,651 | 72.7 | 20.09 | none |
| 17 | 8 | shipped | 32 | 14.95 | 449 | 72.7 | 14.95 | none |
| 18 | 8 | exact | 1 | 19.46 | 16,280 | 72.7 | 19.46 | none |
| 19 | 9 | shipped | 32 | 14.76 | 434 | 72.7 | 14.76 | none |
| 20 | 9 | exact | 1 | 24.24 | 20,272 | 72.7 | 24.24 | none |
| 21 | 10 | shipped | 32 | 14.70 | 451 | 72.7 | 14.70 | none |
| 22 | 10 | exact | 1 | 22.09 | 18,232 | 72.7 | 22.09 | none |
| 23 | 11 | shipped | 32 | 14.52 | 471 | 72.7 | 14.52 | none |
| 24 | 11 | exact | 1 | 19.41 | 16,676 | 72.7 | 19.41 | none |
| 25 | 12 | shipped | 32 | 14.07 | 419 | 72.7 | 14.07 | none |
| 26 | 12 | exact | 1 | 20.69 | 17,546 | 72.7 | 20.69 | none |
| 27 | 13 | shipped | 32 | 14.78 | 606 | 72.7 | 14.78 | none |
| 28 | 13 | exact | 1 | 23.86 | 20,039 | 72.7 | 23.86 | none |
| 29 | 14 | shipped | 32 | 15.79 | 688 | 72.7 | 15.79 | none |
| 30 | 14 | exact | 1 | 22.27 | 18,994 | 72.7 | 22.27 | none |
| 31 | 15 | shipped | 32 | 13.98 | 421 | 72.7 | 13.98 | none |
| 32 | 15 | exact | 1 | 19.30 | 16,293 | 72.7 | 19.30 | none |
| 33 | 16 | shipped | 20 | 10.12 | 406 | 72.7 | 10.12 | none |
| 34 | 16 | exact | 1 | 16.39 | 13,274 | 72.7 | 16.39 | none |
| 35 | 0 | found | 1 | 5.93 | 2,944 | 72.7 | 5.93 | none |

Pass time 611.42 s in all, pauses 611.42 s (each pause equals its pass). No cancel, no error.

10-minute read (00:38:07Z): `/healthz` 200 in 0.12 s; 360 new product statements since the start, mean 0.102 ms
(against 18.024 ms before); no stop.

Post-state (00:48:23Z): `/healthz` 200 in 0.12 s, same release; load 0.59, 0.74, 0.63; watermark 800118;
`search_docs` hits 215,278,259 of 215,691,753 (the 14,095,768 new reads were all hits: no block from disk);
`search_text` unchanged. Total 1,238.4 s; stop: done; lists `shipped_sha256` b79c9e7c1982, `exact_sha256` 64fdbfdc1267,
kept outside git (I-6, I-8, I-9); 10,018 of 10,018 distinct relevant documents found by `url_key`.

Result: ρ **0.9864** at C = 200 over 531 queries (GS-T 0.9924, n 211; GS-K 0.9823, n 320), the primary measure
(coverage 100% in both sets); overlap@100 0.816 (label-free, not §10.9's ρ). Passes GATE-G3 row 5 (≥ 0.97).

### Verification

- `make pytest ES_TEST_DB_PORT=55447`: 6,565 passed, 4 skipped, 1 failed —
  `tests/unit/test_compose.py::test_the_db_digest_lives_in_one_file`, from two gitignored local files under `scratch/`
  that hold the digest (this machine's, not the tree's; untouched). The serial leg `tests/pipeline/test_poller.py`
  22 of 22.
- ruff, `ruff format --check`, mypy (785 files), `python -m tests.lint`: clean.
- Not run: `make contract`, `make canary`, eval-replay (no API, write-path or label change).

### Gap table

| Contract item | Status |
|---|---|
| D1 `backfill_state` own limit | done; production read is D-M4c.7a-1 |
| D2 `es-eval rho-prod` | done |
| D3 (b) runbook line | done; Q-115 not applied |
| D4 the production run | done, inside the bounds |
| D5 records | done (report, ADR-092, DEFERRALS, OPEN FINDINGS, M4c-EXIT addendum) |
| Size ≤ 1,000 changed lines | **deviation**: about 1,420 lines of code and tests (the tool 900, its tests 460); the tool is one module with its steps; splitting it would leave a ticket with no runnable measure |

### Evidence report

All seven acceptance criteria met (AC 1, 2 and 6 live-executed; AC 3 to 5 fixture-verified; AC 7 agentic). ρ 0.9864
at C = 200 over 531 queries on the production corpus; GATE-G3 row 5's value, not its disposition. PR #93 against
`main`; ci: pass #93@63711fd (test 53065380720; eval-replay 53065380708). Deviation: size (about 1,420 changed lines of code and tests against ≤ 1,000; gap table).

- **Closed:** 2027-01-01T01:08:22Z (done)
- **ci:** `ci: pass #93@63711fd (test 53065380720; eval-replay 53065380708)`
- **Correction at closeout:** 63711fd closed D-M4c.7-2 and D-M4c.7-5 by appending a second row for each, so each id
  appeared twice (`check-build-memory.sh .`: duplicate id). The closeout commit instead grows the original rows, which
  keep their text and gain the dated DONE note, and it drops the two duplicates. They existed only on this unmerged
  branch. `--staged` against 63711fd reports the drop (2 row-annotate); `--range 625bb55..HEAD`, the ticket's net
  change, is read after the commit.
