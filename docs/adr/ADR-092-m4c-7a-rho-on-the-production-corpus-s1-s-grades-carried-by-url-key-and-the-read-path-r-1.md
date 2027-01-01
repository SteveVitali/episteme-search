# ADR-092: M4c.7a: rho on the production corpus, S1's grades carried by `url_key`, and the read path R-1

- **Status:** Accepted
- **Date:** 2027-01-01
- **Ticket:** M4c.7a
- **Requirement ids:** none owned; discharges the late clauses of REQ-C2-09 and REQ-D3-14; cited: REQ-C3-18,
  REQ-F1-08, REQ-C6-16, REQ-D3-25
- **Spec:** Part 05 §5.3.1, §5.3.5; Part 10 §10.7, §10.9 (the rho row), §10.13; Part 11 §11.9 (GATE-G3 row 5),
  §11.11.1 ("Rescoring"); Part 09 §9.6 item 3; Part 03 §3.1.1; Part 04 §4.14

## Context

§10.9 measures rho "on GS-T + GS-K with real vectors: S1 at M1, the production corpus at M4c". M1.9 measured it on S1
(0.9915 at C = 200, `eval/reports/m1.9-search-gates.json`); no tool measured it on production (D-M4c.7-2). Production
holds no golden grades of its own: its documents are drawn from the same CC-NEWS stream as S1, and its 90-day window
holds S1's days (2026-11-10 to 11-30) until 2027-02-08. The operator chose to build and run the measurement on the live
database, read only (GATE DECISIONS 2026-12-31T08:19:09Z, first row), and, for D-M4c.7-5, the runbook over a spec
amendment (2026-12-31T20:14:13Z, "Just document it"). The contract asks this ticket to own the measure, the carry-over
rule and its fallback, and R-1's path, session and batching.

## Decision

1. **The measure.** rho is D-M4c.7-2's definition over S1's dev and test queries (GS-T 212 items, GS-K 320; never the
   reserve), scored by `searchgates.rho_values` and `metrics.rho` exactly as M1.9's `gates` step scored S1: GS-T by
   the gate's labels (the Opus reference and union labels, with their copies, through M1.9's pools), recall on the
   condensed list; GS-K by its construction label (S1's group and anchor), recall on the served list. S1's grades are
   carried to production by `url_key`: a production document with the same `url_key` as a graded S1 document carries
   its grade. Query vectors come from M1.9's cache only (`es-eval rho-prod prepare`); a miss refuses; no Voyage call.
2. **The lists are the two legs' own rows.** The shipped leg is `es.search.dense.scan_sql` rendered for the window
   `[now() - search_window(), the read time)` and run as it ships (C from `--c`, default the configured 200); the
   denominator is `searchruns._EXACT`'s predicates over every vector. Each returns its `LIST_LENGTH` (200) rows, mapped
   to `url_key` through `listable_documents` (a row with no listable document keeps its id and carries no grade). M1.9 scored the pipeline's collapsed semantic list; this tool does not run the pipeline on es-vm (it
   would need the product's services and a request context there). rho is the candidate stage's property and both
   legs are read the same way. On S1 the two readings agree: the legs' own rows give 0.9918 over 531 queries (GS-K
   0.9833, identical), against M1.9's 0.9915 (the S1 run of this tool, run ledger).
3. **The carry-over bar and the fallback.** Coverage is, per set, the share of queries that keep at least one relevant
   S1 document in the measured corpus (by `url_key_hash` under the legs' own predicates), and the share of relevant
   documents found. If either set is below 90% (the planner's bar), the report gives "rho on the covered queries" over
   the queries that keep one, labelled, with n, beside the full sets' figure (shown, never claimed) and the label-free
   overlap (the shipped leg's recall of the exact scan's top 100, not §10.9's rho). GATE-G3 row 5 is the operator's.
4. **R-1, the read path.** `psql` in the db container as `es_api` (the container's local connection admits it with no
   secret; re-confirmed 2027-01-01T00:09Z), over the operator's IAP SSH. Every session sets and reads back
   `default_transaction_read_only = on`, `max_parallel_workers_per_gather = 0` (one core), the statement limit and
   `application_name = es-rho` (`PGAPPNAME`: psql's own name overrides `PGOPTIONS`' `application_name`). Each
   statement runs alone in `BEGIN READ ONLY`, with psql stopping at the first error, so a cancel ends its session.
   The vectors are `\bind` parameters, streamed on the session's standard input; nothing is written on es-vm.
5. **Batching: one pass over `doc_embeddings` per batch.** A batch's shipped statements run first (one session, one
   statement at a time). The exact scan of the batch is then one statement: a single scan of `search_docs` joined to
   `doc_embeddings`, with a lateral over the batch's vectors, keeping for each query only the documents within its
   bound, then the first 200 by cosine distance and `document_id`. The bound is the shipped leg's 200th row's
   distance (widened by 1e-9): the shipped leg returns 200 documents within that distance, so the exact 200th is no
   farther, and every document of the exact top 200 passes. The result is `_EXACT`'s for each query (DB test; 30 of 30
   S1 queries identical to `ExactDenseRetriever`), with a per-query sort of a few hundred rows instead of one per
   document. A query whose shipped leg returns fewer than 200 rows is unbounded.
6. **R-1's bounds** are the contract's: the statement limit is four times the slowest of three calibration exact passes,
   each capped at 60 s; a pause after each pass at least as long as the pass; a 3-hour cap; every 10 minutes
   `/healthz` (200 within 1 s) and the role's new statements' mean time (at least 20 calls; more than twice the
   pre-state's stops), R-1's own statements left out by their `es_rho` mark and utility statements by their verb;
   two cancels in a row stop. The start is in the request log's quietest hour of the last 7 days.
7. **The window's end.** The tool refuses from S1's first day plus production's `window_days` (2027-02-08 at 90 days):
   after it, production no longer holds S1's days.

## Consequences

- GATE-G3 row 5 and §11.11.1's Rescoring trigger get a production value by a re-runnable tool; M4c.7b re-runs it
  (`--c`, or a changed `scan_sql`) before 2027-02-08.
- The ranked lists and the vectors stay outside git (I-6, I-9); the committed report holds aggregates and hashes.
- The measurement differs from M1.9's in its lists (decision 2): a later comparison across the two reads the legs'
  own rows on both sides or names the difference.
- A coverage below 90% yields a labelled covered-queries figure, which the operator may or may not accept as row 5.

## Alternatives considered

- **The pipeline's collapsed lists on es-vm** (M1.9's shape): needs the product's services, a request context and an
  API role session per query on the live VM; rejected for the extra load and surface, given decision 2's agreement
  on S1.
- **`_EXACT` once per query**: 532 full scans of 2 GB `doc_embeddings` on the live VM; rejected for the load (the
  contract asks for few passes).
- **One pass with a per-query window sort over every document**: exact, but sorts documents × queries rows per pass
  and spills; the bound makes the same result cheap.
- **Reading the vectors out and scanning on the build machine**: moves 2 GB of production vectors off the VM; not
  R-1's output.
- **Production's own grades**: none exist; labelling production would be a new golden set (§10.7) and spend.
- **An RB-5 drill copy**: the operator's alternative at dispatch, unanswered, so es-vm (the contract's default).

## Revisit trigger

S1's days leave production's window (2027-02-08); a change to `scan_sql`, C or the space; a coverage below the bar;
or a new golden set graded on production.
