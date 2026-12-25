# Run ledger — M4c.9c (the deployer can reach the VM)

- **Spec:** `docs/tickets/67c_M4c.9c__the-deployer-can-reach-the-vm.md` (Part 09 §9.1 **Identities**, §9.9
  **Credentials** and `deploy.yml` steps 1–4; REQ-D1-19 and REQ-D1-17 cited)
- **Base:** chain tip `build/m4c.9b-release-push-finds-its-digest` @ 53cd0c0 (PR #82 merged to `main` as f6e165b; the
  chain tip carries docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.9c-the-deployer-can-reach-the-vm`, created 2026-12-25T20:13:27Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-25T20:13:27Z
- **Closed:** 2026-12-25T21:14:15Z
- **ci:** `ci: pass #83@d29e427 (test 51847046911; images 51847046868)`

## Boundary read before the start

- `ci: pass #82@279ca3a (images 51539877023; test 51539877193)` (`ci-boundary.sh --ticket M4c.9b --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.9b)` (the pre-authorized in-order operator
  merge, GATE DECISIONS `ext:merge-in-order`). origin/main @ f6e165b.
- `pauseRequested: false`; `blockedOn` empty. The ledger's `harness:` names this session (claude-code/claude-opus-5-5/
  headless): no switch.

## Gate status

The contract's gate block is the operator's pre-authorization of GATE DECISIONS 2026-12-24T04:17:36Z, already copied
into the contract. Here it covers only this fix's placement before HUMAN-H18 item 3. This run made no live act:
- no `gcloud` or `pulumi` call against the project, reads included;
- no IAM change, no key import, no SSH login to `es-vm`;
- no `workflow_dispatch` and no re-run;
- no merge, no H18 tick.

The allowed reads were made: `gcloud iam roles describe roles/<role>` for four predefined roles (no project named;
2026-12-25T20:17:19Z), and the local Cloud SDK's source, `gcloud version` → **Google Cloud SDK 594.0.1**.

## Deferrals read

`docs/tickets/DEFERRALS.md` read first. No `OPEN` row is unblocked by this ticket.
- D-M4c.4b-2 (the live release path, OPEN, owner HUMAN-H18 and M4c.10) is related and not closed: its live legs
  (federation, IAP, OS Login, sudo, the tag commands) are still unobserved.
- D-M4c.9b-1 was verified on `main` before this run (images run 51541759533, commit d170371).

## Requirements

Deliverable 1 (the transport): R1 no `gcloud compute ssh`; R2 the run key's life inside `Deployer.deploy`, run
directory from a keyword factory (0700), step-1 failure makes no key, keygen/import/parse failure is `StepFailed(2)`
before any `ssh`; R3 `ssh-keygen -t ed25519 -N "" -q -C es-deploy -f <dir>/key`, the private key only after `-f`/`-i`;
R4 the import argv (`--key-file <dir>/key.pub --ttl 150m --account es-deployer@<project>… --project --format json`),
the TTL a named constant equal to `timeout-minutes`, the import's log line; R5 the login name from
`loginProfile.posixAccounts` (one primary, or the only entry; `sa_[0-9]{1,30}`), never logged; R6 every login's ssh
options and ProxyCommand, `<login>@es-vm -- <command>`, one `known_hosts` in the run directory, no `-t`; R7 removal in
`finally` (warning on failure, exit code kept), then the directory removed; R8 a non-JSON step-2 answer fails step 2;
R9 the SDK version line before step 1; R10 nothing else changes; R11 no literal `es-deployer@….iam.gserviceaccount.com`.
Deliverable 2: R12 the audit table (PR body, run ledger, ADR). Deliverable 3: R13 conversion commit first; R14 stateful
fakes; R15 the fakes answer `gcloud compute ssh` with the live refusal; R16 argv pins; R17 refusals; R18 cleanup; R19
the permission model under Pulumi mocks; R20 `test_ci_and_deployer_grants` unedited; R21 mutation checks. Deliverable 4:
R22 ADR-084, amending ADR-077 decision 10 and its IAP/OS Login Consequences line by addition; `adr-index.sh docs/adr`.

## Acceptance criteria

AC-1 … AC-8 and the universal phase-gate AC, as the contract states them (gap table below).

## Plan

1. `tests/support/oslogin.py`: one stateful fake of `ssh-keygen`, the OS Login profile (`ssh-keys add` / `remove`),
   an IAP SSH login, and the old `gcloud compute ssh` refused as run 51837972478 was. Both fakes delegate to it.
2. Conversion commit: `test_ci_deploy.py`'s `Fake` and the Compose test's `LocalDeployer.fake` lose their
   `gcloud compute ssh` branch; the step-1 "no call" pins name the version read; every remote-command assertion kept.
3. `ops/ci/deploy.py`: `KEY_TTL_MINUTES`, `LOGIN`, `login_name`, `open_login` / `close_login`, the new `ssh`, the
   JSON guard in `running`, the version line; `deploy` wraps steps 2–4 in the run directory and the `finally`.
4. New unit tests (pins, refusals, cleanup, TTL vs workflow) and `tests/unit/test_infra_deployer_access.py` (the
   permission model over the program under mocks).
5. Mutation checks; ADR-084; `deploy.yml`'s header comment; the audit; DEFERRALS D-M4c.9c-1.

## Test matrix

| AC | tests |
|---|---|
| AC-1 | the converted step 2–3 tests; `test_no_argv_the_script_runs_starts_with_gcloud_compute_ssh` (four paths); `test_the_fakes_answer_the_old_login_as_run_51837972478_was_answered` |
| AC-2 | `test_the_run_key_is_made_imported_with_the_job_s_ttl_and_removed_in_that_order`, `test_every_login_is_plain_ssh_through_iap_with_the_run_key_and_the_imported_name`, `test_the_login_name_is_the_one_the_import_answered`, `test_the_proxy_command_holds_no_shell_metacharacter`, `test_the_key_ttl_is_the_job_s_timeout`, `test_the_import_and_the_sdk_version_are_logged_without_an_account_project_or_login` |
| AC-3 | `test_a_bad_or_failed_import_fails_step_2_before_any_login_and_leaves_no_key` (10 cases), `test_a_step_2_read_that_is_not_applied_json_fails_step_2_and_removes_the_key` (4), `test_the_run_key_is_removed_after_success_and_after_a_failure_at_step_2_3_or_4` (4), `test_a_step_1_failure_makes_no_key_no_import_and_no_removal`, `test_a_key_the_run_could_not_remove_still_expires_with_the_job`, `test_a_failed_removal_keeps_a_failed_run_s_exit_code`, `test_a_login_the_guest_refuses_fails_step_2_without_naming_the_login`, `test_the_runner_elides_the_login_from_what_it_echoes_and_raises`, `test_the_run_directory_is_private_by_default` |
| AC-4 | `tests/unit/test_infra_deployer_access.py` (8), plus the mutation runs in § Evidence log |
| AC-5 | `test_ci_and_deployer_grants` unedited (`git diff 53cd0c0 -- tests/unit/test_infra_iam.py ops/infra` empty) |
| AC-6 | § Audit here, ADR-084's short table, the PR body |
| AC-7 | `make pytest`, the Compose module, `make lint`, the PR's checks |
| AC-8 | D-M4c.9c-1 (live, after landing) |

## Progress

- 2026-12-25T20:17Z — orient, boundary read, contract and anchors read, SDK 594.0.1 source re-read; baseline focused
  suites green (133 passed: `test_ci_deploy.py`, `test_infra_iam.py`, `test_workflows.py`).
- 2026-12-25T20:20Z — conversion commit 89b13a6 (both fakes off `gcloud compute ssh`, onto `tests/support/oslogin.py`;
  step-1 "no call" pins name `gcloud version`); then `deploy.py`'s transport, the new unit tests and the permission
  model; unit 89 + model 8 green.
- 2026-12-25T20:24Z — mutation pass on an rsync copy (eleven mutations; § Evidence log).
- 2026-12-25T20:30:56Z — Compose module green (10 passed, 339.58 s) on images built from the tree.
- 2026-12-25T20:31:20Z — D-M4c.9c-1 appended; ADR-084 written, `adr-index.sh docs/adr` run; fresh-context review
  dispatched; `make pytest` started on a fresh `es-testdb-55481`.

## Audit (deliverable 2)

Every cloud call on the deploy and rollback paths, against `es-deployer@`'s grants (`ops/infra/es_infra/iam.py`
205–230). Sources: the Cloud SDK **594.0.1** source (`gcloud version` on the build machine, read 2026-12-25); the
predefined roles as `gcloud iam roles describe` printed them on 2026-12-25T20:17:19Z (no project named); the failed
run 51837972478. Line numbers are `ops/ci/deploy.py` at this PR's head unless named.

