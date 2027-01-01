# Run ledger — M4c.7c (R6: the shipped configuration on every item, the reserve included)

- **Spec:** `docs/tickets/74c_M4c.7c__r6-on-every-item-with-the-reserve.md` (Part 10 §10.7, §10.9, §10.10, §10.13,
  §10.14; Part 06 §6.3, §6.6, §6.13; Part 11 §11.9, §11.4.6)
- **Base:** chain tip `build/m4c.7b-the-search-speed` @ 4df0b4f (PR #95 merged to `main` as ca86d5c; the tip carries
  docs-only commits after the merge)
- **Branch:** `build/m4c.7c-r6-on-every-item-with-the-reserve`, created 2027-01-01T17:37:01Z
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line), read with GATE DECISIONS
  2026-12-31T08:19:09Z (first row, "Build and run both (Recommended)") as the go for building R6's steps. The paid run
  is held to the Gate status's stop-and-ask lines.
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2027-01-01T17:37:01Z

## Boundary read before the start (2027-01-01T17:36Z)

- `ci-boundary.sh --ticket M4c.7b --stack --no-wait`:
  `ci: pass #95@f75c69b (images 53157141397; eval-replay 53157141490; test 53157141411)`.
- `external-state.sh`: `chain-merged-partial`. This is the known false reading of HUMAN-H19's `n-a` rows (seq 73, 73a;
  OPEN FINDINGS 2026-12-30). With both rows left out of a working copy (restored by `git checkout`) it reads
  `external: expected — chain-merged(M4b.4 … M4c.7b); rebased-onto-default(build/m4c.7b-the-search-speed)` under
  `ext:merge-in-order`, with origin/main @ ca86d5c.
- `pauseRequested: false`, `blockedOn` empty, no uncommitted LEDGER edit. The ledger's `harness:` names this session,
  so this is not a harness switch.
- **Gate status:**
  - The insert, R6's steps and the run: GATE DECISIONS 2026-12-31T08:19:09Z, ticked in the contract.
  - "M4c.7b closed with no pending decision that could change search results": answered by GATE DECISIONS
    2027-01-01T16:34:29Z, second row: "no decision that could change search results is pending, which is M4c.7c's
    start condition, D-M4c.7b-2 apart". M4c.7b is deployed (ca86d5c).
