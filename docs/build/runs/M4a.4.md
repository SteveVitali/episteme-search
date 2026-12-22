# Run ledger — M4a.4 (the outbox, signing, retries and suspension)

- **Spec:** `docs/tickets/48_M4a.4__outbox-signing-retries-suspension.md` (+ Part 07 §7.4's event rows and ping bullet,
  §7.5 whole, §7.6 "At send", §7.8 "deliveries by outcome", §7.15 REQ-C5-09 to -12; Part 01 §1.12.5, §1.16 REQ-B1-32;
  Part 02 §2.1; Part 03 §3.8, §3.8.1 `deliveries`; Part 04 §4.15/§4.16 REQ-A3-19; Part 09 §9.8; Part 11 §11.1,
  §11.4.5, §11.5.2)
- **Base:** `build/m4a.3-ssrf-guarded-client` @ 1a8b2c7 (the chain tip). PR #53 was merged to `main` at
  2026-12-22T10:07:51Z (ac4673c), 13 s after this branch was created, so PR #54 was retargeted to `main` @ ac4673c,
  which contains 1a8b2c7.
- **Branch:** `build/m4a.4-outbox-signing-retries-suspension`, created 2026-12-22T10:07:38Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T10:07:38Z
- **Closed:** 2026-12-22T11:17:01Z
- **ci:** pass #54@7f755c4 (test 51040664175; eval-replay 51040664339; images 51040663990)

## Boundary read before the start

- `ci: pass #53@1a8b2c7 (test 51027030953; extraction-gate 51027031091; images 51027031038)` (`ci-boundary.sh --ticket
  M4a.3 --stack --no-wait`).
- External state: expected (`chain-merged(…, M4a.1, M4a.2)`, pre-authorized; `external-state.sh` exit 0). PR #53 open.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.
- Baseline: the monitor, guarded-client, inventory and egress tests at 1a8b2c7, 122 passed (local test server
  PostgreSQL 18.7).

## Gate status

