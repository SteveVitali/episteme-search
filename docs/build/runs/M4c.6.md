# Run ledger — M4c.6 (runbooks, launch checklist, reconciliations)

- **Spec:** `docs/tickets/66_M4c.6__runbooks-launch-checklist-reconciliations.md` (+ Part 09 §9.2, §9.12, §9.13, §9.14,
  §9.15; Part 11 §11.1, §11.8, §11.11.1, §11.13; Part 10 §10.2, §10.4, §10.5, §10.17; Part 06 §6.10, §6.13; Part 02
  §2.9, §2.14; Part 08 §8.10, §8.12; Part 03 §3.11, §3.14)
- **Base:** chain tip `build/m4c.5b-restore-gate-user-state-drills` @ 955a71b. PR #78 merged to `main` at
  2026-12-23T22:27:02Z (gh) as 5199cfb, whose tree equals 955a71b, so this PR targets `main`.
- **Branch:** `build/m4c.6-runbooks-launch-checklist-reconciliations`, created 2026-12-23T22:30:01Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T22:30:01Z
- **Closed:** 2026-12-23T23:59:05Z
- **ci:** ci: pass #79@0ee08b9 (test 51466084540; images 51466084543; eval-replay 51466084550)

## Boundary read before the start

- `ci: pass #78@955a71b (eval-replay 51450910823; test 51450910933; images 51450910749)` (`ci-boundary.sh --ticket
  M4c.5b --stack`).
- External state: expected, `chain-merged(…,M4c.5a,M4c.5b)` under the pre-authorized `ext:merge-in-order`.
  `origin/main` @ 5199cfb.
- `pauseRequested: false`; no uncommitted pause. Harness: the ledger's `harness:` names this session; no switch.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No vendor console, billing export or
  VM is read; every check here is a file, a fake or a test database.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows this ticket closes:
- D-M1.7a-4 (H): the window runbook names the re-seed at 90 and the `es-admin window set` that restores the value.
- D-M4c.4b-4 (H): RB-1/RB-2 name `ES_GCP_PROJECT`, `ES_GCP_PROJECT_NUMBER`, `ES_GCP_ZONE`, `deployerLogin` and
  `/etc/es/deployer`; RB-10 answers step 8's `host_files`; a cancelled `ci` run on `main` is run again.
- D-M4c.5b-1 (H), its M4c.6 half: RB-5 writes `/etc/es/drill` before the data disk, `install.sh`, `es-stack` or
  `es-drill`; the first drill stays M4c.10's.

Rows read and left: D-M4a.1-4 names "M4c.6" as the ticket that builds §5.3.6's space migration, but this contract has no
such deliverable (its scope is runbooks, the checklist and their tests); a note on the row routes it back to the
operator. D-M4c.3b-2 and D-M4c.3a-2 (M4c.10's live rows), D-M4b.4-2 (H14's publish), D-M4c.3b-1 (the GCP rule's
half of `block-old`): owned elsewhere; RB-13 and RB-3 cite them.

The contract's "Clauses discharged here" (REQ-D2-06's and REQ-F3-07's checklist clauses, opened by M4c.1): M4c.1's run
ledger records that both are §11.1 late clauses and opened no kind-H row, so there is no row to flip; the PR names them.

## Requirements

Stamped: REQ-B2-23, REQ-C4-22, REQ-C4-29, REQ-D1-30, REQ-D1-31, REQ-D1-32, REQ-D1-33, REQ-D2-09, REQ-D2-11, REQ-D2-12,
REQ-E1-19, REQ-F1-23, REQ-F1-24, REQ-F3-04. Discharged (named): REQ-D2-06's and REQ-F3-07's checklist clauses.

1. `ops/runbook/RB-01.md` to `RB-13.md` and `RB-C6-1.md` (RB-12 kept, appended only), each Trigger, Steps, Verify;
   RB-8 the ladder with REQ-D2-08's metric; RB-9 12_D1 F15's record; RB-5 the cold path's budget move.
2. `ops/launch-checklist.md`: §9.13's table; every HP item mapped or marked; probe on both CAs; workspace and Voyage
   limits before and after the backfill; the live capper test; `probe_api_key`; the DMCA designation.
3. The documentation test and the checklist test.
4. The monthly LLM reconciliation and the monthly cost review, each with its operations-log record (home: ADR).
5. Configuration tests: `llm_month` ≤ the recorded workspace limit; a `voyage_month` raise needs an equal `llm_month`
   cut; `variable_month` and the cap never rise.
