# Run ledger — M4c.5b (restore gate, user-state copies, `es-restore`, drill mode; local drills)

- **Spec:** `docs/tickets/65_M4c.5b__restore-gate-user-state-drills.md` (+ Part 03 §3.11.2, §3.11.3, §3.6.3, §3.5.2,
  §3.9.1, §3.2.4, §3.3, §3.14 REQ-C1-18, REQ-F2-12; Part 09 §9.1, §9.10, §9.13, §9.15 REQ-D1-22, REQ-D1-23; Part 02
  §2.12; Part 04 §4.15; Part 11 §11.4.5, §11.5.3)
- **Base:** chain tip `build/m4c.5a-safety-records` @ 8f2b652, the docs commit recording the operator's pause and
  resume. PR #77 merged to `main` at 2026-12-23T18:43:22Z as 6045346, before this run started, so this PR targets `main`.
- **Branch:** `build/m4c.5b-restore-gate-user-state-drills`, created 2026-12-23T19:12:28Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T19:12:28Z

## Boundary read before the start

- `ci: pass #77@7fcbdd2 (test 51407132797; eval-replay 51407132764; images 51407132791)` (`ci-boundary.sh --ticket
  M4c.5a --stack`).
- External state: expected, `chain-merged(…,M4c.4b,M4c.5a)` under the pre-authorized `ext:merge-in-order`.
  `origin/main` @ 6045346.
