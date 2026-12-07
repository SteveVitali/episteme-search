<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H3 — Voyage account and training opt-out

- **Kind:** human · **Phase:** M1 · **Sequence:** 26 of 86
- **Depends on:** M1.3, M1.8b
- **Blocks:** M1.9 (the first real Voyage call); GATE-G1; GATE-G3
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: after M1.3 lands (its audited `es-admin policy set` writes the date, §11.2 "Decisions that sit in an earlier seam") and M1.8b lands (its `es-eval s1 create` makes the evaluation database), and before M1.9's first Voyage call (§11.1 M1 entry)
- **Withheld until done:** any real Voyage request of any kind (REQ-B2-26; I-4); S1 with real vectors (REQ-D3-01); ρ (REQ-C2-09; §11.8: "M1.9 without H3, for example, reports no ρ"); GATE-G1 row 1; θ (Part 07 §7.1 needs real vectors after H3); GATE-G3 row 11
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H3.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H3 (HP-8; Q-41, Q-100)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [x] 2026-12-07 (readout HUMAN-H3; GATE DECISIONS 2026-12-07T16:09:49Z, operator-reported) A Voyage payment method is on file (Part 02 §2.10).
- [x] 2026-12-07 (readout HUMAN-H3; GATE DECISIONS 2026-12-07T16:16:28Z, on the operator's words; found "Opted In", opted out 2026-12-07T16:16:28Z) Training on API data is switched off; the observed default toggle state is recorded in the readout (Part 02 §2.16 open item: the default is UNVERIFIED).
- [ ] The **evaluation** database exists: created and migrated with M1.8b's `es-eval s1 create` (by the operator, or as M1.9 pass 1's first step before any embedding; a rerun never resets `policy_config`). Then the opt-out date is written to its `voyage_training_opt_out_at` through the audited `es-admin policy set` (Part 02 §2.3, §2.10; M1.3's key row). M1.9 embeds only after this item.
- [x] 2026-12-07 (readout HUMAN-H3; GATE DECISIONS 2026-12-07T16:14:41Z, waiver: Voyage's default limits in place of the §9.2 caps, "Yes, keep defaults (Recommended)"; one project read 16:16Z) The one Voyage project exists, with the limits of Part 09 §9.2 (the backfill values until M4c.7 lowers them). It serves evaluation and production alike (Q-100; ADR-001): no second project is made, and its training switch-off above covers both.
- [x] 2026-12-07 (readout HUMAN-H3; GATE DECISIONS 2026-12-07T16:09:49Z, provided: yes) The project's evaluation key is in the operator's local environment file only, outside the repository (I-8; §11.4.6).

## Exit criterion
All five items ticked. Until then every real Voyage client refuses to send (REQ-B2-26), and M1.9 reports no ρ.

## Shared decisions and their owners
- The audited write path is **M1.3's** (§11.2; Appendix B S-224); M3.7 completes REQ-B2-05 and M4b.4 the rest of Part 08 §8.12.
- The refusal while the key is unset is built by **M1.5** (REQ-B2-26, §11.2 M1.5).
- The evaluation-database create step, which stops before embedding while the date is unset, is **M1.8b's**.
- The production database's date is **HUMAN-H19's**, not this row's (§11.8 H19; Part 09 §9.13 HP-8).
- This row is the earlier owner of the one Voyage project and its Part 09 §9.2 limits; HUMAN-H11 adds a second key of that project for production as a secret version, apart from this row's evaluation key (Part 09 §9.13 HP-7; Q-100, Q-102). The limits are shared, so evaluation runs keep to Part 09 §9.2's "One Voyage project" rule.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H3 pending · withholds: <claim>", unblocked by =
"H3 · owner: the operator · trigger: M1.3 and M1.8b landed; before M1.9", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
