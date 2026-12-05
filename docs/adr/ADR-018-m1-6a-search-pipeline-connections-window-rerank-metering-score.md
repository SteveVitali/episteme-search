# ADR-018: M1.6a: the search pipeline module and its result type, the connection rule, the window's reading, step 7's re-check, rerank metering and the score

- **Status:** Accepted
- **Date:** 2026-12-04
- **Ticket:** M1.6a
- **Requirement ids:** REQ-A3-03, REQ-A3-05, REQ-C1-06, REQ-C1-07, REQ-C2-12, REQ-C2-13, REQ-C2-14, REQ-C2-15, REQ-C2-25 (and, discharged for M1.5: REQ-C2-16's rerank stage, REQ-D2-03's "rerank stops first")
- **Spec:** Part 03 §3.4, §3.10; Part 05 §5.1.3, §5.1.4, §5.4, §5.5, §5.6, §5.7.2, §5.7.3, §5.11; governing note 07_C2 D6, D7, D9

## Context
M1.6a composes M1.4's lexical leg and M1.5's dense leg into the in-process pipeline of §5.1.3, steps 2 to 9. The
contract makes it the owner of one shared decision: the pipeline module and its in-memory result type, which M1.6b
(frozen sets, EP-01, EP-07), M2.1 (similar documents), M3.5 (Ask's retrieval and re-run) and M4a.2 reuse.

The spec leaves some points to the implementation, or does not say how they are reached:
- how a request knows that a second connection is "free at once", and how the snapshot transaction is opened on a
  pooled connection;
- what else step 4's one reading carries;
- the reading of §5.6.2's "then the first 10 of V not already in";
- what "a document missing here leaves the window" does to the set's members, and whether step 7 runs when rerank will
  not;
- where `copy_count` is computed (§5.1.3 puts it in step 10, M1.6b's; the contract puts it in this ticket's result);
- which rerank failures write a spend row, and at what tokens;
- the score's `s_min`, and how `relevance_score` is kept;
- the names and ranges of the fusion, rerank and recency settings;
- the stored shape of `instance_state.ingested_through`, which M1.6b writes (REQ-C3-20).

## Decision
1. **The module and its result type (`es/search/pipeline.py`).** `SearchPipeline(connections, embedder, reranker)`
   runs steps 2 to 9 for a `SearchRequest` (q, mode, date bounds, sources, exclusions, `collapse`, `sort`, Ask's
   `ai_eligible`, the caller) and returns a `SearchResult`: the mode served, at most 100 `RankedItem`s in relevance
   order (id, `score`, `published_at`, group, `copy_count`, f, and rerank's clamped `relevance_score`, kept in memory
   for Part 06 §6.3 and never stored or sent), the watermark, the window start and `ingested_through` of the snapshot,
   the notices (`retrieval-degraded`, `rerank-skipped`), the Voyage calls for step 11 to meter, the rerank window, and
   both legs' results (Ask's hand-over reads them, §5.9). No projection, no paging, no metering, no freezing.
   `sort=newest` only switches recency off here; M1.6b stores the newest order. The `window-clamped` and
   `unknown-source` notices belong to the request's parameters and stay with M1.6b, which has the window start.
