# M4c.7b: the search speed (the relaxed query by halves, no parallel worker for `es_api`, the 503's class logged)

This implements `docs/tickets/74b_M4c.7b__the-search-speed.md`, the insert after M4c.7 on OPEN FINDINGS
2026-12-31T04:44:46Z: the VM benchmark breached 29 of §10.13's targets and answered `unavailable` 51 times.

- **The operator's rulings.** The operator approved Q-118 part (i), "Yes, use the shorter form (Recommended)" (GATE
  DECISIONS 2027-01-01T07:17:50Z). The spec goes from v1.13 to v1.14 (§5.2.4 step 3; manifest § Spec amendments
  applied, 2027-01-01). Part (ii), §5.1.1's parallel-worker sentence, was not asked: migration 0004 stands on §3.1.1's
  tuning rule, and §5.1.1 goes to reconciliation.
- **The drill copy** ran on the yes of 2026-12-31T20:14:13Z. Decision record: ADR-093.
- **Base:** the chain tip `build/m4c.7y-one-noisy-check-does-not-silence-another` @ d5f0026. PR #94 was merged to `main`
  as 67c785c.
- **Requirement ids:** none owned. Cited: REQ-C2-23, REQ-D3-25, REQ-C2-29, REQ-E1-14. REQ-C2-09 and REQ-D3-14 are not
  engaged, because the dense leg is unchanged.
- **DEFERRALS:** opened D-M4c.7b-2 (V: the S1 comparison and timings, not run) and D-M4c.7b-1 (V), the deploy and the re-measurement on the operator's yes. It:
  - names the `predeploy-<git_sha>` snapshot;
  - carries D-M4c.7y-2 and RB-10 step 2;
  - discharges D-M4c.7a-1.

  No row is closed.
- **Production:** reads only (D-1 to D-4 on es-vm, by R-1's path), and one RB-5 drill copy, deleted the same day (about
  $0.04). No deploy, migration or write on es-vm.

> **Not met in full: the S1 evidence was not run.** The quality AC ("identical ranked ids on S1 and `eval-replay`")
> and the S1 timings of the evidence-before-deploy AC are NOT MET IN FULL. Identical results are shown by
> `eval-replay` (120 of 120 queries) and on a drill copy of production (184 of 184 relaxed GS-K queries). The S1
> comparison and S1 timings did not run, because memory on the shared build machine never reached the 22% free that a
> heavy slot needs. The driving session decided at 2027-01-01T15:00Z to close without them; this is not an operator
> waiver. They are owed as D-M4c.7b-2, before M4c.7c's first S1 run or paid call, and D-M4c.7b-1's deploy yes must be
> asked with this gap stated.

## Summary

The diagnosis is in `eval/reports/speed-2027-01-01.md`:
- **The 51 `unavailable` answers** were 51 statement timeouts, all on §5.2.4's relaxed level: Postgres logged
  exactly 51 cancels in the bench's hour.
- **That level's time** is its GIN scan evaluating 280 operands: 56 combinations of 5, at n′ = 8.
- **`es_api`'s one parallel worker** slows a hybrid's other leg about threefold on two vCPUs that are one core.

Three fixes, all at rung 1 of the contract's order:
1. **The relaxed query written by halves** (Q-118 (i)). It has the same documents and the same `ts_rank`, in 48
   operands. On a copy of production, all 184 relaxed GS-K queries gave identical rows, and level 2's p95 fell from
   1,264 to 204 ms. With four concurrent sessions, 0 of 79 passed 5 s, against 10 of 79 before.
2. **Migration 0004:** `ALTER ROLE es_api SET max_parallel_workers_per_gather = 0`. It changes no result.
3. **The 503's class is logged:** `database unavailable on EP-01 <step>: <class>`, never the text.

**Still missed, for the deploy's decision:**
- The dense leg's exact scan still bounds `semantic` cold, similar documents and first pages at concurrency 4.
  Hybrid's c4 p95 was 2,988–3,178 ms against 800. Four dense scans still take about 1.5 s each on the drill with this
  fix.
- This is a stop-and-ask with the numbers: §5.12.3's HNSW, or a larger VM.

## What changed

- `es/search/lexical.py`: `at_least(k, lexemes)` and `_group`; `relaxed_tsquery` uses them.
- `es/db/migrations/0004_api_no_parallel_workers.sql`.
- `es/api/routes/search.py`: `_unavailable(step, exc)` before each of the four 503s.
- `eval/es_eval/speed.py`, the read-only diagnosis tool:
  - it runs the product's own statements;
  - texts go as bind values only, over stdin;
  - R-1's stop rule applies between sessions;
  - every session reads back its read-only mode, parallel workers and statement limit.
- The spec (`docs/spec_src/`, then `BUILD.sh`): §5.2.4 step 3, Appendix B Q-118, Part 0 (v1.14) and `check_spec.py`'s
  Q pin.
