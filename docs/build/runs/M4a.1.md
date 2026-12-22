# Run ledger — M4a.1 (Monitors API, lifecycle, dry run, limits)

- **Spec:** `docs/tickets/45_M4a.1__monitors-api-lifecycle.md` (+ Part 07 §7.1 to §7.5, §7.14, §7.15; Part 01 §1.2.1,
  §1.6.3, §1.7, §1.8, §1.9.1, §1.12; Part 03 §3.8.1, §3.9.4, §3.9.5; Part 05 §5.3.4, §5.3.6, §5.11; Part 09 §9.8;
  Part 10 §10.5; Part 11 §11.1, §11.3, §11.5)
- **Base:** `build/m3.4d-embed-age-from-first-job` @ ee16cef (the chain tip; PR #50 was merged to `main` as 867383a at
  2026-12-22T05:51:40Z, so this PR's base is `main`)
- **Branch:** `build/m4a.1-monitors-api-lifecycle`, created 2026-12-22T05:54:19Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T05:54:19Z
- **Closed:** 2026-12-22T07:05:59Z
- **ci:** pass #51@961c6c5 (test 50994521770; images 50994521654)

## Boundary read before the start

- `ci: pass #50@ee16cef (test 50983019476; eval-replay 50983018769)` (`ci-boundary.sh --ticket M3.4d --stack`).
- External state: expected. `chain-merged(M3.2 … M3.9, M3.4d)`, pre-authorized (`ext:merge-in-order`, GATE DECISIONS
  2026-12-14T21:38:06Z, confirmed 2026-12-22T05:39:38Z); `origin/main` @ 867383a.
- `check-build-memory.sh .`: exit 0 (warnings only: reqindex notes of earlier tickets).
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

The contract's one item, the landing barrier (§11.1 "Landing on `main`"): the chain through M3.9 is on `main` before
this ticket starts. Read live at 2026-12-22T05:52Z: PR #49 (M3.9) merged 2026-12-22T02:29:45Z as a8f3f1e and PR #50
(M3.4d, the insert after GATE-G2) merged 2026-12-22T05:51:40Z as 867383a; `git merge-base --is-ancestor ee16cef
origin/main` is true. **Met.** GATE-G2, the stage entry, is SKIPPED-BY-OPERATOR (GATE DECISIONS 2026-12-22T04:15:13Z,
"Skip G2 for now, start M4a (Recommended)").

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. This ticket closes D-M1.7a-2 (REQ-B2-31's monitor TTL,
kind H, "M4a.1 (monitors)"). The M3.2 legs this contract names (REQ-B1-33's `monitors_active` leg; REQ-B1-36 and
REQ-A3-16's EP-08 and EP-14 legs) have no D-row: M3.2 recorded them as §11.1 "Clauses that close later" rows
(`docs/build/runs/M3.2.md`, AC7: "no D-row is opened"), so they are discharged here and named in the PR. No other
`OPEN` row is unblocked by this ticket.

## Requirements

(The contract's deliverables 1 to 9, kept as the working checklist.)

1. EP-08, EP-09, EP-10, EP-11, EP-12, EP-14 registered and routed (§1.2.1, §1.12): scope, quota, ledger class;
   `Idempotency-Key` on EP-08 and EP-14 with §3.9.5's completion as the last statement of the creating/rotating
   transaction; strict input, no `sections`; another account's monitor 404; `webhook_secret` only on EP-08, EP-14 and
   an EP-11 that changes `channel` to `webhook`; `evaluated_through`, `last_evaluated_at` derived per §7.2.
2. §7.4's lifecycle in one module: every status row and event row; guards in order; client-settable rules and their
   400s; frozen fields; one EP-11 per transaction with the network work before it and the status re-check. Transition
   functions for M4a.4 (failure threshold or 410; webhook master replaced) and M4b.4 (account suspended and
   unsuspended). Re-activation through an injected ping port.
3. The dry run (§7.3) on EP-08 and EP-11 with a new `query`: §7.1's per-mode predicate without `watch_from`, collapse
   included; predicate expressions and the collapse key written once, in the form M4a.2's sweep reuses.
4. The limits of §7.3: the four `config/quotas.toml` keys through M0.2's loader; per-account limits exact under the
   account-row lock; `monitors_global` a plain count; refusals per §1.12.1.
5. The daily-cap rule: counter reset and drop accounting; `monitor-match-cap-reached` details and when it is carried,
   as functions M4a.2 and M4a.4 call.
6. The query embedding (§7.1): `query_tsq`, empty `query_tsq`, `query_embedding`, leg state, "While θ is unset";
   stored with its space at create and query change; `semantic` refused while the leg is off; `retrieval-degraded`
   while off or pending; `monitor_embed` hourly in the embed slot fills a pending leg without touching `watch_from` or
   the cursor; the monitor steps of a space switch (§7.1 "Space migration", §5.3.6 step 5).
7. Webhook-secret primitives: derivation and `secret_prefix`; `secret_version` and `prev_secret_valid_until` on create,
   on a `channel` change and on EP-14 (a second rotation inside the overlap included); the signing set at a time (at
   most two, new first); the `v1` value; re-derivation on an idempotent replay. The master read as its own member file
   through M1.2a's secret-file reader.
8. The URL-guard call point at create, a new `webhook_url`, `channel` poll → webhook, re-activation: one call M4a.3
   implements; strict input only until then. No code path sends to a stored URL.
9. Contract tests, canary cases for every new registry entry, the later-closing clauses of AC 7.

## Acceptance criteria

(The contract's ACs, by number.)

- AC1 REQ-B1-30 (fixture-verified): contract tests for the six endpoints and an additive OpenAPI change; a
  cross-account 404; a cap test per cap; a too-broad dry run (400 on `query.q`, nothing stored); a failed ping (400 on
  `webhook_url` with the port's code); a signature test in the overlap (both `v1` values verify for 24 h, the new one
  first; after a second rotation only the last two); idempotent replays of EP-08 and EP-14 that re-derive the secret,
  no secret in the stored response.
- AC2 REQ-C5-05 (fixture-verified): fixture tests for both dry-run results; on the 12,000-document CI fixture from the
  committed synthetic generator, the dry run's plan node types match a committed baseline and its shared-buffer count
  is within 25% of it.
- AC3 REQ-C5-07 (fixture-verified, FakeVoyage): one call per create or query change, stored with its space; a fault or
  closed budget at create leaves the leg pending with `retrieval-degraded`; `monitor_embed` fills a pending leg and
  changes neither `watch_from` nor the cursor; the space-switch step writes both columns or nulls both; the dry run
  makes no Voyage call.
- AC4 REQ-C5-08 (fixture-verified): a state-machine test over every row of §7.4's status and event tables, with the
  client-settable rules, the 400s and the frozen fields; 3 `active` + 3 `webhook_failing` stay 3 and 3 after
  suspension and unsuspension, `watch_from` = the clock at unsuspension.
- AC5 REQ-C5-16 (fixture-verified): a configuration snapshot; one refusal test per limit; the 21st monitor refused
  with `monitors_per_account` whatever the states of the other 20; two concurrent creations cannot both pass a
  per-account limit.
- AC6 REQ-C5-04, the part owned here (fixture-verified): counters reset on a new UTC day; a drop is counted, not
  stored; the notice's `details` come from the counters.
- AC7 late clauses (fixture-verified): REQ-B1-03 scope matrix gains EP-08 to EP-12 and EP-14; REQ-B1-44 a suspended
  account gets 403 on them and its `active` monitors become `suspended`/`account_suspended`, outside the evaluated and
  deliverable states; REQ-C1-27 after a monitor workload a canary query appears only in `monitors.q` and, ≤ 24 h, in
  `idempotency_records.response`; no stored response holds a webhook secret.
- AC8 canary and registry (fixture-verified): a canary case per new registry entry; the `QUERY` canary in `query.q`
  reaches only its allowed stores; the webhook secret appears only in the one response that reveals it; registry check
  1 passes.
- AC9 (agentic, engineered): each Notes "Handoffs" clause a kind-H `DEFERRALS.md` row unblocked by M4a.2 (or the
  manifest line cited).
- AC10 REQ-B2-31 monitor TTL (engineered): `q` exists only while the monitor exists; deleting it removes it.
- AC11 REQ-B1-33 `monitors_active` leg (engineered): EP-15's `monitors_active` equals the count create enforces,
  compared with the refusal threshold and the headers.
- AC12 REQ-B1-36, REQ-A3-16 EP-08 and EP-14 legs (engineered): creates and rotations retried through injected timeouts
  and through a kill between the resource's commit and its record's completion yield one monitor and one rotation; a
  webhook-secret canary never appears in `idempotency_records`.
- AC13 (agentic): the universal phase-gate AC.

## Plan

(Phase 1, recorded 2026-12-22T06:00:17Z.)

- `es/monitors/` (new package body): `secrets.py` (derivation, prefix, `v1`, signing set, replay re-derivation, the
  master through `SecretFiles`); `rules.py` (the per-mode predicate SQL, the collapse key, the leg state, the dry-run
  statement); `caps.py` (day counters, drop accounting, the cap notice); `limits.py` (the three monitor limits under
  the account lock); `lifecycle.py` (states, guards, the transitions, frozen fields, the EP-11 plan/apply split with
  the status re-check, the transition functions for M4a.4 and M4b.4); `ports.py` (the URL-guard call and the ping
  port, with their until-M4a.3/M4a.4 defaults); `embedding.py` (the query embedding at create and query change through
  the search pipeline's encoder; the `monitor_embed` handler; the space-switch steps).
- `es/api/routes/monitors.py`: the six entries, request and response models, handlers; `es/api/registry.py` gains them.
- `es/api/services.py`: `ApiServices.monitors` (master, URL guard, ping port); `es/api/app.py`: production wires the
  master and the idempotency store's re-derive hook. `es/worker/kinds.py`: `monitor_embed` hourly in the embed slot.
- Template code: EP-07 (keyset list), EP-05 and `tests/support/idempotency.py` (step 10), `es/shell/keys.py`
  (`keys_active` under the account lock), `tests/db/test_lexical_plan.py` (plan-shape test on the synthetic corpus).
- No migration (0001's columns).

## Test matrix

| AC | Test (planned) | Kind |
|---|---|---|
| AC1 | contract tests per endpoint (registry-driven ones inherit EP-08..14; a fixture monitor seeded by `db_app`); OpenAPI snapshot rewritten additively (`make openapi`, `shapes check`) | contract |
| AC1 | cross-account 404 on EP-10/11/12/14; cap tests (active, global, per-account); too-broad dry run stores nothing; failed ping through a scripted port → 400 `webhook_url` with its code | db |
| AC1, AC12 | EP-08 and EP-14 through a held first request (409), a kill between commit and completion, a replay that re-derives the secret; one monitor, one rotation; no secret in `idempotency_records` | db |
| AC1 | §7.5 test vector byte for byte; overlap: both `v1` verify for 24 h new first, then one; second rotation inside the overlap signs with the last two only | unit |
| AC2 | dry run: ≤ 200 → `monitor-preview` with the count; > 200 → 400; collapse counts a group once; plan baseline on 12,000 synthetic documents (node types equal, shared buffers within 25%) | db |
| AC3 | FakeVoyage: one call per create / query change, stored with space 1; fault and closed budget → pending + notice; `monitor_embed` fills, `watch_from` and the cursor unchanged; switch writes both or nulls both; dry run no call | db |
| AC4 | state machine table: each status row (evaluated/delivered flags as the sweep's predicate reads them) and each event row incl. guards, 400s, frozen fields; the 3 + 3 account scenario | db |
| AC5 | quotas snapshot of the four keys; refusal per limit; 21st refused `monitors_per_account` with 20 in mixed states; two concurrent creates at the cap, one passes | db |
| AC6 | counters reset on a new UTC day; drop counted not stored; notice details from the counters | db |
| AC7 | scope matrix (inherited), suspension matrix (inherited); suspended account's monitors; REQ-C1-27 workload scan | contract, db |
| AC8 | canary matrix covers EP-08..12, EP-14 (a monitor `QUERY` canary only in `monitors` and the store; master canary nowhere; derived secret only in the revealing responses) | canary |
| AC10 | delete a monitor (and an account): its `q`, `query_tsq`, `query_embedding` gone; canary scan | db |
| AC11 | EP-15 `monitors_active` equals the count; at the cap the next create is 403 with `max` = EP-15's limit | db |

## Progress

- 2026-12-22T06:00:17Z — Phase 0 and 1 done: orient, boundary read, gate read, deferrals read, spec and anchors read,
  plan and matrix recorded. Baseline: `make contract` 350 passed on the base (testdb on port 55441).
- 2026-12-22T06:47:57Z — Phase 2 done (the modules, the six entries, the tests); Phase 4's ADR-061 and the
  DEFERRALS rows written; the first full local run green. Phase 3: the independent review (a fresh-context subagent,
  read-only, given the contract, the spec and the diff) returned four bugs, three spec deviations, two hazards and
  three nits; triaged below (Gap analysis), nine fixed with a test each, one hardened, two not changed.

## Gap table

| item (contract) | required layer | achieved layer | status | evidence |
|---|---|---|---|---|
| D1 six entries registered, scope, quota, ledger class; `Idempotency-Key` on EP-08, EP-14 with completion last; strict input; cross-account 404; `webhook_secret` only where §1.12 reveals it; derived fields | fixture-verified | fixture-verified | met | `es/api/routes/monitors.py`, `es/api/registry.py`; `tests/contract/` (inherits EP-08..14), `tests/db/test_monitors_api.py` |
| D2 §7.4 lifecycle: status and event rows, guards in order, client-settable rules, 400s, frozen fields, one EP-11 per transaction with the re-check; transition functions for M4a.4 and M4b.4; the ping port | fixture-verified | fixture-verified | met | `es/monitors/lifecycle.py`; `tests/unit/test_monitor_rules.py` (STATES, plan rows, refusals), `tests/db/test_monitor_lifecycle.py` |
| D3 dry run on EP-08 and EP-11 with a new `query`; predicate and collapse key written once | fixture-verified | fixture-verified | met | `es/monitors/rules.py` (`DRY_RUN_SQL` from the expressions); the dry-run tests and the plan baseline |
| D4 the limits: four keys through M0.2's loader; per-account exact under the account lock; global a plain count; §1.12.1 refusals | fixture-verified | fixture-verified | met | `es/monitors/limits.py`; `test_the_three_limits_and_ep15`, `test_the_configuration_snapshot`, the concurrent-create test |
| D5 daily-cap rule: counters, drops, the notice | fixture-verified | fixture-verified | met | `es/monitors/caps.py`; `test_the_day_counters`, the unit counter tests |
| D6 query embedding: `query_tsq`, empty rules, leg state, θ unset; stored with its space; `semantic` refused while off; `retrieval-degraded`; `monitor_embed` hourly; the space-switch steps | fixture-verified | fixture-verified (switching transaction: engineered seam) | met; the switching transaction D-M4a.1-4 | `es/monitors/embedding.py`, `es/worker/kinds.py`; `test_the_query_embedding_at_create_change_fault_and_monitor_embed`, `test_the_space_switch_writes_both_columns_or_nulls_both`, `test_a_vector_of_a_space_no_longer_active_is_not_stored`, `test_ep11_without_a_query_carries_retrieval_degraded_while_the_leg_is_not_on` |
| D7 secret primitives: derivation, prefix, versions and overlap on create, channel change, EP-14 (twice in the overlap); signing set; `v1`; replay re-derivation; the master as its own member file | fixture-verified | fixture-verified | met | `es/monitors/secrets.py`, `es/api/app.py`; §7.5's test vector byte for byte (unit), `test_rotation_overlap_and_a_second_rotation`, the idempotent replay test, `tests/unit/test_secrets.py` |
| D8 URL-guard call point at the four events; strict input only; no send to a stored URL | fixture-verified | fixture-verified | met | `es/monitors/ports.py` (`StrictInputOnly`, `NoPing`); `test_the_url_guard_and_a_failed_ping`, `test_a_reactivation_over_the_active_cap_sends_no_ping` |
| D9 contract tests, canary cases per new entry, the later-closing clauses | fixture-verified | fixture-verified | met | `tests/contract/`, `tests/canary/` (`test_monitor_canaries_reach_only_their_allowed_stores`), AC7, AC10 to AC12 below |
| AC1 REQ-B1-30 | fixture-verified | fixture-verified | met | contract tests (385) and the additive OpenAPI change (`shapes check`); `test_another_accounts_monitor_is_not_found`; the cap tests; the too-broad dry run; the failed ping; the overlap signature test; the EP-08 and EP-14 replays |
| AC2 REQ-C5-05 | fixture-verified | fixture-verified | met | both dry-run results; `tests/db/test_monitor_dry_run_plan.py` against `tests/db/baselines/monitor_dry_run_plan.json` (12,000 documents, generator seed 3) |
| AC3 REQ-C5-07 (FakeVoyage) | fixture-verified | fixture-verified | met | the embedding tests above; `test_the_dry_run_makes_no_voyage_call` |
| AC4 REQ-C5-08 | fixture-verified | fixture-verified | met | the state-machine tests (unit STATES and plan rows; db pause/resume, failure, master, delete, re-check race); `test_account_suspension_and_unsuspension_keep_three_and_three` |
| AC5 REQ-C5-16 | fixture-verified | fixture-verified | met | the configuration snapshot; one refusal per limit; the 21st refused `monitors_per_account` with 20 in mixed states; two concurrent creates → `["blocked","monitors_active"]` |
| AC6 REQ-C5-04, the part owned here | fixture-verified | fixture-verified | met | `test_the_day_counters` (new-day reset, drops counted not stored); the notice's details from the counters (unit) |
| AC7 REQ-B1-03, REQ-B1-44, REQ-C1-27 | fixture-verified | fixture-verified | met | the scope and suspension matrices (contract, registry-driven, now with EP-08..12, EP-14); `test_account_suspension_…`; `test_an_activation_after_the_account_is_suspended_is_refused_under_the_lock`; the canary workload scan |
| AC8 canary and registry | fixture-verified | fixture-verified | met | `tests/canary/coverage.py` `_MONITORS`; the monitor canary test (QUERY only in `monitors` and `idempotency_records` ≤ 24 h; secrets only in the revealing responses; the master nowhere); registry check 1 |
| AC9 handoffs as kind-H rows | engineered | engineered | met | D-M4a.1-1, D-M4a.1-2, D-M4a.1-3 (unblocked by M4a.2) |
| AC10 REQ-B2-31 monitor TTL | engineered | fixture-verified | met | `test_a_monitors_query_lives_only_as_long_as_the_monitor` (a table scan); D-M1.7a-2 DONE |
| AC11 REQ-B1-33 `monitors_active` leg | engineered | fixture-verified | met | `test_the_three_limits_and_ep15` (EP-15's used, limit, remaining against the refusal's `max`) |
| AC12 REQ-B1-36, REQ-A3-16 EP-08 and EP-14 legs | engineered | fixture-verified | met | `test_idempotent_create_and_rotation_through_a_held_request_and_a_kill` (held 409, a kill between commit and completion, a replay re-deriving the secret, one monitor and one rotation, no secret in `idempotency_records`) |
| AC13 universal phase-gate AC | agentic | agentic | met | this closeout |
| Out of scope: the sweep, match insert, seen-set, cursor, EP-13, metrics, θ's procedure (M4a.2); §7.6 (M4a.3); outbox, delivery, header, the real ping, master-leak procedure (M4a.4); MCP (M4a.5); console, `es-admin`, receiver docs (M4b) | — | — | met | none built; the seams and transition functions are for those tickets |
| I-4, I-13 the query embedding through the Voyage client's check-then-commit | engineered | fixture-verified | met | `QueryEmbedder` (budget, opt-out gate) in `embed_monitor_query` and `monitor_embed`; metered calls (`spend_calls` asserted) |
| I-5 no network in tests | engineered | fixture-verified | met | FakeVoyage, `ScriptedGuard`, `ScriptedPing` |
| I-8 the master never in env, logs or the repository | engineered | fixture-verified | met | `SecretFiles` member file; `repr=False`; the canary (master nowhere, nothing in the logs) |
| I-9 `q` only in `monitors.q` and the idempotency store | fixture-verified | fixture-verified | met | the canary workload scan |
| I-10, I-11 one registry, strict input, problem documents, additive wire shapes | fixture-verified | fixture-verified | met | the registry entries; `make contract`'s shape check |
| I-12 `es.clock` only; UTC days from the database clock | engineered | engineered | met | `record_day` on `(now() AT TIME ZONE 'UTC')::date`; no wall clock read in the new code but `es.clock` |
| I-16 no outbound send | engineered | fixture-verified | met | `NoPing` (503), `StrictInputOnly`; no code path sends to a stored URL |
| BM-CLOCK-01, BM-STATUS-01, BM-GATE-05…09, BM-PROD-01, BM-TEST-01, BM-HARNESS-01, BM-HIST-01, project rules | — | — | met | dates from `date -u`; layers above; the landing barrier read, not widened; no production mutation, merge, vendor or paid call, no `deploy.yml`; the edited living tests are additions or registry-driven exclusions, not weakened pins; the harness unchanged; protected records only gain lines (D-M1.7a-2's status flipped in place, as earlier rows) |
| BM-CI-01, BM-DIGEST-01 | — | — | see the closeout | the `ci:` line; the digest at the stop |

## Gap analysis (Phase 3, the independent review)

A fresh-context subagent, read-only, given the contract, the spec parts and the diff, returned twelve findings. Each
was checked against the spec and the code before it was acted on:

| # | finding | kind | disposition | test |
|---|---|---|---|---|
| 1 | `stage_space_vectors` prepared in the old (still active) space, so the new space's encoder refused every call | bug | fixed: the preparation carries the encoder's space | `test_the_space_switch_writes_both_columns_or_nulls_both` (staging with a fault) |
| 2 | an activation (EP-11 resume or re-activation, EP-14 on reset) after a suspension that committed post-admission left an `active` monitor on a suspended account | bug | fixed: `limits.check` reads `accounts.status` under the account lock, 403 `account-suspended` | `test_an_activation_after_the_account_is_suspended_is_refused_under_the_lock` |
| 3 | `retrieval-degraded` missing on an EP-11 without `query` (§7.1) | deviation | fixed: read in the transaction | `test_ep11_without_a_query_carries_retrieval_degraded_while_the_leg_is_not_on` |
| 4 | the ping sent before the caps (§7.4: URL guard, caps, ping) | deviation | fixed: a short caps transaction before the ping, the locked check kept | `test_a_reactivation_over_the_active_cap_sends_no_ping` |
| 5 | `account_suspended` allowed monitor-then-account lock order (deadlock against EP-14) | hazard (M4b.4) | fixed: both account transitions lock the account row first | the 3 + 3 test runs through it |
| 6 | a vector of a superseded space could be stored across a switch | bug (low probability) | hardened: written only while its space is active at the statement (`IN_ACTIVE_SPACE`); the commit-overlap window is D-M4a.1-4's obligation | `test_a_vector_of_a_space_no_longer_active_is_not_stored` |
| 7 | the wire's `last_failure_reason` codes were not §7.5's | deviation | fixed before the first release of the shape: `timeout`, `connect`, `tls`, `redirect`, `ssrf_refused`, `http_410`, an open set | the regenerated snapshot; `shapes check --base origin/main` |
| 8 | `suspend_for_failure` cancelled the `delivering` row (§7.4's row says pending) | hazard (M4a.4) | fixed: pending only; the call order for M4a.4 documented | `test_failure_threshold_master_replacement_and_delete` (a `delivering` row survives) |
| 9 | EP-11 spent a Voyage call before its 404 or plan 400 | nit | fixed: read and plan first | `test_another_accounts_monitor_is_not_found` |
| 10 | the dry run counted future-dated documents | nit | fixed: `published_at <= now()` | `test_the_dry_run_refuses_a_query_too_broad_and_stores_nothing` (4 future documents) |
| 11 | `FOR UPDATE` blocks foreign-key inserts | nit | fixed: `FOR NO KEY UPDATE` on the account and monitor rows | the suites |
| 12 | `master_replaced` keeps the dead secret's `secret_prefix` | nit | not changed: the spec clears only `prev_secret_valid_until`; EP-14, the only way out of the state, writes the new prefix | — |

## Evidence log

- Mutation checks, one mutant per review fix, each run against its test (a throwaway script outside the repository):
  staging in the old space, the suspended-account check, the EP-11 notice, caps before the ping, the early plan, the
  active-space guard, cancelling `delivering` on failure, the dry run's upper bound: 8 of 8 caught. (The early-plan
  mutant first survived: the test's world had no opt-out recorded, so no call could be made either way; the test now
  records it and asserts the owner's PATCH makes the call.)
- Plan baseline (AC2): `tests/db/test_monitor_dry_run_plan.py`, 12,000 documents from the committed generator (seed
  3, word rank 20, anchor 2 days 6 hours ahead so the youngest day lies in the last 24 hours), θ 0.5, a vector from
  `doc_embeddings`: node types `Aggregate, Result, Sort, Nested Loop ×2, Index Scan ×3`, 136 shared buffers; three
  runs stable, and again after the upper bound was added.
- Full local suites after the review fixes, on the `make testdb` server (port 55441), local `.venv` Python 3.14.10,
  finished 2026-12-22T06:51:39Z: `make lint` clean (ruff, format, mypy 550 files, the harness lint); `make pytest`
  4,371 passed, 2 skipped (281 s) + `tests/pipeline/test_poller.py` 22 passed; `make contract` 385 passed (base
  350); `make canary` 9 passed (base 8); `shapes check --base origin/main` ok. locally-green; CI at close.
- Before the review fixes, the same four suites: lint clean, `make pytest` 4,367 passed, 2 skipped, contract 385,
  canary 9.
- Size: 2,641 changed lines of product and test code (`es/`, `tests/`, `Makefile`, `compose.yaml`; the OpenAPI
  snapshot and the plan baseline excluded), against 1,600 (ADR-061 decision 11).

## Evidence report

- **PR:** https://github.com/SteveVitali/episteme-search/pull/51 (body: `docs/build/pr/M4a.1.md`), base `main` @ 867383a.
- **Acceptance criteria:** AC1 to AC13 are met at the layers the contract names or above (the gap table): AC1 to AC8
  fixture-verified; AC9 engineered; AC10 to AC12 fixture-verified where engineered was required; AC13 with this
  closeout.
- **Gap analysis:** the first implementation met every row on its tests; the independent review then found four bugs,
  three spec deviations and two hazards for later tickets that those tests did not cover. Nine were fixed and one was
  hardened, each with a test; two nits were left unchanged, with the reason (the table above).
- **Verification:** locally-green after the fixes (`make pytest` 4,371 + 22, contract 385, canary 9, lint clean,
  `shapes check --base origin/main` ok); 8 of 8 mutants caught; the dry-run plan matches its baseline; CI `test` and
  `images` pass on 961c6c5.
- **Deviations:** size: 2,641 changed lines of product and test code against 1,600 (ADR-061 decision 11), recorded
  rather than cutting a deliverable. Otherwise none from the contract.
- **For the operator:** nothing owed by this ticket. D-M4a.1-1 to D-M4a.1-3 close with M4a.2; D-M4a.1-4 with the
  space-migration ticket (M4c.6). Re-activating a `webhook_failing` monitor answers 503 until M4a.4 fills the ping
  port; no monitor can be `webhook_failing` before then.
- **ci:** pass #51@961c6c5 (test 50994521770; images 50994521654)
- **Records:** `check-build-memory.sh .`: its one violation is `docs/build/LEDGER.md.drive-lock`, the running drive
  loop's untracked lock directory, as in earlier runs; `--staged` clean before the main commits and before this one.
