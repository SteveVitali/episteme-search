# ADR-099: GATE-G3: sixteen M4 deferrals owed by rare events, later work or REC.2 are waived for GATE-G3 and re-scoped

- **Status:** Accepted
- **Date:** 2027-01-02
- **Ticket:** GATE-G3 (recorder's act, on the operator's decision in GATE DECISIONS 2027-01-02T08:22:46Z, first row)
- **Requirement ids:** the rows' own ids, unchanged, as their DEFERRALS rows cite them
- **Spec:** Part 11 §11.9 ("A gate does not pass while an open deferral is scoped to its stages"); DEFERRALS rule 4
  and rule 5 ("waive by ADR")

## Context
GATE-G3 does not pass while an open row of `docs/tickets/DEFERRALS.md` is scoped to M4a, M4b or M4c. Sixteen of them
cannot close before launch without waiting on a rare event, a drill VM, a later ticket or the spec reconciliation
(REC.2). None stops a person from using the service. ADR-041 settled the same question for GATE-G1. The operator was
asked whether they may wait until after launch and answered "Yes, move all 16 (Recommended)".

## Decision
1. **Waived for GATE-G3 only.** The rows below no longer hold GATE-G3 shut under DEFERRALS rule 4. Each stays open, and
   its obligation, how-to-verify and owner are unchanged. Only the gate that waits on it moves.
2. **What each row waits on now:**

   | row | closing seam | where it is read |
   |---|---|---|
   | D-M4c.3b-1 | the operator sets `es-deny-incident` in a real incident | that incident; GATE-ACCEPT at the latest |
   | D-M4c.5a-1 | the first real safety-record write (GATE DECISIONS: verify at first real use) | that write; GATE-ACCEPT at the latest |
   | D-M4c.5b-2 | the first refused rewrite of a user-state copy | that event; GATE-ACCEPT at the latest |
   | D-M4c.7y-2 | the next worker alert ((b) is done) | that alert; GATE-ACCEPT at the latest |
   | D-M4c.10-2 | a fork's pull request (b) and a workflow-started deploy (c); (a) is done | GATE-ACCEPT |
   | D-M4c.10-3 | the next restore drill's VM | that drill; GATE-ACCEPT at the latest |
   | D-M4c.10-4 | the orchestrator's read on or after 2027-01-08 | that read; GATE-ACCEPT at the latest |
   | D-M4a.1-4 | the ticket that builds the embedding-space migration (none in this plan) | GATE-ACCEPT |
   | D-M4c.6-1 | a real cold path, or the operator | GATE-ACCEPT (its own trigger) |
   | D-M4c.6-2 | before the first RB-4 run | GATE-ACCEPT (its own trigger) |
   | D-M4a.4-2 | REC.2 (spec reconciliation) | REC.2 (its own trigger); GATE-ACCEPT reads it |
   | D-M4a.5-2 | REC.2 (spec reconciliation) | REC.2 (its own trigger); GATE-ACCEPT reads it |
   | D-M4a.6-1 | REC.2 (spec reconciliation) | REC.2 (its own trigger); GATE-ACCEPT reads it |
   | D-M4b.2-3 | REC.2 (spec reconciliation) | REC.2 (its own trigger); GATE-ACCEPT reads it |
   | D-M4c.9a-1 | REC.2 (spec reconciliation) | REC.2 (its own trigger); GATE-ACCEPT reads it |
   | D-M4c.10-6 | REC.2 (spec reconciliation) | REC.2 (its own trigger); GATE-ACCEPT reads it |

3. **Not covered.** The rows that still hold GATE-G3: D-M4c.7c-1 and D-M4c.7d-1 (the four-user benchmark), D-M4c.10d-1
   and D-M4b.4-1 (the contact address), D-M4c.10d-2 and D-M4c.10-7 (the operator's ticks), D-M4c.7-3 (one hosted MCP
   client), D-M4c.7-4 (the Voyage limits) and D-M4b.4-2 (publishing the texts, on launch day). This ADR records no
   disposition of GATE-G3.

## Consequences
- No `pulumi up` runs after a disk restore until D-M4c.6-2 is settled (RB-4 already says so).
- REC.1's backlog and GATE-ACCEPT inherit the rows, and their readouts count them.

## Alternatives considered
- **Close them first.** The operator declined: some need a drill VM at a cost, and some wait on an event nobody can
  schedule.
- **WONTFIX.** Each is still a real obligation.

## Revisit trigger
- A row turns out to affect people who use the service, or its event happens: close it there.
- The spec reconciliation (REC.2) finds that one of its six rows needs a code change.
