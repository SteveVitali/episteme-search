<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H15 — DNS records and CA agreement

- **Kind:** human · **Phase:** M4c · **Sequence:** 70 of 86
- **Depends on:** none
- **Blocks:** HUMAN-H18's first proxy start; GATE-G3
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: before HUMAN-H18's first proxy start (§11.8: "before H18"; Part 09 §9.3: "before the first proxy start, because issuance needs them")
- **Withheld until done:** that `search.episteme.live` resolves or holds a certificate; the probe through the public name (REQ-D1-16, REQ-F1-04); GATE-G3 row 11
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H15.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H15 (HP-3, HP-F1-1)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] The host that serves the zone found (Part 09 §9.13 HP-3; the open item of Part 09 §9.15).
- [ ] The three records of Part 09 §9.3 added (the `search` A record and the two CAA records).
- [ ] The records noted in Episteme's DNS plan.
- [ ] The certificate authority's subscriber agreement accepted (Part 09 §9.13 HP-F1-1).

## Exit criterion
All four items ticked before the first proxy start.

## Shared decisions and their owners
- Ordering note: the A record's value is the static address of `es-vm` (Part 09 §9.3), which M4c.1's program creates when HUMAN-H18 runs `pulumi up`. Unless the operator reserves that address earlier, item 2 is completed between that step and the first proxy start; the operator records which in the readout.
- The proxy, certificates and the staging-CA switch are **M4c.4a's** (plan decision on the M4c.4 split); the probe is **M4c.4b's**.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H15 pending · withholds: <claim>", unblocked by =
"H15 · owner: the operator · trigger: before HUMAN-H18's first proxy start", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
