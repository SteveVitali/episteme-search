# M4c.3b: the ops check, the alert channel and policies, the hot-set metric, the Ask and safety alerts, graduation metrics

Implements `docs/tickets/61_M4c.3b__ops-check-alerts-graduation-metrics.md`. Spec: Part 09 §9.1 (`es-ops-check`),
§9.2, §9.6, §9.11; Part 03 §3.8, §3.13; Part 10 §10.2; Part 06 §6.13; Part 08 §8.12; Part 07 §7.8; Part 04 §4.3;
Part 11 §11.11.1. Decision record: ADR-075. Base: chain tip `build/m4c.3a-vm-bootstrap-secrets-health-logs` @ 22ac791
(PR #64).

**Requirement ids:** REQ-C1-29, REQ-C4-25, REQ-C6-32, REQ-D1-27, REQ-D2-08, REQ-E1-14 (its GATE-G3 readout closes at
M4c.7).

**Clauses discharged here:** REQ-C5-17's alert-policy clause (monitor lag and the window alert reach A2);
D-M4b.4-5 (DONE). Found later, each by a test naming the id: REQ-F1-08 (`client-ip-lost` through A2's path),
REQ-C3-20 (`ccnews_stalled` at 6 hours), REQ-D1-01 (the program declares §9.11's resources).

**Nothing here touches a cloud or a VM.** No `pulumi`, no `gcloud`, no Monitoring call, no paid call. The alert
address is the operator's stack key `es-infra:alertEmail` (HUMAN-H12); it is never committed. The operator installs
the host files at HUMAN-H18 under RB-10.

## Summary

- **One alert line** (`es/obs/ops_alert.py`). `{"severity":"ERROR","event":"ops.alert","check":…,"half":…,<numbers>}`
  on stderr, at most once an hour per check (`edge-mode` once a day). The line refuses free text (I-1).
- **The bridge.** A root logging handler in the api, the worker and `es-admin`. It turns every
  `ALERT <check>[: detail]` record, the form every part already used, into the line. A test lists every `ALERT` site
  in `es/` and checks that each parses to a check id.
- **The worker half** (`es/ops/ops_check.py`). A resident loop every 60 s (§3.8), not a job. Its rows:
  - the hot set: 3.5 GB is a ticket, 4.0 GB an alert;
  - `ccnews_stalled`;
  - unsaved safety records;
  - the month budgets at their lines;
  - the GCP ratio, which applies M4c.2's cut;
  - the DMCA and domain renewals (`config/ops.toml`);
  - sign-ups, leak revocations, failed jobs, orphaned and vendor-blocked LLM calls;
  - stop-reason rates, `llm_day` three days running, and the monitor lag.

  An hourly `ops.metrics` line carries §6.13's per-route LLM metrics.
- **The host half** (`ops/vm/lib/es_host/ops_check.py`, `es-ops-check.timer` every 60 s).
  - Its rows: data disk 70%, boot disk 80%; snapshot and user-state ages; old snapshots and detached disks; the
    control file; the `/v1` 5xx rate from M4c.3a's request line; the gate and the worker heartbeat from `/healthz`;
    the certificate; and the edge rows (egress at 30 and 60 GiB, floods, `edge-mode`, old blocks).
  - It fetches the control file every 5 minutes, and at once when `/run` is empty after a reboot (§9.2).
  - It writes its readings to `/run/es/ops/host.json`, which is mounted read-only into `api`.
- **The edge-status interface** (`ops/vm/lib/es_host/edge_status.py`). `/var/lib/es/edge/status.json`, which M4c.4a's
  `es-edge` will write.
- **The channel and A1 to A6** (`ops/infra/es_infra/alerts.py`), in M4c.1's program.
  - The email channel comes from `es-infra:alertEmail`; the mobile channel is optional.
  - A1: uptime failing from more than one region for 3 minutes.
  - A2: the log match on `ops.alert`, `deploy.failed` or `capper.stopped`, at most one notification in 5 minutes,
    with the check as a label.
  - A3: CPU over 90% for 30 minutes. A4: memory over 90% for 10 minutes. A5: a disk at 85%. A6: the certificate
    within 10 days.
- **The trigger-values report** (`python -m es.ops.triggers`, in the `api` container as `es_api`). One line per row
  of §11.11.1, in its order: the value or `no data`, and the alert or report that carries it. It adds no `es-admin`
  subcommand.
- **Other parts' alerts.** The `ALERT` prefix is added where it was missing: `client-ip-lost`, `voyage_budget`,
  `voyage-spend-unwritten`, and `llm-vendor-block-unwritten` (renamed from a colliding id). §8.12's two in-process
  counts are added: signature failures over 10 an hour and failed-auth refusals over 1,000 an hour, kept in
  one-minute buckets.

## Deviations (ADR-075)

- `block-old` covers the host blocks only. The `es-deny-incident` rule needs `compute.firewalls.get`, which `es-vm@`
  lacks (§9.1). D-M4c.3b-1 is the operator's: granting it is a spec amendment.
- §9.11's "assumed" values are fixed in ADR-075 decision 9:
  - a `ban` row of `ops_journal` alerts after 5 minutes, any other unmirrored row at once;
  - the monitor lag uses time and seq samples;
  - the counts and throttles are per process;
  - GB means 10^9 bytes and GiB 2^30;
  - Ask latency is read from the Claude call's duration, and CPU from the load average.

## Deferrals

- Closed: D-M4b.4-5.
- Opened:
  - D-M4c.3b-1 (P): the GCP half of `block-old`; operator.
  - D-M4c.3b-2 (V): live on `es-vm`; M4c.10.
  - D-M4c.3b-3 (H): `es-edge` writes the status file, and the certificate store's host path; M4c.4a.
  - D-M4c.3b-4 (H): the meaning of the safety-record row; M4c.5a.
  - D-M4c.3b-5 (H): no ops-check timer on the drill VM; M4c.5b.

## Review

A fresh-context review walked every row of §9.11, §8.12, §6.13, §7.8 and §11.11.1, and A1 to A6. It found one
blocker: the host could not find `brand.toml` where the install put it, so every run on the VM would have failed. It
also found a false page after reboots, unbounded in-process counts, `ops.metrics` lines that were not JSON in the
journal, and five smaller items. All are fixed or deferred, and the list is in `docs/build/runs/M4c.3b.md` § Review.

## Verdicts

- AC-1, AC-2, AC-3, AC-5, AC-6 and AC-7 are met.
- AC-4 is met-differently: the GCP half of `block-old` is D-M4c.3b-1.
- Every AC is at the engineered layer; the live layer is D-M4c.3b-2.
- The size budget is exceeded and the ticket was not split: 2,738 changed lines without `docs/`, of which 1,157 are
  tests.

## Verification

All local, on a fresh test server started from the pin:

- `make lint`: clean (ruff, format, mypy over 717 files, `tests.lint` with every rule). `shellcheck` on `install.sh`:
  clean.
- `make pytest PYTEST_WORKERS=2`: 5,581 passed, 4 skipped, 0 failed. The serial leg: 22 passed.
- `make contract`: 455 passed, `shapes: ok`. `make canary`: 16 passed.
- 4-worker runs lost tests to `server closed the connection unexpectedly` at connect, the known host-load flake, as in
  M4c.3a. The 2-worker run had no connection error.
- CI: read at the boundary and recorded in `docs/build/runs/M4c.3b.md` § Evidence report.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
