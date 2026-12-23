# Run ledger — M4c.3a (VM bootstrap, host secrets, `/healthz`, request logs, uptime check, upgrades)

- **Spec:** `docs/tickets/60_M4c.3a__vm-bootstrap-secrets-health-logs.md` (+ Part 09 §9.1 host units, "Storage from
  containers", hardening; §9.8 whole; §9.9 `/healthz`; §9.11 request line, log path, retention, uptime check; §9.12
  Debian security, Docker, `app`, `db`, `proxy` rows; §9.13 RB-10; §9.15 REQ-D1-15, -24, -26, -28, -29; Part 03
  §3.11.2 "Serving"; Part 01 §1.13.4; Part 02 §2.12; Part 11 §11.4.5, §11.5.2, §11.6)
- **Base:** chain tip `build/m4c.2a-test-and-images-jobs-within-budget` @ 776ae97 (PR #63 merged to `main` at
  2026-12-23T08:39:10Z as 2eac0ee, gh).
- **Branch:** `build/m4c.3a-vm-bootstrap-secrets-health-logs`, created 2026-12-23T08:49:57Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-23T08:49:57Z

## Boundary read before the start

- `ci: pass #63@776ae97 (test 51286504172; images 51286504147)` (`ci-boundary.sh --ticket M4c.2a --stack`,
  2026-12-23T08:42Z).
- External state: expected, `chain-merged(M4b.4,M4c.1,M4c.2,M4c.2a)` under the pre-authorized `ext:merge-in-order`;
  `origin/main` @ 2eac0ee.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.
- Validator: 1 violation, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory while `drive-build.sh` runs
  this unit); no other violation.

## Gate status

- `Gate status: none`; `Live stage: offline-only`; `Production mutations: none`. No `pulumi`, `gcloud`, Secret Manager
  or VM call is made; the host files are installed by the operator at HUMAN-H18 under RB-10, and the drill reboot is
  M4c.10's.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the rules and every `OPEN` row. Rows that name M4c.3a as their unblocker (in scope):
