# M4c.5a: safety records — the function, the store port, every restricting writer, `--mirror-later`

Implements `docs/tickets/64_M4c.5a__safety-records.md`. Spec: Part 03 §3.11.1 (with §3.5.2, §3.6.3, §3.14
REQ-C1-17); Part 02 §2.3, §2.8, §2.9; Part 08 §8.3, §8.4, §8.11, §8.12; Part 09 §9.1 "Storage from containers",
§9.7, §9.10; Part 11 §11.4.5. Decision record: ADR-078. Base: `main`, which holds the chain tip
`build/m4c.4b-release-path-deploy-and-probe` @ 397b0e9 (PR #76, merged to `main` as e204c7b).

**Requirement ids:** REQ-C1-17.

**Clauses discharged here** (named, not stamped): REQ-B2-27 and REQ-D1-09's Google-client clause (the manifest's
late-closing table): the Google client is in M3.3's inventory test with its one host, and the body and query canaries
never reach it. The table names an M3.3 kind-H row for it, but `DEFERRALS.md` has none, so there is no row to flip
(run ledger § Deviations). DEFERRALS rows closed: D-M4b.2-4, D-M4b.4-4, D-M4c.3b-4.

**Close later:** the store against the live bucket (D-M4c.5a-1, M4c.10); the restore gate applying these records
(D-M4c.5a-2, M4c.5b).

**Nothing here calls a cloud.** Tests use a directory store and the Google client over a mock transport behind its
pin. The real-client rule refuses the Google client when `ES_MODE` is `test` or `drill`.

## Summary

- **The function** (`es/shell/safety.py`, `SafetyJournal.save`). Inside the change's own transaction it:
  1. inserts the `ops_journal` row;
  2. uploads `safety/<seq, 12 digits>-<8 hex of the body's SHA-256>.json`, whose canonical JSON body holds `op`,
     `table_name`, `pk`, the image and the row's time;
  3. sets `mirrored_at` and clears `row_image`.
- **Upload modes:**
  - **Default:** a failed upload writes the `safety-record-unsaved` `ALERT` line and raises, so the change rolls back
    and the command or request reports it.
  - **`--mirror-later`:** commits with the image, writes the `ALERT` line, and does not try the upload.
  - **A suspension (Q-93):** tries the upload; if it fails, the suspension commits with the image and no `ALERT`
    line, so the ops check alerts after its 5 minutes.
- **The store port** (`put`, `list`, `get`).
  - `DirectoryStore`, create-only, for tests and the local stack (`ES_SAFETY_DIR`, a tmpfs volume in `compose.yaml`).
  - `es/vendors/google.py`'s `GoogleStore` in production. It is pinned to `storage.googleapis.com` and uses the JSON
    API with `ifGenerationMatch=0`, so it never overwrites; a 412 means the object is already there. It reads the
    `es-app@` token from `/run/es/gcp/token` on every call.
  - The bucket is `ES_BACKUP_BUCKET`. `es-deploy` writes it into `release.env` as `<project>-es-backup`, and
    `compose.prod.yaml` requires it.
- **Every restricting writer saves its record:**
  - `suppress`: in `write_suppression`, so `suppression apply`, the automatic suppressions, the registry's opt-outs
    and `ai-output purge --ai-off` all write it;
  - `purge_output`: `ai-output purge`;
  - `revoke_key`: every revocation path of §8.3 and §8.4;
  - `delete_account` and `ban`: self-deletion and `account terminate`, where the ban record's image is the
    `banned_identities` row;
  - `ban`: `account suspend`;
  - `restrict_outlet`: `outlet flag … on` and each outlet a registry load tightens;
  - `restrict_policy`: the blurb switch-off, a lower `blurb_cap_chars` or a lower `verbatim_guard_k`.
- **No record is written for loosening changes or for the restore gate's `set_policy(restore=True)`.**
- **`--mirror-later`** works on `key revoke`, `suppression apply`, `ai-output purge`, `outlet flag` and `policy set`.
  `policy set`'s flag is new, and `key revoke`'s now reaches the function.
