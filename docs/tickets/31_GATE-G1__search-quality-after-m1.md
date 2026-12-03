<!-- GATE marker (BM-TICKET-05, BM-GATE-03), from build-memory templates/GATE.md. Not an implement-spec input: no run line. A decomposition never pre-answers it. -->
# GATE-G1 — Search quality after M1

- **Kind:** gate · **Phase:** M1 · **Sequence:** 31 of 86
- **Depends on:** M1.10, M1.11, HUMAN-H3, HUMAN-H4, HUMAN-H5, HUMAN-H20
- **Readout:** `docs/build/readouts/GATE-G1.md` (from `templates/READOUT.md`)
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
<!-- verbatim: spec §11.9, GATE-G1 — begin -->
**GATE-G1, after M1**

| # | Criterion | Threshold | Method |
|---|---|---|---|
| 1 | ρ on GS-T + GS-K with real vectors, on S1 | ≥ 0.97 at a C of the rescoring ladder; below it at the ladder's end the gate is not passable and the operator decides (Q-88) | Part 10 §10.9; Part 05 §5.3 |
| 2 | Known-item MRR@10 | ≥ 0.80 | Part 10 §10.9 |
| 3 | Luna against the Opus reference | binary κ ≥ 0.60 with a 90% lower bound ≥ 0.45; quadratic-weighted κ ≥ 0.65; mean grade bias within ±0.25; repeat agreement ≥ 0.90 | Part 10 §10.8 |
| 4 | If row 3 fails | Opus labels the gate-deciding unions; Luna labels no gate input | Part 10 §10.8 |
| 5 | Opus retest κ | ≥ 0.70, and Luna's κ at most 0.10 below it; a retest below 0.70 voids the reference and the operator is asked | Part 10 §10.8 |
| 6 | Two `eval-replay` passes | identical ranked ids | Part 10 §10.12 |
| 7 | Canary suite at M1 exit | green, full coverage | §11.5 |
<!-- verbatim: end -->

These thresholds are fixed. They are never moved to fit a result; a change is a spec amendment
with the operator's approval (decomposition prompt: "their thresholds were approved at ratification
(Q-94) and do not change during the build").

## Readout inputs (planning note, not a value)
The readout gives each row's value and its source (§11.9). Its inputs come from M1.9 (after its second pass), M1.10, M1.11, the HUMAN rows H3, H4, H5 and H20, and the M1 exit report with its canary coverage (§11 term "exit report").
No value is entered here.

## DEFERRALS rule
This gate does not pass while any `OPEN` row in `DEFERRALS.md` is scoped to its stages (M0 and M1)
(DEFERRALS rule 4; §11.9: "A gate does not pass while an open deferral is scoped to its stages").

## Disposition
Recorded only from the operator's own words, never ticked or signed by an agent: the readout
(READOUT shape) appends a Signature block with the decision verbatim and flips its `Status:` line to
PASSED | SKIPPED-BY-OPERATOR | NOT-PASSABLE (+ what would pass it); the same words, verbatim, go in
`docs/build/LEDGER.md` GATE DECISIONS (`kind: decision`).
