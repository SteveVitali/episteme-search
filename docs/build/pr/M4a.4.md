# M4a.4: the outbox, signing, retries and suspension

Implements `docs/tickets/48_M4a.4__outbox-signing-retries-suspension.md`. Spec: Part 07 §7.4 (event rows, the ping
bullet), §7.5, §7.6 "At send", §7.8, §7.15; Part 01 §1.12.5, §1.16; Part 02 §2.1; Part 03 §3.8, §3.8.1; Part 09 §9.8;
Part 11 §11.3, §11.5.2. Decision record: ADR-064. Base: `main` @ ac4673c (PR #53 merged); the branch forks from the chain
tip 1a8b2c7, which is in it.

**Requirement ids:** REQ-C5-09, REQ-C5-10, REQ-C5-11, REQ-C5-12, REQ-B1-32, REQ-A3-19.

**Clauses discharged here (owned earlier, named here; spec §11.1):**
- **REQ-B1-19**, the pending-webhook case: a document removed between attempts is absent from the next attempt, and a
  row left with no listable match is cancelled with nothing sent.
- **REQ-B2-02**, webhooks: the canary case delivers and pings with the canaries planted; no body, description,
  query, name or master reaches a payload, a header, a log line or a metric.
- **REQ-B2-19**, the webhook path: the suppression property test now delivers to a webhook monitor and checks the
  delivered cards under the same rules as EP-13's.

## Summary

Matches now leave the system as signed webhooks:
- After each sweep, the outbox cuts each active webhook monitor's new matches into rows of at most 25.
- Four delivery places in the worker claim the oldest open row of a monitor (one in flight per monitor), build the
  payload at the attempt through the one projection, sign it, and send it through M4a.3's guarded client.
- Failures retry on §7.5's ladder (0, 1 min, 10 min, 1 h, 4 h, 16 h, each ±20%, raised to `Retry-After` on 429 or
  503, at most 24 h), and a row is dropped after attempt 6.
- A monitor failing for 72 h with at least 6 failures, or answered 410, is suspended `webhook_failing`.
- Re-activating it sends a real signed `monitor.ping`; anything but a 2xx is a 400 on `webhook_url`.
- `es-admin webhook master-replaced --reason` is the master-leak procedure RB-6 will cite.

## What changed

- `es/monitors/webhook.py`: the two bodies, the encoder, `Episteme-Signature`, the exact header set and the brand's
  `User-Agent`. `MonitorMatch` moved here from the EP-13 route (OpenAPI unchanged; `shapes check` against 1a8b2c7 ok).
- `es/monitors/deliveries.py`:
  - `outbox`, §7.5's statement in the sweep job's fenced step, with the monitors locked in `monitor_id` order;
  - `decide`, `retry_delay`, `parse_retry_after`: the ladder and `Retry-After` (seconds or an HTTP date);
  - `DeliveryRunner`: the claim (§7.5's statement, 60 s lease), the payload in one snapshot, the signature, one send,
    and the outcome transaction. That transaction locks the monitor first and is guarded by `delivering` and the
    claimed attempt. It changes the failure state only while the monitor still has the URL that was sent to. It
    suspends through M4a.1's transition. The reaper runs every 15 s, and idle places poll every 2 s;
  - outcome counters (`monitor_deliveries_<outcome>_total`) after commit.
- `es/monitors/ping.py`: `SignedPing`, which replaces `NoPing` in `production_app` and shares the api's one
  `GuardedClient`. EP-11 reads the ping's `delivery_id` (`uuidv7()`) and the resume point in one statement.
- `es/monitors/lifecycle.py`: `cancel_open` counts the rows it cancels in §7.8's `cancelled`.
- `es/worker/`: `monitors_eval` gets the outbox as its after-sweep step. `Worker(deliveries=…)` runs the slots as a
  resident loop with a larger pool. The entry point loads the webhook master and `cursor_key`, and exits 2 without
  them outside test mode.
- `es/config/secrets.py`, `compose.yaml`: the worker mounts `webhook_master` and `cursor_key`. **Deviation from §9.8's
  table** (ADR-064 decision 7; D-M4a.4-2 for REC.2). Production mounts are M4c.3a's (D-M4a.4-1).
- `es/ops/admin.py`: `webhook master-replaced`, which locks in `monitor_id` order, then runs M4a.1's `master_replaced`
  and writes an audit row.
- `tests/fakes/receiver.py`: `received()`, in-flight counts, and the receiver's `verify`.

## Design decisions (ADR-064)

- **The slots are a resident loop, not jobs.** The cadence is O1: 2 s when idle, at once when a place frees, and a
  reaper every 15 s.
- **The outcome guard** is `delivering` plus the claimed attempt. A late outcome after a reap, a re-claim, a cancel or
  a delete is discarded.
- **A late answer from a replaced URL** is recorded on its row but neither fails nor suspends the monitor (§7.4 clears
  the failure state when the URL changes).
- **The ping** is signed by the current secret only. Its `delivery_id` comes from the database.
- **The master-leak entry point** is `es-admin webhook master-replaced --reason`.
- **`cursor_key` in the worker**, because `resume_after` is EP-13's sealed cursor (§9.8 deviation, flagged for
  REC.2).