D-M1.2a-1 (role passwords from `es-db`), D-M1.7a-3 (REQ-B2-31, the request log's 30 days), D-M4a.4-1 (the worker's
two keys), D-M4b.1-1 (the api's console keys and OAuth file), D-M4b.2-2 (REQ-B2-29, logs age out at 30 days),
D-M4b.4-3 (`es-legal` in the api), D-M4c.1-1 (the host's `es.clock` install; its release-contents half is M4c.4b's).
REQ-C6-15's journald case has no kind-H row (M1.2b opened none); it is discharged by a test naming the id.
D-M4c.2a-1 and -2 read the first 10 runs after PR #63; not reachable inside this ticket.

## Requirements

Stamped: REQ-B1-45, REQ-D1-15, REQ-D1-24, REQ-D1-26, REQ-D1-28, REQ-D1-29. Discharged (named): REQ-C6-15 (journald
case), REQ-B2-31 (request log TTL), REQ-B2-29 (logs age out within 30 days). Closes later (§11.1): REQ-D1-28's drill
reboot → M4c.10.

Deliverables: (1) install script and units `es-secrets.service`, `es-gcp-token.timer`, `es-stack.service`;
(2) the host side of §9.8, matched to M1.2a's path table; per-service secrets in `compose.prod.yaml`; the storage
token; (3) `/healthz`; (4) journald → Ops Agent → `_Default` 30 days, the request line, 10% sampling at ratio ≥ 1.0,
query text only there, the retention lint; (5) uptime check and `_Default` retention in `ops/infra`; (6) unattended
upgrades with the Sunday window, Docker held; Dependabot for `app`, `db`, `proxy`.

## Acceptance criteria

1. Compose (`nightly`): no secret in any `Env`; each container's secret list = §9.8's (`extract` none, worker no
   Anthropic key); shared path table tested on both sides; image scan and canary-secret log test. *(fixture-verified)*
2. `/healthz` per state. *(engineered)*
3. Mocks: uptime check; `_Default` 30 days, no sink. *(engineered)*
4. One search = one request line with §9.11's fields; journald scan; sampling at 1.0. *(fixture-verified)*
5. Sentinel query absent from usage, `spend_calls`, metrics, analytics; retention lint. *(engineered)*
6. apt check; `db` test build; Dependabot. *(engineered)*
7. Found-later clauses discharged by tests naming the ids. *(fixture-verified)*
8. Universal phase-gate AC. *(agentic)*

## Plan

- **Host side of secrets** (`ops/vm/lib/es_host/secrets.py`, `bin/es-secrets`): the host table, one row per
  (service, file), derived from the same names as `es.config.secrets.SECRET_FILES` plus the host's own
  (`probe_key`, `probe_api_key`); `es-app-keys` and `es-db` are JSON objects split into one file per member or
  role; a missing secret, version or member writes an empty file, which the reader treats as absent. Files are
  written atomically, mode 0400, owned by the reading container's uid (app 10001, db 999). A test on each side
  compares the tables. `es-gcp-token` mints the one-hour `es-app@` token by `generateAccessToken`.
- **Role passwords** (D-M1.2a-1): `es-db-roles` sets `es_api` and `es_worker` from their files as SCRAM-SHA-256
  verifiers computed on the host, so no plaintext password reaches the server or its log; `es-stack` runs it between
  `migrate` (which creates the roles) and the rest of the stack. `migrate` and the worker connect through
  `database_conninfo`.
- **Units and install** (`ops/vm/systemd/`, `ops/vm/install.sh`): Docker's packages held, the Ops Agent, `/srv`,
  host directories, journald limits, apt configuration, the release's `es/__init__.py` and `es/clock.py`.
- **`/healthz`** (`es/ops/health.py`): one statement on the api's pool; the gate from `instance_state.serving_gate`,
  the worker heartbeat from the scheduler's `last_run_at`, the ingest lag from `ingested_through`, the release from
  `ES_RELEASE` (Compose passes the app digest), `client_ip` through the helper.
- **Request line** (`es/shell/request_log.py`): JSON, one per request, §9.11's fields; `q` for EP-01 and EP-06 only;
  2xx sampled at 10% while the control file is over budget; a JSON-only handler in production.
- **Infra** (`ops/infra/es_infra/logging.py`): `_Default` 30 days, the uptime check; no sink.
- **Upgrades**: `ops/vm/apt/`, `es-reboot-window.timer` (Sunday 09:00 UTC, only when a reboot is required), the db
  Dockerfile's hold and upgrade, `.github/dependabot.yml`.
- **Compose test** (`tests/images/test_prod_compose.py`, marker `compose`, a `nightly` job): the production file with
  locally built images, the host writer over a fixture, `docker inspect`, the role passwords, the journald scan.

## Test matrix

| AC | Tests |
|---|---|
| 1 | `tests/images/test_prod_compose.py` (nightly); `tests/unit/test_host_secrets.py` (both sides of the table); `tests/unit/test_compose.py` (prod secrets per service) |
| 2 | `tests/unit/test_healthz.py` |
| 3 | `tests/unit/test_infra_logging.py` |
| 4 | `tests/unit/test_request_log.py`; `tests/db/test_query_text_stores.py`; the Compose test's scan |
| 5 | `tests/db/test_query_text_stores.py`; `tests/unit/test_log_retention.py` |
| 6 | `tests/unit/test_upgrades.py`; `tests/images/test_db_image.py` (held packages) |
| 7 | the tests above, naming REQ-C6-15, REQ-B2-31, REQ-B2-29 |

## Progress

- 2026-12-23T08:49:57Z — orient, deferrals, spec and anchors read; plan recorded.
- 2026-12-23T09:05Z — host side, units, install script, Compose, `/healthz`, the request line, the program's two
  resources, upgrades and Dependabot written. Names differ from the plan: the program module is
  `ops/infra/es_infra/observability.py` and its test `tests/unit/test_infra_observability.py`. The install test is
  `tests/unit/test_vm_install.py`, and the db image's upgrade test is in `tests/images/test_db_image.py`.
- 2026-12-23T09:12Z — `tests/db/test_query_text_stores.py` caught a real defect: EP-01's `q` is `parsed.query.q`
  and EP-06's question `parsed.body.question`, not top-level fields. Fixed (`QUERY_FIELDS` holds part and field), with
  a test against the production request models.
- 2026-12-23T09:15Z — gap found while building: a new `es-db` version would never reach `es_owner`, so `migrate`'s
  TCP login would fail. `es-db-roles` now takes roles: `es_owner` before `migrate`, the application roles after.
- 2026-12-23T09:17Z — Compose test green locally (3 tests). Two adjustments for the local run: a named volume for
  the db (Docker Desktop shares no `/srv`), and `ES_COMPOSE_LOG_DRIVER=local` (Docker Desktop has no journald).
- 2026-12-23T09:20Z — first full run: `make contract` green. `make canary` had 5 failures: the query canary is now in
  the request line by design, and `/healthz` and the request line's sink had no canary case. Fixed in
  `tests/canary/test_canaries.py` and `tests/canary/coverage.py`.
- 2026-12-23T09:27Z — fresh-context review (Pass 2 and the gap walk; spec, diff and ledger only): 2 blockers, 13
  should-fixes and nits, every one addressed (§ Review).
- 2026-12-23T09:55Z — `make pytest` with 2 workers: 1 failure. `tests/db/test_ask_turn.py` had the same cause as the
  canary failures; fixed, 23 passed. The 4-worker runs lost 632 to 668 tests each to `server closed the connection
  unexpectedly` at connect. The server never restarted and logged nothing; this is the host-load flake of the earlier
  runs (M4b.2, M4c.2a), at load averages 5 to 7. The 2-worker run had no connection error.
- Local images were deleted twice during the run by something else on the host that prunes unused images. Each
  test that needed them rebuilt them first.

## Gap table

| item (spec §) | required layer | achieved layer | status | evidence | note |
|---|---|---|---|---|---|
| D1 install script and units (§9.1, §9.13 RB-10) | engineered | engineered | met | `ops/vm/install.sh`; `ops/vm/systemd/es-{secrets,gcp-token,stack}.*`; `ops/vm/tmpfiles/es.conf`; `tests/unit/test_vm_install.py` (files, imports with each unit's own environment, order, tmpfiles, `RequiresMountsFor`, timers) | live boot: D-M4c.3a-2 |
| D2 host side of §9.8; per-service secrets; storage token (REQ-D1-15) | engineered | fixture-verified | met | `ops/vm/lib/es_host/{secrets,google,gcp_token,db_roles}.py`; `compose.prod.yaml`; `tests/unit/test_host_secrets.py` (the shared table on both sides); `tests/images/test_prod_compose.py` | journald driver run: D-M4c.3a-1 |
| D3 `/healthz` (§9.9; REQ-D1-26) | engineered | fixture-verified | met | `es/ops/health.py`; `es/api/app.py` `_health_route`; `tests/unit/test_healthz.py`; `tests/db/test_health_reads.py`; the Compose test's 200 with the release | |
| D4 logs: journald, Ops Agent, `_Default` 30 d, the request line, sampling, query text only there, retention lint (REQ-D1-24, REQ-B1-45) | fixture-verified | fixture-verified | met | `es/shell/request_log.py`; `ops/vm/ops-agent/config.yaml`; `ops/vm/journald/es.conf`; `tests/unit/test_request_log.py`, `test_ops_agent.py`, `test_log_retention.py`; `tests/db/test_query_text_stores.py`; `tests/canary/test_canaries.py` | agent's acceptance live: D-M4c.3a-2 |
| D5 uptime check and `_Default` retention in the program (REQ-D1-24, -26) | engineered | engineered | met | `ops/infra/es_infra/observability.py`; `tests/unit/test_infra_observability.py` | |
| D6 upgrades and Dependabot (REQ-D1-28 offline, REQ-D1-29) | engineered | engineered | met-differently (ADR-074) | `ops/vm/apt/*`, `es-reboot-window.*`, `docker/db/Dockerfile`, `.github/dependabot.yml`; `tests/unit/test_upgrades.py`; `tests/images/test_db_image.py::test_the_build_upgrades_the_os_packages_and_holds_postgresql` | only `postgresql-18` held: pgvector is built from source in the base, no package to hold. The rebuild is Dependabot's weekly digest bump, as REQ-D1-29 reads |
| AC-1 `docker inspect`, secret lists, shared table, image scan, canary-secret log test | fixture-verified | fixture-verified | met-engineered(D-M4c.3a-1) | `tests/images/test_prod_compose.py` (4 passed locally at 2026-12-23T09:39:32Z); `tests/unit/test_host_secrets.py` | on `main`: D-M4c.3a-1 |
| AC-2 `/healthz` per state; no secret; a stale worker | engineered | engineered | met | `tests/unit/test_healthz.py` (11 tests, a hung database included) | |
| AC-3 mocks: uptime check; `_Default` 30 days, no sink | engineered | engineered | met | `tests/unit/test_infra_observability.py` | |
| AC-4 one request line per search; journald scan; sampling at 1.0 | fixture-verified | fixture-verified | met-engineered(D-M4c.3a-1) | `tests/unit/test_request_log.py` (sampling, fields, `q`, units, redaction); the Compose test (one line, the scan for QUERY, BODY, KEY, TOKEN, SECRET and the OAuth code) | journald driver: D-M4c.3a-1 |
| AC-5 sentinel query absent from usage, `spend_calls`, metrics, analytics; retention lint | engineered | engineered | met | `tests/db/test_query_text_stores.py`; `tests/canary/test_canaries.py`; `tests/unit/test_log_retention.py` | |
| AC-6 apt check; `db` test build; Dependabot | engineered | engineered | met | `tests/unit/test_upgrades.py`; `tests/images/test_db_image.py` (run on `es-db:m4c3a`; fails on an image built without the upgrade) | |
| AC-7 REQ-C6-15 journald case, REQ-B2-31, REQ-B2-29 by tests naming the ids | fixture-verified | fixture-verified | met-engineered(D-M4c.3a-1) | `tests/images/test_prod_compose.py` (REQ-C6-15); `tests/unit/test_log_retention.py`, `tests/unit/test_infra_observability.py` (REQ-B2-31, REQ-B2-29); D-M1.7a-3 DONE, D-M4b.2-2 annotated (Caddy half is M4c.4a's) | live read: GATE-G3 row 14 |
| AC-8 the universal phase-gate AC | agentic | agentic | met | this ledger; `docs/adr/ADR-074-…`; DEFERRALS; BUILD_INDEX and LEDGER at closeout | |
| Out of scope: `es-ops-check.timer`, alerts, hot-set metric (M4c.3b); Caddyfile, `es-edge`, proxy logs (M4c.4a); `es-deploy`, release contents (M4c.4b) | — | — | met | none built; the proxy is only left out of the Compose test; `/opt/es/current` is the interface `es-deploy` will write (ADR-074 decision 4) | |
| I-1, I-8, I-9, I-10, I-12 | engineered | fixture-verified | met | no body text in a log (canary, Compose scan); secrets only as tmpfs files (Compose `Env` check, image scan); query text only in the request line; `/healthz` outside the registry and OpenAPI; host tools read `es.clock` | |
| Size budget (≤ 1,300) | — | — | EXCEEDED, not split | 2,534 changed lines without `docs/` (1,234 product and host, 1,300 tests); one context sufficed | as M4c.1 and M4b.4 |
| Operating clauses: no merge, no `deploy.yml` start, no paid call, no production mutation, no personal data | — | — | met | no `pulumi`, `gcloud`, Secret Manager or VM call; the worker in the Compose test runs in `drill` mode; fixture secrets only | |

## Review

Pass 1 (mechanical): ruff, `ruff format`, mypy (704 files), `tests.lint` (every rule), shellcheck on `install.sh`
and `es-stack`. All clean.

Pass 2 was a fresh-context sub-agent given the contract, the spec sections, the diff and this ledger. Each finding and
what was done:

| # | finding | fix | test |
|---|---|---|---|
| B1 | `/run/es` absent at boot: `ProtectSystem=strict` units with `ReadWritePaths=/run/es` fail 226/NAMESPACE | `ops/vm/tmpfiles/es.conf`, installed, `systemd-tmpfiles --create` | `test_vm_install.py::test_the_runtime_directories_the_units_write_exist_at_boot` |
| B2 | `/srv/pgdata` root 0700: postgres (999) cannot traverse it | `install -d -o 999 -g 999` | `test_vm_install.py::test_the_stack_needs_es_data_mounted_and_the_timers_run_from_the_install` (static); live: D-M4c.3a-2 |
| 3 | §8.4's whole-message redaction can cut the JSON line (`cookie:` in a query) | `q` redacted in place, record marked redacted | `test_request_log.py::test_a_redacted_query_keeps_the_line_one_json_object`, `::test_the_production_handler_redacts_a_key_sent_as_query_text` |
| 4 | no mount dependency: an empty cluster on the boot disk if `es-data` is missing | `RequiresMountsFor=/srv` | as B2 |
| 5 | `/healthz` waits on the console status line's pool read (30 s) | status line skipped for `/healthz`; the whole read bounded | `test_healthz.py::test_a_hung_database_…`, `::test_healthz_does_not_wait_on_the_console_status_line` |
| 6 | MCP units logged as 0 (the twin context); units untested | a `Units` holder carried into the twin | `test_request_log.py::test_mcp_is_its_own_surface_and_a_tool_calls_units_…`; `tests/db/test_metering.py::test_the_request_line_logs_the_units_the_usage_event_recorded` |
| 7 | a malformed bundle left a part-rotated set | fetch and check all, then write | `test_host_secrets.py::test_a_malformed_bundle_fails_…` (the last good files stay) |
| 8 | timers idle until a reboot | `systemctl start` of the three timers | as B2 |
| 9 | request lines on stderr: priority 3, error severity | standard output | `test_request_log.py::test_the_production_handler_writes_the_line_alone_…` |
| 10 | the db upgrade test needed a history entry (none on a quiet week) | `apt-get --simulate upgrade` shows 0 upgraded | `tests/images/test_db_image.py::test_the_build_upgrades_…` (fails on an image built without the upgrade) |
| 11 | no image scan; no body or token canary | image scan, a refused POST with a body canary, a token canary file | `tests/images/test_prod_compose.py` |
| 12 | `/healthz`'s statement and `ready` never run for real | a `tests/db` test as `es_api`; the Compose test opens the gate and expects 200 with the digest | `tests/db/test_health_reads.py`; the Compose test |
| 13 | size budget | recorded: EXCEEDED, not split (§ Gap table), as M4c.1 and M4b.4 | — |
| 14 | closeout pending | DEFERRALS rows, this ledger, BUILD_INDEX and LEDGER at closeout | `check-build-memory.sh` |
| nits | the warning on `es.request`; CR/LF in `es-db`; a failed `ALTER` logged with its verifier; redirects past the host pin; Docker's key unchecked; `blkid`'s exit codes; journald's rate limit; ADR wording | all applied | `test_host_secrets.py`; shellcheck |

A second pass by the same reviewer re-read the fixes. It confirmed findings 1 to 14 fixed, except 13, which is
recorded. Its three small points (the `blkid` exit code 8, an over-broad name in the image scan, no test of stdout)
were fixed after it.

Not changed, by decision:
- Secret Manager's 400 still reads as "no enabled version" (a disabled or destroyed one).
- The body canary rides a refused POST, not an accepted Ask: an accepted Ask would call Anthropic with a fixture key
  from the Compose test.
- MCP lines carry no `q` (ADR-074 decision 7).

## Evidence log

All local, on this branch's working tree; the fresh test server is `make testdb ES_TEST_DB_PORT=55461`, from the pin.

- `uv run --no-sync ruff check .` / `ruff format --check .`: clean. `make mypy`: no issues in 704 files.
  `make lint-harness`: clean. `shellcheck ops/vm/install.sh ops/vm/bin/es-stack`: clean.
- `make pytest PYTEST_WORKERS=2` (2026-12-23T09:55:09Z): 5,506 passed, 4 skipped, 1 failed
  (`tests/db/test_ask_turn.py::test_text_of_a_turn_reaches_claude_and_no_store_log_or_metric`, the question now in
  EP-06's request line). After the fix, the file passed alone (23 passed). The serial leg
  `tests/pipeline/test_poller.py` passed (22, 2026-12-23T09:55:57Z).
- Final `make pytest PYTEST_WORKERS=2` after every fix, on a fresh test server (2026-12-23T10:03:31Z to
  10:10:45Z): 5,507 passed, 4 skipped, 0 failed, no connection error; the serial leg 22 passed.
  `make canary` after it (10:14:41Z): 16 passed. mypy then found one error in the new stdout test (`Handler` has
  no `stream`), fixed with an `isinstance` check; the file passed (14).
- Three `make pytest` runs at 4 workers (09:23Z, 09:30Z, 09:45Z) each lost 632 to 668 tests to `server closed the
  connection unexpectedly` at connect. The server logged no crash or restart, `TIME_WAIT` was 16, and the load
  average was 5 to 7. This is the host-load flake of M4b.2 and M4c.2a; the 2-worker run had no connection error.
- `make contract` (09:45Z): green, `shapes: ok`. `make canary` (09:45:56Z): 16 passed.
- `tests/images/test_db_image.py::test_the_build_upgrades_the_os_packages_and_holds_postgresql` on `es-db:m4c3a`,
  built from the branch: passed. On the older `es-db:local`, built without the upgrade: failed
  (`apt-mark showhold` empty), so the test reads the change.
- `ES_COMPOSE_LOG_DRIVER=local ES_APP_IMAGE=es-app:m4c3a ES_DB_IMAGE=es-db:m4c3a uv run --no-sync pytest -m compose
  tests/images/test_prod_compose.py` (2026-12-23T09:39:32Z): 4 passed (`Env` and secret lists, role logins, `/healthz`
  503 then 200 with the digest, the 303 sign-in, one request line, the canary scan, the image scan).
- `check-build-memory.sh .`: 1 violation, `docs/build/LEDGER.md.drive-lock` (the loop's lock directory), as at the
  start.
- CI on the PR: § Evidence report.

## Evidence report

See `docs/build/pr/M4c.3a.md` (the PR body): the deliverables, the verdicts, the deviations, the review and the
verification summary.

- **Verdicts:** AC-2, AC-3, AC-5, AC-6 and AC-8 met. AC-1, AC-4 and AC-7 met-engineered(D-M4c.3a-1): the journald
  leg is the first `nightly` `compose` run on `main`. The host side live on `es-vm` is D-M4c.3a-2 (M4c.10).
- **Size budget:** exceeded, not split (§ Gap table).
- **Deferrals:** closed D-M1.2a-1, D-M1.7a-3, D-M4a.4-1, D-M4b.1-1, D-M4b.4-3. Opened D-M4c.3a-1, D-M4c.3a-2. Noted,
  still OPEN: D-M4b.2-2 (its Caddy half is M4c.4a's), D-M4c.1-1 (its release half is M4c.4b's).
- **PR:** #64, base `main` (PR #63 merged to `main` as 2eac0ee; `main` holds this branch's base 776ae97).
- **ci:** pass #64@4e4d1d5 (images 51307100261; test 51307100063; eval-replay 51307100049), read by
  `ci-boundary.sh --pr 64 --stack` at 2026-12-23T10:25Z. `images` took 8m48s and `test` 8m13s. Both are single
  runs that D-M4c.2a-1 and D-M4c.2a-2 do not read: those rows read the first 10 runs after PR #63 landed.
- **Outcome:** done. next → M4c.3b.
- **Closed:** 2026-12-23T10:26:06Z
