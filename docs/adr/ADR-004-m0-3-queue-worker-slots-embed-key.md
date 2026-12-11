# ADR-004: M0.3: the queue API, the fenced-step helper, the kind registry and slots, and the `embed` key counter

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.3
- **Requirement ids:** REQ-A3-17, REQ-C1-11
- **Spec:** Part 03 §3.4 (the one lock order), §3.8, §3.8.1; Part 04 §4.2 ("Queue discipline"); Part 11 §11.3

## Context
M0.3 lands the queue every later job runs on. Its contract (Notes) names the decisions it owns: the queue API
(enqueue, claim, fence, heartbeat, finish, retry, cancel); the fenced-step helper and its place in §3.4's lock order;
the job-kind registry and the slot model; the `embed` key-counter helper. §3.8 fixes the statements (enqueue, claim,
fence, reaper) and the constants, but leaves open how a step is expressed in code, how a kind's lease reaches the
claim, how errors become `last_error`, how schedules handle calendar intervals, and how the worker is shaped.

## Decision
1. **Queue API** (`es/worker/queue.py`, async psycopg). `enqueue` runs §3.8's `INSERT … ON CONFLICT DO NOTHING` in
   the caller's transaction (a savepoint when there is one) and, only when it inserted, `NOTIFY jobs`; it returns the
   new `job_id` or None. `claim(conn, worker, leases)` is §3.8's claim over one slot's kinds, in its own transaction;
   each kind's lease comes from parallel arrays (`unnest`), so `retention`'s 15 min and everything else's 5 min
   share one statement and one `ORDER BY priority, run_after`. `heartbeat` is the fence in its own transaction.
   `retry` runs the reaper's SET list under the fence's predicate with `last_error` and a jitter factor in
   [0.8, 1.2] (refused outside it), applied before the cap: §3.8's "at most 1 h" is read as absolute, so a jittered
   wait never exceeds the hour; `fail` sets `failed`; `cancel(conn, job_id)` moves a `queued` or `running` job to
   `cancelled`; `reap` is the reaper. `finish`, `fail` and `cancel` also clear `lease_expires_at`. Every time is the
   transaction's `now()`. §3.8's constants are a frozen `QueueConfig` (lease, backoff base and cap, jitter, poll,
   reaper and scheduler intervals); `max_attempts` and the default priority stay 0001's column defaults. The
   constants are configuration at the code level (the worker takes a `QueueConfig`; tests pass short ones); no
   environment setting reads them yet. A claimed job whose `payload` is not a JSON object (only SQL written around
   `enqueue` can make one) is failed at claim with `InvalidPayloadError:payload_not_object`, and the claim moves on.
2. **Fenced step.** `fenced_step(conn, job)` opens a transaction whose first statement is the fence (refusing a
   connection already in a transaction), raises `StaleClaimError` and rolls back on 0 rows, and yields a
   `FencedStep` whose `take(LockStage)` refuses to go back in §3.4's order (FENCE, RIGHTS, CLOCK, ROWS);
   `FencedStep.finish` sets `succeeded` in that transaction. M0.4 adds the rights lock as a `take(RIGHTS)` user.
3. **Reaper over lockable rows.** The reaper keeps §3.8's SET list and predicate but selects its rows with
   `FOR UPDATE SKIP LOCKED`. A fence does not check the lease, so a holder whose lease lapsed before the reaper ran
   can still open a step; §3.8's plain UPDATE would then wait for that step and stall reaping for every job. A row
   held by an open step has a live holder whose fence renewed its lease; the next pass sees it committed. Because
   a holder that vanishes mid-step (a half-open connection) would then keep its job forever, the worker's
   connections set `idle_in_transaction_session_timeout` to the longest lease of its kinds and TCP keepalives
   (idle 30 s, interval 10 s, 3 probes): the server ends such a session, the step rolls back and the job is retried.
4. **Cancel at a step boundary.** An open step holds the job's row, so a cancel waits for it to commit; the holder's
   next fence (or heartbeat) then touches 0 rows. The heartbeat cancels the handler task when the claim is gone, so
   a long wait between steps ends promptly, unless the job has succeeded under this generation (a beat that waited
   behind the finishing step), in which case work the handler does after finishing runs on.
5. **`last_error`** is `<module>.<class>` plus `:<code>` when the exception's *class* declares a `code` (application
   errors, `RetryableJobError`/`PermanentJobError`) or a `sqlstate` (psycopg) matching `[A-Za-z0-9_.-]{1,64}`.
   Nothing is read from the instance, so a message or argument carrying article or query text never reaches the
   row; worker logs use the same string and never pass `exc_info` (I-1).
