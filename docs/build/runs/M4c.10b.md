# Run ledger — M4c.10b (the production outlet registry load, and the backfill's two production gaps)

- **Spec:** `docs/tickets/72b_M4c.10b__the-production-outlet-registry-load.md` (Part 02 §2.4, Part 03 §3.8, §3.11.3,
  Part 04 §4.13, §4.14, Part 08 §8.12, Part 09 §9.13; Appendix B Q-31, Q-51, Q-110)
- **Base:** chain tip `build/m4c.10a-the-drill-and-rebuild-paths-pull-their-images` @ fc7e1ab (PR #86 merged to `main`
  as e5bc86b; the chain tip carries docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.10b-the-production-outlet-registry-load`, created 2026-12-29T09:04Z
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line) read with the operator's answers at
  GATE DECISIONS 2026-12-29T08:28:15Z (two rows) and 09:01:56Z as the go-ahead; this worker makes no production
  mutation (every live act is the orchestrator's after the merge, D-M4c.10b-1)
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-29T09:08:17Z

## Boundary read before the start

- `ci: pass #86@b00046a (images 52375624834; test 52375624732)` (`ci-boundary.sh --ticket M4c.10a --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.10a)` under `ext:merge-in-order`; origin/main @
  e5bc86b.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.
- `check-build-memory.sh .`: one violation, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory, not a
  tracked file); 82 warnings, none new to this ticket but the contract's four `reqindex` notes (it cites, never stamps).

## Gate status

Copied into the contract's Gate status block in the first commit from GATE DECISIONS 2026-12-29T09:01:56Z: "Accept as
written (Recommended)", kind confirmation. The first two items were copied by the planner.

## Deferrals read

DEFERRALS read first. No OPEN row is this ticket's to close. D-M4c.10a-1 (PARTIAL) keeps its last clause, the next
`predeploy-*` snapshot's `storageLocations`: this release adds no migration, so its deploy takes no predeploy snapshot.

## Requirements

None owned and none changed (Q-110). Cited: REQ-A2-01, REQ-A2-07 (the loader, §2.4), REQ-A1-10, REQ-C3-17 (the
counters, §4.13), REQ-C3-18 (the backfill, withheld until H19's end). Not stamped. The contract's deliverables 1 to 10
are the working checklist (gap table below).

## Acceptance criteria

AC-1 registry load/show (engineered) · AC-2 the `registry_missing` guard and `jobs-failed` (engineered) · AC-3 the seed,
`--file` and reset refusals (engineered) · AC-4 the reset's rule, effect, locks, audit, dry run, counters, fence
(engineered) · AC-5 the api's contact URL (engineered) · AC-6 L-9 and RB-5 (engineered) · AC-7 ADR-088, the suites and
CI (engineered, CI) · AC-8 D-M4c.10b-1 opened (live-executed, deferred) · the universal phase-gate AC.

## Plan

1. `es/registry/loader.py`: `registry_loaded(conn)`, the one read of "a registry is stored" (both guards use it).
2. `es/sources/ccnews/adapter.py`: `RegistryMissingError` (`PermanentJobError`, code `registry_missing`) raised by
   `production_source` before anything is built.
3. `es/ops/admin.py`: `registry load <n> --reason`, `registry show`, `backfill reset (--reason | --dry-run)`, the
   seed's, `--file`'s and reset's refusal (`require_registry`, in the command before the listing and in each function's
   transaction); the parser's backfill and registry groups in `_backfill_parser` (ruff's statement limit); `_run`'s
   backfill branch moved to `_backfill` in `_BY_GROUP`.
4. `compose.prod.yaml`: `api` gains `ES_CCNEWS_CONTACT_URL`.
5. RB-5 "A real cold path" step 5; `ops/launch-checklist.md` L-9.
6. Tests (below), ADR-088, the D-M4c.10b-1 row.

## Test matrix

