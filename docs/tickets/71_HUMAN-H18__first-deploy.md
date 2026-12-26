<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H18 — First deploy

- **Kind:** human · **Phase:** M4c · **Sequence:** 71 of 86
- **Depends on:** M4c.9, M4c.9a, M4c.9b, M4c.9c, M4c.9d, HUMAN-H11, HUMAN-H12, HUMAN-H15
- **Blocks:** M4c.10; GATE-G3
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: after M4c.9, M4c.9a, M4c.9b, M4c.9c and M4c.9d land (M4c.9a and M4c.9b: run-time inserts, 2026-12-24; M4c.9c: 2026-12-25; M4c.9d: 2026-12-26, before item 4's next probe) and HUMAN-H11, H12 and H15 are ticked (§11.8: "after M4c.9"); the chain is on `main` first (§11.1 landing barriers)
- **Withheld until done:** every "on the VM" clause of M4c.1 to M4c.6 (M4c.10); the probe through the public name (REQ-D1-16), both probes recorded (REQ-F1-04); any claim that the service is deployed or public; GATE-G3 rows 2 to 4, 8, 9 and 11
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H18.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H18 (HP-4; Q-77)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] `pulumi up` with the program of M4c.1 (Part 09 §9.1).
- [ ] Host files installed (RB-10, Part 09 §9.13).
- [ ] `main` deployed by the operator's first start of `deploy.yml` (Part 09 §9.9; Q-77).
- [ ] The operator's probe passed on the staging certificate (Part 09 §9.3, §9.9).
- [ ] Then the operator's probe passed on the production certificate.

## Exit criterion
All five items ticked, each with `date -u +%F` and the probe output pointer in the readout.

## Shared decisions and their owners
- No ticket starts `deploy.yml` or merges (Q-77; decomposition prompt "Money"). This row is the operator's alone.
- The program is **M4c.1's**; the edge and host configuration **M4c.4a's**; `deploy.yml`, `es-deploy`, how host files travel in a release and the probe script **M4c.4b's**; RB-10 is written by **M4c.6** (§11.13).

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H18 pending · withholds: <claim>", unblocked by =
"H18 · owner: the operator · trigger: M4c.9 landed; H11, H12, H15 done", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
