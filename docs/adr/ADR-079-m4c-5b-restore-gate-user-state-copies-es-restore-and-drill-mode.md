# ADR-079: M4c.5b: the restore gate, the user-state copy, `es-restore`, drill mode and the drill harness

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.5b
- **Requirement ids:** REQ-C1-18, REQ-A3-27, REQ-B2-32, REQ-D1-22, REQ-D1-23 (its M4c.5 part), REQ-F2-12
- **Spec:** Part 03 §3.11.2, §3.11.3, §3.6.3, §3.5.2, §3.9.1, §3.2.4, §3.3; Part 09 §9.1, §9.10, §9.11; Part 11
  §11.4.5, §11.5.3

## Context

§3.11.2 fixes the gate's seven steps and §3.11.3 the copy, its manifest and `es-restore`'s three steps; Part 09 §9.10
fixes the schedule and what drill mode turns off. The contract (`docs/tickets/65_M4c.5b__restore-gate-user-state-drills.md`,
Notes) makes the dump script and manifest writer, `es-restore` and the drill harness RB-5 reuses this ticket's. The
spec leaves open how the gate reads and checks an object, how old an object it reads, what a copy does on a database
no migration has touched, how `es-restore` loads the dump in one transaction with the identities, how drill mode
reaches the store and the host units, and what the harness records.

## Decision

1. **The gate is a step of `migrate`.** `es.ops.restore_gate.run_gate` (steps 2 to 5) runs after the migrations and
   before the seed (seeding first would lose a restored policy, §3.2.4); `open_gate` is step 7. `--migrate-only` stops
   after step 1. The gate's async writers run on an `AsyncConnection` built from the entry's own connection.
2. **Two failures.** A store that cannot be listed raises `StoreUnreadable` before anything is written (a running
   `api` keeps serving; a starting host's `api` never starts, because `migrate` exits 1). An object that cannot be
   read in step 4 raises it too, after the `seq`s before it committed; a restored database's gate is closed by then.
   Every other failure (`GateError`: the guard, step 2's RB-4 refusal, a record refused or malformed, a foreign key
   broken) sets `serving_gate` to `closed` with the reason, and `migrate` exits 1.
3. **An object is a writer's or the gate stops.** Its name is `safety/<12 digits>-<8 hex>.json` with the hex the
   SHA-256 prefix of its bytes; its `op` and `table_name` are one of ADR-078's pairs; its `image` is an object and its
   `at` a time with its zone. A lift, a `restrict_policy` value
   that restricts nothing, a `restrict_outlet` column outside the tightened set or at another value, a column the
   schema lacks or a value the schema refuses fails the gate (O2: fix forward, RB-2). Each absent `seq` is one
   transaction: the `ops_journal` row, then each of its objects in its own savepoint.
4. **The read window is 12 days by the body's `at`**: §3.11.1 keeps an object 13 days, and an older one is passed
   over, not applied.
5. **The applications reuse the writers' steps with `NO_RECORD`** (a recorder that saves nothing): `apply_effect`,
   `scope_documents`, Q-73's `erase_pointers` (now exported by `es.db.suppressions`), `reresolve_outlet`,
   `set_policy(restore=True)`, `delete_account_rows` (§8.11 steps 1 to 3, now exported by `es.shell.deletion`),
   `end_account_sessions` and `account_suspended`. A `restrict_policy` record over a stored value that already
   restricts as much changes nothing (100 over 50 leaves 50). A `ban` is §8.1's upsert with the recorded row: on a
   live row `abuse` wins and the later expiry wins; an expired row is replaced whole. A `revoke_key` is §3.11.1's own
   update (the key revoked if it exists and is live). The gate adds no `ops_journal` row beyond step 4's.
6. **Step 5** raises the clock to the largest of the database's value and the clock of the newest manifest (step 2's;
   the loaded copy's is read too, in case the newest is not a manifest) plus `CLOCK_MARGIN` = 1,000,000 (assumed,
   Appendix G); deletes the orphans §3.11.2 lists;
   checks every foreign key of the `public` schema, not only the loaded tables' (a general query over `pg_constraint`);
   re-applies every active suppression; re-resolves every outlet's documents; purges what they removed and runs the
   retention cut in batches of `BATCH`; rebuilds today's `quota_counters` and clears `restored`.
