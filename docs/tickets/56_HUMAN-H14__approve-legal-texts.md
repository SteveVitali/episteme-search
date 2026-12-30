<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H14 — Approve the legal texts

- **Kind:** human · **Phase:** M4b · **Sequence:** 56 of 86
- **Depends on:** M4b.4
- **Blocks:** GATE-G3
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: after M4b.4 lands (§11.8: "after M4b.4")
- **Withheld until done:** that the Terms, Acceptable Use and Privacy texts are approved or in effect (Part 02 §2.14; Part 09 §9.13 HP-14); GATE-G3 row 11; opening sign-up (`signup_open` stays `false`, §11.9 "Opening")
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H14.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H14 (HP-14; Q-40)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] The rendered Terms approved.
- [ ] The rendered Acceptable Use approved.
- [ ] The rendered Privacy text approved.
- [ ] Their effective dates set (Part 02 §2.14; Part 08 §8.8, §8.10).

## Exit criterion
All four items ticked, each approval in the operator's own words in the readout.

## Shared decisions and their owners
- The texts and their rendering are **M4b.4's** (§11.2 M4b.4); the content is Part 02 §2.14 and Part 08 §8.10's. This row approves; it does not write text.
- The approval also covers the terms clause of decision S-32 (Appendix B: "Approved with the legal texts (H14)").

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H14 pending · withholds: <claim>", unblocked by =
"H14 · owner: the operator · trigger: M4b.4 landed; before GATE-G3", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).

> Amended 2026-12-30: per `00_MANIFEST.md` § Spec amendments applied, the 2026-12-30 Q-112 entry (spec v1.11). The
> approval of 2026-12-22 (GATE DECISIONS 2026-12-22T22:01:15Z) covers the texts of 2026-12-22, which stay as records.
> M4c.10d writes new versions of the Terms and Privacy texts and edits `/legal` (the operator in person, no registered
> agent, one address, no governing-law clause, the shared Anthropic key). Item 4: all three take effect on the launch
> day (GATE DECISIONS 2026-12-30T07:46:53Z, "The launch date (Recommended)"), set at publish with `--effective`, so no
> file is renamed (§8.8, §8.10 as amended). One item is added for after the build, unticked, the operator's:
>
> - [ ] The texts changed by M4c.10d approved, in the operator's own words quoting the sha256 prefix of M4c.10d's
>   agent-drafted diff block at the end of `docs/build/readouts/HUMAN-H14.md` (D-M4c.10d-2), before any `terms publish`.
