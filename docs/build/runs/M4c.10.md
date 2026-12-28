# Run ledger — M4c.10 (live acceptance after the first deploy)

- **Spec:** `docs/tickets/72_M4c.10__live-acceptance-after-first-deploy.md` (Part 11 §11.1 "Clauses that close later",
  §11.2 the M4c.10 row; Part 09 §9.1, §9.3, §9.4, §9.9, §9.10, §9.13, §9.15; Part 03 §3.14)
- **Base:** chain tip `build/m4c.9d-the-probe-reads-the-whole-issuer` @ db76f1b (PR #84 merged to `main` as 6702bb8;
  the chain tip carries docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.10-live-acceptance-after-first-deploy`, created 2026-12-28T16:35:29Z
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line) read with the operator's
  pre-authorization of mutations 1 to 6 as the plan's go-ahead (GATE DECISIONS 2026-12-28T16:17:01Z); a new fact
  outside it stops the run for the operator
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-28T16:38:44Z
- **Closed:** 2026-12-28T17:47:08Z
- **ci:** ci: pass #85@9b5ebaf (images 52348008757; outside scan 52348009023; test 52348008957; federation refused 52348009023)

## Boundary read before the start

- `ci: pass #84@9ec2ec0 (images 51990832206; test 51990832218)` (`ci-boundary.sh --ticket M4c.9d --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.9d)` under `ext:merge-in-order`; origin/main @ 6702bb8.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.
- Nightly run 52224716014 (2026-12-28, main @ 6702bb8) failed in three jobs (OPEN FINDINGS 2026-12-28); not this
  ticket's to fix; its drill Compose failure is read against the live drill below.

## Gate status

Copied into the contract's Gate status block in the first commit from GATE DECISIONS 2026-12-28T16:17:01Z (three
rows): H8, H12, H15 and H18 ticked in the operator's words; H11 open (M4c.10 runs without it; its parts are D-rows);
mutations 1 to 6 pre-authorized for this worker, each by its named path with pre-state first, expiring at this
ticket's close; the live capper test in December 2026. No HUMAN marker box is ticked by this run.

## Deferrals read

