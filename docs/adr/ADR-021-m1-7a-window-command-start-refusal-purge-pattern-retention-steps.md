# ADR-021: M1.7a: the window command, the start refusal, the purge call pattern and the retention step list

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** M1.7a
- **Requirement ids:** REQ-B2-30, REQ-B2-31, REQ-C1-08, REQ-C1-13, REQ-F2-04, REQ-F2-05, REQ-F2-06, REQ-F2-10,
  REQ-F2-16, REQ-F2-17, REQ-F3-03
- **Spec:** Part 03 §3.5.3, §3.5.4, §3.6.1, §3.6.2, §3.8, §3.8.1, §3.2.4; Part 02 §2.12; Part 10 §10.2; 17_F2 F4, A2, A4

## Context
0001 already holds the window's mechanism: `search_window()` (hours from `window_days`, NULL when the key is missing),
the two views, `outlet_window_stats` and `purge_documents`. M1.4 built the read lints and M1.6a/M1.6b the request's one
reading of `now() - (SELECT search_window())`. The manifest gives M1.7a four decisions (`search_window()` and the window
command on M1.3's audited path; the `purge_documents` call pattern; the ordered step list of `retention`;
`retention_monthly`), and the spec leaves five details open: how the command refreshes the stored count in its own
transaction, where `migrate` checks the key against a seed that re-inserts it, how a monthly schedule is expressed,
which retention rows exist at M1, and who refreshes `outlet_window_stats` on a schedule.

