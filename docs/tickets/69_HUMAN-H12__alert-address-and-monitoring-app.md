<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H12 — Alert address and Monitoring app

- **Kind:** human · **Phase:** M4c · **Sequence:** 69 of 86
- **Depends on:** HUMAN-H8
- **Blocks:** HUMAN-H18
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: during M4c, after HUMAN-H8 and before HUMAN-H18 (§11.1 M4c entry)
- **Withheld until done:** that alerts reach the operator (REQ-C5-17's alert-policy clause closes at M4c.3b, §11.1; live delivery is first seen after the first deploy); the first deploy
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H12.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H12 (HP-11; Q-47)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] The alert role address (Part 09 §9.11, §9.13 HP-11).
- [ ] The Cloud Monitoring app (Part 09 §9.11).

## Exit criterion
Both items ticked.

## Shared decisions and their owners
- The alert policies are **M4c.3b's** (§11.2 M4c.3) and the edge alerts M4c.4a's; this row supplies only the address and the app.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H12 pending · withholds: <claim>", unblocked by =
"H12 · owner: the operator · trigger: before HUMAN-H18", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
