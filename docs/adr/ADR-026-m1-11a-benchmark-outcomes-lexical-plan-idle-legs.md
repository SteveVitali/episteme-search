# ADR-026: M1.11a — benchmark outcomes, no statistics on `search_text.tsv`, legs that never idle, the API role's timeout

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** M1.11a
- **Requirement ids:** REQ-C2-29 (completes M1.11's live stage); re-checked, not owned: REQ-C2-02, REQ-C2-03,
  REQ-C2-05, REQ-C1-07, REQ-F2-02
- **Spec:** Part 05 §5.1.1, §5.1.3 step 5, §5.2.3, §5.12.1, §5.12.2; Part 03 §3.1.1 (the server and role settings
  tables), §3.4 "Retrieval"; 07_C2 F5

## Context

M1.11's first VM run (run ledger `docs/build/runs/M1.11.md`, "Return pass") read a one-keyword lexical p95 of
12,904 ms (max 112,802 ms) at 1,060,000 documents, against the 400 ms leg budget, while the two- and three-keyword
classes read 337.5 and 315.0 ms. In pass 2 the server ended the dense leg's second connection, idle in its imported
snapshot past `idle_in_transaction_session_timeout` (30 s) while a slow one-keyword query ran on the first; the
benchmark did not catch the error and no report was written. This ticket owns four decisions: how the benchmark records
a request that fails, the fix of the one-keyword tail, how `_legs` keeps both connections out of an idle transaction,
and the migration of the API role's `statement_timeout`.

**Evidence for the tail (local, the early measurement's own generator, `ops/postgresql.conf`'s planner settings, run
as `es_api`).** At 200,000 documents (seed 1), `EXPLAIN (ANALYZE, BUFFERS)` of §5.2.3's statement for the 40
one-keyword benchmark queries: 39 ran a GIN bitmap (`Bitmap Index Scan on search_text_tsv`, 10,286 to 32,133 buffers,
11 to 170 ms); one, `mazu` (15,688 matching documents, 7.8%), ran `Index Scan on search_text_pub` newest-first with
`tsv @@ 'mazu'` as a row filter: 350,035 buffers, 1,306 ms warm. `rubo` (14,278, 7.1%) took the bitmap: 32,133
buffers, 57 ms. Both lexemes are in the column's most-common-elements statistics with accurate frequencies (0.0787
and 0.0702 against 0.078 and 0.071 measured), so the estimate is not wrong. The planner simply prefers to walk the
`published_at` index once the frequency is high enough for the 5,001-row limit to stop early, and it does not price
what the walk costs: each tested row's `tsv` is read from TOAST (about 5 buffers a row here; 07_C2 F5 measured about
1 ms a row cold at 1 M). More frequent lexemes take the walk too (`kafu` 9.9%, 278,511 buffers; `zuvu` 71.6%, 56,267).
The switch point falls as the corpus grows, roughly with the square root of its size: about 7.5% at 200,000 documents,
about 3% at 1.06 M. So at the design point every one-keyword word above the statistics' cut-off, about 4.2%, walks.
That is roughly the most frequent 30% of the band, each reading `5,001 / share` rows (62,000 to 114,000) from a cold
TOAST, which fits the first run's p95 and its 112.8 s maximum. The VM re-run captures the plans of the slowest queries
to confirm this at scale (the report's plans table).

**The generator is not the cause.** The one-keyword band (`QUERY_BANDS[1]` = 1% to 8% of documents) gave shares of
1.0% to 7.8% at 200,000 (a share does not depend on corpus size), so every one-keyword query is capped at 1.06 M, as
07_C2 F5's broad queries were (`F5_TARGETS[1]` = 5,001 / 5,001). The bands stay as they are.

**Evidence for the idle connection.** `_legs` imported the snapshot on the second connection, gathered both legs, and
committed the second only after both ended. A slow lexical leg therefore left the second idle in its transaction (the
first run's failure). The reverse also holds: a slow dense leg leaves the first idle. Tests with the server limit
lowered to 1 s for their sessions reproduce both directions on the pre-fix tree, both failing with
`IdleInTransactionSessionTimeout` (run ledger M1.11a, evidence log).

## Decision

1. **Outcomes, not aborts** (`es_eval.bench`). Every timed request ends as one of `ok`, `timeout`, `unavailable` and
   `refused`, and its underlying cause decides which (the `__cause__`/`__context__` chain). `timeout` is a
   `QueryCanceled` anywhere in the chain, tested first because psycopg makes it an `OperationalError`. `unavailable`
   is a connection error: `OperationalError`, or `IdleInTransactionSessionTimeout` and `TransactionTimeout`, which
   psycopg maps to `InternalError` although they end the session; or `RetrievalUnavailableError` from any other cause.
   `refused` is anything else, including `NotServed` (a request served in another mode than its row measures). Each
   row carries `outcomes`, `shares`, `causes` (the innermost database error's class), the `ok` percentiles (`p50_ms`,
   `p95_ms`, `max_ms`) and the all-requests percentiles (`p50_all_ms`, `p95_all_ms`, `max_all_ms`). Budgets and page
   sums are read against `p95_all_ms`, which equals the `ok` p95 when every request ended `ok`. A connection that is
   closed, or that is left in a transaction that will not roll back, is replaced before the next request. Only
   `SetupError` stops the run. `recommendations` lists every row with a request that did not end `ok` (`non_ok`).
   The report adds `findings` (every reading over budget, the parallel legs slower than in series, every non-`ok`
   row, each with the code of the §5.12 fix that answers it, in the order of fixes), `lexical_tail` (codes and this
   ADR's path) and `plans`: `EXPLAIN (ANALYZE, BUFFERS)` of the three slowest and the three fastest one-keyword
   queries of pass 1, with each word's eligible document count. JSON values stay labels and numbers (REQ-D3-02); the
   Markdown words them.
2. **No planner statistics on `search_text.tsv`** (migration 0003): `ALTER TABLE search_text ALTER COLUMN tsv SET
   STATISTICS 0`, then `pg_clear_attribute_stats('public', 'search_text', 'tsv', false)` (PostgreSQL 18; the owner may
   call it). Without the clear, the statistics already gathered would stay: `ANALYZE` skips a column at target 0 and
   leaves its old row, as the local trial showed. With no statistics, `tsmatchsel` gives each lexeme its default
   selectivity (0.005), so the level always runs the GIN bitmap: at 200,000 documents every probed word, up to 98% of
   documents, ran an exact bitmap (no lossy page, so no recheck reads `tsv`), `mazu` in 33,001 buffers and 42 ms,
   against 350,035 buffers before. The statement, its results, the rank cap and the list length are unchanged, and no
   catalog object is added (REQ-F2-02 still counts 98 indexes).
3. **Legs that never idle** (`es.search.pipeline.parallel_legs`, used by `_legs` and by the benchmark's "legs in
   parallel" row). After its import, the second transaction takes `pg_advisory_xact_lock(LEGS_LOCK_CLASS,
   hashtext(<snapshot id>))`. The two-key form never meets the one-key locks of `es.db.rights_lock` and
   `es.db.migrate`, and a snapshot id is unique among open snapshots. It commits the moment the dense leg returns, or
   rolls back on its error. If the lexical leg ends first, the first connection runs
   `pg_advisory_xact_lock_shared` on the same key, a statement that returns when the second transaction ends. The
   connection is then active, not idle, and the role's `statement_timeout` bounds the wait. On any failure the dense
   leg is allowed to finish before the error propagates, so the second connection goes back to the pool outside any
   transaction. The shared snapshot's rules hold: one export, both legs read it, no external call while either
   transaction is open, and the same ids with or without a free second connection (REQ-C1-07's tests pass unchanged).
4. **`es_api`'s `statement_timeout = 5s`** (migration 0003; Part 03 §3.1.1's role table). Migration 0002 set the API
   role's other three settings and left this one out. `es_worker` keeps the server default, 0.

## Consequences

- The benchmark completes a run whatever a request does, and the report states what did not end `ok` and why.
- A one-keyword query costs what its matches' inline heap rows cost, and never what their TOAST costs. At 200,000
  documents the one-keyword maximum fell from 1,320.6 ms to 114.1 ms (pass 1), and the pipeline's maximum from
  1,281.9 to 63.9 ms (run ledger, evidence log). For the most frequent lexemes the bitmap visits almost every heap
  page of the hot tier. At 200,000 documents that took about 100 ms warm for a word in 98% of documents, against 58 ms
  for a walk whose TOAST was already cached. On the VM, where the TOAST is cold by design (07_C2 F5), the bitmap wins.
- Plans of every `tsv @@` query use the default selectivity: two- and three-keyword ANDs, relaxation's OR of ANDs,
  phrases. Their estimates were already small, and they keep the bitmap. Phrases still recheck `tsv`, as before, and
  §5.2.3 accepts that ("read only for phrase re-checks", 07_C2 F5).
- With the default estimate, the planner would prefer the walk for a single lexeme only at a corpus where
  `0.005 × N` matches make the limit look cheap: tens of millions of documents by the local cost ratio, far past
  §5.12.3's graduation at 1.5 M.
- A pass-2 effect seen locally before the fix: the same one-keyword queries read a maximum of 64.8 ms in pass 2,
  against 1,320.6 ms in pass 1. This is consistent with psycopg preparing a statement run five times on one
  connection, and the server then choosing a generic plan, whose selectivity is the default. That was not verified
  separately. With the fix, custom and generic plans agree.
- Every `es_api` statement, `es-admin`'s included (Part 03 §8.12), is cancelled after 5 s, as the spec states. The
  window command's refresh of `outlet_window_stats` took 50 ms at 200,000 documents (about 0.3 s at the design
  point, extrapolated).
- A hybrid request whose dense leg outlives the statement timeout is refused cleanly (`RetrievalUnavailableError`
  from `QueryCanceled`, a 503), never by the server ending an idle session.

## Alternatives considered

- **A higher statistics target on `tsv`.** It would give more lexemes accurate frequencies, so more of them would walk.
  That is worse.
- **A smaller target, not 0.** The most frequent lexemes keep accurate frequencies and still walk.
- **`ALTER FUNCTION ts_match_vq COST n`.** The cost is charged per tested row both by the walk's filter and by the
  bitmap heap scan's recheck, so it barely moves the switch point. It also edits a `pg_catalog` function, which a
  logical dump of the schema does not carry.
- **`SET LOCAL enable_indexscan = off` (or another planner switch or cost) in the leg, a different statement, a new
  index or index option.** Each is on the contract's stop-and-ask list (a §5.1.1 or §3.1.1 value, §5.2.3's statement,
  REQ-F2-02's 98 indexes). None was needed.
- **Narrowing `QUERY_BANDS` to avoid the frequent words.** Forbidden: it tunes away the finding, and the generator is
  on its targets.
- **Ending the second transaction early, and relying on `statement_timeout` × the dense leg's one statement for the
  other direction.** This bounds the real case (5 s against 30 s), but it is not structural: a dense leg of several
  statements would idle the first connection again.
- **Polling with `pg_sleep` on the first connection.** It adds latency, a round trip per poll, and a cancelled sleep
  aborts the transaction.
- **A session-level advisory lock, or a key equal to the second's backend pid.** A session lock missed on a cancelled
  task stays on a pooled connection for good. The first's shared lock on a pid key would last until the first commits,
  and would then block a later request that took the same backend as its second.

## Revisit trigger

A captured plan (the early measurement's, M4c.7's or the benchmark job's) shows a one-keyword level on `search_text_pub`
or a sequential scan with a `tsv` row filter. The corpus passes 5 M documents. A PostgreSQL major release changes
`tsmatchsel`'s default or prices detoasting. Or the lexical graduation of §5.12.3 replaces the launch retriever. For
the legs: a third connection per request, or a leg run outside `parallel_legs`.
