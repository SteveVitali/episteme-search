# M3 exit report
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form (M0.9's; ADR-010): a stage exit report is `docs/build/readouts/<stage>-EXIT.md`, written by the last row of its
stage from the READOUT template. The `Criterion` section quotes §11.1's exit row. The `Evidence` section gives one line
per criterion, with its ticket, tests, the `date -u` of the read and the layer reached. The agent-drafted block holds
the verdict per criterion, the open deferrals scoped to the stage and the landing state read. Nothing here claims a
merge: the landing barrier is the operator's act (§11.1). M3.9 writes it as M3's last row (contract deliverable 11,
AC12). GATE-G2 reads it.

## Criterion (verbatim)
Spec §11.1, "Exit: all hold", row M3: "(1) The fake-client suites pass with egress blocked (REQ-C4-28). The canary
covers EP-05 and EP-06 in JSON and SSE, with the copy fixtures (REQ-B2-04). (2) Concurrency at the cap never exceeds it
(REQ-C1-15). At a zero budget, Ask and summaries answer 503 while search works (REQ-C4-20). (3) Counters rebuild to the
live values (REQ-C1-16), refunds work (REQ-C6-19), EP-15 equals the headers (REQ-C6-23). (4) Abstain floors and the
faithfulness judge are calibrated (REQ-D3-16, -11). R1 to R3 are reported. The rerank default is decided (REQ-D3-13).
Ask replay runs in CI (REQ-D3-23)."

## Evidence (per item: source, `date -u` of the read, layer reached)
Read 2026-12-21T20:03Z to 2026-12-21T22:45Z on the build machine, from the tree at `build/m3.9-answer-evaluation-run`
(1644456, ef30165 and the closeout commit), on a test database started from the recipe (`make testdb`, port 55436).
`make pytest` gave 4,313 passed and 2 skipped, plus 22 passed in the file run alone; `make contract` 350 passed, and
`shapes check --base origin/main` ok, 0 problems; `make canary` 8 passed. CI on PR #49 at ef30165: `test` pass (run
50892400266), `eval-replay` pass (run 50892400289).

- (1) Fake-client suites with egress blocked: every test process runs under `tests/support/netguard.py`
  (`block_process_egress`), so only loopback and Unix sockets connect. The Claude suites run on `tests/fakes/claude.py`
  (`tests/db/test_llm_call.py`, `test_claude_deadlines.py`, `test_ask_stream.py` (REQ-C4-28), `test_ask_turn.py`,
  `test_summary_endpoint.py`, `test_evaluation_claude.py`). Canary: M1.3's coverage file (`tests/canary/coverage.py`)
  is written by `make canary` to `build/canary/report.json` (git-ignored). It maps `endpoint:EP-05` and
  `endpoint:EP-06` to `tests/canary/test_canaries.py::test_document_canaries_reach_only_their_allowed_stores`, which
  runs EP-06 as JSON and as a stream and holds every copied sentence back (`_the_stream_held_every_copy_back`). Outcome
  `pass`, 8 tests, `failed: []` (2026-12-21T20:21Z). The copy fixtures are REQ-B2-04's (`tests/unit/test_ask_gate.py`,
  `tests/db/test_summary_endpoint.py`). Layer: fixture-verified.
- (2) `tests/db/test_llm_spend.py::test_concurrent_reservations_never_exceed_a_cap` (REQ-C1-15, M3.3).
  `tests/db/test_ask_turn.py::test_at_a_zero_budget_ask_is_a_503_and_search_works` and
  `tests/db/test_summary_endpoint.py::test_at_a_zero_budget_a_generation_is_a_503_and_the_cache_is_served`
  (REQ-C4-20, M3.4 to M3.7). Layer: fixture-verified.
