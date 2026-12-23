# Run ledger — M4c.5a (safety records: the function, the store port, every restricting writer, `--mirror-later`)

- **Spec:** `docs/tickets/64_M4c.5a__safety-records.md` (+ Part 03 §3.11.1, §3.6.3, §3.5.2, §3.14 REQ-C1-17; Part 09
  §9.1 "Storage from containers", §9.7 Google row, §9.10 bucket paragraph; Part 02 §2.3, §2.8, §2.9; Part 08 §8.3,
  §8.4, §8.11, §8.12; Part 11 §11.4.5)
- **Base:** chain tip `build/m4c.4b-release-path-deploy-and-probe` @ 397b0e9 (PR #76; open at the boundary read, merged to
  `main` at 2026-12-23T16:43:44Z as e204c7b, so PR #77 targets `main`)
- **Branch:** `build/m4c.5a-safety-records`, created 2026-12-23T16:43:49Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T16:43:49Z

## Boundary read before the start

- `ci: pass #76@397b0e9 (test 51382760693; images 51382760698; eval-replay 51382760872)` (`ci-boundary.sh --ticket
  M4c.4b --stack --no-wait`, read 2026-12-23T16:42Z).
- External state: expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a,M4c.3a,M4c.3b,M4c.4a)` under the pre-authorized
  `ext:merge-in-order` (GATE DECISIONS line 132). `origin/main` @ ae0c517.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No bucket, token or cloud call: the
  Google store is tested over a mock transport behind its pin.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows this ticket closes:
- D-M4b.2-4 (H): a self-deletion's `delete_account` record with the function wired; the deletion test's expected set.
- D-M4b.4-4 (H): the safety records at M4b.4's call points (`suppress`, `purge_output`, `ban` for suspend and
  terminate) and `--mirror-later`'s upload-later path.
- D-M4c.3b-4 (H): the writer sets `mirrored_at` on upload; a `ban` row unmirrored under 5 minutes raises no alert.
- REQ-B2-27, REQ-D1-09's Google-client clause: the manifest's late-closing table names an M3.3 kind-H row
  (`D-M3.3-<n>`), but no such row exists in `DEFERRALS.md` (grep of `D-M3.3`, `B2-27`, `D1-09`, `googleapis`:
  none). The clause is discharged here all the same, by the inventory row (recorded under Deviations).

## Requirements

- REQ-C1-17 (stamped).
- Deliverable 1: the function and its store port (`put`, `list`, `get`; Cloud Storage through a host-pinned Google
  client on M1.5's pattern; a directory in tests and the local stack), §3.11.1's object naming, in the transaction of
  the change; a failed upload rolls it back; `--mirror-later` on the five commands of §8.12 and the suspension's
  behaviour, the worker retrying the upload.
- Deliverable 2: wired into every writer of REQ-C1-17's acceptance; loosening writes none.
- Deliverable 3: the Google client's row in M3.3's inventory test; `BODY` and `QUERY` canaries never reach it.

## Acceptance criteria

- AC-1 (engineered): one test per `op` and per writer — store failing: nothing changes, the command fails;
  `--mirror-later` (revocation, suppression, purge, `outlet flag`, restricting `policy set`) and a suspension commit,
  alert and are uploaded later; a lift, a cleared flag, the blurb switched on, a higher cap or `verbatim_guard_k`
  and a lower `window_days` write no record; an uploaded row holds no image.
- AC-2 (engineered): the Google client in the inventory with its host; body and query canaries never reach it.
- AC-3 (agentic, universal): verification green; tests fail if behaviour removed; ids stamped; deferrals; ADRs;
  BUILD_INDEX, LEDGER; operating clauses.

## Plan

- **The function and the port** (`es/shell/safety.py`): `SafetyJournal.save` inserts the `ops_journal` row (`op`,
  `table_name`, `pk`, `row_image`) in the caller's transaction, uploads `safety/<seq 12>-<8 hex>.json` (the canonical
  body: `op`, `table_name`, `pk`, `image`, `at`), sets `mirrored_at` and clears `row_image`. Three upload modes:
  `now` (a failure raises and the caller's transaction rolls back), `later` (`--mirror-later`: no attempt, an
  `ALERT safety-record-unsaved` line) and `try` (a suspension, Q-93: an attempt, and on failure the row stays and the
  alert). The store port `put`/`list`/`get`; `DirectoryStore` (create-only, an identical re-put a no-op) in tests and
  the local stack; the process store from `ES_SAFETY_DIR` or `ES_BACKUP_BUCKET`.
- **The Google client** (`es/vendors/google.py`): `GoogleStore` over `pinned_async_client(GOOGLE)` with the one host
  `storage.googleapis.com`, the `es-app@` token read from `/run/es/gcp/token` on every call, create-only uploads
  (`ifGenerationMatch=0`, a 412 is the object already there), the real-client rule (§11.4.5).
- **The writers:** `write_suppression` (`suppress`, every caller: `suppression apply`, the automatic ones, the
  registry's opt-out removal, `ai_off`), `ai-output purge` (`purge_output`), the revocation function (`revoke_key`),
  self-deletion (`delete_account`), `account suspend`/`terminate` (`ban`), `outlet flag … on` and a tightening
  registry load (`restrict_outlet`), a restricting `policy set` (`restrict_policy`); `--mirror-later` on the five
  commands of §8.12; the leak paths' 400/403 with the alert when the record fails (§8.4).
- **The worker:** a resident `mirror` loop every 60 s (`mirror_pending`: unmirrored rows with an image, `FOR UPDATE
  SKIP LOCKED`); retention deletes uploaded rows 13 days after the upload.
- **Production wiring:** `ES_BACKUP_BUCKET` (`<project>-es-backup`) in `release.env` and `compose.prod.yaml`; a tmpfs
  `ES_SAFETY_DIR` in the local `compose.yaml`.
- **Inventory:** the Google row in M3.3's client inventory and the egress pin sites; a canary test over the four
  record kinds the canary corpus can reach.
- ADR-078 for the owned decisions.

## Test matrix

| AC | Tests |
|---|---|
| 1 | `tests/db/test_safety_records.py`: `::test_with_the_store_failing_the_change_fails_and_nothing_changes` (13 writers: a tightening registry load, `outlet flag`, the blurb switched off, a lower cap, a lower `verbatim_guard_k`, `ai-output purge`, `suppression apply`, an automatic suppression, `key revoke`, a key in a URL, a key over plain HTTP, self-deletion, `account terminate`), `::test_mirror_later_commits_alerts_and_the_worker_uploads_it_later` (the five commands), `::test_a_suspension_commits_without_its_record_and_alerts_only_after_5_minutes`, `::test_a_suspension_with_the_store_working_uploads_at_once`, `::test_loosening_writes_no_record`, `::test_each_op_uploads_its_object_and_its_row_keeps_no_image` (the seven ops), `::test_the_worker_s_resident_loop_uploads_a_waiting_record`; `tests/unit/test_safety_store.py` (naming, the body, the directory store, the environment); `tests/db/test_retention.py::test_an_uploaded_safety_record_goes_13_days_after_its_upload_and_a_waiting_one_stays`; `tests/db/test_es_admin_commands.py::test_a_suppression_whose_safety_record_cannot_be_saved_exits_1_with_the_error_and_writes_nothing`; `tests/db/test_console_account.py::test_after_deletion_the_remaining_rows_age_out`; `tests/db/test_ops_check.py::test_a_safety_record_not_uploaded_alerts_at_once_or_a_suspension_after_5_minutes` (re-run) |
| 2 | `tests/unit/test_client_inventory.py::test_every_outbound_client_is_in_the_inventory`, `::test_each_client_is_pinned_to_its_one_host`; `tests/unit/test_egress.py` (the pin sites); `tests/unit/test_safety_store.py::test_the_google_store_puts_lists_and_gets_through_its_pin`, `::test_a_google_failure_names_its_class_and_never_the_token`, `::test_the_google_client_refuses_another_host_before_sending`, `::test_the_token_path_is_the_host_s_mount`; `tests/canary/test_canaries.py::test_safety_records_carry_no_canary` |
| 3 | this ledger, ADR-078, DEFERRALS, BUILD_INDEX and LEDGER at closeout |

## Progress

- 2026-12-23T16:43:49Z: Phase 0 done. The contract, the spec sections, the code anchors and DEFERRALS were read and
  the branch created.
- About 16:50Z to 17:02Z (from the files' times): the function, the store port and the Google client; every writer
  wired; the worker loop and the retention step; the compose and `release.env` wiring; the tests.
- 17:02Z: the first full `make pytest` failed 3 tests. The inventory and the egress pin sites lacked the Google client
  (fixed). The images-selection check found `test_safety_records.py` written mid-run (it passed when rerun). Also
  fixed:
  - `compose.prod.yaml` needs `ES_BACKUP_BUCKET` in the compose tests' environments;
  - the Dockerfile may not create `/var/lib/es` (a tmpfs volume is used instead).
- About 17:09Z to 17:16Z: fresh-context review (§ Review). 17:16Z to 17:24Z: its fixes, with tests, and ADR-078
  brought up to them (decisions 2, 5, 7, 8, 10).
- 17:24Z: final full runs started (§ Evidence log). DEFERRALS rows written: D-M4b.2-4, D-M4b.4-4 and D-M4c.3b-4 are
  DONE; D-M4c.5a-1 and D-M4c.5a-2 are opened.
- 17:48Z: commit 573e7a6 pushed and PR #77 opened. PR #76 had merged to `main` at 16:43:44Z, five seconds before
  this run started, so PR #77 was retargeted to `main`.
- 17:55Z: `ci-boundary.sh` read `eval-replay` failing (run 51398835237), a defect this ticket caused. The replay's
  suppression invariant calls `apply_suppression`, and the `es_eval` process had no store ("neither ES_SAFETY_DIR nor
  ES_BACKUP_BUCKET is set"), so the record failed and rolled the suppression back. `make pytest` does not run the
  replay.
  - **Fixed:** `es_eval.cli.main` saves its records to a scratch directory for the command's life (ADR-078
    decision 11), and `tests/unit/test_eval_commands.py::test_an_eval_command_saves_its_safety_records_in_a_scratch_directory`
    covers it.
  - `make eval-replay-measure` then passed locally.
  - `test` and `images` passed on 573e7a6.

## Gap table

| item (spec §) | required layer | achieved layer | status | evidence | note |
|---|---|---|---|---|---|
| D1 the function in the change's transaction: insert, upload, `mirrored_at` set, image cleared (§3.11.1; REQ-C1-17) | engineered | engineered | met | `es/shell/safety.py` `SafetyJournal.save`; `tests/db/test_safety_records.py::test_each_op_uploads_its_object_and_its_row_keeps_no_image` | |
| D1 the store port `put`/`list`/`get`: a directory in tests and the local stack, Cloud Storage in production | engineered | engineered | met | `DirectoryStore` (create-only); `es/vendors/google.py`; `tests/unit/test_safety_store.py` (15); `tests/unit/test_compose.py::test_the_safety_store_is_the_bucket_in_prod_and_a_directory_locally` | live bucket: D-M4c.5a-1 (M4c.10) |
| D1 object naming `safety/<seq 12>-<8 hex>.json`, holding op, table_name, pk, image, time | engineered | engineered | met | `tests/unit/test_safety_store.py::test_the_object_is_named_by_seq_and_the_content_hash`, `::test_the_body_is_canonical_and_holds_the_five_members`; the name checked against each uploaded body in `test_each_op_…` | |
| D1 a failed upload rolls the change back and the command reports it | engineered | engineered | met | `::test_with_the_store_failing_the_change_fails_and_nothing_changes` (13 writers, a snapshot of 12 tables); `tests/db/test_es_admin_commands.py::test_a_suppression_whose_safety_record_cannot_be_saved_exits_1_with_the_error_and_writes_nothing` | |
| D1 `--mirror-later` on the five commands of §8.12 and the suspension: commit, alert, uploaded later by the worker | engineered | engineered | met | `::test_mirror_later_commits_alerts_and_the_worker_uploads_it_later` (5), `::test_a_suspension_commits_without_its_record_and_alerts_only_after_5_minutes`, `::test_a_suspension_with_the_store_working_uploads_at_once`, `::test_the_worker_s_resident_loop_uploads_a_waiting_record`, `::test_a_failed_upload_ends_the_worker_s_pass` | `policy set --mirror-later` is new; `key revoke`'s flag now reaches the function |
| D1 the alerts (§8.4 "rolls back and alerts"; §3.11.1 "an alert stands until it is done") | engineered | engineered | met | `::test_a_failed_upload_alerts_at_once_except_a_suspension_s`; the ops check's row, re-run | review finding 2-3 |
| D2 every writer of REQ-C1-17's acceptance wired | engineered | engineered | met | the 13 writers above; the console, report-form and secret-scanning revocations through `revoke_key` (their failing-save cases in `test_console_account.py`, `test_report_leak.py`, `test_secret_scanning.py`) | `suppress` is saved in `write_suppression`, so every automatic suppression writes it (ADR-078 decision 3) |
| D2 loosening writes none: a lift, a cleared flag, the blurb switched on, a higher cap or `verbatim_guard_k`, a lower `window_days`, an unsuspension; the gate's write | engineered | engineered | met | `::test_loosening_writes_no_record`, `::test_the_restore_gate_s_policy_write_saves_no_record` | |
| D2 an uploaded row holds no image | engineered | engineered | met | `test_each_op_…` (`row_image IS NOT NULL OR mirrored_at IS NULL` counts 0) | |
| D3 the Google client in M3.3's inventory with its host (REQ-B2-27, REQ-D1-09, late clause) | engineered | engineered | met | `tests/unit/test_client_inventory.py` (`es/vendors/google.py` → `storage.googleapis.com`), `tests/unit/test_egress.py`, `::test_the_google_client_refuses_another_host_before_sending` | no `D-M3.3-<n>` row exists to flip (§ Deviations) |
| D3 body and query canaries never reach it | engineered | engineered | met | `tests/canary/test_canaries.py::test_safety_records_carry_no_canary` (the objects and the `ops_journal` rows of four record kinds over the canary corpus, a URL leak carrying QUERY) | |
| AC-1 | engineered | engineered | met | § Test matrix AC-1 | |
| AC-2 | engineered | engineered | met | § Test matrix AC-2 | |
| AC-3 the universal phase-gate AC | agentic | agentic | met | this ledger; ADR-078; DEFERRALS (3 DONE, 2 opened); BUILD_INDEX and LEDGER at closeout | |
| D-M4b.2-4, D-M4b.4-4, D-M4c.3b-4 | engineered | engineered | DONE | the rows' evidence | |
| Retention of uploaded rows at 13 days (§3.11.1 "Kept") | engineered | engineered | met | `tests/db/test_retention.py::test_an_uploaded_safety_record_goes_13_days_after_its_upload_and_a_waiting_one_stays`, `::test_the_steps_run_in_section_3_6_1s_order` | |
| I-1 (no body text in `safety/`) | engineered | engineered | met | the canary test; images hold ids, flags, reasons and values only (ADR-078 decision 2) | |
| I-8 (secrets) | engineered | engineered | met | the token read from its file on each call, never in an error or log (`::test_a_google_failure_names_its_class_and_never_the_token`); no key in an alert line (`::test_a_failed_upload_alerts_…`) | |
| I-12 (time) | engineered | engineered | met | a record's time is the row's `at` (the database clock); no `datetime.now` added; the clock lint is clean | |
| I-15 (the blurb switch keeps its audited command; the record is written inside it) | engineered | engineered | met | `set_policy` saves `restrict_policy` in its transaction; `policy-writer` and `blurb-default` lints clean | |
| I-16 (host-pinned Google client) | engineered | engineered | met | `GOOGLE = HostPin.https("google", [STORAGE_HOST])`, `follow_redirects=False`; the inventory and egress tests | |
| Out of scope: gate steps 2-5, user-state copies, `es-restore`, drills (M4c.5b); bucket and grants (M4c.1); the token (M4c.3a); the ops-check rows (M4c.3b) | — | — | met | none built; the gate's use of the records is D-M4c.5a-2 | |
| Size budget (≤ 1,100) | — | — | EXCEEDED, not split | about 1,460 changed lines without `docs/`: about 690 product, compose and host, about 770 tests; one context sufficed | |
| Operating clauses: no merge, no `deploy.yml` start, no cloud or paid call, no production mutation, no personal data, dates from `date -u` | — | — | met | the Google store tested over a mock transport only; names are invented (`p-es-backup`, `synthetic-token`) | |

## Deviations

1. **No `D-M3.3-<n>` row.** The manifest's late-closing table says M3.3 opened a kind-H row for the Google client;
   `DEFERRALS.md` holds none. The clause is discharged by the inventory row and the canary test all the same, and the
   PR names it.
2. **The store is read from the environment in `es.shell.safety`**, not through `es.config.settings.Settings`: the
   automatic suppressions sit several calls below any entry point that holds a `Settings` (ADR-078 decision 1, its
   first alternative). The `config-readers` lint is clean.
3. **§8.4's leak path:** a URL or plain-HTTP key whose revocation's record fails still gets its 400 or 403, claiming no
   revocation. Before this ticket only a database error took that path, and a record's error would have reached the
   caller as a 500 (ADR-078 decision 8).
4. **Size budget exceeded** (above), mostly by tests: one case per writer and `op`, as AC-1 asks.

## Review

A fresh-context subagent was given the contract, the spec sections, ADR-078 and the diff, but not the plan. It read
the code and ran no database suite. Its findings and their dispositions:

1. **Bug: a validation after an upload.** `ai-output purge --ai-off --request X` uploaded `purge_output` before the
   suppression's citation check could refuse, leaving an object the next start would apply. **Fixed:** the
   suppression is written first (`::test_a_refused_purge_with_ai_off_leaves_no_object`). Its wider point stands as
   ADR-078 decision 10 and a consequence: a writer with several records uploads them in turn, so a later failure can
   leave earlier objects. That is the §3.11.1 case of a commit failing after its upload, which errs on the safe side.
2. **Spec gap: a `NOW` failure raised no alert** (§8.4 "rolls back and alerts"). **Fixed:** the function writes the
   `ALERT` line before re-raising. The leak path's own `ALERT` line became a plain error line, so it no longer
   alerts twice.
3. **A suspension alerted at once**, which defeated the ops check's 5 minutes. **Fixed:** it writes a warning, not an
   `ALERT` line (`::test_a_failed_upload_alerts_at_once_except_a_suspension_s`).
4. **The ban image was not "the row"** (`banned_at` was missing). **Fixed:** `to_jsonb` of the row
   (`es.shell.deletion.save_ban_record`; `::test_a_ban_record_s_image_is_the_row`).
5. **A failing bucket kept the worker's pass and its locks** for 100 timeouts. **Fixed:** the first failure ends the
   pass (`::test_a_failed_upload_ends_the_worker_s_pass`).
6. **`ES_SAFETY_DIR` would win in production.** Refusing it in production mode would break the local stack, which
   runs in that mode. **Instead:** a test that `compose.prod.yaml` sets the bucket and never the directory.
7. **A malformed Google list raised raw errors.** **Fixed:** `SafetyStoreError("google list: malformed")`
   (`::test_a_malformed_list_is_a_store_error`, 4 cases).
8. **Tests:**
   - The restore path had no test. **Added.**
   - The failing-writer cases accept exit 1 from any error. **Kept:** the table snapshot and the empty bucket fail if
     a save is removed, and the es-admin message is asserted in
     `test_a_suppression_whose_safety_record_cannot_be_saved_…`.

It found nothing serious in:
- the rollback of each writer and the suspension's savepoint;
- the same bytes on a retry;
- writer coverage and `--mirror-later` on the five commands;
- I-1, I-8 and I-16, and the retention step.

## Evidence log

All runs were local, on this branch's working tree. The test server is `make testdb ES_TEST_DB_PORT=55447`, started
fresh from the pin. Other sessions kept the machine's load average between about 45 and 180.

- **`make lint`** (final, 2026-12-23T17:24Z):
  - ruff check and format clean;
  - mypy clean over 740 files;
  - `tests.lint` clean with every rule (`config-readers`, `clock`, `policy-writer`, `blurb-default`, `cloud-credentials`
    and `public` among them).
- **`make pytest`** (2026-12-23T17:24Z to 17:35Z, 4 workers): 5,926 passed, 4 skipped, 0 failed; the serial leg 22
  passed. The first full run (17:02Z) failed 3 tests (§ Progress). A second was stopped at its 10-minute background
  limit before the review's fixes, and is not counted.
- **`make contract`**: 455 passed; `shapes: ok`.
- **`make canary`**: 17 passed, `test_safety_records_carry_no_canary` among them.
- **Targeted, after the review's fixes:**
  - `tests/db/test_safety_records.py` with the console, report-form, secret-scanning, takedown, es-admin, ops-check
    and retention files: 225 passed;
  - `tests/unit/test_safety_store.py`: 15 passed;
  - `tests/unit/test_compose.py`: the new safety-store test passed.
- **Images rebuilt from the final tree** (`docker build` of `Dockerfile` and `docker/db/Dockerfile`, with stopped
  holder containers against the image pruning):
  - `-m image tests/images/test_app_image.py`: 7 passed.
  - `-m compose`, `ES_COMPOSE_LOG_DRIVER=local`: `test_prod_compose.py` 4 passed, so `migrate`, `api` and `worker`
    start in production mode with `ES_BACKUP_BUCKET` set and no token. `test_edge_compose.py`: 28 passed (378 s).
- **Mutation pass**, 8 mutations, each restored from a copy. Every one failed at least one test:
  1. a `NOW` failure swallowed;
  2. the image kept on upload;
  3. retention at 14 days;
  4. `continue` for `break` in the worker's pass;
  5. `ifGenerationMatch` 1;
  6. the restore path saving a record;
  7. `banned_at` dropped from the ban image;
  8. the leak path no longer catching `SafetyRecordError`.
- **After CI's `eval-replay` failure** (§ Progress, 17:55Z):
  - `make eval-replay-measure ES_TEST_DB_PORT=55447`: `eval-replay: PASS`, the step taking 339.4 s against its
    360 s limit under this machine's load; GS-T mean nDCG@10 0.666416, GS-K MRR@10 0.995.
  - `tests/unit/test_eval_commands.py` and `test_eval_isolation.py`: 36 passed.
  - `make lint`: clean.
- **`-m compose tests/images/test_deploy_compose.py`** (`es-deploy`, whose `release.env` now names the bucket), on the
  same images:
  - The first run failed 1 of 10: `test_a_release_under_load_holds_or_fails_requests_only_during_the_restart`. Its
    "slow" requests had ended about 0.3 s before the db restart opened, while the machine's load average was about
    60 to 100.
  - The second run passed 10 of 10 (339.6 s, load average about 40).
  - That flow writes no safety record. This is the test's load sensitivity, not a defect.
- **CI on 66d4a7e:** `ci: pass #77@66d4a7e (images 51403038713; eval-replay 51403038566; test 51403038600)`, read by
  `ci-boundary.sh --pr 77 --stack` at about 18:20Z. On 573e7a6, `test` and `images` had passed and `eval-replay`
  failed (§ Progress).
