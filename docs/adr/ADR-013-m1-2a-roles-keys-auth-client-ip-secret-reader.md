# ADR-013: M1.2a: migration 0002, the key store and mint function, the authentication outcome, the client-IP helper and `config/edge.toml`, and the in-process secret-file reader

- **Status:** Accepted
- **Date:** 2026-12-04
- **Ticket:** M1.2a
- **Requirement ids:** REQ-B1-02, REQ-B1-03, REQ-B1-44, REQ-C1-22, REQ-C6-09, REQ-C6-10, REQ-C6-12, REQ-C6-16, REQ-F1-08, REQ-F2-11, REQ-F2-15
- **Spec:** Part 01 §1.3.2 to §1.3.4; Part 03 §3.2.3, §3.9.6; Part 05 §5.1.1; Part 08 §8.3, §8.5, §8.6; Part 09 §9.6, §9.8; Part 11 §11.1, §11.2, §11.7

## Context
M1.2a is the first ticket whose requests touch the database as an application role. It also introduces the first
secret any service reads. The contract gives it five decisions, and later tickets build on each one:
- migration 0002;
- the key store and the mint function, which M4b.2's console reuses;
- the authentication outcome that later admission steps read;
- the one client-IP helper and `config/edge.toml`, which M1.2b and M3.6 extend;
- the secret-file reader, through which every later consumer reads.
The spec states each one's rules but not their code shape. It also does not say how the local stack gets an app key,
or what an application built without a key store should do.