6. The vendor block proved end to end on M3.3's one setter.
7. The DMCA alert 60 days before the three-year expiry on a clock fixture.
8. The privacy text against §9.14; a block entry older than 30 days alerts.
9. RB-8's tabletop as a test; a local heap-rebuild measurement recorded in RB-8.

Close later (not deferrals): REQ-D1-33's after-backfill limits → M4c.7; REQ-C4-29's and REQ-D2-11's first records →
M4c.8.

## Acceptance criteria

- AC-1 documentation test (engineered). AC-2 checklist test (engineered). AC-3 tabletop 4.1 GB → 75 (engineered).
- AC-4 configuration tests (engineered). AC-5 vendor block life cycle, one writer (engineered).
- AC-6 DMCA boundary on a clock fixture (engineered). AC-7 privacy content check; block entry > 30 days alerts
  (engineered). AC-8 reconciliation and cost-review entries with records and thresholds; the ADR (engineered).
- AC-9 REQ-D2-06's checklist clause (engineered). AC-10 REQ-F3-07's checklist row (engineered).
- AC-11 universal (agentic).

## Plan

- Runbook format (owned, ADR-080): `# RB-<n> <title>`, a source line, then `## Trigger`, `## Steps` (numbered),
  `## Verify`, and `## Record` where a step writes the operations log. Commands named in a runbook are real: the test
  parses every `es-admin` and `es-edge` command line against the parsers.
- Launch checklist layout (owned): the HP table (item, what, row, blocks, status, done), the launch rows of §9.13, the
  budget row, a recorded-values table (planned value, value the operator records, when).
- Operations log home (owned, ADR-080): `docs/ops-log/<YYYY-MM>.md` in the repository, one file a month, records only
  (amounts, counts, times, ids); no address, account id or key.
