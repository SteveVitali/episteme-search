# M4c.10a: every stack start pulls the release's images as the VM's own account; M4c.10's fixable findings

Implements `docs/tickets/72a_M4c.10a__the-drill-and-rebuild-paths-pull-their-images.md` (a run-time insert after
M4c.10). Spec: Part 09 §9.1, §9.9, §9.10, §9.11, §9.13 (RB-5 as Q-109 amended it, v1.8, applied by the planner).
Decision record: ADR-087, which amends ADR-075, ADR-077 and ADR-079 by addition.

Base: `main` (PR #85 merged as cd2f158). The branch also carries the chain tip's docs-only commits after that merge
(the M4c.10a insert and the gate answers).

- **Requirement ids:** none owned. Discharged live after the merge (D-M4c.10a-1): REQ-D1-23 and REQ-C1-19 (the drill's
  record), REQ-D1-22 and REQ-F2-12 (`es-restore` on the drill VM), REQ-C1-17 (the `safety/` listing, if observed).
  Cited: REQ-D1-05 and REQ-D1-21 (the two defects fixed against their text), REQ-D1-28, REQ-D1-27, REQ-B2-23.
- **DEFERRALS:** opened D-M4c.10a-1 (V: the drill and the post-merge reads); DONE D-M4c.10-5, D-M4c.6-3; PARTIAL
  D-M4c.10-1, -8, -9, -10; notes on D-M4c.5a-1, D-M4c.5b-2 (the operator's rule-5 choice, "Verify at first real
  use"), D-M4c.3b-2.
- **Production:** none in this PR. No SSH login, `gcloud` or `pulumi` call, workflow start or merge. One public read:
  the RDAP record of the registrable domain (no registrant data kept). After the merge the orchestrator performs the
  deploy, RB-10 step 2 and ONE RB-5 drill under GATE DECISIONS 2026-12-28T19:00:33Z (D-M4c.10a-1).

## Summary

M4c.10's first RB-5 drill failed at `db` in 0.381 s. On `es-drill`, `es-stack start` pulled the release's `db` image
by digest with no credentials, and the registry answered "Unauthenticated request". es-vm holds its images only because
`es-deploy` step 2 logs in. `es-stack`, `es-drill` and RB-5 never did, so a VM rebuilt from IaC has the same gap.

- **`es_host.images`, one shared helper.** `Login` is step 2's registry login, moved out of `SystemHost` (which now
  calls it through its own `_run`, so step 2 is unchanged). `ensure(release_dir)` names both references from
  `release.env` through `digest.pinned`, always first. With both in the local store it reads no token and makes no
  call, so es-vm's boot keeps no registry dependency (REQ-D1-28). For a missing one it refuses any registry but the
  VM's own before a token is read, logs in once and pulls by digest. `es-images <release dir>` is its entry.
- **`es-stack start`** runs it first, on es-vm and on the drill VM, and stops with its status. **`es-drill`** gains a
  timed first step, `images`. **RB-4 step 5, RB-5's real-cold-path step 3 and RB-2 step 3** run it before their raw
  `compose`. RB-5 step 7 records `es-stack`'s duration with the pull.
- **No new IAM:** `es-vm@` reads the `es` repository (`iam.py`), the drill VM runs as `es-vm@` with `cloud-platform`,
  and the subnet has Private Google Access.

M4c.10's other fixable findings:
- **D-M4c.10-9:** the pre-deploy snapshot passes `--storage-location us-central1` (the whole argv pinned); so does RB-9
  step 4.
- **D-M4c.10-8:** every Python entry in `ops/vm/bin/` inserts `/opt/es/host/lib` before its first `es_host` import. A
  glob test fails on the old tree for seven entries.
- **D-M4c.10-5:** `cert-days-left` reads only the certificate of the issuer `ES_ACME_DIR` selects
  (`probe.acme_directory`). The folder name follows Caddy's own rule (certmagic v0.25.6, the pinned `caddy:2.11.9`'s),
  tested on both live names. The stale staging certificate is no longer read.
- **D-M4c.10-10:** the worker's `jobs-failed` count leaves out failed jobs refused a client disabled by configuration.
  The closed set `CONFIGURATION_REFUSALS = {ccnews_client_disabled}` sits beside `RealClientRefusedError`, and a test
  classifies every code. A missing secret (`real_client_refused`), `dead` jobs and other failures still count.
  `domain_expires` is set from RDAP (2028-01-07). The pre-H13 DMCA alert is accepted, not quieted.
- **RB-10 step 4:** the proxy reload command, when it runs, when `--force` is added (ADR-086 decision 5), and what is
  not a reload. Verify checks the serial before and after.
- **D-M4c.6-3 by Q-109:** RB-5 step 8 loads the newest `userstate/` copy by `es-restore` and keeps its line; no drill
  step re-ingests; `reingest=not-run` is gone.

## The runbook audit (every first start on a VM whose store may be empty)

