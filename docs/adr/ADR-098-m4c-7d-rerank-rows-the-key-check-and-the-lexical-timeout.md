# ADR-098: M4c.7d: the `rerank-rows` benchmark, the Anthropic key check and the lexical leg's timeout

- **Status:** Accepted
- **Date:** 2027-01-02
- **Ticket:** M4c.7d
- **Requirement ids:** none owned. Cited: REQ-C2-26, REQ-C2-23, REQ-D3-25 (the bench job and its report), REQ-C2-28,
  REQ-D2-04, REQ-D1-27, REQ-C4-01, REQ-C4-22, REQ-D1-15 (unchanged), REQ-C1-06 and REQ-C2-16 (the degradation order)
- **Spec:** Part 10 §10.5, §10.13; Part 05 §5.6.3, §5.11.3 (amended, Q-119), §5.12.1; Part 01 §1.6.3 (amended,
  Q-119); Part 09 §9.8, §9.11 (amended, Q-120); Part 06 §6.2 step 4, §6.10, §6.11; Part 11 §11.9 (GATE-G3 rows 2, 3)

## Context

Since ADR-097 the deployment reranks, and `es-eval bench run` refuses it (ADR-081 item 4), so GATE-G3 row 2's "with
rerank ≤ 1.2 s" had one in-process reading at one user and none at four (D-M4c.7c-1). The production Claude key was
refused (401) for up to two days and nothing said so. One paragraph-style GS-T query hit the 5 s statement timeout on
a cold read of the lexical leg, which a visitor reads as 503 (OPEN FINDINGS 2027-01-02T03:24:41Z). The operator
answered Q-119 (a) and Q-120 (a) (GATE DECISIONS 2027-01-02T06:25:19Z).

## Decision

