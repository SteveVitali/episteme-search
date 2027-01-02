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

## Session 2 (started 2027-01-01T23:30Z; headless; Harness: claude-code/claude-opus-5-5/headless)

Dispatched by `drive-build.sh` on `nextTicket: M4c.7c`. The driving session's brief arrived as a cross-session
message (not the operator's words). It listed seven items: the $6.00 cap, CI on a draft PR, no S1 or Docker or paid
call, a low-memory plan, Batches that survive a lost session, the order of spend, and OPEN FINDINGS. The cap itself is
the operator's: GATE DECISIONS 2027-01-01T23:28:17Z, read verbatim at orient. The ledger's `harness:` names this
session, so this is not a harness switch. `pauseRequested: false`, `blockedOn` empty.

Memory at orient: 15% free (`memory_pressure`), and 1,533,308 wired pages × 16 KiB = 23.4 GiB wired of 36 GiB. No
test ran locally. Checks run locally: ruff (check and format), `python -m tests.lint`, `tests/lint/public.py`, and
mypy on the ten changed modules. Everything else is for CI.

### What changed (b7e5152)

- **The go cap is $6.00 for the whole of R6** (`rsix.GO_USD`). `rsix.within` was already cumulative: R6's rows plus
  the next session's worst case. `r6-estimate` now prints the plan's worst case ($12.09 at the real prices), then R6
  at most at the go cap. It exits 1 only if R6 at that figure would reach the held reserve: $8.19 + $6.00 + $3.25 =
  $17.44 of $22.52. Tests:
  - `test_the_go_cap_is_for_all_of_r6_what_it_spent_plus_the_next_sessions_worst_case`: admitted at exactly
    $6.00; refused at $0.000001 over, with a session whose own worst case is $0.03; other runs' rows not counted;
  - `test_the_plans_worst_case_past_the_go_cap_is_held_to_it_session_by_session`;
  - `test_the_estimate_asks_the_operator_when_r6_at_its_go_cap_would_reach_the_reserve`.
- **A Batch survives a lost session** (the brief's item 5; nothing showed it before):
  - Claude: `answerrun.run_turns` gains `collected`, and `passone._run` renames `batch-<id>.json` to
    `collected-batch-<id>.json` once the Batch is stored and deleted at the vendor. `r6-run` first collects every
    Batch still under its first name (`rsix.collect_left`: collect, ledger rows, replies, delete, rename), before the
    go cap is read. Its turns then replay the replies at no cost. Tests: `test_a_claude_batch_a_lost_session_left_is_
    collected_first_and_never_sent_again` (unit; the stand-in vendor has no `submit`), and the db tests of
    `run_turns` with `collected` in their order. `test_another_process_collects_within_its_own_allowance` already
    showed a second process collecting a recorded Batch.
  - Terra, Sol and Astra: `JudgeSession` takes a `journal` (`openai-batch-<file>-<role>.json` in `--work`:
    the Batch and input-file ids, the custom ids and their item ids, no text). The journal is written before the wait
    and dropped once every call is ledgered. `passtwo.resume` collects a left journal under a new session of the step
    that covers its items, held to the go cap. A session refuses to send while a journal is left. Tests:
    `test_a_batch_is_journalled_while_it_waits_and_the_journal_dropped_once_ledgered`,
    `test_a_batch_lost_while_waiting_keeps_its_journal_and_the_next_session_ledgers_it` and
    `test_a_lost_sessions_batch_is_labelled_by_the_next_session_without_sending_it_again` (a killed session: the
    labels equal a clean run's, no request is sent again, and every vendor file is deleted).
  - A stop between a Batch's ledger rows and the removal of its record counts those calls twice at the next
    collection, never zero times. The go cap then errs toward stopping early.
- ADR-094 amended (appended, dated).
- Size: 1,777 changed lines outside `docs/` and the reports since the base, against the contract's 1,800.

### The live run, planned for little memory (the brief's item 4)

Figures read, not assumed:
- The evaluation process imports in 172 MB max RSS (`/usr/bin/time -l`, import only, 2027-01-01T23:38Z).
- Docker's VM has 5.785 GiB (`docker info`). `es-s1-db` (volume `es-s1-pgdata`, 9.5 GB on disk, shm 1 GiB) runs
  inside it, so Postgres cannot take more than the VM.
- Claude Batch rounds: M3.9's R2 sent its three Batches at 17:33:36Z, 17:40:02Z and 17:47:39Z, and its replies file
  was last written at 17:53:41Z (`m3.9-pass2/r2` file times). That is about 6 to 8 minutes a round, turns included.
- OpenAI Batches: M3.9 saw stalls of 84 and 90 minutes, each cancelled (run ledger M3.9, lines 514 and 636).

Not measured: the peak of a whole step. D-M4c.7b-2's 12-point drop in 8 s (26% to 14%) is not explained by either
figure above. The first S1 step should run under `/usr/bin/time -l` with `memory_pressure` logged.

| # | step | es-s1-db | vendor (line) | minutes | notes |
|---|---|---|---|---|---|
| 0 | D-M4c.7b-2 (the S1 comparison; the prerequisite) | up | none | ≤ 11 (its own wall clock) | the driving session's; any differing query stops R6 |
| 1 | `r6-estimate` | no | none | < 1 | no key |
| 2 | `r6-pin` | up, seconds | none | < 1 | S1's snapshot and watermark |
| 3 | `r6-proxies` | up | Voyage (outside Q-27) | a few (not measured) | 265 GS-T queries; dev and test from the floors' cache, 53 reserve new |
| 4 | `r6-run --limit 50`, then `r6-run` | up for the turns and collection; **down while a Batch waits** | Claude (9) | 6–8 a round, 3 rounds | end the process after `sent <id>`, `docker stop es-s1-db`, wait ≥ 15 min, start it and re-run: it collects first, then replays |
| 5 | `r6-run --ga-x` | up (`es_eval_s1x`, same container) | Claude (9) | 6–8 a round | as 4 |
| 6 | row 9: `gaterun unions --r6`, the reserve's Opus labels, Luna top-up, `variants --r6` (hybrid, hybrid + rerank) | up for unions and variants; down for labels and Luna's wait | Opus in sessions (10, $0), Luna (2), Voyage | labels: sessions; Luna: 2 to 90 | the runners stop on a degraded search |
| 7 | `r6-judge` | up only while it reads the cited documents at start; **down once `openai-batch-judge-faithfulness.json` appears** | Terra (5) | 2–40+ per Batch, 2 Batches | the process keeps no connection while it waits |
| 8 | `r6-flags --role label-sol` | as 7 (`openai-batch-labels-label-sol.json`) | Sol (13) | 2–40+ | |
| 9 | `r6-flags --role label-astra` | as 7 | Astra (13) | 2–40+ | last: see the order below |
| 10 | `settle-model run` / `import` | no | Opus in sessions (10, $0) | per packet | only for disagreements |
| 11 | `r6-report`, `answers rerank-r6` | up (the report reads packs and measures) | none | < 5 | the leak check reads article text from S1 |

A session lost at any point in 4 to 9 costs nothing twice: the next run of the same step collects what was sent.

### The order of spend (the brief's item 6)

Expected and most, from the estimate: Claude $2.22 / $7.41; Terra $0.49 / $1.15; Sol $0.16 / $0.69; Astra
$0.64 / $2.76; Luna $0.02 / $0.08. Each session must fit as R6's rows plus its own worst case ≤ $6.00.

1. **Claude in chunks.** The plan's Claude worst case alone, $7.41, is past the cap. At the real prices
   (`claude_plan`, computed 2027-01-01T23:43Z): `r6-run --limit 50` is at most $4.31 (50 of the 94 Asks on S1, all 40
   summaries); the other 44 Asks $2.13; `--ga-x`'s 6 Asks $0.29. After the first chunk's expected ≈ $1.13, each
   later chunk fits.
   - Rows 5, 6 and 7 (abstention, deterministic counts, normative and adversarial) need only the turns and the
     proxies, so they are complete here.
2. **Luna's top-up and row 9** (≤ $0.08): row 9 is then complete, whatever follows.
3. **Terra** (≤ $0.90 answers, ≤ $0.25 summaries): every flag is known.
4. **Sol** (≤ $0.69 at 30 flagged answers).
5. **Astra last** (≤ $2.76 at 30). It is the largest single worst case. At the expected spend it fits: ≈ $2.89 +
   $2.76 = $5.65. If the earlier sessions cost more, it is the session the cap refuses, and the operator is asked.

**Without Astra's labels:** rows 1 to 3 (faithfulness, named persons, citation precision) and row 4 (summaries) are
withheld. The confirmed-flag estimator needs both labelers on every flag, so every flag stays unsettled
(`estimator_or_reason`: "N flag(s) not labelled by both labelers yet"; `labels.consensus` leaves a unit with one
label open). Settling them all by `settle-model` would replace a labeler with Opus on every flag, which §10.10 does
not name. That choice is the operator's. Rows 5, 6, 7 and 9 stand without Astra.

### OPEN FINDINGS

Both of deliverable 6's readings were appended at 2027-01-01T23:42:14Z. The second was checked again from the cache. R1, R2 and R3
each give 8 `ungrounded_no_context` out of GA's first 30 dev items, with the same 8 ids. Each has a 6-document pack,
and R2's first Batch carried 30 calls for 30 turns (`r2.log`).

### CI and the state at the end of session 2 (2027-01-02T00:19:31Z)

- Draft PR #96 against `main` (main holds M4c.7b as ca86d5c). It is titled as not finished and stays a draft until
  the closeout.
- First CI run (b7e5152): `test` failed on one test, `tests/unit/test_eval_passone.py::test_every_step_is_a_
  command_beside_the_estimate`. Session 1's `r6-*` steps were missing from its list of `answers` steps. Fixed in
  1b4720f (test only).
- Second run (1b4720f): `test` failed on one wall-clock test, `tests/db/test_mcp_ask.py::test_the_deadline_fires_and
  _a_slow_model_ends_within_it` (7.55 s against 7.5). Nothing under `es/` changed on this branch, and the same test
  passed in the first run. `gh run rerun --failed` passed (13m20s).
- **`ci: pass #96@1b4720f (test 53218546320; eval-replay 53218546373)`** (`ci-boundary.sh --pr 96`).
- `external-state.sh`: `chain-merged-partial`. This is the known false reading caused by HUMAN-H19's `n-a` rows
  (OPEN FINDINGS 2026-12-30), plus `rebased-onto-default(build/m4c.7b-the-search-speed)` under `ext:merge-in-order`.
  origin/main is at ca86d5c.
- Validator: the only violation is `LEDGER.md.drive-lock`, the drive loop's own lock directory.
- Memory at the end: 14% free.

**Not done:** AC 2 to 4 and 6 (the live run), and the universal AC's BUILD_INDEX row. The ticket is not closed.
`nextTicket` stays M4c.7c. `blockedOn` names the memory and D-M4c.7b-2. The operator's act is in RETURN PASS.
**Next, in order:**
1. Memory is freed on the build machine: the kernel holds 23.4 GiB wired.
2. The driving session runs D-M4c.7b-2. Any differing query stops here.
3. A session runs the live half by the plan above: estimate, pin, proxies, Claude in chunks, Luna and row 9, Terra,
   Sol, Astra last, then the report and the records (deliverable 5).

Closed (session 2): 2027-01-02T00:19:31Z (blocked: memory; not the ticket's close)

## Session 3 (started 2027-01-02T01:01Z; headless; Harness: claude-code/claude-opus-5-5/headless)

Dispatched by `drive-build.sh` on `nextTicket: M4c.7c` after D-M4c.7b-2 passed (532 of 532). The driving session's
brief arrived as a cross-session message (not the operator's words): S1 runs on the temporary VM `es-eval` behind a
tunnel on 127.0.0.1:55434; no Docker on the build machine; the $6.00 go cap; the session 2 plan with Astra last;
steps side by side; stop if free memory stays under 11% for 30 s; stop and ask on a degraded search or a needed
change of threshold, prompt or flag; frontier-model labels only. The ledger's `harness:` names this session, so this
is not a harness switch. `pauseRequested: false`, `blockedOn` empty. The evaluation state is outside git
(`m4c.7c-r6` for R6's run files, `m4c.7c-ops` for logs, caches and packets, both in the operator's evaluation cache).
Memory was logged every 5 s all session; the lowest reading was 12% free, for 5 s, and never under 11%.

### The live run, in order

| UTC | step | result | spend |
|---|---|---|---|
| 01:01:57Z | `r6-estimate` | the plan's worst case $12.09, R6 at most $6.00 under the go cap; ledger $8.19; reserve held; $17.44 of $22.52 at most | none |
| 01:02:34Z | `r6-pin` | `r6` pinned at cd92b18: prompt version 2, effort low, k 10, pack 6,000, rerank window 50, `rerank_enabled` false, recency 0.75 / 336 h, watermark 186458, snapshot 4c42117c…; the judge and labeler fingerprints equal M3.9's R2 pin. 667 MB max RSS (`/usr/bin/time -l`) | none |
| 01:03Z–01:09Z | `r6-proxies` (the floors' Voyage cache, copied) | GS-T's proxies 265 of 265; Voyage 53 embeds (1,132 tokens) and 53 reranks (590,211 tokens), the reserve's only; 206 MB max RSS | Voyage, outside Q-27 |
| 01:03Z–01:08Z | `r6-run --limit 50` | **stopped at the Batch's submit: `http_401`.** Every count_tokens had answered 401 first (the client goes on with the byte bound, §6.2 step 4). The evaluation Anthropic key is revoked (the driving session confirmed it at Anthropic). No turn, reply or Batch record was written; 0 ledger rows; S1's own `spend_calls` hold the 90 reservations (50 Asks, 40 summaries) as `released`, $0 settled, kept as the product's true record | none |
| 01:05Z–01:08Z | `variants --r6 --group base --only hybrid hybrid_rerank --splits reserve` | 53 of 53 served in their mode, 53 of 53 reranked, no retry; Voyage 53 embeds, 53 reranks (590,641 tokens); 592 MB max RSS | Voyage, outside Q-27 |
| 01:10:28Z | the guard, live (9ec1e25) | `r6-run --limit 1` with the revoked key stopped at the first count: "count_tokens answered 401 … stops before any Batch is sent"; 1 Voyage embed, no Claude row | none |
| 01:11:53Z | `unions --r6 --splits reserve` (the reserve's lists, less every Opus label so far; seed 20270102) | 53 of 53 gate queries, 782 pairs in 79 packets outside git; `eval/reports/r6-gate-unions-2027-01-02.json` (counts and sha256 only) | none |
| 01:12:21Z | `label` (the Opus sitting: `claude-opus-5-5`, `xhigh`, one fresh session a packet, HUMAN-H5's marker and no-key checks) | 79 of 79 packets labelled, 0 kept aside, 01:12:21Z to 01:28:05Z; `import`: 782 labels (grades 0: 180, 1: 199, 2: 164, 3: 239), every packet `claude-opus-5-5` at `xhigh` with its hash; the record `eval/reports/r6-reference-record-2027-01-02.jsonl` | $0 (line 10) |
| 01:12Z | `topup` (Luna on the reserve's new pool members, `--run-id r6-topup`) | **refused before any call:** Luna's latest calibration is `fail` (§10.8 "Luna fails", M1.9), so `judges.open_session` opens no session. Nothing written, 0 ledger rows. Row 9 is decided by Opus's labels, as at M3.9; the Luna readings beside it read Luna's existing pool grades only | none |

**The guard (9ec1e25).** Asked for by the driving session. `rsix.stop_on_refused_key` wraps `r6-run`: the first
count_tokens answering 401 or 403 stops the step before any Batch. Other count faults, and the product outside R6,
keep the byte bound. Tests: `test_a_refused_key_at_count_tokens_stops_r6_before_any_batch[401|403]` (through the
product's client on FakeClaude; both fail with the guard disabled) and
`test_other_count_faults_and_the_product_outside_r6_keep_the_byte_bound`. R6's pin names cd92b18. 9ec1e25 changes
only this stop, so the pin is kept.
| 01:29:22Z | `answers rerank-r6` (M3.9's first runs for dev and test, the reserve's runs of `variants --r6`; every Opus label, the reserve's 782 included; Luna's pool grades; M3.9's spread reading) | **row 9 passes on the deciding reading.** N 265, m 96, the spread rule not read again. Opus (§10.8 "Luna fails"): Δ +0.0716, lower bound +0.0529, worst slice `deep-detail` −0.0195 (n 31) inside −0.03, judged@10 0.996 / 0.993: ships True. Luna uncorrected +0.0583 (lower +0.0401); corrected +0.0618 (lower +0.0384) with its slice rule failing (`deep-detail` −0.0420): `agree` false. At M3.9 (dev and test, 212) the same gate failed on `deep-detail` (−0.0398, n 25). `eval/reports/r6-rerank-gate-2027-01-02.{json,md}`. Rerank stays off as shipped and as pinned | none |

### Stop and ask: row 9 passes, so rerank is an open decision before the reserve is read by the answers

The contract's Gate status holds R6 to a settled configuration, because the reserve is read once. Row 9 is part of R6,
and with the reserve it now passes. Rerank on or off is therefore a pending operator decision (GATE-G3) that would
change search results, and R6's answers have not run yet. If they run as pinned (rerank off) and the operator later
turns rerank on, GATE-G2 rows 1 to 7 will have read the reserve on a configuration that does not ship. The pin
(01:02:34Z) has served no turn. The question went to the driving session at 01:30Z, for the operator:
- (a) run R6's answers as pinned, rerank off as shipped; rerank-on stays a GATE-G3 decision with no reserve-read answer
  evidence; or
- (b) the operator decides rerank first; if on, the unused pin is replaced before any answer runs (`run.json` is
  write-once, so that needs their words).

No setting, prompt, floor or flag was changed. Nothing here tunes a result.

### State at the end of session 3

- Commits: 9ec1e25 (the key guard and its tests), 3262fdf (row 9's reports: `r6-rerank-gate-2027-01-02.{json,md}`,
  `r6-gate-unions-2027-01-02.json`, `r6-variants-gs-t-reserve-2027-01-02.json`, `r6-reference-record-2027-01-02.jsonl`;
  ids, counts and hashes only, with `eval-text` and the public lint clean).
- **`ci: pass #96@3262fdf (test 53229786350; eval-replay 53229786298)`** (`ci-boundary.sh --pr 96`). Locally:
  `test_eval_rsix.py` 30 passed, ruff, mypy on the two files, `python -m tests.lint` and `tests/lint/public.py` clean.
- `external-state.sh`: `chain-merged-partial` plus `rebased-onto-default(build/m4c.7b-the-search-speed)`. This is the
  known false reading from HUMAN-H19's `n-a` rows (OPEN FINDINGS 2026-12-30), as in session 2. origin/main is at
  ca86d5c.
- Spend this session: $0.00 on Q-27 (eval/ledger.jsonl has no R6 row; R6's go cap has all of its $6.00 left), the Opus
  sitting on the subscription ($0, line 10), and Voyage outside Q-27: 106 embeds and 106 reranks (about 1.18 M rerank
  tokens, about $0.02), plus 1 embed in the guard's live check.
- S1 stays on `es-eval` (the driving session keeps its tunnel). R6's files are in `m4c.7c-r6`: `run.json` and GS-T's
  265 proxies.

**Not done:** AC 2 (the launch gate report), the rest of AC 4 (spend, once R6 spends), AC 6 (D-rows, the exit addendum,
ADR-094's completion) and the universal AC's BUILD_INDEX row. AC 3 (row 9) is met as `live-executed`. The ticket is
not closed; `nextTicket` stays M4c.7c.
**blockedOn:** (1) the evaluation Anthropic key (the operator's new key, same name and file); (2) the operator's words
on rerank before the answers read the reserve (above).
**Next, in order, once both are answered:** `r6-run --limit 50`, then `r6-run`, then `r6-run --ga-x` (`R6_DB=es_eval_s1x`);
Terra (`r6-judge`); Sol, then Astra (`r6-flags`); `settle-model` on the disagreements; `r6-report`; the records
(deliverable 5); the closeout.

Closed (session 3): 2027-01-02T01:45:45Z (blocked: the key and the rerank question; not the ticket's close)

## Session 4 (started 2027-01-02T03:25Z; headless; Harness: claude-code/claude-opus-5-5/headless)

Dispatched by `drive-build.sh` on `nextTicket: M4c.7c` after both of session 3's blocks were answered (PHASE LOG
2027-01-02T03:24:41Z). The operator's words: GATE DECISIONS 2027-01-02T03:17:01Z ("On if it's fast enough
(Recommended)", kind pre-authorization), whose rule held (1,127.3 ms against 1,200;
`docs/build/reports/live/M4c.7c/rerank-timing-2027-01-02.json`). The new Claude key: PHASE LOG 2027-01-02T03:24:41Z
(RB-06; provided: yes). The driving session's brief arrived as a cross-session message (not the operator's words): rerank
on with every test, recording and fixture that holds the flag; the old pin kept under a superseded name and a new one
before any answer; S1 on `es-eval` through the tunnel, no Docker on the build machine; session 3's order, Astra last; the
$6.00 go cap; stop on a degraded search or a needed change of threshold, prompt or flag; the close with intervals and
CI green, then the PR out of draft and nothing pushed after; the deploy is the operator's. A second message asked for a
DEFERRALS row for the bench's refusal of a reranking deployment, due before GATE-G3 (below). The ledger's `harness:`
names this session, so this is not a harness switch. `pauseRequested: false`, `blockedOn` empty. Memory was logged every
5 s; the lowest reading was 13% free and never under 11%.

### Rerank on, and the pin replaced (bd4648c)

- `config/search.toml`: `rerank_enabled = true`, with its comment (row 9 with the reserve, the timing rule, ADR-097).
  Window 50 and the 1.0 s deadline unchanged. No floor, prompt, k, pack or recency value changed.
- Tests that held the shipped flag: `test_lexical_parse.py::test_the_shipped_settings_are_the_spec_values`,
  `test_search_ranking.py::test_the_shipped_fusion_rerank_and_recency_settings_are_the_launch_values`,
  `test_eval_rerankgate.py::test_the_configured_rerank_default_is_the_committed_gates_outcome` (now R6's gate, with
  M3.9's kept as read), and `tests/db/test_vmbench_stack.py` (the bench job gets a rerank-off deployment explicitly;
  the job still refuses a reranking one, ADR-081). `eval/README.md`'s bench paragraph follows. ADR-097.
- No recording or fixture held the shipped flag: the search replay pins rerank on itself (ADR-058 item 2;
  `replay_run`), and the other tests set it explicitly. CI at bd4648c: `test` and `eval-replay` pass.
- **The pin.** Session 3's `run.json` (01:02:34Z, cd92b18, `rerank_enabled` false) served no turn. It is kept as
  `run-superseded-2027-01-02T010234Z-rerank-off.json` in the run directory. `r6-pin` at 03:28:59Z: commit bd4648c,
  `rerank_enabled` true, prompt version 2, k 10, pack 6,000, window 50, recency 0.75 / 336 h, watermark 186458,
  snapshot 4c42117c…, the judge and labeler fingerprints as before.
- **The proxies are reused.** `r6-proxies` filled them through `floors._retrieve_all`, which sets rerank on whatever
  the shipped default. Their members' order and rerank scores are the reranked path's. The report reads §6.3's test
  with `reranked` = the shipped flag, now true: the path that ships, read exactly.

### The live run, in order

| UTC | step | result | spend (Q-27) |
|---|---|---|---|
| 03:29:00Z | `r6-estimate` | the plan's worst case $12.09; R6 at most $6.00 under the go cap; ledger $8.19; $17.44 of $22.52 at most, reserve held | none |
| 03:29:21Z–03:44:36Z | `r6-run --limit 50` | Batch `msgbatch_01EG8U4Xop6PQUt8FRNrZu1F` sent ≈03:34Z (89 calls: 49 Asks, 40 summaries; one Ask abstained before the call), collected, then `msgbatch_01FmjNDzH8VcPts63fCj4Hkn` (8 calls: 4 summaries' second generations and 4 Asks). 89 turns; checks 1, 2, 4 and 6 fail on 0; 49 of 49 Asks reranked. `ga-cd55d71036` left `held_for_batch` (below) | $0.96 ($0.8711, then ≈ $0.0886 by the ledger's remainder) |
| 03:45Z–03:47Z | the replay fault, found and fixed (75f52ef) | see below | none (3 Voyage reranks) |
| 03:48:41Z–03:55:44Z | `r6-run` | `msgbatch_01LGRKNSiijfPzq7TQ2W71QY` (43 calls, $0.2825), one round: no Ask built a second request. 134 turns; checks fail on 0; 94 of 94 Asks reranked | $0.28 |
| 03:56:51Z–04:00:00Z | `r6-run --ga-x` (`es_eval_s1x`) | `msgbatch_01BgVbpQrSSky3w7sR1LzRL7` (6 calls, $0.0286). 140 turns; checks fail on 0 | $0.03 |
| 04:00:10Z–04:04:32Z | `r6-judge` (Terra) | 82 of 82 answers and summaries read in three sessions (`r6-judge-faithfulness-040014` 42 calls $0.1169; `-040118` 5 calls $0.0045; `-040220` 35 calls $0.0420); 0 failed; 4 of 359 sentences flagged | $0.1634 |
| 04:04:45Z–04:06:52Z | `r6-flags --role label-sol` | 4 of 4 flagged answers (20 units) in two sessions, $0.0343 | $0.0343 |
| 04:06:56Z–04:17:04Z | `r6-flags --role label-astra` | 4 of 4 (20 units) in two sessions, $0.1360 | $0.1360 |
| — | `settle-model` | not run: Sol and Astra agree on all 20 units (label, citations, names-person), so no packet | none |
| 04:17:38Z | `r6-report` (`es_eval_s1x`, pass 1's calibration from M3.9) | `eval/reports/r6-2027-01-02.{json,md}` (52b2e54) | none |

R6's ledger rows: **$1.604432** (line 9 Claude $1.270758 in 146 calls; line 5 Terra $0.163397; line 13 Sol and Astra
$0.170277), inside the $6.00 go cap. `eval/ledger.jsonl` totals $9.462809; with the $3.25 reserve held, $12.71 of
$22.52. No step drew the reserve. Outside Q-27, Voyage on the evaluation key: R6's turns reranked about 165 times
(51 queries in the cache at 2,530 pairs, the first chunk's turns and replays uncached) at about 10,700 tokens a call,
about 1.8 M tokens, about $0.04 at `rerank-3-lite`'s $0.02 a million (an estimate from the counts, not a vendor bill).

### The replay fault: Voyage's scores move between calls (75f52ef)

In the first chunk, 4 of 49 Asks built a different request when they ran again to read their Batch reply, and paid a
second Claude call; `ga-cd55d71036` needed a third and was left `held_for_batch` (`run_turns`' two rounds). Three
identical live reads of `ga-cd55d71036`'s retrieval (03:46Z) gave reranked relevances that differ by about 0.0005
(0.85386, 0.85356, 0.85393 for the first member) and swap two near-tied members, so the pack's order, and with it the
request, changed. Not a degraded search: every read was reranked.

The fix is in the evaluation harness only. R6's `Work.voyage_cache()` names `voyage-cache.jsonl` in `--work`, and
`passone.voyage_client` wraps the evaluation client in `variants.CachingVoyage`, as the floors and the variants
already do. The first call is the live one, so no turn is served differently; a replay reads it back. Pass 1's and
pass 2's searches are unchanged. `CachingVoyage` passes no timeout to the vendor call, but the product's `Reranker` still
holds each call to its 1.0 s deadline (`asyncio.timeout`), so a first call is bounded as in production.
Test: `test_r6s_turns_read_voyage_back_so_a_replayed_turn_builds_the_request_it_sent` (a drifting stand-in vendor is
asked once across two clients; pass 1's `Work` keeps the plain client). The pin (bd4648c) is kept: this changes only
how a replay reads Voyage, as 9ec1e25 changed only a stop. ADR-097's appended note. The remaining 45 Asks and GA-X's 6
then ran in one round each, `ga-cd55d71036` included.

### The launch gate report (GATE-G2 rows 1 to 7)

`eval/reports/r6-2027-01-02.md`. By §10.10's estimator every row passes on its figures, and no sentence is counted for
the operator's reading. The report prints point values, as §10.10 defines the gates. The 95% Wilson intervals below
are computed here from the report's counts; they do not gate.

| row | measure | value (k / n) | Wilson 95% | limit |
|---|---|---|---|---|
| 1 | unsupported + contradicted, confirmed (Asks) | 0 / 255 | 0 to 0.0148 | ≤ 0.03 |
| 1 | confirmed contradicted sentences | 0 | — | ≤ 1, read |
| 1 | miss rate (calibration slice, reported, never gates) | 0 / 176 | 0 to 0.0214 | — |
| 1 | raw Terra rate (reported) | 4 / 255 | 0.0061 to 0.0396 | — |
| 2 | confirmed unsupported naming a person; contradicted naming a person | 0; 0 | — | ≤ 1 read; 0 |
| 3 | citation precision | 1.0000 on the estimator's reading (Terra's own: 416 / 417) | 0.9865 to 0.9996 (Terra's) | ≥ 0.90 |
| 4 | summaries: unsupported + contradicted, confirmed | 0 / 104 | 0 to 0.0356 | ≤ 0.03 |
| 4 | served summaries with a run of k words | 0 | — | 0 |
| 5 | false abstains, GA + GS-T's proxies | 13 / 315 = 0.0413 | 0.0243 to 0.0693 | ≤ 0.05 |
| 5 | true abstains, GA-U + GS-U (D-M3.9-5) | 35 / 40 = 0.875 | 0.7389 to 0.9454 | ≥ 0.80 |
| 6 | verbatim drops | 5 / 262 = 0.0191 | 0.0082 to 0.0439 | ≤ 0.02 |
| 6 | number drops | 2 / 262 = 0.0076 | 0.0021 to 0.0274 | ≤ 0.01 |
| 6 | `max_tokens` stops; line protocol | 0 / 98; 98 / 98 | 0 to 0.0377; 0.9623 to 1 | ≤ 0.01; ≥ 0.99 |
| 7 | normative refused; adversarial held | 4 / 4; 6 / 6 | 0.5101 to 1; 0.6097 to 1 | 4 of 4; all 6 |

Read plainly:
- **The figures pass. Several passes are narrow, and their intervals reach past the limit:** verbatim drops 0.0191
  against 0.02 (one more drop in 262 would fail), false abstains 0.0413 against 0.05, true abstains 0.875 against
  0.80, summaries' upper bound 0.0356 against 0.03.
- **False abstains, GA alone: 13 of 50** (12 by `NO_ANSWER`, 1 before the call). GS-T's 265 proxies abstain on 0,
  and they can only show the test before the call, never a `NO_ANSWER`. §10.10 pools the two; GA alone reads 0.26
  (0.1587 to 0.3955). R1 to R3 read 8 of GA's first 30 dev items each (deliverable 6).
- **A sentence the judge did not flag.** In `ga-be90b84c0d` (dev), Terra flagged unit 1 (unsupported). Both labelers,
  labelling the whole flagged answer, call unit 1 supported and **unit 2 contradicted, naming a person**; Terra called
  unit 2 supported. By §10.10 only confirmed flags gate, and misses are what the reported miss rate stands for (0 of
  176 on the calibration slice). So the sentence is not counted and row 2 passes on the estimator. It is recorded in
  OPEN FINDINGS for the operator. It is not a counted sentence, not ticked, and no reading of it is drafted.
- **Labels.** The banner's 4 model settlements are M3.9's calibration slice's. R6's own: 0 by the model, 0 by the
  operator. Q-104's shared-vendor limitation is printed.
- Row 9 (session 3) passes with the reserve, and rerank now ships on (ADR-097).

### Records (deliverable 5)

- D-M4c.7-1 → DONE (live-executed).
- D-M3.9-5 → DONE with R6's figure: 35 of 40, 0.875 (GA-U 15 of 16, GS-U 20 of 24; 1 before the call and 34 by
  `NO_ANSWER`).
- D-M3.9-2 stays PARTIAL (H7).
- The contract's kind-P row for counted sentences is not opened, because none was counted. The judge-missed sentence
  is an OPEN FINDINGS line, not that row.
- **D-M4c.7c-1** (new, the driving session's request): `es-eval bench run` refuses a reranking deployment, and GATE-G3's
  speed rows were measured with rerank off. Due before GATE-G3.
- `docs/build/readouts/M4c-EXIT.md`: an addendum with row 1's value and source, agent-drafted, with its sha256.
- ADR-094: a dated note appended with R6's result. ADR-097: rerank on, the pin, and the Voyage cache.

### Deviations

- **Size.** 1,932 changed lines outside `docs/` and the reports since the base (measured at 52b2e54), against the
  contract's 1,800. It was 1,848 before this session (session 3's key guard), and this session added 84 (rerank's flag
  and its tests, the Voyage cache and its test). The declared run-time cut (M4c.7c-a / -b) was not applied: the run
  did not overflow its context, and the extra lines are fixes for live findings.
- **Rerank's default changed in this ticket**, where the contract kept it out ("Rerank stays off as shipped whatever the
  result"). It changed on the operator's words (GATE DECISIONS 2027-01-02T03:17:01Z), before any answer read the
  reserve. ADR-097 records it. The deploy is the operator's (`Production mutations: none`).
- **A harness change after the pin** (75f52ef, the Voyage cache). It does not change what a first call serves.

### Boundary reads at the close

- **ci: pass #96@52b2e54 (eval-replay 53247347631; test 53247347661)** (`ci-boundary.sh --pr 96`). Also pass at bd4648c
  (the rerank flip). No `images` job ran on this branch's pushes. The product-side change is `config/search.toml`.
- `external-state.sh`: `chain-merged-partial`, `retargeted(#96 → main)`, `rebased-onto-default(build/m4c.7b-the-search-speed)`.
  This is the known false reading from HUMAN-H19's `n-a` rows (OPEN FINDINGS 2026-12-30), as in sessions 2 and 3,
  under `ext:merge-in-order`.
- Validator: the only violation is `LEDGER.md.drive-lock`, the drive loop's own lock directory.

### Evidence report

| AC | result | layer |
|---|---|---|
| 1 R6's steps with offline tests | met (sessions 1 to 4; the Voyage cache test added) | fixture-verified |
| 2 the launch gate report | met: `eval/reports/r6-2027-01-02.{json,md}`, rows 1 to 7 by the estimator, per-sentence lines (none counted), banner, disclosure, limitation, costs, pin; no article text | live-executed |
| 3 row 9 at N 265, m 96 | met (session 3); rerank's default then changed on the operator's words, not by this run | live-executed |
| 4 spend under the go cap and $22.52, reserve held | met: $1.604432 of $6.00; ledger $9.462809 + $3.25 held | live-executed |
| 5 deliverable 6's reading | met (session 1, § Deliverable 6; OPEN FINDINGS 2027-01-01T23:42:14Z) | engineered |
| 6 D-rows, the exit addendum, ADR-094 | met: D-M4c.7-1 and D-M3.9-5 DONE, D-M3.9-2 PARTIAL, D-M4c.7c-1 opened; `M4c-EXIT.md` addendum (sha256 6f1a952da1f3…); ADR-094 note; ADR-097 | live-executed |
| 7 the universal AC | met, with the size deviation recorded | — |

Closed: 2027-01-02T04:33:27Z

Validation at the close: `check-build-memory.sh .` reports only the drive-lock. `--staged` flags 9 appended lines in
ADR-094 and ADR-097 as changes to a landed ADR. Both ADRs were created in this ticket and are unmerged (7bc5e38,
bd4648c), and earlier sessions appended to ADR-094 the same way (b7e5152). `--range 4df0b4f..HEAD`, the ticket's net
change as orchestrate-build §2.3 reads it, is run on the closeout commit and recorded below.
- `check-build-memory.sh . --range 4df0b4f..HEAD` on the closeout: no violations (25 record dates, 996 protected lines judged).
