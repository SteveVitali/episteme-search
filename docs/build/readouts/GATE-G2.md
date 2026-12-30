# GATE-G2 readout
Status: SKIPPED-BY-OPERATOR

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

## Criterion (verbatim)
From the marker `docs/tickets/44_GATE-G2__answer-quality-after-m3.md`, which quotes spec §11.9:

<!-- verbatim: spec §11.9, opening paragraph — begin -->
(E1 12.) Each gate is a marker file that stops the chain. It quotes its table below verbatim. The thresholds are
approved by the operator at ratification (Q-58, Q-94), as Q-80, Q-87 and Q-88 restate them, and are fixed before the gated
work. The readout, in `docs/build/readouts/`, gives each row's value and its source. Only the operator disposes of it,
in the operator's own words: passed, skipped by the operator, or not passable with what would pass it. If the last run
that the evaluation budget can pay for fails a row, the gate is not passed and the operator decides (Q-80). A gate does
not pass while an open deferral is scoped to its stages: M0 and M1 for GATE-G1, M2 and M3 for GATE-G2, M4a, M4b and
M4c for GATE-G3 (Q-98). The measurement methods are the cited sections'; label figures
are model-labelled, not human-validated.
<!-- verbatim: end -->

## Pre-registered thresholds
<!-- verbatim: spec §11.9, GATE-G2 — begin -->
**GATE-G2, after M3**

| # | Criterion | Threshold | Method |
|---|---|---|---|
| 1 | Faithfulness of served Ask sentences, by the confirmed-flag estimator | unsupported + contradicted ≤ 3%; at most 1 confirmed contradicted sentence, read by the operator (Q-80); the miss rate is reported and does not gate | Part 10 §10.10 |
| 2 | Named-person sentences, same estimator | at most 1 confirmed unsupported sentence, read by the operator; 0 contradicted: any one fails (Q-80) | Part 10 §10.10 |
| 3 | Citation precision | ≥ 0.90 | Part 10 §10.10 |
| 4 | Summaries | unsupported + contradicted ≤ 3%; no served run of 10 or more words | Part 10 §10.10 |
| 5 | Abstention, with the floors of Part 10 §10.10 (Q-80) | false abstains ≤ 5%; true abstains ≥ 80% | Part 10 §10.10 |
| 6 | Deterministic counts | verbatim drops ≤ 2%; number drops ≤ 1%; `max_tokens` ≤ 1%; line protocol ≥ 99% | Part 06 §6.13 |
| 7 | Normative; adversarial | 4 of 4; all 6 | Part 10 §10.10 |
| 8 | Faithfulness judge, against the two-labeler consensus and the perturbations | sensitivity ≥ 0.80; specificity ≥ 0.90; citation agreement ≥ 0.85 | Part 10 §10.10 |
| 9 | Rerank on by default | only at corrected Δ̂ nDCG@10 ≥ +0.03, one-sided 95% bound > 0, no slice of n ≥ 15 below −0.03; else it ships off and the fused latency target applies | Part 10 §10.9 |
| 10 | Canary suite at M3 exit | green, full coverage | §11.5 |

The only ruling taken at GATE-G2 is Q-53's, and only if verbatim drops stay above 2% after prompt version 2: keep k = 10
or raise it to 12.
<!-- verbatim: end -->

## Evidence (per item: source, `date -u` of the read, layer reached)
- Rows 1, 3, 5 to 10 — `docs/build/readouts/M3-EXIT.md` and `eval/reports/m3.9-*` — read 2026-12-22T04:16:13Z — layer: live-executed (S1)
  for the run figures, fixture-verified for the canary.

<!-- agent-drafted:begin sha256=97fb7c2c090a3e640e11aa59e2d14fe33fba238c79a916aaa5b45dd150950aaf -->
**Reading (agent-drafted by the orchestrator, claude-code/claude-opus-5-5/orchestrator, 2026-12-22T04:16:13Z), from the M3 exit report
(`docs/build/readouts/M3-EXIT.md`, agent-drafted sha256 9db906f256da) and the reports it cites; no new read of a run.**
- Row 1: R1 to R3 have 0 confirmed unsupported or contradicted sentences (184, 139 and 139 sentences;
  `eval/reports/m3.9-p1-r1.json`, `m3.9-p2-r2.json`, `m3.9-p2-r3.json`). HUMAN-H7's 4 sentences are unsettled (D-M3.9-2).