`Gate status: none`. `Live stage: offline-only`; `Production mutations: none`. Only the loopback fake receiver is ever
called.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. No `OPEN` row is unblocked by this ticket (D-M4a.1-4 is
M4c.6's switching transaction). The late clauses this contract discharges have no D-row: §11.1 names M4a.4 for
REQ-B1-19 (the pending-webhook case), REQ-B2-02 (webhooks) and REQ-B2-19 (the webhook path); they are discharged here
and named in the PR.

## Requirements

Stamped: REQ-A3-19, REQ-B1-32, REQ-C5-09, REQ-C5-10, REQ-C5-11, REQ-C5-12. Discharged here (late clauses of §11.1):
REQ-B1-19, REQ-B2-02, REQ-B2-19.

1. D1 the outbox step of §7.5 at M4a.2's after-sweep call point, its own fenced transaction, ≤ 25 matches a row.
2. D2 four delivery slots: §7.5's claim, the 60 s lease, the reaper, the guarded outcome update; a late outcome after a
   reap discarded; a reaped attempt not a receiver failure.
3. D3 the payload at every attempt from `monitor_matches` ⋈ `listable_documents` through the one projection; empty →
   `cancelled`; `resume_after` = M4a.2's cursor at `last_match_seq`; notices (cap notice, `retrieval-degraded`); never
   `q` or `name`; exactly §1.12.5's headers and `User-Agent`.
4. D4 `Episteme-Signature` from M4a.1's primitives: `t` the send time; two `v1=` entries in the overlap, new first.
5. D5 retries: ladder with ±20% jitter; `Retry-After` on 429/503 (seconds or HTTP date, ≤ 24 h; unreadable ignored);
   success = 2xx within the limits; redirect a failure; fixed failure codes; `failing_since`, `consecutive_failures`;
   `dropped` after attempt 6.
6. D6 suspension at 72 h with ≥ 6 failures, or at once on 410, through M4a.1's transition (pending cancelled).
7. D7 the real ping replacing M4a.1's port: synchronous through the guarded client, current secret, 10 s; fresh
   `delivery_id`, `resume_after`; not an outbox row, never retried, no failure-state change; non-2xx → 400 with the code.
8. D8 the master-leak entry point: every webhook monitor → `secret_reset_required` through M4a.1's transition,
   `prev_secret_valid_until` null, open deliveries cancelled; named in an ADR (RB-6 cites it).
9. D9 the delivery-outcome counters in M4a.2's metrics module.
10. D10 canary cases for WH-1 `monitor.matches` and `monitor.ping`.

## Acceptance criteria

- AC1 REQ-C5-09: ordering under 4 slots; a removal between attempts drops that match, an emptied payload cancels; one
  in flight per monitor, oldest first; a reaped lease → `pending`; a canary `q` never appears. *(fixture-verified)*
- AC2 REQ-C5-10: §7.5's vector byte for byte through the header; overlap both entries, new first; a second rotation in
  the overlap signs with the last two only; a leak drill → `secret_reset_required` for every webhook monitor.
  *(fixture-verified)*
- AC3 REQ-C5-11: fake-clock schedule (ladder, jitter bounds, both `Retry-After` forms, 24 h cap); a 302 to the metadata
  address not followed, records `redirect`. *(fixture-verified)*
- AC4 REQ-C5-12: fake clock + fake receiver: suspension at 72 h with ≥ 6 failures, at once on 410; a failed ping → 400
  with its reason; a 2xx ping re-activates with `outbox_through` = newest `match_seq`. *(fixture-verified)*
- AC5 REQ-B1-32: the signature vector; a guard table at every attempt (loopback, RFC 1918, link-local, metadata,
  IPv4-mapped IPv6, decimal and hex IPv4, trailing dot, rebinding name → `ssrf_refused`, nothing sent); a redirect not
  followed; the ladder on a fake clock; exactly §1.12.5's headers, no body holds `q` or `name`. *(fixture-verified)*
- AC6 REQ-A3-19: private, loopback, link-local, metadata addresses and a DNS name resolving to one refused at creation
  (M4a.3's wiring) and at send. *(fixture-verified)*
- AC7 late clauses: REQ-B1-19 (a removed document absent from a delivery not yet sent), REQ-B2-02 (body canary never in
  a payload or header), REQ-B2-19 (the webhook path in the suppression property test). *(fixture-verified)*
- AC8 I-16: every delivery and ping through M4a.3's client; a test fails if either builds another. *(engineered)*
- AC9 the universal phase-gate AC. *(agentic)*

## Plan

1. Wire format (`es/monitors/webhook.py`): the two bodies, the encoder, `signature_header`, the header set and the
   brand's `User-Agent`; `MonitorMatch` moved here so the worker need not import the API registry (OpenAPI unchanged).
2. The outbox step and the slots (`es/monitors/deliveries.py`): §7.5's statements, the per-attempt payload in one
   snapshot through `load_cards`, the guarded outcome transaction (monitor row first), the ladder, suspension through
   M4a.1's transition, the reaper, the metrics.
3. The ping (`es/monitors/ping.py`) replacing `NoPing` in `production_app`; EP-11 reads `uuidv7()` and the resume
   sequence in one statement (`PingRequest.delivery_id`).
4. Wiring: `monitors_eval` gets the outbox as its after-sweep step; `Worker(deliveries=…)` runs the slots as a resident
   loop; the worker loads the master and `cursor_key` (compose mounts; §9.8 deviation, ADR-064).
5. `es-admin webhook master-replaced --reason` (RB-6's entry point) with an audit row.
6. Tests: pure wire and ladder tests; DB tests over the loopback receiver; ping through EP-11; canary case; the
   suppression property's webhook path; the I-16 construction-site and import tests; compose and secrets tables.
7. ADR-064 for the owned decisions and the deviation.

## Test matrix

| Requirement / AC | Test |
|---|---|
| AC1 REQ-C5-09 outbox ≤ 25, exclusions | `tests/db/test_webhook_deliveries.py::test_the_outbox_cuts_rows_of_at_most_25_consecutive_matches` |
| AC1 payload, headers, no `q`/`name` | `…::test_a_delivery_carries_the_payload_the_header_set_and_the_signature`, `…::test_notices_carry_the_cap_and_a_degraded_leg` |
| AC1/AC7 REQ-B1-19 removal between attempts, emptied payload | `…::test_a_removal_between_attempts_drops_that_match_and_an_emptied_payload_cancels` |
| AC1 one in flight per monitor, oldest first; 4 slots | `…::test_one_delivery_in_flight_per_monitor_and_the_oldest_first`, `…::test_ordering_holds_under_four_slots` |
| AC1 reaped lease, late outcome discarded, re-claim | `…::test_a_reaped_lease_returns_to_pending_and_its_late_outcome_is_discarded`, `…::test_a_reaped_sixth_lease_is_dropped`, `…::test_an_unexpected_failure_in_one_attempt_leaves_the_lease_to_the_reaper` |
| AC2 REQ-C5-10 vector, overlap, second rotation | `tests/unit/test_webhook_wire.py` (vector byte for byte; overlap; last two only; receiver checks), `…deliveries::test_inside_the_overlap_a_delivery_is_signed_by_both_secrets_the_new_one_first` |
| AC2 leak drill | `…::test_a_leak_drill_gives_secret_reset_required_for_every_webhook_monitor` |
| AC3 REQ-C5-11 ladder, jitter, Retry-After, 24 h cap, redirect | `tests/unit/test_webhook_wire.py` (FakeClock ladder, both forms, cap, unreadable, 429/503 only), `…deliveries::test_the_ladder_the_codes_retry_after_a_redirect_and_dropped` |
| AC4 REQ-C5-12 suspension 72 h + 6, 410 | `…::test_suspension_at_72_hours_with_six_failures_and_at_once_on_a_410`, `…::test_a_success_clears_the_failure_state` |
| AC4 ping → 400 / re-activation, `outbox_through` | `tests/db/test_webhook_ping.py` (5 tests) |
| AC5/AC6 REQ-B1-32, REQ-A3-19 guard at every attempt, at creation | `…deliveries::test_the_guard_runs_before_every_attempt_and_a_refusal_sends_nothing`, `…ping::test_the_ping_runs_the_guard_again_at_send`, `…ping::test_creation_refuses_what_the_guard_refuses` |
| AC7 REQ-B2-02 canary | `tests/canary/test_canaries.py::test_webhook_deliveries_and_the_ping_carry_no_canary`, coverage cases `webhook:monitor.matches`, `webhook:monitor.ping` |
| AC7 REQ-B2-19 suppression webhook path | `tests/db/test_monitor_suppression.py::test_no_suppressed_document_is_matched_or_served` |
| AC8 I-16 | `tests/unit/test_guarded_client.py` (construction sites api + worker; no HTTP import in the three modules) |
| D2 worker resident loop | `…deliveries::test_the_worker_runs_the_slots_as_a_resident_loop` |
| D7/§9.8 worker secrets | `tests/unit/test_secrets.py::test_the_worker_refuses_to_start_without_the_master_or_cursor_key_outside_test_mode`, `tests/unit/test_compose.py` |

## Progress

- 2026-12-22T10:07:38Z — orient, boundary read, branch created; baseline green.
- 2026-12-22T10:37:58Z — implementation and tests written; `make lint` clean, `make contract` 391 passed with
  `shapes: ok` against 1a8b2c7, `make canary` 11 passed; ADR-064 written; mutation pass; fresh-context review started.
- 2026-12-22T10:55:11Z — review applied; full verification green again (above).

## Gap table

| Item | Verdict | Evidence |
|---|---|---|
| D1 outbox at the after-sweep point, own fenced transaction, ≤ 25 | MET | `deliveries.outbox` in `job.step()`; `kinds.py` wires `make_monitors_eval(after_sweep=deliveries.outbox)`; `test_the_outbox_cuts_rows_of_at_most_25_consecutive_matches` (25/25/10, paused, failing and poll excluded) |
| D2 four slots, claim, lease, reaper, guarded outcome | MET | `DeliveryRunner`; `Worker(deliveries=…)`; tests on order under 4 slots, one in flight, reap, reap then re-claim, attempt 6's lapsed lease, a crashing attempt, the worker's resident loop |
| D3 payload at every attempt, one projection, empty cancels, `resume_after`, notices, never `q`/`name`, headers | MET | `_build` in one snapshot through `load_cards`; payload, notices, removal and canary tests |
| D4 signature | MET | `webhook.signature_header`; the vector byte for byte; overlap two entries new first; after the overlap one |
| D5 retries and failure codes | MET | `decide`, `retry_delay`, `parse_retry_after`; FakeClock ladder unit tests; ladder, codes, Retry-After, 302 and dropped in the database |
| D6 suspension 72 h + 6 or 410 | MET | `_FAILED` threshold read back, `suspend_for_failure`; table test (72 h + 6, < 72 h, < 6, 410) with counters |
| D7 the ping | MET | `SignedPing` in `production_app`; `tests/db/test_webhook_ping.py` |
| D8 master-leak entry point | MET | `es-admin webhook master-replaced --reason`; ADR-064 decision 9; leak drill through `_run` |
| D9 outcome counters | MET | `metrics.delivery_outcome` after commit; `cancel_open` counts cancellations; counter assertions in the ladder, suspension, cancellation and guard tests |
| D10 canary cases | MET | `webhook:monitor.matches`, `webhook:monitor.ping` → `test_webhook_deliveries_and_the_ping_carry_no_canary` |
| AC1–AC7 | MET | the test matrix above, all fixture-verified |
| AC8 I-16 | MET | construction sites `es/api/app.py`, `es/worker/__main__.py` only; the three modules import no HTTP library (engineered) |
| AC9 universal phase-gate | MET | this ledger, ADR-064, DEFERRALS rows D-M4a.4-1/-2, BUILD_INDEX and LEDGER at close |
| §9.8 `cursor_key` in the worker | MET-DIFFERENTLY | ADR-064 decision 7; D-M4a.4-2 (REC.2); D-M4a.4-1 (M4c.3a mounts in production) |
| Clock (BM-CLOCK-01) | MET | every date from `date -u` |
| CI (BM-CI-01) | MET at close | `ci:` line read by `ci-boundary.sh`, recorded below |
| Status layers (BM-STATUS-01) | MET | AC layers stated: fixture-verified, engineered, agentic; `Live stage: offline-only` |
| Gate records (BM-GATE-05…09) | N/A | no gate in this row |
| Production (BM-PROD-01) | MET | no production mutation; only the loopback receiver was called |
| Tests (BM-TEST-01) | MET | every new behaviour has a test; mutation pass below |
| Harness (BM-HARNESS-01) | MET | header names claude-code/claude-opus-5-5/headless; no switch |
| Records (BM-HIST-01) | MET | protected records only appended (DEFERRALS, BUILD_INDEX, LEDGER) |
| Reporting (BM-DIGEST-01) | N/A | no block, gate or banner end at this row |

## Evidence log

- Local, on the test server (PostgreSQL 18.7, port 55441):
  - `make lint` clean (ruff, format, mypy 576 files, the harness lint with `host-binding` and `public`);
  - `make pytest` 4,686 passed, 2 skipped, then 22 passed;
  - `make contract` 391 passed, `shapes: ok`, and `shapes check --base 1a8b2c7` ok (the `MonitorMatch` move leaves
    the OpenAPI document unchanged);
  - `make canary` 11 passed.
- The contract name test now admits §1.12.5's three webhook headers beside the OpenAPI document's (they are outbound
  delivery headers, never a REST response's; `tests/contract/test_names.py`).
- Mutation pass (each mutant run against `tests/db/test_webhook_deliveries.py`): caught 15 of 16 — one in flight,
  the attempts guard (after the reap-then-re-claim test was added), the 72 h and 6-failure thresholds, the 410, the
  attempt-6 drop, Retry-After, success clearing, the reaper's drop, the 25-match cut, the degraded notice, the URL
  check, the cancellation count. Survivor: `listable_documents` → `documents` in the page query, which the projection
  (`load_cards`) filters again; an equivalent mutant of a redundant layer.
- Fresh-context review (Pass 2): one bug and five further items, all applied — a late answer from a replaced URL set
  the new URL's failure state or suspended the monitor (now checked under the outcome's lock, tested); the "cannot
  deadlock" claim (the master-leak command now locks in `monitor_id` order; the account-suspension case stated as
  accepted in ADR-064); the reaper loop survives any error; counters after commit and `cancel_open` counting every
  cancellation; the suspension test's claim order made deterministic with counter checks; tests for a deleted
  monitor mid-attempt and a paused monitor's held rows. Nits applied: no silent version fallback. Noted, not
  changed: EP-11 holds a pool connection during the ping (M4a.1's structure, no lock held).
- CI, first run at f1ef6ad: `images` failed. `tests/images/test_extract_container.py` runs the `worker` service with
  `docker compose run`, and compose refused the missing bind source `.secrets/local/es-app-keys.webhook_master` (the
  worker now mounts the master and `cursor_key`). Fixed in 7f755c4: the test's compose fixture runs
  `make local-secrets`, as `make up` does. `test` and `eval-replay` passed at f1ef6ad; all three pass at 7f755c4.
- PR #53 was merged to `main` 13 s after this branch was created; PR #54 was retargeted to `main` (ac4673c).

## Evidence report

All nine ACs met at their stated layers; one MET-DIFFERENTLY (§9.8 `cursor_key` in the worker, ADR-064, D-M4a.4-2).
Late clauses discharged: REQ-B1-19 (pending-webhook case), REQ-B2-02 (webhooks), REQ-B2-19 (webhook path). New
deferrals: D-M4a.4-1 (M4c.3a: production mounts), D-M4a.4-2 (REC.2: §9.8 reconciliation).
- **ci:** pass #54@7f755c4 (test 51040664175; eval-replay 51040664339; images 51040663990)