| AC | test |
|---|---|
| AC-1 | `tests/db/test_registry_command.py`: committed v1 then v2 through `main` as `es_api` (timed), same-SHA no-op, the four refusal kinds (parametrized), show's three states, the missing file, `--reason` required; `tests/db/test_es_admin_commands.py` harness rows `registry load` (real v1, 440 audit rows) and `registry show` |
| AC-2 | `test_registry_command.py`: no version → `RegistryMissingError`, file row unchanged, no client built, job `failed` `:registry_missing`, `jobs-failed` fires; with a version → past the guard to the client |
| AC-3 | `test_registry_command.py`: the seed through `main` (no client, no listing, message over the contact URL), `--file` and both reset modes through `main`, the functions directly; the existing seed and `--file` tests gain the fixture registry |
| AC-4 | `tests/db/test_backfill_reset.py` (7 tests); `tests/pipeline/test_backfill_reset_reread.py` (3 tests) |
| AC-5 | `tests/unit/test_compose.py::test_es_admin_in_api_reads_the_same_contact_url_as_the_worker` |
| AC-6 | `tests/unit/test_launch_checklist.py` (L-9), `tests/unit/test_runbooks.py::test_rb_5s_real_cold_path_checks_the_registry_then_resets_before_the_seed` and the existing every-`es-admin`-command check |
| AC-7 | `make lint`, `make pytest`, `tests/db` (in `make pytest`), CI |

## Progress

- 2026-12-29T09:08Z orient, boundary reads, run ledger; gate status copied (commit f57a8d2).
- Code and tests written; `make lint` clean (ruff, format, mypy over 777 files, the lint harness incl. `public`).
- The existing tests that seed without a registry, each now loading the fixture registry first, assertions unchanged:
  `tests/db/test_es_admin.py` (4 tests: the seed, `--file`, the counted prefix, `ingest-file skip`),
  `tests/db/test_backfill_state.py` (the shared seed helper, 4 tests), `tests/db/test_es_admin_commands.py` (setups
  `_listing` and `_file("failed", registry=True)`). `tests/pipeline/test_three_file_backfill.py` already loads one.
  No ingest test drove `production_source`, so the guard changed none (they build their own sources).
- Measured: `registry load 1` (the committed file, 439 rows) through `admin.main` as `es_api`: 0.318 s on the test
  server (`test_the_committed_versions_load_in_order_through_the_command_and_show_lists_both`, `-s`).

## es-admin parser changes

- `backfill reset` with a required mutually exclusive `--reason` / `--dry-run`.
- `registry load <version:int> --reason` (required), `registry show`.
- The backfill and registry groups are built in `_backfill_parser`; `_run`'s backfill branch moved to `_backfill`.

## Runbook audit (deliverable 6)

- RB-5 "A real cold path" step 5: the registry check (`registry show`; a load in order from 1 when none is stored), then
  `backfill reset --dry-run`, `backfill reset --reason "cold path"`, `backfill seed`.
- RB-4 (restore on the same VM from a snapshot): no step. A snapshot holds the whole database, its
  `outlet_registry_versions` and `outlets` included, so a restore never empties the registry.
- RB-1 (deploy): no step. A deploy runs migrations, which never touch the registry's rows, and recreates containers on
  the same data disk.
- RB-5's drill steps 1–10: no step (the drill runs no backfill or re-ingest, Q-109; the test that pins it is unchanged).

## Mutation checks (each in a copy of the tree, restored after)

Each run in a copy (`rsync`, no `.venv` or `.git`) with this tree's interpreter; the unmutated copy passed the same
files (27 passed) under the same environment first.

| # | mutation | failing test |
|---|---|---|
| 1 | the handler guard removed (`production_source`) | `tests/db/test_registry_command.py::test_with_no_version_stored_an_ingest_file_job_fails_registry_missing_and_leaves_its_file` |
| 2 | the seed's registry check removed (the command's and `backfill_seed`'s) | `test_registry_command.py::test_backfill_seed_refuses_before_any_client_or_listing_and_its_message_wins_over_the_contact_url` |
| 3 | the reset's `counters = '{}'` dropped | `tests/db/test_backfill_reset.py::test_each_requeued_file_and_job_start_afresh_with_listed_at_and_priority_kept_newest_first`; all 3 of `tests/pipeline/test_backfill_reset_reread.py` |
| 4 | the lock order reversed (files before jobs) | `test_backfill_reset.py::test_the_reset_locks_the_jobs_before_the_files` |
| 5 | the window split dropped (`elif True`) | `test_backfill_reset.py::test_outside_the_window_an_unfinished_candidate_is_skipped_and_its_job_cancelled_a_finished_one_is_left` |
| 6 | `counted_through` kept (`payload = payload \|\| …`) | `test_backfill_reset.py::test_each_requeued_file_and_job_start_afresh_with_listed_at_and_priority_kept_newest_first` |
| 7 | clause (a)'s "no stored document" test dropped (`NOT EXISTS …` → `TRUE`) | `test_backfill_reset.py::test_each_clause_selects_and_each_exclusion_holds_in_a_dry_run_that_writes_nothing` |
| 8 | the `api` contact-URL line removed | `tests/unit/test_compose.py::test_es_admin_in_api_reads_the_same_contact_url_as_the_worker` (two other compose tests, `test_local_stack_has_no_cloud_credential_and_only_generated_app_keys` and `test_the_proxy_runs_section_9_5s_container[compose.yaml]`, fail in the copy with or without the mutation; in the checkout all 34 pass) |

