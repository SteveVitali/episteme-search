# Run ledger — M4c.3b (ops check, alert channel and policies, hot-set metric, Ask and safety alerts, graduation metrics)

- **Spec:** `docs/tickets/61_M4c.3b__ops-check-alerts-graduation-metrics.md` (+ Part 09 §9.1 `es-ops-check`, §9.2
  the control file's fetch and mount, §9.6 `status`, §9.11 whole, §9.15 rows; Part 03 §3.8, §3.13; Part 10 §10.2;
  Part 06 §6.13; Part 08 §8.12; Part 07 §7.8; Part 04 §4.3; Part 11 §11.11.1, §11.4.5)
- **Base:** chain tip `build/m4c.3a-vm-bootstrap-secrets-health-logs` @ 22ac791 (PR #64 open, retargeted to `main`).
- **Branch:** `build/m4c.3b-ops-check-alerts-graduation-metrics`, created 2026-12-23T10:44:20Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T10:44:20Z

## Boundary read before the start

- `ci: pass #64@22ac791 (test 51309210306; images 51309210302; eval-replay 51309210387)`
  (`ci-boundary.sh --ticket M4c.3a --stack`).
- External state: expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a); retargeted(#64 → main)` under the
  pre-authorized `ext:merge-in-order`; `origin/main` @ 2eac0ee.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.
- Validator: 1 violation, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory while `drive-build.sh` runs
  this unit); 58 warnings; no other violation.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No `pulumi`, `gcloud`, Monitoring
  or VM call is made. The host files are installed by the operator at HUMAN-H18 under RB-10; the alert address is
  HUMAN-H12's; any run on the VM is M4c.10's.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. One row names M4c.3b: D-M4b.4-5 (§8.12's leaked-key
alerts), closed here. The found-later clauses REQ-F1-08, REQ-C3-20 and REQ-D1-01 have no kind-H row (their openers
opened none); each is discharged by a test naming the id, as M4c.3a did for REQ-C6-15. D-M4c.3a-1 and -2, D-M4c.2a-1
and -2, D-M4c.1-1 are not reachable inside this ticket.

## Requirements

Stamped: REQ-C1-29, REQ-C4-25, REQ-C6-32, REQ-D1-27, REQ-D2-08, REQ-E1-14. Discharged: REQ-C5-17 (the alert-policy
clause), D-M4b.4-5. Found later (named): REQ-F1-08, REQ-C3-20, REQ-D1-01. Closes later (§11.1): REQ-E1-14's GATE-G3
readout → M4c.7.

## Acceptance criteria

1. One fixture test per row of §9.11's ops-check table, breach and non-breach, in its half, with the once-an-hour
   rule and A2's log match; the hot set on a fixture; the 70% data-disk alert. *(engineered)*
2. Mock tests: the channel from configuration, A1 to A6 with §9.11's conditions. *(engineered)*
3. A synthetic Ask on FakeClaude moves each metric of §6.13; each of its alerts has a fixture. *(engineered)*
4. An alert-rule test per condition of §8.12's table, the edge rows included, each reaching A2's path; the policy
   names §7.8's monitor lag and window alerts. *(engineered)*
5. The trigger-values report prints a value or "no data" for every row of §11.11.1, each row wired. *(engineered)*
6. Found-later clauses by tests naming the ids. *(engineered)*
7. Universal phase-gate AC. *(agentic)*

## Plan

- **The line and the bridge** (`es/obs/ops_alert.py`): one `ops.alert` JSON line, a per-check throttle, a root
  logging handler that turns every `ALERT <check>` record into the line; installed in the api, worker and `es-admin`.
- **Worker half** (`es/ops/ops_check.py`): a resident loop in `Worker`, every 60 s; the database rows; the hourly
  `ops.metrics` line with `llm_metrics`. `config/ops.toml` (`es/config/ops.py`) holds the hot tier and renewals.
