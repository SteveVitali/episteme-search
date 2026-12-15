# ADR-003: M0.2: the migration runner and entry, ids, the database harness, the migration lint and `es/config`

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.2
- **Requirement ids:** REQ-A2-10, REQ-C1-03, REQ-C1-04, REQ-C1-26, REQ-C1-27, REQ-D1-20, REQ-E1-04, REQ-E1-18, REQ-F2-01, REQ-F2-02, REQ-F2-15
- **Spec:** Part 01 §1.5.1; Part 03 §3.1, §3.2 to §3.2.4, §3.3, §3.7; Part 09 §9.9; Part 10 §10.5; Part 11 §11.3, §11.4.1, §11.4.2, §11.6, §11.7

## Context
M0.2 lands migration 0001 and what every later database ticket stands on. Its contract (Notes) names the decisions
it owns: `es/ids.py` with the prefix helpers; the runner and the entry-module contract that M4c.5b extends;
`config/policy_defaults.toml` and the seed mechanism; the clone-fixture API; `es/config/` settings; and
`config/quotas.toml` with its one loader. The spec fixes the outcomes (§3.2.2's five steps, §3.3's construction and
vectors, §11.4.2's template-and-clone harness, §9.9's expand-then-contract rule) but leaves mechanisms open: what a
`contract-after` release is, how a template is keyed, how the local superuser is named, how the entry orders steps.

