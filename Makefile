# Make targets of spec §11.3. Later targets (s1) arrive with their owners.
# `make test` runs the `test` job's list locally, so a red build is reproducible without CI minutes (§11.4.1);
# .github/workflows/ci.yml runs the same targets, one step each.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
UV ?= uv
RUN := $(UV) run --no-sync
ES_DB_PORT ?= 55432
export ES_DB_PORT
COMPOSE := docker compose -f compose.yaml
# Services `make up` starts (worker waits for `migrate` to exit 0). The rest of compose.yaml joins as its modules land
# (api and the proxy's Caddyfile at M4c.4a, with the edge network; extract joined at M0.6). `docker compose up api`
# runs the api now: its ip_key comes from `make local-secrets`.
UP_SERVICES ?= db worker extract
# The Postgres layer's server (spec §11.4.2): the db base image that docker/db/Dockerfile pins, read from that file,
# with durability off and the superuser named es_owner (Part 03 §3.2.3), on loopback. `make testdb-down` stops it.
# pg_stat_statements is one store for every clone: at its default 5,000 entries it fills and evicts, which lowers the
# counts some tests read while other workers add entries (ADR-050).
ES_TEST_DB_PORT ?= 55433
TESTDB := es-testdb-$(ES_TEST_DB_PORT)
ES_TEST_DSN ?= postgresql://es_owner@127.0.0.1:$(ES_TEST_DB_PORT)/postgres
export ES_TEST_DSN

.PHONY: sync lock-check ruff mypy lint-harness lint migrations worksheet-check docs testdb testdb-down pytest \
	contract mcp-conformance canary openapi schema-snapshot test up down fixtures es-eval local-secrets \
	eval-replay eval-replay-materialize eval-replay-measure

# `ops` too: the Pulumi mock suite of `test` imports pulumi and pulumi_gcp (Part 11 §11.4.5; M4c.1).
sync:
	$(UV) sync --locked --extra dev --extra ops

lock-check:
	$(UV) lock --check

ruff:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

mypy:
	$(RUN) mypy

lint-harness:
	$(RUN) python -m tests.lint

# `make es-eval ARGS="validate"`: evaluation's entry (spec §10.6), `python -m es_eval` with eval/ on the path (the
# project is virtual, so no console script is installed). No subcommand calls a vendor at M0.
es-eval:
	PYTHONPATH=.:eval $(RUN) python -m es_eval $(ARGS)

# `eval-replay` (Part 10 §10.12; M1.10): materialize the CI slice into the copy cache (the one network step, the
# archive only; `ES_CCNEWS_CONTACT_URL` set), then replay it with egress blocked against the Postgres layer's server.
# `make eval-replay-measure ARGS="--write-baseline --reason '... eval/reports/<report>'"` rewrites the baseline.
eval-replay: eval-replay-materialize eval-replay-measure

eval-replay-materialize:
	$(RUN) pytest -m network tests/network/eval_replay

eval-replay-measure: testdb
	PYTHONPATH=.:eval $(RUN) python -m es_eval replay run --dsn "$(ES_TEST_DSN)" \
	  $(if $(GITHUB_STEP_SUMMARY),--annotate --summary "$(GITHUB_STEP_SUMMARY)") $(ARGS)

# `make lint`: the static checks (ruff, mypy and the one lint harness of §11.3, the migration lint among its rows).
lint: ruff mypy lint-harness

# The migration lint (REQ-D1-20) and the 0001 hash test (§3.2.2), as their own step of `test` (§11.6).
migrations:
	$(RUN) python -m tests.lint --rule migration
	$(RUN) pytest -q tests/unit/test_migration_files.py

# The synthetic WARC fixtures and listings of spec §11.4.4, rebuilt byte for byte by their committed generator (M0.5);
# `test` checks the committed copies against a rebuild (tests/unit/test_warcgen.py).
fixtures:
	$(RUN) python -m tests.support.warcgen

worksheet-check:
	$(RUN) python docs/design/capacity/worksheet.py --check

# The docs build of Part 08 §8.9 (M4b.3; REQ-C6-26): docs/site/*.md, the reference from the OpenAPI document and the
# changelog from CHANGELOG.md into build/site/site.json (git-ignored), which the api serves; it fails on a broken
# internal link or an operation missing from the reference. The image builds the same file in its `site` stage.
docs:
	$(RUN) python -m es.console.site build

