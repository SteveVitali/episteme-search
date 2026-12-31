<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H6 — Evaluation Anthropic key

- **Kind:** human · **Phase:** M3 · **Sequence:** 41 of 86
- **Depends on:** none
- **Blocks:** M3.9; GATE-G2; M4c.7 (R6)
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: before M3.9 (§11.1 M3 entry)
- **Withheld until done:** R1 to R3 and every answer figure of M3.9 (REQ-C2-28, REQ-D3-11, -13, -16); GATE-G2; R6 at M4c.7 (GATE-G3 row 1)
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H6.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H6 (Q-27)

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [x] 2026-12-31 (readout HUMAN-H6; GATE DECISIONS 2026-12-31T03:18:21Z, on the operator's words, waived in its workspace part) An evaluation Anthropic key in a workspace separate from the product's (Q-27).
- [x] 2026-12-31 (readout HUMAN-H6; GATE DECISIONS 2026-12-31T03:18:21Z, on the operator's words) The key in the local environment file only, outside the repository (I-8; §11.4.6).

## Exit criterion
Both items ticked.

## Shared decisions and their owners
- **This row owns the separation of workspaces** (it is the earlier row). HUMAN-H11's product key lives in the product's own workspace with the $22 limit of Part 09 §9.2 and must not reuse this one.
- The OpenAI and Gemini evaluation keys are HUMAN-H4's.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H6 pending · withholds: <claim>", unblocked by =
"H6 · owner: the operator · trigger: before M3.9", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule).

> Amended 2026-12-08: per `00_MANIFEST.md` § Spec amendments applied, the 2026-12-08 Q-104 entry (spec v1.3; ADR-027). Line 30 ("The OpenAI and Gemini evaluation keys are HUMAN-H4's") reads "The OpenAI evaluation key is HUMAN-H4's; Google is not called (Q-104)". Added item for the operator: confirm Astra's recorded price read and give its verdict (DEFERRALS D-M1.8c-1): the recorder drafts an agent-drafted block with its sha256 (Astra's price, Batch, capability and effort read, re-read that day); the operator confirms it quoting the hash prefix; only then does `[openai.models."gpt-6.2-astra"]` read `pass`. Withholds every `label-astra` and GA/GA-N review call until met.

> Amended 2026-12-16: the operator's answers of 2026-12-16T00:20:51Z (chat; `docs/build/LEDGER.md` GATE DECISIONS, three HUMAN-H6 rows), copied here at 2026-12-16T00:24:17Z. Item 1: "just use the same key from before and continue, who cares": the evaluation-only workspace is waived and evaluation uses the operator's existing key; HUMAN-H11's product key must still be another key in its own workspace. Added item (Astra, with Anthropic's verdict): "Approve both, c7dee068a4c8 (Recommended)": met; D-M1.8c-1 is DONE. Next row: "Yes, M3.9 pass 1 first (Recommended)": M3.9 pass 1 runs before HUMAN-H7. Still the operator's: the `ES_EVAL_ANTHROPIC_API_KEY` line in the local environment file (provided: not yet recorded) and both boxes above, which this note does not tick.
