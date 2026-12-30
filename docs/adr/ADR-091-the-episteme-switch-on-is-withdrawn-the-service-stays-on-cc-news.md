# ADR-091: The Episteme switch-on is withdrawn; the service stays on CC-NEWS

- **Status:** Accepted
- **Date:** 2026-12-30
- **Ticket:** REC.3
- **Requirement ids:** REQ-E1-16 (withdrawn); REQ-C1-21, REQ-E1-15, REQ-C6-33 (amended in place); REQ-C1-20 (unchanged)
- **Spec:** Part 01 §1.15; Part 03 §3.12; Part 08 §8.9, §8.13; Part 11 §11.10, §11.11, §11.12, §11.14

## Context
The ratified spec planned a later round in which Episteme's corpus replaced CC-NEWS at once (§11.12; Q-60, Q-76),
behind the prerequisites E-1 to E-5 (§3.12), followed by a merge that E-6 and E-7 prepared (§8.13, §11.11). The tail
row REC.3 was to read the other repository at a pinned commit and report on E-1 to E-7, and its memo was to seed that
round. Before REC.3 ran, the operator re-scoped the service: it stays a standalone public product on its current news
source (GATE DECISIONS 2026-12-30T09:27:24Z, **"yes on 1."**). The amendment is spec Q-114, made by
`decompose-spec mode=extend` before REC.3 ran.

## Decision
§11.12's Episteme switch-on and adapter 2 are withdrawn by operator ruling 2026-12-30. episteme-search continues on
CC-NEWS. Episteme rebuilds retrieval independently. (Q-114.)

1. **Withdrawn, not deleted.** §11.12's steps and rules, E-1 to E-5, the merge's E-6 and E-7, §1.15's full catalog
   diff and REC.3's read stay in the spec as ratified, each marked withdrawn. REQ-E1-16 is void.
2. **What stays.** The `DocumentSource` port and its fake feed (REQ-C1-20) stay: they keep the pipeline independent of
   the source and cost nothing. `sources.episteme.enabled` stays false and refused without E-2's contract version and
   E-5's fixture hash (REQ-E1-15, REQ-C1-21, amended in place), so the code and the configuration test that satisfy
   them are unchanged. §8.13's "Rule now" column (state keyed by `account_id`, the frozen key hash) and §1.15's name
   lists stay, and so do the merge-key lint and REQ-B1-43's lint.
3. **REC.3** keeps its landing and release plan and its release-notes draft; its note on the other repository holds
   the ruling's wording and nothing else; its memo seeds a round on the bounded public run.

## Consequences
- No ticket or round waits on E-1 to E-7, S2 or a re-drawn golden set; the backlog's next round is about the public
  run on CC-NEWS.
- Outlets that CC-NEWS does not carry stay absent. §8.9 no longer promises them, but the served coverage page
  (`es/console/templates/coverage.html`) still says they arrive with Episteme's corpus: that product text is owed to
  a later ticket (LEDGER OPEN FINDINGS 2026-12-30), because this amendment changes no product code.
- Adapter 2's contract, fake feed and refusal remain as dormant code with passing tests. Removing them would be a code
  change and a new ruling.

## Alternatives considered
- **Delete §11.12 and the E-items.** Rejected: the spec's convention withdraws and keeps (void ids, dated notes), and
  the landed code still cites them.
- **Void REQ-C1-21 and REQ-E1-15 too.** Rejected: both are landed M0 ids whose refusal still holds in code and test;
  voiding them would take them out of their seam and leave a tested behaviour with no requirement.

## Revisit trigger
A new operator ruling that brings a second document source, or that removes adapter 2's contract and its refusal
from the code.
