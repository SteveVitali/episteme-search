# ADR-017: M1.5: the vendor-client pattern, the Voyage budget and its yield-order API, the embedding stage's open points, the dense leg's trace and `plan_cache_mode`

- **Status:** Accepted
- **Date:** 2026-12-04
- **Ticket:** M1.5
- **Requirement ids:** REQ-A3-06, REQ-A3-07, REQ-A3-24, REQ-B1-22, REQ-B2-26, REQ-C2-08, REQ-C2-16, REQ-C2-19, REQ-C2-24, REQ-C3-15, REQ-D2-03
- **Spec:** Part 02 §2.10; Part 03 §3.5.1, §3.8.1, §3.9.2; Part 04 §4.12, §4.14; Part 05 §5.1.3, §5.1.4, §5.3, §5.11, open item 8; Part 09 §9.7; Part 10 §10.4; Part 11 §11.4.5

## Context
M1.5 builds the real Voyage client, the embedding stage that calls it, the query embedding, the dense leg and the
Voyage budget. The contract makes it the owner of one shared decision: the vendor-client pattern that M3.3, M4b.1 and
M4c.5a reuse (manifest ruling (a)). It also owns the budget module and its yield-order API, which M1.6a (rerank) and
M3.1 call.

The spec leaves some points open, or does not say how they are reached:
- where the opt-out gate sits, given that FakeVoyage has none (§4.12);
- how a call is keyed so a retried ledger write does not double-count (§5.11.2);
- which failed calls write a spend row;
- what the embedding stage does when the opt-out is unset or the budget refuses;
- which ticket runs §3.5.1's 6-hour sweep (the `embed_stall` schedule of §3.8.1, which no ticket names);
- how the stage knows that a backfill is open (§4.14, §10.4's exemption);
- whether `budget_pacing` covers `llm_day` now;
- what the dense leg's trace holds (REQ-A3-06);
- open item 8, `plan_cache_mode` for the API role.

## Decision
1. **The vendor-client pattern (`es/vendors/client.py`).** A vendor is a `VendorSpec(service, pin, secret)`.
   `build_vendor_http` applies three steps in a fixed order:
   1. M0.8's real-client rule;
   2. M1.2a's secret-file reader (`SecretFiles.require`; `SecretFiles.path` was added so the rule can name the file
      without reading it);
   3. M0.5's `pinned_client` with redirects off.

   `send` maps an answer onto the vendor's error classes (timeout, 429, 5xx, 400, other). No class carries request or
   response text. A timeout records whether the request may have been billed: a connect or pool timeout was not sent,
   any later one may have been. The `host-binding` lint row (`tests/lint/vendors.py`) keeps M0.5's module the only
   place that builds an `httpx` client or transport, or sends past the pin, and it refuses a second HTTP stack.
   `tests/unit/test_egress.py` lists `es/vendors/voyage.py` as a pin site and `es/vendors/client.py` as the pattern,
   which declares no pin.