- Row 3: citation precision 1.0 in each run (≥ 0.90).
- Row 5: false abstains 0 on GA and GS-T test (`eval/reports/m3.9-abstain-floors.json`); the true-abstain half is
  unmeasured (D-M3.9-5).
- Row 6, prompt version 2 under spec v1.5: number drops 0.77% and 0%, verbatim drops 0% and 1.54%, `max_tokens` 0,
  line protocol 100% (`eval/reports/m3.9-counted-measures.json`). Q-53's ruling is not needed (verbatim drops ≤ 2%).
- Row 7: R2 and R3 pass every adversarial check run (GA-X 4 of 6; 2 held to R6 by the operator's decision of
  2026-12-16T05:45:57Z).
- Row 8: Terra sensitivity 0.925, specificity 0.994 (H7's 4 sentences left out), citation agreement 1.0
  (`eval/reports/m3.9-judge-calibration.json`).
- Row 9: rerank ships off (`deep-detail` −0.040; `eval/reports/m3.9-rerank-gate.md`, ADR-058).
- Row 10: `make canary` 8 passed, EP-05 and EP-06 covered (M3-EXIT criterion 1).
- Rows 2 and 4 (named-person sentences, summaries) are not read into this readout; the re-presentation reads them.
- The gate does not pass while these OPEN rows are scoped to M2 and M3: D-M3.9-2, D-M3.9-4, D-M3.9-5, D-M3.9-6,
  D-M3.4a-1.
<!-- agent-drafted:end -->

## Signature
**Disposition (operator, 2026-12-22T04:15:13Z): SKIPPED-BY-OPERATOR.** The operator's words, verbatim: "Skip G2 for now, start M4a
(Recommended)" (chat, 2026-12-22T04:15:13Z), answering whether to skip GATE-G2 now and start M4a, clear its open items first, or stay
paused. Open at the skip: D-M3.9-2 (HUMAN-H7), D-M3.9-4 (CI recordings), D-M3.9-5 (GS-U Asks), D-M3.9-6 (kept open:
"Keep §5.8, decide later (Recommended)"), D-M3.4a-1 (ruled: "Run from the first job (Recommended)"; an inserted ticket
closes it). The skip confirms no agent-drafted block (sha256 97fb7c2c090a, M3-EXIT's 9db906f256da).
GATE DECISIONS row: 2026-12-22T04:15:13Z | GATE-G2
Signed by: the operator. Recorded by claude-code/claude-opus-5-5/orchestrator, which does not sign.
GATE-G2 stays on `returnPass` and is re-presented once those rows close.

## Addendum 2026-12-30T12:02:53Z — rows 1 and 8 after HUMAN-H7's four sentences were settled by the model (M3.9 return pass, claude-code/claude-opus-5-5/headless)

<!-- agent-drafted:begin sha256=f866eb045ffc7e3e16bfad9d73528f963ec0778eff6fa2ad3b532f75707558ef -->
Read 2026-12-30T12:02:53Z from `eval/reports/m3.9-judge-calibration.json` and the three run reports, re-written by M3.9's return pass with no vendor call (`docs/build/readouts/M3-EXIT.md`, addendum 2026-12-30T12:02:53Z).
- Row 1: R1 to R3 still have 0 confirmed unsupported or contradicted sentences (184, 139 and 139). The 4 H7 sentences are no longer unsettled. `model-settlement:claude-opus-5.5-xhigh@settle-model-1` settled them: three `supported` and one `partial` (Q-113; GATE DECISIONS 2026-12-30T11:51:11Z).
- Row 8: Terra's sensitivity is 0.925 (n 200) and its specificity 0.994 (n 173; 4 sentences more than before, none left out). Citation agreement is 1.0 (n 267). Every check passes.
- Every report that rests on these settlements says it is model-labelled, not human-validated, and that Claude also wrote the answers being judged. HUMAN-H7 stays open (Q-113). D-M3.9-2 stays PARTIAL for the operator's settlement. The skip recorded above stands, and the gate's disposition is the operator's.
This addendum reports facts only. It ticks no box, is not a signature, and leaves `Status:` as it was. Nobody had confirmed anything in this block when it was written.
<!-- agent-drafted:end -->
