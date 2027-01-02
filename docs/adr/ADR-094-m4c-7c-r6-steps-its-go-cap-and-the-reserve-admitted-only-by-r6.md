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

## Amendment 2027-01-01T23:32:43Z: the operator's go cap

The operator answered the Gate status's first stop-and-ask line (GATE DECISIONS 2027-01-01T23:28:17Z, kind decision):
"Yes, up to $6 (Recommended)", to the option "Each step starts only if its own worst case still fits under $6, so the
total can't go over. [...] It stays inside your $22.52 evaluation limit ($8.19 spent so far), and the $3.25 reserve
isn't touched. I'd ask again before going past $6."

- **Decision 3 now reads $6.00, the operator's figure,** in place of the planner's $4.00 (`rsix.GO_USD`). It is a cap
  on the whole of R6, not on each session: R6's rows plus the next session's worst case stay at or under $6.00, and a
  session that would not fit is refused and the operator asked (`rsix.within`, unchanged in shape).
- **The plan's worst case ($12.09) is not binding.** `r6-estimate` prints it, then reads R6 at most at the go cap:
  it exits 1 only if R6 at that most would reach the held reserve. At $8.19 spent: $8.19 + $6.00 + $3.25 = $17.44 of
  $22.52.
- The $22.52 stop and the held $3.25 reserve stand (`hold_reserve=True` at every session).
- This is the revisit trigger's "a different figure", recorded here rather than in a new ADR because ADR-094 had not
  landed: the same ticket, before its first paid call.
- **A Batch outlives its session.** R6's Batches wait for minutes to hours, and a session may be lost while one waits
  (killed, the machine short of memory, the harness's session ended). Such a Batch still bills. So:
  - Claude: each Batch is recorded as `batch-<id>.json` in `--work` when sent (as before) and renamed
    `collected-batch-<id>.json` once stored and deleted at the vendor (`answerrun.run_turns`'s `collected`). `r6-run`
    first collects every Batch still under its first name (`rsix.collect_left`): ledger rows, then replies, then the
    deletion. Its turns then replay those replies at no cost, and the go cap reads their cost before anything is sent.
  - The judge and the labelers: a session given a journal (`openai-batch-<file>-<role>.json` in `--work`) writes the
    Batch and file ids and the custom ids with their item ids there before it waits, and drops it once every call is
    ledgered. The next `r6-judge` or `r6-flags` collects a journal's Batch under a new session of the step that covers
    its items, held to the go cap like any other (`JudgeSession.resume_batch`, `labels.resume_all`,
    `passtwo.resume`); a session refuses to send while a journal is left.
  - A stop between a Batch's ledger rows and its record's removal counts its calls twice on the next collection,
    never not at all: the go cap errs toward stopping early.

> Amended 2027-01-02 (the run, session 4): R6 ran under its steps and go cap, with rerank on (ADR-097) and a new pin
> (bd4648c; the unused rerank-off pin kept as superseded). R6's ledger rows came to $1.604432 of the $6.00 go cap, and
> no step drew the $3.25 reserve. `eval/reports/r6-2027-01-02.{json,md}`: GATE-G2 rows 1 to 7 pass on their figures,
> and no sentence is counted. Row 9 with the reserve passed in session 3. The reserve was read by R6's steps only.