7. **Serving.** The api checks `serving_gate` through `HealthCheck.gate_open` and answers 503 `service-unavailable`
   "gate closed" on every `/v1` route and every route outside it but `/healthz`. Every answer the database gives,
   `/healthz`'s reads included, is kept 1 s (`GATE_CACHE_S`); past that, one request reads it while the others wait
   for its answer, so a slow database is not read once per request. A read the database does not answer keeps the
   last answer for up to 10 s (`GATE_STALE_S`), then counts as closed; a process that has had no answer is closed.
   Without that, a request that needs no database (a page, the deploy test's held request) failed whenever one read
   stalled under load. A restore stops the stack and `es-restore` writes the gate closed, so no restored database is
   served on a kept answer. An app built without a health check (the framework's tests) is not gated.
8. **The copy** (`es_host.userstate.dump`, `es-userstate-dump`, its timer at :10 UTC): the refusal of §3.11.3 prints
   the `ops.alert` line `userstate-refused` and exits 1; the copy number is raised in one statement to
   `greatest(stored, newest manifest) + 1`; `pg_dump -Fc --data-only` of the 17 tables runs in the `db` container as
   `es_owner` over its socket (as `es-db-roles`); the day's first copy is the first whose UTC date differs from the
   newest manifest's `time`. The manifest is `{copy, time, clock, migration, sha256, objects}`, written last. **A
   database no migration has touched** (no `instance_state` table: a first release) has nothing to copy: exit 0, so
   `es-deploy`'s step-4 hook lets a first release through.
9. **`es-restore`** (`es_host.userstate.restore`, `ops/vm/bin/es-restore`) chooses the newest manifest whose migration
   is at or below the database's and one of whose objects the bucket lists with its SHA-256. A dump the listing
   lacks, or whose hash differs, is passed over; a listed object or a manifest that cannot be read stops it (exit 1),
   because loading an older copy would record the newer number (step 3) and lose that copy for good. It loads in one
   `psql` script (`BEGIN`, `SET LOCAL session_replication_role = replica`, a `DELETE` of each table, `pg_restore`'s
   SQL of those tables and of the sequences they own, found through `pg_depend`, so the identities come back with
   their rows; then `userstate_copy`, `restored` and `serving_gate` closed, a backstop to the stopped stack; `COMMIT`).
   A failed tool's error line is reported without psql's DETAIL and CONTEXT lines and cut before a quoted value, so no
   row's content reaches the journal or the drill's record; the cold path (no `policy_config` row) loads every table with
   `embedding_spaces` in a first pass of its own. Its file is the `policy-writer` lint's `es-restore` entry
   (`ops/vm/lib/es_host/userstate.py`, replacing M1.3's placeholder path `es/ops/restore.py`).
10. **Drill mode.** `ES_MODE=drill` makes `store_from_env` wrap either store in `ReadOnlyStore` (reads production's
    records and copies, writes none; `google_store` is built in drill for that), makes `GuardedClient`'s `check` and
    `send` refuse, and makes `python -m es.worker` exit 2 at once; vendor clients were already refused
    (`require_real_client`). On the host the drill VM is marked by `/etc/es/drill`: `es-userstate-dump` and
    `es-ops-check`, timer and service, carry `ConditionPathExists=!/etc/es/drill`; `es-stack` exports
    `ES_MODE=drill` and starts `db` alone; `compose.prod.yaml` passes `ES_MODE` (default `production`) to `migrate`,
    `api` and `worker`.
11. **The drill harness** (`es_host.drill`, `es-drill`, drill VM only): the timed steps db, `migrate
    --migrate-only`, the roles' passwords, `es-restore`, the gate, `api`, `/healthz` open; never `worker`,
    `extract` or `proxy`. Its result is one JSON line, `drill.result`, with the path es-restore took, `pass` or
    `fail` and the failing step, each step's seconds and the total. The cold path's re-ingest (§3.11.3 cold steps 4
    and 5) follows by RB-5's text (M4c.6).
12. **The Compose tests' worker.** Drill mode no longer runs a worker, so the production and deploy Compose tests run
    theirs in production mode on an internal network with `db` alone, and pass `ES_MODE=production` to Compose,
    because the test process's own `ES_MODE=test` would otherwise reach `compose.prod.yaml`.

## Consequences

- Step 5's re-resolution deletes the summary of every document it re-resolves (§3.5.2's function), so after a
  restore every summary is generated again on demand, at Claude's price. It also keeps a purge made between the
  snapshot and a newer copy done, whose `seq` the copy holds (the drills show it, with the copy before and after).
- Every start reads `safety/` and the manifests, and an unreadable bucket holds a starting host down: §3.11.2's
  "Failure" row, on purpose.
- A first release's copy is skipped silently; every later release with pending migrations has one, or stops.
- The drill VM needs `/etc/es/drill` before `es-stack` first runs there (M4c.10, RB-5's text in M4c.6).
- `es-restore` loads through `psql` on standard input; a copy is held in memory once on the host (tens of MB at the
  table sizes of Part 10).
- Step 5's cost is measured only at the drills' size (about 2 s for the gate locally): it re-resolves every document
  row by row and checks every foreign key with an anti-join, corpus tables included. Its time at production size is
  first known from M4c.10's drill, against §9.10's restore time of at most 1 h; restricting the re-resolution to the
  outlets whose rights changed would depart from §3.11.2 and is not done.

## Alternatives considered

- **Re-apply every `purge_output` record in step 5**: written, then removed — the re-resolution already deletes the
  summary, so no test could tell it apart.
- **`pg_restore` straight into the database, `--single-transaction`**: rejected; it cannot empty the tables in the
  same transaction or set `session_replication_role` for it, and the identities need their sequences named.
- **Read objects by the bucket's creation time**: rejected for the body's `at`, which a directory store and the
  bucket both carry and which the record's own hash covers.
- **Stop the dump timer on the drill VM by not enabling it**: rejected; one install for both VMs, the marker decides.
- **A worker that idles in drill mode**: rejected; §9.10 says it does not start, and an idle process could still be
  started into work by a later change.

## Revisit trigger

M4c.10's first drill on the drill VM shows a step's time far from §9.10's estimates, a copy that does not load into
the pinned image, or the clock margin too small for the ingest rate between a copy and its restore; or a new `op` or
a new table in §3.11.3's list.
