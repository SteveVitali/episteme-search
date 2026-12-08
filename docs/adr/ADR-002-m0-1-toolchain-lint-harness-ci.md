# ADR-002: The M0.1 toolchain: lock, lint harness, socket guard, clock, Compose and the workflow set

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.1
- **Requirement ids:** REQ-C1-01, REQ-C1-02, REQ-C2-01, REQ-D2-01, REQ-E1-02, REQ-E1-03, REQ-E1-09, REQ-E1-10, REQ-E1-21
- **Spec:** Part 03 §3.1, §3.1.1; Part 09 §9.4, §9.8, §9.9; Part 10 §10.1; Part 11 §11.3, §11.4.1 to §11.4.5, §11.6, §11.14; Appendix G

## Context
M0.1 turns the empty repository into the one Python 3.14 project of §11.3. Its contract (Notes) names the
decisions it owns, which every later ticket reuses rather than forks (§11.2, "the earlier one owns it"): the lint
harness and its rule table; the dependency set and the lock; the directories of `network` tests and the marker
audit; the `es.clock` interface; the Compose files' structure and entry-module names; the workflow files; the
minutes-throttle function. The spec fixes what each must achieve but not every mechanism, and several places leave
a choice (where a dev-only tool lives, how a release names its digests, what the minutes report can read).

## Decision
1. **Project and lock.** One uv project, `requires-python = "==3.14.*"`, `.python-version` 3.14. It is a *virtual*
   project (`[tool.uv] package = false`): nothing is built from the tree, so every installed file is a hashed wheel
   from `uv.lock` and no unlocked build backend runs; code runs from the repository root (`python -m es...`; the
   image sets `PYTHONPATH=/app`). Direct dependencies are exact `==` pins equal to §11.3's lock baseline; extras
   `dev`, `eval`, `ops`. `google-genai` is pinned at 3.7.0 (Appendix G's M0.1 item; answer in `runs/M0.1.md`).
   `dev` adds `pyyaml` and `types-pyyaml` for the workflow tests (pyyaml was already in the lock through voyageai).
2. **One lint harness**, `tests/lint/harness.py`, run by `make lint-harness` (part of `make lint` and a step of
   `test`). Its rule table `RULES` holds §11.3's machine-checked rows: `import-anthropic` (every Python file but
   `tests/`, allowed in `es/llm/`; tests are out of scope so a fake may use the SDK's types, and never ship), `import-eval-vendors`
   (`openai`, `google.genai`; every Python file outside `eval/`), `import-ingest` (`warcio`, `lxml` under
   `es/ingest/`), `clock` and `layout`. Imports are read from the AST, including `importlib.import_module` and
   `__import__` with a literal name. Later rules are new rows here. It lives under `tests/` because it is dev-only
   and `tests/` never enters the image.
3. **Clock.** `es/clock.py` defines the `Clock` protocol (`now()` aware UTC, `today()`), `SystemClock` /
   `SYSTEM_CLOCK`, and `FakeClock(start)` with `advance(delta)` (forward only) and `travel_to(instant)` (either
   way); naive instants are refused. Code receives a clock object. Tests get a `clock` fixture at a fixed synthetic
   instant. The clock lint resolves import aliases and refuses §11.3's six names (and imports of them) anywhere in
   `es/` but `es/clock.py`; it also refuses the bare spellings §11.3 uses when their base was not imported, and
   their kin (REQ-E1-21): `uuid.uuid1`/`uuid.uuid7`; `time.gmtime`, `localtime`, `ctime`, `asctime` and
   `strftime` without a time argument; `time.clock_gettime(_ns)` on a wall clock id. So `es/ids.py`'s UUIDv7
   takes its instant from a clock object. `time.monotonic` stays allowed.
4. **Socket guard** (`tests/support/netguard.py`, a pytest plugin): a session fixture patches `socket.socket.connect`,
   `connect_ex`, `sendto` and `socket.getaddrinfo`; loopback (IPv4, IPv6, IPv4-mapped, `localhost`) and `AF_UNIX`
   pass; anything else raises `SocketBlockedError`, deliberately not an `OSError` so retry loops do not swallow it.
   The guard is lifted only for a test marked `network`. uvloop resolves and connects inside libuv, out of the
   guard's sight, so `uvloop.new_event_loop`, `uvloop.run` and `uvloop.Loop` refuse too; tests run on the
   standard-library loop. **`network` tests live only in
   `tests/network/extraction_gate/`, `tests/network/eval_replay/` and `tests/network/nightly/`**, one directory per
   job that selects the mark; the marker audit (a `tryfirst` collection hook, so it sees tests before `-m`
   deselects them) fails the session otherwise. `require_loopback_dsn(dsn)` is the check M0.2's database fixture
   calls; it reads `PGHOST`/`PGHOSTADDR` as libpq does and refuses `service=`/`PGSERVICE` DSNs, whose host it
   cannot see. A second marker, `image`, holds the tests that need the built images; the default selection excludes
   both (`-m "not network and not image"`).
5. **Images.** The app `Dockerfile` installs the product set only (`uv sync --locked --no-build --no-dev`, no
   extras) on `python:3.14-slim-trixie` by digest, copies `es/` only, and runs as uid 10001; `.dockerignore` is a
   deny-all allow-list, so `eval/`, `tests/` and `ops/` cannot enter the context. `docker/db/Dockerfile` is the
   one pin of §3.1's base digest and bakes `ops/postgresql.conf` in, started with `config_file=`; tests and
   workflows read the digest from that file (`tests/support/pins.py`).
6. **Compose.** Both files carry the six services of §3.1 with the commands it names: `python -m
   es.ops.migrate_and_gate`, `uvicorn es.api:app` (2 workers, uvloop, port 8000), `python -m es.worker`,
   `python -m es.extract`. Networks per Part 09 §9.4: `edge` (subnet 172.30.0.0/24, `proxy` at 172.30.0.2, `api`)
   and `data` (`db`, `migrate`, `api`, `worker`); `extract` has `network_mode: none`, a read-only root, no
   capabilities, uid 10002, no secret, and a tmpfs socket volume at `/run/extract` shared with `worker`. The proxy
   is `caddy:2.11.9` by digest in both files. `compose.prod.yaml` takes a release's values from `ES_REGISTRY`,
   `ES_APP_DIGEST` and `ES_DB_DIGEST` (Part 09 §9.9: `es-deploy <app digest> <db digest> <git_sha>`); M4c.4b binds
   them in its release path, and may rename them. It uses `journald` and one file secret (`es-db` for `db`);
   M4c.3a owns the host files and the per-consumer secrets. `compose.yaml` builds both images from this tree, uses
   Docker's default log driver (journald is the VM's), binds published ports to 127.0.0.1, and lets `db` trust
   connections, so no password exists anywhere.
