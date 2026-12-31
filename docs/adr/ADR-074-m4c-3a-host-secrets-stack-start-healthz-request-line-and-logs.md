# ADR-074: M4c.3a: the host side of the secrets, the stack's start order, `/healthz`'s reads, the request line, the log path and the upgrade units

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.3a
- **Requirement ids:** REQ-B1-45, REQ-D1-15, REQ-D1-24, REQ-D1-26, REQ-D1-28, REQ-D1-29; discharged here: REQ-C6-15
  (journald case), REQ-B2-31 (the request log's 30 days), REQ-B2-29 (logs age out within 30 days)
- **Spec:** Part 09 §9.1 (host units, "Storage from containers"), §9.8, §9.9, §9.11, §9.12, §9.13 RB-6 and RB-10;
  Part 03 §3.11.2 "Serving"; Part 02 §2.12; Part 11 §11.5.2, §11.6

## Context

The contract (`docs/tickets/60_M4c.3a__vm-bootstrap-secrets-health-logs.md`) gives this ticket several decisions: the
host units and the install script, the host side of the secret layout matched to M1.2a's reader, how `/healthz` learns
the release digest (M4c.4b's `es-deploy` waits on it), and the request line's shape (M4c.3b's checks read it). Building
them showed three gaps in `compose.prod.yaml` from before this ticket:
- no service had `ES_DATABASE_URL`, and `db` had no `POSTGRES_USER`, so the superuser would have been `postgres`, not
  `es_owner` (§3.2.3);
- `migrate` and the worker connected without `database_conninfo`, so they would have sent no `es-db` password;
- no role but `es_owner` would ever get a password (D-M1.2a-1).

## Decision

1. **The secret files on the host.** `es-secrets.service` (`es_host.secrets`) writes
   `/run/es/secrets/<consumer>/<file>`: one row per (consumer, file) of `es.config.secrets.SECRET_FILES`, plus the
   host's own `probe_key` and `probe_api_key` under `host/`. A test compares the two tables.
   - `es-app-keys` is a JSON object, one file per member. `es-db` is a JSON object keyed by role
     (`es_owner`, `es_api`, `es_worker`): `db`'s and `migrate`'s file holds `es_owner`'s password, the api's
     `es_api`'s, the worker's `es_worker`'s.
   - A secret with no version, or a member that is not set, gives an empty file, which the reader treats as absent:
     the api answers 503 on `/auth/github/*` until the OAuth file holds the app's values.
   - Every secret is fetched and every member checked before any file is written. A failed fetch, a bundle that is
     not JSON, or a member that is not a string fails the unit and leaves the last good run's files as they were.
   - Each file is written as `.<name>.new`, then renamed. It is mode 0400 and owned by its container's uid (app
     10001, db 999, host root). Its directory is 0700.
   - `/run` is a tmpfs, so `ops/vm/tmpfiles/es.conf` makes `/run/es` and its `secrets/` (0700), `gcp/` and
     `control/` (0755) at each boot, before any unit writes there.
   - The service reads Secret Manager's `latest` through the metadata server's token, with stdlib HTTP to three pinned
     hosts (`es_host.google`). `systemctl reload es-secrets` rewrites the files (RB-6).
2. **Compose.** Each service mounts only its own files. The secret names are `<service>.<file>`, the targets
   `<file>`, at `/run/secrets/<file>` as the reader opens them. Each service connects as its own role:
   `ES_DATABASE_URL` carries no password, and `database_conninfo` adds it from `es-db`. The superuser is `es_owner`
   (`POSTGRES_USER`, `POSTGRES_PASSWORD_FILE`). `ES_RUN_DIR` (default `/run/es`) exists only for the Compose test.
3. **Role passwords.** `es-db-roles <role>…` (`es_host.db_roles`) computes each role's SCRAM-SHA-256 verifier on the
   host (RFC 7677, 4096 iterations, a fresh salt). It sends `ALTER ROLE … PASSWORD '<verifier>'` to `psql` in
   `es-db-1` as `es_owner`, on standard input over the local socket, after `SET log_min_error_statement = panic`.
   No plaintext password is in an argument, in a statement the server could log, or in the repository, and a failed
   statement is not logged with its verifier. A file's trailing line break is dropped, as the in-process reader and
   the postgres image drop it. An empty file fails the run.
4. **`es-stack start`** runs, in order: `up --wait db`; `es-db-roles es_owner`, so a new `es-db` version reaches the
   owner `db` was initialized with; `run --rm migrate`, which creates the application roles; `es-db-roles es_api
   es_worker`; `up --detach --remove-orphans`. `stop` runs `compose stop`, so Docker does not restart the containers at
   boot before `es-secrets` has refilled the tmpfs. The applied release is `/opt/es/current`: `compose.prod.yaml` and
   `release.env` (`ES_REGISTRY`, `ES_APP_DIGEST`, `ES_DB_DIGEST`), which M4c.4b's `es-deploy` writes.
   `/etc/es/host.env`, when present, adds the operator's non-secret `ES_CCNEWS_CONTACT_URL`.
   `es-stack.service` has `Requires=` on `docker.service` and `es-secrets.service`. It has only `Wants=` on
   `es-gcp-token.service`: a failed token fails an upload, which alerts (§9.1); it does not hold the stack.
   `RequiresMountsFor=/srv` keeps it from starting without `es-data`: otherwise Docker would make an empty
   `/srv/pgdata` on the boot disk and `migrate` would build an empty database there. `/srv/pgdata` is owned by the
   db image's postgres (uid 999), which must traverse it.
5. **The storage token.** `es-gcp-token` (its timer fires at boot, then every 20 min) mints a one-hour `es-app@` token
   (`devstorage.read_write`) through `generateAccessToken`. It writes the bare token to `/run/es/gcp/token` (0400,
   uid 10001) in a 0755 directory. The directory is mounted read-only into `migrate`, `api` and `worker`, so a
   renewed file is seen at once. `/run/es/control` (M4c.3b's control file) is mounted read-only into `api` and
   `worker`.
6. **`/healthz`** (`es.ops.health`) is a route outside `/v1` and the OpenAPI document, appended after the registry's
   routes. It runs one statement on the api's pool. The whole read, the pool's wait included, is bounded at 2 s.
   The console's status line, which reads the database on other pages outside `/v1`, is not read for it.
   - The gate is `instance_state.serving_gate`. Absent means `starting`, and the gate writer is M4c.5b's restore gate.
     Before the lifespan has opened the pool, the state is also `starting`.
   - The worker heartbeat is `now() − max(schedules.last_run_at)`; `monitors_eval` and `spend_sweep` fire every
     minute. The ingest lag is `now() − instance_state.ingested_through`.
   - The release is `ES_RELEASE`, which Compose sets from the release's `ES_APP_DIGEST` and the settings check as
     `sha256:<64 hex>`. This is how `/healthz` learns the digest that `es-deploy` waits for.
   - `client_ip` comes from the one helper (§9.6).
   - A stale worker or lag changes no status; M4c.3b alerts on them. Every state other than open-and-answering is
     §9.9's 503 `service-unavailable` problem, whose `detail` is the state: `starting`, `gate closed` or `database
     unreachable`.
7. **The request line** (`es.shell.request_log`) is one JSON object per request on the logger `es.request`. Its fields
   are §9.11's, in this order: `request_id`, `account_id`, `key_id`, `endpoint_id` (the integer), `surface` (`rest`,
   or `mcp` for EP-18), `api_version`, `status`, `latency_ms`, `units`, `client_ip`. Then come `route` (the matched
   template, never the client's path; ADR-011) and `q`.
   - `q` is EP-01's `query.q` and EP-06's `body.question` only, once step 8 has parsed them. An MCP call's arguments
     are inside its JSON-RPC body, so its line carries none.
   - `q` is redacted (§8.4's `redact`) before the line is serialized, and the record is marked redacted. The
     handlers' filter redacts a whole message, and a `cookie:` in a query would cut the JSON there.
   - `units` are what the usage events recorded. The middleware puts a `Units` holder on the context, an MCP call's
     twin context shares it (`es.mcp.facade.CARRIED`), and metering adds to it.
   - While the control file is in force (the current month at 1.0 or more), a 2xx line is kept with probability 0.1
     and carries `sample_rate`; every other line is kept. The file is read at most once a minute, and an unreadable
     file keeps every line.
   - In the api process, `install_request_handler` writes the line alone (`%(message)s`) on standard output, and
     the text handlers leave it out. So the journal's `MESSAGE` is pure JSON, at priority 6, not stderr's 3: the
     line does not reach Cloud Logging as an error.
   - The line replaces the old text line on `es.api`.
8. **The log path.** journald keeps the logs on disk at most 2 GB or 7 days. dockerd writes every container's lines,
   so its burst allowance is 60,000 lines in 30 s. The Ops Agent's one pipeline is
   `systemd_journald`, which drops debug and parses `MESSAGE` as JSON. The agent's default syslog pipeline is
   emptied. The `_Default` bucket is kept 30 days (`gcp.logging.ProjectBucketConfig`), and the program has no sink.
   The uptime check is `GET https://<public host>/healthz` every 60 s with a 10 s timeout, from `USA_IOWA`,
   `USA_OREGON` and `USA_VIRGINIA`, with SSL validated, and it expects `"status":"ok"`.
9. **Upgrades.** unattended-upgrades runs daily with the Debian security origin only (`#clear` on the default list).
   Docker's five packages are `apt-mark hold` (install script) and in its `Package-Blacklist`. Its own reboot is off.
   The install script checks Docker's signing key against its published fingerprint, enables the units and starts
   the three timers.
   `es-reboot-window.timer` (`Sun *-*-* 09:00:00 UTC`, not `Persistent`) reboots only when `/run/reboot-required`
   exists. The `db` build runs `apt-mark hold postgresql-18 && apt-get upgrade`.
   Dependabot covers `docker` at `/` (app) and at `/docker/db`, `uv` at `/`, and `docker-compose` at `/` (the proxy
   digest, ignoring Caddy below 2.11.9). All run weekly.
10. **The Compose test** (`tests/images/test_prod_compose.py`, marker `compose`, the `nightly` workflow's `compose`
    job) runs `compose.prod.yaml` on the images built from the tree. The host writer runs over a fixture payload and
    the stack starts in `es-stack`'s order. The worker runs in `drill` mode (no outbound client), and the proxy is
    left out until M4c.4a. Off the VM nothing runs as root, so the files are opened to all there; their modes and
    owners are the unit test's. Docker Desktop has no journald, so `ES_COMPOSE_LOG_DRIVER=local` swaps the driver
    for a local run. The test also scans both images: no secret-named variable, and no file named as a secret file.

## Consequences

- The VM's first install (HUMAN-H18, RB-10) runs `sudo ops/vm/install.sh <release checkout>`. It needs the
  `es-data` disk, network access to Docker's and Google's repositories, and `/opt/es/current` written before
  `es-stack` can start, which is M4c.4b's `es-deploy`.
- `/healthz` answers 503 `starting` until M4c.5b's gate writes `serving_gate`, so the uptime check cannot pass on a VM
  before then. No VM runs before M4c.10.
- Left for the live run (D-M4c.3a-2): no offline validator for the Ops Agent's file, and no `Restart=` on
  `es-stack.service`; a failed start is RB-10's to rerun.
- The `pgvector` extension is built from source in the base image: there is no Debian package to hold, so it moves
  only with a base digest. §9.12's "PostgreSQL and pgvector packages held" is met by holding the one package apt
  could move, `postgresql-18`.
- The `es.api` request text line is gone. Tests that read it now parse the JSON line.
- The journald read on a real journal first happens in the `nightly` `compose` job on `main` (D-M4c.3a-1). The live
  read on the VM is GATE-G3 row 14's.

## Alternatives considered

- **One file per secret, with members parsed in-process.** Refused: M1.2a's reader opens each `es-app-keys` member as
  its own file (ADR-013 decision on `SECRET_FILES`), and a bundle in a container would give every consumer every
  member.
- **Setting the role passwords in a migration, or passing `PASSWORD 'plaintext'` to `psql`.** Refused: a migration is
  in the repository (I-8), and a plaintext statement can reach the server log on error.
- **`/healthz` reading the digest from the image or Docker's API.** Refused: the container cannot see its own image
  digest without the Docker socket. `ES_RELEASE` comes from the same `release.env` value that `es-deploy` waits for.
- **Text request lines parsed by an Ops Agent regex.** Refused: JSON is §9.11's `parse_json` and needs no parser of
  ours on the host.
- **unattended-upgrades' own `Automatic-Reboot-Time`.** Refused: it reboots on any day once an upgrade needs it.
  §9.12 fixes Sunday 09:00 UTC.

## Revisit trigger

Reopen if any of these happens:
- M4c.4b's `es-deploy` needs the release state somewhere other than `/opt/es/current`;
- M4c.5b's gate writer uses another `instance_state` key;
- a request-line field changes, since M4c.3b's checks read the line;
- Secret Manager or the metadata server's API changes the shape `es_host.google` reads;
- the `nightly` `compose` job finds that the journald driver's `MESSAGE` is not the line as written.

Superseded by ADR-095 (2026-12-31) in part, M4c.7z: decision 6, the worker heartbeat. `worker_heartbeat_age_s` is now the seconds since the later of `instance_state.worker_heartbeat` (written by the ops check's completed passes after a process's first) and the api process's start; `schedules.last_run_at`, which every new worker refreshed before it died, is no longer read.