| # | file:line | the call | needs (permission @ scope) | grant | verdict |
|---|---|---|---|---|---|
| 1 | deploy.py:172 | step 1 *deploy*: GitHub's API (runs of `ci.yml` and `images.yml`, the `release` artifact) | job token, `actions: read` | `deploy.yml`:47 | sound: passed live in run 51837972478 |
| 2 | deploy.py:160 | `gcloud version` | none (local) | — | sound (local; the version line) |
| 3 | deploy.py:199 | step 1 *rollback*: `gcloud artifacts docker images describe <repo>:applied-<sha> --format=value(image_summary.digest)` | `artifactregistry.repositories.get`, `.tags.get`, `.versions.get` @ repository `es`; the Service Usage read of Container Analysis is denied and caught | `roles/artifactregistry.reader` @ `es` (iam.py:215) | sound by source (`docker_util.DescribeDockerImage`, `DockerUrlToVersion`; `containeranalysis_util.GetImageSummaryMetadata` catches `GetServicePermissionDeniedException`; no `--show-*`, so no occurrence call); live-unverified, D-M4c.4b-2 |
| 4 | deploy.py:216 | `ssh-keygen -t ed25519 -N "" -q -C es-deploy -f <dir>/key` | none (local) | — | sound (local) |
| 5 | deploy.py:223 | `gcloud compute os-login ssh-keys add --key-file <dir>/key.pub --ttl 150m --account es-deployer@<project>… --project <project> --format json`: the OS Login user | the user is `core/account` (`add.py` `Run`); the federation step sets none | `--account` | **fixed**: `--account` given; the fake refuses an import without it (`test_the_run_key_is_made_imported_with_the_job_s_ttl_and_removed_in_that_order`, mutation 3) |
| 6 | deploy.py:223 | the same import: OS Login's `ImportSshPublicKey` on `users/es-deployer@…` with `projectId` from `--project` (`client.OsloginClient`, `core/project`) | the caller's own profile; no IAM permission the SDK names | `roles/compute.osLogin` @ `es-vm` only | **listed**: whether the API accepts `projectId` for an account whose OS Login role is on the instance only is shown only live: D-M4c.9c-1 (AC-8) |
| 7 | deploy.py:254 | every login's ProxyCommand: `gcloud compute start-iap-tunnel es-vm 22 --listen-on-stdin --zone=<zone> --project=<project> --verbosity=warning` | `iap.tunnelInstances.accessViaIAP` @ `es-vm`; the firewall rule from `35.235.240.0/20`; no Compute call before connecting (with `--zone`, `_GetTargetArgs` sets `fetch_instance_after_connect_error`); after a connect error only `compute.instances.get` @ `es-vm` | `roles/iap.tunnelResourceAccessor` @ `es-vm` (iam.py:219); `es-allow-iap-22` (network.py:50); `roles/compute.osLogin` @ `es-vm` (iam.py:223) | sound by grant and source (`start_iap_tunnel.py`, `googlecloudsdk/command_lib/util/ssh/ssh.py` `_BuildIapTunnelProxyCommandArgs` gives `start-iap-tunnel` the same subcommand and flags (it runs gcloud through its Python and passes `%p` for the port)) |
| 8 | deploy.py:254 | the guest's OS Login check of each login (sshd's key lookup, PAM) | `compute.instances.osLogin` @ `es-vm`; `iam.serviceAccounts.actAs` @ `es-vm-sa` (the VM runs as it) | `roles/compute.osLogin` @ `es-vm`; `roles/iam.serviceAccountUser` @ `es-vm-sa` (iam.py:227) | sound by grant (role descriptions); live-unverified, D-M4c.9c-1 |
| 9 | es-edge.nft:36 | the guest's metadata rule: the `out` chain drops metadata-server traffic from any socket not owned by root | sshd's `AuthorizedKeysCommand`, the PAM check and `sudo` run as root; a lookup from the login user's own processes is dropped (may stall to its timeout) | — | **listed**: live-unverified (D-M4c.9c-1); the old transport had the same exposure |
| 10 | deploy.py:269 | step 2's read, `cat /var/lib/es/deploy/applied.json` without `sudo` | file modes | install.sh:176 (`/var/lib/es` 0711), :181 (`deploy/` 0755); ADR-077 decision 3 (the file 0644) | sound. Its non-JSON answer is **fixed** (step 2's failure, never a traceback): `test_a_step_2_read_that_is_not_applied_json_fails_step_2_and_removes_the_key` |
| 11 | deploy.py:296 | `gcloud compute snapshots describe predeploy-<sha> --project` | `compute.snapshots.get` @ snapshot | `esDeployerSnapshots` @ project, its condition admits every non-disk resource (iam.py:29, :207) | sound by source (`snapshots/describe.py`, `ComputeSnapshotsGetRequest`); the condition's live evaluation is D-M4c.4b-2's |
| 12 | deploy.py:299 | `gcloud compute disks snapshot es-data --zone --project --snapshot-names predeploy-<sha>` | `compute.disks.createSnapshot` @ disk `es-data`, `compute.snapshots.create`, `compute.snapshots.get`, `compute.zoneOperations.get` (the four `disks/snapshot.py`'s help names) | `esDeployerSnapshots` @ project under `resource.type != Disk \|\| name endsWith /disks/es-data` | sound by source; whether IAM evaluates the condition as written for the snapshot and the operation is live-unverified: **listed**, D-M4c.4b-2 |
| 13 | deploy.py:254, :308 | step 3: `sudo /opt/es/host/bin/es-deploy <app> <db> <sha>` over the second login | the sudo rule for `/etc/es/deployer`'s name, NOPASSWD, no terminal | install.sh:88–101 | sound given HUMAN-H18 item 2 wrote the file and re-ran `install.sh` (AC-8's precondition); that the name equals the import's POSIX username is shown only live: **listed**, D-M4c.9c-1 |
| 14 | es_host/deploy.py:395, :398, :409 | `es-deploy`'s own calls: the project id and a token from the metadata server, `docker login`, the pulls from `es` | as root, with `es-vm@`; none uses `es-deployer@`'s credential | `roles/artifactregistry.reader` @ `es` for `es-vm-sa` (iam.py:173) | sound by grant; live at M4c.10 (D-M4c.4b-2) |
| 15 | deploy.py:332 | step 4: `gcloud artifacts docker tags add <repo>@<digest> <repo>:applied-<sha>` | `artifactregistry.repositories.get`, `.tags.get`, `.tags.create`, and `.tags.delete` when the tag exists @ `es` | reader + `esDeployerTags` @ `es` (iam.py:34, :215) | sound by source (`AddDockerTag`); live-unverified, D-M4c.4b-2 (AC-8 does not reach step 4 while the api is down) |
| 16 | deploy.py:336 | step 4: `gcloud artifacts docker tags list <repo> --format=json` | `artifactregistry.repositories.get`, `.tags.list` @ `es` | reader + `esDeployerTags` | sound by source (`ListDockerTags`); live-unverified, D-M4c.4b-2 |
| 17 | deploy.py:341 | step 4: `gcloud artifacts docker tags delete <repo>:applied-<sha> --quiet` | `artifactregistry.repositories.get`, `.tags.delete` @ `es` | reader + `esDeployerTags` | sound by source (`DeleteDockerTag`); live-unverified, D-M4c.4b-2 |
| 18 | deploy.py:238 | `gcloud compute os-login ssh-keys remove --key-file <dir>/key.pub --account … --project …` | `GetLoginProfile`, then `DeleteSshPublicKey` on the caller's own profile (`remove.py`) | — | **listed**: live-unverified (D-M4c.9c-1); a failure warns once and keeps the exit code; the TTL bounds a key left behind |
| 19 | deploy.py:254 | a dropped session, no terminal before or after: whether `es-deploy` sees SIGHUP (ADR-077 decision 4) | — | — | **listed**: unchanged by this ticket, live-unverified (D-M4c.4b-2) |
| 20 | deploy.py:254 | host keys: trust on first use, pinned within the run (`accept-new`, one `known_hosts` in the run directory) | pinning from guest attributes would need `enable-guest-attributes` and `compute.instances.getGuestAttributes` | none | **listed**: out of scope; `gcloud compute ssh` did no better here (no guest attributes, so it used `StrictHostKeyChecking=no`) |
| 21 | (old) deploy.py:149 | `gcloud compute ssh es-vm --tunnel-through-iap --command …` | `compute.instances.get` @ `es-vm`, then `compute.projects.get` @ project (`surface/compute/ssh.py` `Run`: `GetInstance`, `GetProject`), then a crash in `GetOsloginState`'s certificate branch (`IsThirdPartyUser()` true for the federated credential, `quote(None)` on the unset account) | `compute.projects.get` only in `roles/compute.osLogin` @ `es-vm`, which does not reach the project | **fixed**: replaced by rows 4–8, 13, 18; `test_the_old_login_is_not_permitted_because_the_instance_binding_does_not_reach_the_project`, the fakes' live refusal, mutation 1 |
| 22 | deploy.py:254, :381 | OpenSSH's own refusal names the user (`<user>@es-vm: Permission denied (publickey).`) on standard error, which `system_run` copied to the public job log and into `CommandFailed` | — | — | **fixed** (found by the fresh-context review): `SystemRun` elides the hidden login from its echo, its message and its output, and `Deployer.ssh` from a failure's message and output; `test_the_runner_elides_the_login_from_what_it_echoes_and_raises`, `test_a_login_the_guest_refuses_fails_step_2_without_naming_the_login` |