- **Host half** (`ops/vm/lib/es_host/ops_check.py`, `bin/es-ops-check`, `es-ops-check.{service,timer}`): every 60 s;
  state in `/var/lib/es/ops-check`, readings in `/run/es/ops/host.json` (mounted read-only into `api`); the control
  file every 5 minutes. The edge-status interface (`ops/vm/lib/es_host/edge_status.py`).
- **Channel and policies** (`ops/infra/es_infra/alerts.py`): `es-infra:alertEmail`, A1 to A6.
- **Report** (`es/ops/triggers.py`): `python -m es.ops.triggers` in the `api` container.
- **Other parts' alerts:** the `ALERT` prefix where it was missing (`client-ip-lost`, `voyage_budget`,
  `voyage-spend-unwritten`); the in-process windowed counts (signature failures, failed-auth refusals).
- ADR-075 for the owned decisions.

## Test matrix

| AC | Tests |
|---|---|
| 1 | `tests/db/test_ops_check.py` (worker rows, as `es_worker`); `tests/unit/test_host_ops_check.py` (host rows on fakes); `tests/unit/test_ops_alert.py` (the line, the throttle, A2's filter) |
| 2 | `tests/unit/test_infra_alerts.py` |
| 3 | `tests/db/test_llm_metrics.py`; the §6.13 rows of `tests/db/test_ops_check.py` (budgets, stop rates, `llm_day`, orphans, vendor block) |
| 4 | `tests/unit/test_ops_alert.py` (the ALERT-site inventory, D-M4b.4-5's counts); `tests/db/test_ops_check.py` (signups, leak revocations, monitor lag); `tests/unit/test_host_ops_check.py` (edge rows) |
| 5 | `tests/db/test_triggers.py` (as `es_api`) |
| 6 | `test_req_f1_08_…`, `test_req_c3_20_…`, `test_req_d1_01_…` |

## Progress

- 2026-12-23T10:44:20Z — orient, deferrals, spec and anchors read; plan recorded.
- 2026-12-23T11:00Z — the line and bridge, both halves, the edge interface, the program's channel and policies, the
  report and the metrics lines written, with their tests. The Dependabot PRs #65 to #73 that a peer session reported
  are not this ticket's (OPEN FINDINGS at closeout).
- 2026-12-23T11:10Z — `tests/unit/test_quotas.py::test_no_key_of_config_selects_between_budget_sets` caught the
  table name `[hot_set]` (REQ-F3-01's grep reads `*_set` as a set selector); renamed `[hot_tier]`.
- 2026-12-23T11:12Z — `tests/unit/test_vm_install.py` caught `/var/lib/es/ops-check` missing from the tmpfiles
  configuration (the unit's `ReadWritePaths=` must exist); added. Its `UNITS=` regex now reads a wrapped array.
- 2026-12-23T11:18Z — first full `make pytest` at 4 workers: 738 tests lost to `server closed the connection
  unexpectedly` at connect (the host-load flake of M4b.2, M4c.2a and M4c.3a; the server logged nothing), and one real
  failure: `test_the_bridge_installs_once_on_the_root_logger` met a bridge an `es-admin` test had installed. Fixed.
  That failure also showed that `es-admin`'s logger does not propagate, so its own `ALERT` lines would have missed
  the root bridge: the bridge is now on that logger too.
- 2026-12-23T11:21Z — the worker loop's `_every` catches only `psycopg.Error`, so a failing `llm_metrics` would have
  ended the worker. It now raises `ops-check-error` and the pass goes on; a test runs `Worker(ops_check=…)` over its
  own pool and the hourly line.
- 2026-12-23T11:27Z — fresh-context review (Pass 2 and the gap walk): 9 findings, every one addressed (§ Review).
- 2026-12-23T11:30Z — final full runs started on a fresh test server, `make pytest PYTEST_WORKERS=2`.

## Gap table

| item (spec §) | required layer | achieved layer | status | evidence | note |
|---|---|---|---|---|---|
| D1 `es-ops-check.timer` and the host half, every host row of §9.11 (REQ-D1-27, REQ-C6-32 edge rows) | engineered | engineered | met | `ops/vm/lib/es_host/ops_check.py`, `bin/es-ops-check`, `systemd/es-ops-check.*`, `tmpfiles/es.conf`, `install.sh`; `tests/unit/test_host_ops_check.py` (27 tests, breach and non-breach per row, once an hour across runs, unreadable sources), `tests/unit/test_vm_install.py` | live: D-M4c.3b-2; drill VM: D-M4c.3b-5 |
| D1 the control file every 5 minutes, mounted read-only (§9.2) | engineered | engineered | met | `HostCheck.control_file` (written 0444 for uid 10001); the existing mount in `compose.prod.yaml`; the control-file test (cadence, a reboot's empty `/run`, failing for an hour, old, malformed) | |
| D1 the worker half, every worker row of §9.11; the GCP row calls M4c.2's cut | engineered | engineered | met | `es/ops/ops_check.py`; `tests/db/test_ops_check.py` (21 tests as `es_worker`) | |
| D1 the edge-status interface (§9.6) | engineered | engineered | met | `ops/vm/lib/es_host/edge_status.py`; `test_the_edge_status_interface` and the edge-row tests | `es-edge` writes it: D-M4c.3b-3 (M4c.4a) |
| D1 hot set (REQ-D2-08, REQ-C1-29) | engineered | engineered | met | `hot_set_bytes`; `test_req_d2_08_the_hot_set_is_the_hot_tiers_relation_sizes_on_a_fixture` (against an independent `pg_indexes` sum); 3.5 / 4.0 GB lines | |
| D1 §6.13's metrics and alerts (REQ-C4-25) | engineered | engineered | met | `llm_metrics`, the `ops.metrics` lines; `tests/db/test_llm_metrics.py`; budget, stop-rate, `llm_day`, orphan and vendor-block rows in `tests/db/test_ops_check.py` | |
| D1 §8.12's alerts (REQ-C6-32) | engineered | engineered | met-differently (ADR-075; D-M4c.3b-1) | sign-ups, leak revocations (database rows); signature failures and failed-auth refusals (in-process counts); the edge rows; the ALERT-site inventory | `block-old`'s GCP half needs a firewall read `es-vm@` lacks: D-M4c.3b-1, the operator's |
| D1 other parts' alerts (REQ-D1-27) | engineered | engineered | met | `AlertBridge` in the api, worker and `es-admin`; `test_every_alert_line_in_the_code_names_a_check_the_bridge_accepts` | |
| D2 channel and A1 to A6 (REQ-D1-27) | engineered | engineered | met | `ops/infra/es_infra/alerts.py`, `settings.py`; `tests/unit/test_infra_alerts.py` | the address is HUMAN-H12's |
| D3 graduation metrics and the report (REQ-E1-14) | engineered | engineered | met | `es/ops/triggers.py`; `tests/db/test_triggers.py` (as `es_api`); ADR-075 decision 6 | GATE-G3's readout: M4c.7 |
| AC-1 a fixture test per §9.11 row, breach and non-breach, once an hour, A2's match; the hot set; 70% data disk | engineered | engineered | met | the host and worker test files above; `test_a_breach_writes_once_an_hour_across_runs`; `test_every_breach_reaches_a2_once_an_hour_and_a_failing_row_hides_no_other`; `test_the_data_disk_alerts_at_70_percent_and_the_boot_disk_at_80` | |
| AC-2 mocks: the channel from configuration, A1 to A6 | engineered | engineered | met | `tests/unit/test_infra_alerts.py` (the no-address-literal scan included) | |
| AC-3 a synthetic Ask on FakeClaude moves each §6.13 metric; each alert has a fixture | engineered | engineered | met | `test_a_synthetic_ask_moves_each_metric_of_6_13`; the §6.13 rows of `tests/db/test_ops_check.py` | |
| AC-4 §8.12's conditions reach A2's path, the edge rows included; §7.8's lag and window alerts | engineered | engineered | met-differently (D-M4c.3b-1) | `tests/unit/test_ops_alert.py`; `test_signups_and_leak_revocations`; `test_the_monitor_lag_alerts_once_it_stays_above_zero_for_15_minutes`; `monitors_eval_window_slow` in the inventory | the GCP half of `block-old` |
| AC-5 the report: a value or "no data" for every §11.11.1 row, each wired | engineered | engineered | met | `tests/db/test_triggers.py` | |
| AC-6 found-later: REQ-F1-08, REQ-C3-20, REQ-D1-01 | engineered | engineered | met | `test_req_f1_08_a_client_ip_lost_line_raises_the_alert_through_a2s_path`; `test_req_c3_20_ccnews_stalled_fires_after_six_hours`; `test_req_d1_01_the_program_declares_the_s9_11_resources` | |
| AC-7 the universal phase-gate AC | agentic | agentic | met | this ledger; ADR-075; DEFERRALS; BUILD_INDEX and LEDGER at closeout | |
| D-M4b.4-5 | engineered | engineered | DONE | the row's evidence | |
| Out of scope: host bootstrap, `/healthz`, the request line (M4c.3a); `es-edge` and its fixtures (M4c.4a); safety-record writes (M4c.5a); runbooks, the vendor-block setter, the DMCA boundary test (M4c.6); the address, VM runs (HUMAN-H12, M4c.10) | — | — | met | none built; the edge rows read a file `es-edge` will write; the safety row reads `ops_journal` only | |
| I-1, I-8, I-9, I-12 | engineered | engineered | met | the alert line refuses free text; the metrics line carries counters only; no address committed (the scan); the host reads `es.clock` | |
| Size budget (≤ 1,200) | — | — | EXCEEDED, not split | 2,738 changed lines without `docs/` (about 1,580 product, host and infra; 1,157 tests); one context sufficed | as M4c.1, M4b.4 and M4c.3a |
| Operating clauses: no merge, no `deploy.yml` start, no paid call, no production mutation, no personal data | — | — | met | no `pulumi`, `gcloud` or VM call; the example address is `alerts@example.invalid` | |

## Review

A fresh-context subagent (the spec sections, the contract, the diff and ADR-075; no plan) walked every row of §9.11,
§8.12, §6.13, §7.8, §11.11.1 and A1 to A6, checked the grants (`0002_roles.sql`), the host's transitive imports and
the Monitoring API's field names, and ran the six new test files (78 passed). Findings and dispositions:

1. **Blocker:** `es.config.brand` looks for `config/brand.toml` at `lib/config/` and the install put it at
   `host/config/`, so `es-ops-check` would fail at every run on the VM. Fixed: the install places it at
   `/opt/es/host/lib/config/brand.toml`. The install test now imports every `es` module the tool's module names,
   deferred imports included; with the old path it fails (checked).
2. **Bug:** after a reboot `/run` is empty while the state file keeps the last fetch, so the first runs paged
   `control-file`. Fixed: a missing file is fetched at once; the test removes the file to simulate the reboot.
3. **Gap:** nothing keeps the timer off the drill VM (§9.10). D-M4c.3b-5 → M4c.5b (drill mode is its).
4. **Bug:** `WindowCount` kept one timestamp per refusal, unbounded under a flood. Fixed: one-minute buckets; the test
   adds 120,000 events and holds at most 61 buckets.
5. **Gap:** the `ops.metrics` lines went through the log formatter, so `parse_json` would leave them as text. Fixed:
   `write_metrics_line` writes them bare on stderr with `severity`; tests read standard error.
6. **Nit:** `llm-vendor-block` was both "set" and "not written", so one could hide the other for an hour. Renamed
   the second `llm-vendor-block-unwritten`.
7. **Nit:** the CPU and Ask-latency values are proxies. Recorded in ADR-075 decision 9.
8. **Nit:** the egress rows read a stale month's counter. Fixed: only the current UTC month's; a test.
9. **Nit:** A2's email did not name the check. Fixed: label extractors for `event`, `check` and `half`; a test.

Found on the way, before the review: `es-admin`'s logger does not propagate, so its own `ALERT` lines would have
missed the root bridge (the bridge is now on it too), and a failing `llm_metrics` would have ended the worker (§
Progress).

## Evidence log

All local, on this branch's working tree. The final test server is `make testdb ES_TEST_DB_PORT=55451`, a fresh one
from the pin.

- `make lint`: ruff check and format clean, mypy no issues in 717 files, `tests.lint` clean with every rule.
  `shellcheck ops/vm/install.sh`: clean.
- First `make pytest` at 4 workers (11:14Z to 11:18Z): 4,833 passed, 10 failed, 734 errors. 738 of them were
  `server closed the connection unexpectedly` at connect, with nothing in the server's log: the host-load flake of
  M4b.2, M4c.2a and M4c.3a. One failure was real (`test_the_bridge_installs_once_on_the_root_logger`) and was fixed.
  Rerunning the listed files at 4 workers lost 242 tests the same way. Run serially, they passed (29 of 29 in the
  three files tried).
- Final `make pytest PYTEST_WORKERS=2` after every fix, on the fresh server (2026-12-23T11:30:44Z to 11:37:10Z):
  5,581 passed, 4 skipped, 0 failed, no connection error. The serial leg (`tests/pipeline/test_poller.py`): 22
  passed.
- `make contract PYTEST_WORKERS=2`: 455 passed, `shapes: ok`. `make canary`: 16 passed (2026-12-23T11:39:07Z).
- Mutation check: with `brand.toml` back at the old install path,
  `tests/unit/test_vm_install.py::test_each_python_unit_imports_its_tool_with_the_units_own_environment` fails.
- Every new behaviour has a test that names it (§ Test matrix). The review's fixes each came with a test (§ Review).
- Diff scan: no local path, personal address, key or token. The only address is `alerts@example.invalid` in
  `tests/support/infra.py`.
- CI on the PR: § Evidence report.

## Evidence report

See `docs/build/pr/M4c.3b.md`, the PR body. It holds the deliverables, the verdicts, the deviations, the review and
the verification summary.

- **Verdicts:**
  - AC-1, AC-2, AC-3, AC-5, AC-6 and AC-7 are met.
  - AC-4 is met-differently (D-M4c.3b-1): the GCP half of `block-old` needs a firewall read that `es-vm@` does not
    hold, and granting it is the operator's call.
  - Every AC is at the engineered layer. The live layer is D-M4c.3b-2 (M4c.10).
- **Size budget:** exceeded, not split (§ Gap table).
- **Deferrals:**
  - Closed: D-M4b.4-5.
  - Opened: D-M4c.3b-1 (P, operator, GATE-G3), D-M4c.3b-2 (V, M4c.10), D-M4c.3b-3 (H, M4c.4a), D-M4c.3b-4 (H,
    M4c.5a) and D-M4c.3b-5 (H, M4c.5b).
- **PR:** #74. Its base is `build/m4c.3a-vm-bootstrap-secrets-health-logs` @ 22ac791 (PR #64, open).
- **ci:** pass #74@09b0642 (test 51324130603; images 51324130543; eval-replay 51324130508).
  - Read by `ci-boundary.sh --pr 74 --stack` at 2026-12-23T11:56Z.
  - `test` took 8m25s, `images` 5m43s and `eval-replay` 3m3s.
- **Outside the ticket:** a peer session reported nine held Dependabot PRs (#65 to #73). The PRs come from M4c.3a's
  `.github/dependabot.yml`. Several of them conflict with the spec's pins and with
  `tests/unit/test_project.py::test_lock_holds_the_spec_baseline`. This is recorded in OPEN FINDINGS for the
  operator. Nothing was changed here.
- **Outcome:** done. next → M4c.4a.
- **Closed:** 2026-12-23T11:56:49Z
- **Correction (2026-12-23T11:59:20Z):** the Base line and the Evidence report call PR #64 open. It was merged to `main` at
  2026-12-23T10:37:59Z (read from GitHub by the digest), before this run started. The external-state read at the
  start had already reported `retargeted(#64 → main)`. PR #74 still targets `build/m4c.3a-vm-bootstrap-secrets-health-logs`;
  retargeting it is the merge loop's job.
