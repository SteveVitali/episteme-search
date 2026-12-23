# ADR-073: M4c.2a: the `images` db step runs on four workers with the statement-store readers first, both jobs start their longest files first, and `test` caches mypy's data

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.2a
- **Requirement ids:** REQ-E1-09 (indexed to M0.1; this restores its median and gives `images` a measured budget);
  REQ-E1-04 and REQ-E1-03 cited and kept
- **Spec:** Part 11 §11.4.1, §11.4.2, §11.4.3, §11.6

## Context

On 2026-12-23 the `images` job's median was 13.3 min over 22 green runs. PR #62 had its `images` run cancelled at the
15-minute timeout three times, all of it in the serial step `uv run --no-sync pytest tests/db`. The `test` median was
11.53 min over the 10 newest runs, against §11.6's 8. The operator chose a fix ticket ("Insert a fix ticket next
(Recommended)", GATE DECISIONS 2026-12-23T01:28:07Z). The temporary 20-minute `images` limit of 2026-12-23T03:37:08Z
is restored to 15 here.

**The spec reading.** No spec row changes.
- §11.4.2: "When the database layer passes 3 minutes in CI, `pytest-xdist` joins with one template per worker." The
  sentence is about CI in general. In `images` the layer took 8 to 14 minutes, so it covers this step as it covered
  `test` at M3.4c (ADR-050).
- §11.4.2 (O1): `images` "migrates and runs the schema tests on the built `db` image". The step keeps the one server
  that `Start db` starts from `es-db:ci`, on the image's own configuration (`ops/postgresql.conf`), with no `-c`, no
  restart and no second server.
- §11.4.2's "Clones" bullet says clones are made with `fsync`, `synchronous_commit` and `full_page_writes` off. That
  holds for `make testdb`'s server. `images` has made its clones with durability on since M0.2, on the built image's
  configuration. This ticket keeps that, and the measurements below show it is what limits the step: every
  `CREATE DATABASE … STRATEGY FILE_COPY` checkpoints the whole server. Turning durability off on the db step's server is
  the spec-backed option, and it is left to the operator (§ Consequences).

## Measured on the runner before any change (deliverable 1)

All runs are `workflow_dispatch` on temporary branches from 19ff1bc, deleted afterwards. `nproc` reads 4.