## Decision
1. **Migration 0002** (`es/db/migrations/0002_roles.sql`).
   - Creates `es_api` and `es_worker` only when absent, in one `DO` block. Roles belong to the cluster, so a test
     template or a second database on the same server finds them already made.
   - Both are `LOGIN` with every elevated attribute off.
   - Both get `SELECT, INSERT, UPDATE, DELETE` on every table in `public`, plus the same as default privileges for
     tables `es_owner` creates later.
   - `es_api` loses `UPDATE`/`DELETE` on `suppressions` and `audit_log`. It gets back column `UPDATE` of `origin_path`,
     `origin_offset` and `origin_length` (Q-73's erase).
   - `MAINTAIN` on `outlet_window_stats` for both roles.
   - Both roles may read `schema_migrations` but not write it. It is the runner's record and `es_owner` alone
     migrates; a role that could delete or rewrite a row would make the next `migrate` re-run or refuse a file.
   - §5.1.1's settings on `es_api`: `work_mem` 64MB, `max_parallel_workers_per_gather` 1, `jit` off.
   - No password is set: no secret goes in the repository (I-8). Production sets them from `es-db` (D-M1.2a-1).
   - `tests/db/test_roles.py` derives the expected privilege matrix from the catalog, so a table that a later
     migration adds is covered without editing the test.
2. **Keys** (`es/shell/keys.py`).
   - Format: `esk_`, then 43 base62 characters from 256 random bits, then a 6-character base62 CRC32 of those 43
     characters, all left-padded with `0`.
   - The display prefix is the first 12 characters. The stored hash is SHA-256 of the UTF-8 key: no pepper, no slow
     hash, never normalized.
   - `well_formed` checks format and checksum without touching the database.
   - `KeyRecord.usable_at(now)` refuses `revoked` and `expired`, any key at or past `expires_at`, and a `rotating`
     key at or past `grace_until`. Time comes from the injected clock, so authentication never waits for the daily
     job.
   - `PgKeyStore.lookup` runs §8.3's one statement on an autocommit pool. Nothing caches a key.
   - `mint_key(conn, account_id=, name=, scopes=, expires_days=)` is the one create path. It runs in one transaction
     and locks the account row `FOR UPDATE`.
   - The cap is `keys_active` from `config/quotas.toml` for the account's plan, counted over keys whose status is
     `active`.
   - `MintedKey` holds the secret once; its `repr` omits it. M1.2b adds the `key_mint` GCRA class at this function.
3. **The authentication outcome** (`es/shell/auth.py`).
   - Steps 4 to 7 install on M1.1a's chain. From step 4 on, `ctx.extras["auth"]` is an `AuthOutcome` with four
     fields: whether a Bearer credential was presented, the hash of a well-formed key, the `KeyRecord` once step 5
     succeeds, and the refusal slug.
   - Later steps read it, including after a refusal. M1.2b's failed-auth throttle counts a 401 that carried a
     credential, and its exemption map keys on (address, key hash). M3.1 settles against the key and the account.
   - Every 401 carries `WWW-Authenticate: Bearer realm="episteme-search"`.
   - Step 7 passes EP-18, whose scope is per tool (M4a.5).
   - A database error in step 5 is the chain's 503.
   - `create_app` always installs these steps. An application built without a store (an OpenAPI-only build) gets
     `_NoKeyStore`, whose lookup raises. So an authenticated request is a 500 there, never served unchecked.
   - `ApiState.keys` exposes the store.
4. **Client IP and `config/edge.toml`** (`es/shell/client_ip.py`, `es/config/edge.py`, `es/api/__main__.py`).
   - The service starts with `python -m es.api`: uvicorn with two workers, uvloop, no access log, and
     `proxy_headers` on.
   - Uvicorn trusts forwarding headers only from `config/edge.toml` `[client_ip] forwarded_allow_ips`. That is the
     proxy's fixed address (`172.30.0.2`, which both Compose files pin; a test ties the three together).
   - `client_ip(scope)` reads `scope["client"]` and nothing else. IPv4 is keyed on the full address, IPv6 on its /64,
     and an IPv4-mapped peer is treated as IPv4.
   - A non-global address returns `None`. In production the request then logs `client-ip-lost`, unless its path is
     in `quiet_paths` (`/healthz`). The event names no address.
   - The per-IP subject is `HMAC-SHA-256(ip_key, "ip:" ‖ group)[:16]`.
   - The loader refuses unknown tables and keys, a non-IP or empty allow list, and a quiet path under `/v1`.
     M1.2b adds its throttle keys to this file, and M3.6 adds `proxy_write_s`.
   - A lint row, `forwarding-headers`, fails any other read of a forwarding header or of the ASGI client address
     (`scope["client"]`, `.get("client")`, a connection's `.client`).
5. **The secret-file reader** (`es/config/secrets.py`).
   - `SECRET_FILES` is the shared path table: §9.8's secrets and each `es-app-keys` member as its own file, each with
     its consumers. `extract` consumes none; the worker holds no Anthropic key.
   - Inside a container every secret is one file under `/run/secrets/`. M4c.3a's host side writes
     `/run/es/secrets/<service>/<name>` with exactly these names.
   - `ES_SECRETS_DIR` (a directory, not a secret) points a host-run process elsewhere.
   - `require` raises `SecretMissingError` when the file is absent or empty, outside `ES_MODE=test`. `optional`
     returns `None` instead. Trailing CR and LF are stripped.
   - The api's required files (`API_SECRETS`) are checked by `start_inputs` in `python -m es.api` before uvicorn
     forks, so a missing file ends the process with exit code 2. Uvicorn's supervisor restarts a worker whose import
     fails, so a check inside the workers alone would loop and never refuse the start. `production_app` checks
     again.
   - Under `ES_MODE=test` a stand-in answers `sha256("es-test-secret:" + name)` and never opens a file.
   - `database_conninfo` appends the reading service's `es-db` password when the file exists.
   - Two lint rows: `secret-env` fails a secret read from the environment, and `secret-reader` fails any other module
     that names `/run/secrets`.
6. **`es-admin account create` and `key create`.**
   - `account create` inserts the operator's account with `tos_version = 'pre-launch'` (§8.3).
   - `key create` calls `mint_key` and prints the key alone on standard output, once. The log (standard error) and
     the audit row carry the prefix only.
   - Neither audit row names the GitHub login or id: the audit log outlives the account (§8.11).
   - `--account` takes an `acc_` id or a login that names exactly one account.
7. **The local stack.**
   - `make local-secrets` (a prerequisite of `make up`) writes random app keys under the git-ignored
     `.secrets/local/`. The directory is mode 0700; each file is 0644 so the container user can read it through the
     bind mount. The `.dockerignore` allow-list already keeps the directory out of the build context.
   - In `compose.yaml` the api connects as `es_api` with `es-app-keys.ip_key` as a file secret, and the worker
     connects as `es_worker`. `migrate` stays `es_owner`.
   - The api joins `make up`'s default services with the proxy at M4c.4a, because it shares the edge network.
     `docker compose up api` runs it now.
8. **Size.** About 1,040 product lines and 1,640 test lines, against the 1,300-line budget. The product code alone
   fits. Not split: the matrices, the key store tests and the role tests each check the one admission chain and the
   one migration this ticket writes.

## Consequences
- Every endpoint a later ticket registers inherits steps 4 to 7, the scope matrix and the suspension matrix. The
  matrices iterate the production registry.
- A malformed key costs no SQL statement. A Postgres test proves this with `pg_stat_statements`, against a positive
  control.
- A forgotten store fails closed.
- Each later secret consumer adds one table row and one `require` call. A second reader fails lint.
- The local stack now needs `make local-secrets` before `docker compose up api`; `make up` runs it.
- Production depends on M4c.3a both to write `es-db` per service and to set the role passwords (D-M1.2a-1).
- Until then the local database trusts its private network.

## Alternatives considered
- **Refusing `create_app` without a key store.** Rejected: OpenAPI generation and the registry check build an
  application with no database. The fail-closed stand-in keeps those builds working and never serves a request
  unchecked.
- **Reading the client address from `X-Forwarded-For` in the application.** Rejected: §9.6 puts the trust decision in
  uvicorn's `--forwarded-allow-ips`. A second parser would be a second place to get it wrong. The F5 cases run
  through uvicorn's own middleware instead.
- **An `es-app-keys` bundle file split in process.** Rejected: §9.8 delivers members as their own files, so a leaked
  member is rotated alone.
- **Counting `rotating` keys toward `keys_active`.** Rejected: §8.3's lifecycle table says "the successor counts
  toward `keys_active`; the rotating key does not". The count is over `status = 'active'`.
- **Adding the api to `make up`'s default services now.** Rejected for now. The api's edge network needs the
  proxy's fixed subnet, and on a machine where another network holds that range, `make up` would fail for every
  ticket. M4c.4a brings in the edge network and its proxy together.

## Revisit trigger
- A second key format or a pepper (REQ-C6-10's cross-check with Episteme changes).
- A deployment where the proxy's address is not fixed (the trust setting would need a CIDR or a hostname).
- A consumer that needs a secret outside `/run/secrets` (a host-run tool on the VM).
- `keys_active` is redefined to include `rotating` keys.
