<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H20 — Early GCP project and throwaway VM

- **Kind:** human · **Phase:** M1 · **Sequence:** 20 of 86
- **Depends on:** none
- **Blocks:** M1.11; GATE-G1
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: before M1.11 (after M1.6b lands, §11.2 row order)
- **Withheld until done:** the early measurement of REQ-C2-29 (M1 exit (6), §11.1) and any VM-class figure before M4c; no workflow holds a cloud credential before M4c (§11.4.6)
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H20.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H20 (HP-4; Q-25, Q-78)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [x] 2026-12-07 (readout HUMAN-H20; GATE DECISIONS 2026-12-07T08:10:34Z, operator-performed) The GCP project of H8 is created now, early (§11.8 H20).
- [x] 2026-12-07 (readout HUMAN-H20; GATE DECISIONS 2026-12-07T07:34:25Z, "Yes, approved") Leave to create one e2-standard-2 VM and its disk, and to delete them the same day, under the operator's own login (§11.8 H20; §11.4.6; Part 05 §5.12.2). About $2 to $4, once, at build time (§11.8).
- [ ] After M1.11's run: the VM and its disk deleted the same day they were created, recorded in the readout.

## Exit criterion
Items 1 and 2 unblock M1.11. Item 3 is ticked after M1.11's measurement and before GATE-G1.

## Shared decisions and their owners
- **This row owns the GCP project's creation** (it is the earlier row). HUMAN-H8 reuses the same project and adds Episteme's billing account and budget rights; it does not create another (§11.8 H8, H20).
- The measurement itself (synthetic corpus, no vendor key) is M1.11's (§11.2 M1.11; Appendix B S-324).

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H20 pending · withholds: <claim>", unblocked by =
"H20 · owner: the operator · trigger: before M1.11", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
