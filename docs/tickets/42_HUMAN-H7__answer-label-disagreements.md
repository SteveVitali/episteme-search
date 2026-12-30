<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H7 — Answer-label disagreements

- **Kind:** human · **Phase:** M3 · **Sequence:** 42 of 86
- **Depends on:** none
- **Blocks:** M3.9's second pass; GATE-G2
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: M3.9 pass 1 (the pilot; M3.9 listed under RETURN PASS, §11.2 "Two passes")
- **Withheld until done:** the settled answer labels and every figure computed against them, including the judge calibration against the two-labeler consensus (REQ-D3-11; GATE-G2 row 8); M3.9's completion
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H7.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H7 (Q-56)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] About 40 answer-label disagreements (17 to 83) settled; about 40 min (assumed, Part 10 §10.10).
- [ ] The count settled and the date recorded in the readout.

## Exit criterion
Both items ticked. M3.9 is then re-run (pass 2, idempotent).

## Shared decisions and their owners
- The disagreement packets and the import of the settled labels are **M3.9's**; the answer evaluation tooling is M3.8's (§11.2).

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H7 pending · withholds: <claim>", unblocked by =
"H7 · owner: the operator · trigger: M3.9 pass 1", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).

> Amended 2026-12-30: per `00_MANIFEST.md` § Spec amendments applied, the 2026-12-30 Q-113 entry (spec v1.11; §10.10,
> §11.8 H7 as amended). The operator chose no human labeling for now (GATE DECISIONS 2026-12-30T07:35:59Z, "wait pause,
> I don't want to do human labeling yet, for now let's just use frontier models at xhigh effort, e.g. opus 5.5 xhigh
> instead"). Until the operator settles them, three blind Claude Opus 5.5 reads at `xhigh` settle the disagreements by
> majority, recorded as `model-settlement:claude-opus-5.5-xhigh@<prompt>`, never as `operator`; M3.9's second pass reads
> that settlement; an operator settlement made later replaces it. M4c.10d builds the path; the orchestrator imports the
> four verdicts already taken (D-M4c.10d-4). This row stays open; no box above is ticked by this note.
