# ADR-057: M3.9 pass 2: the plan behind its spend estimate

- **Status:** Accepted
- **Date:** 2026-12-21
- **Ticket:** M3.9
- **Requirement ids:** REQ-D3-11, REQ-D3-13, REQ-D3-26, REQ-C4-27
- **Spec:** Part 10 §10.7, §10.9, §10.10, §10.14; Part 11 §11.2

## Context

Pass 2's paid calls wait for the operator's go on an estimate that the harness prints (the contract's fifth Gate status
item). ADR-055's `pass_one` covers pass 1 only, so run today it would count pass 1 again. Pass 2 also leaves some things
open: how much of R1 is left, which of R1's Asks are streamed, how many judge flags the labelers will see, what the judge
uses per request, and how many relevance top-ups the rerank gate needs. Pass 1 has measured usage: 407 ledger rows.

## Decision

1. **The plan is code** (`es_eval.answerpass.pass_two`), and `es-eval answers estimate` prints it (`--pass 2`, the
   default; `--pass 1` prints the plan that was approved). Lines B and C, and Voyage's line, are printed beside the plan.
   They are not part of it: B and C each need their own go (§10.14), and Voyage is outside Q-27.
2. **What R1 still runs** is every item outside the reserve (GA, GA-N, GA-U, GA-X; GSum) less the items pass 1 ran. That
   count is read from the committed pilot report (`eval/reports/m3.9-pilot.json`, `per_item`): 33 Asks and 17 summaries,
   which leaves 26 Asks and 15 summaries. The pilot's turns belong to R1's pinned run `m3.9-p1-r1` (ADR-056).
3. **R1 streams 10 more Asks.** §10.10 streams 20 of R1's Asks and records them for CI, and the pilot streamed 10 of
   them. The other Asks and the summaries go by Batch.
4. **R2 and R3 each run 34 Asks**: GA's 30 dev items and GA-X's 4 items outside the reserve. This follows the operator's
   decision of 2026-12-16T05:45:57Z to keep the reserve. Prompt version 2's `S` comes from `count_tokens`, which is not
   billed.
5. **One Batch turn in ten is paid twice.** Pass 1 found that a turn run again to read its Batch reply can get another
   pack (pass 1, finding 1). Every Batch step of Claude allows for this.
6. **The judge is calibrated once, at effort low**, on the 24 labelled answers, the 15 labelled summaries and 200
   perturbations. Its runs cover R1's other 35 Asks and 17 summaries, and R2 and R3. The labelled 39 are judged in
   calibration, so they are not judged again. The expected tokens are the labelers' measured ones (lines 11 and 12),
   since the judge, at a lower effort, is taken to use no more. The caps are at least twice the expected output and above
   every input measured.
7. **Flag confirmation is planned for 30 answers per labeler, with 20 expected.** Each labeler labels the whole answer
   that a flag is in, as for line 11. Answers that are already labelled cost nothing.
8. **Line 2 covers GS-M's 30 seeds (D-M2.1-1) and up to 212 rerank top-ups, with 60 expected.** A top-up is one GS-T dev or
   test query whose reranked top 10 holds a document that has never been judged.
9. **The projection after pass 2** holds R6's line 9 and R6's share of line 13 at their budgets.

## Consequences

- At its worst, pass 2 takes the ledger to $21.29 of the $22.52 stop figure, with the reserve held. That leaves $1.23,
  which is not enough for B and C at their worst. At the expected figures the projection after R6 is $16.24, so B and C
  could still run later from measured spend.
- Line 8 is expected slightly above its budget ($1.46 against $1.39), because the plan keeps ADR-055's conservative cost
  per Claude call. Pass 1 measured less.
- Terra's usage is assumed, since no Terra call has been made yet. A session that needs more than its cap stops. The cap is
  then changed here, and the estimate is printed again.
- The four sentences that HUMAN-H7 has not settled leave the consensus (`labels.consensus`). They therefore stay out of the
  judge's calibration and out of every figure that rests on them (LEDGER GATE DECISIONS 2026-12-21T16:41:58Z). This does
  not change the plan's size.

## Alternatives considered

- **One estimate for pass 1 and pass 2 together.** Pass 1 is spent. Its plan would be counted twice.
- **The spec's assumed tokens for line 13 (5,500 / 3,000).** Pass 2's worst case would be $17.98, which the stop rule
  refuses. Pass 1 measured about 3,500 / 900 for the same request.
- **Stream all of R1's remaining Asks.** The cost of R1's Asks would double, and only 20 recordings are needed.

## Revisit trigger

- Terra's first session uses more than its caps, or its calibration at effort low fails (then effort `medium` needs a new
  estimate).
- The judge flags more than 30 unlabelled answers in the run that GATE-G2 reads.
- The rerank gate's spread rule grows the reference slice (the contract's stop-and-ask).
