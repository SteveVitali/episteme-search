# ADR-044: M3.1: daily quotas, settlement and the usage ledger: the decisions the ticket owns

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.1
- **Requirement ids:** REQ-A3-15, REQ-B1-34, REQ-B1-37, REQ-C1-16, REQ-C6-19, REQ-C6-20, REQ-C6-21, REQ-C6-22 (its
  ledger clause), REQ-D2-04, REQ-D2-05, REQ-F3-02
- **Spec:** Part 08 §8.6 (steps 11 and 13, the case table, drift); Part 03 §3.6.1, §3.8.1, §3.9.1, §3.11; Part 01
  §1.2.3, §1.7, §1.13.1, §1.13.4; Part 05 §5.11.1; Part 10 §10.5

## Context

M3.1 installs admission step 11 (the daily quota) and step 13 (settlement) on the chain M1.7 built, writes the usage
ledger, and adds the nightly drift check and the ledger's retention. The spec gives the statements (§3.9.1's upsert,
refund and rebuild; §8.6's settlement statement) and the case table. It leaves the points below to the implementer.
M3.2 (replay, the usage endpoint), M3.5 (Ask), M3.6 (SSE) and M3.7 (summaries) build on these seams, so each point is
decided once here.

## Decision

1. **One outcome vocabulary at the seam.** `es.shell.metering.Outcome` has five members: `keep`, `refund`,
   `paid_conflict`, `unmetered` and `replay`. Settlement derives the outcome from the final status. Any non-2xx is
   `refund`; the only exception is `paid_conflict` with status 409. A 2xx is `keep`, unless the handler selected
   `unmetered` or `replay` on the request's `MeterState`. `paid_conflict` keeps only the `summary_daily` unit and
   writes a row with status 409 and that quota; every other unit taken is refunded. `unmetered` and `replay` write
   §8.6's `unmetered` row (0 units, quota NULL) under the endpoint's own id. Later tickets select an outcome. They
   never write the ledger themselves. On a 2xx, a selected `refund` is kept and logs a warning: a refusal must
   answer non-2xx. The event's `quota` is the served variant's quota, when the request kept that charge.
2. **The clock and the first charge share one statement.** The request's first charge runs §3.9.1's guarded upsert
   inside a CTE that reads `now()` and `date_trunc('day', now(), 'UTC')`. That one reading sets the request's
   `called_at` and its `window_start` (O1). Later charges in the same request (Ask's `search_daily` then `ask_daily`,
   the rerank unit) use that `window_start`. Settlement writes that `called_at`, so the rebuild counts the event on
   the day it was charged. A refund names the charged `window_start`. A limit of 0 reads the clock only to compute
   `quota_reset` and never inserts. Settlement is §8.6's one statement: the `usage_events` insert and the 60-second
   throttled `api_keys.last_used_at` update, in autocommit, in one round trip.
3. **`EndpointEntry.variant_of` chooses the quota for an entry with more than one variant.** It is a function of the
   parsed request. EP-01 and EP-04 share `page_variant`: a first page has no `after`, so it charges `search_daily`;
   any other page charges `read_daily`. An entry whose quota depends on work its handler does (EP-05, EP-06) declares
   no `variant_of`. Its handler calls `QuotaMeter.charge` in Part 06's order and sets `METERING_VARIANT`. The registry
   lint refuses a `variant_of` on an entry with one variant, and refuses a variant name that appears twice.
4. **The rerank unit is charged on the request's day, and the rebuild counts `spend_calls` by its own day.**
   `RerankAllowance.take` charges `rerank_daily` on the request's `window_start` just before the call. `give_back`
   refunds the unit only when the call left no settled `spend_calls` row (§5.11.1); the non-2xx refund never touches
   the unit. The rebuild counts settled rerank rows by `spend_calls.created_at`, which the application clock stamps.
   A request that crosses midnight, or a clock skew at midnight, can therefore drift a counter by ±1 for that
   account. The drift check's positive bound absorbs this (decision 5), and negative drift of this kind alerts as the
   spec requires.