| Place | Verdict | Why |
|---|---|---|
| RB-2 step 3.3 `compose@<sha> up/run` | fixed | `es-images /opt/es/releases/<sha>` first |
| RB-4 step 5 `compose up db`, `run migrate` | fixed | before `es-stack` on a swapped or rebuilt VM |
| RB-4 step 7, RB-5 step 7, RB-5 cold step 4 `systemctl start es-stack` | sound | `es-stack start` runs `es-images` first |
| RB-5 step 7 `es-drill` | sound | its `images` step |
| RB-5 real cold path step 3 | fixed | `es-images /opt/es/current` first |
| RB-6 step 5, RB-10 step 4, RB-11 `compose up proxy` | sound | the proxy's image is public |
| RB-8 `compose up worker extract api`, RB-9 step 9 `compose up api` | sound | es-vm, the running release's images |
| RB-9 step 2 rehearsal "with the new image" | listed | not the applied release's; pulled by `es-images` on a release copy naming the new `ES_DB_DIGEST` |
| §9.10 "Rebuild the VM from IaC and a snapshot" | listed (gap) | no runbook; owner REC.1 or a later insert |

## Acceptance criteria → evidence

| AC | Layer | Status | Evidence |
|---|---|---|---|
| AC-1 | engineered | met | `tests/unit/test_es_images.py`: the helper on fakes (absent, present, mixed, refusals before any command or token, failures, no token in any line, directory gone), `es-stack start` under bash on both VMs, es-deploy's login through `_run`; `tests/unit/test_es_deploy.py` unchanged and green |
| AC-2 | engineered, CI | met | `tests/unit/test_userstate.py` (both orders, a failing `images`, a `Drill` without it refused); `tests/images/test_drill_compose.py` both paths and `test_deploy_compose.py` green locally on images built from this tree; `tests/unit/test_runbooks.py`; the audit above |
| AC-3 | engineered | met | `tests/unit/test_ci_deploy.py` (whole argv); `test_runbooks.py::test_rb_9_step_4_makes_the_predeploy_snapshot_regional` |
| AC-4 | engineered | met | `test_es_images.py::test_every_python_host_entry_inserts_the_fixed_library_path_before_es_host` (fails on the old tree for 7) |
| AC-5 | engineered | met | `tests/unit/test_host_ops_check.py`: the folder rule, five fake cases, `VmSources.cert_not_after`; the store-wide `min` restored fails 5 |
| AC-6 | engineered | met | `test_runbooks.py::test_rb_10_names_the_proxy_reload_and_when_force_is_added` |
| AC-7 | engineered | met | `tests/db/test_ops_check.py::test_a_job_refused_a_client_disabled_by_configuration_is_not_counted_failed`; `tests/unit/test_refusal_codes.py`; `config/ops.toml` (RDAP source in the run ledger); ADR-087 decision 12 |
| AC-8 | engineered, CI | met | RB-5 step 8, `docs/ops-log/README.md`, `drill.py`'s docstring, `test_rb_5_step_8_…`; D-M4c.6-3 DONE; ADR-087 indexed; `make lint` clean; `make pytest`, `tests/images`, `tests/db` (run ledger); PR checks (run ledger `ci:`) |
| AC-9 | live-executed | met-engineered(D-M4c.10a-1) | after the merge, the deploy and the operator's words of 2026-12-28T19:00:33Z |
| AC-10 | n-a | met | DEFERRALS above; the rule-5 stop answered by the operator (2026-12-28T19:00:33Z) |
| AC-11 | engineered, CI | met | the base run: 6 passed × 3 (no reproduction of the nightly's `SafetyStoreError`) |

Mutation checks (each caught): the `es-images` call removed from `es-stack`; an unconditional pull; the store-wide
certificate `min`; `ccnews_client_disabled` out of the set; `--storage-location` dropped (run ledger).

## Deviations

- **Size budget exceeded:** about 414 changed lines of code (budget ≈ 250) and 625 of tests (≈ 400), with about 1545
  changed lines in all once runbooks, the ADR and the records are counted (budget ≤ 900). The fresh-context review's
  fixes added most of the excess: es-deploy's login through its own `_run`, the `VmSources` reader test, the
  `OSError` and SIGTERM paths. The classification test of every refusal code added more.
- **One existing test changed:** `tests/unit/test_edge_alerts.py`'s D-M4c.3b-3 case now writes the VM's `ES_ACME_DIR`
  (the production directory) to its own `host.env`, because the store is now read in the active issuer's folder only.
  Its assertion is unchanged.

## Not in this PR

D-M4c.10-2, -3, -4, -6 and -7 (read only); the nightly's `test_deploy_compose.py` `stack.request` finding (c), green
here; any IAM, Pulumi, workflow, Caddyfile or Compose change; removing the staging certificate from es-vm;
`dmca_registered`; any production mutation.

Run ledger: `docs/build/runs/M4c.10a.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
