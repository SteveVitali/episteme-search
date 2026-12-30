<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H13 — Legal entity, DMCA agent and addresses

- **Kind:** human · **Phase:** M4b · **Sequence:** 51 of 86
- **Depends on:** none
- **Blocks:** GATE-G3 (REQ-C6-27, REQ-B2-23)
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: M4b entry, before M4b.1 (§11.8: "during M4b"; registration takes lead time); done before GATE-G3 (§11.1 M4c entry)
- **Withheld until done:** that the DMCA agent is registered and its date recorded (REQ-B2-23); that the legal pages render without a placeholder (REQ-C6-27: launch fails while any `{{…}}` is unset; M4b exit: "REQ-C6-27's launch check fails while H13 or H14 is open, as intended"); GATE-G3 rows 11, 12 and 15; public launch
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H13.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H13 (HP-9, HP-C6-2; Q-39, Q-93)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] Episteme's legal entity details settled for the legal pages (Part 08 §8.10).
- [ ] The DMCA designated agent registered with the Copyright Office, with the alternate names (Part 02 §2.9; Q-39).
- [ ] The registration date set in configuration (Part 08 §8.10; REQ-B2-23's 60-day expiry alert reads it).
- [ ] Legal, privacy and abuse addresses; mail to the legal one is the notice intake (Q-81).
- [ ] The provider that receives their mail, which the privacy page names (Q-93).
- [ ] Governing law chosen.
- [ ] Every value kept outside the repository and supplied at deploy (Part 08 §8.10; K13; I-8).

## Exit criterion
All seven items ticked; the values exist outside the repository, ready for the deploy (HUMAN-H18).

## Shared decisions and their owners
- The placeholders, the rendered pages and the launch check are **M4b.4's** (REQ-C6-27, §11.2 M4b.4). This row supplies values only.
- HUMAN-H14 approves the rendered texts; it does not wait for this row, but GATE-G3 row 12 needs both.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H13 pending · withholds: <claim>", unblocked by =
"H13 · owner: the operator · trigger: M4b entry; before GATE-G3", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).

> Amended 2026-12-30: per `00_MANIFEST.md` § Spec amendments applied, the 2026-12-30 Q-112 entry (spec v1.11; §11.8
> H13 as amended). The operator decided to launch before the legal entity (GATE DECISIONS 2026-12-30T07:54:23Z, "let's
> launch before legal entity") and what the pages say until it exists (2026-12-30T07:55:48Z: "Me, by name
> (Recommended)", "Launch without it", "One address for all three", "Leave the clause out for now"). Read the
> checklist above with that: the entity (item 1, beyond the operator's own name), the agent's registration (item 2),
> its date (item 3) and governing law (item 6) are waived by the operator until the entity exists, and are shown as
> waived, never as done, in GATE-G3 rows 11, 12 and 15 and in the launch checklist. Still owed: the operator's own
> name for the pages, one contact address for legal, privacy and abuse mail (item 4), its mail provider (item 5), and
> every value kept outside the repository (item 7), as a new `es-legal` version (D-M4c.10d-1, after M4c.10d). No box
> above is ticked by this note; the boxes stay the operator's.