- **Size:** about 810 product lines and 1,130 test lines against a budget of 1,500 (fixtures excluded). The excess is
  tests; no scope was added.

## Verification

- Local runs on the test server (PostgreSQL 18.7):
  - `make lint` clean (with `host-binding` and `public`);
  - `make pytest` 4,686 passed, 2 skipped, then 22 passed;
  - `make contract` 391 passed, `shapes: ok`;
  - `make canary` 11 passed.
- The contract name test now admits §1.12.5's three outbound webhook headers beside the OpenAPI document's.
- 15 of 16 mutants were caught. The survivor is a redundant filter, which the projection repeats
  (`docs/build/runs/M4a.4.md`).
- An independent fresh-context review raised one bug: a late answer from a replaced URL could fail or suspend the
  monitor. It also raised five further items: a false deadlock claim, the reaper's supervision, counters before
  commit, cancellations left uncounted, and a test that depended on tie order. All are applied and tested.
- Only the loopback fake receiver was called. No production mutation.

## Acceptance criteria → evidence

| AC | layer | evidence |
|---|---|---|
| AC1 REQ-C5-09 | fixture-verified | `tests/db/test_webhook_deliveries.py`: outbox 25/25/10; payload and headers; removal between attempts and the emptied row; one in flight, oldest first; order under four slots; reaped lease, reap then re-claim, attempt 6's lapse; the worker's resident loop |
| AC2 REQ-C5-10 | fixture-verified | `tests/unit/test_webhook_wire.py` (vector byte for byte, overlap, second rotation, receiver checks); overlap delivery; leak drill through `es-admin` |
| AC3 REQ-C5-11 | fixture-verified | FakeClock ladder and jitter bounds, both `Retry-After` forms, 24 h cap, unreadable ignored; in the database: codes, 429, 302 to the metadata address not followed, dropped after 6 |
| AC4 REQ-C5-12 | fixture-verified | suspension table (72 h + 6, under 72 h, under 6, 410) with counters; `tests/db/test_webhook_ping.py` (failed ping 400 with no state change; 2xx re-activates, `outbox_through` = newest `match_seq`) |
| AC5 REQ-B1-32 | fixture-verified | the guard table at send (loopback, RFC 1918, link-local, metadata, IPv4-mapped, decimal and hex literals, trailing dot, rebinding): `ssrf_refused`, zero connections; the ping's guard at send |
| AC6 REQ-A3-19 | fixture-verified | creation refusal with production's policy; refusal at every attempt |
| AC7 late clauses | fixture-verified | REQ-B1-19 removal test; REQ-B2-02 canary case; REQ-B2-19 suppression property's webhook path |
| AC8 I-16 | engineered | `tests/unit/test_guarded_client.py`: the only `GuardedClient()` sites are the api and the worker; the three modules import no HTTP library |
| AC9 phase gate | agentic | run ledger, ADR-064, DEFERRALS D-M4a.4-1 and D-M4a.4-2, BUILD_INDEX, LEDGER |

🤖 Generated with [Claude Code](https://claude.com/claude-code)