Not on this path: the operator's own `gcloud compute ssh` in `ops/runbook/README.md` and RB-5 runs as the operator's
account, which reads the project.

## Evidence log

- **SDK re-read (Cloud SDK 594.0.1, 2026-12-25).** `surface/compute/ssh.py` `Run`: `GetInstance` (349), `GetProject`
  (350), then `ssh.GetOsloginState` (400); `--plain` is checked only after both reads. `command_lib/util/ssh/ssh.py`
  `GetOsloginState`: `third_party_user = IsThirdPartyUser()` → the certificate branch, `quote(user_email, …)` with
  `user_email` from `core/account`; `IsThirdPartyUser` true for `EXTERNAL_ACCOUNT*`. `surface/compute/os_login/
  ssh_keys/add.py`: user = `impersonate_service_account or core/account`, `ImportSshPublicKey(user, key,
  expiration_time)`; `api_lib/oslogin/client.py`: `projectId=self.project` from `core/project`. `remove.py`:
  `GetKeyDictionaryFromProfile` (`GetLoginProfile(user)`), then `DeleteSshPublicKey`, else `OsloginKeyNotFoundError`.
  `command_lib/oslogin/flags.py` `AddTtlFlag`: "A value of 0 will result in no expiration time". `surface/compute/
  start_iap_tunnel.py`: GA `fetch_instance_after_connect_error = True`; `_GetTargetArgs` with `--zone` creates the
  target without `_FetchInstance`. `core/credentials/store.py` `_Load`: with `auth/credential_file_override` set the
  credential comes from the file and the account is not consulted. `command_lib/artifacts/docker_util.py`
  (`DescribeDockerImage`, `DockerUrlToVersion`, `AddDockerTag`, `ListDockerTags`, `DeleteDockerTag`) and
  `containeranalysis_util.py` (`GetImageSummaryMetadata` catches `GetServicePermissionDeniedException`;
  `GetContainerAnalysisMetadata` returns early without a `--show-*` flag). `surface/compute/disks/snapshot.py`'s help:
  `compute.disks.createSnapshot`, `compute.snapshots.create`, `compute.snapshots.get`, `compute.zoneOperations.get`.
  `surface/compute/snapshots/describe.py`: `ComputeSnapshotsGetRequest`.
