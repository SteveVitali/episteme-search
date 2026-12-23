# ADR-077: M4c.4b: release contents and the host-file comparison, `es-deploy`'s state and step-4 hook, `deploy.yml`'s steps, the push on `main`, the probe stream and `es-probe`

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.4b
- **Requirement ids:** REQ-D1-16, REQ-D1-19; discharged here: REQ-D1-18 (the `es-deploy` refusal and the workflow
  tag clauses, owned by M4c.1), REQ-E1-20 (re-checked), D-M4c.1-1 (the release-contents half)
- **Spec:** Part 09 §9.3, §9.5, §9.9; Part 03 §3.11.3; Part 11 §11.1, §11.6

## Context

The contract (`docs/tickets/63_M4c.4b__release-path-deploy-and-probe.md`) makes four things this ticket's decisions:
how host files travel in a release and how `deploy.applied` compares them, `applied.json`, the step-4 hook's name and
contract, and the probe stream and `es-probe`. §9.9 fixes the workflow's four steps, `es-deploy`'s eight, the claims
federation compares and the nine probe checks. It leaves open how `deploy.yml` knows that a release "adds
migrations", which five `applied-*` tags are "the five newest", where the proxy reads a Caddyfile that a release
changes, and how a test exercises `es-deploy` without a registry or a VM. The local Compose test of `es-deploy` found
two defects. In M4c.4a's network, a first release starts `api` before the proxy (steps 5 and 6), so `api` took the
proxy's fixed `172.30.0.2` and the proxy could not start. In this ticket's first step 3, `docker compose start api`
refused because `api` depends on `migrate`, whose `--rm` container is gone.

## Decision

1. **Release contents.** The `app` image carries `/app/release/` (`compose.prod.yaml`, `ops/Caddyfile`, `ops/vm/`)
   beside the `/app/es/` and `/app/config/` it already holds; no process in the image reads `/app/release/`.
   `es-deploy` step 2 runs `docker create` on the digest and copies `/app/release/.`, `/app/es` and `/app/config` to
   `/opt/es/releases/.<git_sha>.partial`, checks that it holds `compose.prod.yaml`, `ops/Caddyfile`,
   `ops/vm/install.sh`, `es/__init__.py`, `es/clock.py`, `es/config/edge.py` and `config/`, writes `release.env`
   (`ES_REGISTRY`, `ES_APP_DIGEST`, `ES_DB_DIGEST`, `ES_GIT_SHA`), and renames it into place. The release directory is
   the Compose project directory of every command of that run. Step 8 points `/opt/es/current` at it (a symlink
   replaced atomically; `es-stack` reads it, ADR-074) and deletes the release directories that `applied.json` no
   longer lists.
2. **The host-file comparison.** `install.sh --files-only --check <release>` installs nothing. It prints each host
   file under `--root` whose content, mode or link target differs from what the install would write, and exits 1 if
   any does. Step 8 runs the release's own `install.sh` this way and reports `host_files` (`match` or `mismatch`) and
   `host_files_differ` (the paths) in `deploy.applied`. A mismatch is RB-10's trigger. It is reported, not refused:
   the operator installs host files (§9.9 "Release contents"). The comparison runs before the release is recorded,
   and a comparison that itself fails is reported as `unknown`, never as a failed step 8: once `applied.json` lists
   a release, `deploy.yml` must tag it.
3. **`applied.json`** (`/var/lib/es/deploy/`, 0644) is `{"releases": [{git_sha, app_digest, db_digest, applied_at},
   …]}`, newest first, at most five, one entry per commit (a rollback moves its commit to the front). `deploy.applied`
   carries the list's commits as `releases`. `/var/lib/es` is 0711 and `deploy/` 0755, so `es-deployer@`'s login
   reads the file without `sudo`. Every other directory under `/var/lib/es` stays 0700, the ACME store among them.