Read first, 2026-12-28T16:40Z. Seven OPEN or PARTIAL rows name M4c.10 as their trigger: D-M4c.3a-2, D-M4c.3b-2,
D-M4c.4b-2, D-M4c.5a-1, D-M4c.5b-1, D-M4c.5b-2 and D-M4c.6-3. None of M4c.1's rows covers REQ-D1-06: the contract
expects a `D-M4c.1-<n>` kind-H row for it, and none was ever opened, so REQ-D1-06 is discharged here by name only.
Dispositions (status cells, 2026-12-28T17:43Z):
- DONE: D-M4c.4b-2, D-M4c.5b-1.
- PARTIAL: D-M4c.3a-2 (the `/v1/search` line waits on H11), D-M4c.3b-2 (A2's email and the renewal dates are the
  operator's), D-M4c.5b-2 (DEFERRED-AGAIN for the es-restore half).
- OPEN: D-M4c.5a-1 (DEFERRED-AGAIN: its live write is a mutation outside the header), D-M4c.6-3 (noted).
- Opened: D-M4c.10-1 to D-M4c.10-10.

## Requirements

Stamped (deliverable 3): REQ-C1-19 (not met: D-M4c.10-1), REQ-D1-08, REQ-D1-10, REQ-F1-01, REQ-F1-11.
Clauses closing here (deliverable 2, owned by M4c.1, M4c.2, M4c.3a, M4c.4a, M4c.4b and M4c.5b): REQ-D1-03, D1-05,
D1-16, D1-17 (part), D1-21, D1-23 (failed), D1-28, F1-03, F1-04, F1-05, F1-06 (part), F1-17. Also REQ-D1-06, through
REQ-F1-05, and REQ-F3-06's live clause.

## Acceptance criteria

The verdict and evidence for each AC are in the Gap table below. The per-clause record is `docs/build/readouts/M4c.10-LIVE.md`.

## Plan

1. Boundary, gate copy, run-ledger seed (commit db5a87e).
2. Read-only checks on es-vm and in GCP (16:37–16:58Z): post-provision, probe, edge, metadata, DNS, port 80,
   snapshots, IAM, monitoring, logs, PostgreSQL, deploy hold, cert store.
3. Mutations in the header's order of risk, each with its pre-state captured first: 4 (reload), 5 (edge), 1 (drill),
   2 (capper, on the drill VM), 1's rollback, then 3 (reboot) last.
4. The outside vantage: the build machine's network proved unsuitable (ADR-086), so `live-checks.yml` and
   `ops/ci/federation_check.py` were added, with tests and lint (commit 9b5ebaf, PR #85).
5. Records: the live record, ADR-086, DEFERRALS, PR body, closeout.

## Test matrix

| behaviour | test | kind |
|---|---|---|
| refused for both pools, with each pool's audience; no token or project number printed | `tests/unit/test_federation_check.py` (9 tests) | unit, socket guard |
| a granted token fails the job; inconclusive answers exit 2; one refused plus one unproven exits 2; no OIDC token | same | unit |
| `live-checks.yml` holds `id-token` in one job only, with exactly `{contents: read, id-token: write}`, never a login | `tests/unit/test_workflows.py` (`REFUSAL_ONLY`) | unit |
| the lint flags the auth action, the provider input and `gcloud auth` in a refusal-only workflow | `tests/unit/test_cloud_credentials_lint.py::test_a_refusal_only_workflow_may_hold_the_oidc_token_and_never_the_login` | unit |
| every live clause | captured command output, `docs/build/reports/live/M4c.10/` (66 files, `SHA256SUMS`) | live |

## Progress

- 2026-12-28T16:38Z: started; boundary read.
- 16:39–16:58Z: read-only checks.
- 16:53:54Z: mutation 4.
- 16:54–17:14Z: mutation 5.
- 17:11:35–17:24:06Z: mutation 1 (drill failed at `db`; rolled back).
- 17:18–17:23:40Z: mutation 2.
- 17:24:26Z: mutation 3 (back at 17:26:12Z).
- 17:30Z: run 52348009023 (mutation 6, outside scan).
- 17:37–17:42Z: unit tree and the lint harness fixed (a capture held a full service-account address; redacted).
- 17:38Z and 17:41Z: two more read-only captures (image tags, request routes).

## Gap table

| item | verdict | layer | evidence |
|---|---|---|---|
| AC capper test (REQ-D1-03, F3-06) | met | live-executed | m2-*.txt |
| AC post-provision (REQ-D1-05) | met, finding D-M4c.10-8 | live-executed | post-provision-check.txt |
| AC probes (REQ-D1-16, F1-04) | met | live-executed | probe.txt; HUMAN-H18 addendum |
| AC federation negatives (REQ-D1-17) | partial: PR-event cases met; main, fork and workflow-started cases are D-M4c.10-2 | live-executed (part) | live-checks-run.txt |
| AC oldest snapshot (REQ-D1-21) | met today (4.4 days); re-read D-M4c.10-4; predeploy not regional D-M4c.10-9 | live-executed | bucket-snapshots.txt |
| AC first drill (REQ-D1-23, C1-19) | NOT MET: `drill.result fail` at `db` (unauthenticated registry pull) | live-executed (fail) | m1-*.txt; D-M4c.10-1 |
| AC reboot (REQ-D1-28) | met | live-executed | m3-*.txt |
| AC serial after deploy, reload, reboot (REQ-F1-03) | met | live-executed | m4-*.txt, m3-post-serial.txt, f103-deploy-serial.txt |
| AC outside scan (REQ-F1-05, D1-06) | met from the hosted runner | live-executed | live-checks-run.txt |
| AC edge on the VM (REQ-F1-06) | partial: "every set full" is D-M4c.10-3 | live-executed (part) | m5-*.txt, metadata.txt |
| AC upload and `shut` (REQ-F1-17) | met | live-executed | m5-shut-*.txt |
| AC metadata and container DNS (REQ-D1-08) | met | live-executed | metadata.txt |
| AC dig (REQ-D1-10, F1-01) | met | live-executed | dig*.txt |
| AC port 80 (REQ-F1-11) | met | live-executed | tcpdump-80.txt, port-80-vm.txt, live-checks-run.txt |
| AC deliverable 4 | met: every item has a value and source; RTO not measured (D-M4c.10-1); deploy hold exceeds the figures (D-M4c.10-6) | live-executed | live record's table |
| deliverable 5 (checklist ticks) | owed: the operator's (D-M4c.10-7) | human-completed (pending) | none |
| universal: verification green | met: unit tree 4422 passed and 1 fixed (lint harness, rerun green); `make lint` rc 0; CI pass on 9b5ebaf | engineered | ci line below |
| universal: new behaviour has a failing-if-removed test | met (test matrix) | engineered | as above |
| universal: ids stamped in the PR | met | n/a | `docs/build/pr/M4c.10.md` |
| universal: ADRs | met: ADR-086 | n/a | docs/adr |
| op: dates from the clock | met: every stamp from `date -u`; the D-row opened stamps were corrected to the clock reading | n/a | this ledger |
| op: PR checks read and recorded | met | n/a | `ci:` line |
| op: protected records only appended | met: DEFERRALS flips prepend the new status and keep the old text; LEDGER, BUILD_INDEX and the trace only gain lines | n/a | `check-build-memory.sh --staged` |
| op: gate words verbatim; nothing ticked for the operator | met: no HUMAN box or checklist row ticked by this run | n/a | contract Gate status |
| op: BM-PROD-01 | met with one disclosure: mutation 4's path. Neither RB-1 nor RB-10 has a Caddy reload step; es-deploy step 6's reload command ran with `--force` (ADR-086 decision 5) | n/a | m4-*.txt |
| op: I-1, I-9, I-8, K13 (captures) | met: sanitised; scanned for local paths, emails, tokens and addresses; the public lint passes | n/a | lint harness |
| op: size budget ≤ 300 changed lines | exceeded: code and tests about 300 lines; the records (live record, captures, ledgers) are well over. Contract deviation, disclosed in the PR | n/a | diff stat |

## Evidence log

- `make lint` rc 0 (after the last code change, before commit 9b5ebaf).
- `pytest tests/unit -n 4`: 4422 passed, 2 skipped, 1 failed (`test_lint_harness.py::test_the_tree_is_clean`: a
  capture held `es-vm-sa@<project>.iam.gserviceaccount.com`). It was redacted and the test reran with 87 passed
  (17:39Z).
- PR #85 checks on 9b5ebaf: `ci: pass #85@9b5ebaf (images 52348008757; outside scan 52348009023; test 52348008957;
  federation refused 52348009023)`.
- Live captures: 66 files with `SHA256SUMS` under `docs/build/reports/live/M4c.10/`.

## Evidence report

The ticket ran every live clause once. Eleven clauses and this seam's four ids other than REQ-C1-19 are met at the
live layer. REQ-D1-17 and REQ-F1-06 are part met, with their rest in D-rows. The first RB-5 drill failed:
`drill.result fail`, failed `db`, because the drill VM pulls the release's images without a registry login. That
leaves REQ-D1-23, REQ-C1-19 and the RTO figures unmet, and the chain stops for the operator's decision on an insert,
M4c.10a. The run also found:
- the predeploy snapshot is multi-region;
- the post-provision wrapper needs `PYTHONPATH`;
- a staging certificate in the store will trigger a false `cert-days-left` from about 2027-02-18;
- a deploy holds requests for about 32 s and 18 s, against the spec's figures;
- hourly alert noise.
All six mutations finished in their rolled-back or runbook state. Cost was under $1.