# Start (or reuse) the Postgres layer's server and print the image it runs (the CI log shows the db digest). A running
# server on another image (the pin moved since it started) is refused, not reused: `make testdb-down` first.
testdb:
	@image="$$($(RUN) python -m tests.support.pins)"; \
	if [ -z "$$(docker ps --quiet --filter 'name=^$(TESTDB)$$')" ]; then \
	  docker run --detach --rm --name $(TESTDB) --shm-size 256m --publish 127.0.0.1:$(ES_TEST_DB_PORT):5432 \
	    --env POSTGRES_USER=es_owner --env POSTGRES_HOST_AUTH_METHOD=trust "$$image" \
	    postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off \
	    -c shared_preload_libraries=pg_stat_statements -c pg_stat_statements.max=100000 >/dev/null; \
	elif [ "$$(docker inspect --format '{{.Config.Image}}' $(TESTDB))" != "$$image" ]; then \
	  echo "testdb: $(TESTDB) runs $$(docker inspect --format '{{.Config.Image}}' $(TESTDB)), not the pin $$image;" \
	    "run make testdb-down (or set ES_TEST_DB_PORT)" >&2; \
	  exit 1; \
	fi
	@for _ in $$(seq 1 90); do docker exec $(TESTDB) pg_isready --quiet -h 127.0.0.1 -U es_owner && break; sleep 1; done
	@docker exec $(TESTDB) pg_isready -h 127.0.0.1 -U es_owner
	@echo "testdb: $(TESTDB) on 127.0.0.1:$(ES_TEST_DB_PORT), image $$(docker inspect --format '{{.Config.Image}}' $(TESTDB))"

testdb-down:
	docker stop $(TESTDB) >/dev/null 2>&1 || true

# The workers of `make pytest` and `make contract` (§11.4.2: pytest-xdist, one template per worker), a fixed number
# measured on the runner (ADR-050's table). PYTEST_WORKERS=0 runs serially. A crashed worker ends the run. Not in
# pyproject.toml's addopts: the other selections are serial. In `pytest` a file stays on one worker and files start in
# collection order; in `contract` an idle worker takes tests from a busy one, as one file is two fifths of the suite.
PYTEST_WORKERS ?= 4
PYTEST_PARALLEL := -n $(PYTEST_WORKERS) --max-worker-restart=0
PYTEST_ANNOUNCE = @echo "pytest: $(PYTEST_WORKERS) worker(s) on $$(nproc 2>/dev/null || sysctl -n hw.ncpu) CPU(s)"
# Workers must not write inside the tree while a test reads every file of it (tests/unit/test_compose.py).
pytest contract: export HYPOTHESIS_STORAGE_DIRECTORY ?= $(or $(TMPDIR),/tmp)/es-hypothesis

# Files that run after the others and on no worker. test_poller.py reads a row that the worker's last hook writes, and
# stops the worker as soon as the job reads `succeeded`, a moment earlier: beside busy workers it fails nine times as
# often as alone (ADR-050).
PYTEST_ALONE := tests/pipeline/test_poller.py

# Files that start first, the longest first (ADR-073's table): a worker takes files in this order, so none of them is
# left to run alone at the end. The others keep their collection order (tests/support/order.py).
PYTEST_FIRST := tests/db/test_ask_stream.py tests/db/test_synthetic_load.py tests/db/test_limits_db.py \
	tests/unit/test_selection.py tests/db/test_summary_endpoint.py tests/pipeline/test_extract_service.py \
	tests/db/test_search_replay.py tests/db/test_suppression_reads.py tests/unit/test_job_selection.py \
	tests/unit/test_images_selection.py tests/unit/test_lint_harness.py tests/db/test_metering.py
comma := ,
empty :=
space := $(empty) $(empty)

# The default selection less the contract and canary suites, which run as their own steps (`contract`, `canary`).
pytest:
	$(PYTEST_ANNOUNCE)
	$(RUN) pytest $(PYTEST_PARALLEL) --dist loadfile --no-loadscope-reorder \
	  --start-first=$(subst $(space),$(comma),$(strip $(PYTEST_FIRST))) $(PYTEST_ALONE:%=--ignore=%) \
	  --ignore=tests/contract --ignore=tests/canary
	$(RUN) pytest $(PYTEST_ALONE)