- `pauseRequested: false` (the operator's resume at 19:02:46Z, PHASE LOG 19:03:01Z); no uncommitted pause.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No bucket, token, VM or cloud call:
  the bucket is a directory in every test, and the host storage calls are tested over a fake session.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows this ticket closes:
- D-M4c.3b-5 (H): no `es-ops-check.timer` on the drill VM.
- D-M4c.4b-3 (H): the real user-state copy before `migrate` in `es-deploy` step 4, and the production `serving_gate`.
- D-M4c.5a-2 (H): the gate's step 4 applies M4c.5a's records, writer-made, with `set_policy(restore=True)`.

## Requirements

- REQ-A3-27, REQ-B2-32, REQ-C1-18, REQ-D1-22, REQ-D1-23 (its M4c.5 part), REQ-F2-12 (stamped).
- Deliverable 1: gate steps 2 to 5 in `migrate_and_gate`, with the parent clean-up, the foreign-key check, the
  older-schema refusal, the unreadable-bucket exit and the empty-database guard; step 4 applies M4c.5a's records and
  writes none.
- Deliverable 2: the hourly copy (`es-userstate-dump.timer`, the refusal, the copy number, the manifest last, the day's
  first in `daily/`), which is `es-deploy`'s step-4 hook.
- Deliverable 3: `es-restore` on the snapshot and cold paths.
- Deliverable 4: `ES_MODE=drill`: no vendor or webhook client, no storage write, no worker; no proxy, dump or
  ops-check timer.
- Deliverable 5: a local, timed drill harness for both paths that RB-5 reuses.
- Close later (not a deferral): REQ-D1-23's first drill record → M4c.10.

## Acceptance criteria

- AC-1 (fixture-verified): REQ-C1-18's drill and each further case of its acceptance, each its own test.
- AC-2 (fixture-verified): a removal after the backup is not served; a suppression after the backup is applied, and the
  retention cut, before serving (REQ-A3-27, REQ-B2-32).
- AC-3 (fixture-verified): both paths per REQ-D1-22 (rows match, monitors counted, a non-default `window_days`, the
  schema-skew manifest, a missing or mismatched dump passed over, `embedding_spaces` first cold); 17 tables dumped, not
  `schema_migrations`; a copy older than 2 h raises `userstate-age`.
- AC-4 (engineered): drill mode refuses every vendor and webhook call and every storage write, and starts no worker.
- AC-5 (fixture-verified): `es-deploy` makes the copy before `migrate` when migrations are pending; the
  `policy_config` writer lint passes.
- AC-6 (agentic, universal).

## Plan

- **The gate** (`es/ops/restore_gate.py`, called by `es/ops/migrate_and_gate.py` after the migrations and before the
  seed; `--migrate-only` stops after step 1): step 2 lists `safety/` and the manifests (an unreadable bucket →
  `StoreUnreadable`, exit 1), the guard and RB-4's refusal; step 3 closes the gate and ends every console session;
  step 4 applies each absent `seq`'s objects, checked against their writer's shape, with the writers' own steps and a
  recorder that saves nothing; step 5 raises the clock, deletes orphans, checks every foreign key, re-applies every
  active suppression, re-resolves every outlet, purges, runs the retention cut, rebuilds today's counters.
- **Serving:** the api answers 503 "gate closed" on every route but `/healthz` unless `serving_gate` is open.
- **The host tools** (`ops/vm/lib/es_host/userstate.py`, `drill.py`; `ops/vm/bin/es-userstate-dump`, `es-restore`,
  `es-drill`; `es-userstate-dump.service` and `.timer`): the copy and `es-restore` through the `db` container's
  `pg_dump`, `pg_restore` and `psql`; the bucket through `es_host.google`'s storage calls (create-only).
- **Drill mode:** `/etc/es/drill` on the host (unit conditions, `es-stack` starts `db` only and exports `ES_MODE=drill`);
  in the application a read-only store, `GuardedClient` refusing, the worker exiting 2.
- **Tests:** template clones for the gate and both paths; unit tests for the choice, drill mode and the storage calls;
  Compose for both drill paths, timed, and for `es-deploy` with the real copy.
- ADR-079 for the owned decisions.

## Test matrix

| AC | Tests |
|---|---|
| 1 | `tests/db/test_restore_gate.py::test_the_drill_serves_none_of_what_was_restricted_after_the_user_state_copy` (the drill of REQ-C1-18: the seven `op`s by their writers, 404, 401, the account and its counters gone, `ai_input` denied with summaries gone, the watermark, today's counters equal the ledger's, no `ops_journal` row of the gate's own); `::test_a_change_holds_after_the_restore_with_the_copy_taken_before_or_after_it` (9 changes × 2, `rights_class` tightening and a suspension included); `::test_a_blurb_switch_off_after_a_copy_holding_it_on_is_off_after_the_restore`; `::test_a_cap_record_of_100_over_a_stored_50_leaves_50`; `::test_two_objects_with_one_seq_are_both_applied`; `::test_a_lift_older_than_the_copy_is_not_undone_by_the_suppression_it_lifts`; `::test_a_start_without_es_restore_stays_closed` (503 on `/healthz`, `/v1` and `/`); `::test_a_session_ended_after_the_copy_stays_ended`; `::test_a_record_naming_a_column_the_schema_lacks_keeps_the_gate_closed`; `::test_a_record_uploaded_without_a_commit_is_applied`; `tests/db/test_userstate.py::test_a_copy_refuses_with_an_alert_while_the_data_is_older_than_its_newest_copy_or_restored` (the timer before `es-restore`); further gate cases: `::test_an_ordinary_start_applies_a_record_its_database_lacks_by_step_4_alone` (4), `::test_a_privacy_request_after_the_copy_erases_the_restored_rows_pointers`, `::test_a_ban_record_over_an_expired_stored_ban_replaces_it_whole`, `::test_an_unreadable_bucket_fails_migrate_and_writes_nothing`, `::test_an_object_that_is_not_a_writer_s_keeps_the_gate_closed` (5), `::test_an_object_older_than_the_read_window_is_passed_over`, `::test_a_foreign_key_the_load_broke_keeps_the_gate_closed` |
| 2 | the drill test above (the suppressed document 404; an aged document cut by retention before serving); `::test_a_change_holds_…[suppression-*]`, `[output purge-*]` |
| 3 | `tests/db/test_userstate.py`: `::test_a_copy_holds_the_17_tables_and_not_schema_migrations_and_its_manifest_comes_last`, `::test_the_snapshot_path_loads_the_copy_over_older_data_and_the_gate_finishes_it`, `::test_the_cold_path_loads_every_table_into_an_empty_database_embedding_spaces_first`, `::test_a_restore_loads_embedding_spaces_in_a_pass_of_its_own_first_on_the_cold_path_only`, `::test_under_the_schema_before_a_migration_the_copy_made_before_it_loads_and_the_gate_passes`, `::test_a_manifest_whose_dump_is_gone_or_does_not_match_is_passed_over` (2), `::test_a_copy_older_than_2_hours_raises_the_userstate_age_row`; `tests/unit/test_userstate.py::test_the_newest_manifest_at_or_below_the_schema_with_its_dump_is_chosen`, `::test_a_listed_copy_that_cannot_be_read_stops_es_restore_and_nothing_is_marked` (2); `tests/images/test_drill_compose.py` (both paths, timed, rows match); `tests/canary/test_canaries.py::test_the_user_state_copy_carries_no_body_canary_and_no_key` |
| 4 | `tests/unit/test_userstate.py::test_drill_mode_refuses_every_vendor_webhook_and_storage_write_and_starts_no_worker`, `::test_the_dump_and_ops_check_units_do_not_start_on_the_drill_vm`, `::test_the_dump_runs_hourly_at_ten_past_and_its_entry_refuses_on_the_drill_vm`, `::test_es_stack_starts_only_db_on_the_drill_vm_and_passes_the_mode_to_compose`, `::test_es_drill_runs_only_on_the_drill_vm`; `tests/unit/test_safety_store.py::test_the_process_store_comes_from_the_environment`; `tests/images/test_drill_compose.py::test_only_db_and_api_ran_in_drill_mode_and_nothing_was_written_to_the_bucket` |
| 5 | `tests/images/test_deploy_compose.py::test_a_first_release_is_applied_with_its_snapshot_and_host_files_matching`, `::test_a_release_failing_at_a_step_stops_there_and_the_old_release_still_serves_before_step_5[F4-4-migrate]`; `tests/unit/test_es_deploy.py`; `tests/unit/test_policy_lint.py`; `make lint-harness` (`policy-writer`) |
| 6 | this ledger, ADR-079, DEFERRALS, BUILD_INDEX and LEDGER at closeout |

## Progress

- 2026-12-23T19:12:28Z: Phase 0 done. The contract, the spec sections, the code anchors and DEFERRALS were read and
  the branch created.
- About 19:15Z to 20:05Z (from the files' times): the gate, the host tools and units, drill mode, the tests, ADR-079.
- 20:04Z: the drill Compose test passed on both paths (snapshot 18.9 s, cold 21.8 s). In the same run the deploy
  Compose test failed 8 of 13 tests and errored on 1. The image predated the last edit to `drill.py`, so
  `install.sh --check` reported a mismatch, and the later tests followed from the first. On a rebuilt image all 16
  passed.
- 20:10Z to 20:25Z: fresh-context review (§ Review), alongside the first full `make pytest`. That run failed 4 tests:
  - Two tests expected the template's code and drill mode's store as they were before this ticket; both were updated.
  - Two `ops_journal` retention tests failed on a stale bytecode cache. `es/worker/__pycache__/retention.cpython-314.pyc`
    held `14 * 24` under the source's own mtime and size, so Python never recompiled it. An earlier in-place edit
    must have restored the file's mtime. All `__pycache__` directories were removed, and both tests pass.
- 20:25Z to 20:55Z: the review's fixes, with tests (§ Review); mutation checks; ADR-079 brought up to them.
- About 21:00Z: `make eval-replay-measure` failed, on a defect this ticket caused. Evaluation's S1 builder calls
  `prepare` from inside a running event loop, and the gate's `asyncio.run` refused there. `make pytest` does not run
  the replay; the memory note names this trap.
  - **Fixed:** `migrate_and_gate._async` runs the gate's coroutine on a thread with its own loop when the caller has
    one (`tests/db/test_migrate.py::test_the_steps_run_for_a_caller_inside_an_event_loop`).
  - The replay then passed.
- 21:16Z: on the rebuilt image, the deploy Compose test's under-load case failed once, at load average about 30.
  Its two held requests (5 s and 15 s) both got 503 at 2.85 s. That is the gate read's 2 s budget: the route reads
  nothing from the database, but every route now reads the gate, and that one read stalled. The rerun of the module
  passed 10 of 10. This change created the exposure, so the read was hardened (ADR-079 decision 7):
  - every answer the database gives, `/healthz`'s reads included, now refreshes the gate's reading;
  - a read the database does not answer keeps the last answer for up to 10 s, then counts as closed.

  The tests are `tests/unit/test_healthz.py::test_a_read_the_database_does_not_answer_keeps_the_last_answer_up_to_its_bound`
  and `::test_a_healthz_reading_is_the_gate_s_answer_for_every_route`; a mutation of each fails.
- About 21:30Z onwards: the final runs on images rebuilt from the final tree (§ Evidence log).

## Gap table

| item (spec §) | required layer | achieved layer | status | evidence | note |
|---|---|---|---|---|---|
| D1 gate steps 2 to 5 in `migrate`, before the seed; `--migrate-only` stops after step 1 (§3.11.2) | fixture-verified | fixture-verified | met | `es/ops/restore_gate.py`, `es/ops/migrate_and_gate.py`; `tests/db/test_migrate.py` (the step table and lines) | |
| D1 step 2: RB-4's refusal; the guard; an unreadable bucket exits non-zero | fixture-verified | fixture-verified | met | `::test_a_start_without_es_restore_stays_closed`, the cold-path test's guard, `::test_an_unreadable_bucket_fails_migrate_and_writes_nothing` | |
| D1 step 3: closed, every console session ended | fixture-verified | fixture-verified | met | `::test_a_session_ended_after_the_copy_stays_ended` | |
| D1 step 4: absent `seq`s in order, `OVERRIDING SYSTEM VALUE`, every object of a `seq`, the identity raised; the applications write no record | fixture-verified | fixture-verified | met | `::test_two_objects_with_one_seq_are_both_applied`, the drill test's `ops_journal` equality, `::test_an_ordinary_start_applies_…` (4), `::test_a_record_uploaded_without_a_commit_is_applied` | |
| D1 the older-schema refusal and a record not a writer's (O2) | fixture-verified | fixture-verified | met | `::test_a_record_naming_a_column_the_schema_lacks_keeps_the_gate_closed`, `::test_an_object_that_is_not_a_writer_s_keeps_the_gate_closed` (5) | review finding 3 |
| D1 step 5: clock, orphans, every foreign key, suppressions, re-resolution, purge, retention cut, counters | fixture-verified | fixture-verified | met | the drill test; `::test_a_foreign_key_the_load_broke_keeps_the_gate_closed`; `test_userstate.py::test_under_the_schema_…` (the clock past the newest manifest's) | review finding 2 |
| D1 serving: 503 until open, `/healthz` reports it | fixture-verified | fixture-verified | met | `::test_a_start_without_es_restore_stays_closed`; `tests/unit/test_healthz.py::test_the_gate_is_read_once_…`; `tests/db/test_health_reads.py` | review finding 6 |
| D2 the hourly copy: refusal with `ops.alert`, copy number, 17 tables, manifest last, `daily/` | fixture-verified | fixture-verified | met | `test_userstate.py::test_a_copy_holds_…`, `::test_a_copy_refuses_…`; `tests/unit/test_userstate.py::test_the_dump_runs_hourly_at_ten_past_…` | live: D-M4c.5b-2 |
| D2 it is `es-deploy`'s step-4 hook | fixture-verified | fixture-verified | met | `tests/images/test_deploy_compose.py` (the copy just before `migrate`, its manifest in the bucket) | D-M4c.4b-3 DONE |
| D3 `es-restore`, snapshot and cold paths | fixture-verified | fixture-verified | met | AC-3's tests; `tests/images/test_drill_compose.py` | review findings 1, 5, 9 |
| D4 drill mode (REQ-D1-23, its M4c.5 part) | engineered | engineered | met | AC-4's tests | on the drill VM: D-M4c.5b-1 |
| D5 the local drill harness, both paths, timed | fixture-verified | fixture-verified | met | `es_host.drill`; `tests/images/test_drill_compose.py` (3); `tests/unit/test_userstate.py::test_the_drill_runs_its_steps_in_order_…`, `::test_a_failing_step_ends_the_drill_as_its_result` | first drill on a VM: M4c.10 |
| AC-1 | fixture-verified | fixture-verified | met | § Test matrix AC-1 | |
| AC-2 | fixture-verified | fixture-verified | met | § Test matrix AC-2 | |
| AC-3 | fixture-verified | fixture-verified | met | § Test matrix AC-3 | the age test reads the manifest's `time`; on the VM the row reads the object's creation time (M4c.3b's reader) |
| AC-4 | engineered | engineered | met | § Test matrix AC-4 | |
| AC-5 | fixture-verified | fixture-verified | met | § Test matrix AC-5 | |
| AC-6 the universal phase-gate AC | agentic | agentic | met | this ledger; ADR-079; DEFERRALS (3 DONE, 2 opened); BUILD_INDEX and LEDGER at closeout | |
| D-M4c.3b-5, D-M4c.4b-3, D-M4c.5a-2 | engineered / fixture-verified | as required | DONE | the rows' evidence | |
| Appendix G: the full user-state drill | fixture-verified | fixture-verified | met | both paths pass locally: about 17 to 22 s each, `db` 6 s, `migrate --migrate-only` 3 s, `es-restore` under 1 s, the gate 2 to 3 s, `/healthz` 5 to 7 s | at the drills' size only |
| Appendix G: the clock margin of §3.11.2 step 5 | — | assumed | kept | 1,000,000, as the spec assumes; the drills show the watermark does not fall | revisit at M4c.10 (ADR-079) |
| I-1 (no body text in `userstate/`) | engineered | engineered | met | `tests/canary/test_canaries.py::test_the_user_state_copy_carries_no_body_canary_and_no_key` | |
| I-8 (secrets) | engineered | engineered | met | the host token never in a message (`tests/unit/test_userstate.py::test_the_bucket_lists_every_page_…`); no row's values in a failed load's line (`::test_a_failed_load_reports_its_error_line_without_the_row`) | review finding 5 |
| I-12 (time: `es.clock`) | engineered | engineered | met | the copy and the drill take a `Clock`; the clock lint is clean | |
| I-15 (`policy_config` writers) | engineered | engineered | met | the `policy-writer` lint's `es-restore` entry is `ops/vm/lib/es_host/userstate.py`; lint clean | |
| Out of scope: RB-4/RB-5 text (M4c.6); the first VM drill (M4c.10); bucket and grants (M4c.1); token (M4c.3a) | — | — | met | none built | |
| Size budget (≤ 1,500) | — | — | EXCEEDED, not split | see § Deviations | |
| Operating clauses: no merge, no `deploy.yml` start, no cloud or paid call, no production mutation, no personal data, dates from `date -u` | — | — | met | every bucket a directory; names are invented (`p-es-backup`, `someone@example.test`) | |

## Deviations

1. **Size budget exceeded.** The diff against 8f2b652 is 2,860 changed lines outside `docs/`. 1,294 are product,
   host and CI code: the gate alone is 470 and the host tools about 430. 1,566 are tests: one per case of REQ-C1-18
   and REQ-D1-22, plus the review's additions. One context sufficed, and the ticket was not split.
2. **The deploy Compose test calls the hook's function, not the installed file.** It calls `es_host.userstate.main`
   in process, over the test database's container. On the host, `/opt/es/host/bin/es-userstate-dump` is a two-line
   wrapper around that function, and `tests/unit/test_vm_install.py` checks the wrapper's import.
3. **Two tests from earlier tickets changed their expectations:**
   - `tests/db/test_harness.py`: the template is now prepared by `restore_gate.py` as well.
   - `tests/unit/test_safety_store.py`: drill mode now builds a read-only bucket store that refuses writes, where it
     had no store.

## Review

A fresh-context subagent was given the contract, the spec sections, ADR-079 and the diff, but not the plan. It read
the code and ran only the unit tests. It found no high-severity defect, and confirmed that the gate's ordering and
re-run safety, the SQL composition, drill mode and the exit codes hold. Its findings and their dispositions:

1. **`es-restore` passed over a dump on any read error**, then recorded the newer copy number, losing that copy for
   good. **Fixed:** only a dump the listing lacks, or one whose SHA-256 differs, is passed over. A listed object or a
   manifest that cannot be read stops `es-restore` (`tests/unit/test_userstate.py::test_a_listed_copy_that_cannot_be_read_…`,
   2 cases).
2. **Step 5 raised the clock from the loaded copy's manifest**, where §3.11.2 names step 2's newest. **Fixed**,
   with an assertion in the schema-skew test; a mutation back to the old reading fails it.
3. **Malformed records escaped without closing the gate:** an `at` that is not a time, or an `image` that is not an
   object. **Fixed:** `_record` checks both and `_apply` catches `AttributeError` (3 more cases).
4. **Untested branches:**
   - the suspension's `ban`;
   - Q-73's pointer erase in step 4;
   - `_restrict_outlet`'s own re-resolution;
   - the summary checks, which passed anyway after a restore.

   **Added:** a suspension change (9 × 2 cases), an ordinary-start test (step 4 alone, 4 changes) and a privacy-request
   test. Removing the erase, the re-resolution or the suspension now fails tests (mutations M1 to M3).
5. **A failed load's last stderr line could carry a row** (psql's COPY CONTEXT) into the journal and the drill's
   record. **Fixed:** DETAIL and CONTEXT lines are dropped, and the line is cut before a quoted value
   (`::test_a_failed_load_reports_its_error_line_without_the_row`).
6. **Every request re-read the gate when the cache expired.** **Fixed:** one read refreshes it while the others wait
   for its answer (`tests/unit/test_healthz.py::test_the_gate_is_read_once_…`; a mutation without it fails).
7. **Docstrings and the ban upsert:**
   - The module docstring named `revoke_key`, which the gate does not call. **Fixed.**
   - `StoreUnreadable`'s "nothing was written" was not true for step 4's object reads. **Fixed.**
   - The ban upsert lacked §8.1's rule that an expired row is replaced whole. **Fixed**
     (`::test_a_ban_record_over_an_expired_stored_ban_replaces_it_whole`).
8. **Step 5's cost at production size is unmeasured.** **Recorded** as an ADR-079 consequence. It is first measured
   by M4c.10's drill; restricting the re-resolution would depart from §3.11.2.
9. **`es-restore` left the snapshot's `serving_gate` open.** **Fixed:** it writes `closed` in its own transaction, a
   backstop to the stopped stack (asserted in the snapshot-path test).
10. **The records were not yet written.** They are written at closeout (this ledger, DEFERRALS, BUILD_INDEX, LEDGER).

## Evidence log

All runs were local, on this branch's working tree. The test server is `make testdb ES_TEST_DB_PORT=55453`, started
fresh from the pin for this run. Other sessions kept the machine's load average between about 20 and 65.

- **`make lint`** (final, 2026-12-23T21:28Z):
  - ruff check and format clean (801 files);
  - mypy clean over 748 files;
  - `tests.lint` clean with every rule (`clock`, `config-readers`, `policy-writer`, `cloud-credentials` and `public`
    among them).
- **`make migrations worksheet-check docs lock-check`**: pass.
- **`make pytest`** (final, 2026-12-23T21:43Z to 21:55Z, 4 workers): 6,002 passed, 4 skipped, 0 failed; the serial
  leg 22 passed. Earlier full runs, before the last fixes:
  - 20:20Z: 4 failed (§ Progress: two expectations moved by this ticket, two from a stale bytecode cache).
  - 20:47Z: 5,998 passed, 1 failed. The failure was `tests/db/test_synthetic_load.py::test_the_parallel_row_runs_the_legs_at_once_on_two_connections`,
    a timing bound (188 ms against 180 ms at load about 25); the file passed alone (7 passed).
  - The serial leg (`tests/pipeline/test_poller.py`): 22 passed.
- **`make contract`**: 455 passed; `shapes: ok`. **`make canary`**: 18 passed,
  `test_the_user_state_copy_carries_no_body_canary_and_no_key` among them.
- **`make eval-replay-measure ES_TEST_DB_PORT=55453`**: the first run failed (§ Progress, about 21:00Z). After the
  fix: `eval-replay: PASS`, the step 181.5 s against its 360 s limit; GS-T mean nDCG@10 0.666416; GS-K MRR@10 0.995.
- **Targeted, after the review's fixes:** `tests/db/test_restore_gate.py` (41), `tests/db/test_userstate.py` (9),
  `tests/db/test_migrate.py` (21), `tests/db/test_health_reads.py` and `tests/db/test_safety_records.py`: all pass;
  `tests/unit/test_userstate.py` 19 passed; `tests/unit/test_healthz.py` 14 passed;
  `tests/unit/test_safety_store.py` and `tests/db/test_harness.py` pass.
- **Images rebuilt from the final tree** (`docker build` of `Dockerfile`; `docker/db/Dockerfile` unchanged since its
  build; stopped holder containers against image pruning). With `-m "compose or image"` and
  `ES_COMPOSE_LOG_DRIVER=local`, 21:28Z to 21:35Z, 26 of 27 passed:
  - `test_app_image.py` 7 passed.
  - `test_prod_compose.py` 4 passed: `migrate`, `api` and `worker` in production mode, the gate opened by `migrate`.
  - `test_drill_compose.py` 6 passed. The snapshot path took 13.9 s, the cold path 14.5 s. The steps were `db` 5.9 s,
    `migrate --migrate-only` 2.0 to 2.5 s, roles 0.1 s, `es-restore` 0.5 s, the gate 1.5 to 1.6 s, `api` 0.9 s and
    `/healthz` 3.0 s.
  - `test_deploy_compose.py` 9 of 10. The failing case, `test_a_release_under_load_holds_or_fails_requests_only_during_the_restart`,
    ran at load average 65. Both held requests reached the api about 9 s late, after the restart, so the 15 s one was
    never cut. This is the test's load sensitivity, which the memory note records from M4c.5a. The module's rerun at
    21:36Z to 21:41Z passed 10 of 10.
  - Earlier on this branch, before the serving fix: the deploy module failed the same case once, with a stalled gate
    read (§ Progress, 21:16Z), then passed 10 of 10.
- **Mutation pass**, each mutation restored from a copy; every one failed at least one test:
  1. step 4's Q-73 pointer erase dropped;
  2. `_restrict_outlet`'s re-resolution dropped;
  3. the suspension's `ban` dropped;
  4. step 5's clock from the loaded copy's manifest only;
  5. the gate read without single-flight;
  6. no kept answer on an unanswered read;
  7. `/healthz`'s reading not shared with the gate;
  8. `asyncio.run` alone in `migrate_and_gate._async`.

  One mutation earlier in the run failed no test: removing step 5's re-application of `purge_output`. Step 5's
  re-resolution already deletes every summary, so that code was removed (ADR-079, alternatives).
- **Not run:**
  - a live bucket, token or VM (D-M4c.5b-1, D-M4c.5b-2);
  - the first drill on the drill VM (M4c.10);
  - `nightly`'s compose job, which now runs `test_prod_compose.py` and `test_drill_compose.py`, and runs on `main`.
- **CI on 71b429d:** `ci: pass #78@71b429d (test 51447420206; images 51447420241; eval-replay 51447420218)`, read by
  `ci-boundary.sh --pr 78 --stack` at 2026-12-23T22:12Z. `eval-replay` took 3m16s and `images` 6m31s.

## Evidence report

- **ACs:** AC-1, AC-2, AC-3 and AC-5 met (fixture-verified); AC-4 met (engineered); AC-6 met (agentic), once the
  closeout below lands.
- **Requirements stamped:** REQ-A3-27, REQ-B2-32, REQ-C1-18, REQ-D1-22, REQ-D1-23 (its M4c.5 part) and REQ-F2-12.
  REQ-D1-23's first drill record closes at M4c.10.
- **Deferrals:**
  - closed: D-M4c.3b-5, D-M4c.4b-3 and D-M4c.5a-2;
  - opened: D-M4c.5b-1 (H, the drill VM's marker: M4c.6's RB-5 text, M4c.10) and D-M4c.5b-2 (V, the live copy and
    `es-restore`, M4c.10).
- **Appendix G:** the full user-state drill passed on both paths locally (about 14 to 22 s each). The clock margin
  stays at 1,000,000, as assumed.
- **Decision record:** ADR-079 (12 decisions).
- **Deviations:** § Deviations. The size budget was exceeded and the ticket was not split.
- **Layer:** fixture-verified. Live: fixture-only (directory buckets, a fake host session; no cloud call).
- **PR:** #78, base `main` (§ header).
- **ci:** pass #78@71b429d (test 51447420206; images 51447420241; eval-replay 51447420218).
- **External state at the close:** expected. `origin/main` @ 6045346 holds M4c.5a, and PR #78 is open. No bucket,
  token, VM or cloud call; no merge; no workflow started.
- **Outcome:** done. next → M4c.6.
- **Closed:** 2026-12-23T22:13:38Z
- **Validator:** `check-build-memory.sh . --staged` clean (35 changed protected lines judged). `check-build-memory.sh .` reports one violation, `docs/build/LEDGER.md.drive-lock`: the drive loop's own lock directory, untracked. Its 58 warnings are earlier records' (requirement-index notes, ledger budgets).
