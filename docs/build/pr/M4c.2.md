# M4c.2: the budget capper, its identity and grants, the control-file reader and the `variable_month` cut

Implements `docs/tickets/59_M4c.2__budget-capper.md`. Spec: Part 09 §9.1 (`es-capper@`, "One replaceable object"),
§9.2, §9.11 (the control-file and GCP-ratio rows), §9.13 (RB-7, the live capper line), §9.15; Part 10 §10.5; Part 06
§6.10; Part 03 §3.9.2; Part 11 §11.1, §11.3, §11.4.5. Decision record: ADR-072. Base: chain tip
`build/m4c.1-infrastructure-as-code-eval-bucket` @ 52f640f (PR #61 merged to `main` as 647ee35).

**Requirement ids:** REQ-D1-03, REQ-F3-06.

**Clauses discharged here (named, not stamped; §11.1 late clauses, no D-row):** REQ-D1-01's §9.2 capper (the
program declares it) and REQ-D2-06's capper stop at $76.80 on the shipped $64 budget. The live capper test is
M4c.10's.

**Nothing here touches a cloud.** No `pulumi up`, no `gcloud` call, no deploy. The function is first built by the
operator's `pulumi up` at HUMAN-H18.

## Summary

- **`es-capper` (`ops/capper/`)**, a Python Cloud Run function (`python314`) on `es-budget-topic`. It applies §9.2's
  table to each budget notification:
  - a notification whose `costIntervalStart` is not in the current UTC month is ignored;
  - any other replaces `control/gcp-budget.json` with `{"month","ratio","written_at"}`;
  - at a ratio of `[budgets] capper_stop_ratio` (1.2) or more, it also stops `es-vm` if its status is `RUNNING` and
    logs `capper.stopped` at `ALERT`, which policy A2 matches.

  The ratio is `costAmount / budgetAmount`, compared in decimals, so $76.80 of $64 is exactly 1.2. The function
  never starts, deletes or bills anything. A failed write or stop is logged with its HTTP status and raised, so
  Eventarc retries the event. Its three calls go through the standard library to three pinned URL prefixes, with no
  redirect and no proxy. The token comes from the metadata server at the first call. The time is read only through
  `es.clock`.
