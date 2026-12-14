# ADR-041: GATE-G1: sixteen M0/M1 deferrals owed by later seams or outside the chain are waived for GATE-G1 and re-scoped to their closing gates

- **Status:** Accepted
- **Date:** 2026-12-14
- **Ticket:** GATE-G1 (recorder's act, on the operator's decision in GATE DECISIONS 2026-12-14T16:53:10Z, Q5)
- **Requirement ids:** the rows' own ids, unchanged: REQ-E1-09 (D-M0.1-2), REQ-B2-31 (D-M1.7a-1 to -3),
  REQ-D3-15 (D-M1.9-3), REQ-C2-26 (D-M1.9-12); the others as their DEFERRALS rows cite them
- **Spec:** Part 11 §11.9 ("A gate does not pass while an open deferral is scoped to its stages"); DEFERRALS rule 4
  and rule 5 ("waive by ADR")

## Context
GATE-G1 (`docs/tickets/31_GATE-G1__search-quality-after-m1.md`, § DEFERRALS rule) does not pass while an `OPEN`
row of `docs/tickets/DEFERRALS.md` is scoped to M0 or M1. Its readout (`docs/build/readouts/GATE-G1.md`,
agent-drafted sha256 1a7694d481e1) counted 20 such rows. Sixteen of them cannot close inside M0 or M1. Their
closing ticket is a later seam (M2.1, M3.2, HUMAN-H6, M4a.1, M4c.3a, M4c.6, M4c.9, or the next synchronous OpenAI
call in M3.8/M3.9), or their trigger lies outside the chain (the dedup rung-3 switch, the Episteme adapter, the
`pg_textsearch` spike, the S1 text-copy deadline). D-M0.1-2 also waits on a docs-only change reaching CI on `main`.
Between 2026-12-14T18:45:17Z and 2026-12-14T18:48:23Z (clock reads), the recorder read the `test` job of all 169 `ci` runs on GitHub. None finished green with its work
steps skipped, so no such change has reached CI yet. The readout asked the operator (question 5) whether to
re-scope these rows, mark them WONTFIX, waive them by ADR, or keep the gate shut. The operator answered "Re-scope to
their seams (Recommended)" (GATE DECISIONS 2026-12-14T16:53:10Z, Q5). The option read: "an ADR waiver moves each to
its own closing ticket's gate; D-M0.1-2 is checked by reading CI on a docs-only push; GATE-G1 no longer waits on
them".

## Decision
1. **Waived for GATE-G1 only.** The sixteen rows below no longer hold GATE-G1 shut under DEFERRALS rule 4. Each
   stays `OPEN`, and its obligation, how-to-verify and owner are unchanged. Only the gate that waits on it moves.
2. **Each row's new closing gate** (the gate after its closing seam in the manifest's chain order):

   | row | closing seam (from the row) | gate that now waits on it |
   |---|---|---|
   | D-M0.1-2 | the first docs-only pull request or push whose `test` reads `docs_only=true` with every work step skipped | the next gate after such a run exists (read by the recorder at each gate); GATE-G2 at the latest |
   | D-M0.7-2 | the operator's decision to switch dedup rung 3 on (outside the chain) | that decision (its trigger, unchanged); no chain gate |
   | D-M0.8-2 | enabling the Episteme adapter (§11.12; outside the chain) | that enabling (unchanged); no chain gate |
   | D-M0.8-4 | enabling the Episteme adapter, or a spec amendment | that enabling or amendment (unchanged); no chain gate |
   | D-M0.8-5 | M4c.9, or the first operator rerun of a failed file | GATE-G3 |
   | D-M1.2a-1 | M4c.3a | GATE-G3 |
   | D-M1.7a-1 | M3.2 | GATE-G2 |
   | D-M1.7a-2 | M4a.1 | GATE-G3 |
   | D-M1.7a-3 | M4c.3a | GATE-G3 |
   | D-M1.7a-4 | M4c.6 | GATE-ACCEPT (unchanged) |
   | D-M1.7b-1 | M2.1 | GATE-G2 |
   | D-M1.8a-1 (the synchronous OpenAI `store` read-back; the Gemini half is WONTFIX) | the next synchronous OpenAI call, M3.8/M3.9 | GATE-G2 |
   | D-M1.8c-1 | HUMAN-H6 (before M3.9's first labeler call) | GATE-G2 |
   | D-M1.9-3 | M2.1 | GATE-G2 |
   | D-M1.9-5 | the operator: drop or renew the S1 text copies | its deadline, unchanged: 2027-03-08 for the reminder, 2027-03-15T08:49:56Z the bound; whichever gate comes first after that date also waits on it |
   | D-M1.9-12 | the operator opens the `pg_textsearch` spike ticket (graduation), or a spec amendment | that act (unchanged); no chain gate |

3. **Recorded in the rows.** Each row's status cell gets a dated note pointing here (DEFERRALS rule 2: no row is
   deleted or rewritten).
4. **Not covered.** This ADR does not touch the rows that still hold GATE-G1 shut: D-M1.10-1 and D-M1.10a-1 (row
   6); D-M1.4-1 (it closes on the first green `nightly` on `main` with `ES_CCNEWS_CONTACT_URL` set, Q2; the variable was set
   2026-12-14T16:54:03Z, and the last `nightly`, 49213414566 at 04:35:53Z, ran before that); and D-M1.9-6 (HUMAN-H5's ticks and the transcripts confirmation, question 4). It does not cover D-M1.5-1
   either: Q3 re-scoped it to M3.4a, and DEFERRALS records that in its note of 2026-12-14T17:31:31Z. It does not
   record GATE-G1's disposition. That, and the confirmation of the agent-drafted hashes, are still owed in the
   operator's own words.

## Consequences
- GATE-G1's DEFERRALS rule then reads only D-M1.4-1, D-M1.10-1, D-M1.10a-1 and D-M1.9-6 as gate-blocking.
- GATE-G2 and GATE-G3 inherit these rows. Their readouts must count them as scoped to the gate, even though their
  ids carry an M0 or M1 prefix.
- Four rows (D-M0.7-2, D-M0.8-2, D-M0.8-4, D-M1.9-12) have no chain gate. They stay OPEN until their outside trigger,
  and GATE-ACCEPT lists them among the accepted open items.

## Alternatives considered
- **Keep GATE-G1 shut until each row closes.** This would wait on M2 to M4c work and on acts outside the chain. The
  gate after M1 would then be unpassable by construction. The operator rejected this.
- **WONTFIX.** Every row is still a real obligation. Closing them unmet would lose them, against DEFERRALS rule 2's
  intent.
- **One ADR per row.** This would add sixteen records for one decision. The operator's option named "an ADR waiver".

## Revisit trigger
- A closing seam named above is split, moved or dropped by a later decompose-spec mode=extend. Re-point the row.
- A row turns out to be closable inside M1 after all, for example when a docs-only `test` run on `main` closes
  D-M0.1-2. Close it there; this ADR is not reopened.
- The operator disposes GATE-G1 as NOT-PASSABLE for a reason that touches one of these rows.
