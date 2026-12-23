# M4c.5b: the restore gate, user-state copies, `es-restore`, drill mode; local drills

Implements `docs/tickets/65_M4c.5b__restore-gate-user-state-drills.md`. Spec: Part 03 §3.11.2 and §3.11.3 (with
§3.6.3, §3.5.2, §3.9.1, §3.2.4, §3.3, §3.14); Part 09 §9.1, §9.10, §9.13, §9.15; Part 02 §2.12; Part 04 §4.15; Part 11
§11.4.5, §11.5.3. Decision record: ADR-079. Base: `main`, which holds M4c.5a (PR #77, merged as 6045346). This branch
also carries 8f2b652, the docs commit recording the operator's pause and resume.

**Requirement ids:** REQ-A3-27, REQ-B2-32, REQ-C1-18, REQ-D1-22, REQ-D1-23 (its M4c.5 part: the configuration test),
REQ-F2-12.

**DEFERRALS rows closed:** D-M4c.3b-5, D-M4c.4b-3, D-M4c.5a-2.

**Opened:**
- D-M4c.5b-1 (H): RB-5 marks the drill VM before anything starts (M4c.6, M4c.10).
- D-M4c.5b-2 (V): the copy and `es-restore` against the live bucket (M4c.10).

**Close later:** REQ-D1-23's first drill record (M4c.10).

**Nothing here calls a cloud or touches production.** Every bucket is a directory, and the host storage calls are
tested over a fake session.

## Summary

- **The gate** (`es/ops/restore_gate.py`) runs in `migrate` on every start, after the migrations and before the seed.
  `--migrate-only` stops after step 1.
  - **Step 2** lists `safety/` and the manifests. If the bucket cannot be read, `migrate` exits 1. Data older than its
    newest copy with no restore recorded closes the gate and names RB-4. An empty database with a copy present is
    refused (the cold path not followed).
  - **Step 3** (restored) closes the gate and ends every console session.
  - **Step 4** applies each absent `seq`'s objects, using the writers' own steps and a recorder that saves nothing. An
    object that is not a writer's fails the gate: its name, hash, `op`, shape or columns are wrong, or it is a lift or
    a loosening. So does one the schema refuses.
  - **Step 5** (restored):
    - raises the clock past the newest manifest's value plus the margin;
    - deletes orphans and checks every foreign key;
    - re-applies every active suppression and re-resolves every outlet's documents, then purges what they remove;
    - runs the retention cut and rebuilds today's counters;
    - clears `restored`.
- **Serving:** every route but `/healthz` answers 503 "gate closed" unless `serving_gate` is open.
  - Every answer the database gives, `/healthz`'s included, is kept 1 s, and one request refreshes it at a time.
  - A read the database does not answer keeps the last answer for up to 10 s, then counts as closed. A process that
    has had no answer is closed.
- **The hourly copy** (`es-userstate-dump`, its timer at :10 UTC) is also `es-deploy`'s step-4 hook.
  - It refuses with an `ops.alert` while the data is older than its newest copy.
  - It raises the copy number, then dumps the 17 tables with `pg_dump -Fc --data-only`.
  - It writes the day's first copy to `daily/` too, and the manifest last. A database no migration has touched has
    nothing to copy (exit 0).
- **`es-restore`** chooses the newest manifest at or below the schema whose dump is listed with its SHA-256. A listed
  object it cannot read stops it.
  - It loads in one `psql` transaction with triggers off, the owned sequences included, then marks `userstate_copy`
    and `restored` and closes `serving_gate`.
  - The cold path loads all 17 tables, `embedding_spaces` first.
  - Its error lines carry no row's values.
- **Drill mode:**
  - In the application, `ES_MODE=drill` gives a read-only store (`google_store` is now built in drill so the gate can
    read), makes `GuardedClient` refuse, and makes the worker exit 2.
  - On the host, `/etc/es/drill` stops the dump and ops-check units from starting, and makes `es-stack` start `db`
    alone with `ES_MODE=drill`.
  - `compose.prod.yaml` passes `ES_MODE` to `migrate`, `api` and `worker`, defaulting to `production`.
- **The drill harness** (`es-drill`, `es_host.drill`) runs these timed steps and prints one `drill.result` line:
  `db`, `migrate --migrate-only`, the roles, `es-restore`, the gate, `api`, `/healthz`. It never starts the worker,
  `extract` or `proxy`.

## Acceptance criteria → evidence

| AC | Layer | Evidence |
|---|---|---|
| AC-1: REQ-C1-18's drill and every further case | fixture-verified | `tests/db/test_restore_gate.py` (41 tests): the drill (seven writer-made `op`s; 404, 401, the account and counters gone, `ai_input` denied, the watermark, counters = ledger); 9 changes × copy before/after; blurb switch-off; cap 100 over 50; two objects one `seq`; a lift; a start without `es-restore`; a session ended; a column the schema lacks; uploaded without a commit; plus ordinary starts, Q-73, the ban upsert, malformed and foreign objects, the read window, a broken foreign key, an unreadable bucket. `tests/db/test_userstate.py`: the timer before `es-restore` |
| AC-2: a removal and a suppression after the backup, and the retention cut, before serving | fixture-verified | the drill test (404; an aged document gone); `::test_a_change_holds_after_the_restore_with_the_copy_taken_before_or_after_it[suppression-*]` |
| AC-3: both paths per REQ-D1-22; 17 tables, not `schema_migrations`; `userstate-age` at 2 h | fixture-verified | `tests/db/test_userstate.py` (9); `tests/unit/test_userstate.py` (the choice; unreadable copies stop it); `tests/images/test_drill_compose.py` (both paths, timed); `tests/canary/test_canaries.py::test_the_user_state_copy_carries_no_body_canary_and_no_key` |
| AC-4: drill mode refuses every vendor, webhook and storage write, and starts no worker | engineered | `tests/unit/test_userstate.py::test_drill_mode_refuses_every_vendor_webhook_and_storage_write_and_starts_no_worker`, the unit-condition, `es-stack` and `es-drill` tests; `tests/images/test_drill_compose.py::test_only_db_and_api_ran_in_drill_mode_and_nothing_was_written_to_the_bucket` |
| AC-5: `es-deploy`'s copy before `migrate`; the `policy_config` writer lint | fixture-verified | `tests/images/test_deploy_compose.py` (the real copy is the call before `migrate`, its manifest in the bucket; `serving_gate` opened by `migrate` itself); `tests/unit/test_es_deploy.py`; `policy-writer` lint clean |
| AC-6: the universal phase-gate AC | agentic | `docs/build/runs/M4c.5b.md` (gap table, review, evidence); ADR-079; DEFERRALS; BUILD_INDEX and LEDGER at closeout |

## Review

A fresh-context review found no high-severity defect. It raised nine points, and each was fixed or recorded (run
ledger § Review):
- `es-restore` passed over unreadable dumps. Fixed.
- Step 5 read the loaded copy's clock rather than the newest manifest's. Fixed.
- Malformed records did not close the gate. Fixed.
- Four branches had no test. Added.
- A failed load's error line could carry row data. Fixed.
- The gate cache had no single-flight. Fixed.
- Two docstrings were inaccurate, and the ban upsert lacked §8.1's expired-row rule. Fixed.
- Step 5's cost at production size is unmeasured. Recorded in ADR-079.
- `es-restore` did not close the gate. Fixed.

## Size

2,860 changed lines outside `docs/`, against the 1,500 budget. 1,294 are product, host and CI code, and 1,566 are
tests, one per case of REQ-C1-18 and REQ-D1-22 plus the review's additions. The ticket was not split, because one
context sufficed.

## Verification

- `make lint`: clean (ruff, format, mypy over 748 files, `tests.lint` with every rule, `policy-writer` included).
- `make pytest`: 6,002 passed, 4 skipped, 0 failed; the serial leg 22 passed.
- `make contract`: 455 passed. `make canary`: 18 passed.
- `make eval-replay-measure`: PASS, after a fix this PR makes. The replay's S1 builder calls `prepare` from inside an
  event loop.
- On images rebuilt from the final tree, with `-m "compose or image"` and the `local` driver:
  - `test_app_image` 7 passed, `test_prod_compose` 4 passed.
  - `test_drill_compose` 6 passed: snapshot path 13.9 s, cold path 14.5 s.
  - `test_deploy_compose` passed 9 of 10 at load average 65. Its under-load case's held requests reached the api
    after the restart. The module's rerun passed 10 of 10.
- A mutation pass of eight changes; every one failed at least one test.
- CI: read at the boundary and recorded in `docs/build/runs/M4c.5b.md` § Evidence report.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