## Decision
1. **The window command** is `es.ops.policy.set_window` (CLI `es-admin window set <days> --reason`), a call of M1.3's
   `set_policy` for `window_days`. `set_policy` refreshes `outlet_window_stats` CONCURRENTLY inside its transaction
   whenever the key is `window_days`, so the value, its version, its `audit_log` row and the refresh commit together;
   a failed refresh rolls all back. `policy set window_days` stays refused (M1.3's registry names the `window` command).
   No second writer, registry or lint (the manifest's shared decision on M1.3).
2. **The start refusal** is `es.db.window.require_window` (`SELECT search_window()`, NULL refused). `migrate` checks it
   as a third step after its seed; the API checks it in `python -m es.api` before uvicorn forks (as `es_api`), and
   again when `production_app`'s pool opens. At pool open only a NULL window is fatal: a database that does not answer
   within 10 s is logged and the worker starts (answering 503 as before), so a worker uvicorn respawns during an
   outage does not fail its start in a loop.
3. **A deleted key and the seed.** §3.2.4 seeds every key `ON CONFLICT DO NOTHING`, so with the shipped defaults a
   deleted `window_days` is seeded again at 90 and `migrate` proceeds; it refuses when the seed cannot supply the key
   (a defaults file without it, or, from M4c.5b, a restore whose policy lacks it before the seed). The API, which does
   not seed, refuses a deleted key outright. Both refusals are tested.
4. **The purge call pattern** is `es.worker.retention.purge(conn, ids)`: at most 5,000 ids, in the caller's
   transaction, through `purge_documents` (heirs, empty groups, cascade, the deferred key at commit). It first locks
   the ids' groups `FOR UPDATE` in key order: ingest's dedup locks a group and then its matched member, while
   `purge_documents` deletes a member before it updates the group, so without the first lock a wire copy matching an
   expiring non-canonical member would deadlock against the purge. `purge_expired`
   selects one batch by `published_at <= now() - (SELECT search_window())` ordered by `published_at, document_id`.
   M1.7b's `purge_removed` calls `purge`.
5. **The `retention` steps,** each its own fenced transaction, in order: the window (NULL → `ALERT
   retention_no_window`, the job fails, nothing deleted); document batches until a batch comes back short; the 97-day
   count; `ingest_files` (104 days, unreferenced); dedup sketches (7 days); review pairs (30 days); finished jobs (7
   days after `finished_at`); then, when the count was not zero, `ALERT retention_overdue` and the job fails. Both
   failures are `PermanentJobError`s with the event as their code; the next day's schedule runs again. The overdue
   failure is REQ-F2-04's ("fails with an alert when … a document older than 97 days remains"; §3.6.1's prose says
   "alerts"). Each step after the documents reads the window again in its own transaction, so a key deleted mid-run
   deletes nothing more. Periods are
   `make_interval(hours => …)`, so their lengths do not move with daylight saving. Later writers append their steps.
6. **Finished jobs** (§3.6.1's row): the contract assigns the step to the queue's owner, M0.3, "confirm at build time".
   M0.3 built no purge of finished rows and no later ticket has one, so the step lands here, in the list M1.7a owns.
7. **`retention_monthly`** deletes `audit_log` rows older than 3 years under `SET LOCAL app.retention_purge = 'on'`
   (0001's `forbid_mutation` lets a DELETE through under the flag); M1.7b adds lifted suppressions, M4b.4 closed
   `legal_requests`.
8. **A monthly schedule** is `Schedule(MONTH, offset)`, `MONTH = "month"`: the row's `every` is `interval '1 month'`
   and its first run the offset from the next UTC month start; `schedules.ensure` sets `TimeZone` to UTC like `tick`.
   The 1st at 04:00 UTC is `Schedule(MONTH, timedelta(hours=4))`.
9. **`outlet_stats`** (§3.8.1, hourly, assumed; §3.5.3 "A scheduled job refreshes it too") had no owner in the
   manifest; it is the window's stored count, so it is registered here: one fenced step refreshing the view
   CONCURRENTLY.
10. **The migration lint** gains `window-expiry` (REQ-F3-03's "a grep of migrations for a literal expiry interval"):
    no literal interval of days, weeks, months or years in a migration. Sub-day bounds (Q-65's 24-hour CHECK) are
    not a window.

## Consequences
- A window change is one audited row and one refresh; no document or search row is rewritten (tested), and the
  stored count is never stale after the command.
- A missing key can no longer serve an empty service silently: `migrate` and the API stop, retention fails with an
  alert, and reads already show nothing.
- Retention is resumable batch by batch and idempotent; a run killed mid-way keeps its committed batches.
- `Schedule.every` widens to `timedelta | Literal["month"]`; code reading it as a `timedelta` must branch on `MONTH`
  (only `schedules.ensure` reads it).
- The finished-jobs step is in M1.7a's code although its row names M0.3; the step list is the one place it can live.
- A deleted `window_days` re-seeded by `migrate` comes back at 90, not at the operator's last value: documents aged
  between that value and 90 days, not yet purged, become readable again. The window runbook (M4c.6's, D-M1.7a-4)
  must state it; the restore gate (M4c.5b) restores the operator's policy before the seed.

## Alternatives considered
- *A separate writer for `window_days`:* refused by the manifest (no second writer of `policy_config`).
- *Refreshing the stats after `set_policy` commits:* a second transaction would let a reader see the new window with
  the old counts, and a failure would leave them stale; §3.5.3 asks for the same transaction.
- *`migrate` refusing before the seed, or never re-seeding a deleted key:* the first refuses every fresh database; the
  second contradicts §3.2.4's `ON CONFLICT DO NOTHING` seed of every key.
- *`interval '1 month'` as a `timedelta`:* psycopg cannot express a calendar month as a `timedelta`, and 30 days drifts
  off the 1st.
- *A day count in `interval 'N days'` for the retention periods:* a session time zone with daylight saving would move
  them by an hour; hours do not.
- *Leaving finished jobs to an insert by M0.3:* M0.3 has landed; a deferral would have no closer.

## Revisit trigger
The restore gate (M4c.5b) is inserted between `migrate` and the seed, or the window needs per-source values (17_F2
A2's trigger), or a later writer's retention step needs its own lease or ordering against the document batches.
