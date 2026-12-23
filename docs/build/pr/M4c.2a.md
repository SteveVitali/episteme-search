# M4c.2a: the `test` and `images` jobs back within budget, with headroom

Implements `docs/tickets/59a_M4c.2a__test-and-images-jobs-within-budget.md`. Spec: Part 11 §11.4.1 to §11.4.3, §11.6.
Decision record: ADR-073, plus a note on ADR-050. Base: `build/m4c.2-budget-capper` @ 19ff1bc (PR #62).

**Requirement ids:** none owned. Cited: REQ-E1-09 (the `test` median; `images` given a measured budget), REQ-E1-04,
REQ-E1-03.

**Status: closed on the operator's answer.** AC-7 and AC-8 were over their medians' bound, which is the contract's
stop-and-ask (`docs/build/runs/M4c.2a.md` § "The question"). The operator chose (a) for both (GATE DECISIONS
2026-12-23T08:12:01Z): close with what is met, and let the first 10 runs after landing decide (D-M4c.2a-1 for `test`
against 8 min, D-M4c.2a-2 for `images` against 7.5). AC-7 stays missed and AC-8 partial; no bound is relaxed.

## Summary

`images` took 13.3 minutes at the median, and PR #62's runs were cancelled at its 15-minute limit. It now takes
5.6 to 6.8 minutes (median 6.65), and its limit is 15 minutes again. Its schema tests run on four workers against the
built db, and the four files that count the server's statement statistics run first, on their own.

`test` keeps its four workers. Its longest files now start first, and mypy keeps its incremental data between runs.
On this run's runners it still took 8.7 to 13.7 minutes (median 9.92), against a median target of 6.0.

- No test is removed, skipped or loosened. Both jobs keep their names, their frames and `timeout-minutes: 15`.
- The selection check now covers `images`' two pytest steps. It fails if a test could drop out of them, and if a step
  narrows its tests through the environment.

## What changed

- **`.github/workflows/images.yml`**: the db step runs `tests/db` in two commands. First come the four statement-store
  readers, alone. Then the rest runs on 4 workers (`--dist loadfile`, the longest three files first). The limit goes
  back from 20 to 15. `Start db` and the built image are unchanged.
- **`.github/workflows/ci.yml`**: a cache of mypy's data (`actions/cache`, pinned by commit). It is keyed by `uv.lock`,
  `pyproject.toml`, the Python and mypy versions and the ISO week, and skipped on docs-only changes like every work step.
- **`Makefile`**: `make pytest` starts twelve named files first (`PYTEST_FIRST`).
- **`tests/support/order.py`** (new): the `--start-first` option. Naming files as paths does not order them, because
  pytest merges a file into its directory.
- **`tests/support/selection.py`**: `check-images` and `compare-images`.
- **`ops/ci/ci_median.py`**: `--workflow`, `--job`, `--step` and `--event`, to read `images`.
- **Tests**: 37 new unit tests. One existing test of `images.yml` finds the db step by its name (its own commit,
  f6480be).
- **`CONTRIBUTING.md`**: how to run the db step locally.

No product code changes.

## Verification

| AC | Result | Evidence |
|---|---|---|
| AC-1 same selection | met (engineered) | `test`: 0 missing, 37 added, all new unit tests; `images`: 1,652 ids at both refs; 0 moved between jobs or steps |
| AC-2 the check fails when it should | met (engineered) | 11 planted ways to lose or repeat an `images` test, 6 ways to narrow through the environment |
| AC-3 same outcomes | met (engineered) | `tests/db` serial against 4 and 2 workers on the built image, and `make pytest` serial against its chosen options: no difference |
| AC-4 no test loosened | met (engineered) | the diff of `tests` |
| AC-5 isolation on the built db | met (engineered) | the readers see an empty store (dealloc 0); no clone left; peak 25 of 50 connections |
| AC-6 a warm mypy cache reports the same | met (engineered) | a planted error, the same two lines warm and cold |
| AC-7 `test` headroom | **missed** (live-executed) | 5 first-attempt runs at e052a25: median 9.92 min, longest 13.73 (bounds 6.0 and 8.0) |
| AC-8 `images` headroom | **partial** (live-executed) | 5 first-attempt runs at e052a25: median 6.65 min (bound 6.0), longest 6.83 (bound 7.5); over §11.6's 5 |
| AC-9 the frames | met (engineered) | `test_the_test_job_s_frame`, `test_the_images_job_s_frame` |
| AC-10 a failure still fails | met (engineered) | a failing test, a crashed worker and a collection error in the db step's options |
| AC-11 the live reads | met-engineered(D-M4c.2a-1, D-M4c.2a-2) | they need this PR on `main` |

Per-run step times are in the run ledger.

## Deferrals

- Opened: **D-M4c.2a-1**, the `test` median over the first 10 runs after landing (≤ 8). **D-M4c.2a-2**, the `images`
  median over the first 10 `pull_request` and `workflow_dispatch` runs after landing (≤ 7.5, stated against 5). Both are
  scoped to GATE-G3.
- Closed: **D-M3.4c-1**. The first 10 `test` runs after PR #44 had a median of 6.19 min. The median rose again later,
  which is what this PR answers.

## Deviation

The contract placed the statement-store readers after the other files. Run there they met a full store, and one
failed (run 51264225280). They run first instead, where the store is nearly empty (ADR-073 decision 2).

The change is 886 lines of code and tests, against the contract's 900, and about 1,300 with the records.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