- **The retry:** a resident worker loop every 60 s (`mirror_pending`). It locks waiting rows with `SKIP LOCKED` and
  uploads them oldest first; the first failure ends the pass.
- **Retention:** uploaded rows are deleted 13 days after their upload.
- **Evaluation** (`es_eval.cli.main`) saves its records to a scratch directory for the command's life, so the
  replay's injected suppressions are recorded and committed and never reach the bucket. CI's first `eval-replay` run
  on this PR caught the missing store.
- **§8.4's leak paths:** a URL or plain-HTTP key whose revocation's record fails still gets its 400 or 403, and
  claims no revocation.

## Acceptance criteria → evidence

| AC | Layer | Evidence |
|---|---|---|
| AC-1: one test per `op` and writer; store failing → nothing changes, the command fails; `--mirror-later` ×5 and a suspension commit, alert and are uploaded later; loosening writes none; an uploaded row holds no image | engineered | `tests/db/test_safety_records.py`:<br>• `::test_with_the_store_failing_the_change_fails_and_nothing_changes` (13 writers)<br>• `::test_mirror_later_commits_alerts_and_the_worker_uploads_it_later` (5)<br>• `::test_a_suspension_commits_without_its_record_and_alerts_only_after_5_minutes`<br>• `::test_a_failed_upload_alerts_at_once_except_a_suspension_s`<br>• `::test_loosening_writes_no_record`<br>• `::test_the_restore_gate_s_policy_write_saves_no_record`<br>• `::test_each_op_uploads_its_object_and_its_row_keeps_no_image`<br>• `::test_the_worker_s_resident_loop_uploads_a_waiting_record`<br>• `::test_a_failed_upload_ends_the_worker_s_pass`<br>• `::test_a_refused_purge_with_ai_off_leaves_no_object`<br>• `::test_a_ban_record_s_image_is_the_row`<br>Also `tests/unit/test_safety_store.py` and `tests/db/test_retention.py::test_an_uploaded_safety_record_goes_13_days_after_its_upload_and_a_waiting_one_stays` |
| AC-2: the Google client in the inventory with its host; body and query canaries never reach it | engineered | • `tests/unit/test_client_inventory.py`<br>• `tests/unit/test_egress.py`<br>• `tests/unit/test_safety_store.py::test_the_google_client_refuses_another_host_before_sending`<br>• `tests/canary/test_canaries.py::test_safety_records_carry_no_canary` |
| AC-3: the universal phase-gate AC | agentic | `docs/build/runs/M4c.5a.md` (gap table, review, evidence); ADR-078; DEFERRALS; BUILD_INDEX and LEDGER at closeout |

## Review

A fresh-context review found seven issues, and all were dispositioned (run ledger § Review):
- A validation ran after an upload. Fixed by reordering, and recorded as ADR-078 decision 10.
- A rolled-back change raised no alert. Fixed.
- A suspension alerted at once, before its 5-minute grace. Fixed.
- The ban image was not the full row. Fixed.
- A failing bucket held the worker's pass for 100 timeouts. Fixed.
- A malformed Google list raised raw errors. Fixed.
- `ES_SAFETY_DIR` would take precedence over the bucket in production. Not refused in code, because the local stack
  runs in production mode; a Compose test now checks that production never sets it.

## Size

About 1,460 changed lines outside `docs/`, against the 1,100 budget. About 690 are product, compose and host code;
about 770 are tests, one case per writer and `op` as AC-1 asks. The ticket was not split, because one context
sufficed.

## Verification

- `make lint`: clean (ruff, format, mypy over 740 files, `tests.lint` with every rule).
- `make pytest`: 5,926 passed, 4 skipped, 0 failed; the serial leg 22 passed.
- `make contract`: 455 passed; `make canary`: 17 passed; `make eval-replay-measure`: PASS.
- On images rebuilt from the final tree:
  - `-m image tests/images/test_app_image.py`: 7 passed;
  - `-m compose` with the `local` driver: `test_prod_compose` 4 passed, `test_edge_compose` 28 passed.
- A mutation pass of eight changes; every one failed at least one test.
- CI: read at the boundary and recorded in `docs/build/runs/M4c.5a.md` § Evidence report.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
