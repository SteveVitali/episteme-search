# M4a.1: the monitors API (EP-08 to EP-12, EP-14), its lifecycle, dry run, limits, daily cap and webhook secrets

Implements `docs/tickets/45_M4a.1__monitors-api-lifecycle.md`. Spec: Part 07 §7.1 to §7.5; Part 01 §1.2.1, §1.6.3,
§1.7, §1.8, §1.9.1, §1.12; Part 03 §3.8.1, §3.9.4, §3.9.5; Part 05 §5.3.4, §5.3.6, §5.11; Part 09 §9.8; Part 10 §10.5;
Part 11 §11.1, §11.3, §11.5. Decision record: ADR-061. Base: `main` @ 867383a (PR #50 merged); the branch forks from
the chain tip ee16cef, which is in it.

**Requirement ids:** REQ-B1-30, REQ-C5-04, REQ-C5-05, REQ-C5-07, REQ-C5-08, REQ-C5-16.

**Clauses discharged here (owned earlier, named here; spec §11.1):**
- **REQ-B2-31's monitor TTL:** a monitor's `q` lives only as long as the monitor. Closes D-M1.7a-2 (now DONE).
- **REQ-B1-33's `monitors_active` leg** (M3.2's "closes in M4a.1"): EP-15's `monitors_active` equals the count EP-08
  enforces, checked against the refusal's `max`.
- **REQ-B1-36 and REQ-A3-16's EP-08 and EP-14 legs:** creates and rotations retried through a held request and a kill
  between the resource's commit and its record's completion yield one monitor and one rotation, and a replay
  re-derives the secret. No webhook secret is ever stored in `idempotency_records`.
- **REQ-B1-03:** the scope matrix gains EP-08 to EP-12 and EP-14 (`write:monitors`, `read:monitors`).
- **REQ-B1-44:** a suspended account gets 403 on them. Its `active` monitors become `suspended`/`account_suspended`
  and leave the evaluated and deliverable states.
- **REQ-C1-27:** after a monitor workload, a `QUERY` canary sits only in `monitors.q` and, for at most 24 h, in
  `idempotency_records`.

**Handed to M4a.2 (kind H, contract Notes "Handoffs"):** D-M4a.1-1 (REQ-C5-04, the cap stop on EP-13), D-M4a.1-2
(REQ-C5-07, zero Voyage calls in evaluation), D-M4a.1-3 (REQ-C5-08, no match from the suspended time). Also new:
D-M4a.1-4 (the monitor steps joined to §5.3.6's switching transaction, M4c.6).

## Summary

The six monitor endpoints are now in the registry, with request and response models, scopes, metering and
`Idempotency-Key` on EP-08 and EP-14. `es/monitors/` holds the parts that later tickets build on:

- `rules.py`: the per-mode predicate and the collapse key as SQL expressions. The dry run is built from them, and
  M4a.2's sweep will use the same ones.
- `lifecycle.py`: §7.4's states, the EP-11 plan, frozen fields, and transition functions for M4a.4 (failure threshold,
  master replaced) and M4b.4 (account suspended, unsuspended).
- `limits.py`: the three limits, exact per account under the account-row lock.
- `caps.py`: the daily counters and the `monitor-match-cap-reached` notice.
- `secrets.py`: derivation, prefix, the `v1` value, the signing set, and re-derivation on an idempotent replay.
- `embedding.py`: the query embedding at create and query change, the hourly `monitor_embed` job, and the space-switch
  steps.
- `ports.py`: the URL-guard call point and the ping port. Their defaults send nothing until M4a.3 and M4a.4.

The webhook master is a new member file, `es-app-keys.webhook_master`. The api refuses to start without it.

## What changed

- **New:** `es/monitors/{rules,lifecycle,limits,caps,secrets,embedding,ports}.py`; `es/api/routes/monitors.py`.
- **Wiring:**
  - `es/api/registry.py` registers the six entries;
  - `es/api/services.py` adds `ApiServices.monitors`;
  - `es/api/app.py` loads the master and passes the idempotency store's re-derive hook;
  - `es/worker/kinds.py` runs `monitor_embed` hourly in the embed slot;
  - `Makefile` and `compose.yaml` add the master's local secret file.
