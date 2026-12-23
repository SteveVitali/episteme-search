# Run ledger — M4c.4b (release path: `deploy.yml`, `es-deploy`, image push by digest, the probe)

- **Spec:** `docs/tickets/63_M4c.4b__release-path-deploy-and-probe.md` (+ Part 09 §9.9, §9.5 deadlines, §9.12 `app`
  and `db` rows, §9.13 RB-1/RB-2/RB-10, §9.15 REQ-D1-16/18/19; Part 03 §3.11.2, §3.11.3; Part 11 §11.1, §11.4.3, §11.6)
- **Base:** chain tip `build/m4c.4a-edge-proxy-certificates-host-firewall` @ 04e05c9 (PR #75 merged to `main` as
  ae0c517; `origin/main` holds the tip)
- **Branch:** `build/m4c.4b-release-path-deploy-and-probe`, created 2026-12-23T14:32:41Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T14:32:41Z

## Boundary read before the start

- `ci: pass #75@04e05c9 (test 51352261003; images 51352260973)` (`ci-boundary.sh --ticket M4c.4a --stack --no-wait`,
  read 2026-12-23T14:22Z).
- External state: expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a,M4c.3a,M4c.3b,M4c.4a)` under the pre-authorized
  `ext:merge-in-order` (GATE DECISIONS line 132, expires 2027-12-31). `origin/main` @ ae0c517 holds 04e05c9.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No `pulumi`, `gcloud`, registry, VM
  or workflow-dispatch call is made: `deploy.yml` and the push run only after the operator lands the chain (Q-77).

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows this ticket closes or advances:
- D-M4c.1-1 (H): its release-contents half ("M4c.4b's release-contents test lists both files", `es/__init__.py` and
  `es/clock.py`).
- REQ-D1-18's `es-deploy` refusal and workflow tag clauses have no kind-H row (M4c.1's run ledger routes them through
  §11.1's late table, `docs/build/runs/M4c.1.md` line 135); they are discharged here by tests naming the id.

## Requirements

- REQ-D1-16 (stamped): the probe stream route; `es-probe`'s nine checks; check 9's fallback; check 2's staging CA.
- REQ-D1-19 (stamped): `deploy.yml` (dispatch, `main`, serialized, four steps, `applied-*` tags, last five);
  `es-deploy` (lock, `applied.json`, eight steps, `deploy.applied`/`deploy.failed`); release contents and the
  host-file comparison; the step-4 hook; the deployer's one sudo rule; the `nightly` Compose test.
- REQ-D1-18 (discharged, M4c.1's): `es-deploy` refuses a tag, a foreign registry, another repository, a fourth argument
  and a pattern mismatch; the workflow tag test; `images` pushes by digest on `main` through federation, `release.json`.
- REQ-E1-20 (re-checked): no long-lived credential in any workflow, none in `test`.

## Acceptance criteria

1. Workflow tests: `deploy.yml` dispatch-only on `main`, serialized, refuses a commit whose `test` or `images` run on
   `main` did not succeed; rollback reads only `applied-*` tags of the last five; `images` pushes by digest on `main`
   only, through federation, keeps `release.json`; no long-lived credential, none in `test` (engineered).
2. The local Compose test of `es-deploy` (fixture-verified).
3. `es-deploy` refuses a tag, a foreign registry, another repository, a fourth argument, a pattern mismatch (engineered).
4. `deploy.applied` reports the host-file match, on a fixture with a mismatch (fixture-verified).
5. The probe stream: 100 s, no gap over 15 s under `probe_key`; missing/wrong token → unknown-path 404; absent from
   OpenAPI, quotas, ledger (engineered).
6. `es-probe`: each of nine checks seeded to fail fails the script; local checks pass on the `tls internal` stack
   (fixture-verified).
7. Universal phase-gate AC (agentic).

## Plan

- **Release contents** (`Dockerfile`, `.dockerignore`): the `app` image carries `/app/release/` (`compose.prod.yaml`,
  `ops/Caddyfile`, `ops/vm/`) beside `/app/es/` and `/app/config/`; nothing else of `ops/`.
- **`es-deploy`** (`ops/vm/lib/es_host/deploy.py`, `bin/es-deploy`): the strict three arguments, the lock,
  `applied.json` (last five), §9.9's eight steps with `deploy.applied`/`deploy.failed`, the host-file comparison
  through `install.sh --files-only --check`, the step-4 hook, `migrate_and_gate --pending`.
- **The host side** (`ops/vm/install.sh`): es-deployer@'s one sudo rule from `/etc/es/deployer`, `/var/lib/es/deploy`
  readable by that login, the proxy's Caddyfile under `/var/lib/es/proxy`; Pulumi exports `deployerLogin`.
- **CI** (`ops/ci/release.py`, `ops/ci/deploy.py`, `images.yml`, `deploy.yml`): `images` on `main` federates as
  `es-ci@`, pushes by digest and keeps `release.json`; `deploy.yml` (dispatch-only, `main`, serialized) runs §9.9's
  four steps as `es-deployer@`; the credential lint allows those two workflows to federate and refuses long-lived
  credentials everywhere.
- **The probe** (`es/ops/probe_stream.py`, `ops/vm/lib/es_host/probe.py`, `bin/es-probe`): the stream route under
  `probe_key`, the unknown-path 404 otherwise; `es-probe`'s nine checks.
- **The Compose test** (`tests/images/test_deploy_compose.py`, `nightly`'s `deploy` job): `ops/ci/deploy.py` driving
  `es-deploy` on a local stack, under load, through each failure step and a rollback; the probe's local checks.
- ADR-077 for the owned decisions.

## Test matrix

| AC | Tests |
|---|---|
| 1 | `tests/unit/test_workflows.py::test_deploy_is_dispatch_only_on_main_serialized_and_runs_no_test_or_probe`, `::test_images_pushes_by_digest_on_main_only_after_every_test_and_keeps_release_json`, `::test_no_workflow_holds_a_long_lived_credential_and_only_two_federate`; `tests/unit/test_ci_deploy.py` (23 tests, 47 cases: refusal of a commit whose `test` or `images` run on `main` did not succeed, rollback to `applied-*` of the last five only, the snapshot rule, tags, `release.json`, the push by digest); `tests/unit/test_cloud_credentials_lint.py` (`::test_a_long_lived_credential_fails_even_where_federation_is_allowed`) |
| 2 | `tests/images/test_deploy_compose.py` (10 tests: first release, load across the restart, tag refusal, failures at steps 2, 4, 5, 6 and 8, rollback, the probe's local checks) |
| 3 | `tests/unit/test_es_deploy.py::test_a_tag_a_foreign_registry_another_repository_a_fourth_argument_or_a_mismatch_is_refused`, `::test_the_digest_rule_refuses_a_registry_outside_a_project_s_es_repository`, `::test_release_from_args_is_the_strict_pattern`; `tests/images/test_deploy_compose.py::test_a_tag_is_refused_at_step_1` |
| 4 | `tests/unit/test_es_deploy.py::test_deploy_applied_reports_installed_host_files_that_differ_from_the_release`, `::test_system_host_compares_the_installed_host_files_with_the_release` (a scratch root from `install.sh`, one file edited, a mode changed, a link removed), `::test_a_failed_host_file_comparison_is_reported_and_the_release_still_recorded` |
| 5 | `tests/unit/test_probe_stream.py` (11: 100 s with no gap over 15 s, the 404 for a missing, wrong or non-Bearer key and other methods, no key configured, outside `/v1`, OpenAPI, the registry and the meter, the secret-file reader, the canary case) |
| 6 | `tests/unit/test_es_probe.py` (35: every check passing, each of the nine seeded to fail, check 9's fallback, check 2's staging CA, check 7 off the VM); `tests/images/test_deploy_compose.py::test_the_probe_s_local_checks_pass_through_the_proxy` (checks 4 to 9 through `tls internal`) |
| other | `tests/db/test_migrate.py` (the two `pending` tests); `tests/unit/test_vm_install.py::test_the_deployer_s_one_sudo_rule_is_es_deploy_for_its_os_login_name` and the directory modes; `tests/unit/test_infra_iam.py::test_the_deployer_s_os_login_name_is_exported_for_its_sudo_rule`; `tests/images/test_app_image.py::test_the_image_carries_the_release_files_and_nothing_else_of_ops`; `tests/unit/test_compose.py` (the proxy mount, `ip_range`, the image's COPY list); `tests/unit/test_workflows.py::test_nightly_runs_the_es_deploy_compose_test_under_the_minutes_throttle` |

## Progress

- 2026-12-23T14:32:41Z — Phase 0 done: contract, spec sections, anchors and DEFERRALS read; branch created.
- 2026-12-23T14:33Z to 15:05Z (from the files' modification times) — the probe stream, `migrate_and_gate --pending`,
  the release files in the image, `es-deploy`, `es-probe`, `ops/ci/release.py`, `ops/ci/deploy.py`, the two
  workflows, the credential lint's split, the sudo rule and `deployerLogin`, with their unit tests. The harness lints
  refused `config/edge.toml` read by `es-deploy` (now `es/config/edge.py` with `config/`) and the brand's domain in a
  probe test (now an invented `.example.test` name).
- 2026-12-23T15:06Z to 15:44Z — the Compose test, nine runs. It found two defects in the product (§ Evidence log) and
  three in itself. An external process on this machine prunes every image no container uses (es-app:ci and es-db:ci
  went at 15:26:07Z); the test keeps stopped holder containers.
- 2026-12-23T15:22Z to 15:29Z — fresh-context review (§ Review); 15:29Z to 15:38Z its fixes, with tests, and
  ADR-077 brought up to them.
- 2026-12-23T15:44:16Z — the Compose test: 10 passed in 325 s.
- 2026-12-23T15:45Z to 16:00Z — final full runs (§ Evidence log). The canary suite's coverage rule failed on the new
  route's seven methods: a canary case added (`tests/canary/coverage.py`, `_PROBE`). No test covered es-deployer@'s
  sudo rule: added. DEFERRALS rows written; D-M4c.1-1 closed.

## Gap table

| item (spec §) | required layer | achieved layer | status | evidence | note |
|---|---|---|---|---|---|
| D1 `images` on `main`: federation as `es-ci@`, push by digest, `release.json` kept; on every merge to `main` (REQ-D1-18 workflow clause, §11.6) | engineered | engineered | met | `.github/workflows/images.yml`; `ops/ci/release.py`; `tests/unit/test_workflows.py::test_images_pushes_by_digest_on_main_only_after_every_test_and_keeps_release_json`; `tests/unit/test_ci_deploy.py` (push, logout, registry refusal, `release.json`) | the live push: D-M4c.4b-2 (HUMAN-H18, M4c.10) |
| D2 `deploy.yml`: dispatch, `main`, serialized, `action`/`git_sha`, four steps, `applied-*` keeping five, no test or probe (REQ-D1-19, REQ-D1-18) | engineered | engineered | met | `.github/workflows/deploy.yml`; `ops/ci/deploy.py`; `tests/unit/test_ci_deploy.py`; `tests/unit/test_workflows.py::test_deploy_is_dispatch_only_on_main_serialized_and_runs_no_test_or_probe` | review H1 (the deployer could not read `applied.json`) fixed; live: D-M4c.4b-2 |
| D3 `es-deploy`: lock, `applied.json`, the strict pattern, the digest rule, `deploy.applied`/`deploy.failed`; the one sudo rule (REQ-D1-19, REQ-D1-18 `es-deploy` clause) | engineered | engineered | met | `ops/vm/lib/es_host/deploy.py`, `bin/es-deploy`; `tests/unit/test_es_deploy.py` (50); `ops/vm/install.sh` `deployer_rule`; `tests/unit/test_vm_install.py::test_the_deployer_s_one_sudo_rule_is_es_deploy_for_its_os_login_name`; `deployerLogin`: `tests/unit/test_infra_iam.py` | review H2, H3, M1-M3 and the low items fixed (§ Review) |
| D4 release contents and the host-file comparison (§9.9 O1) | engineered | engineered | met | `Dockerfile`, `.dockerignore`; `tests/images/test_app_image.py::test_the_image_carries_the_release_files_and_nothing_else_of_ops` (7 passed on the rebuilt image); `install.sh --files-only --check`; `tests/unit/test_es_deploy.py::test_system_host_compares_the_installed_host_files_with_the_release` | ADR-077 decisions 1-2 |
| D5 the step-4 hook's name and exit-code contract | engineered | engineered | met | `tests/unit/test_es_deploy.py::test_the_system_hook_is_es_userstate_dump_and_its_absence_stops_the_release`, `::test_pending_migrations_make_the_user_state_copy_first_and_a_refused_copy_stops_before_migrate` | the copy itself: D-M4c.4b-3 (M4c.5b) |
| D6 the probe stream (REQ-D1-16) | engineered | engineered | met | `es/ops/probe_stream.py`; `tests/unit/test_probe_stream.py` (11); its canary case in `tests/canary/coverage.py` | ADR-077 decision 12 |
| D7 `es-probe`: nine checks, check 9's fallback, check 2's staging CA (REQ-D1-16) | engineered | engineered | met | `ops/vm/lib/es_host/probe.py`; `tests/unit/test_es_probe.py` (35) | at `ops/vm/bin/es-probe`, not the contract's `ops/vm/es-probe`: every host tool is `ops/vm/bin/<tool>`, installed to `/opt/es/host/bin` (M4c.3a's layout). The probe through the public name: M4c.10 (§11.1) |
| D8 the `es-deploy` Compose test in `nightly` (REQ-D1-19) | fixture-verified | fixture-verified | met | `tests/images/test_deploy_compose.py` (10 passed locally, `local` log driver); `.github/workflows/nightly.yml` `deploy` job; `tests/unit/test_workflows.py::test_nightly_runs_the_es_deploy_compose_test_under_the_minutes_throttle` | journald on `main` and §11.6's 15 min: D-M4c.4b-1 |
| AC-1 workflow tests | engineered | engineered | met | § Test matrix AC-1 | |
| AC-2 the local Compose test of `es-deploy` | fixture-verified | fixture-verified | met | `tests/images/test_deploy_compose.py`: first release with its snapshot, load across the restart (the 5 s and 15 s requests complete; failures only between steps 3 and 6; release A answers after the db restart), failures at steps 2, 4, 5, 6 and 8 (the old release serves until step 5), rollback recreating the db | steps 1, 3 and 7 fail only on the recording host (`test_a_failure_at_each_step_stops_there_and_logs_deploy_failed_naming_it`); step 7 cannot fail on a crashing worker, `up` runs without `--wait` (ADR-077 decision 4) |
| AC-3 the refusals | engineered | engineered | met | § Test matrix AC-3 | |
| AC-4 the host-file match in `deploy.applied` | fixture-verified | fixture-verified | met | § Test matrix AC-4 | a failed comparison reports `unknown` and still records the release (review M3) |
| AC-5 the probe stream | engineered | engineered | met | § Test matrix AC-5 | a method outside the route's seven gets the 405 of a known path; Caddy answers 405 to any method outside its own list first (§ Review, low) |
| AC-6 `es-probe` | fixture-verified | fixture-verified | met | § Test matrix AC-6 | check 2 on staging reads the leaf's issuer and does not verify the chain (§ Review, low) |
| AC-7 the universal phase-gate AC | agentic | agentic | met | this ledger; ADR-077; DEFERRALS (D-M4c.4b-1 to -4, D-M4c.1-1 DONE); BUILD_INDEX and LEDGER at closeout | |
| D-M4c.1-1's release-contents half | engineered | engineered | DONE | the row's evidence | |
| REQ-D1-18's `es-deploy` refusal and workflow tag clauses (§11.1 late table; no kind-H row) | engineered | engineered | met | AC-3's tests; `tests/unit/test_ci_deploy.py::test_a_rollback_reads_only_the_applied_tags_of_the_last_five_releases`, `::test_a_success_tags_both_images_applied_by_digest` | |
| REQ-E1-20 re-checked: no long-lived credential in any workflow, none in `test` | engineered | engineered | met | `tests/lint/workflows.py` (`_FEDERATION` only in `images.yml` and `deploy.yml`, `_LONG_LIVED` everywhere); `tests/unit/test_cloud_credentials_lint.py` (25) | the access token reaches `release.py` in the step's environment, short-lived (ADR-077 decision 9; review M6) |
| Changes to M4c.4a's proxy settings: `/etc/caddy` from `/var/lib/es/proxy`, the `edge` network's `ip_range` | engineered | engineered | met | ADR-077 decisions 5-6; `tests/unit/test_compose.py`; `tests/images/test_prod_compose.py` (4 passed) and `tests/images/test_edge_compose.py` re-run on the rebuilt images | the VM has never run the stack (HUMAN-H18 is the first start), so no host holds the old network |
| Out of scope: starting `deploy.yml`, pushing, `es-deploy` on a VM, merging (Q-77); the user-state dump (M4c.5b); the migration lint; RB text (M4c.6); the probe on both CAs (HUMAN-H18) and through the public name (M4c.10) | — | — | met | none built; the hook and the RB text are D-M4c.4b-3 and -4 | |
| I-8 (secrets), I-12 (time through `es.clock`), I-14, I-16 | engineered | engineered | met | the key read by the one secret-file reader and compared with `hmac`; `SystemNet.now()` reads `es.clock.SYSTEM_CLOCK` (review M5); the token on stdin to `docker login` | |
| Size budget (≤ 2,000) | — | — | EXCEEDED, not split | about 4,150 changed lines without `docs/`: about 1,800 product, host and CI, the rest tests; one context sufficed | as M4c.1, M4b.4, M4c.3a, M4c.3b and M4c.4a |
| Operating clauses: no merge, no `deploy.yml` start, no push, no `pulumi`/`gcloud`/registry/VM call, no paid call, no personal data | — | — | met | the registry stand-in and the fake gcloud and git of the Compose test; names are invented (`search.example.test`, `sa_<digits>`) | |

## Review

A fresh-context subagent (2026-12-23T15:22Z to 15:29Z) was given the contract, the spec sections, ADR-077 and the
diff, but not the plan. It ran the new unit files (216 passed) and read the Compose test without running it. Its
findings and their dispositions:

1. **High H1: the deployer could not read `applied.json`.** `/var/lib/es` and `deploy/` were 0700, so step 2 saw
   no release and asked for a snapshot every time; the Compose test's fake SSH read the file directly. Fixed:
   `/var/lib/es` 0711 and `deploy/` 0755, every other directory under it 0700
   (`tests/unit/test_vm_install.py::test_the_install_places_every_host_file`).
2. **High H2: step 3 compared the db digest with `applied.json`, not with the running `db`**, so a rollback after a
   release that failed with a new db left that db running. Fixed: `running_digest`;
   `test_a_rollback_after_a_failed_db_change_recreates_the_db_the_release_names`, and the Compose test's rollback
   asserts the db recreated.
3. **High H3: a dropped session or the job's timeout killed `es-deploy` without `deploy.failed`.** Fixed: SIGHUP,
   SIGTERM and SIGINT fail the running step with `deploy.failed` and the handlers are restored; the job's timeout is
   150 min, above the steps' bounds, and `system_run` stops at 8,400 s
   (`test_a_signal_fails_the_running_step_with_deploy_failed`).
4. **Medium M1: step 6 could not be retried** once the new Caddyfile was in place. Fixed: step 6 reloads whenever
   the proxy was not recreated (`test_a_failed_reload_is_step_6_and_an_unwritable_state_is_step_8`: the same release run again reloads).
5. **Medium M2: a failed db recreation left the old `api` stopped.** Fixed: `docker start` of the stopped container in
   `finally` (`test_a_failed_db_recreation_starts_the_old_api_again`).
6. **Medium M3: step 8 recorded the release before the host-file comparison**, which could then fail the run. Fixed:
   the comparison first; its own failure reports `host_files: "unknown"` and the release is still recorded.
7. **Medium M4: commits on `main` could be left without an `images` run** (a pending run replaced in one concurrency
   group). Fixed: `images` on a push is grouped by commit. `ci.yml`'s cancel-in-progress on `main` stays (M0.1's); a
   cancelled commit is run again before deploying: ADR-077 Consequences and D-M4c.4b-4.
8. **Medium M5: I-12, `datetime.now` in `probe.py`.** Fixed: `es.clock.SYSTEM_CLOCK`. The clock lint scans `es/`
   only; `ops/vm/` is left as it is.
9. **Medium M6: the access token in a step's environment.** Recorded: ADR-077 decision 9 (short-lived, the step's
   only, piped to `docker login --password-stdin`).
10. **Low, fixed:** a malformed `applied.json` (TypeError) now fails step 3; the lock directory's creation fails as
    `deploy.failed`; step 1's HTTP, zip and JSON errors become `StepFailed(1)`; the stream reports status 0 until a
    status line arrives.
11. **Low, kept:**
    - the route's 405 for a method outside its seven (masked by Caddy's own 405);
    - check 2 on staging reads the leaf's issuer and does not verify the chain (staging's chain is not publicly
      trusted; on production the chain is verified);
    - step 7 cannot fail on a crashing worker.
12. **Tests that proved less than their names:** the load window was split. Release A answering after the db
    restart shows the old api was started again. The narrower [3, 4) window failed on a measured step 4 of 3.85 s,
    shorter than the old api's start, so the test asserts "A answers after the db restart" instead.

The reviewer found no command or argument injection: the inputs reach `ops/ci/deploy.py` only through `env` and are
matched before any call; the SSH command holds only matched values; the sudo rule has no wildcard.

## Evidence log

All local, on this branch's working tree. The test server is `make testdb ES_TEST_DB_PORT=55461`, a fresh one from
the pin. The machine's load average was about 60 to 70 throughout (other sessions).

- `make lint` (final, 2026-12-23T16:09Z): ruff check and format clean, mypy clean over 736 files, `tests.lint` clean
  with every rule (`cloud-credentials`, `config-readers`, `clock` and `public` among them). `shellcheck
  ops/vm/install.sh`: clean.
- `make pytest` (2026-12-23T15:45Z to 15:52Z, 4 workers): 5,879 passed, 4 skipped, 0 failed; the serial leg: 22
  passed. The sudo-rule test and the probe's canary case were added after it, and the final
  `pytest tests/unit tests/lint -n 6` ran them: 4,115 passed, 2 skipped.
- `make contract`: 455 passed; `shapes: ok`.
- `make canary`: the first run failed 2 of 16. The coverage rule found the new route's seven methods without a case
  (§11.5.2). After adding the case, 16 passed.
- `tests/db/test_migrate.py`: 19 passed (the two `pending` tests among them).
- Images rebuilt from the final tree (`docker build` of `Dockerfile` and `docker/db/Dockerfile`):
  `-m image tests/images/test_app_image.py tests/images/test_caddy_adapt.py`: 10 passed.
- `-m compose`, `ES_COMPOSE_LOG_DRIVER=local`, Docker Desktop:
  - `tests/images/test_deploy_compose.py`: 10 passed in 325 s, finished 2026-12-23T15:44:16Z. That was the ninth
    run; the first eight found the following.
  - **Product defect 1:** on a first release, the `api` took the address the proxy is pinned to (172.30.0.2) on
    `edge`, and the proxy then failed to start. Fixed with `ip_range: 172.30.0.128/25` in both Compose files
    (ADR-077 decision 6; `tests/unit/test_compose.py::test_networks`).
  - **Product defect 2:** `docker compose start api` after the db's recreation is refused ("api is missing dependency
    migrate", the one-shot's container is gone). Fixed with `docker start` of the stopped container.
  - **Test defects:**
    - importing `es.api.app` in the test's `sitecustomize` shadowed the lazy `es.api:app`;
    - two assertions were too strict: the reason text, and the step-4 window (§ Review 12);
    - one run started on half-patched code and was stopped.
  - **The machine pruned images mid-run** (es-app:ci and es-db:ci at 15:26:07Z). The test now keeps stopped holder
    containers and removes its images without `--force`.
  - `tests/images/test_prod_compose.py`: 4 passed (16:01Z). `tests/images/test_edge_compose.py`: 28 passed in 379 s
    (16:08Z). Both ran on the rebuilt images, after the proxy-mount and `ip_range` changes.
- Mutation pass in an `rsync` copy of the tree, eight mutations, each killed:
  - step 2 snapshotting on every release;
  - the old `api` not started again after a failed db recreation;
  - `applied.json` keeping six;
  - SIGTERM not handled (the test process died);
  - the probe accepting a non-Bearer scheme;
  - `deploy.yml` running off `main`;
  - the sudo rule widened to `ALL`;
  - `deploy/` back to 0700.
- Diff scan: no local path, personal address, key or token. The names are invented (`search.example.test`,
  `sa_<digits>`, project ids such as `es-test-project`). The public lint is clean.
- Not run here, by rule: `deploy.yml`, a push, `gcloud`, `pulumi` or anything on a VM (Q-77; D-M4c.4b-2).

## Evidence report

See `docs/build/pr/M4c.4b.md`, the PR body. It holds the deliverables, the decisions, the review and the
verification summary.

- **Verdicts:**
  - AC-1 to AC-7 are met.
  - AC-2, AC-4 and AC-6 are fixture-verified (the Compose test and the scratch-root install, locally); the rest are
    engineered.
  - CI's journald run of the Compose test is D-M4c.4b-1; the live release path is D-M4c.4b-2 (HUMAN-H18, M4c.10).
- **Size budget:** exceeded, not split (§ Gap table).
- **Deferrals:**
  - Closed: D-M4c.1-1 (its release-contents half; the row is DONE).
  - Opened: D-M4c.4b-1 (V, GATE-G3), D-M4c.4b-2 (V, HUMAN-H18 and M4c.10), D-M4c.4b-3 (H, M4c.5b), D-M4c.4b-4
    (H, M4c.6).
- **PR:** #76, base `main`. The chain tip it forks from, `build/m4c.4a-edge-proxy-certificates-host-firewall` @
  04e05c9, was merged to `main` (PR #75, as ae0c517) before this run started.
- **ci:** pass #76@489f2c7 (eval-replay 51378998900; images 51378998965; test 51378999011).
  - Read by `ci-boundary.sh --pr 76 --stack --no-wait` at 2026-12-23T16:30Z.
  - `test` took 10m43s, `images` 7m11s and `eval-replay` 3m32s. `images` ran on the pull request, so its new
    push steps were skipped; they run only on `main` (D-M4c.4b-2).
- **External state at the close:** expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a,M4c.3a,M4c.3b,M4c.4a)` under
  `ext:merge-in-order`. No image pushed, no workflow started, no VM touched.
- **Outcome:** done. next → M4c.5a.
- **Closed:** 2026-12-23T16:30:40Z
- **Validator:** `check-build-memory.sh . --staged` clean. `check-build-memory.sh .` reports one violation, `docs/build/LEDGER.md.drive-lock`: the drive loop's own lock directory, untracked. Its 58 warnings are earlier records' (requirement-index notes, ledger budgets).
