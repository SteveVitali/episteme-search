# ADR-045: M3.2: the usage endpoint, `Episteme-Quota` and idempotency: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.2
- **Requirement ids:** REQ-A3-16, REQ-B1-33, REQ-B1-35, REQ-B1-36, REQ-C6-23, REQ-F2-09; discharged: REQ-B1-03,
  REQ-B1-44, REQ-C1-27, REQ-B2-20, REQ-B2-31 (its idempotency TTL, D-M1.7a-1), REQ-F3-02 (its example)
- **Spec:** Part 01 §1.8, §1.13.2, §1.13.3, §1.4.3; Part 03 §3.6.1, §3.9.5; Part 08 §8.5, §8.6, §8.7; Part 02 §2.12

## Context

M3.2 adds admission step 10 (idempotency) to the chain that M1.7 and M3.1 built. It also adds the `Episteme-Quota`
header to metered responses and EP-15 `GET /v1/usage`. The spec supplies the claim and completion statements
(§3.9.5), the header grammar and the rate arithmetic (§1.13.3, §8.7), and the usage shape (§1.13.2). It leaves the
points below to the implementer. M3.5 (Ask JSON), M3.6 (SSE), M3.7 (summaries) and M4a.1 (monitors and webhooks) call
these seams, so each point is decided once, here.

## Decision

1. **The GCRA statement also returns `now()`.** §8.5's `api_rate` upsert and its retry read now return
   `tat, now()`. §8.7's `remaining` and `reset` are computed on the database clock that chose `tat`. This
   avoids a skew between the application clock and the database clock in a header that clients read. This is
   the only change to §8.5's verbatim SQL. The arithmetic is §8.7's:
   `remaining = max(0, floor((tau - (tat - now)) / T) + 1)` and `reset = ceil(max(0, tat - now))`.
2. **Which responses carry the header.** A response carries `Episteme-Quota` when its request reached step 9, and that
   includes refusals at steps 9 to 13. An earlier refusal carries no header, because no rate reading exists for it.
   The header lists `rate_minute` first. Each daily quota the request charged follows, with its counter taken from
   step 11's `used` (on a refusal the counter equals the limit, and `remaining` is 0). `rerank_daily` appears only
   when step 11's `RerankAllowance` refused the unit ("when it bites"). A refunded call shows the counter as it stood
   after admission (O1). An SSE response freezes the header at stream open (`snapshot_at_stream_open`), and M3.6
   calls that function.
3. **M3.1's statements are untouched.** `MeterState` gains `used` (quota → counter after the charge) and `rerank_bit`.
   `charge()` and `RerankAllowance.take` fill them from the values their existing statements already return.
4. **A replay settles with the stored status.** A replay selects `Outcome.REPLAY`. A replayed 2xx writes §8.6's
   `unmetered` row. A replayed 4xx writes nothing, because the non-2xx rule refunds and a replay took no daily unit.
   Only `rate_minute` is charged again (§1.8: "a replay counts against the rate limit only").
5. **A replayed problem gets a fresh `request_id`.** The stored body is re-stamped with the new request's id, so the
   body and the `Episteme-Request-Id` header agree (§1.4.3). All other bytes stay as stored.
6. **EP-15 is one statement plus the plan.** One statement reads today's UTC day, today's `quota_counters` rows as a
   `jsonb_object_agg`, the account's active `monitors` count and `ingest_clock.seq`. The limits come from the plan
   (`QuotaMeter.quotas`, or `load_quotas()` when no meter is installed). `llm_features` comes from a provider
   protocol, `es.llm.suspension.LlmSuspension`, carried on `ApiServices.llm_suspension`. Its default,
   `AlwaysAvailable`, reports `available`. M3.4 supplies the real provider.
7. **The webhook secret is never stored.** Before storing a 201 that holds a `webhook_secret` member, the store sets
   the member to `null` and keeps the secret's version. On replay, the secret is re-derived through a
   `SecretRederiver` hook installed on `IdempotencyStore`. Without the hook, the replay fails closed with an error
   (500) rather than serving a `null` secret. M4a.1 installs the hook and adds the canary that §1.8 asks for.
