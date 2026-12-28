# ADR-087: M4c.10a: every stack start pulls the release's images as the VM's own account; M4c.10's fixable findings

- **Status:** Accepted
- **Date:** 2026-12-28
- **Ticket:** M4c.10a
- **Requirement ids:** none owned; cited REQ-D1-05 and REQ-D1-21 (two defects fixed against their text), REQ-D1-28 (the
  boot keeps no registry dependency), REQ-D1-23 and REQ-C1-19 (the drill, discharged live after the merge,
  D-M4c.10a-1), REQ-D1-27 and REQ-B2-23 (the ops check's rows)
- **Spec:** Part 09 §9.1 (the identities table's `es-vm@` row, `es-stack.service`), §9.9 (step 4: "so a rollback or a
  rebuilt VM can always pull them"), §9.10 (the copies, the drill, the RTO table), §9.11 (`cert-days-left`, the
  renewal rows), §9.13 (RB-4, RB-5 as Q-109 amended it, RB-9, RB-10); Part 03 §3.8; Appendix B Q-45, Q-109
- **Amends by addition (none edited):** ADR-075 (the failed-job count; the certificate read), ADR-077 (step 2's login,
  now shared), ADR-079 (`es-drill`'s steps)

## Context

M4c.10 ran each "on the VM" clause once (`docs/build/readouts/M4c.10-LIVE.md`). Its first RB-5 drill failed:
`drill.result` `fail`, failed `db`, in 0.381 s. On `es-drill`, `es-stack start` asked the registry for
`<registry>/db@sha256:…` with no credentials, and the registry answered "Unauthenticated request … does not have
permission `artifactregistry.repositories.downloadArtifacts`" (`docs/build/reports/live/M4c.10/m1-step7.txt`,
`m1-step7-cause.txt`). es-vm holds its images only because `es-deploy` step 2 logs in with the VM's token and pulls by
digest. es-vm's root has no Docker credential configuration (`docker-auth-vm.txt`). Neither `es-stack`, `es-drill` nor
RB-5 logs in, so a VM rebuilt from IaC, or any VM with an empty image store, has the same gap.

M4c.10 found four more defects, each a D-row. D-M4c.10-9: the pre-deploy snapshot is stored in multi-region `us`
(`bucket-snapshots.txt`). D-M4c.10-8: `es-post-provision-check` needs `PYTHONPATH` set (`post-provision-check.txt`).
D-M4c.10-5: the store holds a stale staging certificate (`cert-store.txt`). D-M4c.10-10: the alerts are noisy
(`jobs-failed.txt`). The operator ruled on these at GATE DECISIONS 2026-12-28T17:53:24Z: the insert and its drill, the
re-ingest dropped from the drill (Q-109), the reload accepted with RB-10 to gain the step, and the alert noise fixed.

## Decision

1. **One shared helper, `es_host.images`.** `Login` is the registry login of `es-deploy` step 2. It takes the metadata
   server's token for the VM's default account and runs `docker --config <dir under /run> login --username
   oauth2accesstoken --password-stdin https://<registry host>`. The token goes to stdin only, and the directory is
   removed at the end and on any failure. `SystemHost.login` and `.close` now build that `Login`, which runs
   through `SystemHost._run`, so step 2 keeps its 600 s timeout and `HostError` form; there is one login
   implementation. `es-deploy`'s argv, steps and tests are unchanged. One difference, an improvement: a failed login
   removes its directory at once rather than at the run's end. The metadata read (`images.metadata`) and the registry
   name (`own_registry`) moved there from `deploy.py`. `es-images` turns SIGTERM (a stop, or `es-stack.service`'s
   15-minute start timeout) into an exit through its `finally`, so the directory, which holds a live token, is
   removed then too.
2. **Present or pulled, never an unconditional pull.** `ensure(release_dir)` reads `release.env` the way Compose reads
   it (`probe.read_env_file`).
   - It names `<registry>/app@<digest>` and `<registry>/db@<digest>` through `es_host.digest.pinned`, always and
     before anything else, so a tag, a malformed digest or a non-`es` repository is refused (exit 2).
   - It looks each reference up in the local store (`docker image inspect`). With both present it reads no token,
     makes no metadata or registry call and changes nothing.
   - Only for a missing reference does it read the project. It refuses a registry that is not
     `us-central1-docker.pkg.dev/<that project>/es` before a token is read, then logs in once and pulls by digest.
   - `es-images <release dir>` prints one line (`present: …` or `pulled …`, never a token) and exits 1 naming the
     failing reference.

   Why: an unconditional pull at `es-stack start` would make every es-vm boot depend on the metadata token and the
   registry, so a registry outage would keep a healthy VM down after a reboot (REQ-D1-28). Pulling only what is
   missing keeps that boot as it is and fixes every empty store: the drill VM, a rebuilt VM, a pruned image. The
   helper is shared because a later change to the token or the registry host could otherwise fix one path and miss
   the other. The proxy's public `caddy` image is not the helper's.
3. **Who calls it.**
   - `es-stack start` runs `es-images` before its first `compose up`, on es-vm and on the drill VM, and stops with its
     status. `stop` does not run it. `ES_DOCKER` and `ES_IMAGES` let the unit test run the real script against
     fakes; the unit sets neither, and `sudo` resets the environment.
   - `es-drill` gains a timed first step, `images`, and `Drill.images` is a required keyword-only field, so no caller
     can drill without it.
   - RB-4 step 5, RB-5's real-cold-path step 3 and RB-2 step 3 run `es-images` before their raw `compose`. RB-5
     step 7 records `es-stack`'s duration, the pull included, from its journal.
4. **No new IAM.**
   - `es-vm@` already reads the `es` repository: `ops/infra/es_infra/iam.py`'s `es-vm-pull`, `roles/artifactregistry.reader`.
   - The drill VM runs as `es-vm@` with the `cloud-platform` scope (RB-5 step 2).
   - The subnet has Private Google Access (`network.py`, `private_ip_google_access=True`).
   - M4c.10's refusal read "Unauthenticated", not "denied", so the drill VM reached the registry, and `es-deploy`
     already pulls on es-vm as the same account.
5. **The runbook audit** (every `compose (up|run)`, `compose@<sha> (up|run)` and `systemctl start es-stack` that can be
   the first start on a VM whose store may be empty):

   | Place | Verdict | Why |
   |---|---|---|
   | RB-2 step 3.3 `compose@<sha> up/run` | fixed | `es-images /opt/es/releases/<sha>` first: the previous release's images, absent after a prune |
   | RB-4 step 5 `compose up db`, `run migrate` | fixed | runs before `es-stack` on a disk-swapped or rebuilt VM |
   | RB-4 step 7 `systemctl start es-stack` | sound | `es-stack start` runs `es-images` first |
   | RB-5 step 7 `systemctl start es-stack`, `es-drill` | sound | both run `es-images` first; the drill VM pulls |
   | RB-5 real cold path step 3 (RB-4 steps 5 and 6) | fixed | `es-images /opt/es/current` first |
   | RB-5 real cold path step 4 `systemctl start es-stack` | sound | as RB-4 step 7 |
   | RB-6 step 5, RB-10 step 4, RB-11 `compose up proxy` | sound | the proxy's image is public; es-vm only |
   | RB-8 `compose up worker extract api` | sound | es-vm, the running release's images present |
   | RB-9 step 2 rehearsal "with the new image" | listed | the new `db` is not the applied release's: once RB-9 step 1's change merges, `images` pushes it by digest, and the rehearsal pulls it by running `es-images` on a copy of the release directory whose `release.env` names the new `ES_DB_DIGEST` |
   | RB-9 step 9 `compose up api` | sound | after RB-1's deploy on es-vm |
   | §9.10 "Rebuild the VM from IaC and a snapshot" | listed (gap) | no runbook covers it; owner: REC.1's readiness pass or a later insert. This ticket writes none |

6. **The pre-deploy snapshot is regional.** `ops/ci/deploy.py`'s `snapshot()` passes `--storage-location us-central1`
   (`REGION`), the value of §9.1, §9.10 and `compute.py`'s schedule. RB-9 step 4's `predeploy-pg<major>` carries the
   same flag. The existing `predeploy-597ee3b…` (in `us`) is left for the sweep (about 2027-01-06, D-M4c.10-4).
7. **The wrapper rule.** Every Python entry in `ops/vm/bin/` inserts the fixed `/opt/es/host/lib`, never the
   caller's, before its first `es_host` import, and no docstring asks for `PYTHONPATH`. A unit test globs the
   directory. Units that set `PYTHONPATH` keep it, which is harmless.
8. **The certificate read is issuer-scoped, in code.**
   - `cert-days-left` reads only `<store>/<issuer folder>/<host>/<host>.crt`, where the ACME directory is the one
     `ES_ACME_DIR` in `/etc/es/host.env` selects. It comes from `probe.acme_directory`, the reading `probe.acme_staging`
     now uses, with unset or empty meaning staging, as `compose.prod.yaml` reads it.
   - The folder name follows Caddy's own rule. The pinned `caddy:2.11.9` image's `caddy build-info` names certmagic
     v0.25.6. That release's `acmeissuer.go` `ACMEIssuer.issuerKey` takes the URL's host, then `-` and the path with
     `/` and `\` made `-`, trimmed of `-`. Its `storage.go` `KeyBuilder.Safe` lowercases, trims, replaces ` `, `+`,
     `*`, `:` and `..`, and removes `[^\w@.-]` (`CertsSitePrefix`, `SiteCert`). Both files were read at
     `raw.githubusercontent.com/caddyserver/certmagic/v0.25.6/` on 2026-12-28.
   - The rule yields `acme-v02.api.letsencrypt.org-directory` and `acme-staging-v02.api.letsencrypt.org-directory`,
     the two live names of `cert-store.txt`.
   - Another issuer's certificate is never read, and the active one missing is `{"missing": true}`, as before.
   - Why code and not a runbook step: removing the staging store at the switch would fix today's store once. RB-11's
     fallback to staging and back would recreate it, and each switch would rely on a manual deletion inside the
     proxy's key directory. Reading the issuer `ES_ACME_DIR` selects is what §9.11 means by "the certificate in the
     proxy's store", and the probe and the check then cannot disagree on the CA.
9. **RB-10 step 4, the proxy reload.**
   - The command is `es-deploy` step 6's, from `/opt/es/current`, without the host env file when it is absent.
   - It runs for REQ-F1-03's check that a reload leaves the serial unchanged, because host files never touch the
     Caddyfile.
   - `--force` is added only when the Caddyfile is unchanged and the reload itself is the act (ADR-086 decision 5). A
     retry after a failed reload needs none.
   - An `ES_ACME_DIR` change is not a reload: it needs `compose up --detach proxy` (RB-11).
10. **The failed-job count leaves out configuration refusals.**
    - `es.vendors.factory` owns two closed sets beside `RealClientRefusedError`, and a unit test walks every subclass
      to check that each code is in exactly one:
      - `CONFIGURATION_REFUSALS = {ccnews_client_disabled}`: ES_MODE `test` or `drill`, or no
        `ES_CCNEWS_CONTACT_URL`;
      - `FAULT_REFUSALS = {real_client_refused}`.
    - The worker's `jobs-failed` count leaves out `failed` jobs whose `last_error` code is in the first set. `dead`
      jobs, `real_client_refused` (both the mode refusal and the missing secret file: in a production job either is a
      misconfigured VM or a missing secret) and every other `failed` job count. The job's own state stays `failed`
      (Part 03 §3.8). The configuration set grows only by an ADR line naming the code and why it is configuration.

    Audit of the raise sites:

    | Site | Code | Verdict |
    |---|---|---|
    | `es/vendors/factory.py` `require_real_client`, the mode | `real_client_refused` | counted |
    | `es/vendors/factory.py` `require_real_client`, the secret file | `real_client_refused` | counted |
    | through it: `es/vendors/client.py` (Voyage, Claude, GitHub), `es/vendors/google.py`, `es/llm/evaluation.py` | `real_client_refused` | counted |
    | `es/monitors/guarded.py`, the webhook in `ES_MODE=drill` | `real_client_refused` | counted (no worker runs in drill mode, so no job) |
    | `es/sources/ccnews/client.py` `client_from_settings`, the mode refusal re-raised | `ccnews_client_disabled` | excluded |
    | `es/sources/ccnews/client.py` `client_from_settings`, no contact URL | `ccnews_client_disabled` | excluded |

    A CC-NEWS client left disabled after HUMAN-H19 stays visible. `ccnews_stalled` (`es.ingest.freshness.read_stall`)
    fires 6 h after the last new path once `ccnews_last_new_path_at` is stamped. Before the first live path it has no
    age and is silent, which is why it does not fire today. No new check is added.
11. **The domain's date.** `config/ops.toml`'s `domain_expires` is 2028-01-07. That is the `expiration` event of the
    registry's RDAP record for `config/brand.toml`'s registrable domain, found through the IANA bootstrap
    (`https://data.iana.org/rdap/dns.json`). It was read 2026-12-28T19:09:04Z; the run ledger records the URL. No
    registrant data was kept. Q-45 holds: the domain renews automatically. After each renewal the alert's next firing,
    14 days before the recorded end, is §9.11's reminder to re-read the date and update the line. That is a later
    configuration change.
12. **The DMCA alert is accepted, not quieted.** `dmca_registered` stays `""` until HUMAN-H13. REQ-B2-23 needs the date
    recorded before launch, and the hourly "no date" breach is the only machine signal that HUMAN-H13 and checklist L-8
    are open. A silencer, whether a sentinel date or a pending flag, would be a new configuration state that could
    outlive H13 and hide a real lapse. The volume is bounded: one `ops.alert` an hour per check (`Throttle`), and A2
    sends at most one notification per 5 min.
13. **Q-109 and RB-5 step 8.** The quarterly cold-path drill loads the newest `userstate/` copy into the empty, migrated
    database by `es-restore`, and the record keeps its line ("loaded copy N (K tables)"; the manifest holds no row
    counts). Verify's monitor count and `window_days` are the checks. No drill step runs a re-ingest, and
    `reingest=not-run` is gone from RB-5 and the operations log. `drill.py`'s docstring says a real cold path
    re-ingests.

## Consequences

- A drill VM, a VM rebuilt from IaC and a pruned store can start the release, with no new grant, and es-vm's boot is
  unchanged: two local lookups. A stack start on an empty store now needs the metadata server and the registry,
  which it needed anyway to have images.
- `drill.result`'s `steps` gains `images`. The Compose drill passes its own callable, because its images are local
  (`local.invalid/es`, image ids for digests) and the real helper would refuse them.
- **Still live-unverified (D-M4c.10a-1):**
  - the drill on the snapshot path, its `drill.result` `pass` and the RTO against §9.10, which wait for the merge,
    the deploy and the operator's words of GATE DECISIONS 2026-12-28T19:00:33Z;
  - the post-merge reads: the wrapper with no environment, `cert_days_left` on the production certificate, an hour
    without `jobs-failed` or `domain-registration`;
  - the next migration release's regional snapshot.
  - The write clauses of D-M4c.5a-1 and D-M4c.5b-2 wait for their first real use, on the operator's choice.

## Alternatives considered

- **An unconditional pull at `es-stack start`.** It is simpler, but it ties every boot to the registry, which
  REQ-D1-28 rules out.
- **A login only in RB-5's text (a runbook step).** That leaves `es-stack` broken on any rebuilt VM, and the drill
  would test a path production never runs.
- **A Docker credential helper (`docker-credential-gcr`) configured on every VM.** That would add a package and a
  root credential configuration that lives on disk, outside the release, and `es-deploy`'s own login would stay
  beside it.
- **Removing the staging certificate at the switch.** It is one-shot and manual, and RB-11 recreates the problem
  (decision 8).
- **A silencer for the DMCA alert.** Decision 12 gives the reasons against it.
- **Excluding every `RealClientRefusedError`.** That would hide a missing secret file in production.

## Revisit trigger

- A registry outage keeps a VM from starting after a prune or a rebuild (then: a pre-pull at install).
- Caddy's pin moves past certmagic v0.25.6 and its issuer-key or storage-key rule changes (re-read both files).
- A new `RealClientRefusedError` subclass or code. The classification test fails until it is placed, and a
  configuration code needs a line here.
- The domain's registrar renews it (update `domain_expires` from RDAP).
- HUMAN-H13 records the DMCA date.