5. **The positive-drift bound is configuration.** `config/metering.toml` `[quota_check] positive_drift_alert = 20`
   sets §8.6's bound ("total positive drift above 20, assumed, in configuration"). The file is read through
   `es/config/metering.py` (the config-readers lint names it), and the reader refuses unknown keys. `quota_check`
   runs daily at 03:30 UTC in the `maintenance` slot. It compares the closed day's counters with `rebuild()` (a
   full outer join on account and quota) and logs `ALERT quota_drift` for any negative row or for a total positive
   drift above the bound. It rewrites nothing, and the job succeeds either way. `rebuild_today` (the restore gate's
   step, §3.11) replaces only today's counters. It calls the same `rebuild()`, then deletes today's rows and inserts
   the rebuilt ones in the caller's transaction. `rebuild()` is the only function that runs §3.9.1's query.
6. **Settlement runs once, and its failure is an alert, not an error.** `AdmissionChain.settle` is idempotent (the
   `settled` flag is set first). A JSON response settles before its body is sent. An SSE handler calls
   `defer_to_stream_close`, and the stream awaits `ctx.extras["settle_at_close"](status)` at close: a disconnect
   settles as served, and an `error` event settles as that problem's status. Any failure is logged as
   `ALERT usage-write-failed` with the error class only (never its text) and does not change the response.
7. **Plan selection reads `accounts.plan`.** `ApiRate` and the key-mint charge take their limits from the account's
   plan through the one quotas loader (`limit_for`). An unknown plan is a `QuotasError`, never a silent fallback to
   `free`.
8. **Retention: fold, then cut.** The retention job, after its existing steps, folds every closed day still in
   `usage_events` into `usage_daily`. The fold replaces calls and units per (day, account, key, class), so a re-run
   writes the same totals. The job then deletes `usage_events` and `quota_counters` older than 35 days and
   `usage_daily` older than 13 months. The fold replaces a per-call `usage_daily` upsert, which settlement therefore
   does not perform.

## Consequences

- One statement per charge and one per settlement keeps admission at the round trips §8.6 budgets.
- M3.2, M3.5, M3.6 and M3.7 select an outcome, call `charge` or defer. Fixture-only entries in
  `tests/db/test_metering.py` prove each of their §8.6 rows at the seam today (AC10).
- A rerank around midnight can drift by one (decision 4). The alert bound tolerates it, and the check never
  rewrites a counter.
- The fold rewrites up to 34 closed days each night. At this scale that is cheap, and it makes the fold idempotent.
- Size: product and configuration code is about 755 changed lines, inside the contract's 1,000. With tests it is about
  1,840 lines, mostly `tests/db/test_metering.py`, which proves every AC on Postgres. The ticket was not split, because
  a test cannot be separated from the seam it proves.

## Alternatives considered

- **A separate clock read before each charge.** Rejected: it costs an extra round trip, and a request could charge
  one day and settle on another.
- **Settling inside the handler.** Rejected: a refusal or an exception would skip it. The chain's step 13 is the one
  place settlement happens.
- **Stamping `spend_calls.created_at` from the request's `called_at`.** Rejected for now: `spend_calls` belongs to
  the spend ledger (M1.6b, M3.3), and its timestamp records when the vendor call happened. The ±1 drift is bounded.
- **A hard-coded drift bound.** Rejected: §8.6 calls the bound an assumption to be kept in configuration.

## Revisit trigger

- The nightly check alerts on rerank drift more than once a month, or the operator lowers the bound below the
  observed midnight drift. Then stamp the rerank's `spend_calls` row with the request's `called_at` (decision 4).
- `usage_daily`'s fold takes more than a minute of the retention job. Then fold only the closed days not yet folded.
- A later ticket needs an outcome that is not in decision 1. Add it in a new ADR; do not overload `keep` or `refund`.
