<!-- HUMAN marker (BM-TICKET-05), from build-memory templates/HUMAN.md. Not an implement-spec input: no run line. -->
# HUMAN-H21 — Episteme-r2 read access and the commit to port from

- **Kind:** human · **Phase:** M0 · **Sequence:** 4a of 86
- **Depends on:** none
- **Blocks:** M0.4, M0.6, M0.7, M0.9, M3.5 (Q-102)
- **Owner:** the operator (spec §11.8: "the owner is the operator")   **Scheduled:** trigger: before M0.4 starts (spec §11.1 M0 entry: "H21 before M0.4"); it may be done at any time before that, M0 entry included
- **Withheld until done:** any port from Episteme-r2: M0.4's rights parser cases and access routing, M0.6's content-quality guard, metadata extractor and benchmark gate, M0.7's canonicalizer cases and dedup seeds, M0.9's `GoldenExample` mapping, M3.5's normative cue list (Part 06 §6.5); any claim that a ported rule or value matches Episteme's
- **Deferrals so far:** 0   <!-- a second deferral stops the chain for an explicit operator choice -->
- **Readout:** `docs/build/readouts/HUMAN-H21.md` (from `templates/READOUT.md`)
- **Source:** spec §11.8 row H21 (Q-99, Q-102); inserted at planning time, manifest `## Plan extensions`

> **Operator work — NOT an `implement-spec` input.** These are actions only the operator can
> take (account registration, procurement, outreach, a credential). An operator or authorized
> human record supplies the decision; an agent must not sign or assume silence is approval.
> Code tickets may proceed past this row only by opening D-rows that cite it and name the claims
> they withhold. The row itself is never skipped by default. Deferring it again needs the
> operator's explicit words: keep with a new date, amend the spec, or waive by ADR.

## Checklist
<!-- tick with `date -u +%F` + evidence pointer (readout line) when done; never ticked by an agent on its own -->
- [x] 2026-12-03 (readout HUMAN-H21) Read access confirmed: the sessions that run this chain's tickets can read the Episteme repository (Episteme-r2), read-only. The readout says how access is given, never the credential itself (I-8; K13).
- [x] 2026-12-03 (readout HUMAN-H21) The commit to port from named: one full commit id of Episteme-r2, written in the readout with the date it was chosen. Spec §11.12 cites `7f69402d` (where E-1 and E-2 were verified absent); the research read the ported files at `e1a536ed`. The operator pins one of them, or another, and the readout says why.
- [x] 2026-12-03 (readout HUMAN-H21) The ported paths that M0.4, M0.6, M0.7 and M0.9 name in their Load lines, and the cue-list source M3.5 names (Part 06 §6.5, §6.16), exist at that commit, or each missing one is listed in the readout. A ticket whose path is missing stops and asks; it never re-derives the rule.

## Exit criterion
All three items ticked with `date -u +%F` and an evidence pointer, and the readout names the pinned commit. M0.4, M0.6, M0.7, M0.9 and M3.5 then port at that commit.

## Shared decisions and their owners
- What each ticket ports, and the rule that a port keeps the rules and values, not the code, are the tickets' own (Part 04's introduction; M0.4, M0.6, M0.7 and M0.9 Load lines). This row supplies only access and the commit.
- Spec §11.12's `7f69402d` stays the record of where E-1 and E-2 were verified absent. REC.3 reads Episteme-r2 at its own pinned commit for E-1 to E-7 (spec §11.10's tail line); this row does not fix that one.
- M3.5 ports Part 06 §6.5's normative cue list at this commit (Q-102). Unlike the four M0 tickets it has a floor: if this row is not ticked when M3.5 runs, M3.5 ships §6.5's starting list and opens a kind-V D-row citing H21 (its § Notes), which GATE-G2 row 7 reads.

## DEFERRALS rule for tickets that run before this completes
A ticket that depends on this row but runs before it is ticked opens a `D-<TICKET>-<n>` row
(kind `P`) in `DEFERRALS.md` — why deferred = "H21 pending · withholds: <claim>", unblocked by =
"H21 · owner: the operator · trigger: before M0.4", how to verify — and reports "gate
pending": never a failure, never a fabricated pass, never a claim this row withholds (DEFERRALS
rule 5; spec §11.8 deferral rule). M3.5 follows this rule for its cue list. For M0.4, M0.6, M0.7 and M0.9 the port is the ticket's core and has no
other source, so each stops and asks before it starts rather than running on a D-row (their `Gate status`).