- `es/ops/window_ladder.py` (step 3 and 4 of §10.2's ladder, integer arithmetic), run as `python -m
  es.ops.window_ladder [--hot-set-gb <x>]`; it prints and never applies. Changed during implementation: first an
  `es-admin window ladder` subcommand, reverted because ADR-075 decision 6 closes §8.12's command table (ADR-080
  decision 7).
- `es/ops/ledger_month.py`, `python -m es.ops.ledger_month [YYYY-MM]`: one UTC month of `spend_calls` and the month's
  budget rows, for RB-7's reconciliation and cost review and RB-4's check (ADR-080 decision 3).
- `es/config/quotas.py` `RATIFIED_BUDGETS` and `budget_rule_problems` (REQ-D1-33, REQ-D2-12, §10.5) over the loaded
  file, applied by a test, not by the loader (ADR-080 decision 6).
- `es/ops/ops_check.py`: the renewal rows alert on the lead day itself (`<=`), so "60 days before" alerts on day 60
  (ADR-080 decision 8; REQ-B2-23).
- `ops/vm/install.sh --mount-data` and the drill skip: found while writing RB-5. §9.10 attaches `es-drill-data` only
  after the external address is removed, and the install needs that address, so the full install cannot mount it
  (ADR-080 decision 9).
- Tests: `tests/unit/test_runbooks.py`, `tests/unit/test_launch_checklist.py`, `tests/unit/test_budget_rules.py`,
  `tests/unit/test_window_ladder.py`, `tests/db/test_window_ladder.py`, `tests/db/test_vendor_block_lifecycle.py`,
  `tests/db/test_ops_check.py` (the DMCA boundary), `tests/unit/test_edge_privacy.py`, `tests/db/test_ledger_month.py`,
  `tests/unit/test_vm_install.py` (the drill install).

## Test matrix

| AC | Test |
|---|---|
| AC-1 | `tests/unit/test_runbooks.py` |
| AC-2, AC-9, AC-10 | `tests/unit/test_launch_checklist.py` |
| AC-3 | `tests/unit/test_window_ladder.py`, `tests/db/test_window_ladder.py` |
| AC-4 | `tests/unit/test_budget_rules.py` |
| AC-5 | `tests/db/test_vendor_block_lifecycle.py` |
| AC-6 | `tests/db/test_ops_check.py::test_req_b2_23_*` |
| AC-7 | `tests/unit/test_edge_privacy.py` |
| AC-8 | `tests/unit/test_runbooks.py` (the two entries, their records and thresholds; the ADR); `tests/db/test_ledger_month.py` (the report they read) |
| deliverable 9 (measurement) | a scratch test on a fresh test server, not committed; its figures in RB-8 |
| RB-5's order (D-M4c.5b-1) | `tests/unit/test_runbooks.py`, `tests/unit/test_vm_install.py` |

## Progress

- 2026-12-23T22:30:01Z — branch created; orient, spec and anchors read.
- 2026-12-23T23:05:27Z — implementation and tests written: runbooks, checklist, ops log, ADR-080, the two modules, the budget rules,
  the renewal boundary, the drill install; unit and database tests of the new files green alone; the local rebuild
  measured (RB-8); DEFERRALS notes appended (D-M1.7a-4 and D-M4c.4b-4 DONE, D-M4c.5b-1 PARTIAL, D-M4a.1-4 routed);
  ADR index regenerated; `make lint` clean; `make pytest` started on a fresh server (port 55451); the fresh-context
  review started.
- 2026-12-23T23:41:39Z — review findings fixed (two review passes); D-M4c.6-1 to -3 opened; `make pytest` (second run),
  `make contract`, `make canary`, `make lint` green, the load-timing failures re-run alone; PR body written.

- At close: `check-build-memory.sh .` exit 1 on one violation only, `docs/build/LEDGER.md.drive-lock` (the drive loop's
  own lock directory, untracked); `--staged` exit 0.

## Gap table

Rebuilt from a fresh read of the contract (deliverables 1 to 9, ACs, out of scope, invariants, operating clauses).

| item | required | achieved | status | evidence |
|---|---|---|---|---|
| D1 runbooks RB-1 to RB-13, RB-C6-1; RB-8 ladder; RB-9 F15; RB-5 budget move | engineered | engineered | met | `ops/runbook/*.md`; `tests/unit/test_runbooks.py` (47) |
| D2 launch checklist (HP map, probe both CAs, limits before/after, capper, `probe_api_key`, DMCA) | engineered | engineered | met | `ops/launch-checklist.md` HP table, L-1 to L-8; `tests/unit/test_launch_checklist.py` |
| D3 documentation and checklist tests | engineered | engineered | met | the two test files |
| D4 reconciliation and cost review, records, ops-log home by ADR | engineered | engineered | met | RB-7 sections; `docs/ops-log/README.md`; ADR-080 decisions 3, 4; `es/ops/ledger_month.py`, `tests/db/test_ledger_month.py` |
| D5 configuration tests (D1-33, D2-12) | engineered | engineered | met | `es/config/quotas.py` `budget_rule_problems`; `tests/unit/test_budget_rules.py` |
| D6 vendor block end to end, one setter | engineered | engineered | met | `tests/db/test_vendor_block_lifecycle.py` (6) |
| D7 DMCA 60-day alert, clock fixture | engineered | engineered | met | `es/ops/ops_check.py` renewals; `tests/db/test_ops_check.py::test_req_b2_23_*` |
| D8 privacy text against §9.14; 30-day block alert | engineered | engineered | met (host half); the GCP rule's half met-engineered(D-M4c.3b-1) | `tests/unit/test_edge_privacy.py` (9); no privacy-text gap found, so nothing to report to the operator |
| D9 tabletop test; local rebuild measurement in RB-8 | engineered | engineered | met | `tests/unit/test_window_ladder.py`, `tests/db/test_window_ladder.py`; RB-8 "Local rebuild figure" |
| AC-1 documentation test | engineered | engineered | met | `test_runbooks.py` |
| AC-2 checklist test; H-blocks; Voyage opt-out refusal | engineered | engineered | met | `test_launch_checklist.py` |
| AC-3 tabletop 4.1 GB → 75 | engineered | engineered | met | both ladder tests; DB test sets 75 through `set_window` |
| AC-4 configuration tests | engineered | engineered | met | `test_budget_rules.py` (10) |
| AC-5 vendor block life cycle | engineered | engineered | met | `test_vendor_block_lifecycle.py`: both answers, one call, 503 for Ask and summary with no call, alert, ops row, month turn by the pacing job on a fake clock, operator clear audited, one writer by grep |
| AC-6 DMCA boundary | engineered | engineered | met | 61 days quiet, 60 alerting; mutation `<=`→`<` fails it |
| AC-7 privacy content; block > 30 days | engineered | engineered | met; GCP half met-engineered(D-M4c.3b-1) | `test_edge_privacy.py` |
| AC-8 reconciliation and cost-review entries, thresholds, ADR | engineered | engineered | met | `test_runbooks.py::test_rb_7_holds_*`, `::test_the_adr_names_the_operations_log_*` |
| AC-9 REQ-D2-06 checklist clause | engineered | engineered | met | checklist "Recorded values" + `test_llm_month_is_within_the_workspace_limit_the_checklist_records` |
| AC-10 REQ-F3-07 checklist row | engineered | engineered | met | "The budget row"; `test_the_budget_row_holds_the_configured_64_76_80_and_22` |
| AC-11 universal | agentic | agentic | met at close | this ledger; CI line recorded at close |
| Out of scope: no runbook run on the VM, no budget/threshold/window value changed, no legal text edited, no email | — | — | met | `git diff` touches no `config/quotas.toml`, `config/ops.toml`, `legal/`; the domain threshold kept at §9.11's `< 14` (review finding 7) |
| I-3 one vendor-block setter | — | — | met | the grep test |
| I-6, I-8, I-14 | — | — | met | runbook and ops-log content tests; public lint clean |
| Operating clauses (no merge, no `deploy.yml`, no paid call, no personal data, dates from `date -u`) | — | — | met | no gh merge or dispatch run; every date written from `date -u` |
| Size budget (≤ 1,500) | — | — | EXCEEDED, not split | about 2,300 changed lines without `docs/build`: about 750 runbook and checklist text, about 400 product and host, about 1,150 tests; one context sufficed (as M4c.4b, M4c.5a, M4c.5b) |

### Gaps found after the first implementation, and their closure

1. `es-admin window ladder` broke ADR-075 decision 6 → `python -m es.ops.window_ladder`.
2. RB-5's order could not work: `install.sh` mounted `es-data` before §9.10 lets it be attached → `--mount-data` and
   the drill skip (ADR-080 decision 9).
3. The DMCA row alerted a day late against REQ-B2-23 → `<=` for that row only.
4. Fresh-context review (14 findings; 13 fixed, one left): budget tests pinned committed values (fixed; REQ-F3-01's own
   pin routed as D-M4c.6-1); `psql` without `-d es` (fixed, tested); RB-4 left the restored disk off the snapshot
   schedule and did not unmount (fixed; IaC drift D-M4c.6-2); RB-5's real cold path was not executable (rewritten);
   RB-2 used the bad release's `migrate` (`compose@<sha>`); `llm_month` could rise (fixed, tested); the domain
   threshold moved without a requirement (reverted, tested); the drill VM lacked OS Login (fixed); RB-1 ran Pulumi on
   the VM (fixed); `ledger_month` keyed months by `settled_at` (now `created_at`, tested); RB-8 rebuilt with writers
   running (fixed); the recorded-value format (fixed); §9.13's drill re-ingest vs drill mode (D-M4c.6-3). Left:
   `--mount-data`'s test reads the script (it needs root and a device); the refusal paths run for real.
5. `mount_data` would add a second `/srv` line for a replaced disk → it replaces the old line.

## Evidence log

Local, on a fresh test server (`make testdb ES_TEST_DB_PORT=55451`, pgvector 0.8.7 on Postgres 18.7), Python 3.14.10,
bytecode cleared, at host load 60 to 260 (other sessions on the machine):

- `make lint`: clean (ruff, format, mypy over 758 files, the repository lints including `public`).
- `make pytest`, second run after the review's fixes: 6,111 passed, 4 skipped, 1 failed:
  `tests/db/test_synthetic_load.py::test_the_parallel_row_runs_the_legs_at_once_on_two_connections` (233 ms against
  180 at load about 200). The first run had failed two `tests/db/test_ask_stream.py` deadline tests in the same way
  (7.59 s against 7.0 s). All three files plus the serial leg `tests/pipeline/test_poller.py` then ran alone:
  87 passed. None of them touches this change.
- The files edited after the second run started (runbook text, `test_budget_rules.py`, `test_launch_checklist.py`,
  `test_runbooks.py`) ran alone afterwards: 66 passed.
- `make contract`: 455 passed; `shapes: ok`. `make canary`: 18 passed.
- Mutations: `<=` back to `<` on the DMCA row fails `test_req_b2_23_*`; removing `install.sh`'s drill guard fails
  `test_the_drill_vm_installs_without_es_data_and_mounts_it_once_attached`.
- Not run: `make eval-replay-measure`. No write path, ingest, search or registry load changed: the code changes are
  two new read-only modules, a function no loader calls, one comparison in the ops check, and `install.sh`.
- The local rebuild measurement (deliverable 9): 100,000 synthetic documents (seed 7), window 90 → 75, 5,000 purged in
  2.7 s; the hot set 354,951,168 bytes before, unchanged after the delete, 334,135,296 after `VACUUM FULL search_docs`
  (0.3 s), `VACUUM FULL search_text` (41.6 s) and `REINDEX TABLE documents` (1.2 s); arm64, 12 CPUs, 6 GB for
  Docker. The scratch test was deleted, not committed.
- A fresh-context review (two passes) found 14 issues; 13 fixed, one accepted (the `--mount-data` test reads the
  script). See the run ledger's gap table.

## Evidence report

The PR body, `docs/build/pr/M4c.6.md`, is the evidence report (written once, here and there).
