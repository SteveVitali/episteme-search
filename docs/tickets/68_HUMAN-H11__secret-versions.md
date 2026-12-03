<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H11 — Secret versions

- **Kind:** human · **Phase:** M4c · **Sequence:** 68 of 86
- **Depends on:** HUMAN-H8
- **Blocks:** HUMAN-H18
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: during M4c, after HUMAN-H8 and before HUMAN-H18 (§11.1 M4c entry: "H11, H12 and H15 before H18")
- **Withheld until done:** the first deploy (HUMAN-H18) and every live claim after it; that the product's Anthropic or Voyage key, or GitHub sign-in, works on the host
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H11.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H11 (HP-7, HP-C6-1; Q-100, Q-102)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] The product Anthropic key, in the product's own workspace with the spend limit of $22 (Part 09 §9.2).
- [ ] A second API key of HUMAN-H3's Voyage project, made for production and never the evaluation key (Q-102), added as the `es-voyage` version; the project is the one for evaluation and production (Q-100; ADR-001); its §9.2 limits checked, not set again (Part 09 §9.2, §9.13 HP-7).
- [ ] The GitHub OAuth apps, registered under the operator's own account (Part 08 §8.1; Q-47).
- [ ] `es-app-keys`.
- [ ] `es-db`.
- [ ] Each added as a secret version (Part 09 §9.8), never in environment variables, images, the repository, CI or logs (I-8).

## Exit criterion
All six items ticked, and the workspace and Voyage limits recorded (Part 09 §9.13 launch checklist).

## Shared decisions and their owners
- The secret resources and their reader on the VM are built by **M4c.1** and **M4c.3a** (§11.2; the in-process reader is M1.2a's); this row adds only the versions.
- The evaluation Anthropic workspace is **HUMAN-H6's** and stays separate. The Voyage project is not separate: it is **HUMAN-H3's** one project, with its limits and its training switch-off; this row adds only a second key for production (Q-100, Q-102), so a leaked evaluation key is revoked without stopping production (RB-6).

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H11 pending · withholds: <claim>", unblocked by =
"H11 · owner: the operator · trigger: before HUMAN-H18", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