## Self-review (fresh context)

One general-purpose sub-agent in a fresh context, given the contract and the diff (design critique and an independent
gap walk): 0 blockers. Applied:
- finding 1: a path with no CC-NEWS name time aborted the whole reset (`name_time` raises). `_RESET_FILES` now selects
  only paths matching `_NAME_TIME`; the clauses test adds such a row to the "left" set.
- finding 2: a `listed` file under a `running` job with an expired lease is not a clause (b) candidate (the reaper's).
  Kept; ADR-088 decision 6 and the PR body name it as a reading beyond the contract's words.
- finding 3: a same-SHA reload can still meet the 5 s limit (the loader locks before it compares). One sentence in
  ADR-088 decision 3; not this ticket's to change.
- finding 4: `registry_load` checks `sorted({1, version})`; a test for a later version without version 1 beside it.
- tests: the lock-order test's detection deadline is 2 s (well inside the reset's 5 s wait); a real (not dry) reset
  leaves an in-flight file and its job untouched and writes no audit row for it; the fence test's docstring names
  where `generation + 1` is pinned.
- nits: `_backfill_parser` → `_backfill_and_registry_parsers`; the unread `ResetResult.dry_run` removed; the count
  predicate spelled out.

Not applied:
- the race filter (a job created between the two reads) and the `NOTIFY jobs` have no test: neither can be driven
  without a hook between the reads. The filter is one comprehension; the notify is the seed's.
- a `processing` file in the guard test: the guard runs before `run_unit` reads the row, so any state shows it.
- `--dry-run` with `--reason` refused (exit 2): stricter than "needs no reason", kept.

## Gap table