- **Coordination** (the driving session, 2027-01-01T17:37Z; a cross-session message, not the operator's words):
  1. The code and its tests come first. D-M4c.7b-2 (the S1 comparison) is the driving session's, run from a separate
     checkout. Until it says that passed: no S1 run, no Docker container, no paid call. `m4c.7b-s1/` stays as it is.
  2. The Mac is short of memory: `PYTEST_WORKERS=2`, small targeted test files only, and only at 20% free or more.
     Below that, write code and let CI run the tests. No full suites locally.
  3. When the code is ready and the S1 work is next: commit locally and tell it what the slot needs. Print R6's
     estimate before any paid call, and stop and ask if the worst case is above $4.00 or would touch the reserve.

  Acknowledged; this run follows it.

## Deferrals read

Read first (2027-01-01T17:38Z):
- **D-M4c.7-1** (this ticket's trigger): DONE only with the live run's reports.
- **D-M3.9-5** (GS-U's true-abstain half): R6 asks GS-U, so the report carries the figure.
- **D-M3.9-2**: stays PARTIAL (H7).
- **D-M3.9-3** (prompt version 3) and **D-M4c.7-4** (Voyage limits, after R6): out of scope.
- **D-M4c.7b-2** (the S1 comparison, before this ticket's first S1 run or paid call): the driving session's.

No OPEN row is closable by the code alone. Each one waits for the live run.

## Requirements

None owned. REQ-D3-17 is M4c.7's; this ticket discharges it for M4c.7 (D-M4c.7-1) and names it in the PR, not
stamped. Cited: REQ-D3-11 and REQ-F3-08 (the judge, the banner), REQ-D3-13 and REQ-F3-12 (the rerank gate), REQ-D3-26
(the ledger rule).

## Acceptance criteria and test matrix

| AC | what | planned tests | layer |
|---|---|---|---|
| 1 | R6's steps, offline, under the socket guard | `tests/unit/test_eval_rsix.py`: the reserve only in R6's list, and pass 1's and 2's lists still refuse it; the pin written once at the shipped prompt and rerank flag; the estimate printed with each line, and the go cap refusing past $4.00; `hold_reserve` on, and the stop rule refusing into the reserve; the judge and flag sessions under R6's names, prefix and go; the abstention gates over GA-U plus GS-U and GA plus GS-T's proxies; the per-sentence lines with an empty reading; row 4, row 6, row 7, the verdict. `test_eval_rerankgate.py`: row 9's N and m, no second spread reading, and the reader's counts. `test_eval_degraded_search.py` with `tests/db/test_eval_searchruns.py`: both runner guards. `test_eval_searchgates.py`: `--r6` admission | fixture-verified |
| 2 | `eval/reports/r6-<date>.json` + `.md` | the live run | live-executed |
| 3 | row 9 at N = 265, m = 96 | the live run | live-executed |
| 4 | spend under the go cap and $22.52, the reserve held | the ledger's rows | live-executed |
| 5 | deliverable 6's reading | the run ledger (below) | engineered |
| 6 | D-rows, the exit addendum, ADR-094 | ADR-094 now; the rest with the live run | agentic |
| 7 | universal phase-gate AC | — | — |

## Progress

- 17:37Z: branch created; the code anchors read (`passone`, `passtwo`, `answerpass`, `answerrun`, `spend`, `flags`,
  `runreport`, `floors`, `rerankgate`, `gaterun`, `variants`, `searchruns`, `vmbench`).
- The guards (the contract's 2027-01-01 amendment, item 2):
  - The runners. `searchruns.whole` and `DegradedSearchError`. `searchruns._run_all` stops at once on a search that is
    not whole. `variants.search_whole` retries `RERANK_RETRIES` times and then stops. `es-eval variants` and
    `es-eval runs` exit naming the query and write nothing.
  - The reader. `rerankgate.require_counts`: `rerank` and `rerank-r6` take run files only with their counts' reports
    (`--first-counts`, `--re-counts`, `--reserve-counts`).
- R6's steps: `eval/es_eval/rsix.py`, with `r6-estimate | r6-pin | r6-run [--ga-x] | r6-proxies | r6-judge | r6-flags
  --role | r6-report`. Factored for reuse:
  - pass 2's judge and flag steps became `passtwo.judge_answers` and `passtwo.label_flags`; `passtwo.Work.prefix`
    names a run's session prefix;
  - `passone.pin_run` gained `passone.run_config`;
  - `answerrun.RunConfig` gained an optional `rerank_enabled`, pinned by R6 only, so the earlier runs' files are
    unchanged.
- Row 9: `answers rerank-r6` (`rerankgate.gate_r6`: N = 265, m as M3.9 read it, never read again); `variants --r6`
  and `unions --r6` admit `--splits reserve`.
- ADR-094 written.

## R6's estimate (printed 2027-01-01T17:47Z; no key, no call)

`es-eval answers r6-estimate` at the current ledger:

| line | step | model | calls | expected | at most |
|---|---|---|---|---|---|
| 9 | R6: Asks by Batch | claude-opus-5-5 | 110 | 1.95 | 5.33 |
| 9 | R6: summaries by Batch | claude-opus-5-5 | 88 | 0.27 | 2.08 |
| 5 | judge R6's answers | gpt-6.1-terra | 100 | 0.40 | 0.90 |
| 5 | judge R6's summaries | gpt-6.1-terra | 40 | 0.09 | 0.25 |
| 13 | label the judge's flags | gpt-6.2-sol | 30 | 0.16 | 0.69 |
| 13 | label the judge's flags | gpt-6.2-astra | 30 | 0.64 | 2.76 |
| 2 | rerank gate: the reserve's pool top-ups | gpt-6-luna | 53 | 0.02 | 0.08 |

- By line (expected / at most / the line's budget): 2 0.02 / 0.08 / 0.68; 5 0.49 / 1.15 / 1.52; 9 2.22 / 7.41 /
  2.63; 13 0.80 / 3.45 / 1.35.
- R6 is expected at $3.53 and costs at most $12.09. Spent so far: $8.19.
- Projected after R6, with the $3.25 reserve held: $14.97 of $22.52.
- The stop rule refuses the whole plan at its worst: $8.19 + $12.09 + $3.25 = $23.53 > $22.52. The room under $22.52
  with the reserve held is $11.08.
- **The go cap: the worst case, $12.09, is above $4.00. This is the Gate status's first stop-and-ask line.** No paid
  call is made until the operator answers.

Why the worst case is three times the expected cost:
- Every item is counted at its caps: 100 Asks (76 of GA, GA-N, GA-U and GA-X, and 24 of GS-U) and 40 summaries, a
  tenth more Claude turns allowed for, summaries at two calls each.
- Both labelers are counted at 30 flagged answers each.
- Each session is held to the go cap at its own count, so the real sessions' worst cases are smaller than the plan's.
  At $4.00 and the expected costs, the Claude, Terra and Sol sessions fit if the Asks are sent in chunks (`--limit`).
  Astra's session, at about $0.09 a flag at its cap, would likely be refused last.

## Deliverable 6: the 8 deployed Asks that served no sentence (engineered; free evidence only)

- **What the ending means, from the code.** `vmbench.Bench.ask` (`eval/es_eval/vmbench.py`) reads each stream.
  - A 200 stream that ends `done` with no `sentence` event is `no-sentence`.
  - It reads `sentence`, `done` and `error` lines only, so a `refusal` event is not read.
  - So three endings all count as `no-sentence` (§6.6's table): §6.3's abstain before the call (`refusal`, then
    `done`), a `NO_ANSWER` reply, and a turn whose every unit the gate dropped.
- **What follows for the figure.** The first-sentence p95 of `bench-2026-12-31.json` rests on 22 samples (`n` 22),
  not the 30 that §10.13 names.
- **Free evidence: the same 30 questions on S1.** `vmbench._queries` takes GA's first 30 dev items. Their outcomes in
  M3.9's three runs (the turns in the evaluation cache, outside git):
  - R1 (prompt version 1): 17 answered, 5 `low_confidence_partial`, 8 `ungrounded_no_context`;
  - R2 (version 2): 18 answered, 4 `low_confidence_partial`, 8 `ungrounded_no_context`;
  - R3 (version 2): 16 answered, 6 `low_confidence_partial`, 8 `ungrounded_no_context`.

  The 8 are the same 8 items in all three runs. All 8 reached Claude (each turn kept its reply and pack), so each was
  a `NO_ANSWER` abstention, not §6.3's floor.
- **Reading.** The deployed 8 match S1's 8 in number. The bench does not record which items ended `no-sentence` (its
  report keeps counts only), so the match per item is not shown. It is consistent with Claude answering `NO_ANSWER`
  on GA items it judged unanswerable from the pack. On S1 those are false abstains: 8 of GA's first 30 dev items.
- **Optional evidence not taken.** M4c.7a's R-2 could split the deployed 8 by `spend_calls` rows. It was not run: no
  production read is made while the driving session holds the Mac's heavy work.
- **Whether R6 covers it.** R6 measures false abstains on S1 (GA plus GS-T's proxies), not on the deployed corpus,
  whose documents differ (§10.13: "a latency sample only").
- **Findings.** Two readings for OPEN FINDINGS: the bench counts an abstention as `no-sentence` and never reads the
  `refusal` event; and 8 of 30 answerable GA dev items abstain by `NO_ANSWER` on S1 in every run. Neither is fixed
  here.
