# M4c.10: live acceptance after the first deploy

Implements `docs/tickets/72_M4c.10__live-acceptance-after-first-deploy.md`. Spec: §11.1 "Clauses that close later"
(the rows closing at M4c.10), §11.2 row M4c.10, Part 09 §9.1, §9.3, §9.4, §9.9, §9.10, §9.13 and §9.15, and Part 03
§3.14. Decision record: ADR-086. Live record: `docs/build/readouts/M4c.10-LIVE.md`, with 66 sanitised captures and
their `SHA256SUMS` under `docs/build/reports/live/M4c.10/`.

Base: `main` @ 6702bb8 (PR #84's merge). The branch also carries the chain tip's docs-only commits after that merge.

- **Requirement ids (stamped):** REQ-C1-19 (**not met**: the drill failed), REQ-D1-08, REQ-D1-10, REQ-F1-01,
  REQ-F1-11.
- **Clauses closing here** (§11.1; the ids are owned by M4c.1, M4c.2, M4c.3a, M4c.4a, M4c.4b and M4c.5b):
  - met: REQ-D1-03, REQ-D1-05, REQ-D1-16, REQ-D1-21, REQ-D1-28, REQ-F1-03, REQ-F1-04, REQ-F1-05, REQ-F1-17;
  - part met: REQ-D1-17, REQ-F1-06;
  - **failed:** REQ-D1-23.
  - Discharged by name: REQ-D1-06, through REQ-F1-05. No `D-M4c.1-<n>` row was ever opened for it. REQ-F3-06's live
    clause is also discharged here.
- **DEFERRALS:**
  - DONE: D-M4c.4b-2 and D-M4c.5b-1.
  - PARTIAL: D-M4c.3a-2, D-M4c.3b-2 and D-M4c.5b-2 (DEFERRED-AGAIN for its es-restore half).
  - OPEN with notes: D-M4c.5a-1 (DEFERRED-AGAIN) and D-M4c.6-3.
  - Opened D-M4c.10-1 to D-M4c.10-10.
- **Production:** mutations 1 to 6 of the contract's header, run by the orchestrator's headless worker under the
  operator's pre-authorization (GATE DECISIONS 2026-12-28T16:17:01Z), each with its pre-state captured first:
  1. the RB-5 drill (failed, rolled back);
  2. the live capper test on the drill VM (target returned to es-vm; preview 101 unchanged);
  3. a reboot of es-vm (back in 106 s);
  4. a forced Caddy reload;
  5. `es-edge block`/`unblock` and `shut`/`resume`;
  6. the federation negative cases, from this PR's run.

  Read-only `gcloud` and SSH reads otherwise. Cost: under $1, for one e2-standard-2 for about 12 min, a disk and two
  function revisions.

## Summary

Every live clause was run once and recorded. Each clause's command, time, result and capture hash are in the live
record.

**The first RB-5 drill failed.** On `es-drill`, `es-stack` could not start `db`. The registry refused an
unauthenticated pull of the image by digest, and `es-drill` printed `drill.result fail`, failed `db`, after 0.381 s.
es-vm has its images only because `es-deploy` step 2 logs in and pulls. Neither RB-5, `es-stack` nor `es-drill` logs
in, and a VM rebuilt from IaC has the same gap. No workaround was applied: a step outside RB-5 would have voided the
pre-authorization. REQ-D1-23, REQ-C1-19 and §9.10's RTO figures therefore stay unmet, and the chain stops for the
operator to decide an insert, M4c.10a (D-M4c.10-1).

**The outside vantage.** The build machine sits behind a transparent relay that answers 80 and 443 for any address,
TEST-NET-1 included, so its scan read port 80 "open". A tcpdump on `ens4` showed es-vm sending an RST to every outside
SYN on 80. This PR adds `.github/workflows/live-checks.yml` (ADR-086), which runs two checks from a GitHub-hosted
runner:
- `ops/outside_scan.py` against the public address: 443 open, 80 refused, 22 and udp 443 unanswered;
- `ops/ci/federation_check.py`, a refusal-only job that exchanges the runner's OIDC token at STS for each pool.
  Both answered `400 unauthorized_client … rejected by the attribute condition`.

The lint and the workflow test gain a refusal-only class: the OIDC token in one job, never a login.

**Findings opened as D-rows:**
- the `predeploy-<sha>` snapshot is multi-region `us`, because `deploy.py` passes no `--storage-location` (against
  REQ-D1-21's "regional");
- `es-post-provision-check` needs `PYTHONPATH`;
- the staging certificate left in Caddy's store will trigger a false `cert-days-left` from about 2027-02-18;
- a migration deploy held requests for about 32 s (against step 3's "at most 30 s") and the api restart about 18 s
  (against "about 10 s");
- hourly alert noise from the disabled CC-NEWS client and the unset renewal dates.

**Disclosure (BM-PROD-01).** The header names mutation 4's path as "the path RB-1 and RB-10 name", but neither runbook
has a Caddy reload step. The reload ran `es-deploy` step 6's command with `--force` added (ADR-086 decision 5).

## AC → evidence

| AC | verdict | evidence (live record line; capture) |
|---|---|---|
| live capper test (REQ-D1-03; F3-06) | met | `m2-*.txt`: control file ratio 1.2, cut 31000000 → 22930000, es-drill TERMINATED, target back |
| post-provision check (REQ-D1-05) | met, finding | `post-provision-check.txt` (needs `PYTHONPATH`, D-M4c.10-8) |
| both probes; 9 of 9 through the public name (REQ-D1-16, F1-04) | met | `probe.txt`; HUMAN-H18 addendum |
| each federation negative case gets no token (REQ-D1-17) | part | `live-checks-run.txt`; main, fork and workflow-started cases in D-M4c.10-2 |
| oldest snapshot ≤ 14 days (REQ-D1-21) | met | `bucket-snapshots.txt` (4.4 days); D-M4c.10-4, D-M4c.10-9 |
| first RB-5 drill recorded against §9.10 (REQ-D1-23, C1-19) | **failed** | `m1-*.txt`; D-M4c.10-1 |
| after the reboot `/healthz` 200, es-edge loaded (REQ-D1-28) | met | `m3-*.txt` |
| serial unchanged after deploy, reload, reboot (REQ-F1-03) | met | `m4-*.txt`, `m3-post-serial.txt`, `f103-deploy-serial.txt` |
| outside scan 443/80/22/udp 443 (REQ-F1-05; D1-06) | met | `live-checks-run.txt` (run 52348009023) |
| 65th connection, block cuts a stream, IAP with sets full, non-root metadata (REQ-F1-06) | part | `m5-*.txt`, `metadata.txt`; "every set full" is D-M4c.10-3 |
| upload moves no counter; `shut` leaves a client unanswered (REQ-F1-17) | met | `m5-shut-*.txt` |
| metadata: container no, host yes, DNS works (REQ-D1-08) | met | `metadata.txt` |
| `dig`: A only, CAA, no AAAA (REQ-D1-10, F1-01) | met | `dig.txt`, `dig-vm.txt`, `dig-doh.txt` |
| `curl http://<public name>/` fails at connect within 2 s (REQ-F1-11) | met | `tcpdump-80.txt`, `port-80-vm.txt`, the runner's scan |
| deliverable 4: a value and source for each item | met | the live record's table; RTO unmeasured (D-M4c.10-1), deploy hold (D-M4c.10-6) |
| verification green, tests, ids, ADRs, records | met | CI below; ADR-086; BUILD_INDEX and LEDGER |

## Verification

- `ci: pass #85@9b5ebaf (images 52348008757; outside scan 52348009023; test 52348008957; federation refused
  52348009023)`.
- Local: `make lint` rc 0. The unit tree had 4422 passed and 1 failed; the failure was the public lint finding a full
  service-account address in a capture, which was redacted, and the lint harness then passed (87).
- New tests: `tests/unit/test_federation_check.py` (9), `REFUSAL_ONLY` in `tests/unit/test_workflows.py`, and
  `test_a_refusal_only_workflow_may_hold_the_oidc_token_and_never_the_login`.

## Deviations

- **Size budget.** The contract allows ≤ 300 changed lines. Code and tests come to 323; the records are well over
  that: the live record, 66 captures and the ledgers.
- **The reload's path** (above).
- **REQ-D1-17's operator triggers.** The PR-event run stands in for "another workflow, event and branch". The
  fork and workflow-started cases remain the operator's to trigger.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
