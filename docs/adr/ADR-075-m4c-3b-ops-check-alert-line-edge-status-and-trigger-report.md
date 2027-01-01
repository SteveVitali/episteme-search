# ADR-075: M4c.3b: the ops check's two halves, the `ops.alert` line and its bridge, the edge-status interface, the channel and policies, and the trigger-values report

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.3b
- **Requirement ids:** REQ-D1-27, REQ-C1-29, REQ-D2-08, REQ-C4-25, REQ-C6-32, REQ-E1-14; discharged here: REQ-C5-17
  (alert-policy clause), D-M4b.4-5; found later: REQ-F1-08, REQ-C3-20, REQ-D1-01
- **Spec:** Part 09 §9.1 (`es-ops-check`), §9.2, §9.6, §9.11; Part 03 §3.8, §3.13; Part 06 §6.13; Part 07 §7.8;
  Part 08 §8.12; Part 10 §10.2; Part 11 §11.11.1

## Context

The contract (`docs/tickets/61_M4c.3b__ops-check-alerts-graduation-metrics.md`) gives this ticket the ops check of
§9.11 in two halves, one notification path, the edge-status interface that M4c.4a's `es-edge` implements, and the form
of the trigger-values report. Before this ticket, alerts were log lines spelt `ALERT <check>: …` in a dozen places
(M1.2a's `client-ip-lost`, M1.6b's `ccnews_stalled`, the removal, retention, metering and monitor sweeps). Nothing
reached the operator, and §9.11 names A2 as one log match. The spec does not say how one log match sees alerts that
three kinds of process raise (the api, the worker, `es-admin`) plus a host timer.

## Decision

1. **One line, one match.** Every alert is a JSON line on stderr:
   `{"severity":"ERROR","event":"ops.alert","check":<id>,"half":<host|worker|api|admin>,<numbers>}`
   (`es.obs.ops_alert.alert_line`). The Ops Agent ships it to `_Default` as `jsonPayload` (ADR-074). A2 matches
   `jsonPayload.event=("ops.alert" OR "deploy.failed" OR "capper.stopped")` and notifies at most once in 5 minutes. A
   check id is `[a-z0-9][a-z0-9_.-]{0,63}`. The line carries ids and numbers only: a string field that is not an id
   is refused (I-1, I-9). A check writes its line at most once an hour (`Throttle`), and `edge-mode` once a day.
2. **The bridge.** `AlertBridge` is a root logging handler at WARNING, installed once in the api, the worker and
   `es-admin`. A record whose message starts `ALERT <check>` also writes the line, with the numbers the caller passes
   as `extra={"alert": {…}}`. The text line keeps the detail. So every part's existing alerts reach A2 without
   changing their call sites beyond the prefix. `client-ip-lost`, `voyage_budget` and `voyage-spend-unwritten` gain
   the prefix here. A test lists every `ALERT` site in `es/` and shows that each parses to a check id.
3. **The worker half** (`es.ops.ops_check.OpsCheck`) is a resident loop of the worker every 60 s, not a job: a busy
   slot never delays it (§3.8). Its rows are hot set (4.0 GB alert, 3.5 GB ticket), `ccnews_stalled`, safety records,
   month budgets, the GCP ratio (which calls M4c.2's `apply_cut`), renewals, counts (signups, leak revocations, failed
   jobs, orphaned and vendor-blocked LLM calls), stop-reason rates, `llm_day` exhaustion and monitor lag. A row that
   raises is itself a breach (`ops-check-error`), and the other rows still run. Its connection is autocommit, as
   `es_worker`.
4. **The host half** (`es_host.ops_check`) is `es-ops-check.timer` every 60 s, a fresh root process each time. It
   keeps its throttle and timers in `/var/lib/es/ops-check/state.json` (0600). It writes its readings to
   `/run/es/ops/host.json` (0444), mounted read-only into `api` for the report. It fetches the control file every
   5 minutes to `/run/es/control/gcp-budget.json` (mode 0444, uid 10001; §9.2), and at once when the file is absent:
   `/run` is empty after a reboot while the state file keeps the last try. Its rows are the disks (70% data, 80%
   boot), snapshots, user-state, the control file, `/v1` 5xx rate (weighted by `1/sample_rate` from M4c.3a's request
   line), the gate and the worker heartbeat (via `/healthz`), the certificate, and the edge rows. It imports
   `es.obs.ops_alert`, `es.ops.control_file` and `es.config.brand`, which the install now carries beside
   `es/clock.py` (ADR-071 decision 1), with `config/brand.toml` at `/opt/es/host/lib/config/` where
   `es/config/brand.py` looks for it. All three are standard library only. The install test imports every `es`
   module the tool's module names, its entry's deferred imports included.
5. **The edge-status interface** (`es_host.edge_status`). This ticket defines it and M4c.4a's `es-edge` writes it:
   `/var/lib/es/edge/status.json` with `written_at`, `mode` (`open`/`shut`) and `mode_since`, the month's egress bytes,
   cumulative drop counters (`d_syn`, `d_conn`, `d_total`), conntrack count and max, and the host blocks with `cidr`,
   `since` and `until`. A file older than 2 minutes is itself a breach (`edge-unreadable`). The flood row counts a rise
   of more than 10,000 drops in 5 minutes, or conntrack above 80%. It counts episodes over 30 days, at most one an
   hour, for §11.11.1's Floods row.
