# ADR-093: M4c.7b: the search speed (the relaxed query by halves, no parallel worker for `es_api`, the 503's class logged)

- **Status:** Accepted
- **Date:** 2027-01-01
- **Ticket:** M4c.7b
- **Requirement ids:** none owned; cited: REQ-C2-23, REQ-D3-25, REQ-C2-29, REQ-E1-14 (REQ-C2-09 and REQ-D3-14 not
  engaged: the dense leg is unchanged)
- **Spec:** Part 05 §5.2.4 (step 3, amended by Q-118; spec v1.14), §5.1.1, §5.11.3, §5.12; Part 03 §3.1.1 (role settings, design values);
  Part 10 §10.2, §10.9, §10.13; Part 11 §11.9, §11.11.1

## Context

On es-vm the benchmark `bench-2026-12-31.json` breached 29 of §10.13's targets, and answered `unavailable` 51 times
at concurrency 4. The read-only diagnosis (`eval/reports/speed-2027-01-01.md`, with figures in its `.json`) found
three causes.

1. **The 51 `unavailable` answers are 51 statement timeouts.** Each was the role's 5 s `statement_timeout` on
   §5.2.4's relaxed statement. Postgres logged exactly 51 cancels in the bench's hour, all on that statement. The
   search route mapped each to §5.11.3's 503 and logged nothing, so the class was unknown until journald was read.
2. **The GS-K lexical tail is the relaxed query's size.**
   - The query is written as step 3 words it: the OR of every k-lexeme AND combination. At n′ = 8 that is 56 clauses
     of five, 280 operands, with each lexeme repeated 35 times.
   - PostgreSQL's GIN check of a tsquery costs work per operand over every candidate posting. 1,716 of the slowest
     statement's 1,894 ms is its Bitmap Index Scan, with 13,168 buffer hits and 0 reads.
   - Level 2's p95 is 1,429 ms on es-vm, and 59 of the 62 GS-K queries over 450 ms were relaxed.
3. **One parallel worker per `es_api` statement contends with itself on two vCPUs that are one core.**
   - A hybrid's two statements ask for three processes.
   - On a drill copy, one hybrid's streams side by side gave level 1 a p95 of 137 ms with the worker against 42 ms
     without.
   - The dense leg gains little from its worker: warm and alone, p50 is 451 ms with it against 418 ms without.

The dense leg itself is an exact scan. It costs about 390 ms of CPU warm on one core: about 220 ms for the scan with
the Hamming prefilter, about 170 ms for the top-200 heapsort, and about 1 ms for the rescoring. A cold read of
`doc_embeddings` adds about 100 ms. That scan sets the floor for `semantic`, similar documents and every first page at
concurrency 4.

## Decision

The fix stops at rung 1 of the contract's order, §5.12's "defects, and design values", plus one spec erratum.

1. **The search route logs a 503's class, never its text.** Each `raise unavailable()` in `es/api/routes/search.py`
   (sources, retrieval, freeze, later page) now writes one `es.api` line first:
   `database unavailable on EP-01 <step>: <class>`. For a `RetrievalUnavailableError` the class is its cause's, for
   example `QueryCanceled` or `PoolTimeout`. The message is left out, because a statement's error can echo its
   parameters.
