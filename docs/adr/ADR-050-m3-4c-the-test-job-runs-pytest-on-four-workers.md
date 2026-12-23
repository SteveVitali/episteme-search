# ADR-050: M3.4c: the `test` job runs pytest on four workers, and the public-safety scan checks only lines that can match

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.4c
- **Requirement ids:** REQ-E1-09 (indexed to M0.1; this restores its median); REQ-E1-03 and REQ-E1-04 cited and kept
- **Spec:** Part 11 §11.4.1, §11.4.2, §11.4.3, §11.6

## Context

§11.6 gives the `test` job a median of at most 8 minutes. On 2026-12-15 the median of the 10 newest runs was 11.17 min,
and two runs were cancelled at the 15-minute timeout. The operator decided to insert a fix ("Insert a fix ticket next
(Recommended)", GATE DECISIONS 2026-12-15T12:09:24Z) that drops and loosens no test.

**The spec reading.** No spec row changes. §11.4.2 says: "When the database layer passes 3 minutes in CI, `pytest-xdist`
joins with one template per worker." It took 275 to 315 s, so the spec itself asks for this step, and ADR-003's revisit
trigger was met. §11.6 defines one `test` job, so the job is not split: its name, its eleven `make` targets, their order
and its timeout are unchanged, and `ci.yml` has no diff.

## Decision

1. **Four workers, in two make targets.** `make pytest` and `make contract` pass
   `-n $(PYTEST_WORKERS) --max-worker-restart=0`. `PYTEST_WORKERS` is 4, a fixed number, and 0 runs serially. The
   recipe prints the count and the machine's CPUs. The options are not in `addopts`, so every other selection stays
   serial, `make canary` with its report included. Measured with `workflow_dispatch` on the runner, which reports 4 CPUs
   (`nproc`) where §11.6 says 2-core:

   | Run | Workers | `test` job s | pytest s | contract s | mypy s |
   |---|---|---|---|---|---|
   | 49568522154 | 2 | 467 | 324 | 62 | 18 |
   | 49568538619 | 3 | 342 | 233 | 39 | 13 |
   | 49568556054 | 4 | 369 | 211 | 37 | 14 |
   | 49568569199 | 5 | 317 | 208 | 37 | 15 |

   mypy runs on no worker, so its time shows how fast that runner was: the 2-worker run had a slow one. The 4-worker
   run's total holds about 48 s between its last step and the job's end, which no step accounts for. Each row is one
   run. Four equals the CPUs. A fifth gained 3 s of pytest and would leave the tests with wall-clock limits less room.
2. **How tests are handed out.** `make pytest` uses `--dist loadfile --no-loadscope-reorder`: a file's tests stay on one
   worker and in order, which `tests/db/test_harness.py` needs, and files start in collection order. By default xdist
   starts the files with the most tests first, which leaves `test_synthetic_load.py` (7 tests, over a minute) to the end.
   `make contract` uses `--dist worksteal`: `test_endpoints.py` is about two fifths of that suite, so with `loadfile`
   three workers wait for one. No test there sweeps or creates a template, so nothing needs a file kept together.
3. **`tests/pipeline/test_poller.py` runs after the others, on no worker.** `make pytest` has a second pytest command for
   it. `test_the_ccnews_list_job_runs_hourly_at_twenty_past_on_the_scheduler` waits until the job reads `succeeded`, then
   stops the worker and reads `ingested_through`. The handler writes that row in a hook a moment after the state, so a
   stop in between cancels the hook. The race is older than this ticket (OPEN FINDINGS, 2026-12-07). On the runner it
   failed 4 of 250 times alone and 37 of 250 beside three workers running `tests/db` (run 49573645214). On its own the
   file keeps the rate it had before this ticket. Ending the race takes a change to the test, which this ticket's gate
   words do not allow.
4. **One template per worker.** `template_name()` adds the worker's id. Without xdist the name is what it was.
5. **Sweeps.** No sweep drops a template of the current digest, whichever worker owns it. Workers do not sweep. A
   serial session still does, and `make canary` ends every `make test`.
6. **Migrations run one at a time on a server.** Migrations 0002 and 0003 run `ALTER ROLE es_api SET …`, which writes a
   cluster-wide row. Two databases doing it at once fail with `tuple concurrently updated`. Template builds already held
   `TEMPLATE_LOCK_KEY`. Every test that applies migration files now holds it too: the users of `empty_db`, and those of
   `eval_dsn`. Both take it after `pg_template`, so a process never waits for itself.
7. **Two lock probes look at their own database.** `test_registry_load.py` and `test_outlet_flag.py` searched
   `pg_locks` across the server. Each query gains one `database = …` predicate.
8. **The statement store holds 100,000 entries.** `pg_stat_statements` is one store for all clones. A full parallel run
   left 39,779 entries, against a default of 5,000, and an eviction can lower a count between a test's two reads.
9. **The report.** Workers hand their clone and drop times to the controller, which prints the pin header and one
   summary. A process knows it is a worker from pytest's `config`, because child processes inherit the environment
   variable.
10. **The scan checks candidate lines.** `check_line` and `check_break` are unchanged and remain the rules. `scan` runs
   them only on lines that hold a literal some rule cannot match without, or a listed name token. Each distinct token of
   a file is hashed once. Every file and every rule stays, and no allowlist entry was added. Over the whole tree with an
   empty allowlist the old and the new scan gave the same 95 findings, in 54.7 and 7.4 CPU seconds.
11. **The lint harness parses each file once in a run** (`tests/lint/harness.py`). Some thirty rules read the same files,
    and each parsed and walked them again. `run` now shares the trees between its rules and drops them when it returns.
    This goes past the contract's deliverable 5, which names `public.py`. It was taken because the `lints` step and
    `test_the_tree_is_clean` both run every rule, and it changes no rule.
12. **The selection check** (`tests/support/selection.py`) proves that the three pytest steps still run the default
    selection, each test once. Its reference does not trust the configuration it checks. `addopts` is emptied and the
    naming rules are set to pytest's defaults. It then takes every collected item that carries neither the `network`
    nor the `image` mark, before any hook removes one. §11.4.3's expression is applied to the items rather than passed
    as `-m`, so that a hook or an option cannot narrow the reference together with the targets.

## Ports and paths outside `tmp_path`

| Used by | What | Isolation |
|---|---|---|
| the fixture servers | a TCP port | bound to port 0, so the kernel picks a free one |
| `test_redaction.py`, `test_client.py`, `test_window.py` | a port that was bound, then closed, used as a dead address | none. Another worker would have to be given the same number within moments. Accepted: the kernel picks from thousands |
| `test_extract_service.py` | `mkdtemp` directories and socket names in `/tmp` | random names; one file, so one worker |
| `test_compose.py` | reads every file of the repository | Hypothesis keeps its files outside it (`HYPOTHESIS_STORAGE_DIRECTORY`, set by the two targets) |
| `make canary` | the canary report | written by the serial step only |
| the database layer | databases `es_tpl_*`, `es_t_*`, `es_eval_s1_*` | one template per worker; random clone names |

## Consequences

- A crashed worker fails the run and is not replaced. Nothing is retried.
- The race in `test_poller.py` can still turn a run red, about once in 60 on these numbers.
- `make testdb` reuses a running container whatever its options. A container started before this change keeps the small
  store until `make testdb-down`.
- A test that applies migrations may wait for another worker's. Such tests now run one after another.
- A new test that applies migration files must use `empty_db` or hold `migration_lock`.
- A new rule in `tests/lint/public.py` needs a hint in `candidate_lines`, or the scan never reaches it. The test that
  compares the scan with the line-by-line rules covers only the phrases its corpus holds, so add one for the new rule.
- Runner speed varies by about 1.4 times between runs, so one run says little about the median.

## Alternatives considered

- **Splitting the job.** Branch protection requires one check named `test`, and §11.6 defines one job.
- **`-n auto`.** Its meaning depends on the machine.
- **`loadfile` for the contract suite too.** One worker ends up with two fifths of the suite.
- **One template shared by all workers.** The spec asks for one each, and cloning needs a template nobody is connected
  to.
- **A process pool for the scan.** `scan` also runs inside pytest's workers, and the candidate lines made it
  unnecessary.
- **Skipping the large manifests, or scanning once per job.** The first drops a file from a safety check. The second
  drops a check the contract keeps: the first step must also run on docs-only changes.

## Revisit trigger

The median passes 8 minutes again; the runner's CPU count changes; a test fails only in parallel; the race in
`test_poller.py` is fixed in the test (the file then goes back to the workers); or
`pg_stat_statements_info.dealloc` is above 0 after a full run.

## Notes

- **2026-12-23, M4c.2a (ADR-073).** The revisit trigger "The median passes 8 minutes again" was met: 11.53 min over
  the 10 newest `test` runs on 2026-12-23, after D-M3.4c-1 had read 6.19 over the first 10 after landing. Decision 1's
  "every other selection stays serial" no longer covers `images`' db step, which now runs `tests/db` on 4 workers with
  the statement-store readers first and on no worker (ADR-073 decisions 1 and 2). Decision 2's "files start in
  collection order" is now "the files `--start-first` names, then collection order" (ADR-073 decision 4).