- **Not run:** a live bucket or token (D-M4c.5a-1). `nightly`'s weekly `edge` job runs on `main` only
  (D-M4c.4a-1).

## Evidence report

- **ACs:**
  - AC-1 met (engineered);
  - AC-2 met (engineered);
  - AC-3 met (agentic), once the closeout below lands.
- **Requirement:** REQ-C1-17 is stamped.
- **Clauses discharged:** REQ-B2-27 and REQ-D1-09's Google-client clause (no kind-H row to flip).
- **Deferrals:**
  - closed: D-M4b.2-4, D-M4b.4-4 and D-M4c.3b-4;
  - opened: D-M4c.5a-1 (V, the live bucket, M4c.10) and D-M4c.5a-2 (H, the gate's use of the records, M4c.5b).
- **Decision record:** ADR-078 (11 decisions).
- **Deviations:** § Deviations; the size budget was exceeded and the ticket was not split.
- **Layer:** engineered. Live: fixture-only (directory and mock-transport stores; no cloud call).
- **PR:** #77, base `main` (§ header).
- **ci:** pass #77@66d4a7e (images 51403038713; eval-replay 51403038566; test 51403038600).
- **External state at the close:** expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a,M4c.3a,M4c.3b,M4c.4a,M4c.4b)`
  under `ext:merge-in-order`. No bucket, token or cloud call; no merge; no workflow started.
- **Outcome:** done. next → M4c.5b.
- **Closed:** 2026-12-23T18:27:17Z
- **Validator:** `check-build-memory.sh . --staged` clean (27 changed protected lines judged). `check-build-memory.sh .` reports one violation, `docs/build/LEDGER.md.drive-lock`: the drive loop's own lock directory, untracked. Its 58 warnings are earlier records' (requirement-index notes, ledger budgets).