- **Wire:** `docs/api/openapi-2026-12-03.json` regenerated with `make openapi`. The change is additive: three paths and
  their schemas.
- **Tests:**
  - New: `tests/unit/test_monitor_rules.py`, `tests/db/test_monitors_api.py`, `tests/db/test_monitor_lifecycle.py`,
    `tests/db/test_monitor_dry_run_plan.py` with `tests/db/baselines/monitor_dry_run_plan.json`, and
    `tests/support/monitors.py`.
  - Canary: the matrix covers the new entries, and a monitor canary test is added.
  - Registry-driven contract, metering and quota tests take in or set aside the monitor entries.
- **Records:** ADR-061 and the ADR index. In DEFERRALS, D-M1.7a-2 is DONE and D-M4a.1-1 to D-M4a.1-4 are new.

No migration: 0001 already has the columns. Nothing sends to a URL. No vendor call.

## Verification

FakeVoyage, a scripted URL guard and a scripted ping only: no network, no vendor call.

| AC | Layer | Evidence |
|---|---|---|
| AC1 REQ-B1-30 | fixture-verified | contract tests for the six endpoints and the additive shape check; `tests/db/test_monitors_api.py`: cross-account 404, cap tests, too broad (nothing stored), failed ping, overlap signatures, EP-08 and EP-14 replays |
| AC2 REQ-C5-05 | fixture-verified | both dry-run results; the plan on 12,000 synthetic documents: node types equal to the baseline, shared buffers within 25% |
| AC3 REQ-C5-07 | fixture-verified | one call per create and query change, stored with its space; a fault leaves the leg pending with `retrieval-degraded`; `monitor_embed` fills it and leaves `watch_from` and the cursor alone; the switch step writes both columns or neither; the dry run makes no call |
| AC4 REQ-C5-08 | fixture-verified | every status and event row, the 400s and frozen fields; 3 `active` + 3 `webhook_failing` stay 3 and 3 through suspension, with `watch_from` = the clock at unsuspension |
| AC5 REQ-C5-16 | fixture-verified | configuration snapshot; one refusal per limit; the 21st refused as `monitors_per_account`; two concurrent creates at the cap, one passes |
| AC6 REQ-C5-04 (part) | fixture-verified | the counters reset on a new UTC day; a drop is counted, never stored; the notice's details come from the counters |
| AC7 late clauses | fixture-verified | the scope and suspension matrices; the canary workload scan |
| AC8 canary, registry | fixture-verified | a canary case per new entry; `QUERY` only in its allowed stores; the secret only in the revealing responses; the master nowhere |
| AC9 | engineered | D-M4a.1-1 to D-M4a.1-3 |
| AC10 to AC12 | fixture-verified (engineered required) | the TTL scan; EP-15 against the refusal; the held, killed and replayed requests |

- **Independent review** (fresh context, read-only): four bugs, three spec deviations, two hazards for later tickets,
  three nits.
  - Fixed, each with a test that fails without the fix:
    - the space-switch staging step, which never staged;
    - an activation racing an account suspension: the account's status is now read under the account lock;
    - the ping, which was sent before the caps were checked;
    - `retrieval-degraded` on an EP-11 without a query;
    - the wire's failure codes, which now follow §7.5;
    - a failure suspension cancelling the attempt in flight;
    - a 404 spending a Voyage call;
    - future-dated documents in the dry run.
  - Hardened:
    - suspension takes the account lock first;
    - a vector is stored only in the active space;
    - locks are `FOR NO KEY UPDATE`.
  - Left as is: the prefix of a dead secret after a master replacement. EP-14 replaces it.
- **Mutation checks:** eight mutants, one per fix. Each is caught.
- **Local suites:** see `docs/build/runs/M4a.1.md`, Evidence log.

**Size:** about 2,640 changed lines of product and test code, against the contract's 1,600. This excludes the
generated OpenAPI snapshot and the plan baseline. Six endpoints, seven modules and the required tests did not fit, so
the overrun is recorded in ADR-061 (decision 11) rather than cutting a deliverable.

Run ledger: `docs/build/runs/M4a.1.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