2. **Connections.** `Connections` gives `connection()` (waits as the pool does) and `spare()` (a second connection, or
   None). `PoolConnections` takes the spare only when an idle connection is in the pool now (`pool_available > 0`,
   then `getconn` bounded at 1 ms, so a connection still to be opened is never waited for). Step 2 uses its own pooled
   connection, given back before step 3, so no connection is held through the embedding call. The snapshot is opened
   with explicit `BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY` and `COMMIT` on the pool's autocommit connections
   (§3.4's statements), so no isolation setting leaks into the pool; a connection that is not autocommit is refused
   (psycopg would open its own transaction first and the isolation level would be lost); any error rolls back before
   the connection goes back. The second connection imports with `SET TRANSACTION SNAPSHOT`; when no spare is free, or
   the import fails, the dense leg runs on the first connection after the lexical one, and `search_dense_serial`
   counts both causes (O2). The API pool keeps two connections open while idle (`API_POOL_MIN`, within §3.1's 8), so
   a hybrid search on a quiet worker finds its spare. A database error in steps 2 and 4 to 7 is
   `RetrievalUnavailableError`, the 503 of "no mode possible".
3. **Step 4's reading** is one statement: `ingest_clock.seq`, `now() - (SELECT search_window())`,
   `instance_state.ingested_through` and the active space, plus `pg_export_snapshot()` for a request served `hybrid`.
   The active space read there is the one §5.1.3 compares with the space embedded in step 3 (O1). With `window_days`
   unset the window start is NULL and nothing is read: an empty result at the watermark.
4. **The window** is read with its governing note, 07_C2 D7 ("first the top 10 of L and the top 10 of V
   (deduplicated), then fused order"): the union of L's and V's first 10 keys, then fused order until W. The window
   keeps fused order, which is the order rerank receives.
5. **Step 7.** The rerank checks that need no text (`rerank_enabled`, the mode served, a non-empty window, the opt-out,
   the budget) run first, so a rerank that will not be called reads no text. A window document that
   `listable_documents` does not return leaves the window and the set's members; the window is not refilled (it would
   fail hydration anyway, and a refill would rerank a document fusion did not choose).
6. **`copy_count`.** §5.1.3's table computes it in step 10, M1.6b's freeze-and-hydrate transaction; the contract's
   deliverable 6 puts it in this ticket's result, which consumers that never reach step 10 read (Ask's walk, similar
   documents). Both hold: the pipeline runs §3.10's statement in the snapshot (step 6) for the members' groups, where
   `now()` is the snapshot's and so the window is the one read in step 4, and M1.6b runs the same statement
   (`es.search.collapse.COPY_COUNT_SQL`) in step 10 for every page it hydrates, page 1 included. The value EP-01
   shows is step 10's.
7. **Rerank metering.** A 2xx answer was billed, so it is settled (§5.6.3: "an incomplete response was billed, so it
   is settled and keeps its `rerank_daily` unit"): at its `usage.total_tokens`, including a response that does not
   score every document or holds a non-finite score (both leave the fused order, `rerank-skipped`); a malformed 2xx
   without readable usage is settled at the estimate. Only a timeout after sending is `orphaned` (§5.11.2), at the
   estimate Voyage would bill: the query's tokens once per document plus the documents' (07_C2 D9's "50 × (15 +
   253)"), or the character counts if the tokenizer fails there. A 429, a 5xx, a refused gate, a client that cannot
   be built and a timeout before sending write nothing. A tokenizer that cannot load skips the call (`unavailable`);
   the texts are tokenized off the event loop.
8. **The score.** `s_min` is the lowest reranked score before rounding; rounding is to 4 places, then the floor of
   0.0001. Rounding is monotone, so the score never increases with rank in relevance order and lies in (0, 1].
9. **Settings** (`config/search.toml`, §5.1.4's setting rows): `fusion.rrf_weights` two integers from 1 to 100 (the
   integer RRF of §5.6.1 needs integer w); `rerank.rerank_enabled`; `rerank.rerank_window` from 20 to 100;
   `recency.recency_floor` in (0, 1]; `recency.recency_half_life_h` in (0, 8,760]. RRF k = 60, the 10 reserved per
   list, the 100 members, the 256-token cut and the 1.0 s deadline are code constants. The rerank settings have one
   owner, the `Reranker`: the pipeline reads W from it, so `rerank_enabled` and W never come from two sources.
10. **`ingested_through`** is read as an ISO-8601 JSON string (an instant without an offset is UTC); anything else, or
    a missing key, reads as absent, and recency's m is then 1 (§5.6.4, O1). M1.6b's writer (REQ-C3-20) stores that
    shape.
11. **The `rerank_daily` unit** (from M3) joins `Reranker.check` after the budget, with the reason `quota`.

## Consequences
- M1.6b builds EP-01 on `SearchPipeline.search` and a `SearchResult`: it freezes `items`, `watermark`, the served mode
  and the notices, hydrates, adds its parameter notices and meters `calls` through `SpendLedger`.
- A spare connection is taken only from idle pool members, so when every pooled connection is busy a hybrid search
  runs its legs one after the other rather than wait; `search_dense_serial` shows how often (§5.12's latency budget
  assumes the parallel case). The API pool's two kept connections cover the quiet case.
- `copy_count` can differ between the snapshot and step 10 when a copy is published or removed in between; EP-01
  shows step 10's, and the frozen set stores ids and scores only (§5.7.1), so nothing persisted depends on either.

## Alternatives considered
- *`pool.getconn(timeout=0)`*: psycopg_pool refuses a zero timeout before looking for an idle connection, so it would
  never give a spare.
- *Setting the connection's isolation level and read-only flag through psycopg*: they persist on a pooled connection
  and leak into the next borrower.
- *Reading "the first 10 of V not already in" as the first 10 new keys of V*: deeper V ranks would take reserved slots
  when the lists overlap; the governing note reserves the top 10 of each list.
- *Refilling the window after step 7*: it reranks a document fusion did not choose and changes the set's size rule.
- *Computing `copy_count` only at step 10*: the in-memory result Ask and similar documents use would lack it.

## Revisit trigger
- M1.9's evaluation tunes fusion, rerank or recency values, or measures `search_dense_serial` above a few percent of
  hybrid searches at the latency check (§5.12);
- REQ-C2-28 turns rerank off, or M3 adds `rerank_daily`;
- M1.6b needs `copy_count` from step 10 only, or a spec amendment moves `window-clamped` into the pipeline.