2. **`es_api` runs without a parallel worker.** Migration `0004_api_no_parallel_workers.sql` runs
   `ALTER ROLE es_api SET max_parallel_workers_per_gather = 0`.
   - §3.1.1 names this role setting (1 as designed) as a design value Part 09 §9.1 tunes on the VM at M4c.
   - §5.1.1 still says the API role sets 1, "one parallel worker fits two vCPUs". Amending that sentence was Q-118's
     part (ii), which was not put to the operator, so it is not approved. The migration stands on §3.1.1's rule alone,
     and §5.1.1 (with `07_C2`'s two mentions) goes to spec reconciliation as a dated OPEN FINDINGS line.
   - The migration is additive (I-7); 0002 and 0003 stay as they were.
   - It changes no result: parallelism changes a plan's execution, not its rows.
   - Rollback: `ALTER ROLE es_api SET max_parallel_workers_per_gather = 1`, run by `es_owner` (D-M4c.7b-1).
3. **The relaxed query is written by halves (Q-118, a spec erratum to §5.2.4 step 3).**
   - "At least k of n′" is built recursively: at least i of the first half AND at least k − i of the second, ORed over
     i (`es.search.lexical.at_least`).
   - It is true for exactly the same documents as the OR of every combination. It holds the same distinct lexemes and,
     for 1 < k < n′, the same top operator `|`.
   - PostgreSQL's `ts_rank` reads only a query's distinct operands (it sorts and de-duplicates them) and its top
     operator (the AND or the OR ranking), so the rank is the same number.
   - At n′ = 8 it has 48 operands instead of 280.
   - Shown three ways:
     - a truth-table unit test for n′ from 3 to 8;
     - a database test, with and without hard parts, of identical rows and bit-identical `ts_rank` for every n′ and k;
     - on a drill copy of production, all 184 relaxed GS-K queries returning identical rows (ids, `ts_rank`,
       `matched`) at a level-2 p95 of 204 ms against 1,264 ms.
   - The spec's text said how the query is written, not only what it means, so the change is an erratum under the
     amendment protocol. The operator approved it as Q-118 part (i): "Yes, use the shorter form (Recommended)" (GATE
     DECISIONS 2027-01-01T07:17:50Z). Step 3 now reads "at least k of the n′ lexemes", written by halves (spec v1.14).
     The ruling covers no deploy.
4. **The quality-trade rule (the planner's, recorded here).** A speed fix that changes any ranked id follows §10.9: the
   worst-slice rule, and for the kinds §10.9 names, its adoption rule. Known-item MRR@10 stays at least 0.80, and ρ
   stays at least 0.97 if the dense leg changes. **Any measured loss in GS-T nDCG@10 or MRR@10** (the paired
   bootstrap's point estimate below the shipped one) is a quality trade: the run stops and asks. None of the three
   fixes changes a ranked id, so the rule is not engaged here. It binds any later speed fix.

## Consequences

- **Projected lexical leg (inferred).** The 51 timeouts' statement is six times faster at its tail. Per GS-K query,
  the lexical leg's statements project to a p95 of 322 ms against 1,052 ms.
- **Concurrency 4 on the drill.** Four concurrent sessions passed 5 s 0 times in 79 level-2 statements with the fix,
  against 10 times before.
- **Hybrid at concurrency 1** is then bounded by the dense leg's p95, about 0.69 s. Whether it meets 0.8 s with the
  query embedding and fusion only the re-measurement shows.
- **Still dense-CPU bound.** `semantic` cold, similar documents, and first pages at concurrency 4 remain bound by the
  exact scan's CPU on two vCPUs:
  - similar's scan p95 is 562 ms;
  - the warm dense leg alone is about 420 ms against `semantic`'s 350 ms;
  - four concurrent dense scans have a p50 of about 1.5 s.

  No rung below graduation reaches them. This ADR records them as a stop-and-ask with the numbers: §5.12.3's HNSW, or
  a larger VM (§11.11.1). Both are the operator's, at a ticket. The re-measurement gives their final values.
- **What only the deploy proves.** The 503 line and whole-request latencies run only in the release's image and on
  es-vm. D-M4c.7b-1 carries the deploy, the migration's rollback and the re-measurement.
- **Cost.** `lexical.relaxed_tsquery`'s text is longer to read than a flat OR of ANDs. `at_least` is pinned by a
  truth-table test against the combinations, and by a database test of identical rows.

## Alternatives considered

- **Raising `API_POOL_MIN`.** Against it: there were 3 serial fallbacks (`search_dense_serial`) in the whole bench, so
  `spare()`'s idle-only rule was not the cause.
- **A longer `statement_timeout`.** It would turn a 503 into a slower 200 while the statement stayed slow. The contract
  lists it only as a design value, and the evidence says the statement was the fault.
- **`SET LOCAL` settings (D-3).**
  - `work_mem`, `random_page_cost`, `enable_hashagg` and `enable_seqscan` did not help.
  - `enable_sort = off` tips level 2 to ADR-026's index walk: plan cost 146,914 against 2,250.
- **RB-8's lever 2 (GIN `fastupdate`, `REINDEX`).** Against it: the level-2 scan reads 0 blocks, and its time scales
  with the operands on the same index, so there was no pending-list or bloat evidence. Lever 1 changes only the
  metric. Lever 3 is a ticket of its own.
- **RB-8's step 3 (a shorter window).** The hot set is 2.45 GB, below the 4.0 GB line; the window is not shortened.
- **§5.12.2's options (fewer rescoring candidates, a 512-dimension copy).** Both change results. They reach only the
  roughly 100 ms cold read, not the scan's roughly 400 ms of CPU.
- **§5.12.1's W = 30.** It applies only to rerank, which is off (REQ-C2-28).
- **The simple recursive form** ((a & at least k−1 of the rest) | at least k of the rest). It has the same rows with
  125 operands at n′ = 8, and a p95 of 475 ms on the drill. The halves form (48 operands, p95 204 ms) won.
- **A lexical candidate pre-filter or a different relaxation.** Either would change which documents match: a §10.9
  change with S1 evidence, for a later ticket if the re-measurement still misses.

## Revisit trigger

- **The re-measurement (D-M4c.7b-1) still breaches GATE-G3 rows 2 or 3 on the lexical leg.** Then the relaxed query's
  evaluation is not the last cost, and the plan's next node is.
- **Any target stays missed on the dense leg.** That is a graduation ticket: HNSW or a larger VM.
- **es-vm's shape changes to four or more vCPUs, or to two real cores.** The parallel worker's trade is measured again.
- **A PostgreSQL major release changes `ts_rank`'s reading of a query's distinct operands.** The database test of
  identical rows catches this in CI.
