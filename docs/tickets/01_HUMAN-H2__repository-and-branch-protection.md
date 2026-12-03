<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H2 — Repository and branch protection

- **Kind:** human · **Phase:** M0 · **Sequence:** 1 of 86
- **Depends on:** none
- **Blocks:** M0.1 (M0 entry, spec §11.1)
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: M0 entry, before M0.1 starts
- **Withheld until done:** that M0 has been entered (§11.1 M0 entry: "H2 done"); that any change reached `main` under a required `test` (§11.6: "Nothing merges without a green `test` (H2's branch protection)")
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H2.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H2 (HP-10; Q-47, Q-59, Q-77)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [x] 2026-12-03 (readout HUMAN-H2) The repository `episteme-search` exists, private (K9), under the operator's own account, which alone may write to it (§11.8 H2; Part 09 §9.9).
- [x] 2026-12-03 (readout HUMAN-H2) Branch protection on `main` requires the `test` check (§11.6).
- [x] 2026-12-03 (readout HUMAN-H2) No GitHub Actions spending increase is set (Q-59).

## Exit criterion
All three items ticked with `date -u +%F` and an evidence pointer in the readout. M0 may then start (§11.1).

## Shared decisions and their owners
- The `test` job — its name, content and ≤ 8 min budget — is M0.1's (§11.2 M0.1; §11.6). This row only requires it.
- Landing: chain pull requests land on `main` oldest first, by the operator or the operator's merge tool, never by a ticket (§11.1 "Landing on `main`"; Q-77).

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H2 pending · withholds: <claim>", unblocked by =
"H2 · owner: the operator · trigger: M0 entry (before M0.1)", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
