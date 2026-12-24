# Run ledger — M4c.9 (launch-readiness code on fixtures)

- **Spec:** `docs/tickets/67_M4c.9__launch-readiness-code-on-fixtures.md` (+ Part 10 §10.5, §10.12, §10.13, §10.14;
  Part 05 §5.12; Part 04 §4.9, §4.13, §4.14; Part 11 §11.4.1, §11.4.4, §11.11.1; Part 09 §9.13 RB-9)
- **Base:** chain tip `build/m4c.6-runbooks-launch-checklist-reconciliations` @ 7a1e5ef (PR #79 open), so this PR
  targets that branch.
- **Branch:** `build/m4c.9-launch-readiness-code-on-fixtures`, created 2026-12-24T00:12:20Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-24T00:12:20Z
- **Closed:** 2026-12-24T02:03:40Z
- **ci:** `ci: pass #80@8135f33 (images 51484271975; eval-replay 51484271921; test 51484271976)`; `images` attempt 1 failed in `tests/db/test_lexical_plan.py::test_tsv_keeps_no_statistics_and_0003_clears_gathered_ones` (`tuple concurrently updated`: its ANALYZE against autovacuum on a just-loaded table; the file is not touched here), attempt 2 passed

## Boundary read before the start

- `ci: pass #79@7a1e5ef (images 51468791603; test 51468791468; eval-replay 51468791574)` (`ci-boundary.sh --ticket
  M4c.6 --stack`).
- External state: expected, `chain-merged(M4b.4 … M4c.5b)` under the pre-authorized `ext:merge-in-order`;
  `origin/main` @ 5199cfb.
- `pauseRequested: false`. Harness: the ledger's `harness:` names this session; no switch.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No VM, vendor or paid call; every
  check is a fixture, a fake or a test database.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows this ticket closes:
- D-M0.8-5 (X): a rerun of a failed file under-counts; "unblocked by M4c.9 (the recorded three-file backfill)".

Rows read and left: D-M1.9-12 (the BM25 gap; the bench's lexical flag reads its figure and names the move, building
nothing, REQ-C2-26); D-M1.5-1 is DONE (M3.4a); the M4c.10 and operator rows are not this ticket's.

## Requirements

| id | level | owner | here |
|---|---|---|---|
| REQ-C2-26 | MUST | M4c.9 | the graduation flags in the bench report (`vmbench.graduation`), stamped |
| REQ-C3-18 | MUST | M4c.9 | the recorded three-file backfill and the backfill state report, stamped |
| REQ-D3-29 | MUST | M4c.9 | the Postgres-major replay comparison, RB-9 citing its report, `eval/README.md` → §10.14, stamped |
| REQ-C2-23, REQ-D3-25 | SHOULD / MUST | M4c.7 | the code: `es_eval.vmbench` (named in the PR, not stamped) |
| REQ-C3-19 | MUST | M4c.7 | the code: `es_eval.cpubench` (named, not stamped) |

## Acceptance criteria

1. Benchmark job → schema-valid report with every §10.13 field, no paid call, refuses a product key (fixture-verified).
2. Graduation flags above each trigger, none below (engineered).
3. Three-file backfill: same rows both orders outside §4.9's two exceptions; the exceptions as REQ-C3-18 states
   (fixture-verified).
4. Backfill state report: open/done per §4.14 over pending, failed, skipped, awaiting-first-vector, `embed_failed_at`
   excepted; prints progress (fixture-verified).
5. Fixture CPU benchmark prints per file and per page; its rows parse into the worksheet input (fixture-verified).
6. Replay comparison passes identical, fails at 98% and at 0.006; no paid call; RB-9 cites the report; M4c.6's
   documentation test passes (engineered).
7. Universal phase-gate AC (agentic).

## Plan

1. `es_eval.vmbench`: the client, the plan's passes, the report and `validate`, the graduation flags, the commands.
2. `es_eval.cpubench`: `measure`, worksheet rows, `--reference` factor.
3. `es.ops.backfill_state`: the snapshot read, the phases, `render`, `--json`.
4. `es_eval.majorreplay` + `replay compare-major`; RB-9 and `eval/README.md`.
5. The three-file backfill test (both orders, the two exceptions) and D-M0.8-5's rerun counters.
6. ADR-081; D-M0.8-5 closed; verification; fresh-context review; PR.

## Test matrix

| behaviour | test | layer |
|---|---|---|
| report fields, validate, targets and breaches, not-served counting, percentiles, refusal of vendor keys | `tests/unit/test_vmbench.py` (27) | engineered |
| graduation: above each of 4 triggers flags it and names its move; below none; m1.9's gap opens the spike | `test_vmbench.py::test_each_trigger_*`, `::test_below_*`, `::test_the_report_carries_the_flags_*` | engineered |
| a deployment that reranks is refused before any request | `test_vmbench.py::test_a_deployment_that_reranks_is_refused_before_any_request` | engineered |
| Ask samples: a slow failure counts for the turn, a 429 does not | `test_vmbench.py::test_an_ask_that_fails_slowly_*` | engineered |
| one benchmark run through the application (admission, metering, search, Ask; fakes) | `tests/db/test_vmbench_stack.py` | fixture-verified |
| replay comparison thresholds | `test_vmbench.py::test_majorreplay_*` | engineered |
| CPU rows print and parse into `worksheet.load`; reference round trip | `tests/pipeline/test_cpubench.py` (3) | fixture-verified |
| three files forwards and backwards; recapture; two groups (bridge) | `tests/pipeline/test_three_file_backfill.py::test_three_files_*` | fixture-verified |
| rerun counters (same and shifted segments); another object; second rerun | `test_three_file_backfill.py` (3), `tests/db/test_es_admin.py` (2) | fixture-verified / engineered |
| backfill state: not seeded, open, progress, stalled, failed, excepted, ended-with-failures, rerun, done, jobs purged, operator skip | `tests/db/test_backfill_state.py` (4) | fixture-verified |
| RB-9 and runbook format | `tests/unit/test_runbooks.py` | engineered |

## Progress

- 2026-12-24T00:12:20Z branch; boundary read; contract, deferrals and spec sections read.
- Implemented deliverables 1 to 5. Then fixed the three-file test's fixtures: M0.7's invented-lexicon pages read as
  not English, so English leads were added. The two-group bridge's bodies were found by a Simhash search against the
  stored text.
- §1.10 has no per-request rerank switch, and S-14 means `rerank_daily` shows only when it bites, so the
  reranked-pass detection was wrong. The pass is now not run, and `--rerank on` is refused (ADR-081 decision 4).
- Fresh-context review (7 findings plus 4 low; all fixed):
  1. A rerun now pins the failed run's object (`counted_etag`).
  2. The reader ends a segment at `counted_through`, so no batch straddles it.
  3. A second rerun keeps the larger prefix.
  4. The backfill report finds files by the seed's transaction, not purgeable jobs.
  5. Ask samples count every opened stream.
  6. Leg figures are labelled upper bounds.
  7. A pending file with no job reads stalled.
  - Low: the cpu-bench warm-up pass, the README order, and RB-9's prerequisites.
- Mutation checks:
  - removing the segment cut fails `[shifted-segments]`;
  - removing the etag reset fails `::…afresh`;
  - without the counted-prefix clear (`max(applied, counted)` → `applied`), `[same-segments]` fails (run after the full suite; see Evidence log).

## Gap table

Rebuilt from a fresh read of the contract (deliverables 1 to 5, ACs, out of scope, invariants, operating clauses).

| item | required | achieved | status | evidence |
|---|---|---|---|---|
| D1 benchmark job (API client, passes, modes, c1/c4, cold + 2 warm, page 2, similar, documents, broad, public, cold dense, Voyage, 30 Asks; report; targets) | fixture-verified | fixture-verified | met, except the reranked pass: MET-DIFFERENTLY (ADR-081 decision 4) | `eval/es_eval/vmbench.py`; `tests/unit/test_vmbench.py`; `tests/db/test_vmbench_stack.py` |
| D2 graduation flags (REQ-C2-26) | engineered | engineered | met | `vmbench.graduation`; trigger tests |
| D3 fixture CPU benchmark (code for REQ-C3-19) | fixture-verified | fixture-verified | met | `eval/es_eval/cpubench.py`; `tests/pipeline/test_cpubench.py` |
| D4 backfill state report and the three-file test (REQ-C3-18) | fixture-verified | fixture-verified | met | `es/ops/backfill_state.py`; `tests/db/test_backfill_state.py`; `tests/pipeline/test_three_file_backfill.py` |
| D5 replay comparison, RB-9, eval README (REQ-D3-29) | engineered | engineered | met | `eval/es_eval/majorreplay.py`; `ops/runbook/RB-09.md`; `eval/README.md`; `test_runbooks.py` passes |
| AC-1 report schema-valid with every §10.13 field, no paid call, refusal | fixture-verified | fixture-verified | MET-DIFFERENTLY: in-process app over ASGI, not Compose (ADR-081 decision 11); reranked rows `not_run` (decision 4) | `test_vmbench_stack.py`, `test_vmbench.py::test_*key*` |
| AC-2 seeded triggers flag, below none | engineered | engineered | met | `test_vmbench.py` (parametrized over the four) |
| AC-3 three files, both orders, two exceptions | fixture-verified | fixture-verified | met | `test_three_files_*` |
| AC-4 state report open/done over pending, failed, skipped, awaiting, excepted; progress | fixture-verified | fixture-verified | met | `test_backfill_state.py` (4) |
| AC-5 CPU rows parse into the worksheet without editing the CSV | fixture-verified | fixture-verified | met | `test_cpubench.py` (monkeypatched `CSV_PATH`) |
| AC-6 replay thresholds; RB-9; M4c.6 doc test | engineered | engineered | met | `test_vmbench.py::test_majorreplay_*`; `test_runbooks.py` |
| AC-7 universal | agentic | agentic | met at close | this ledger; CI line at close |
| D-M0.8-5 | engineered | fixture-verified | DONE | rerun tests; mutation of the clear fails `[same-segments]` |
| Out of scope: no VM run, no vendor call, no latency claimed, `assumptions.csv` untouched, no graduation move, no plan command | — | — | met | `git diff` touches no `docs/design/capacity/assumptions.csv`; no network in tests (I-5) |
| I-3 Asks only through the service | — | — | met | `vmbench` imports no vendor client; `test_eval_isolation.py` passes |
| I-5, I-6, I-8, I-12 | — | — | met | fakes only; synthetic WARC (§11.4.4); key from the env file only, lint `eval-keys`/`secret-env` clean; record dates (no wall clock in the pipeline) |
| Operating clauses (no merge, no `deploy.yml`, no paid call, no personal data, dates from `date -u`) | — | — | met | no gh merge or dispatch; every date from `date -u` |
| Size budget (≤ 1,100 excl. generated/fixtures) | — | — | EXCEEDED, not split | about 2,330 changed lines without `docs/build`: about 1,190 code (vmbench 651), 980 tests, 165 docs and ADR; one context sufficed |

### Gaps found after the first implementation, and their closure

1. The reranked pass's detection read `rerank_daily` in `Episteme-Quota` as "reranked"; S-14 makes it "the allowance
   bit". With no request switch (§1.10), the pass is now not run, and `--rerank on` is refused (ADR-081 decision 4).
2. The three-file fixtures: M0.7's invented-lexicon pages are `not_english`, so English leads were added. The
   bridge first matched no group (rung 3 is off), so S, T and U were found by Simhash search against the stored text.
3. Fresh-context review (7 findings plus 4 low; all fixed with tests):
   - a rerun of a changed object (`counted_etag`);
   - a batch straddling the cursor (the reader's `cut_at`);
   - a second rerun shrinking the cursor (`greatest`);
   - the report reading done after the job purge (files found by the seed's transaction);
   - Asks hidden from the turn p99 (every opened stream counts);
   - leg figures from pages (labelled upper bounds);
   - stalled-when-gone (now true);
   - low: cpu-bench warm-up, the README order, RB-9's prerequisites, the operator-skip case.

## Evidence log

- `make lint`: ruff, format (835 files), mypy (767 files), and `tests.lint`, all clean (28 rows).
- `make pytest`, first full run before the review fixes: 6,146 passed, 4 skipped; serial leg 22 passed.
- After the fixes, a second full run: 6,151 passed, 4 skipped, 1 failed. The failure was
  `tests/db/test_synthetic_load.py::test_the_parallel_row_runs_the_legs_at_once_on_two_connections` (419 ms against
  180, at host load 55 to 80; the known wall-clock row). Re-run with the serial leg `tests/pipeline/test_poller.py`:
  29 passed.
- `make contract`: 455 passed, shapes ok. `make canary`: 18 passed.
- `make eval-replay-measure`: PASS. The step took 207.2 s (limit 360 s), with identical ranked ids, GS-T nDCG@10
  0.666416 and GS-K MRR@10 0.995.
- Touched suites after the restore, with `__pycache__` cleared: 50 passed.
- Mutations, each fails as named and is restored by `cp`:
  - `cut_at` off fails `[shifted-segments]`;
  - the etag reset off fails `::…afresh`;
  - `max(applied, counted)` → `applied` fails `[same-segments]`.

## Evidence report

- **Verdict:** done. AC-1 to AC-6 met: AC-1 MET-DIFFERENTLY (ADR-081 decisions 4 and 11), the rest as stated in
  the gap table. AC-7 met at this close. Layer: fixture-verified (AC-2 and AC-6 engineered). No latency is claimed;
  M4c.7 measures on the VM.
- **CI:** `ci: pass #80@8135f33 (images 51484271975; eval-replay 51484271921; test 51484271976)`
  (`docs/build/logs/ci-M4c.9.json`). The first `images` attempt hit a race in a file this change doesn't touch,
  recorded in OPEN FINDINGS; one re-run passed.
- **Deferrals:** D-M0.8-5 DONE. None opened.
- **For the operator before M4c.7**, also in OPEN FINDINGS and the digest:
  - (a) no plan-change command for `free` ↔ `bench` (§8.12);
  - (b) §10.13's reranked pass cannot run from a client against one deployment. It is not run while
    `rerank_enabled` is off (as shipped), and refused when on.
- **Deviations:** size about 2,330 changed lines against 1,100, not split.
- Closed 2026-12-24T02:03:40Z.