## Decision
1. **Ids** (`es/ids.py`). `derived_uuid7(milliseconds, name)` builds §3.3's UUIDv7: 48 bits of milliseconds,
   version 7, then the first 74 bits of SHA-256(name) around the variant bits `10`. `url_key_hash`,
   `document_id(url_key, crawled_at)` (an aware instant; a naive one is refused), `outlet_id(domain)` (at
   `OUTLET_EPOCH_MS`) and `match_id(monitor_id, document_id)` (the document's millisecond field) follow §3.3.
   `IdPrefix` holds §1.5.1's nine prefixes; `format_id` refuses a non-v7 UUID, `parse_any_id`/`parse_id` use
   `ID_PATTERN` (§1.5.1's regex verbatim, full match) and raise `InvalidIdError` (a `ValueError`); both helpers take
   a plain `"doc"` as they take `IdPrefix.DOCUMENT`. Nothing here reads a clock: the instant is an argument.
2. **Runner** (`es/db/migrate.py`). `discover()` refuses a name outside `NNNN_<lowercase>.sql`, a duplicate number
   and a gap. `migrate(conn)` needs an autocommit connection whose role is a superuser (`rolsuper`), takes
   `pg_advisory_lock(LOCK_KEY)` (the bytes of `es.migr` as a 64-bit integer), refuses an applied file whose
   SHA-256 differs from `schema_migrations.checksum` and a pending file numbered below an applied one, then runs
   each pending file as sent bytes plus its `schema_migrations` row inside one transaction, then `RESET ALL`, so a
   file's session-level `SET` reaches neither the next file nor the seed (`DISCARD ALL` would drop the lock). A
   database **ahead**
   of the files (an applied version above the newest file) is accepted and reported in `MigrationResult.ahead`:
   a rollback runs the previous release's `migrate` against an expanded schema (§9.9), and migrations are never
   reversed. `applied_at` is the database's `now()` (I-12).
3. **Entry** (`es/ops/migrate_and_gate.py`). `STEPS` is an ordered table of `(name, step(conn) -> summary)`; `main`
   connects once with `Settings.database_url`, runs each step, prints `migrate_and_gate: <step>: <summary>`, and
   exits 1 on the first failure (`SettingsError`, `MigrationError`, `psycopg.Error`, `OSError`, `ValueError`),
   so `api` and `worker` never start on a half-prepared database. M0.2's steps are `migrate`, `seed`; M4c.5b
   inserts `gate` between them (§3.2.4: the seed runs after any restore).
4. **Policy defaults and seed** (`es/config/policy.py`). `config/policy_defaults.toml` is a flat table of
   `key = value` (scalars and arrays; a nested table is refused); M0.2 seeds `window_days = 90` and each later key
   arrives with the ticket that owns its rule. `NEVER_SEEDED = {voyage_training_opt_out_at}`: the loader and the
   seed refuse it (§3.2.4 records it, it is never defaulted). `seed_policy` inserts every key in one transaction
   with `changed_by = 'seed'`, `ON CONFLICT (key) DO NOTHING`, and returns the inserted keys; an operator's value
   is never overwritten and a deleted key is seeded again.
5. **Settings** (`es/config/settings.py`). `Settings.from_env()` reads `ES_DATABASE_URL`, a libpq URI or keyword
   DSN, and refuses a missing value, an invalid DSN (the message never echoes it) and any inline password (I-8);
   a passfile or the secret-file reader M1.2a adds carries the password. Later tickets add fields here.
6. **Quotas** (`es/config/quotas.py`, `config/quotas.toml`). The file is §10.5's block verbatim. `load_quotas()`
   requires exactly the tables `budgets`, `plan`, `service` and a `plan.free`; values are numbers (a boolean is
   refused); a plan other than `free` may set only keys `free` has and is merged over `free`. `Quotas.plan(name =
   "free")`, `.budgets`, `.service` return `Values`, a read-only mapping that refuses an unknown key (`get`
   included: no silent default) and offers `integer(key)`. A lint row, `config-readers`, fails any file outside
   `es/config/` that names `quotas.toml` or `policy_defaults.toml` in a string (docstrings excepted), so a second
   reader cannot appear unnoticed.
7. **Database harness** (`tests/support/database.py`, a pytest plugin; §11.4.2). The server is `ES_TEST_DSN`,
   loopback only (M0.1's `require_loopback_dsn`); `make testdb` runs the `db` base image read from
   `docker/db/Dockerfile` (`tests.support.pins`) on port 55433 with `fsync`, `synchronous_commit` and
   `full_page_writes` off and `pg_stat_statements` preloaded, its superuser `es_owner`. The template is
   `es_tpl_<16 hex>`, a digest of every migration's number and SHA-256, of the policy defaults and of the modules
   that prepare it (the runner, the seed, the entry's step table), built under an advisory lock from `template0` as
   `<name>_build`, migrated and seeded through the same functions as the entry, marked `IS_TEMPLATE` with
   connections closed, then renamed (a failed build is dropped). A session holds a shared lease (an advisory lock)
   on its template; other `es_tpl_*` databases nobody leases are dropped, so sibling worktrees can share one
   `make testdb` server if they name the same database in `ES_TEST_DSN` (advisory locks are per database). Fixtures:
   `pg_server` (session), `pg_template` (session), `db` (a `FILE_COPY` clone per test, dropped `WITH (FORCE)`
   after it), `conn` (autocommit, on `db`), `empty_db` (from `template0`). Tests commit for real. The report
   header prints the `db` pin and a terminal section prints clone and drop timings. The image tests' own fixture,
   a connection to the built `db`, is `image_db` (it was `db`, which the harness now names).
8. **Catalog snapshot.** `python -m tests.db.catalog --write|--check` (`make schema-snapshot`) renders schema
   `public` (extensions, enums, relations, every column's type, default, nullability, identity, storage and
   compression, indexes, constraints, functions, triggers, view definitions), excluding objects an extension
   owns, to `tests/db/catalog_snapshot.json`. Scoped to `public` it counts 29 checks; §3.2's 31 adds the two
   PostgreSQL ships in `information_schema`. A migration that changes the catalog regenerates the file.
9. **Migration lint** (`tests/lint/migrations.py`, row `migration`). A statement containing `DROP`, `RENAME`,
   `ALTER … TYPE` or `SET NOT NULL` needs a `-- contract-after: <release>` line in the file's opening comment
   block; `ALTER TABLE … ADD [COLUMN] c … NOT NULL` without `DEFAULT` or `GENERATED` counts as `SET NOT NULL` (it
   fails on rows, and the previous release's inserts fail), and so does `ADD CONSTRAINT … NOT NULL`. A `DO`
   block's body, dollar- or single-quoted, is read whole, so an `EXECUTE 'DROP …'` in it counts. A **release is a git commit** (§9.9 deploys by `git_sha`): 7 to 40 hex digits naming a commit that is an
   ancestor of `HEAD`. Whether that release reached the VM is `es-deploy`'s record (M4c.4b); the lint checks
   only that it exists in history before this one. Transaction control is refused. Statements are read after
   comments, literals, quoted identifiers and dollar-quoted bodies are blanked.
10. **Local stack and images.** The local `db`'s superuser is `es_owner` (`POSTGRES_USER`), database `es`, so
    `migrate` connects as §3.2.3's owner (`postgresql://es_owner@db:5432/es`, local trust only); production's
    wiring belongs to M1.2a and M4c.3a, and `compose.prod.yaml` is unchanged. The app image copies `config/`
    (the entry reads `policy_defaults.toml`). `make up` builds, starts `db`, runs `migrate` and the image tests.
    `test` gains `make migrations` (the lint and the 0001 hash test) and `make testdb` before pytest; `images`
    migrates the built `db` from the built app image and runs `tests/db` on it. `images`' path filter stays
    §11.6's list: a pull request touching only `es/` or a migration runs the database layer in `test`, on the
    base image.
11. **The dedup candidate shape** for REQ-C1-26's EXPLAIN check is the four 16-bit block equalities of `simhash64`
    joined by `OR`, within `search_window()`; it pins index use, not the query M0.7 writes.

## Consequences
- Every later database test takes `db`/`conn` (or `empty_db`) and never builds its own database; a new migration
  rebuilds the template on the next run without manual steps, and regenerates `catalog_snapshot.json`.
- From 0002 (M1.2a) `api` and `worker` connect as `es_api` and `es_worker`; `migrate` stays `es_owner`, which
  "runs migrations and the gate" (§3.2.3), so decision 2's `rolsuper` check stands.
- A destructive migration cannot be written until the release it contracts after is in the branch's history; a
  squash-merge that rewrites that commit would fail the lint on a later branch (the chain uses merge commits).
- The ahead tolerance means a rollback's `migrate` exits 0; the summary line names the newer versions.
- A local volume created before M0.2 has no `es_owner` role: `docker compose -f compose.yaml down -v` once.
- **Size.** About 3,420 changed lines (≈ 645 product, ≈ 110 build wiring, ≈ 2,660 tests) against the contract's
  1,200 budget, excluding docs, the 0001 copy and the generated snapshot. The overrun was found after the code and
  tests were written (the first session compacted once, then ended; a second session reviewed and closed it);
  recorded here, not split after the fact.

## Alternatives considered
- `contract-after` naming a semantic version or a `schema_migrations` version: neither exists as a release name in
  §9.9, whose deploy takes a git sha; rejected.
- Rollback isolation for database tests: forbidden by §11.4.2 (the queue and triggers need commits).
- One template per session keyed on time or always rebuilt: slower and blind to checksum changes; rejected.
- Failing a database ahead of the code: would break §9.9's rollback path; rejected.
- Reading quotas through `tomllib` at each call site: the contract requires one loader; rejected.
- Adding `es/**`, `config/**` and the migrations to `images`' path filter: departs from §11.6's list; the `test`
  job already runs the database layer on every code change.

## Revisit trigger
0002 lands (the entry's role and the per-role privilege test); M4c.5b adds the gate step; M4c.4b defines how a
release's arrival on the VM is recorded (the lint could check it); CI clone times put the database layer near 3
minutes (§11.4.2 names `pytest-xdist` with one template per worker); the chain moves to squash merges.

> Trigger met 2026-12-15 (M3.4c): CI's database layer passed 3 minutes, so `pytest-xdist` joined with one template
> per worker. See ADR-050.
