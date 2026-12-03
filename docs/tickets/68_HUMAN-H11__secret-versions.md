<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H11 — Secret versions

- **Kind:** human · **Phase:** M4c · **Sequence:** 68 of 86
- **Depends on:** HUMAN-H8
- **Blocks:** HUMAN-H18
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: during M4c, after HUMAN-H8 and before HUMAN-H18 (§11.1 M4c entry: "H11, H12 and H15 before H18")
- **Withheld until done:** the first deploy (HUMAN-H18) and every live claim after it; that the product's Anthropic or Voyage key, or GitHub sign-in, works on the host
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H11.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H11 (HP-7, HP-C6-1)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] The product Anthropic key, in the product's own workspace with the spend limit of $22 (Part 09 §9.2).
- [ ] The Voyage production key (Part 09 §9.2's project limits; see HUMAN-H3).
- [ ] The GitHub OAuth apps, registered under the operator's own account (Part 08 §8.1; Q-47).
- [ ] `es-app-keys`.
- [ ] `es-db`.
- [ ] Each added as a secret version (Part 09 §9.8), never in environment variables, images, the repository, CI or logs (I-8).

## Exit criterion
All six items ticked, and the workspace and Voyage limits recorded (Part 09 §9.13 launch checklist).

## Shared decisions and their owners
- The secret resources and their reader on the VM are built by **M4c.1** and **M4c.3a** (§11.2; the in-process reader is M1.2a's); this row adds only the versions.
- The evaluation Anthropic workspace is **HUMAN-H6's** and stays separate; the Voyage project and its limits were first set up under **HUMAN-H3**.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H11 pending · withholds: <claim>", unblocked by =
"H11 · owner: the operator · trigger: before HUMAN-H18", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
