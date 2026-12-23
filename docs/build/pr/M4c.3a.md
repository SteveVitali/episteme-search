# M4c.3a: VM bootstrap, host secrets, `/healthz`, the request line and its log path, the uptime check, upgrades

Implements `docs/tickets/60_M4c.3a__vm-bootstrap-secrets-health-logs.md`. Spec: Part 09 §9.1 (host units, "Storage
from containers"), §9.8, §9.9 (`/healthz`), §9.11 (request line, log path, retention, uptime check), §9.12, §9.13
RB-6 and RB-10; Part 03 §3.11.2 "Serving"; Part 02 §2.12; Part 11 §11.5.2, §11.6. Decision record: ADR-074. Base:
chain tip `build/m4c.2a-test-and-images-jobs-within-budget` @ 776ae97 (PR #63 merged to `main`).

**Requirement ids:** REQ-B1-45, REQ-D1-15, REQ-D1-24, REQ-D1-26, REQ-D1-28 (offline part; the drill reboot closes
at M4c.10), REQ-D1-29.

**Clauses discharged here (named, not stamped):** REQ-C6-15's journald case (the Compose test's scan), REQ-B2-31's
TTL test of the request log (D-M1.7a-3 DONE), REQ-B2-29's "logs age out within 30 days" (D-M4b.2-2: its `_Default`
half done, its Caddy half is M4c.4a's).

**Nothing here touches a cloud or a VM.** No `pulumi`, no `gcloud`, no Secret Manager call, no paid call. The
operator installs the host files at HUMAN-H18 under RB-10.

## Summary

- **Host bootstrap** (`ops/vm/install.sh`). It installs:
  - Docker Engine and the Compose plugin, held, with the signing key's fingerprint checked;
  - the Ops Agent;
  - `/srv` from `es-data`, formatted only when it holds no filesystem;
  - the host tools under `/opt/es/host`, with the release's `es/clock.py` (D-M4c.1-1, install half);
  - the units, and the apt, journald and tmpfiles files.

  It enables the units and starts the timers. `--files-only --root` is what the install test runs.
- **Host secrets** (`es-secrets.service`, `es_host.secrets`). It writes `/run/es/secrets/<service>/<file>` from
  Secret Manager's `latest`, one file per `es-app-keys` member and per `es-db` role. It is tested against M1.2a's
  path table on both sides. Each file is mode 0400 and owned by its container's uid. The writer fetches and checks
  every secret before it writes any file.
- **Role passwords** (`es-db-roles`, D-M1.2a-1). It computes SCRAM-SHA-256 verifiers on the host and sends them on
  `psql`'s standard input. `es-stack` sets `es_owner`'s before `migrate` and the application roles' after it.
- **The storage token.** `es-gcp-token` (every 20 min) writes `es-app@`'s token, which is mounted read-only into
  `migrate`, `api` and `worker`.
- **`compose.prod.yaml`.**
  - Each service gets exactly §9.8's file secrets: `extract` none, the worker no Anthropic key.
  - Each service connects as its own role, and the superuser is `es_owner`.
  - The api gets `ES_RELEASE` from the release's app digest.
- **`/healthz`** (`es.ops.health`). It returns §9.9's body, or the 503 problem naming `starting`, `gate closed` or
  `database unreachable`. The whole read is bounded at 2 s, and a stale worker does not change the status.
- **The request line** (`es.shell.request_log`). One JSON object per request, with §9.11's fields and `route`:
  - `q` is present on EP-01 and EP-06 only, redacted before serializing;
  - while the control file is in force, 2xx lines are kept at 10% with `sample_rate`;
  - `units` comes from metering, and MCP calls included;
  - it goes to standard output, alone.
- **Logs and checks.** journald keeps 2 GB or 7 days. The Ops Agent ships journald only, parsing `MESSAGE` as JSON.
  The program sets `_Default` to 30 days with no sink, and adds the uptime check: 60 s, 3 regions, SSL,
  `"status":"ok"`.
- **Upgrades.** unattended-upgrades applies security updates only, with Docker blacklisted and held, and no reboot of
  its own. `es-reboot-window.timer` reboots on Sunday at 09:00 UTC, only when a reboot is required. The `db` build
  holds `postgresql-18` and upgrades the OS. Dependabot covers `app`, `uv`, `db` and the proxy digest (at least
  Caddy 2.11.9).
- **The `nightly` `compose` job** (`tests/images/test_prod_compose.py`). It runs `compose.prod.yaml` with the host
  writer on the images built from the tree and checks:
  - `docker inspect`;
  - the role logins;
  - `/healthz`, 503 then 200 with the release digest;
  - the 303 sign-in;
  - one request line per search;
  - the canary scan: query text only in that line, and no secret, key, token, body or OAuth code in any line;
  - the image scan.

## Fixes to earlier code found on the way

- `compose.prod.yaml` had no `ES_DATABASE_URL`, and its superuser would have been `postgres`. `migrate` and the
  worker connected without their `es-db` password.
- The request line replaces `es.api`'s text line, which held no ids, units or client IP.

## Deviations (ADR-074)

- **pgvector is not held:** the base image builds it from source, so there is no package to hold. It moves only with
  a base digest.
- **Size:** 2,534 changed lines without `docs/` (1,234 product and host, 1,300 tests), against the 1,300 budget. One
  context sufficed; the ticket was not split.

## Deferrals

- **Closed:** D-M1.2a-1, D-M1.7a-3, D-M4a.4-1, D-M4b.1-1 and D-M4b.4-3 (fixture-verified by the Compose test run
  locally).
- **Annotated, still OPEN:**
  - D-M4b.2-2: its Caddy half is M4c.4a's.
  - D-M4c.1-1: its release-contents half is M4c.4b's.
- **Opened:**
  - D-M4c.3a-1 (V): the `compose` job's first run on `main` with the journald driver.
  - D-M4c.3a-2 (V): the host side live on `es-vm` at M4c.10, with the Ops Agent's acceptance of its file.

## Review

A fresh-context review (spec, diff and ledger only) found two blockers.
- `/run/es` did not exist at boot, so `es-secrets` and `es-gcp-token` could not start. Fixed with `tmpfiles.d`.
- `/srv/pgdata` was root-owned, so postgres could not traverse it. Fixed: it is owned by uid 999.

It also found these should-fixes, all applied with tests:
- the request line's JSON cut by whole-message redaction;
- no mount dependency on `es-data`;
- `/healthz` waiting on the console status line;
- MCP units lost in the twin context;
- a partial secret rotation on a malformed bundle;
- timers not started at install;
- request lines at error severity;
- a brittle db upgrade test;
- no image scan;
- no real-database test of `/healthz`.

The run ledger lists every finding and its fix.

## Verdicts

- AC-2, AC-3, AC-5, AC-6 and AC-8 are met.
- AC-1, AC-4 and AC-7 are met-engineered(D-M4c.3a-1): their journald leg is the first `nightly` `compose` run on
  `main`.
- The size budget is exceeded and the ticket was not split: 2,534 changed lines without `docs/`, against 1,300.

## Verification

See `docs/build/runs/M4c.3a.md` § Evidence log. Local summary:
- `make lint` and mypy are clean.
- `make pytest` with 2 workers, after every fix: 5,507 passed and 4 skipped; the serial leg passed (22). With 4
  workers, the runs lost 600 to 700 tests to connection drops, the known host-load flake; the server did not restart.
- `make contract` and `make canary` are green (canary: 16 passed).
- The image tests and the Compose test (4 passed) ran on images built from the branch.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
