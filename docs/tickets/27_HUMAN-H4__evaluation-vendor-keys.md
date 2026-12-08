<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H4 — Evaluation vendor keys

- **Kind:** human · **Phase:** M1 · **Sequence:** 27 of 86
- **Depends on:** none
- **Blocks:** M1.9; GATE-G1
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: before M1.9, after H3 (§11.1 M1 entry: "H3 before the first real Voyage call, then H4 and H5")
- **Withheld until done:** any model-labelled relevance figure from the OpenAI judge (Part 10 §10.8); the Luna calibration (REQ-D3-10, REQ-F3-11) and GATE-G1 row 3; any claim that the vendor-terms pass of Part 10 §10.15 was made
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H4.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H4 (Q-64, Q-70)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [x] 2026-12-08 (readout HUMAN-H4 Signature, item 1; GATE DECISIONS 2026-12-08T06:57:05Z) OpenAI evaluation key (the judge and Sol, Part 10 §10.8) in the local environment file only (I-8).
- [x] 2026-12-08 WAIVED (readout HUMAN-H4 Signature, item 2; GATE DECISIONS 2026-12-08T07:19:09Z: "Yes, drop Gemini, two OpenAI labelers"; M1.8c amends the spec) Gemini evaluation key (Carbon) on a billed project, no Contributor tier, in the local environment file only (§11.8 H4).
- [x] 2026-12-08 (readout HUMAN-H4 agent-drafted sha256 d14c17d2770c, confirmed; GATE DECISIONS 2026-12-08T06:39:39Z) Each vendor's terms re-read and the pass recorded, with its date, in the readout (Part 10 §10.15).
- [x] 2026-12-08 (readout HUMAN-H4 Signature, items 3 and 4; GATE DECISIONS 2026-12-08T06:39:39Z) `store: false` and batch deletion confirmed (Part 10 §10.8, §10.15).

## Exit criterion
All four items ticked.

## Shared decisions and their owners
- These keys also serve M3.9's answer labelers and judge (Part 10 §10.8 roles). This row is their earlier owner; M3.9 cites H4 and HUMAN-H6 adds only the evaluation Anthropic key.
- Where evaluation runs and how keys reach it is §11.4.6's; no key enters the repository, CI or logs (I-8).

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H4 pending · withholds: <claim>", unblocked by =
"H4 · owner: the operator · trigger: before M1.9", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