8. **A completion failure never fails the response.** `Claim.finish` completes or releases the claim. On a database
   error it logs `ALERT idempotency-write-failed` with the error class only and returns. A completion that changes
   zero rows (the claim lapsed and was taken over) is logged at info and discarded, because the claimant's record
   stands. Either way the client still gets its response, and a retry after a lapse runs anew. A stream's
   record (`Claim.stream()`) follows the same rule. A creating handler, whose effect shares the completion's
   transaction (`complete_in`, EP-08), is different in two ways:
   - It passes its response model, and the claim renders it through the route's own `_render`, which runs the
     schema, envelope and display checks, inside the transaction. A `contract-violation` therefore rolls the
     resource back, and no withheld body is ever stored. The response sends exactly the bytes stored.
   - It raises a 409 `idempotency-in-flight` when its claim was taken over, so the effect rolls back.

   A response that holds a webhook secret but no secret version is refused before it is stored. In a creating
   handler that refusal rolls the transaction back. Elsewhere the claim is released and
   `ALERT idempotency-secret-unversioned` is logged. Without this refusal, a record could exist that no replay
   could re-derive.
9. **The ids for the removal re-check are collected when the record is stored.** The store collects document ids from
   a stored 2xx body (and events) with the `doc_<uuid>` pattern. A stored problem serves no document, so it is
   never re-checked. Before a replay, one statement counts those ids in
   `listable_documents`. If any id is gone, the store deletes the record and runs the request anew (§1.8, REQ-B2-20).
10. **`expire_short` purges idempotency records on the application clock.** The `expire_short` job also deletes
    `idempotency_records` whose `expires_at <= now`, with `now` taken from `es.clock` (I-12). This covers both
    lapsed claims (2 minutes) and completed records (24 h).
11. **The fixtures stand in for routes that come later.** EP-06 and EP-08 do not exist until M3.5 and M4a.1. Step 10
    is therefore tested through fixture-only entries shaped like them (`tests/support/idempotency.py`) and a
    `chaos_effects` table that exists only in the test database.
12. **What a kill leaves.** When the process dies after step 11 has charged but before step 13 settles, the counter
    is 1 ahead of the ledger. This is §8.6's expected positive drift, and `quota_check`'s bound absorbs it. The kill
    test asserts exactly this drift. So AC5's "one charge" counts the ledger, the record of what was charged, and
    the counter differs by the crash's unit. The two completion styles fail differently:
    - **Creating style.** The completion is the creating transaction's last statement, so there is no point
      "between the effect's commit and the completion". A kill before the commit leaves neither the effect nor the
      record, and the retry creates exactly once.
    - **Vendor-call style.** Ask completes after its call, in its own transaction. A kill between the call and the
      completion leaves an unfinished claim. The retry gets 409 for the claim's 2 minutes and then runs anew,
      which means a second paid call. §1.8 accepts this bound (a lapsed claim is a new request), and a test states
      it. The same holds for a stream lost before `done`.

## Consequences

- Clients read a rate figure computed on the clock that enforces the limit. The cost is a second value from the GCRA
  statement.
- Later tickets add idempotency to a route by declaring `idempotent_post`. A streamed route also calls
  `Claim.stream()`. No later ticket touches the store.
- Until M4a.1 installs the hook, a stored record that held a webhook secret cannot be replayed. No route produces such
  a record before M4a.1.
- A replay of a document that was removed meanwhile costs a fresh run. This is §1.8's rule.
- On replay, the secret is filled into every `webhook_secret` member the stored body holds as `null`. EP-08 and
  EP-14 bodies carry one such member (§1.8). If M4a.1's shape ever nests a second, nullable one, the store records
  the stripped paths instead.
- The SSE replay sends `Cache-Control: no-store, no-transform` (the middleware). `X-Accel-Buffering: no` belongs to
  M3.6's stream response, and that ticket adds it to the replay too.

## Alternatives considered

- **Compute the header on the application clock.** Rejected. Under clock skew, `remaining` could read 1 while step 9
  refuses the call.
- **Re-run M3.1's statements to read the counters.** Rejected: it adds a round trip per request, and §8.6 leaves room
  only for the steps' own statements.
- **Store the webhook secret encrypted.** Rejected: §1.8 says the secret is never stored, and re-deriving it from its
  version needs no key material in the table.
- **Fail the response when completion fails.** Rejected. The effect has already happened, and an error would lead the
  client to retry it.

## Revisit trigger

Reopen this record in any of these cases:

- §8.5's GCRA statement changes;
- a route stores a body larger than the record's practical size;
- M4a.1's secret derivation cannot re-derive from a version;
- `quota_check` reports drift beyond the kill case in decision 12.