7. **Workflows.** `ci.yml` (job `test`), `images.yml` (job `images`, path-filtered) and `nightly.yml` (jobs
   `minutes` and `nightly`), all on `ubuntu-24.04`, actions pinned by commit SHA, read-only permissions, a
   concurrency group per ref with `cancel-in-progress`. `test` triggers on every pull request and on pushes to
   `main` (not on every branch push, which would run each pull-request push twice and double §11.6's minutes).
   Its steps are Makefile targets, so `make test` is the same list. The docs-only skip is a first step
   (`ops/ci/docs_only.py`) whose output gates every later step, so the job itself reports success; a job-level
   condition would leave the required check "skipped". `images` wires `caddy validate` and `nft -c` behind
   `hashFiles` conditions, so they run once M4c.4a's files exist.
8. **Minutes throttle.** `ops/ci/minutes.py` holds the one decision function, `decide(now, month_minutes,
   main_changed, event)`: above 1,800 minutes in the UTC month, a scheduled heavy job runs only on Mondays; it runs
   only when `main` changed since its last run whose work job succeeded (a throttled run does not count). M1.10's
   scheduled `eval-replay` calls the same script with `--workflow eval-replay.yml`. Minutes are summed from the
   jobs API with the workflow's own read token (each job rounded up to a whole minute, as Linux jobs are billed).

## Consequences
- Later tickets add rows to `RULES`, steps to the three workflows and targets to the Makefile; none adds a second
  harness, lock or workflow for the same job.
- The minutes report counts **this repository's** minutes only. The included minutes are shared by the account's
  private repositories, and the account billing endpoint needs a user token that CI may not hold (I-8; manifest
  Open problems 5). The throttle can therefore start later than the account total warrants; the operator's
  monthly billing view remains the authoritative figure.
- `make up` starts `db` only and runs its startup test; the other services join as their modules land.
- A virtual project has no console scripts; a later command (`es-admin`, `es-eval`) is a `python -m` module or
  revisits decision 1.
- The test suite needs the Docker CLI (not a daemon) for the Compose tests; the `image` tests need a daemon and
  run in `images` and `make up`.

## Alternatives considered
- A built package (hatchling or uv_build): gives console scripts, but runs an unlocked build backend; rejected
  for "all wheels verified" (§3.1.2).
- Running `test` on every push of every branch: literal to §11.6's table, but every pull-request push would run
  twice; rejected on minutes (Q-59).
- Account-level minutes through the billing API: needs a user token in CI; rejected (I-8).
- The startup test in `test`: `test` has no built `db` image until M0.2 sets up its database service; it runs in
  `images` and `make up`, where the image is built.

## Revisit trigger
A later ticket needs a console script or an installed package; GitHub exposes account minutes to a workflow
token; the operator reports the throttle firing late against the billing view; M4c.4a or M4c.4b changes the
networks, the proxy pin or the release variables; a `network` test needs a home outside `tests/network/`.

Superseded in part by ADR-027 (2026-12-08)