6. **Kinds and slots** (`es/worker/kinds.py`). `SLOTS` is §3.8.1's table (ingest 1, embed 1, monitors 1,
   deliveries 4 with `claims_jobs=False`, maintenance 1). A `JobKind` row is name, slot, handler, default priority
   and an optional lease; `Registry.add` refuses a repeated kind, an unknown slot and the deliveries slot. The
   production `REGISTRY` is empty at M0.3; each owning ticket adds its row there. Handlers are `async (JobContext)`;
   returning finishes the job (in the last step when it called `finish`), `PermanentJobError` fails it, any other
   exception retries it.
7. **`embed` key.** `next_embed_key(conn, first_document_id)` gives `embed:<canonical UUID text>:<n>`, n = 1 + the
   largest numeric suffix among that document's terminal `embed` jobs, or 0; `enqueue_embed` computes and enqueues
   in one transaction. A live job holding the computed key makes the enqueue a no-op, as §4.2 intends.
8. **Schedules** (`es/worker/schedules.py`). One transaction: `SET LOCAL TimeZone = 'UTC'`, lock due rows with
   SKIP LOCKED (skipping a non-positive `every`; a row whose payload is not a JSON object is logged and left
   unfired, so one bad row never stops every schedule), and per row a recursive step of `every` from `next_run_at` to the
   latest period start at or before `now()`; enqueue under `<name>:<RFC 3339 UTC>` (seconds always, a fraction only
   when present) at the kind's registered priority (100 when the kind is unregistered); set `next_run_at` to the
   following period and `last_run_at = now()`. Stepping, not epoch division, keeps `interval '1 month'` exact; UTC
   keeps "the 1st, 04:00 UTC" across daylight-saving changes.
9. **Worker** (`es/worker/worker.py`, `python -m es.worker`). One asyncio process: a `LISTEN jobs` connection
   (reconnecting; it wakes the claim loop), the claim loop (one claim per free place of each slot that has kinds;
   poll fallback 5 s), the reaper (15 s) and the scheduler (5 s, assumed). One psycopg pool, autocommit, sized
   3 + 2 per slot place (a step and a heartbeat per job). SIGTERM/SIGINT stop it: running jobs are cancelled and
   their leases lapse to the reaper. A resident loop that dies of an unexpected error ends `run` with an error, so
   the container restarts rather than running half-alive; an error that escapes a job's runner is logged by class
   and the job's lease lapses to the reaper. `lease_owner` is host, pid and a random tag.
10. **Local stack.** `make up` builds `db` and `migrate` once and starts `db worker` with `up --no-build`: `migrate`
    and `worker` share `es-app:local`, and `up --build` built it once per service in parallel, the second export
    colliding. The local `worker` gets `migrate`'s `ES_DATABASE_URL` (es_owner until 0002); production's wiring
    stays with its owner, as for `migrate`.

## Consequences
- Later kinds register a row and write handlers as a sequence of `ctx.step()` blocks; an effect outside a step is
  unfenced and is a review finding. M0.8's `es-admin job cancel` calls `queue.cancel`; an operator requeue (resets
  `attempts`) is not here and belongs to the command that needs it.
- A step that stays open longer than the lease keeps its job (the reaper skips it); after it commits, the next
  heartbeat renews the lease. A step idle in its transaction for longer than the longest lease is ended by the
  server, so a step must not wait on slow outside work (a vendor call) while it holds its transaction; such work goes
  between steps.
- A schedule missed for a very long time with a short `every` steps through every period in one statement (for
  60 s periods, 1,440 rows a day of downtime); cheap at §3.8.1's cadences.
- `next_embed_key` reads `jobs` with `starts_with`, not the unique index; fine at the queue's size (Revisit when).
- **Size.** About 2,290 changed lines (≈ 940 product including docstrings, ≈ 1,320 tests, ≈ 30 build wiring)
  against the contract's 900 budget; the tests carry real worker processes (kill mid-job, two at once). Recorded,
  not split.

## Alternatives considered
- One lease per claim statement, with a second statement for `retention`: two statements, or per-lease claim
  groups that break the slot's priority order; rejected for the parallel-array lookup.
- §3.8's reaper UPDATE verbatim: correct, but it waits on any row an open step holds; rejected (decision 3).
- `last_error` from `str(exc)` with redaction: a canary-shaped word cannot be recognised in general; rejected.
- Schedules by epoch arithmetic (`floor((now - next) / every)`): wrong for month intervals; rejected.
- A full `es-admin` requeue here: not in the contract's list; left to its owner.
- `pytest-asyncio` for async tests: a new dependency; the tests call `asyncio.run` instead.

## Revisit trigger
More than 100,000 jobs a day (§3.8's "Revisit when"; then index the `embed` key lookup and reconsider the poll);
M0.4 adds the rights lock (it should be taken through `FencedStep.take(RIGHTS)`); M0.8 lands the first production
kinds and `es-admin job cancel`; a second worker process runs routinely rather than only during a deploy; 0002
changes the worker's role; a step legitimately needs to sit idle in its transaction for longer than its lease.

Superseded in part by ADR-031 (2026-12-09)
