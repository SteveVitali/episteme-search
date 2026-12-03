<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H8 — GCP project and budget rights

- **Kind:** human · **Phase:** M4c · **Sequence:** 57 of 86
- **Depends on:** none
- **Blocks:** M4c.1
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: before M4c.1 (§11.1 M4c entry); creating the project early costs nothing (§11.8)
- **Withheld until done:** any claim that M4c.1's program targets a real project or that the GCP budget of Part 09 §9.2 ($64, stop at $76.80) exists; GATE-G3 row 10
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H8.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H8 (HP-4; Q-25)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] The project is on Episteme's billing account (§11.8 H8).
- [ ] The operator holds budget rights on it (Part 09 §9.2, §9.13 HP-4).

## Exit criterion
Both items ticked.

## Shared decisions and their owners
- **The project is HUMAN-H20's**, created earlier for M1.11; this row adds the billing account and budget rights and creates nothing new (§11.8 H8, H20).
- The infrastructure program and its mock tests are **M4c.1's**; it stays offline until HUMAN-H18 (§11.2 "M4c.1 to M4c.6 and M4c.9 are offline").

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H8 pending · withholds: <claim>", unblocked by =
"H8 · owner: the operator · trigger: before M4c.1", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
