<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H17 — GitHub secret-scanning enrolment

- **Kind:** human · **Phase:** M4c · **Sequence:** 76 of 86
- **Depends on:** GATE-G3
- **Blocks:** nothing (§11.8: "after launch, optional")
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: after GATE-G3 and opening; optional
- **Withheld until done:** `secret_scanning_enabled` stays `false` and the endpoint answers 404 (Part 08 §8.4; REQ-C6-13); no claim that GitHub's secret scanning revokes leaked keys; leaks go through §8.4's form until then (Part 08 open items)
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H17.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H17 (HP-C6-3)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] GitHub secret-scanning partner enrolment done (Part 08 §8.4; not self-serve).
- [ ] After enrolment, `secret_scanning_enabled` set to `true` through the audited `es-admin policy set` (Part 08's configuration table, before §8.1).

## Exit criterion
Both items ticked, or the row waived in the operator's own words (it blocks nothing).

## Shared decisions and their owners
- The endpoint and its flag are **M4b.4's** (REQ-C6-13, §11.2 M4b.4); the audited command is **M1.3's**.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H17 pending · withholds: <claim>", unblocked by =
"H17 · owner: the operator · trigger: after launch (optional)", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