1. **`rerank-rows`** (`es_eval.vmbench`, `--plan rerank-rows`, `--rerank on` only). EP-01 has no per-request rerank
   switch, so a reranking deployment reranks every `hybrid` and `semantic` first page. No GATE-G3 row names
   `semantic`, so the plan measures only the `hybrid` first pages of GS-T (120) and GS-K (400) and GS-T's page 2, in
   one warm pass at concurrency 1 or 4 (`--passes c1|c4`). The c4 reranked pass goes beyond §10.13's O1 "one warm pass
   at concurrency 1", because GATE-G3 row 2 reads four users.
   - **Warm-ups.** Four unmeasured passes (concurrency 1, 4, 1, 4, `Connection: close`, so both uvicorn processes see
     the queries) ask each `q` in `semantic` with `published_before=1970-01-01`: EP-01 clamps it, the window is empty,
     and `Reranker.check` returns `NOT_RUN` before the `rerank_daily` unit, while step 3 still embeds the query into
     the serving process's cache (the key ignores filters). The control is the ledger's `embed_query` count in the
     measured pass, not the warm-up count.
   - **Rows.** Each row carries `rerank` and `reranked`; a `rerank-skipped` page is `not-reranked` with its reason and
     left out of the percentiles; a reranked `hybrid` row is held to 1,200 ms. What the plan does not measure stands
     from the baseline report (`bench-2027-01-01.json`).
   - **The rerank leg** is counted per pass (reranked; skipped by reason, `unavailable` holding the 1.0 s deadline and
     Voyage's errors) and estimated, labelled derived, as the reranked row's p95 minus the baseline's warm-2 `hybrid`
     p95 of the same set **at the same concurrency** (`--baseline` is required under the plan): a difference of
     p95s across runs, not a per-call time. The in-process per-call p95 of 2027-01-02 (156.1 ms) is cited beside it.
   - **The cap.** `--voyage-cap-usd` is required, per invocation. Before each pass the job adds an upper bound of its
     cost at `config/prices.toml`'s prices: per reranked page W × (384 + the UTF-8 bytes of `q`) rerank tokens, the
     384 being 1.5 × the 256-token cut, an allowance because the ingest tokenizer counts that cut and Voyage bills with
     its own; per query that may embed (every warm-up query, and every measured query, in case its process missed),
     its bytes plus 16 tokens. A byte is at least one token of either tokenizer. A pass whose bound would take the sum
     past the cap is refused, with every later one (`refused_by_cap`); the report is still written and the job exits
     non-zero. The bound from the query file of 2027-01-01 is $0.233436 an invocation (c1 or c4), under the $0.30
     proposed; 100 × GS-T's mean per-call bound is at or above the 1,072,209 tokens measured for 100 calls.
   - **The daily allowance.** A run whose reranked pages pass `[plan.bench] rerank_daily` (1,000) is refused before it
     starts; c1 and c4 (520 each) run as two invocations on consecutive UTC dates.
2. **The mismatch check.** `command` reads the deployed `rerank_enabled` through an injectable reader (default: the
   `config/search.toml` of the image it runs in, the applied release's); `run_plan` takes the value as a parameter. A
   `--rerank` that differs, either way, is refused before any request (`RERANK_MISMATCH`, exit 2). The report records
   the value and `/healthz`'s `release`.
3. **The key check** (Q-120 (a); `es.llm.key_check`, `Claude.check_key`). The call is the builder's smallest fixed
   `count_tokens` request (the Ask route and model, the system prompt, one word, no document), which the vendor
   documents as free, with its own rate limit apart from Messages. It goes through the one `count_tokens` call site,
   refactored to return the status (`_count` still returns None on any failure), with a 10 s deadline and the SDK's
   retries off, after `refuse_if_suspended` (no call while Ask is suspended or the vendor block holds). 401 and 403 are
   `refused`; every other outcome is `unknown` and quiet; a spend refusal keeps §6.10's path. Only status codes are
   read. **One owner:** every 5 minutes each api process tries an upsert of `instance_state`'s `anthropic_key_check`
   with its own random owner id, winning when the row is absent, when it owns it and it is 55 minutes old, or when it
   is 70 minutes old. One process checks about hourly; after a restart another takes over within about 70 minutes. A
   refusal logs `ALERT anthropic-key-refused: status <code>`; the api's bridge writes the `ops.alert` line, throttled
   in memory by ADR-096's doubling (ADR-075's known limit: an owner change can add one line). The id is in no `ROUTES`
   group, so A2 alone matches it, with no change under `ops/infra/`. It runs in the api's lifespan only where the
   real-client rule allows the Claude client.
4. **The lexical leg's timeout** (Q-119 (a); `es.search.pipeline._lexical_leg`). In `hybrid`, parallel and serial
   alike, the lexical leg runs inside `SAVEPOINT lexical_leg` on the first connection. On `QueryCanceled` alone
   (SQLSTATE 57014) the worker rolls back to the savepoint and serves `semantic` from the dense leg of the same
   snapshot, with `retrieval-degraded` (`served: "semantic"`, the amended §1.6.3 message) and
   `search_lexical_timeout`; steps 6 and 7 run as a `semantic` search's do. A `lexical` request, the dense leg's
   timeout and any other error are still 503. SQLSTATE 57014 also covers a cancel by hand (`pg_cancel_backend`); such a
   cancel of the lexical leg is served the same way, which is accepted.

## Consequences

- GATE-G3 row 2 can get its "with rerank" values at one user and at four from es-vm (D-M4c.7d-1, the orchestrator's,
  on the operator's yes), at about $0.22 of Voyage each, within a stated cap.
- A refused Claude key is seen within about an hour and reaches the operator by A2. A2 is shared with `jobs-failed`
  and `worker-heartbeat`, so a noisy day there can spend A2's 20 a day first (ADR-096's "What stays capped").
- A `hybrid` search whose lexical leg times out is answered from meaning instead of 503. A search that finishes today is
  untouched: the savepoint changes no statement's result, and costs two short statements a `hybrid` search.
- **Two existing tests changed (a deviation from "every existing pipeline test passes unchanged").** Both asserted the
  rule Q-119 replaced: `test_a_database_error_in_a_leg_is_503_and_leaves_no_transaction_open` raised `QueryCanceled`
  in a `hybrid` lexical leg and expected 503 (it now raises another database error there, and keeps `QueryCanceled`
  for `lexical`); the synthetic-load bench's `hybrid` rows counted that query a `timeout` (it is now `refused`,
  `NotServed`, because the pipeline serves it `semantic`). No test of a search that completes changed.
- **Size (a deviation).** The change is 1,442 changed lines of code and tests against the contract's 1,300: 704 for
  the bench, 549 for the key check, 189 for the savepoint. No cut rule fires (deliverable 3 is under 300, and 1 and 2
  together are 1,253), so all three land; the key check's tests (the sentinel, ten statuses, two owners) are most of
  the excess over its 250 estimate.

## Alternatives

- The full §10.13 plan with rerank on: about 2 × 1,257 reranked pages for the warm passes alone, and `semantic` and
  broad rows no gate reads. Rejected as beyond what GATE-G3 names.
- The key check in the worker (Q-120 (w)): it reverses REQ-D1-15 and needs two deploys. A passive check on product
  calls only (Q-120 (c)): silent while nobody calls, as on 2027-01-01. `GET /v1/models`: its cost is not documented.
- Raising `es_api`'s `statement_timeout`: a migration and a deploy, and every failing request waits longer.

## Revisit trigger

- EP-01 gains a per-request rerank switch, or rerank's window or tokenizer cut changes (the bound's 384).
- Voyage documents a free key check, or the key check wants a policy of its own (an `ops/infra` change).
- `search_lexical_timeout` moves often (a lexical-leg speed ticket), or the dense leg's own timeout is seen.