- **Roles (`gcloud iam roles describe`, 2026-12-25T20:17:19Z, no project named).** `roles/compute.osLogin` ⊇
  {`compute.instances.get`, `compute.instances.osLogin`, `compute.projects.get`}; `roles/iap.tunnelResourceAccessor` ⊇
  {`iap.tunnelDestGroups.accessViaIAP`, `iap.tunnelInstances.accessViaIAP`}; `roles/iam.serviceAccountUser` ⊇
  {`iam.serviceAccounts.actAs`}; `roles/artifactregistry.reader` ⊇ {`repositories.get`, `tags.get`, `tags.list`,
  `versions.get`}.
- **Baseline** (53cd0c0): `test_ci_deploy.py`, `test_infra_iam.py`, `test_workflows.py` — 133 passed.
- **Conversion commit 89b13a6 alone** against the old script: `test_ci_deploy.py` 39 failed, 18 passed (the converted
  fakes refuse `gcloud compute ssh`; `Deployer` had no `run_directory`), as a conversion-first commit should.
- **Mutations** (an rsync copy of the tree, the worktree's interpreter; `test_ci_deploy.py` +
  `test_infra_deployer_access.py`, 104 tests, after the review's fixes). Each fails a test besides the converted pins:

  | mutation | failed | a test besides the converted pins that fails |
  |---|---|---|
  | 1 `gcloud compute ssh` restored in `ssh()` | 39 | `test_every_command_on_the_path_is_permitted_to_es_deployer` (the model names `('compute.projects.get', 'project')` for `gcloud compute ssh es-vm`), `test_the_paths_cover_every_row_but_the_old_login`, every end-to-end deploy test (`test_a_success_tags_both_images_applied_by_digest`, …) |
  | 2a `--ttl` dropped | 2 | `test_a_key_the_run_could_not_remove_still_expires_with_the_job` |
  | 2b `--ttl 0` | 2 | `test_a_key_the_run_could_not_remove_still_expires_with_the_job` |
  | 3 `--account` dropped | 48 | the end-to-end tests (the fake refuses an import without the account) |
  | 4 `--key-file` the private key | 50 | the end-to-end tests (the fake's I-8 assertion) |
  | 5a the `finally` removal dropped | 23 | `test_the_run_key_is_removed_after_success_and_after_a_failure_at_step_2_3_or_4`, `test_a_bad_or_failed_import_…` |
  | 5b the removal moved before step 3 | 35 | the end-to-end tests (step 3's login refused: key removed) |
  | 6a the `sa_` check dropped | 3 | `test_a_bad_or_failed_import_fails_step_2_before_any_login_and_leaves_no_key[not sa_ / sa_ with more / too long]` |
  | 6b a hard-coded login name | 38 | the end-to-end tests (the guest refuses another user) |
  | 7 `-i` another key | 38 | the end-to-end tests (the guest refuses a key not imported) |
  | 8 `UserKnownHostsFile` dropped | 1 | the argv pin only, as the contract expects |

  The Compose half of mutation 1, in the worktree (restored with `cp` and `__pycache__` cleared after): `-m compose
  tests/images/test_deploy_compose.py -k first_release` → 1 failed; the run logged step 1 and the import line, then
  step 2 ended on the fake's live refusal, so `es-deploy` never ran (no event). `cmp` confirmed the restore.
- **Compose module, first run** (images built from the tree, 2026-12-25T20:25Z): 10 passed in 339.58 s.
- **`make pytest`, first run** (fresh `es-testdb-55481`, before the review's fixes): 6220 passed, 4 skipped in
  431.60 s; serial leg 22 passed.
- **`make lint`**: clean (ruff, format, mypy 769 files, the lint harness with `public`). One `public` hit on the fake's
  PEM-shaped private key text was fixed by writing a non-PEM marker.
- **Fresh-context review** (a sub-agent given the contract, the diff and this ledger only): 0 blockers, 4 should-fix,
  8 nits. Applied: the login name elided from OpenSSH's refusal in the job log (`SystemRun`, `Deployer.ssh`; audit row
  22); an absent `posixAccounts` reads as empty (gcloud's JSON leaves out an empty repeated field); ADR-084's audit as
  a table; this ledger's test names; the removal warning's wording; `OSError`/`SubprocessError` caught at the key's
  make, import and removal and at the version read; `Deployer.__post_init__` refuses a project or zone outside the
  patterns; a test with another login name; the fake's refusal test on its own; the model collects a failed run's
  argvs so it names the unmet need; every grant's condition checked up front; the ProxyCommand's source named
  exactly. Not applied: nit 13 (the reviewer's own "nothing to change").

## Gap table

Re-read of the contract in full after the review's fixes; the requirement list above re-derived and diffed (no drift).

| item (contract) | required | achieved | status | evidence |
|---|---|---|---|---|
| R1 no `gcloud compute ssh` | engineered | engineered | met | `deploy.py` `ssh` (254); `test_no_argv_the_script_runs_starts_with_gcloud_compute_ssh` |
| R2 key's life in `Deployer.deploy`; keyword factory, 0700; step-1 failure no key; keygen/import/parse failure is `StepFailed(2)` before any `ssh` | engineered | engineered | met | `deploy` / `on_the_vm` / `open_login`; `_run_directory`; `test_the_run_directory_is_private_by_default`, `test_a_step_1_failure_…`, `test_a_bad_or_failed_import_…` (keygen, import, non-JSON answer cases), `test_the_existing_positional_construction_still_works` |
| R3 `ssh-keygen` argv; private key only after `-f`/`-i`, content never | engineered | engineered | met | `test_the_run_key_is_made_…` (the `private` path check and the content check) |
| R4 the import argv; TTL constant = `timeout-minutes`; the log line | engineered | engineered | met | `KEY_TTL_MINUTES`; `test_the_key_ttl_is_the_job_s_timeout`; the log-line test |
| R5 the login name: one primary or the only entry, `sa_[0-9]{1,30}`, never logged | engineered | engineered | met | `login_name`; refusal cases; `test_the_login_name_is_the_one_the_import_answered`; `SystemRun` elision tests |
| R6 every login's options and ProxyCommand; one `known_hosts`; no `-t`; ProxyCommand without metacharacters | engineered | engineered | met | `test_every_login_is_plain_ssh_through_iap_…`, `test_the_proxy_command_holds_no_shell_metacharacter`, `test_a_deployer_refuses_a_project_or_zone_…` |
| R7 removal in `finally`; one warning, exit code kept; directory removed | engineered | engineered | met | `close_login`; `test_the_run_key_is_removed_after_…` (4), the two failed-removal tests |
| R8 a non-JSON step-2 read fails step 2 | engineered | engineered | met | `running`; `test_a_step_2_read_that_is_not_applied_json_…` (4) |
| R9 the SDK version line before step 1, no project | engineered | engineered | met | `sdk_version`; the log-line test pins standard error exactly |
| R10 nothing else changes | engineered | engineered | met | diff: step 1, the snapshot and tag argvs, the remote commands, exit codes and `deploy.done` unchanged (their tests unedited but for the conversion); `deploy.yml` header comment only (`test_workflows.py` green) |
| R11 no literal `es-deployer@….iam.gserviceaccount.com` | engineered | engineered | met | addresses built by concatenation; `make lint` `public` clean |
| R12 the audit table (PR body, ledger, ADR) | engineered | engineered | met | § Audit (22 rows); ADR-084's short table; `docs/build/pr/M4c.9c.md` |
| R13 conversion first, own commit, nothing relaxed | engineered | engineered | met | 89b13a6 |
| R14 stateful fakes | engineered | engineered | met | `tests/support/oslogin.py` (keygen writes a pair; add records and answers a profile; ssh checks key, user, ProxyCommand; remove of an absent key raises); `Fake.fail` word-prefix |
| R15 the fakes answer `gcloud compute ssh` with the live refusal | engineered | engineered | met | `OsLogin.run`; `test_the_fakes_answer_the_old_login_…`; the Compose half of mutation 1 |
| R16–R18 argv pins, refusals, cleanup | engineered | engineered | met | AC-2, AC-3 rows of the test matrix |
| R19 the permission model (four paths; table with sources; symbolic resources; scope; conditions; predefined subsets dated; under the mocks) | engineered | engineered | met | `tests/unit/test_infra_deployer_access.py` |
| R20 `test_ci_and_deployer_grants` unedited | engineered | engineered | met | `git diff 53cd0c0 -- tests/unit/test_infra_iam.py ops/infra` empty |
| R21 mutation checks | engineered | engineered | met | § Evidence log (ten caught besides the converted pins; `UserKnownHostsFile` by the pin, as expected) |
| R22 ADR-084; `adr-index.sh docs/adr` | engineered | engineered | met | `docs/adr/ADR-084-…md`; `docs/adr/README.md` regenerated |
| AC-8 live read | live-executed | engineered | met-engineered(D-M4c.9c-1) | DEFERRALS D-M4c.9c-1 (owner: the orchestrator at H18 item 3) |
| Out of scope: no IAM/metadata/firewall/API/Pulumi change, no spec amendment, `es-deploy`/`install.sh`/sudo rule/`release.py`/`images.yml`/runbook untouched, no guest-attribute pinning, no `deploy.yml` start | — | — | met | `git diff --stat 53cd0c0`: only `ops/ci/deploy.py`, `deploy.yml`'s header, tests, records |
| I-5 no network in tests | — | — | met | fakes only; the elision test runs a local `sh` |
| I-8 no secret | — | — | met | the private key only in the run directory; the fake asserts it is never uploaded |
| K13 no project id, number, registry host, live address or login name committed | — | — | met | quoted errors elide `projects/…`; `public` lint clean |
| Size budget 550 lines | — | ~960 (code + tests) | deviation, recorded | tests dominate (fake, model, refusal matrix); one seam, no context overflow, not split |
| Operating clauses: BM-CLOCK-01, BM-CI-01, BM-STATUS-01, BM-GATE-05…09, BM-PROD-01, BM-TEST-01, BM-HARNESS-01, BM-HIST-01, BM-DIGEST-01; no merge, no `deploy.yml`, no paid call, Network, Privacy, Public safety | — | — | met | dates from `date -u`; CI read at close; layers stated; gate words copied verbatim in the contract; no production act; no living-record pin; harness in the header; records appended only; digest at the orchestrator's boundary |

- **Compose module, second run** at the final code (2026-12-25, after the review's fixes): 10 passed in 358.73 s.
- **`make pytest`, second run** at the final code (`es-testdb-55481`): 6227 passed, 4 skipped in 548.11 s. The serial
  leg failed once on `tests/pipeline/test_poller.py::test_the_ccnews_list_job_runs_hourly_at_twenty_past_on_the_scheduler`
  (`assert (None is not None)`) at load average 56, a known load flake of that leg (ADR-050), in a file this ticket does
  not touch; the leg then passed 22/22 three times on its own against the same server.
- **`make lint`** at the final code: clean.
- **Validator:** `check-build-memory.sh .` → one violation, `docs/build/LEDGER.md.drive-lock` (the external loop's own
  lock directory, untracked; not a record of this run), 64 warnings (`reqindex` cited-id notes and older items).

## Evidence report

- **PR:** https://github.com/SteveVitali/episteme-search/pull/83 (base `main`). Commits: 89b13a6 (the conversion,
  test-only), 4a53eb1 (the transport, the tests, the permission model, ADR-084), d29e427 (this run ledger, the PR body,
  D-M4c.9c-1).
- **AC table:** § Gap table. AC-1 to AC-7 are met at their layer (engineered; AC-7's CI half by the PR's checks
  below). AC-8 is met-engineered(D-M4c.9c-1).
- **Gap analysis:** a fresh-context review found 0 blockers, 4 should-fix and 8 nits; all should-fix and 7 nits were
  applied (§ Evidence log). The one that mattered: OpenSSH's refusal names the login, and the runner would have copied
  it to the public job log (audit row 22, now elided).
- **Verification:**
  - unit: 104 tests in the two files (180 with `test_workflows.py` and `test_infra_iam.py`); ten mutations caught
    besides the converted pins, the Compose half of mutation 1 too;
  - Compose module: 10 passed at the final code (358.73 s);
  - `make pytest`: 6227 passed, 4 skipped; serial leg 22/22 on rerun (one known load flake in `test_poller.py`);
  - `make lint`: clean;
  - not run: `contract`, `canary` and `eval-replay` (none touches `ops/ci/deploy.py`), and `deploy.yml` itself
    (D-M4c.9c-1).
- **Deviations:** none from the contract's design. Over the size budget (≈960 changed lines of code and tests against
  550; tests dominate), recorded, not split. Additions from the review: `SystemRun`'s elision and
  `Deployer.__post_init__`'s pattern check (ADR-084 decision 1).
- **ci:** `ci: pass #83@d29e427 (test 51847046911; images 51847046868)`. No PR check runs `deploy.yml`, so this is not
  evidence for AC-8.
- **Validators at close:** `check-build-memory.sh . --staged` and `check-build-memory.sh .` below; the latter's only
  violation is the external loop's untracked `docs/build/LEDGER.md.drive-lock`.