- `eval/fixtures/ci/plans.json` and `baseline.json`: level 2's plan pin, converted in its own commit (see Verification).
- Records:
  - `eval/reports/speed-2027-01-01.md` and `.json`;
  - ADR-093;
  - D-M4c.7b-1;
  - `docs/ops-log/2027-01.md` (the drill);
  - the GATE DECISIONS row;
  - the manifest's amendment line.
- Tests:
  - `tests/unit/test_lexical_parse.py`: truth tables for n′ 3 to 8, operand counts and exact strings;
  - `tests/db/test_lexical_leg.py`: identical rows and `ts_rank` against every combination, with and without hard
    parts;
  - `tests/unit/test_eval_speed.py`: the stop rule, the pause, the settings check, bind quoting, tags, and that the
    statements are the product's;
  - `tests/unit/test_search_unavailable_log.py` and `tests/contract/test_search_endpoint.py`: all four 503 paths log
    step and class, without text;
  - `tests/db/test_roles.py` and `tests/images/test_migrated_db.py`: the role's 0.

## Verification

- **Local, at most 2 workers; the Mac was shared, so the full suites ran in CI only.**
  - Targeted unit tests: 1,062 passed.
  - In the heavy slot, DB and contract tests: 70 passed, then 662 passed and 1 skipped.
  - `make lint` is clean, and `BUILD.sh --check` PASSED.
- **`make eval-replay-measure`:**
  - Ranked ids identical on all 120 queries, with nDCG and MRR unchanged.
  - The plan pin moved on 2 GS-T queries: level 2 now uses the GIN Bitmap Index Scan where the 280-operand form planned
    a Seq Scan. It was re-baselined in its own commit, and the rerun PASSED.
- **S1: not run (D-M4c.7b-2).**
  - The first slot's `es-eval variants` runs did not complete. The GS-T vector cache lacks 116 of 212 items, and the
    tool sleeps through retries on each degraded search (OPEN FINDINGS 2027-01-01T10:03:49Z).
  - The second slot did not start: memory stayed at 20% free, under the 22% start line.
  - The pending step compares the lexical leg on S1 through the product's `SqlLexicalRetriever`, combinations form
    against halves form, for every GS-T and GS-K dev/test query, then times the relaxed ones.
  - Hybrid and semantic sameness is inferred, because the dense and fusion code is unchanged.
  - Identical ranked ids are shown by `eval-replay` (120 queries) and on the drill copy of production (184 relaxed
    GS-K queries, level 2 rows identical).
- **Fresh-context review:** no blocker. Four should-fix items and four nits, all applied (run ledger).

## Acceptance criteria → evidence

| AC | layer | status | evidence |
|---|---|---|---|
| The diagnosis report; each breach's cause shown or inferred; D-1 to D-4 in bounds with the pre-state | live-executed | met, one deviation (the D-3 stop rule, below) | `eval/reports/speed-2027-01-01.md`, the run ledger |
| The fix follows the order; rungs taken and skipped, with reasons; stop-and-ask on graduation | engineered | met | ADR-093; the report's "Still missed" section |
| Quality held: identical ranked ids on S1 and `eval-replay`; the reserve unread | fixture-verified | **NOT MET IN FULL**: `eval-replay` 120 of 120 and the drill 184 of 184 identical; the S1 comparison not run (D-M4c.7b-2) | `eval-replay` PASS; the drill (report) |
| Each part of the fix has a test that fails if it is removed | fixture-verified | met | the tests above |
| The evidence before the deploy: S1 timings, D-3, the drill, what only the deploy proves | fixture-verified; staging-verified (the drill) | **NOT MET IN FULL**: D-3, the drill and what only the deploy proves recorded; the S1 timings not run (D-M4c.7b-2) | the report, ADR-093, the run ledger |
| D-M4c.7b-1 with every act's path, pre-state, rollback, spend, rule without a yes, addendum rule | engineered | met | `docs/tickets/DEFERRALS.md` |
| The re-measured rows 2 and 3 | live-executed | met-engineered (D-M4c.7b-1) | after the deploy |

## Deviations

- **D-3 stop rule on es-vm.** R-1's stop rule was not applied during one batch of D-3 experiments. `enable_sort = off`
  tipped level 2 to ADR-026's index walk, and four statements ran to the 30 s limit.
  - I ended the session on its own `application_name`. `/healthz` stayed 200, and nothing was written.
  - The tool was fixed and tested before any further read.
- **The drill's release copy** was streamed from es-vm, not written to a `/tmp` file there, so that nothing was
  written on es-vm.
- **The S1 variants runs did not complete.** The GS-T vector cache lacks 116 of today's 212 dev and test items, and the
  tool's retry loop sleeps on every degraded search. Hybrid and semantic sameness is inferred from the lexical hits,
  because the dense and fusion code is unchanged.
- **Size:** 825 changed lines of code and tests (`es/`, `eval/es_eval/`, `tests/`), excluding reports, fixtures and the
  spec, against ≤ 1,200.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
