# M4c.9c: the deployer reaches es-vm with its own short-lived OS Login key

Implements `docs/tickets/67c_M4c.9c__the-deployer-can-reach-the-vm.md` (a run-time insert after M4c.9b). Spec: Part 09
§9.1 **Identities** (the `es-deployer@` row), §9.9 **Credentials** and `deploy.yml` steps 2–3, unchanged. Decision
record: ADR-084, which amends ADR-077 decision 10 and its IAP and OS Login Consequences line by addition.

Base: `main` (PR #82 merged as f6e165b). The branch also carries the chain tip's docs-only commits after that merge
(d170371, 53cd0c0: D-M4c.9b-1 verified, the M4c.9c insert).

- **Requirement ids:** none owned. Cited: REQ-D1-19 (the release path) and REQ-D1-17 (no service-account key
  anywhere: the run's key is an SSH key in the account's own OS Login profile, with a 150-minute expiry, removed at
  the end).
- **DEFERRALS:** opened D-M4c.9c-1 (V: the first `deploy.yml` of action `deploy` on `main` after this lands gets past
  step 2; owner the orchestrator at HUMAN-H18 item 3); closed none; D-M4c.4b-2 stays OPEN.
- **Production:** none. No IAM change, no `pulumi up`, no key import, no SSH login, no workflow start or re-run, no
  merge. After landing, each `deploy.yml` run adds one key with a 150-minute expiry to `es-deployer@`'s own OS Login
  profile and removes it at the end: the workflow's own act, made by whoever dispatches it.

## Summary

`deploy.yml` run 51837972478 (`main` @ f6e165b, 2026-12-25) failed at step 2: `gcloud compute ssh es-vm
--tunnel-through-iap` as `es-deployer@` → "Required 'compute.projects.get' permission for 'projects/…'". `gcloud
compute ssh` reads the instance, then the project, before OS Login; `es-deployer@`'s `roles/compute.osLogin` is bound
on the instance only, so the project read is denied. Adding the permission would only move the failure one call later:
for a federated credential, gcloud's certificate branch crashes on the unset account (Cloud SDK 594.0.1).

So the script owns the transport. Each run makes an ed25519 key in a 0700 run directory, imports its public half with
`gcloud compute os-login ssh-keys add --ttl 150m --account es-deployer@<project>… --project <project>` (the TTL equals
the job's `timeout-minutes`; a test reads the workflow), takes the login name from the import's primary POSIX account
(`sa_<digits>`, never logged), and logs in with plain `ssh` through a `gcloud compute start-iap-tunnel …
--listen-on-stdin` ProxyCommand for step 2's `applied.json` read and step 3's `sudo es-deploy`. In `finally` it
removes the key, after success and after a failure at step 2, 3 or 4. A step-1 failure makes no key. Step 2's read now
fails cleanly on an answer that is not JSON. The script logs the runner's Cloud SDK version before step 1. Nothing
else changes: step 1, the snapshot and tag argvs, the remote commands, `es-deploy`, the sudo rule, the workflow (but
its header comment), the exit codes.

The fakes hid the failure because they answered `gcloud compute ssh` with no model of it. Both fakes now share
`tests/support/oslogin.py`, which models the key's state: a login needs the imported, unremoved key, the imported name
and a ProxyCommand, and `gcloud compute ssh` raises the live refusal. `tests/unit/test_infra_deployer_access.py`
checks every command on four deploy and rollback paths against `es-deployer@`'s bindings in the Pulumi program under
mocks, scope and condition included. Restoring the old call fails that model with `compute.projects.get` on
`project`.

## Acceptance criteria → evidence

| AC | layer | status | evidence |
|---|---|---|---|
| AC-1 no `gcloud compute ssh`; converted step 2–3 tests keep every remote-command assertion | engineered | met | conversion commit 89b13a6; `test_no_argv_the_script_runs_starts_with_gcloud_compute_ssh` (4 paths); the remote-command pins in `test_a_deploy_reads_release_json_…` and the fakes' `remote` |
| AC-2 argv pins: TTL = `timeout-minutes`, `--account`, the imported name, one `known_hosts`, the exact ProxyCommand | engineered | met | `test_the_run_key_is_made_imported_with_the_job_s_ttl_and_removed_in_that_order`, `test_every_login_is_plain_ssh_through_iap_…`, `test_the_login_name_is_the_one_the_import_answered`, `test_the_key_ttl_is_the_job_s_timeout`, `test_the_proxy_command_holds_no_shell_metacharacter`, the log-line test |
| AC-3 refusals and cleanup | engineered | met | `test_a_bad_or_failed_import_…` (10), `test_a_step_2_read_that_is_not_applied_json_…` (4), `test_the_run_key_is_removed_after_success_and_after_a_failure_at_step_2_3_or_4` (4), `test_a_step_1_failure_makes_no_key_…`, the two failed-removal tests |
| AC-4 the permission model; mutations | engineered | met | `test_infra_deployer_access.py` (8); ten mutations caught by tests besides the converted pins, the Compose half of mutation 1 too (run ledger § Evidence log) |
| AC-5 `test_ci_and_deployer_grants` unchanged and green; no binding added | engineered | met | `git diff 53cd0c0 -- tests/unit/test_infra_iam.py ops/infra` is empty; the test passes |
| AC-6 the audit table, one row per call | engineered | met | below; `docs/build/runs/M4c.9c.md` § Audit; ADR-084 § The audit, in short |
| AC-7 `make pytest`, the Compose module, `make lint`, the PR's checks | engineered, CI | met locally; CI in the close commit's `ci:` line | § Verification |
| AC-8 the live read | live-executed | met-engineered(D-M4c.9c-1) | deferred: tickets never merge and no PR check runs `deploy.yml` |

## Audit of every cloud call on the deploy and rollback paths (deliverable 2)

Sources: Cloud SDK **594.0.1** (read 2026-12-25); the predefined roles as `gcloud iam roles describe` printed them on
2026-12-25 (no project named); run 51837972478. Line numbers are `ops/ci/deploy.py` at this PR's head unless named.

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

## Design decisions

- Option (b), keep IAM and own the transport; option (a) refused (it needs a grant, a spec erratum and a `pulumi
  up`, and then crashes one call later). ADR-084 weighs both against the SDK source.
- The key's whole life is inside `Deployer.deploy`, with the run directory from a keyword factory, so the Compose
  test's `LocalDeployer` exercises it. Existing positional constructions of `Deployer` still work.
- The login name is elided as `<login>` from everything the runner echoes or raises, because OpenSSH's refusal names
  the user (found by the fresh-context review).
- The run went over the ticket's 550-line size budget: about 960 changed lines of code and tests, most of it tests
  (the stateful fake, the permission model and the refusal matrix). The work stayed one seam, so it was not split.

## Verification

- Unit: `tests/unit/test_ci_deploy.py` and `tests/unit/test_infra_deployer_access.py` (104 tests), with
  `test_workflows.py` and `test_infra_iam.py`, 180 passed.
- Mutations: ten caught by tests besides the converted pins (the permission model names `compute.projects.get` @
  `project` when the old call is restored); the Compose fake fails the first release on it too. `UserKnownHostsFile`
  dropped is caught by the argv pin only, as the contract expects.
- Compose: `ES_COMPOSE_LOG_DRIVER=local ES_APP_IMAGE=es-app:ci ES_DB_IMAGE=es-db:ci pytest -m compose
  tests/images/test_deploy_compose.py` on images built from this tree: 10 passed (358.73 s) at the final code.
- `make pytest` (fresh `es-testdb-55481`, final code): 6227 passed, 4 skipped; the serial leg failed once on
  `test_poller.py::test_the_ccnews_list_job_runs_hourly_at_twenty_past_on_the_scheduler` at load average 56 (a known
  load flake, not touched here) and passed 22/22 three times on its own. Before the review's fixes the full run was
  6220 passed, 4 skipped, serial 22/22.
- `make lint`: clean (ruff, format, mypy, `tests.lint` with `public`).
- A fresh-context review (contract, diff and run ledger only): 0 blockers; its 4 should-fix and 7 of its 8 nits
  applied (the eighth was its own "nothing to change").
- The PR's `test` and `images` checks: recorded in the close commit's `ci:` line and in `docs/build/runs/M4c.9c.md`.
- Not run: `deploy.yml` itself (dispatch-only on `main`; D-M4c.9c-1).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