2. **The opt-out gate.** `OptOutGate` is the process's last reading of `voyage_training_opt_out_at`, and it starts
   closed. Every stage reads the key in its own short read (§5.1.3 step 2; the `embed` job's read) and passes the
   reading to the gate. `HttpVoyageClient` checks the gate before every request, so a client built before the operator
   acts never sends. Because the fake has no gate, the stages also check the reading themselves. A fake-backed test
   therefore sees the same refusals.
3. **Call ids.** `spend_calls.call_id` is minted in Python before the write: a UUIDv7 on the injected clock's
   millisecond with 74 random bits (`es.ids.derived_uuid7`). It is not the database's `uuidv7()`, so a retried write
   keeps its key and `ON CONFLICT (call_id) DO NOTHING` records the call once. The clock lint forbids `uuid.uuid7()`.
4. **Which calls are metered.** A spend row is written for a call that answered (`settled`, at its reported
   `usage.total_tokens`). One is also written for a timeout that may have reached Voyage (`orphaned`, at the
   tokenizer's estimate, §5.11.2). A 2xx whose body does not cover the inputs (`VoyageMalformedAnswerError`, retried
   like a 5xx) was billed, so it is recorded too: at its reported usage when readable, else `orphaned` at the estimate.
   A 429, a 5xx and a connect timeout write no row: Voyage did not do the work.
   A document batch's row lists `voyage_month` and `variable_month`, plus `voyage_day` unless a backfill is open.
5. **The budget.**
   - **Rows on read.** `read_budget` creates a missing period's rows. It applies a changed month cap first, in its own
     short transaction, under §3.9.2's lock order. The day cap is re-paced with the day's committed amount added back
     (§10.4). So a changed `config/quotas.toml` moves `room` without waiting for 00:00 UTC.
   - **`variable_month` is only lowered by configuration.** §10.5's capper (M4c.2) cuts it for the rest of the month,
     and "configuration never raises it again that month" (REQ-D2-12, REQ-F3-06). The reader cannot tell a cut from
     an older configuration, so it applies `least(stored, configured)`. A raise of `variable_month` takes effect the
     next month.
   - **The add-back while a backfill is open.** §10.4 adds back `voyage_day.committed`. A backfill's batches commit to
     the month rows only, so today's backfill spend is not added back, and the re-paced day cap is lower than the
     start-of-day figure (the safe direction). The letter of §10.4 is kept.
   - **`budget_pacing`.** It runs at 00:00 UTC (maintenance slot) and handles the Voyage rows only. `llm_day` is
     M3.4's, and the same job is extended there.
   - **Yield order.** `VoyageBudget.allows(stage, estimated_cost, backfill_open)` is the API M1.6a calls:
     - rerank yields below the configured embedding reserve (80,000 µUSD);
     - query embedding yields below 2,000 µUSD;
     - a document batch yields below its estimated cost after the free tokens, with `voyage_day` left out while a
       backfill is open.
   - **The lost-write rule.** `SpendLedger` closes the line when a spend row cannot be written. While it is closed,
     every stage is refused, a fully free batch included; the embedding stage checks it again before every attempt,
     so no retry or half of a bisection is sent once a write is lost. A retry runs every 10 s with an `ALERT` log,
     and the line opens again once the kept rows are written. One flush runs at a time (a lock), so the request path
     and the retry task never write or drop the same row.
   - **Free tokens.** A stored `voyage_free_tokens_remaining` that is not a whole number reads as 0 (the cost is
     charged in full) and is left as stored, never overwritten.
6. **The embedding stage.**
   - **Opt-out unset or budget refused.** Both raise retryable job errors (`voyage_opt_out_unset`, `voyage_budget`),
     and the refusal logs an `ALERT`. The queue backs off, and at `max_attempts` the job is `dead`. The documents then
     wait for §3.5.1's sweep, which publishes them lexical-only after 6 hours. No retry loop was added beside the
     queue's.
   - **The sweep.** `embed_stall` (embed slot, every 15 min, §3.8.1) is M1.5's because no ticket named it and its
     behaviour is §4.12's "Lexical-only" row. It ages each document by the `created_at` of the `embed` job that holds
     it (§3.5.1, O1) and publishes at most 1,000 a run.
   - **`backfill_open`.** It is derived as "an `ingest_file` job at the seed's priority (100) is queued or running, or
     a document of one lacks a vector". A finished job is purged after 7 days, so a backfill closes at the latest 7
     days after its last file. That is within §4.14's intent.
   - **Finishing the job.** The stage finishes its job in the last request's write. A batch with nothing to embed
     finishes in its own step. Without that, a recapture's next `embed` key would collide with an unfinished job.
7. **The dense leg's trace.** Each hit carries both its Hamming distance and its rescored cosine. `RescoreTrace`
   records:
   - C;
   - the number of candidates rescored (every candidate with a vector, before the cut at 200);
   - the returned ids.

   No hit is ordered by Hamming distance.
8. **`plan_cache_mode` (open item 8).** It was measured on a 50,000-document fixture database as `es_api`, with
   prepared statements and 40 random query vectors over four filter shapes (run ledger, Evidence log).
   - Under the server default (`auto`) the server chose a custom plan for every execution (0 generic of 40).
   - `force_custom_plan` was therefore the same plan, with no first-page gain.
   - `force_generic_plan` was 2 to 4 times slower.

   The server default stays. No migration is written.
9. **Size.** About 1,870 product and config lines and 2,110 test lines, against the 1,900-line budget. It was not
   split: the client, budget, stage and leg share one call path, and the contract lists the tests (fault injection,
   the property test, the clock fixtures, the transaction probe).

## Consequences
- M3.3 (Claude), M4b.1 (GitHub) and M4c.5a build their clients with `VendorSpec` and `build_vendor_http`, and the lint
  row refuses any other route.
- M1.6a calls `prepare`, `QueryEmbedder.for_mode`, `check_space`, `SqlDenseRetriever.retrieve` and
  `VoyageBudget.allows(Stage.RERANK)`. It meters through `SpendLedger.record`, and its probe for open transactions is
  `tests/support/xact.py`.
- A document whose `embed` job died, and which the sweep then published lexical-only, is not embedded again: nothing
  enqueues the backlog that `search_docs_unembedded` finds (Part 03 §3.5.1). This is D-M1.5-1.
- The backfill test is approximate after a 7-day purge, as stated in decision 6.

## Alternatives considered
- **The database's `uuidv7()` for `call_id`.** Lost: a retried write would get a new key and count twice.
- **A spend row for every attempt, 429 and 5xx included.** Lost: §5.11.2 meters work done or possibly billed, and
  those rows would hold zero tokens.
- **An in-process retry loop for the budget refusal.** Lost: the queue's backoff already exists, and the sweep bounds
  the wait at 6 hours.
- **Pacing the day row only at 00:00 UTC.** Lost: §10.4's "on a change during the day" needs the add-back when the cap
  changes, which a read must apply.
- **Adopting `force_custom_plan` now.** Lost: there is no measured gain (decision 8).

## Revisit trigger
- M4c.7's confirmation of open item 8 shows `auto` choosing a generic plan for the dense leg.
- A spec amendment names the job that re-enqueues the unembedded backlog (D-M1.5-1).
- A vendor needs a client the pattern cannot build, for example a non-HTTP transport.
- The queue's purge window changes from 7 days.

Superseded in part by ADR-031 (2026-12-09)

Superseded by ADR-048 (2026-12-15) in part, M3.4a: decision 6, "The sweep" (a document ages by its newest `embed` job, and a document that needs a vector behind a finished job gets a new one), and the Consequence that a document whose `embed` job died is not embedded again.