**`images`, db step** (the job's other steps take 60 to 90 s):

| Run | Setup | db step s | job s | Peak client connections | Clone median ms | `dealloc` after |
|---|---|---|---|---|---|---|
| 51261481810 | serial, as today | 918 | 1,012 | 12 | 48.7 | 227 |
| 51261485874 | 4 workers, the readers after | 271 | 344 | 25 | 43.0 | 228 after the workers, 232 |
| 51262897997 | the same; file order by arguments (pytest merged them, so no effect) | 376 | 452 | 25 | 77.1 | 232 |
| 51262906371 | 6 workers | 351 | 422 | 29 | 134.3 | 234 |
| 51264216588 | 4 workers, `--start-first` | 387 | 473 | 20 | 81.5 | 231 |
| 51264225280 | 3 workers, `--start-first`; **failed** in the readers, run after the others | 350 | 419 | 18 | 55.6 | 230 |

- In the serial run the tests' own durations add up to 902 s of the step's 918: setup 321 s, teardown 145 s. The clone
  and drop with durability on is a large part of both.
- The built db allows 50 connections with 3 reserved for superusers (`es_owner` is one). The highest peak seen is 29.
- `tests/db/test_synthetic_load.py` starts 165 s into the 4-worker run and ends alone, 40 s after the others. With
  `--start-first` the four workers end within 25 s of each other.
- The same 4-worker setup took 271, 376 and 387 s on three runners. Runner speed varies most here, through the disk.

**`test`** (19ff1bc with `--durations=0`, 51263432086, job 521 s): mypy 36, the lints 14, pytest 330, contract 90,
canary 21. Against M3.4c's AC-7 runs (pytest 212 to 333, contract 35 to 56):
- pytest has 5,418 items against 3,562. The tests' durations add up to 1,131 s, of which `tests/db` holds 831.
- Since M3.4c the largest files are `tests/db/test_ask_stream.py` (114 s), `test_synthetic_load.py` (83),
  `test_limits_db.py` (60), `test_summary_endpoint.py` (47), `tests/pipeline/test_extract_service.py` (39) and
  `tests/unit/test_selection.py` (39).
- `test_selection.py` started 272 s in and ended alone, 35 to 50 s after the other workers.
- mypy took 36 to 53 s since M4c.1 added `ops/infra`, `ops/vm/lib` and `ops/capper` to its files.
- The contract suite holds 455 tests against 290. Its 17 fuzz tests take about 10 s each, and its four workers end
  within 8 s of each other, so its order has nothing to give.

## Decision

1. **The db step runs on 4 workers.** Its command carries `-n 4 --max-worker-restart=0 --dist loadfile
   --no-loadscope-reorder`, inline in `images.yml`, because the `images` path filter does not include the `Makefile`.
   The count is fixed. Six workers were slower (clones 134 ms at the median) and three no faster. Four keeps the peak at
   25 of the server's 50 connections. `tests/db/test_harness.py` needs `loadfile`. The image step stays serial and
   unchanged.
2. **The statement-store readers run first, on no worker.** These files count or list `pg_stat_statements` entries:
   `test_key_store.py`, `test_leaks.py` (through `tests/support/shell.py`'s `api_statement_calls`),
   `test_limits_db.py` and `test_query_text_stores.py`. They run in the step's first pytest command; the rest of
   `tests/db` runs in the second.
   - **Why first.** The contract placed them after the others, the way ADR-050 placed `test_poller.py`. Run there,
     they meet a full store: 4,803 to 4,986 of 5,000 entries. In run 51264225280,
     `test_a_one_character_mutation_is_refused_with_zero_sql_statements` then read 1 call where it had counted 11.
     The store had evicted the entry, `dealloc` going from 226 to 230.
   - **First, alone, the store is nearly empty.** Locally on the built image (run ledger, AC-5) it held 166 entries
     before the readers and 1,226 after them, with `dealloc` 0. So running first keeps both purposes: no worker adds
     entries beside them, and no eviction happens while they read.
   - **This deviates from the contract's words** ("after the others … That is the rule"). It is recorded as such in
     the gap table and the PR.
   - **The other three files** that name the extension only read its catalog row: `test_roles.py`, `test_catalog.py`,
     and `test_schema_rules.py`, which also reads `count(*)` only to see that the preloaded view answers. They run on
     the workers.
   - `tests/unit/test_images_db_step.py` greps `tests/db` for the two read forms. It fails if a reader runs on the
     workers, if a new reader is left there, or if the readers run after the others.
3. **The other server-wide reads are isolated already.**
   - `pg_locks`: `test_migrate.py`, `test_outlet_flag.py`, `test_registry_load.py` and `test_suppression_races.py`
     filter on `database = current_database()` or on the session's own pid. `test_harness.py` filters on an
     `application_name` of its own.
   - `pg_stat_activity`: `test_budget_cut.py`, `test_dedup_ladder.py`, `test_embed_backlog.py`, `test_retention.py`
     and `tests/support/xact.py` filter on `datname = current_database()`.
   - `test_migrate.py` creates and drops a role of a random name.
   - `pg_terminate_backend` in `test_query_degradation.py` and `test_synthetic_load.py` ends the test's own session.
   - Against the five settings: `max_connections` is answered by decision 1; `pg_stat_statements.max` by decision 2.
     Durability, `idle_in_transaction_session_timeout` (30 s) and `shared_buffers` failed no test in any run here.
4. **The longest files start first** (ADR-050 decision 2's start order, changed). `--start-first PATH[,PATH...]`
   (`tests/support/order.py`, loaded by `tests/conftest.py`) moves the named files' tests ahead of the rest. Each file's
   own tests and every other file keep their collection order.
   - Under `loadfile --no-loadscope-reorder`, xdist hands out files in that order.
   - `make pytest` names twelve files (`PYTEST_FIRST`) by the durations above; the db step names three.
   - Positional paths cannot do this, because pytest merges a file with the directory that holds it (run
     51262897997).
   - A name that holds no collected test moves nothing, so the selection check's small trees still collect.
     `tests/unit/test_start_order.py` checks that every name in the Makefile and in `images.yml` is a test file that its
     command runs.
5. **`test` caches mypy's incremental data.** `actions/cache` keeps `.mypy_cache`.
   - The action is pinned by commit as `eval-replay.yml` pins it.
   - Its key holds `runner.os`, the Python and mypy versions (a step reads them from the environment), the hash of
     `uv.lock` and `pyproject.toml`, and the ISO week. It restores the newest entry of the same inputs from an earlier
     week, so the cache follows the tree instead of staying at the commit that first saved it.
   - Both new steps carry the docs-only condition, as every work step does.
   - mypy's options, overrides and `files` are unchanged.
   - An entry is 24 MB (24,076,031 bytes, read 2026-12-23T06:43Z). That is about one save per week per scope that
     misses, against the repository's 10 GB quota, of which 4.60 GB was in use.
   - AC-6 (run ledger) shows that a cache built at 19ff1bc and a cold run report the same planted error.
   - On the runner mypy took 36 to 70 s cold and under 1 s warm (51268655472). Locally, 26 s cold and 3 s warm.
6. **Worker counts for `test` stay at 4.** Five workers were no faster (51268708476, pytest 395 s on a slow runner).
   With six, `tests/db/test_ask_stream.py::test_a_slow_reply_is_cut_in_time_to_answer_with_what_it_served` failed
   (51268715598), a wall-clock test under load.
7. **The images target is 7.5 minutes**, half the 15-minute timeout. The operator asked for "comfortably under 15".
   The widest spread seen, 1.66 from the fastest to the slowest run, keeps a run at a 7.5-minute median inside the
   timeout. `ops/ci/ci_median.py` reads the job with `--workflow images.yml --job images --step "Migrate and schema
   tests on the built db" --event pull_request --event workflow_dispatch --limit-minutes 7.5`.
8. **The selection check covers `images`** (`check_images`, `compare_images`; `check()` and `compare()` unchanged in
   return shape). It reads the two steps' pytest commands from `images.yml`.
   - The db step's ids are the default selection under `tests/db` and the `tests/db` ids of `make pytest`.
   - The image step's ids are every `image`-marked test under `tests/images`.
   - It refuses a step that narrows through the environment: `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` or
     `PYTEST_DISABLE_PLUGIN_AUTOLOAD` in an `env`, or an assignment before `pytest`.
   - A tree that holds `tests/support/order.py` is collected with `--start-first`; a tree without it, without.

## Consequences

- **Neither job reaches 6.0 minutes at the median.** The AC-7 and AC-8 runs at the final code head are in the run
  ledger. The ticket's question to the operator (AC-7 and AC-8) offers these:
  - `images`: durability off on the db step's server, which is §11.4.2's Clones bullet;
  - `test`: closing with what is met, with the live read deciding; further means that need the operator's words;
    or holding.
- The statement-store readers make about 1,060 entries themselves. If those four files grow past about 4,800 entries,
  their own run evicts. ADR-050's revisit trigger on `dealloc` covers it: read `dealloc` after the step's first command.
- A failure in the readers' command stops the step before the workers run (`bash -e`), as a failure in
  `make pytest`'s first command stops the second.
- Running `tests/unit/test_selection.py` and the tight-clock files of M3.4c's notes at the start, side by side, makes
  their co-scheduling fixed where it was incidental. No such file failed on 4 workers in the runs of this ticket.
- A new long file does not join the start list by itself. Its tail shows in the per-file timeline of a `-v` run.

## Alternatives considered

- **Six or three workers on the db step.** They were measured, and neither was faster.
- **The readers after the others, with `pg_stat_statements_reset()` before them.** It writes to the server between
  the two commands. Running first needs nothing.
- **More workers for `test`.** Five gained nothing, and six made a wall-clock test fail.
- **A mypy cache under a fixed key per lock.** It never refreshes on `main`.
- **A key per commit.** It saves 24 MB on every run and would press `eval-replay`'s caches out of the quota.
- **Splitting a job, a larger runner, `-n auto`, durability off without the operator's words.** The gate words and
  ADR-050 rule these out.

## Revisit trigger

- `images`' median (D-M4c.2a-2) passes 7.5 minutes, or `test`'s (D-M4c.2a-1) passes 8.
- The operator rules on durability off for the db step's server.
- `dealloc` is above 0 after the db step's first command.
- A file runs alone at the end of either step, by its per-file timeline.
- The runner's CPU count or disk changes.
