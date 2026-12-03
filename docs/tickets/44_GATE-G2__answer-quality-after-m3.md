<!-- GATE marker (BM-TICKET-05, BM-GATE-03), from build-memory templates/GATE.md. Not an implement-spec input: no run line. A decomposition never pre-answers it. -->
# GATE-G2 — Answer quality after M3

- **Kind:** gate · **Phase:** M3 · **Sequence:** 44 of 86
- **Depends on:** M3.9, HUMAN-H6, HUMAN-H7
- **Readout:** `docs/build/readouts/GATE-G2.md` (from `templates/READOUT.md`)
- **Source:** spec §11.9 (Part 11), quoted verbatim below; thresholds approved at ratification (Q-58, Q-94) and fixed before the gated work (REQ-E1-12)

> **Milestone gate — NOT an `implement-spec` input.** The chain STOPS here until the operator
> dispositions the readout. Never guessed past. An operator or authorized human record supplies
> the decision; an agent must not sign or assume silence is approval.

## Criterion (verbatim from the spec)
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

These thresholds are fixed. They are never moved to fit a result; a change is a spec amendment
with the operator's approval (decomposition prompt: "their thresholds were approved at ratification
(Q-94) and do not change during the build").

## Readout inputs (planning note, not a value)
The readout gives each row's value and its source (§11.9). Its inputs come from M3.9 (after its second pass), the HUMAN rows H6 and H7, and the M3 exit report with its canary coverage.
No value is entered here.

## DEFERRALS rule
This gate does not pass while any `OPEN` row in `DEFERRALS.md` is scoped to its stages (M2 and M3)
(DEFERRALS rule 4; §11.9: "A gate does not pass while an open deferral is scoped to its stages").

## Disposition
Recorded only from the operator's own words, never ticked or signed by an agent: the readout
(READOUT shape) appends a Signature block with the decision verbatim and flips its `Status:` line to
PASSED | SKIPPED-BY-OPERATOR | NOT-PASSABLE (+ what would pass it); the same words, verbatim, go in
`docs/build/LEDGER.md` GATE DECISIONS (`kind: decision`).
