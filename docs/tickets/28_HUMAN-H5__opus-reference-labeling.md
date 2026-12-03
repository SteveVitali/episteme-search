<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H5 — Opus reference labeling

- **Kind:** human · **Phase:** M1 · **Sequence:** 28 of 86
- **Depends on:** none
- **Blocks:** M1.9's second pass; GATE-G1
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: M1.9 pass 1 (packets exported; M1.9 listed under RETURN PASS, §11.2 "Two passes"); the retest sitting at least a day after the first
- **Withheld until done:** the Opus reference labels and every figure against them: Luna against the Opus reference and the Opus retest κ (GATE-G1 rows 3 to 5; REQ-D3-10, REQ-F3-11); M1.9's completion
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H5.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H5 (Q-56, Q-71)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [ ] Before the first packet: the account's model-improvement setting is off (or the account is Team or Enterprise), with the date recorded below (REQ-F3-19).
- [ ] No Anthropic API key is in the environment of the sessions (REQ-F3-19; M1.9 checks it).
- [ ] The operator starts the labeling sessions with one loop command (Part 10 §10.8). About 10 min of attention and some hours unattended; $0 API (assumed, §11.8).
- [ ] The retest sitting, at least a day after the first (Part 10 §10.8).
- [ ] Session transcripts deleted (Part 02 §2.10).

## Recorded by the operator in this marker
REQ-F3-19 requires this marker to record the date and the setting before the first packet. The operator writes them here:

- Model-improvement setting: `<off | Team | Enterprise — operator fills>`
- Recorded on: `<date -u +%F — operator fills>`

## Exit criterion
All five items ticked and both values above filled by the operator. M1.9 is then re-run (pass 2, idempotent).

## Shared decisions and their owners
- The packets, the loop command's inputs and the import of labels are **M1.9's** (§11.2 M1.9); the evaluation skeleton is M0.9's and the tooling M1.8a's and M1.8b's.
- HUMAN-H6 later puts an evaluation Anthropic key in the local environment file. If a reference session is ever re-run after H6, that key must be absent from the session's environment (REQ-F3-19).

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H5 pending · withholds: <claim>", unblocked by =
"H5 · owner: the operator · trigger: M1.9 pass 1", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).
