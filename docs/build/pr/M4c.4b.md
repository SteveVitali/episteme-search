# M4c.4b: the release path — release contents, `es-deploy`, `deploy.yml`, the push by digest, the probe

Implements `docs/tickets/63_M4c.4b__release-path-deploy-and-probe.md`. Spec: Part 09 §9.9 (with §9.5's deadlines,
§9.12's `app` and `db` rows, §9.13 RB-1/RB-2/RB-10, §9.15); Part 03 §3.11.2, §3.11.3; Part 11 §11.1, §11.4.3, §11.6.
Decision record: ADR-077. Base: `main`, which holds the chain tip `build/m4c.4a-edge-proxy-certificates-host-firewall`
@ 04e05c9 (PR #75, merged as ae0c517 before this ticket started).

**Requirement ids:** REQ-D1-16, REQ-D1-19.

**Clauses discharged here** (named, not stamped): REQ-D1-18's `es-deploy` refusal clause and its workflow tag clause
(§11.1's late table; no kind-H row); REQ-E1-20 re-checked (no long-lived credential in any workflow, none in `test`);
D-M4c.1-1's release-contents half (the row is DONE).

**Close later:** REQ-D1-16's probe through the public name (M4c.10, §11.1); the live release path (D-M4c.4b-2,
HUMAN-H18 then M4c.10).

**Nothing here pushes, deploys or touches a cloud or a VM** (Q-77). `deploy.yml` runs only when the operator starts
it, and the push runs only on `main`. The Compose test drives the same code against a local registry stand-in, a fake
`gcloud` and a fake `git`.

## Summary

- **Release contents** (`Dockerfile`, `.dockerignore`). The `app` image carries `/app/release/`
  (`compose.prod.yaml`, `ops/Caddyfile`, `ops/vm/`), beside `/app/es/` and `/app/config/`. No other part of `ops/` is
  in it. `es-deploy` copies them out of the image by digest into `/opt/es/releases/<sha>/`.
- **`es-deploy`** (`ops/vm/lib/es_host/deploy.py`, `ops/vm/bin/es-deploy`), §9.9's eight steps under a lock.
  - It takes exactly three arguments: two `sha256:` digests and the 40-hex commit. Refused: a tag, a foreign
    registry, another repository, a fourth argument, anything off the pattern.
  - Step 3 recreates `db` only when the running db's digest differs from the release's. It stops the old `api` for
    that and starts the same container again in `finally`.
  - Step 4 runs the user-state copy hook (`/opt/es/host/bin/es-userstate-dump`, M4c.5b's) only when migrations are
    pending, then migrates (`migrate_and_gate --pending` names them).
  - Step 5 waits up to 180 s for `/healthz` to report the new digest.
  - Step 6 installs the Caddyfile under `/var/lib/es/proxy` and reloads, or recreates the proxy on a new digest.
  - Step 8 compares the host files (`install.sh --files-only --check`) and records `applied.json` (the last five).
  - It logs `deploy.applied` with the host-file result, or `deploy.failed` naming the step. A signal fails the
    running step too, so a dropped SSH session still reaches A2.
- **The host side** (`ops/vm/install.sh`).
  - es-deployer@'s one sudo rule: the OS Login name in `/etc/es/deployer` may run `/opt/es/host/bin/es-deploy` as
    root, nothing else. The name is checked against `sa_<digits>`. Pulumi exports it as `deployerLogin`.
  - `/var/lib/es` is 0711 and `deploy/` 0755, so that login reads `applied.json` without sudo. Every other directory
    under `/var/lib/es` stays 0700.
- **`images` on `main`** (`images.yml`, `ops/ci/release.py`). Every push to `main`, after every test, federates as
  `es-ci@`. It pushes both images, records their registry digests and keeps `release.json` (90 days). The token is
  piped to `docker login --password-stdin`, and the job logs out in `finally`. Pull requests are unchanged.
- **`deploy.yml`** (`ops/ci/deploy.py`). Dispatch only, on `main`, one run at a time, inputs `action` and `git_sha`.
  It federates as `es-deployer@`. It runs no test and no probe.
  1. The release: the commit's `ci` and `images` runs on `main` must have succeeded, and `release.json` must match
     the commit. A rollback reads only the `applied-<sha>` tags, so only the last five applied releases qualify.
  2. It reads `applied.json` over IAP SSH. If the release adds a migration, it takes `predeploy-<sha>` of `es-data`.
  3. `sudo es-deploy`, and the job requires `deploy.applied` for this release.
  4. Both images are tagged `applied-<sha>`; tags outside the last five are dropped.
- **The credential lint** allows federation in `images.yml` and `deploy.yml` only, and refuses long-lived
  credentials in every workflow.
- **The probe stream** (`es/ops/probe_stream.py`). `/internal/probe/stream` sends 100 s of SSE, with no gap over
  15 s, under `probe_key` (`es-app-keys`, read through the one secret-file reader). Any other request gets the
  unknown path's 404. The route is outside `/v1`, OpenAPI, quotas and the usage ledger, and has its canary case.
- **`es-probe`** (`ops/vm/lib/es_host/probe.py`, `ops/vm/bin/es-probe`). The nine checks of §9.9, one JSON line
  each. Check 9 falls back while `probe_api_key` is absent. Check 2 expects the staging chain while `ES_ACME_DIR`
  names staging.
- **The Compose test** (`tests/images/test_deploy_compose.py`; `nightly`'s `deploy` job). `ops/ci/deploy.py`
  drives `es-deploy` on a local stack and covers:
  - a first release with its snapshot;
  - a release under load: the 5 s and 15 s requests complete across the restart, and failures occur only between
    steps 3 and 6;
  - the tag refusal;
  - failures at steps 2, 4, 5, 6 and 8, with the old release serving until step 5;
  - a rollback that recreates the db;
  - the probe's checks 4 to 9 through the `tls internal` proxy.

## Deviations and owned decisions (ADR-077)

- **M4c.4a's proxy settings change in two places.**
  - The Caddyfile is read from `/var/lib/es/proxy` (mounted as `/etc/caddy`), so step 6 can install and reload it.
  - The `edge` network gives dynamic addresses from `172.30.0.128/25` only. The Compose test found the `api` taking
    the proxy's pinned address on a first release.
- **`docker start`, not `compose start`, restarts the old `api`.** Compose refuses: the one-shot `migrate`
  dependency's container is gone. The Compose test found this too.
- **Step 6 always reloads when the proxy was not recreated**, so a retry after a failed reload is safe.
- **Step 7 cannot fail on a crashing worker**: `up` runs without `--wait`.
- **The access token reaches `release.py` in the step's environment.** It is short-lived and that step's only.
- **`es-probe` lives at `ops/vm/bin/es-probe`**, the layout of every host tool (M4c.3a), not the contract's
  `ops/vm/es-probe`.
- **`ci.yml` still cancels in progress on `main`.** A commit whose `test` run was cancelled must be run again
  before `deploy.yml` accepts it (D-M4c.4b-4).

## Deferrals

- Closed: D-M4c.1-1, its release-contents half (the row is DONE).
- Opened:
  - D-M4c.4b-1 (V): the `nightly` `deploy` job on `main` under journald, within §11.6's 15 min (GATE-G3).
  - D-M4c.4b-2 (V): the live release path end to end (HUMAN-H18, M4c.10).
  - D-M4c.4b-3 (H, M4c.5b): the real `es-userstate-dump` and the copy before `migrate`.
  - D-M4c.4b-4 (H, M4c.6): the RB-1, RB-2 and RB-10 text: the repository variables, `deployerLogin` →
    `/etc/es/deployer`, the step-8 mismatch, and a cancelled `ci` run.

## Review

A fresh-context review found three high-severity defects:

- the deployer login could not read `applied.json`, so every deploy would have snapshotted;
- step 3 compared the db with `applied.json`, not with the running `db`, so a rollback after a failed db change
  kept the wrong db;
- a dropped session killed `es-deploy` without `deploy.failed`.

It also found six medium items:

- step 6 could not be retried;
- the old `api` was left stopped after a failed db recreation;
- step 8 recorded the release before the host-file comparison;
- a pending `images` run on `main` could be replaced;
- I-12 in `probe.py`;
- the token in the step's environment.

All are fixed with tests or recorded in ADR-077. The list is in `docs/build/runs/M4c.4b.md` § Review.

## Verdicts

- AC-1 to AC-7 are met.
- AC-2, AC-4 and AC-6 are fixture-verified (the Compose test and the scratch-root install, locally). The rest are
  engineered.
- CI's journald run of the Compose test is D-M4c.4b-1. The live path is D-M4c.4b-2.
- The size budget is exceeded and the ticket was not split: about 4,150 changed lines without `docs/`, of which about
  1,800 are product, host and CI code.

## Verification

All local, on a fresh test server started from the pin:

- `make lint`: clean (ruff, format, mypy over 736 files, `tests.lint` with every rule). `shellcheck` on `install.sh`:
  clean.
- `make pytest`: 5,879 passed, 4 skipped, 0 failed; the serial leg: 22 passed. Then `tests/unit tests/lint` with the
  two tests added after it: 4,115 passed, 2 skipped.
- `make contract`: 455 passed.
- `make canary`: 16 passed. The first run failed on the new route's missing canary case, which was then added.
- On images rebuilt from the final tree:
  - `-m image` (`test_app_image`, `test_caddy_adapt`): 10 passed.
  - `-m compose` with the `local` driver: `test_deploy_compose` 10 passed (325 s), `test_prod_compose` 4 passed,
    `test_edge_compose` 28 passed.
- A mutation pass of eight changes; each failed at least one test.
- CI: read at the boundary and recorded in `docs/build/runs/M4c.4b.md` § Evidence report.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
