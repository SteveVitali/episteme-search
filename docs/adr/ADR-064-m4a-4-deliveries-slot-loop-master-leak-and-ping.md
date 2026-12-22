# ADR-064: M4a.4: the delivery slots and their cadence, the master-leak entry point, the ping and the receiver fake

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4a.4
- **Requirement ids:** REQ-C5-09, REQ-C5-10, REQ-C5-11, REQ-C5-12, REQ-B1-32, REQ-A3-19 (and the late REQ-B1-19,
  REQ-B2-02, REQ-B2-19)
- **Spec:** Part 07 §7.4 (event rows, the ping bullet), §7.5, §7.6 "At send", §7.8; Part 01 §1.12.5; Part 03 §3.8,
  §3.8.1; Part 09 §9.8, §9.13 (RB-6); Part 11 §11.3, §11.5.2

## Context

§7.5 gives the outbox statement, the claim statement, the 60 s lease, the states, the ladder and the suspension rule.
It leaves three things to this ticket, which its contract names: how the four `deliveries` places look for work and
how often the reaper runs (O1), the operator's entry point for a leaked webhook master (RB-6 in M4c.6 cites it), and
what the receiver fake gains. Building the slots also raised points the spec does not settle: where the payload's
`resume_after` is sealed, the lock order of the outcome transaction, where the ping's `delivery_id` comes from, and
how the outcomes are named in the metrics.

## Decision

1. **Modules.** `es/monitors/webhook.py` holds the wire format: the two bodies (`MatchesBody`, `PingBody`), the
   encoder, `signature_header` and the exact header set with the `User-Agent`, derived from the brand
   (`BrandConfig.webhook_user_agent`). `MonitorMatch` moved there from the EP-13 route so the worker can build it
   without importing the API registry; the OpenAPI document is unchanged. `es/monitors/deliveries.py` holds the
   outbox step, the ladder and the slots. `es/monitors/ping.py` holds `SignedPing`, which replaces M4a.1's `NoPing` in
   `production_app`.
2. **The slots are a resident loop, not a job** (§3.8). `Worker(deliveries=…)` builds a `DeliveryRunner` over its own
   pool once the pool is open and runs it beside the claim loop. The pool grows by the four places plus one for the
   reaper. Each place claims with §7.5's statement, makes one attempt, and frees. The cadence (O1):
   - an idle place looks for work every **2 s**, and at once when a place frees;
   - the deliveries reaper runs every **15 s**, the job reaper's cadence.

   So a due row waits at most about 2 s, and a lapsed lease at most 75 s (60 s lease, then up to 15 s). An attempt
   that raises unexpectedly is logged by code and its lease lapses to the reaper. A claim error, or any error in a
   reaper pass, is logged by code and the loop goes on: a dead reaper would leave lapsed leases blocking their
   monitors' later rows.
3. **One attempt.** The payload is built in one read-only snapshot (`es.search.pipeline.snapshot`) from
   `monitor_matches` joined to `listable_documents`, then through the one projection (`load_cards`) with the cached
   summaries in force, so a removal between attempts drops the match and an empty payload cancels the row with
   nothing sent. The signature's `t` and the ladder's arithmetic use `es.clock`; every database predicate uses the
   transaction clock (§11.3). The outcome transaction locks the monitor row first (`FOR NO KEY UPDATE`, the order EP-11
   takes), then updates the delivery guarded by `state = 'delivering' AND attempts = <claimed>`, so a late outcome
   after a reap, a re-claim, a cancel or a deletion is discarded and touches no failure state.
4. **Lock order.** The outbox's `ready` set and the master-leak command both lock monitors in `monitor_id` order, so
   those two cannot deadlock. M4a.1's account suspension (`_HOLD`) locks an account's monitors in plan order; if it
   meets the outbox, PostgreSQL aborts one side. An aborted outbox step fails its job, and the retry or the next
   minute's sweep catches up. That case is accepted, not prevented.
5. **Failure state and suspension.** A failure sets `failing_since` (when null), adds to `consecutive_failures` and
   sets `last_failure_reason`. A success clears all three and sets `last_success_at`. Both apply only when the
   monitor's `webhook_url`, read under the outcome's lock, is still the URL the attempt was sent to: §7.4 clears the
   failure state when the URL changes, so a late answer from the old receiver (a 410 included) is recorded on its
   delivery row and neither fails, clears nor suspends the monitor. The threshold (72 h with at
   least 6 failures) is read back from the same `UPDATE`, so it uses the transaction clock. On the threshold or a 410
   the slots call M4a.1's `suspend_for_failure`, which cancels the monitor's `pending` rows. A reaped attempt counts in
   `attempts` and never in the failure state. When attempt 6's lease lapses, the reaper drops the row.
