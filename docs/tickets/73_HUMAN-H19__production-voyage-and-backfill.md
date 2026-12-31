<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H19 — Production Voyage and backfill

- **Kind:** human · **Phase:** M4c · **Sequence:** 73 of 86
- **Depends on:** M4c.10, M4c.10a, M4c.10b
- **Blocks:** M4c.7; GATE-G3
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: after M4c.10, M4c.10a and M4c.10b land (§11.8: "after M4c.10"; M4c.10a: run-time insert, 2026-12-28, the drill's registry login and the first drill passing; M4c.10b: run-time insert, 2026-12-29, the production registry load, then the orchestrator finishes items 2 and 3 by D-M4c.10b-1)
- **Withheld until done:** that the backfill is complete (REQ-C3-18; GATE-G3 row 7); ρ on the production corpus (REQ-C2-09, REQ-D3-14, closing at M4c.7); the Voyage limits after the backfill (REQ-D1-33); M4c.7's readout
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H19.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H19 (HP-8; Q-41, Q-100)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] The opt-out date written to `voyage_training_opt_out_at` of the **production** database through the audited `es-admin policy set` (Part 02 §2.10; Part 09 §9.13 HP-8). One project serves both (Q-100), so this is HUMAN-H3's date.
- [ ] `es-admin backfill seed` started; about 20.5 h unattended (§11.8 H19).
- [ ] The backfill finished, with its end recorded in the readout.

## Exit criterion
All three items ticked. M4c.7 then reads the result (§11.2 "M4c.1 to M4c.6 and M4c.9 are offline").

## Shared decisions and their owners
- `es-admin backfill seed` is **M0.8's** (§11.2 "Other operator commands"); the audited write path is **M1.3's**.
- The evaluation database's date was **HUMAN-H3's**; this row sets the production one only.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H19 pending · withholds: <claim>", unblocked by =
"H19 · owner: the operator · trigger: M4c.10 landed", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).

> Amended 2026-12-31: the operator ticked the three checklist items (GATE DECISIONS 2026-12-31T03:18:21Z, "Tick all three (Recommended)"; readout `docs/build/readouts/HUMAN-H19.md`, Status SIGNED). The boxes above stay as they were because this contract is frozen; this note is the tick.