# The contract suite of §11.5.1 (tests/contract/) and the wire-shape snapshot checks (REQ-B1-07). WIRE_BASE is the
# commit the change is compared with (CI passes the pull request's base); unset, the history leg is skipped.
WIRE_BASE ?=
contract:
	$(PYTEST_ANNOUNCE)
	$(RUN) pytest $(PYTEST_PARALLEL) --dist worksteal tests/contract
	$(RUN) python -m tests.contract.shapes check --base "$(WIRE_BASE)"

# The MCP conformance suite of Part 07 §7.9 (REQ-C5-20; M4a.5) alone: the SDK's client drives the application in
# process, and the probes' outcomes are pinned, so an SDK upgrade that changes one fails. `contract` runs it in the
# `test` job (§11.6's "Contract" row); this target is for an SDK bump. No database.
mcp-conformance:
	$(RUN) pytest tests/contract/test_mcp_conformance.py

# The canary suite of §11.5.2 (tests/canary/): the matrix over every surface, with the blurb switch off and on, and the
# coverage check. It writes the coverage and the result to CANARY_REPORT (git-ignored), which a stage's exit report
# quotes.
CANARY_REPORT ?= build/canary/report.json
canary:
	$(RUN) pytest tests/canary --canary-report "$(CANARY_REPORT)"

# Record the current OpenAPI document as the current version's snapshot, docs/api/openapi-<version>.json (refused on
# a breaking change, which needs a new dated version first).
openapi:
	$(RUN) python -m tests.contract.shapes write

# Regenerate tests/db/catalog_snapshot.json after a migration changes the catalog (REQ-F2-02).
schema-snapshot: testdb
	$(RUN) python -m tests.db.catalog --write

# The `test` job's list (spec §11.6), in its order.
test: sync lock-check lint migrations worksheet-check docs testdb pytest contract canary

# Start the local stack's db, run `migrate` (the migrations, then the policy seed) to completion, then the db startup
# test and the migrated-database check against it (M0 exit (1)). A volume initialised before M0.2 has no es_owner
# role: run `docker compose -f compose.yaml down -v` first.
# migrate, worker (and later api, extract) share the es-app:local image: it is built once, through migrate, because
# `up --build` would build it once per service in parallel and the second export collides with the first.
up: sync local-secrets
	$(COMPOSE) build db migrate
	$(COMPOSE) up --no-build --detach --wait --wait-timeout 180 $(UP_SERVICES)
	# worker's depends_on already ran migrate; this second run is a no-op that prints the schema state.
	$(COMPOSE) run --rm migrate
	ES_TEST_DSN="postgresql://es_owner@127.0.0.1:$(ES_DB_PORT)/es" $(RUN) pytest -m image \
	  tests/images/test_db_image.py tests/images/test_migrated_db.py

down:
	$(COMPOSE) down

# The local stack's app keys (Part 09 §9.8's es-app-keys members it mounts): random values, created once under the
# git-ignored .secrets/local/ and kept. The directory is 0700 (other host users stay out); each file is 0644 so the
# container user reads it through the bind mount. Production's come from Secret Manager (M4c.3a, HUMAN-H11).
# es-legal holds §8.10's placeholders: locally invented values (es.console.legal); production's are HUMAN-H13's.
LOCAL_SECRETS := .secrets/local
LOCAL_SECRET_NAMES := es-app-keys.ip_key es-app-keys.webhook_master es-app-keys.cursor_key es-app-keys.cookie_key es-app-keys.identity_key
local-secrets:
	@umask 077 && mkdir -p $(LOCAL_SECRETS)
	@for name in $(LOCAL_SECRET_NAMES); do \
	  file="$(LOCAL_SECRETS)/$$name"; \
	  if [ ! -s "$$file" ]; then openssl rand -hex 32 > "$$file" && chmod 0644 "$$file"; fi; \
	done
	@if [ ! -s "$(LOCAL_SECRETS)/es-legal" ]; then $(RUN) python -m es.console.legal local-values > "$(LOCAL_SECRETS)/es-legal" && chmod 0644 "$(LOCAL_SECRETS)/es-legal"; fi
