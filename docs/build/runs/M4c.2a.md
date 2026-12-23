# Run ledger — M4c.2a (the `test` and `images` jobs back within budget, with headroom; REQ-E1-09)

- **Spec:** `docs/tickets/59a_M4c.2a__test-and-images-jobs-within-budget.md` (+ Part 11 §11.4.1 to §11.4.3, §11.6)
- **Base:** `build/m4c.2-budget-capper` @ 19ff1bc (the chain tip; PR #62 open, its base `main` @ 647ee35)
- **Branch:** `build/m4c.2a-test-and-images-jobs-within-budget`, created 2026-12-23T05:57:03Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T05:57:03Z
- **ci:** pass #63@c73e247 (test 51281017069; images 51281017068), read by `ci-boundary.sh --pr 63 --stack` at 2026-12-23T08:05Z; the code head e052a25: pass (test 51272685506; images 51272685505)
- **Closed:** 2026-12-23T08:06:27Z (paused at the contract's stop-and-ask on AC-7 and AC-8; the question below)

## Boundary read before the start

- `ci: pass #62@19ff1bc (test 51257994381; images 51257994359)` (ci-boundary `--stack`, 2026-12-23T05:58Z).
- External state: expected. `chain-merged(M4b.4,M4c.1)`, pre-authorized (`ext:merge-in-order`); `origin/main` @ 647ee35.
- Validator (`check-build-memory.sh . --planning docs/research-ledger.md`): no violations.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and the `OPEN` rows. D-M3.4c-1 is this run's to close (deliverable 8). No other
row is unblocked by this ticket. This run opens D-M4c.2a-1 and D-M4c.2a-2 (AC-11).

## Gate status

The contract's item was copied at authoring (GATE DECISIONS 2026-12-23T01:28:07Z) and amended for the 20-minute
`images` limit (GATE DECISIONS 2026-12-23T03:37:08Z). Read, not widened: no test is removed, skipped, deselected,
marked or loosened; both jobs end at `timeout-minutes: 15`; the check names, the docs-only classification and the
public-safety lint's place are unchanged; no split, no larger runner, no Actions spending; no waiver; this run merges
nothing.

## Requirements

- REQ-E1-09 (cited, indexed to M0.1): the `test` median ≤ 8 min; `images` given a measured budget.
- REQ-E1-04 (cited): clones, the digest line and one report per job are kept.
- REQ-E1-03 (cited): the socket guard runs in every worker.
- Deliverables 1 to 8 of the contract.

## Acceptance criteria

AC-1 to AC-11 and the universal phase-gate AC, as the contract states them.

## Plan

1. Deliverable 1: measure both jobs on the runner from temporary branches (per step, per file, the db step's server).
2. `images` first (the order of work): `ci_median.py`'s options (D5), the selection check over the two images steps
   (D4), the db step on workers (D2), the conversion of the images-step test in its own commit (D6).
3. Then `test` (D3): the start order (`--start-first`), the mypy cache.
4. A fresh-context review; AC-1, AC-3, AC-5 and AC-6 locally; the AC-7 and AC-8 series at the final code head.
5. Records (D7, D8), then the close, or the contract's stop-and-ask on AC-7 and AC-8.

Anchor drift: none. The contract's 20-minute `images` limit (GATE DECISIONS 2026-12-23T03:37:08Z) is restored to 15.

## Test matrix

| AC | Tests |
|---|---|
| AC-1, AC-3 | commands: `selection compare`, `compare-images`, `check-images`, `outcomes` |
| AC-2 | `tests/unit/test_selection.py` (planted failures on small trees, the images check), `tests/unit/test_job_selection.py` (unchanged `check()`), `tests/unit/test_images_selection.py` (the repository's own `images.yml`) |
| AC-4 | the diff of `tests`; the four named files have no removed line |
| AC-5 | `tests/unit/test_images_db_step.py::test_the_statement_store_readers_run_first_on_no_worker`; the readings below |
| AC-6 | the local mypy run below |
| AC-7, AC-8 | the runs below; `tests/unit/test_ci_median.py` (2 new tests) |
| AC-9 | `tests/unit/test_workflows.py::test_the_test_job_s_frame`, `test_the_images_job_s_frame` (new), `test_the_mypy_cache_is_keyed_by_every_input_and_skipped_with_the_work` (new), `test_ci_docs_only_change_skips_every_work_step` |
| AC-10 | `tests/unit/test_images_db_step.py::test_a_failure_on_a_worker_of_the_db_step_fails_the_run_and_is_named` (a failing test, a crashed worker, a collection error), `test_the_db_step_runs_on_a_fixed_number_of_workers_and_a_crash_is_not_replaced` |
| D3's start order | `tests/unit/test_start_order.py` (pytester: the order, no option, absent names; every name a test file its command runs) |

## Deliverable 1: what the runner showed

All runs are `workflow_dispatch` on temporary branches, deleted at 2026-12-23T07:52:52Z: `tmp/m4c2a-measure-ci`,
`tmp/m4c2a-measure-images-serial`, `tmp/m4c2a-measure-images-n4`, `tmp/m4c2a-images-n4-order`,
`tmp/m4c2a-images-n6-order`, `tmp/m4c2a-images-n4-first`, `tmp/m4c2a-images-n3-first`, `tmp/m4c2a-ci-n5`,
`tmp/m4c2a-ci-n6`. `nproc` reads 4. The `images` table is ADR-073's.

`test` (job and step seconds):

| Run | Head | Setup | job | mypy | pytest | contract | canary |
|---|---|---|---|---|---|---|---|
| 51257994381 | 19ff1bc | the base (PR #62's run) | 572 | 45 | 349 | 106 | 23 |
| 51263432086 | 8c70a46 | the base with `--durations=0` | 521 | 36 | 330 | 90 | 21 |
| 51267088155 | 558b8ed | start order, mypy cache cold | 510 | 38 | 314 | 91 | 22 |
| 51268655472 | 558b8ed | the same, cache warm | 497 | ≤ 1 | 325 | 94 | 22 |
| 51268708476 | `-n 5` | 5 workers | 650 | 53 | 395 | 120 | – |
| 51268715598 | `-n 6` | 6 workers; **failed** | 397 | – | 306 | – | – |

- 51261477582 (the first measuring run) failed on its own `nproc` step: `test_ci_docs_only_change_skips_every_work_step`
  requires the docs-only condition on every step. The step was dropped and the run dispatched again (51263432086).
- Before the start order, `tests/unit/test_selection.py` ended alone 35 to 50 s after the other workers.
- The 6-worker run failed `tests/db/test_ask_stream.py::test_a_slow_reply_is_cut_in_time_to_answer_with_what_it_served`
  (`KeyError: 'data'`), a wall-clock test under load. It did not fail on 4 workers in any run of this ticket.
- The contract suite is CPU-bound Hypothesis fuzz (17 tests of about 10 s); its four workers end within 8 s of each
  other.

## AC-1: the selection, before and after

- `python -m tests.support.selection compare --base 19ff1bc --head e052a25`: exit 0. "19ff1bc: 5911 ids; e052a25:
  5948 (0 missing, 37 added)". Every added id is a unit test this ticket adds under `tests/unit/`:
  - `test_ci_median.py`: `test_another_job_is_read_by_its_workflow_job_step_and_events`,
    `test_without_the_new_options_the_reader_reads_the_test_job_over_every_event`;
  - `test_images_db_step.py` (6): the three cases of `test_a_failure_on_a_worker_of_the_db_step_fails_the_run_and_is_named`,
    `test_the_db_step_runs_on_a_fixed_number_of_workers_and_a_crash_is_not_replaced`, `test_the_image_step_stays_serial`,
    `test_the_statement_store_readers_run_first_on_no_worker`;
  - `test_images_selection.py`: `test_the_images_job_s_steps_collect_their_selections_each_test_once`;
  - `test_selection.py` (22): `test_a_pytest_command_the_check_cannot_read_is_an_error`, `test_a_sound_images_job_passes`,
    `test_an_addopts_narrowed_for_tests_db_fails_the_images_check`,
    `test_compare_images_names_each_id_missing_or_added_with_counts`,
    `test_the_db_step_must_run_the_tests_db_ids_of_make_pytest`, the 11 cases of
    `test_the_images_check_fails_when_a_test_could_go_missing` and the 6 of
    `test_the_images_check_refuses_a_step_narrowed_through_the_environment`;
  - `test_start_order.py` (4): the two cases of `test_every_name_is_a_test_file_the_command_runs`,
    `test_the_named_files_start_first_in_the_order_named_and_nothing_else_moves`,
    `test_without_the_option_or_with_a_name_it_does_not_find_nothing_moves`;
  - `test_workflows.py` (2): `test_the_images_job_s_frame`,
    `test_the_mypy_cache_is_keyed_by_every_input_and_skipped_with_the_work`.
- `python -m tests.support.selection compare-images --base 19ff1bc --head e052a25`: exit 0. "1652 ids; 1652 (0 missing,
  0 added)".
- `python -m tests.support.selection check-images --ref 19ff1bc` and at the head: no problem. The db step's ids are
  `make pytest`'s `tests/db` ids at both refs.
- **Moves.** Per CI step, 7,563 ids at the base and 7,600 at the head over both jobs, 0 moved between jobs or steps.
  Ids move only between the db step's two pytest commands (the four readers).

## AC-3: the same outcomes

All runs are local, with `CI=1` and their own `PYTHONHASHSEED`, each on a fresh server.

**`tests/db`, in the images setup.** `es-db:ci` (built from the tree as the job builds it) started with `Start db`'s
command on a port of its own, migrated by `es-app:ci`'s `python -m es.ops.migrate_and_gate` through the published port
(Docker Desktop has no host networking), `ES_TEST_DSN` on its `/es` database. The tree was at 558b8ed and 65f70c6;
`tests/db`, `tests/images` and `tests/support/database.py` have no diff from either to e052a25. The difference from the
job: the Docker host is a Mac, not the runner.

| Run | Seed | Setup | Result | Against the serial run |
|---|---|---|---|---|
| serial | 11 | one command, as at the base | 1,620 passed, 1 skipped in 588.61 s | – |
| chosen | 12 | the readers alone, then 4 workers | 40 passed in 18.23 s; 1,580 passed, 1 skipped in 230.33 s | no difference |
| other count | 13 | the readers alone, then 2 workers | 40 passed in 19.63 s; 1,580 passed, 1 skipped in 351.68 s | no difference |

**`make pytest`**, which deliverable 3 changed (the start order). On `make testdb`'s server, its two commands as the
recipe runs them, at e052a25:

| Run | Seed | Setup | Result | Against the serial run |
|---|---|---|---|---|
| chosen, first | 21 | 4 workers, `--start-first` | 18 failed, 828 errors: `server closed the connection unexpectedly` at connect | not compared |
| serial | 22 | no workers | 5,453 passed, 2 skipped, 34 deselected in 885.74 s; then 22 passed | – |
| chosen, again | 23 | 4 workers, `--start-first` | 5,453 passed, 2 skipped in 275.15 s; then 22 passed | no difference |

- The first chosen run lost 846 tests at connect time on a host at load 9 to 12 from other work, as on 2026-12-22
  (M4b.2). The same command, fresh server and options passed in full next, and CI's five runs below passed in full.
- `make contract` is unchanged by this ticket (`--dist worksteal`, no start order), so it has no AC-3 run.
- The local skips are `bm25s is the eval extra` and one test that needs Linux.
- **In CI**, at e052a25, in each of the five `ci` runs: 5,454 passed and 1 skipped (`bm25s is the eval extra`), then 22,
  455 and 16 passed. That is 5,948, the collected ids of AC-1. In each of the five `images` runs: 31 passed, then 40,
  then 1,580 passed and 1 skipped (the same skip). That is 1,652.

## AC-5: isolation on the built db

From AC-3's chosen `tests/db` run (local, images setup), read with `psql` on the server between commands, and a
connection sampler:

| Reading | Before | After the readers | After the workers |
|---|---|---|---|
| `pg_stat_statements_info.dealloc` | 0 | 0 | 231 |
| statements in the store | 166 | 1,226 | 4,979 |
| databases left | – | `es_tpl_857a7a35a9b44d05` | it, and `es_tpl_857a7a35a9b44d05_gw0` to `_gw3`; no `es_t_*` |

- Peak client connections: 20 locally, 25 on the runner (51261485874, 4 workers), against `max_connections` 50 with 3
  reserved.
- The readers ran on a store that had evicted nothing. The store is full after the workers, and in the serial run
  (dealloc 226). That is why they run first (ADR-073 decision 2; run 51264225280's failure).
- The result per file of deliverable 2 is ADR-073 decision 3.

## AC-6: a warm cache reports what a cold one does

mypy 2.4.1, locally, on CI's Python 3.14.7:
- A cache built at 19ff1bc: "Success: no issues found in 684 source files" (27 s).
- The tree at e052a25 with an assignment of a `str` to an `int` variable planted in `es/clock.py`, which has no diff
  between the two commits.
  - Run from that cache (3 s), it reports "es/clock.py:78: error: Incompatible types in assignment (expression has type
    "str", variable has type "int")  [assignment]" and "Found 1 error in 1 file (checked 688 source files)".
  - Run cold (26 s), it reports the same two lines.
- On the runner: cold 36 to 70 s; warm 1 s or less (51268655472, 51275094510, 51276795148, 51278507677).

## AC-7: `test` at the final code head

Five `ci` runs at e052a25, each green on its first attempt, 2026-12-23T07:07Z to 07:50Z: the PR's own run and four
dispatches, one at a time. Job and step seconds:

| Run | Event | Attempt | `test` job | public lint | lints | mypy | pytest | contract | canary |
|---|---|---|---|---|---|---|---|---|---|
| 51272685506 | pull_request | 1 | 655 | 7 | 19 | 52 | 392 | 120 | 28 |
| 51272708249 | workflow_dispatch | 1 | 824 | 8 | 22 | 70 | 491 | 162 | 35 |
| 51275094510 | workflow_dispatch | 1 | 592 | 7 | 19 | 1 | 382 | 121 | 27 |
| 51276795148 | workflow_dispatch | 1 | 595 | 7 | 19 | 1 | 383 | 123 | 28 |
| 51278507677 | workflow_dispatch | 1 | 519 | 8 | 17 | 1 | 337 | 107 | 22 |

**Median 9.92 min** (bound 6.0), **longest 13.73** (bound 8.0). **Not met.**
- The first two missed the mypy cache: its key changed in e052a25 (the week), and each ref has its own scope.
- Every step, mypy included, ran slower than on the same day's earlier runners (the table above). On the base's PR run
  (51257994381) the job took 9.53 min.
- A sixth run, the PR's run at c73e247 (records only; no code changed): 51281017069, 514 s (mypy 0, pytest 326,
  contract 108). With it the median of six is 9.89 min.
- What the ticket gained in `test`: the warm mypy step (36 to 70 s down to 1) and the tail of `test_selection.py`. The
  pytest step stays at 333 to 491 s, CPU-bound on 4 CPUs.

## AC-8: `images` at the final code head

Five `images` runs at e052a25, each green on its first attempt: the PR's own run and four dispatches, one at a time.

| Run | Event | Attempt | `images` job | Build app | Build db | Image tests | db step |
|---|---|---|---|---|---|---|---|
| 51272685505 | pull_request | 1 | 335 | 24 | 5 | 9 | 269 |
| 51272708260 | workflow_dispatch | 1 | 338 | 25 | 5 | 9 | 262 |
| 51273697030 | workflow_dispatch | 1 | 410 | 31 | 9 | 7 | 339 |
| 51274899197 | workflow_dispatch | 1 | 407 | 35 | 9 | 9 | 328 |
| 51276083370 | workflow_dispatch | 1 | 399 | 29 | 9 | 6 | 335 |

**Median 6.65 min** (bound 6.0: **not met**); **longest 6.83** (bound 7.5: met). Before the ticket: 13.3 min over 22
green runs, and 3 of PR #62's 5 complete runs cancelled at the limit. **Against §11.6's "≤ 5 min": over** (OPEN
FINDINGS). The db step's readers took 20 to 26 s and its workers 240 to 310 s.
- A sixth run, the PR's run at c73e247 (records only): 51281017068, 432 s (db step 356). With it the median of six is
  6.72 min and the longest 7.20, both inside 7.5.

## The question (agent-drafted, sha256 04e4166506cbc14b372a2872c98c2d59705b0d67f06de4f209fd36f471bddfa1)

<!-- agent-drafted: begin (sha256 04e4166506cbc14b372a2872c98c2d59705b0d67f06de4f209fd36f471bddfa1) -->
M4c.2a stops here for the operator, at the contract's stop-and-ask on AC-7 and AC-8. Everything else is met. Both jobs are green at e052a25 with `timeout-minutes: 15`, no test is loosened, and nothing is merged.
`images` (AC-8). Five first-attempt runs: median 6.65 min, longest 6.83. The bound is a median of 6.0 with none over 7.5. The second part holds and the first does not. Before this ticket the median was 13.3 min, and 3 of PR #62's runs were cancelled at the limit. Against §11.6's "≤ 5 min" it is over, and that is in OPEN FINDINGS as a fact. The db step takes 262 to 339 s of the job. It is bound by the disk: the built image keeps durability on, so each clone checkpoints the server.
`test` (AC-7). Five first-attempt runs: median 9.92 min, longest 13.73. The bound is a median of 6.0 with none over 8.0, and neither part holds. The base's own run that day took 9.53 min. The runners of these five were slower than earlier the same day, in every step, mypy included, which no worker touches. This ticket's changes save the mypy step on a warm cache (36 to 70 s down to 1) and the tail of `test_selection.py`. The pytest step stays at 333 to 491 s, CPU-bound on 4 CPUs. Five workers gained nothing, and six failed a wall-clock test.
The contract's choices:
For `test`: (a) close with what is met, with D-M4c.2a-1's live read (median ≤ 8 over the first 10 runs after landing) deciding. Read today, that median would likely be over 8, and REQ-E1-09 would come back to you then. (b) Named further means, each needing your words: the canary suite on workers, with its report shown equal (about 15 to 25 s); or a named fixture's scope widened with its isolation shown, for example the per-test setup of `tests/db/test_synthetic_load.py` (17 to 23 s each). Neither is measured, and both together may not reach 8. (c) Hold the chain here.
For `images`: (a) close with what is met (none over 7.5; median 6.65), with D-M4c.2a-2's live read (median ≤ 7.5) deciding. (b) Durability off on the db step's server, which is the spec-backed option of §11.4.2's Clones bullet. It changes the server that `images` tests away from the built image's configuration, and its gain is not measured. (c) Hold.
Recommended: (a) for `images`. Its runs sit at 5.6 to 6.8 min, under half the 15-minute limit, which is the operator's "comfortably under 15". For `test`, (a) or (b) is your call: no means inside the gate words is left that reaches 6.0 on these runners.
One message can answer both, for example "images: a; test: a" or "images: a; test: b, the canary on workers". PR #63 stays open and unmerged either way.
<!-- agent-drafted: end -->

## Progress

- 2026-12-23T06:00:32Z — deliverable 1: three measurement dispatches on temporary branches from 19ff1bc:
  `tmp/m4c2a-measure-ci` (ci 51261477582: `PYTEST_ADDOPTS=-v --durations=0` on `make pytest` and `make contract`,
  `nproc`), `tmp/m4c2a-measure-images-serial` (images 51261481810: the db step as today with `-v --durations=0`, a
  connection sampler and the server's state before and after) and `tmp/m4c2a-measure-images-n4` (images 51261485874:
  the db step on 4 workers, `loadfile`, the four statement-store readers after it on no worker).

- 2026-12-23T06:09:20Z — D5 and D4: `ci_median.py`'s `--workflow`, `--job`, `--step`, `--event` (c390af5); the
  images check (bf9742b).
- 2026-12-23T06:16:40Z — `--start-first` (ee62550), after run 51262897997 showed that pytest merges a file given as a
  path with its directory, so the order of the arguments has no effect.
- 2026-12-23T06:25:57Z — D6's conversion in its own commit (f6480be); the db step on 4 workers (d5b24d5). The readers
  were moved first after run 51264225280 (3 workers, the readers after the others) failed
  `test_a_one_character_mutation_is_refused_with_zero_sql_statements` on an evicting store (`1 == 11`; dealloc 226 to
  230).
- 2026-12-23T06:29:33Z — D3: the start order in `make pytest` (3f9cd5f) and the mypy cache (4352e34).
- 2026-12-23T06:34:13Z — the public-safety lint read a newline escape followed by the `image` marker's decorator in a
  test string as an address; the fixture is a block now (558b8ed).
- 2026-12-23T06:56:19Z — D7's `CONTRIBUTING.md` paragraph (65f70c6). A fresh-context review (a sub-agent given the diff
  and the contract): no blocker; three should-fixes applied with tests (09dfdd9, e052a25: a step narrowed through
  `PYTEST_ADDOPTS` and the like is refused; absent `--start-first` names move nothing; the mypy cache renews weekly;
  the frame test reads the whole `docker run`). Its other three points are records: the readers-first deviation (ADR-073
  decision 2), the tight-clock files (no failure on 4 workers in this ticket's runs), and the size (below).
- 2026-12-23T07:07:35Z — e052a25 pushed, the final code head; AC-7 and AC-8's series and the local AC-3 runs started.
- 2026-12-23T07:20:21Z — D8: D-M3.4c-1 re-read and flipped to DONE.
- 2026-12-23T07:50:34Z — the last series run ended. AC-7 and AC-8 are over their medians' bound: the stop-and-ask.
- 2026-12-23T07:52:52Z — the temporary branches deleted, local and on `origin`; the local images and containers
  removed.

## Gap table

| Item | Required layer | Achieved layer | Status | Evidence |
|---|---|---|---|---|
| D1 measure both jobs | live-executed | live-executed | met | § Deliverable 1; ADR-073's tables |
| D2 `images` db step on workers | engineered | live-executed | met, one deviation | `images.yml`; ADR-073 decisions 1 to 3; `test_images_db_step.py` |
| D3 `test`'s means | engineered | live-executed | met | `Makefile` `PYTEST_FIRST`, `tests/support/order.py`, the mypy cache in `ci.yml`; ADR-073 decisions 4 to 6 |
| D4 the selection check covers `images` | engineered | engineered | met | `check_images`, `compare_images`; `check()` and `compare()` unchanged in shape |
| D5 `ci_median.py` reads another job | engineered | engineered | met | its four options; `test_ci_median.py` |
| D6 the conversions | engineered | engineered | met | f6480be, alone in its commit; it passes on the base's `images.yml` and the head's |
| D7 records | engineered | engineered | met | ADR-073; the note on ADR-050; the index; `CONTRIBUTING.md`; D-M4c.2a-1 and -2 |
| D8 close D-M3.4c-1 | live-executed | live-executed | met | DONE 2026-12-23, ten run ids |
| AC-1 same selection | engineered | engineered | met | § AC-1 |
| AC-2 the check fails when it should | engineered | engineered | met | `test_selection.py` (the images cases), `test_job_selection.py` |
| AC-3 same outcomes | engineered | engineered | met | § AC-3: no difference, serial against 4 and 2 workers and against `make pytest`'s chosen options; CI sums |
| AC-4 no test loosened | engineered | engineered | met | `git diff 19ff1bc -- tests`: removed lines only in `tests/support`, `tests/conftest.py`'s docstring and plugin list, and f6480be's conversion; the four named files have none |
| AC-5 isolation on the built db | engineered | engineered | met | § AC-5; `test_the_statement_store_readers_run_first_on_no_worker` |
| AC-6 a warm cache reports the same | engineered | engineered | met | § AC-6 |
| AC-7 `test` headroom | live-executed | live-executed | missed | median 9.92 min, longest 13.73: the question |
| AC-8 `images` headroom | live-executed | live-executed | partial | longest 6.83 (≤ 7.5); median 6.65 (> 6.0): the question |
| AC-9 the frames | engineered | engineered | met | `test_the_test_job_s_frame`, `test_the_images_job_s_frame`; `images.yml`'s diff is the db step's `run` and the limit back to 15 (the contract's amendment); `docs_only.py` has no diff |
| AC-10 a failure still fails | engineered | engineered | met | `test_images_db_step.py`, three planted failures and the crash count |
| AC-11 the live reads | live-executed | engineered | met-engineered(D-M4c.2a-1, D-M4c.2a-2) | the two rows; need this PR on `main` |
| Out of scope | — | — | not built | no diff in `es/`, `eval/`, the migrations, `ops/postgresql.conf` or `docker/`; `images`' other steps, triggers, filter and concurrency unchanged |
| I-1, I-5, I-6, I-7, I-8 | engineered | engineered | met | the canary step unchanged and serial; the socket guard loads in every worker; planted text built from pieces; migrations untouched |
| BM-CLOCK-01 | — | — | met | every stamp from `date -u` or a commit's own time |
| BM-CI-01 | — | — | met | the boundary read; the `ci:` line below |
| BM-STATUS-01 | — | — | met | this table's layers |
| BM-GATE-05…09 | — | — | met | the gate words read, not widened; the question is agent-drafted with its hash |
| BM-PROD-01 | — | — | met | no production mutation |
| BM-TEST-01 | — | — | met | no living-record pin; the checks hold no count or list of ids |
| BM-HARNESS-01 | — | — | met | the header |
| BM-HIST-01 | — | — | met | protected records appended only; D-M3.4c-1's status cell flipped as rule 2 says |
| BM-DIGEST-01 | — | — | met | the digest at this pause |
| Project rules | — | — | met | no merge, no paid call, no network in a test; public lint clean |

## Deviations

- **The statement-store readers run first, not "after the others"** (the contract's deliverable 2). Run after the others,
  they met a full store and one failed (51264225280). Run first, alone, they read a store that has evicted nothing. ADR-073
  decision 2 records it, and a unit test holds it.
- **`images.yml`'s limit 20 → 15**, outside "only the db step's `run`" of AC-9, as the contract's amendment requires.
- **Size:** 886 changed lines of code and tests (851 added, 35 removed), against the contract's 900, and about 1,300
  with the records. It was not split: the measurement, the check and both jobs' changes share one series of runs.

## Evidence report

- **PR:** https://github.com/SteveVitali/episteme-search/pull/63 (body: `docs/build/pr/M4c.2a.md`), base
  `build/m4c.2-budget-capper`.
- **Acceptance criteria:** AC-1 to AC-6, AC-9 and AC-10 met; AC-11 met-engineered(D-M4c.2a-1, D-M4c.2a-2); AC-8 partial
  and AC-7 missed: the contract's stop-and-ask, above, on RETURN PASS.
- **Deferrals:** opened D-M4c.2a-1 and D-M4c.2a-2 (GATE-G3); closed D-M3.4c-1.
- **For the operator:** the question above. Also: the built db's statement store is full after every full db step
  (dealloc 226 to 234), harmless now that its readers run first; a sixth worker makes `test_ask_stream.py`'s wall-clock
  test fail.
- **ci:** pass #63@c73e247 (test 51281017069; images 51281017068)

## The return pass: the operator's answer and the close

- **Harness:** claude-code/claude-opus-5-5/headless
- **Started:** 2026-12-23T08:12:28Z (the loop's dispatch of this pass)
- **Answer:** GATE DECISIONS 2026-12-23T08:12:01Z, two rows, kind decision, chat. For AC-8 (`images`) and for AC-7
  (`test`), each "(a) Close; first 10 runs decide (Recommended)". Copied into the contract's Gate status block.
- **Reading:** M4c.2a closes with what is met. AC-7 stays **missed** and AC-8 **partial**, as measured above; neither
  bound is relaxed and neither is claimed met. D-M4c.2a-1 (`test`, median ≤ 8 over the first 10 runs after landing)
  and D-M4c.2a-2 (`images`, median ≤ 7.5) decide, before GATE-G3. A median over its bound leaves its row OPEN and
  takes the question back to the operator (AC-11). No durability change, and no further means for `test`.
- **Changes in this pass:** records only, no code or test. The head before the close, fdc0516, differs from the final
  code head e052a25 only in records. On it, `images` took 5m38s and `test` 10m21s.
- **Deferrals:** read; none opened or closed in this pass (D-M4c.2a-1 and -2 were opened, and D-M3.4c-1 closed, at
  c73e247).
- **Acceptance (final):** AC-1 to AC-6, AC-9 and AC-10 met; AC-11 met-engineered(D-M4c.2a-1, D-M4c.2a-2); AC-8
  partial and AC-7 missed, closed on the operator's (a).
- **Outcome:** done. The row leaves RETURN PASS; next → M4c.3a.
- **ci:** pass #63@fdc0516 (test 51283866040; images 51283865945), read by `ci-boundary.sh --pr 63` at 2026-12-23T08:23Z
- **Closed:** 2026-12-23T08:25:36Z