- **Its resources in M4c.1's program** (`ops/infra/es_infra/capper.py`; 91 resources under the mocks, 82 before):
  - `es-capper@` with two custom roles: `esCapper` (`compute.instances.get` and `.stop` on the project) and
    `esCapperControl` (`storage.objects.create` and `.delete`, bound on the control bucket under a condition naming
    exactly `control/gcp-budget.json`);
  - the function: one instance, internal ingress, 60 s;
  - its Pub/Sub trigger, retry on, running as `es-capper@`, with `roles/run.invoker` on its own service only;
  - a hardened `<project>-es-source` bucket holding the source archive: the function, `es/clock.py`, and a
    `requirements.txt` derived from `uv.lock` with every hash;
  - an optional `es-infra:capperInstance` stack key (`es-vm` by default, or `es-drill` for M4c.10's test), with a
    warning on every `pulumi up` while it names the drill VM.
- **The VM side**, both pieces for the ops check (M4c.3b) to call:
  - `es.ops.control_file` reads the file: the month, the ratio, `over_budget(now)` and `age(now)`, strictly, using the
    standard library only.
  - `es.ops.budget_cut.apply_cut` cuts the current month's `variable_month` to §10.5's
    `least(cap, greatest(100 − 0.27 − 1.2 × gcp_budget, committed + reserved))`, taking every term from `[budgets]`,
    which gives $22.93 at $64. It locks the row first, so a reservation in flight is waited for and kept. It never
    claws back, and a second run changes nothing.

## Acceptance criteria → evidence

| AC | Evidence |
|---|---|
| AC-1 sample messages (0.5, 0.8, 1.0, 1.2 below/at/over; forecast 1.0; another month; duplicate; every current-month message rewrites; stop once when running, untouched when stopped; `capper.stopped`) | `tests/unit/test_capper.py`; the production log lines in `test_capper_gcp.py::test_the_functions_framework_serves_the_entry_with_a_pubsub_cloud_event` |
| AC-2 mock role and grants (no `billing.*`, no `instances.delete`/`.start`; the object grant names exactly the control object; runs as `es-capper@` on `es-budget-topic`) | `tests/unit/test_infra_capper.py`, `test_infra_iam.py`, `test_infra_storage.py` |
| AC-3 no billing client; only the get, the stop and the object write | `tests/unit/test_capper_gcp.py` (the exact requests over a recording transport; another host refused; no redirect; no proxy; the import scan) |
| AC-4 the cut on Postgres at 0.9, 1.0, 1.2 (formula from configuration; no claw-back; second run no change; another month ignored) | `tests/db/test_budget_cut.py` (19, as `es_worker`, including a concurrent reservation) |
| AC-5 REQ-D1-01's §9.2 capper declared | `tests/unit/test_infra_capper.py` |
| AC-6 REQ-D2-06: $76.80 stops the VM, $76.79 does not | `test_capper.py::test_req_d2_06_the_stop_is_at_76_80_of_64` |
| AC-7 universal phase-gate AC | the run ledger `docs/build/runs/M4c.2.md`, ADR-072, the CI read at close |

Local: `make lint`, `make pytest` (5,416 passed, 2 skipped; the serial leg 22), `make contract` (455), `make canary`
(16), lock, migrations, worksheet and docs checks. All green on a fresh test server. Mutations were spot-checked:
each listed in the run ledger was caught.

## Design decisions (ADR-072)

- **The trigger and the runtime both run as `es-capper@`.** Left unset, both would use the Compute Engine default
  account, which holds Editor.
- **The build uses GCP's default build account.** A dedicated builder would be an identity §9.1 does not list.
- **Requirements are derived from `uv.lock` when the program runs** (pinned, with hashes) rather than committed, so
  the lock has no second copy. A lock this reader cannot follow exactly (an extra, a forked package, another lock
  format) is refused.
- **Every current-month notification rewrites the file, a lower or late figure included.** §9.2 says so, and the
  capper has no read right.
- **Only status `RUNNING` is stopped.** A malformed message is logged and dropped. Every failure is retried.

## Findings for the operator (OPEN FINDINGS)

- **RB-7's "start the VM" holds only until the next notification.** Once a month's spend reaches 1.2 it stays there,
  so each later notification that month stops the VM again. RB-7's text is M4c.6's to write. Whether a restart within
  a stopped month needs the capper paused is the operator's ruling.
- **A failed stop alerts no one.** `capper.failed` is not one of A2's matches (§9.11). Adding it changes §9.11, which
  is M4c.3b's or the operator's decision. Separately, M4c.10 must set `capperInstance` back to `es-vm` after its
  test.

## Deviations

- **Size:** 1,740 changed lines without `docs/` against the 700 budget (751 code and configuration, 989 tests). One
  context sufficed, so the ticket was not split.
- **A test-only fix outside the ticket:** `tests/db/test_monitor_theta.py::test_the_procedure_on_fake_vectors_writes_theta_with_its_audit_row`
  (M4a.2) failed between 00:00 and 01:00 UTC. It published its documents an hour before `now`, then read
  `now.date()`. It now reads the day the documents were published on. CI for this PR runs inside that hour.

## Review

A fresh-context review (spec and diff only) found no blocker. Its should-fixes were applied with tests: the HTTP
status in failure logs, the production log line under test, the token read lazily, no proxy, a shorter per-call
timeout, the lock reader's refusals, and the drill-target warning. Its two operational points, the A2 gap and the
build account, are recorded in ADR-072 and in OPEN FINDINGS. A second pass on the fixes found them sound; its four
points (a narrower log-text claim, the entry's read order under test, the `http_status` key, the findings written at
close) are applied. The run ledger lists every finding.

## CI at the closeout (added 2026-12-23T05:34:57Z)

- `images` was cancelled at its 15-minute `timeout-minutes` in 3 of 5 complete runs on this PR (deef7ad twice,
  3ea46fc). Each time it stopped in the serial `pytest tests/db` step. Every test it reached passed, and no code
  changed between the runs. On the operator's decision (GATE DECISIONS 2026-12-23T03:37:08Z), this PR raises that
  job's limit to 20 minutes in `.github/workflows/images.yml`, marked as temporary. The next ticket, M4c.2a, runs the
  step on workers and puts the limit back to 15. Its contract, `docs/tickets/59a_M4c.2a__test-and-images-jobs-within-budget.md`,
  lands with this PR. No product code or test changed after deef7ad.
- `ci: pass #62@6518242 (test 51255285337; images 51255285379)`: `test` 9m28s, `images` 12m43s (the DB step
  11m33s). The next boundary reads the run that the closeout commit starts.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