| item | verdict | layer | evidence |
|---|---|---|---|
| D1 / AC-1 `registry load <n> --reason`, `registry show` | met | engineered | `test_registry_command.py` (v1 then v2 as `es_api`, no-op, four refusals, missing file ×2, show's states); harness rows; 0.318 s measured |
| D2 / AC-2 the `registry_missing` guard, `jobs-failed` | met | engineered | `test_registry_command.py` guard tests; mutation 1 |
| D3 / AC-3 the seed, `--file` and reset refusals; existing tests with a fixture registry | met | engineered | `test_registry_command.py`; `test_es_admin.py`, `test_backfill_state.py`, `test_es_admin_commands.py` green, assertions unchanged; mutation 2 |
| D4 / AC-4 the reset | met | engineered | `test_backfill_reset.py` (7), `test_backfill_reset_reread.py` (3); mutations 3–7 |
| D5 / AC-5 the api's contact URL | met | engineered | `test_compose.py` new case; mutation 8 |
| D6 / AC-6 RB-5 step 5, L-9, RB-1/RB-4 reasons | met | engineered | `test_runbooks.py`, `test_launch_checklist.py`; audit above; PR body |
| D7 no other caller changes | met | n-a | the diff: no CSV, migration, `ops/vm`, eval or `compose.yaml` change |
| D8 / AC-7 ADR-088 | met | n-a | written, indexed (`adr-index.sh docs/adr`) |
| D9 / AC-8 the live part | deferred: D-M4c.10b-1 (V) | live-executed (pending) | opened with deliverable 9's order, limits and `withholds:`; the orchestrator's after the merge |
| D10 records | met | n-a | this ledger: parser changes, load time, `es_api`, runbook audit, mutations |
| AC-7 suites | met (CI at the PR) | engineered, CI | `make lint` clean; `make pytest` (evidence log); `ci:` line |
| universal: failing-if-removed tests | met | engineered | mutation table |
| universal: requirement ids | met: cited, none owned, not stamped (the contract's rule) | n/a | PR body |
| universal: DEFERRALS for the unverifiable | met | n/a | D-M4c.10b-1 |
| op: BM-CLOCK-01 dates from the clock | met | n/a | `date -u` at each write |
| op: BM-CI-01 / BM-STATUS-01 PR checks read and recorded | at the PR | n/a | `ci:` line |
| op: BM-GATE-05…09 gate words verbatim; nothing ticked for the operator | met: item 3 copied from GATE DECISIONS 2026-12-29T09:01:56Z; no HUMAN box ticked | n/a | contract Gate status |
| op: BM-PROD-01 | met: no production mutation, no SSH, no `es-admin` against production, no deploy, no bucket write | n/a | Progress |
| op: BM-TEST-01 | met: every new behaviour has a test (mutation table) | n/a | above |
| op: BM-HARNESS-01 | met: header `claude-code/claude-opus-5-5/headless`, no switch | n/a | header |
| op: BM-HIST-01 protected records only appended | met | n/a | `check-build-memory.sh --staged` |
| op: BM-DIGEST-01 | met at the stop | n/a | the digest written at close |
| op: size budget ≤ 1,250 changed lines | exceeded: about 1,600 with records (code ≈ 355 against ≈ 280, tests ≈ 940 against ≈ 750, ADR ≈ 200 against ≈ 140); under the manifest's 2,000-line ceiling. The review's additions (the path filter, the in-flight and version-1 tests) and the three full re-reads' setup added most of it. Disclosed in the PR | n/a | `git diff --shortstat` |

## Evidence log

- Test server: `make testdb ES_TEST_DB_PORT=55447` (PostgreSQL 18.7, pgvector 0.8.7).
- `make lint` clean after the review fixes (ruff, ruff format, mypy over 777 source files, `tests.lint` with `public`).
- `make pytest ES_TEST_DB_PORT=55447` (before the review fixes, load 10 to 16): 6378 passed, 4 skipped, 2 failed in
  433 s. Both failures are `tests/db/test_ask_stream.py` deadline cases (`test_a_turn_without_an_outcome_ends_in_an_error[at
  once]`, `test_the_deadline_does_not_wait_for_a_stuck_database[text/event-stream]`), untouched by this diff; the file
  alone: 58 passed.
- After the review fixes: `tests/db/test_registry_command.py`, `test_backfill_reset.py`,
  `tests/pipeline/test_backfill_reset_reread.py`, `tests/db/test_es_admin_commands.py`: 85 passed; the first three
  again after the line wraps: 27 passed. `tests/unit/test_compose.py` 34, `test_runbooks.py` + `test_launch_checklist.py`
  64 passed (before the fixes, unchanged by them).
- `tests/images`: not run locally. No Compose test reads the api's environment (grep of `tests/images`); the PR's
  `images` check runs them.
- `make contract`, `make canary`, `make eval-replay-measure`: not run. The diff changes no response, route, search or
  eval path; CI runs what it runs.
- DB tests as `es_api`: every `es-admin` command in the new tests runs through `admin.main` (or `as_api`) as `es_api`;
  states are written and read as the owner.
- PR #87 checks on c8eddcc: `ci: pass #87@c8eddcc (test 52492642252; images 52492642182; eval-replay 52492642261)`.

## Evidence report

PR #87 (https://github.com/SteveVitali/episteme-search/pull/87), `ci: pass #87@c8eddcc`.

| AC | Required layer | Achieved | Status | Evidence |
|---|---|---|---|---|
| AC-1 | engineered | engineered | met | `test_registry_command.py` (load in order as `es_api`, 0.318 s; no-op; four refusals; missing files; `show`); harness rows |
| AC-2 | engineered | engineered | met | guard tests; `jobs-failed` fires; mutation 1 |
| AC-3 | engineered | engineered | met | refusal tests; existing seed and `--file` tests green, assertions unchanged; mutation 2 |
| AC-4 | engineered | engineered | met | `test_backfill_reset.py` (7), `test_backfill_reset_reread.py` (3); mutations 3–7 |
| AC-5 | engineered | engineered | met | the compose test; mutation 8 |
| AC-6 | engineered | engineered | met | runbook and checklist pins; RB-1/RB-4 reasons in the PR body |
| AC-7 | engineered, CI | engineered, CI | met | ADR-088 indexed; `make lint`; `make pytest`; CI `test`, `images`, `eval-replay` pass |
| AC-8 | live-executed | engineered | met-engineered(D-M4c.10b-1) | after the merge, the orchestrator under GATE DECISIONS 2026-12-29T08:28:15Z and 09:01:56Z |
| universal | agentic | — | met | gap table |

- **Closed:** 2026-12-29T09:45:53Z
- **ci:** pass #87@c8eddcc (test 52492642252; images 52492642182; eval-replay 52492642261)