6. **Outcome metrics.** `monitor_deliveries_<outcome>_total` with M4a.2's names. The slots count an attempt's outcome
   once its transaction commits. `cancelled` counts an emptied payload, and every row that M4a.1's `cancel_open`
   cancels (a suspension, a channel change, the master-leak transition), when its statement runs, in the process that
   runs it. So a transaction that then rolls back over-counts by its rows, and the master-leak command's count stays
   in the es-admin process; its audit row holds the number. An `http_<status>` other than 410 is counted by its class
   (`http_4xx`, `http_5xx`), so a series name never carries a value the receiver chose.
7. **`cursor_key` is mounted in the worker.** §9.8 lists `cursor_key` for the api only, but a delivery's
   `resume_after` is EP-13's sealed cursor, and the worker builds the delivery. ADR-062 said this would follow, and it
   does here: `SECRET_FILES["es-app-keys.cursor_key"].consumers` is `("api", "worker")`, `compose.yaml` mounts it and
   the webhook master in the worker, and the worker refuses to start without either outside test mode (exit 2).
   `compose.prod.yaml` and the host-side files are M4c.3a's. **This is a deviation from §9.8's table**, for
   reconciliation (REC.2).
8. **The ping.** EP-11 reads `uuidv7()` and the newest `succeeded` `last_match_seq` in one statement and passes both
   in `PingRequest` (which gains `delivery_id`), so the id is the database's like every delivery id. `SignedPing` signs
   with the current secret alone, even inside an overlap, since a re-activated receiver has to hold the current secret
   anyway. It sends through the api's one `GuardedClient`, the same instance as the URL guard. `resume_after` is null
   when nothing succeeded yet. A non-2xx is 400 on `webhook_url` with §7.5's code as the reason.
9. **The master-leak entry point: `es-admin webhook master-replaced --reason <text>`.** Run it after the new master
   is installed (the command checks the file is readable and never uses its value). In one transaction it locks the
   webhook monitors in `monitor_id` order, then calls M4a.1's `master_replaced`: every webhook monitor becomes `suspended`, `secret_reset_required`, with
   `prev_secret_valid_until` null and its open deliveries `cancelled`. It also writes one `audit_log` row
   (`webhook_master_replaced`, the count and the reason). An attempt in flight then finishes and its outcome is
   discarded. Running it again changes nothing but the monitors' frozen time. RB-6 (M4c.6) cites this command.
10. **The receiver fake (`tests/fakes/receiver.py`).** It gains:
    - `received()`, every request as `Received(path, headers by lower-case name, body)` with `.header()` and `.json`;
    - `in_flight` and `most_in_flight`, so a test can see attempts run in parallel and catch one mid-flight;
    - `verify(signature, body, secrets, now=…)`, §1.12.5's receiver duties: a 300 s tolerance on `t` and a
      constant-time comparison.
11. **Size.** The budget is 1,500 changed lines, not counting fixtures. The diff changes about 810 product lines (the
    three new modules about 615, the wiring, route, admin, lifecycle and config about 195) and about 1,130 test lines,
    not counting the receiver fake and the delivery fixtures (about 190). The excess is tests: the payload, the leases, the
    ladder in the database, the suspension table, the guard table at send, the leak drill, the ping through EP-11,
    the canary case and the suppression property's webhook path. No scope was added.

## Consequences

- Deliveries need no job row and no scheduler entry. A stuck receiver holds a place for at most the client's 10 s.
- A row due while all four places are busy waits for a place, so receivers that hang slow everyone down. That is
  §3.8.1's four places, and the 10 s limit bounds it.
- The worker now holds `cursor_key`. A leak of the worker's secrets exposes the cursor key as well as the master.
- RB-6 has one command to run. EP-14 is each owner's step after it.
- The outcome names in the metrics are fixed, so an alert can name them.

## Alternatives considered

- **Deliveries as queue jobs**: §3.8 counts the `deliveries` places as a resident slot; a job per attempt would add a
  row, a fence and the scheduler's latency to every attempt.
- **`LISTEN` for new outbox rows**: the outbox runs at most once a minute and the ladder's delays are minutes to
  hours, so a 2 s poll costs one cheap statement per idle place and needs no channel.
- **The ping's `delivery_id` minted in Python**: it would be the only delivery id not from the database's `uuidv7()`.
- **The ping signed by both secrets in an overlap**: it adds nothing for the check it makes, and it would let a
  receiver that never took the new secret look healthy.
- **A delivery cursor sealed by a key of its own**: EP-13 must accept `resume_after` as its `after`, so it has to be
  EP-13's key.
- **The master-leak procedure as a migration or SQL in the runbook**: it would skip the audit row and M4a.1's
  transition, which also freezes the fields of monitors that were being evaluated.

## Revisit trigger

- Delivery latency or slot saturation shows in the metrics (rows due for longer than a few seconds at a quiet hour),
  or receivers that hang push due rows past the next ladder step.
- REC.2 reconciles §9.8 differently (the worker without `cursor_key`), which would move `resume_after` out of the
  worker.
- A second outbound event type is added to WH-1.
- RB-6 is rewritten so the new master is installed by a different path.