- (3) `tests/db/test_metering.py::test_the_restore_gate_rebuilds_todays_counters` (REQ-C1-16, M3.1); the refund tests
  of `test_metering.py`, including `test_a_handler_500_and_a_503_refund_and_write_no_event` and
  `test_a_refund_names_the_day_it_charged` (REQ-C6-19); and
  `tests/db/test_usage_quota_headers.py::test_ep15_reports_the_counters_enforcement_uses_and_no_dollars_or_identity`
  and `test_the_429_threshold_agrees_with_ep15_and_the_header` (REQ-C6-23, M3.2). Layer: fixture-verified.
- (4) M3.9, on S1 with real models under the evaluation budget:
  - The abstain floors are in `eval/reports/m3.9-abstain-floors.json` and `config/llm.toml [ask]` (REQ-D3-16;
    2026-12-21, sitting 4). They were set with no Claude call.
  - The faithfulness judge (Terra, `gpt-6.1-terra` at effort low, prompt `faith-1`) is calibrated
    (`eval/reports/m3.9-judge-calibration.json`, 2026-12-21T22:17Z; REQ-D3-11). On 200 perturbations its sensitivity is
    0.925 (± 0.031). Against the two labelers' consensus on 173 sentences its specificity is 0.994 (± 0.010; n 170).
    Its citation agreement is 1.0 (n 261). All three checks pass, and the calibration book has a `pass` record. The 4
    sentences of HUMAN-H7 are left out, because the operator deferred H7.
  - R1 to R3 are reported in `eval/reports/m3.9-p1-r1.json`, `m3.9-p2-r2.json` and `m3.9-p2-r3.json` (2026-12-21T22:38Z;
    M3.8's schema and canary scan). Confirmed unsupported or contradicted: 0 in each run (184, 139 and 139 sentences).
    Citation precision is 1.0. No flag is unsettled.
  - The rerank default is decided: off, because the gate fails on `deep-detail` (`eval/reports/m3.9-rerank-gate.md`;
    REQ-D3-13; ADR-058).
  - Ask replay runs in CI on the rules alone: `eval/fixtures/ci/ask_verdicts.json` holds the rules (k 10, gate rules
    version 2, the cue list's hash) and no recordings, and `eval-replay` passes on it. The recordings are D-M3.9-4.
  - Layer: live-executed (S1), except for the recordings.

<!-- agent-drafted:begin sha256=9db906f256da5f796d6b0851869b92573518d4707cdeb7ee4e349133840c428f -->
**Reading (agent-drafted, M3.9, 2026-12-21T22:45Z): criteria 1 to 3 hold at the layers above. Criterion 4 holds except
its last sentence. Ask replay runs in CI, but on the rules alone and with no recorded Claude output (D-M3.9-4). Two
more caveats: HUMAN-H7's 4 sentences are outside the judge's consensus, and GS-U's true-abstain half is unmeasured.
This ticket's landing on `main` is the operator's act.**

- Criterion 4's "Ask replay runs in CI": `eval-replay`'s Ask replay is live and fails on any change of k, of the cue
  list or of the gate rules version (`tests/unit/test_eval_askreplay.py`). But none of R1's Ask packs lies inside the
  CI slice, so no Claude output is recorded yet (ADR-058 decision 7). Growing the slice is its own run.
- Criterion 4's calibration: the operator deferred HUMAN-H7 (GATE DECISIONS 2026-12-21T16:41:58Z), so the consensus
  leaves out the 4 sentences the labelers disagree on. The figures are over the other 173. The settlement is owed
  before GATE-G2, and a settled sentence that changes the consensus is read again with no new spend.
- REQ-C4-27 holds for the prompt that ships (version 2) under spec v1.5's number check (Q-106, ADR-059). Number drops
  are 0.77% and 0%, verbatim drops 0% and 1.54%, `max_tokens` stops 0, and line protocol 100%
  (`eval/reports/m3.9-counted-measures.json`, GA-X left out).
- R1 fails GA-X's check 6 on one item. R1 ran prompt version 1, which does not ship. R2 and R3 pass every check.

**Open DEFERRALS rows from the M3 stage** (`docs/tickets/DEFERRALS.md`, status cells read 2026-12-22T02:00:47Z):

| row | kind | owed by | before GATE-G2? |
|---|---|---|---|
| D-M3.9-2 | P | the operator (HUMAN-H7, 4 sentences); M3.9's return pass reads them again | yes |
| D-M3.9-4 | V | the CI recordings (a grown slice; M3.9's return pass or an inserted ticket) | yes: its text says before GATE-G2 |
| D-M3.9-5 | V | GS-U's Asks for the true-abstain half (a go for about 19 Asks) | yes: GATE-G2 row 5 |
| D-M3.9-6 | D | the operator (GS-M's verdict "reopen §5.8: P@5 below 0.6", on Luna's provisional labels; `eval/reports/m3.9-gs-m.json`) | yes: trigger GATE-G2 |
| D-M3.4a-1 | D | the operator (a ruling on §3.5.1's 6-hour age when the sweep replaces an `embed` job) | yes: trigger GATE-G2 |
| D-M3.4c-1 | V | REQ-E1-09's 10-run median read | no |

D-M3.9-3 (the number check and the Outlet line) closes with Q-106. D-M2.1-1 (GS-M's labels) closes with the GS-M
report: P@5 0.358 and nDCG@10 0.801 over dev + test, judged@10 0.950.

**Landing state.** This report claims no merge. PR #49 is open on `main` @ 9474792. The stage exits when it lands on
`main` by the operator's act (§11.1).
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority. -->

## Addendum 2026-12-30T12:02:53Z — criterion 4 re-read with HUMAN-H7's four sentences settled by the model (M3.9 return pass, claude-code/claude-opus-5-5/headless)

<!-- agent-drafted:begin sha256=6494ecec2ea8953a52a18ad58a93c488906cff4406eb5b3cb5cf63ca1d6db31a -->
Read 2026-12-30T12:02:53Z from the tree at `build/m3.9-return-pass-on-model-settled-labels`, with no vendor call: `es-eval answers calibrate` (no item left for the judge: 0 of 239) and `es-eval answers run-report` for R1, R2 and R3, run with no environment file (`--env-file /dev/null`), so no key was read. `eval/ledger.jsonl` holds 3,057 rows before and after.
- The 4 sentences the labelers disagreed on are settled by `model-settlement:claude-opus-5.5-xhigh@settle-model-1` (three blind Claude Opus 5.5 reads at `xhigh` each, the label at least two give): three `supported`; `ga-c0c87d80eb` unit 5 `partial`. This follows the operator's decisions in GATE DECISIONS 2026-12-30T07:35:59Z and 11:51:11Z and spec v1.11 (Q-113, ADR-090). They are model-labelled, not human-validated, and Claude also wrote the answers being judged. HUMAN-H7 stays open: an operator settlement replaces the model's when it comes.
- Criterion 4's calibration (`eval/reports/m3.9-judge-calibration.json`, 2026-12-30T11:58:22Z): the consensus holds 177 sentences (173 `supported`, 4 `partial`), and none is left out. Sensitivity 0.925 (± 0.031; n 200); specificity 0.994 (± 0.009; n 173); citation agreement 1.0 (n 267). All three checks pass, and `eval/calibration.jsonl` gains a `pass` record. The 2026-12-21 figures were n 170 and 261, with the 4 sentences left out.
- R1 to R3 (`eval/reports/m3.9-p1-r1.json`, `m3.9-p2-r2.json`, `m3.9-p2-r3.json`): 0 confirmed unsupported or contradicted sentences in each run (184, 139 and 139); citation precision 1.0; 0 unsettled flags. The estimator's miss rate now reads 176 calibration sentences (172 before). Each report's banner names the labeler value and states the disclosure.
- This replaces, for the model's part only, the caveat above that "HUMAN-H7's 4 sentences are outside the judge's consensus". The operator's settlement (M3.9 AC11, D-M3.9-2) is still owed. No other criterion, figure or row above changes.
This addendum reports facts only. It ticks no box, is not a signature, and leaves `Status:` as it was. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->
