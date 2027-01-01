# ADR-094: M4c.7c: R6's steps, its go cap, and the reserve admitted only by R6

- **Status:** Accepted
- **Date:** 2027-01-01
- **Ticket:** M4c.7c
- **Requirement ids:** none owned. REQ-D3-17 is discharged for M4c.7 (D-M4c.7-1). Cited: REQ-D3-11 and REQ-F3-08 (the
  judge and the model-label banner), REQ-D3-13 and REQ-F3-12 (the rerank gate), REQ-D3-26 (the ledger rule)
- **Spec:** Part 10 §10.7 (the reserve), §10.9, §10.10 ("Runs", "An evaluation run, in order", "The confirmed-flag
  estimator", "Abstain floors"), §10.14; Part 06 §6.3, §6.13; Part 11 §11.9 (GATE-G2 rows 1 to 9, GATE-G3 row 1)

## Context

D-M4c.7-1: no `es-eval` step ran R6. Pass 1's and pass 2's item lists leave the reserve out, and their paid sessions
are held to those passes' own gos (`answerpass.within`, `within_two`). The operator inserted this ticket to build R6's
steps and run them, "about $3" inside the $22.52 stop with the $3.25 reserve held (GATE DECISIONS
2026-12-31T08:19:09Z, first row).

Three things had to be decided.

- **Who may read the reserve.** §10.7 reads it once, at R6. Nothing else may.
- **What holds R6's spend.** The operator's words give a figure ("about $3") but no cap.
- **Row 9 again "at N = 120".** GS-T grew to 265 by §10.7's power rule (ADR-038), and §10.9's spread rule is read
  once, before Δ̂.

## Decision

1. **R6's steps** are `es-eval answers r6-estimate | r6-pin | r6-run [--ga-x] | r6-proxies | r6-judge |
   r6-flags --role | r6-report` (`eval/es_eval/rsix.py`). They reuse pass 1's and pass 2's machinery:
   - `passone.run_items` for Claude by Batch;
   - `passtwo.judge_answers` and `passtwo.label_flags` for the judge and the labelers (factored out of pass 2's
     steps, unchanged for them);
   - `runreport`'s estimator, packets and banner;
   - `floors._retrieve_all` for GS-T's retrieval proxies.
   - One run id, `r6`. Its sessions' ids start `r6-`; row 9's Luna top-up, if needed, runs with `--run-id r6-topup`.
2. **The pin.** `run.json` is written once (`answerrun.RunConfig`). It holds the shipped prompt version (2), effort,
   k, pack budget, rerank window and recency. R6's pin also names the shipped `rerank_enabled`: `RunConfig` gains an
   optional field that the earlier runs' pins leave out, so their files do not change. `require_pinned` refuses any
   other run id, prompt version or a missing flag.
3. **The go cap.** `rsix.within` replaces `within` and `within_two`. R6's own ledger rows plus the next session's worst
   case may not pass **$4.00**. That figure is the planner's reading of "about $3", not the operator's words.
   `spend.authorize` runs with `hold_reserve=True` at every session, so no step draws the $3.25 reserve. `r6-estimate`
   prints the plan by line (9, 5, 13, 2), the ledger, the held reserve and the room under $22.52, before any paid
   call. Above $4.00 at the plan's worst case, it says to ask the operator and exits 1.
4. **The reserve is admitted only by R6.** `rsix.items` is the one item list that reads it. For row 9, `es-eval
   variants` and `es-eval unions` admit `--splits reserve` only with `--r6`. `passone._items`,
   `passtwo.run_items_of`, `r23_items` and `ga_x_items` keep refusing it, and their tests stay.
5. **Row 9 at R6** (`answers rerank-r6`, `rerankgate.gate_r6`):
   - N is every GS-T query: dev, test and reserve, 265.
   - m is what M3.9's spread rule read (96). It is taken from M3.9's committed report and not read again.
   - The readings are the same as M3.9's: uncorrected (Luna), corrected (the formula), deciding (Opus, §10.8 "Luna
     fails"), and the worst slice.
   - Rerank stays off as shipped whatever the result.
6. **No degraded search is scored** (the 2027-01-01 amendment):
   - The runners refuse. `searchruns` stops at once on a search that is not whole. `variants` stops after its
     retries. Either one raises `DegradedSearchError` naming the query and the run, and keeps no list.
   - The reader refuses. `rerank` and `rerank-r6` take a run file only with the report that made it. That report must
     count every query of `hybrid` served fused and every query of `hybrid_rerank` reranked.

## Consequences

- **The plan's worst case is far above $4.00.** At every item's caps it is $12.09; the expected cost is $3.53:
  - Claude: 100 Asks and 40 summaries by Batch, a tenth more allowed for;
  - Terra: 140 answers;
  - the labelers: 30 flagged answers each;
  - Luna: 53 pools.

  So `r6-estimate` stops for the operator before the first paid call, as the Gate status says. The stop rule also
  refuses the whole plan at its worst with the reserve held: $8.19 + $12.09 + $3.25 > $22.52. Each session is then
  held to the go cap, counting what R6 has spent.
- **GS-U is asked, so the true-abstain half of GATE-G2 row 5 gets a figure** (D-M3.9-5). GS-T's false-abstain proxies
  are read with R6's retrieval of all 265 queries.
- **GATE-G2 row 4 (summaries) is computed for the first time.** It reads the judge's confirmed rate over summary
  sentences, and any served summary with a run of k words (check 4).
- **The reserve read once stays read once.** A re-run of R6 is the operator's call (Q-80), funded by the reserve.

## Alternatives considered

- **Reusing `within_two` with a new go figure.** Rejected: it counts rows by date since pass 2's go, so it would also
  count M4c.7's and M4c.7a's rows.
- **A cap at the plan's worst case ($12.09).** Rejected: it is not the operator's figure, and it would not fit under
  the stop with the reserve held.
- **Reading the spread rule again at N = 265.** Rejected: §10.9 and REQ-F3-12 read it once, before Δ̂.
- **Leaving GS-U out, as pass 2 did.** Rejected: the true-abstain half of row 5 would stay unmeasured (D-M3.9-5), and
  the contract lists GS-U.

## Revisit trigger

- The operator gives R6 a different figure than "about $3", or releases the reserve: the go cap changes with a new
  ADR.
- A prompt version 3 ships (D-M3.9-3): R6's pin is then another run, under a new run id.
- The spread rule is amended to be read again at R6: `gate_r6` stops taking M3.9's m.
