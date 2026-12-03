# Make targets of spec §11.3. Later targets (fixtures, openapi, canary, eval-replay, s1) arrive with their owners.
# `make test` runs the `test` job's list locally, so a red build is reproducible without CI minutes (§11.4.1);
# .github/workflows/ci.yml runs the same targets, one step each.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
UV ?= uv
RUN := $(UV) run --no-sync
ES_DB_PORT ?= 55432
export ES_DB_PORT
COMPOSE := docker compose -f compose.yaml
# Services `make up` starts. The rest of compose.yaml joins as its modules land (migrate at M0.2, worker at
# M0.3, extract at M0.6, api at M1.1a, the proxy's Caddyfile at M4c.4a).
UP_SERVICES ?= db

.PHONY: sync lock-check ruff mypy lint-harness lint worksheet-check pytest test up down

sync:
	$(UV) sync --locked --extra dev

lock-check:
	$(UV) lock --check

ruff:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

mypy:
	$(RUN) mypy

lint-harness:
	$(RUN) python -m tests.lint

# `make lint`: the static checks (ruff, mypy and the one lint harness of §11.3).
lint: ruff mypy lint-harness

worksheet-check:
	$(RUN) python docs/design/capacity/worksheet.py --check

pytest:
	$(RUN) pytest

# The `test` job's list (spec §11.6), in its order.
test: sync lock-check lint worksheet-check pytest

# Start the local stack's services and run the db startup test against it (M0 exit (1)).
up: sync
	$(COMPOSE) up --build --detach --wait --wait-timeout 180 $(UP_SERVICES)
	ES_TEST_DSN="postgresql://postgres@127.0.0.1:$(ES_DB_PORT)/postgres" $(RUN) pytest -m image tests/images/test_db_image.py

down:
	$(COMPOSE) down
