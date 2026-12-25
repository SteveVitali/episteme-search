# ADR-084: M4c.9c: the deployer reaches es-vm with its own short-lived OS Login key over an IAP tunnel

- **Status:** Accepted
- **Date:** 2026-12-25
- **Ticket:** M4c.9c
- **Requirement ids:** none owned; cited REQ-D1-19 (the release path) and REQ-D1-17 (no service-account key anywhere)
- **Spec:** Part 09 §9.1 **Identities** (the `es-deployer@` row), §9.9 **Credentials** and `deploy.yml` steps 2–3;
  amends ADR-077 decision 10 and ADR-077's IAP and OS Login Consequences line by addition (ADR-077 is not edited)

## Context

`deploy.yml` run 51837972478 ran on `main` @ f6e165b (PR #82's merge) on 2026-12-25 with action `deploy`. Step 1 read
the release. Step 2 failed. `ops/ci/deploy.py` called `gcloud compute ssh es-vm --tunnel-through-iap` as
`es-deployer@`, and gcloud answered "Could not fetch resource: - Required 'compute.projects.get' permission for
'projects/…'".

Read in the Cloud SDK 594.0.1 source (`surface/compute/ssh.py` `Run`), `gcloud compute ssh` reads the instance, then
the project, then works out OS Login. `es-deployer@` holds `roles/compute.osLogin` and `roles/iap.tunnelResourceAccessor`
on the instance `es-vm` only. `roles/compute.osLogin` contains `compute.projects.get`, but bound on an instance that
permission reaches nothing above it. None of `es-deployer@`'s project-level grants reads the project. So no
`deploy.yml` could reach `es-vm`.

The fakes hid it. `tests/unit/test_ci_deploy.py`'s `Fake.run` and the Compose test's `LocalDeployer.fake` answered
`gcloud compute ssh` with the remote command's result, with no model of what the command calls or needs.

## Decision

1. **The script owns the transport (option (b)).** `deploy.py` no longer runs `gcloud compute ssh`. For each run,
   inside `Deployer.deploy` (so the Compose test's `LocalDeployer` exercises it):
   - a run directory from the keyword factory `run_directory` (default `tempfile.TemporaryDirectory`, mode 0700);
   - `ssh-keygen -t ed25519 -N "" -q -C es-deploy -f <dir>/key` (the comment keeps the runner's host name out of the
     profile; the private key's path appears only after `-f` and `-i`, its content never);
   - once, before step 2's first login, `gcloud compute os-login ssh-keys add --key-file <dir>/key.pub --ttl 150m
     --account es-deployer@<project>.iam.gserviceaccount.com --project <project> --format json`. `--account` names the
     OS Login user, which gcloud takes from `core/account`. The federation step sets none, and with
     `auth/credential_file_override` set gcloud loads the credential from the file whatever the account says
     (`core/credentials/store.py` `_Load`). The TTL is `KEY_TTL_MINUTES`, equal to `deploy.yml`'s `timeout-minutes`
     (a test reads the workflow). It logs `deploy: step 2: imported a run key (expires in 150 min)`;
   - the login name from the import's `loginProfile.posixAccounts` (absent reads as empty: gcloud's JSON leaves out an
     empty repeated field): the one entry with `primary` true, or the only entry, fully matching `sa_[0-9]{1,30}` (the
     form `install.sh`'s sudo rule checks). It is never logged: `main`'s runner (`SystemRun`) elides it as `<login>`
     from the standard error it echoes and from a failure's message and output, and `Deployer.ssh` does the same for a
     failed login, because OpenSSH's refusal names the user (`<user>@es-vm: Permission denied …`);
   - every login (step 2's read, step 3's `sudo es-deploy`) is `ssh -n -F none -i <dir>/key` with `IdentitiesOnly`,
     `BatchMode`, `CheckHostIP=no`, `ConnectTimeout=60`, `LogLevel=ERROR`, `UserKnownHostsFile=<dir>/known_hosts`,
     `StrictHostKeyChecking=accept-new`, `HostKeyAlias=es-vm`, `ServerAliveInterval=30`, `ServerAliveCountMax=10` and
     `ProxyCommand=gcloud compute start-iap-tunnel es-vm 22 --listen-on-stdin --zone=<zone> --project=<project>
     --verbosity=warning`, then `<login>@es-vm -- <the same remote command>`. No terminal. That is the subcommand and
     the flags `googlecloudsdk/command_lib/util/ssh/ssh.py` `_BuildIapTunnelProxyCommandArgs` gives the tunnel (it runs
     gcloud through its own Python and passes `%p` for the port). `Deployer` refuses, at construction, a project or
     zone outside the patterns `main` matches, so the ProxyCommand's shell string holds no metacharacter;
   - in `finally`, after success and after a failure at step 2, 3 or 4, `gcloud compute os-login ssh-keys remove
     --key-file <dir>/key.pub --account … --project …`, then the directory goes. A failed removal warns once on
     standard error and keeps the exit code. A step-1 failure makes no key.
2. **Step 2's read is guarded.** A login answer that is not `applied.json` fails step 2 (never a traceback; its text
   is not logged).
3. **The SDK is named.** Before step 1 the script writes `deploy: <the first line of gcloud version>` to standard
   error once, for both actions, so a live run says which gcloud behaviour it met.
4. **Nothing else changes:** step 1, the snapshot and tag argvs, the remote commands, `es-deploy`, the sudo rule,
   `deploy.yml` (but its header comment), the exit codes and `deploy.done`. No IAM, metadata, spec or live change.
5. **The fakes model the key, and the permission model checks the grants.** `tests/support/oslogin.py` holds one
   stateful fake for both test files: a login is refused unless its `-i` key is the private half of an imported,
   unremoved key, its user is the imported name and a ProxyCommand is given; `ssh-keys remove` of an absent key
   raises; `gcloud compute ssh` raises the live refusal. `tests/unit/test_infra_deployer_access.py` runs four paths
   (a first deploy, a deploy adding no migration, a deploy pruning at five releases, a rollback), looks every argv up
   in a table of needs with their sources, and checks each need against `es-deployer@`'s bindings in the Pulumi
   program under mocks, scope and condition included. Ten mutations were each caught by a test other than the
   converted pins (run ledger § Evidence log).

This amends ADR-077 decision 10 by addition: "Step 2 reads `applied.json` over the same IAP login" now means plain
OpenSSH through the IAP tunnel with the run's own key, not `gcloud compute ssh`. It amends ADR-077's Consequences
line on IAP and OS Login by addition: the login no longer depends on `gcloud compute ssh`'s project read, and depends
instead on OS Login accepting a key import from `es-deployer@` for its own profile (D-M4c.9c-1).

### The audit, in short

The full table, with each row's permissions, grant and source, is in `docs/build/runs/M4c.9c.md` § Audit (Cloud SDK
594.0.1; the predefined roles as described on 2026-12-25).

| # | call | verdict |
|---|---|---|
| 1 | step 1 *deploy*: GitHub's API with the job token | sound (passed live in run 51837972478) |
| 2 | `gcloud version` | sound (local) |
| 3 | step 1 *rollback*: `artifacts docker images describe …:applied-<sha>` | sound by source; live in D-M4c.4b-2 |
| 4 | `ssh-keygen` | sound (local) |
| 5 | `os-login ssh-keys add`: the OS Login user | **fixed** (`--account`) |
| 6 | `os-login ssh-keys add`: accepted with `projectId` while the OS Login role is on the instance only | **listed**, D-M4c.9c-1 |
| 7 | the ProxyCommand's IAP tunnel | sound by grant and source |
| 8 | the guest's OS Login check (`osLogin` on `es-vm`, `actAs` on `es-vm-sa`) | sound by grant; live in D-M4c.9c-1 |
| 9 | the guest's metadata rule (non-root sockets dropped) | **listed**, D-M4c.9c-1 |
| 10 | step 2's `applied.json` read without `sudo`; its non-JSON answer | sound; the guard **fixed** |
| 11 | `compute snapshots describe` | sound by source; the condition live in D-M4c.4b-2 |
| 12 | `compute disks snapshot es-data` (four permissions under the condition) | sound by source; the condition's live evaluation **listed**, D-M4c.4b-2 |
| 13 | step 3's `sudo es-deploy` (the sudo rule) | sound given H18 item 2; the name's equality **listed**, D-M4c.9c-1 |
| 14 | `es-deploy`'s own calls, as root with `es-vm@` | sound by grant; live at M4c.10 |
| 15–17 | step 4's `tags add`, `tags list`, `tags delete` | sound by source; live in D-M4c.4b-2 |
| 18 | `os-login ssh-keys remove` | **listed**, D-M4c.9c-1 (a failure warns; the TTL bounds the key) |
| 19 | a dropped session's SIGHUP | **listed**, D-M4c.4b-2 (unchanged) |
| 20 | host keys trusted on first use within the run | **listed** (guest-attribute pinning out of scope) |
| 21 | the old `gcloud compute ssh` | **fixed** (replaced) |
| 22 | OpenSSH's refusal naming the login in the job log | **fixed** (elided) |

## Consequences

- Each `deploy.yml` run adds one key, with a 150-minute expiry, to `es-deployer@`'s own OS Login profile and removes
  it at the end. That is the workflow's own act, made by whoever dispatches it. No service-account key exists
  (REQ-D1-17): the key is an SSH key in the account's OS Login profile.
- A SIGKILL or a lost runner skips the removal; the TTL, counted from the import a few minutes into the job, bounds
  the key to at most those minutes past the job.
- Host keys are trusted on first use and pinned within the run. `gcloud compute ssh` did no better on `es-vm`, which
  has no guest attributes.
- One thing is shown only live: that the OS Login API accepts the import with `projectId` from an account whose OS
  Login role is on the instance only. gcloud's own non-certificate path never reaches it without its project read
  first. The first `deploy.yml` of action `deploy` on `main` after this lands is the read (AC-8, D-M4c.9c-1). A
  `PERMISSION_DENIED` there needs a new insert, never a grant made here.
- About 150 lines more in `deploy.py` (166 added, 17 removed, docstrings included), and the script owns its SSH
  options.

## Alternatives considered

- **(a) Add `compute.projects.get` at project scope to an `es-deployer@` custom role.** It is read-only and in
  `roles/compute.osLogin` already. It needs an ADR, a spec erratum to the `es-deployer@` row (Q-109) and a `pulumi
  up`. Rejected because it stops one call later. In SDK 594.0.1 `Run` calls `ssh.GetOsloginState` after `GetProject`.
  The federated credential is `external_account`, so `IsThirdPartyUser()` is true and the certificate branch runs,
  whose user is the unset `core/account`: `quote(None, safe=':@')` raises `TypeError`. Setting the account avoids only
  the crash. The branch is chosen by the credential type, and it signs a certificate (`SignSshPublicKeyForInstance`)
  for a guest path this project has never used and nothing offline can show.
- **`gcloud compute ssh --plain` with `--strict-host-key-checking=no`.** `--plain` skips OS Login handling but still
  runs `GetInstance` and `GetProject` first. Rejected for the same project read.
- **A long-lived key in the profile, or one in a repository secret.** A standing credential for a dispatch-only job.
  Rejected (§9.9: no long-lived credential in any workflow).

## Revisit trigger

- AC-8's live read (D-M4c.9c-1) meets a `PERMISSION_DENIED` at the import or the tunnel, or a login the guest refuses.
- A Cloud SDK release changes `ssh-keys add`'s user (`core/account`), its `--ttl` semantics, or `start-iap-tunnel`'s
  pre-connect behaviour.
- `es-vm` gains guest attributes (host keys could then be pinned), or `es-deployer@`'s grants change.