4. **`es-deploy`'s details.** The arguments are exactly three: two `sha256:` digests (64 lowercase hex) and a 40-hex
   commit. Step 1 then applies M4c.1's digest rule to the metadata server's registry. A second run while one holds
   `flock` on `/var/lib/es/deploy/lock` is refused at step 1, not queued. Exit 0 is applied, 1 a failed step, 2 a
   refusal at step 1. SIGHUP, SIGTERM and SIGINT fail the running step, so a dropped SSH session or a cancelled job
   still logs `deploy.failed`. The bounds add up to about two hours, below the caller's 140 minutes and the job's
   150. `deploy.failed` carries the step, the reason (at most 500 characters, without the host's file
   paths) and the commit only when it matched its pattern. Step 3 recreates `db` only when the running `db`
   container's image digest differs from the release's (or no `db` runs): the container, not `applied.json`, because
   a release that failed after its own step 3 left its db running. `api` is stopped around it, so the proxy holds requests (§9.5's 30 s),
   and the same container starts again with `docker start` (the old release; `compose start` would refuse), even
   when the db fails to come up.
   Step 4 learns what is pending from `python -m es.ops.migrate_and_gate --pending` on the new image. That new option
   applies nothing and prints `migrate_and_gate: pending: <NNNN …>|none`. Step 5 reads `/healthz` through
   `docker compose exec api`, every 2 s for at most 180 s, until it reports the new digest with the gate open. Step 6
   recreates the proxy when its digest or configuration changed (Compose's own decision on `up -d --no-deps proxy`)
   and otherwise always reloads it. A run whose reload failed has already installed the file, so the next run
   reloads too; Caddy keeps its running config when the file holds the same one. It reports `started`, `recreated`,
   `reloaded` (the file changed) or `unchanged`.
5. **The proxy reads its Caddyfile from `/var/lib/es/proxy`**, mounted as `/etc/caddy`. Step 6 installs the release's
   file there atomically before it reloads. A bind mount of the release directory's own file would pin the old inode,
   so a reload would read the old file. `compose.prod.yaml` changes from `./ops/Caddyfile:/etc/caddy/Caddyfile` to
   that directory, and `install.sh` creates it (0700).
6. **The `edge` network gives dynamic addresses from `172.30.0.128/25` only** (`ip_range`, in both Compose files),
   so whichever member starts first never takes the proxy's fixed `172.30.0.2`. Found by the Compose test.
7. **The step-4 hook** is `/opt/es/host/bin/es-userstate-dump`: no arguments, run as root with
   `PYTHONPATH=/opt/es/host/lib`. It exits 0 only when a user-state copy of the current database exists (Part 03
   §3.11.3), and it runs only when migrations are pending, before `migrate`. An absent file, or any other exit, fails
   step 4 before any migration runs. M4c.5b supplies the copy and adds the test that it precedes `migrate`.
8. **The sudo rule.** The stack exports `deployerLogin` (`sa_<uniqueId>`, OS Login's name for `es-deployer@`). The
   operator writes it to `/etc/es/deployer`. `install.sh` checks it against `^sa_[0-9]{1,30}$` and writes
   `/etc/sudoers.d/es-deploy` (0440): that login may run `/opt/es/host/bin/es-deploy` as root, and nothing else.
   Without the file there is no rule, and the install says so.
9. **`images` on `main`** runs on every push to `main`, unfiltered. A pull request's new push cancels its own run. On
   `main` each commit's run has a concurrency group of its own, so none is cancelled, or replaced while pending, and
   every commit has the run `deploy.yml` requires. After every test step it
   federates as `es-ci@` (`google-github-actions/auth` v3.1.0 by commit, `token_format: access_token`, no credentials
   file). `ops/ci/release.py` gets the token through the environment and gives it to `docker login` on standard
   input. It pushes each image under the moving tag `main` (the previous digest becomes untagged, which the cleanup
   policy keeps among the 10 newest and deletes at 30 days). It reads the digest from `RepoDigests` and writes
   `release.json` with the tree's migration file names. The artifact `release` is kept 90 days. The job holds
   `id-token: write` on pull requests too; their tokens fail §9.9's `event_name` and `ref` claims. The access token
   reaches the script through one step's environment. It lives about an hour and is masked in the log. I-8's rule
   against secrets in environment variables is about the containers' secrets (§9.8); no key or long-lived
   credential is in any workflow.
10. **`deploy.yml`** is dispatch-only. The job runs only on `refs/heads/main`, one run at a time, and is never
    cancelled. Its inputs reach `ops/ci/deploy.py` through the environment; the script matches them (and the
    repository variables `ES_GCP_PROJECT`, `ES_GCP_ZONE`) before any call. Step 1 (deploy) takes the newest `push`
    run on `main` for the commit of `ci.yml` and of `images.yml`, and requires both completed and successful. It reads
    `release.json` from the latter's artifact, fetching the signed download URL without the token. A run
    list or artifact that does not read fails step 1. Rollback takes
    the digests of the `applied-<git_sha>` tags. Step 2 reads `applied.json` over the same IAP login (no `sudo`; the
    file is 0644). It compares the release's migration files with those of the commit `es-vm` runs (`git ls-tree` on
    the full history). It snapshots `es-data` as `predeploy-<git_sha>` when the release adds one, when no release is
    applied, or when `git` cannot read the running commit, and reuses a snapshot of that name. Step 4 tags both
    digests `applied-<git_sha>`. It drops every `applied-*` tag whose commit is not in `deploy.applied`'s `releases`,
    and only once that list holds five, so a rebuilt VM's short list deletes no tag that a rollback could still use.
11. **The credential lint** allows `images.yml` and `deploy.yml` to federate (the login action, its provider,
    `id-token: write`) and nothing else. A long-lived credential, a key file's variable, a `gcloud auth` login or a
    cloud secret fails in them too, and `ci.yml` may never federate.
12. **The probe stream** (`es.ops.probe_stream`) is a route outside `/v1` at `/internal/probe/stream`, for every
    method. A `GET` with `Authorization: Bearer <probe_key>` (compared in constant time) gets SSE: `: probe`, then a
    keep-alive every 10 s for 100 s, then `event: done`. Every other request gets the router's own 404. The api starts
    without the key (`files.optional`), and then the route is always 404.
13. **`es-probe`** (`ops/vm/lib/es_host/probe.py`) prints one JSON line per check and exits 0 only when all pass. It
    reaches the static address on 443 with the public name as SNI and `Host`. It reads DNS with `dig` and the
    certificate with `openssl x509` (`install.sh` adds `bind9-dnsutils` and `openssl`). Check 2 expects the staging
    CA's issuer while `ES_ACME_DIR` in `/etc/es/host.env` names staging. Check 9 uses `probe_api_key`; while it is
    absent, check 9 expects the app's 401 `unauthenticated` problem for both requests. `Probe(local=True)` lets
    check 7 see a private `client_ip`, for the Compose test only.
14. **The Compose test** (`tests/images/test_deploy_compose.py`, `nightly`'s `deploy` job) drives
    `ops/ci/deploy.py`'s steps 2 to 4 and `es_host.deploy` through a `SystemHost` subclass. Images derived from the
    built ones stand in for the registry (their `sha256:` ids for digests), a recording fake for `gcloud` and
    `git ls-tree`, a stub for the user-state copy, and a one-time write of `serving_gate` for M4c.5b's restore gate
    (`/healthz` is 503 until it is open). A test-only `sitecustomize` adds `/__test/sleep` to the api, for the 5 s and
    15 s requests.

## Consequences

- A release changes the host files only through RB-10; `deploy.applied` says when that is due. The host files of
  the running release are on disk under `/opt/es/releases/<git_sha>/`, so RB-10 needs no checkout on the VM.
- Until M4c.5b writes the gate, a real deploy waits 180 s at step 5 and fails there. The Compose test opens the
  gate itself (D-M4c.4b-3).
- `deploy.yml` depends on `gcloud` being on the runner image and on IAP and OS Login accepting a federated service
  account. Neither is shown before M4c.10 (D-M4c.4b-2).
- The moving tag `main` keeps one extra image tagged in each repository.
- `ci.yml` still cancels a superseded run on `main` (its own choice). A commit whose `test` run a quick second merge
  cancelled is refused by step 1 until the operator re-runs that run, or deploys the later commit.
- Steps 3 and 7 fail only in the unit tests' fake host. In Compose, a db that never becomes healthy costs a
  two-minute wait, and `up` of a crashing worker succeeds.

## Alternatives considered

- **Host files copied from a checkout of the commit on the VM.** Refused: the VM would need the repository, and the
  files would not be the ones the tested image carries.
- **A separate push job that rebuilds the images.** Refused: the pushed images would not be the tested ones. Passing
  them through an artifact costs far more than the token on pull requests, whose claims Google refuses.
- **Ordering the `applied-*` tags by registry timestamps.** Refused: tag times are not deploy times after a rollback.
  `es-deploy`'s own list is the order.
- **"Adds migrations" relative to the newest `applied-*` tag's commit.** Refused: after a rollback the newest tag is
  not the running release. The VM's `applied.json` is.
- **Starting the proxy before `api` in step 5.** Refused: §9.9 orders `api` first. Confining dynamic addresses keeps
  the order and the fixed address.
- **A probe stream inside `/v1`.** Refused by §9.9: outside `/v1`, OpenAPI, quotas and the ledger.

## Revisit trigger

M4c.10's first live deploy (the federation, IAP, OS Login and sudo path, the artifact download, the tag commands) or
M4c.5b's gate and user-state copy contradicting decision 7 or 10. A release that must change host files and the
stack together. GitHub or Google changing the claims §9.9 compares.