6. **The trigger-values report** is `python -m es.ops.triggers`, run in the `api` container as `es_api`
   (`docker compose exec api python -m es.ops.triggers`). It is not an `es-admin` subcommand: §8.12's table is closed.
   It prints one line per row of §11.11.1, in its order: the value or `no data`, and the check ids, policy or
   `report: <source>` that carry it. The database values are read in one REPEATABLE READ READ ONLY transaction, and
   the host values come from the host half's readings. GATE-G3's readout (M4c.7) quotes its output.
7. **Metrics** go out as `ops.metrics` lines, which carry counters only and no text. Like the alert line, each is
   written bare on stderr (`write_metrics_line`), never through a log formatter, so `parse_json` makes it a
   `jsonPayload`. The api writes one hourly
   from its lifespan task; the worker's ops check writes one hourly, with `llm_metrics` (§6.13's per-route calls,
   cost, tokens and their thinking split, stop-reason rates, cache hit rates, the month's committed spend, orphans and
   the vendor block). There is no metrics endpoint (Part 09 has none).
8. **The channel and policies** are in M4c.1's Pulumi program (`ops/infra/es_infra/alerts.py`). The email channel's
   address is the required stack key `es-infra:alertEmail` (HUMAN-H12), never committed; the optional
   `alertMobileChannel` names an existing mobile channel. A1: the uptime check failing from more than one region for
   3 minutes. A2: the log match. A3: CPU above 90% for 30 minutes. A4: memory above 90% for 10 minutes. A5: disk at
   85% or more. A6: the certificate within 10 days of expiry.
9. **Assumptions this ticket fixes (§9.11 says "assumed" or is silent):**
   - An `ops_journal` row not mirrored alerts at once, except `op='ban'` (a suspension's upload, which retries), after
     5 minutes. M4c.5a writes these rows and must keep this meaning.
   - The monitor lag breaches when `monitor_eval_through` has not reached the `ingest_clock` seq seen more than
     15 minutes earlier (samples kept in the loop). A worker restart starts the 15 minutes again.
   - The in-process counts (secret-scanning signature failures over 10 an hour, failed-auth refusals over 1,000 an
     hour) are kept in one-minute buckets (`WindowCount`), so a flood of refusals cannot grow the api's memory. They
     and the throttles are per process. The two uvicorn workers, or a restart, can each write one more line in
     an hour. A2's 5-minute rate limit bounds the notifications.
   - "GB" in §10.2 is 10^9 bytes. "GiB" in §9.6's egress lines is 2^30 bytes.
   - The Ask latency value is the p99 of the Claude call's duration from `spend_calls` (30 days), a lower bound on the
     turn's. Rerank money reads `no data` in the report: its counters are in the api's `ops.metrics` lines only.
   - The CPU value is the 15-minute load average over the vCPU count, which counts I/O wait as well; A3 reads the
     hypervisor's utilization.
   - The egress rows read `month_bytes` only when the status file's `month` is the current UTC month.
   - A2's condition extracts `event`, `check` and `half` as labels, so the incident and its email name the check.

## Consequences

- An alert anywhere in the service reaches the operator through one match, at most once an hour per check and once in
  5 minutes per notification. Adding an alert is one log call with the prefix.
- `block-old` covers the host blocks only. The `es-deny-incident` firewall rule's age needs `compute.firewalls.get`,
  which `es-vm@` lacks (§9.1's role list). D-M4c.3b-1 is open, and granting the role is a spec amendment.
- `es-edge` (M4c.4a) must write the status file in this shape. Until it does, the host half reads the edge rows as
  breached (`edge-unreadable`) on a VM. No VM runs before M4c.10.
- Nothing here runs on a VM before HUMAN-H18 and M4c.10. The live layer is D-M4c.3b-2.
- `config/ops.toml` is a new configuration file: the hot tier's relations and lines, and the renewal dates, which the
  operator updates at each renewal. While a date is empty, its row alerts.

## Alternatives considered

- **A log-based metric per alert and one policy each.** Refused: §9.11 names A2 as one match, and the policy count
  would grow with every alert.
- **The ops check as a scheduled job.** Refused: §3.8 makes it a resident loop. A job waits for a free slot, and a
  stuck slot would hide the alert about it.
- **The trigger-values report as an `es-admin` subcommand.** Refused by the contract: §8.12's table is closed.
- **Calling every alert site's own writer instead of a bridge.** Refused: about a dozen call sites in five parts, each
  with its own throttle, and a new site would be missed. The bridge plus the inventory test catch it.
- **Reading the host's readings from the worker.** Refused: the worker has no host mount, and the report runs in
  `api`, beside the operator's `es-admin`.

## Revisit trigger

- A second alert path is needed (another channel per severity), or A2's 5-minute limit hides a distinct alert in
  practice.
- M4c.4a's `es-edge` needs another field in the status file (a new ADR extends the interface).
- The operator grants `es-vm@` the firewall read (D-M4c.3b-1).
- §11.11.3's first-month fold finds that a `no data` row needs a source.

Superseded by ADR-096 (2027-01-01) in part, M4c.7y: A2 as the one log match for every `ops.alert`, `deploy.failed` and `capper.stopped` line (now A2 and A7 to A10, split by check under Q-117), and the per-process throttle for the worker (its bridge now keeps the throttle in a state file in its container; the api and `es-admin` keep theirs in memory).
