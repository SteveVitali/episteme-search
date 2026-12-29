# ADR-088: M4c.10b: the operator loads the outlet registry; no file is read without one

- **Status:** Accepted
- **Date:** 2026-12-29
- **Ticket:** M4c.10b
- **Requirement ids:** none owned and none changed (Q-110); cited REQ-A2-01 and REQ-A2-07 (the loader, §2.4),
  REQ-A1-10 and REQ-C3-17 (the counters, §4.13), REQ-C3-18 (the backfill, withheld until HUMAN-H19's end)
- **Spec:** Part 02 §2.4 ("Loading", "The operator's load", "Host match"); Part 03 §3.4 (the lock order), §3.8, §3.11.3
  (the cold path's step 4); Part 04 §4.3, §4.13 ("Counters", stale worker commits), §4.14 ("Seeding", "Reset",
  "Done"); Part 08 §8.12; Part 09 §9.11 (`jobs-failed`), §9.13 (RB-5, the checklist's registry row); Appendix B Q-31,
  Q-51, Q-110
- **Amends by addition (none edited):** ADR-005 (a stored version is exactly its file: the command keeps it so),
  ADR-009 (es-admin's commands gain `registry load`, `registry show` and `backfill reset`), ADR-087 (the
  configuration-refusal set of `jobs-failed`: `registry_missing` is a failed-job code that stays counted)

## Context

HUMAN-H19 ran in production on 2026-12-29 (`docs/build/reports/live/HUMAN-H19/`). Its seed first failed with
"ES_CCNEWS_CONTACT_URL is not set" (`backfill-seed.txt`, 08:12:41Z): RB README runs `es-admin` as `compose exec api …`,
and `compose.prod.yaml` gave the variable to `worker` only. The seed then ran once with `-e` on the exec. Then the
backfill showed that production has no outlet registry. Only evaluation (`eval/es_eval/s1.py`) and tests call
`es.registry.loader.load_registry`, `es-admin` had no registry command, and §8.12 listed none. The production source
builds its host match from the stored outlets, so an empty `outlets` matches nothing and every capture is unlisted
(§2.4 "Host match"). 17 files read to `done` with `unlisted` = `captures` and stored nothing; 1 was `processing` when the
worker was stopped at 08:28:34Z; 1,009 were `listed` (`stop-worker.txt`). The operator ruled at GATE DECISIONS
2026-12-29T08:28:15Z ("Stop the worker now", "Insert M4c.10b, then I finish H19") and accepted the planner's readings at
09:01:56Z ("Accept as written"). Q-110 put the load, the guard and the reset into the spec (v1.9).

## Decision

1. **`es-admin registry load <n> --reason <text>`** runs §2.4's loader on the image's committed
   `data/registry/us-outlets-v<n>.csv` (`es.registry.data.read_registry` from `REGISTRY_DIR`, `/app/data/registry` in
   the image). The actor is `es-admin` and the reason is the version's `note`. It connects as `es_api`, like every
   §8.12 command. That role holds SELECT, INSERT, UPDATE and DELETE on every table the loader writes, and INSERT on
   `suppressions` and `audit_log` (0002). It passes the same `SafetyRecords` as the other restricting commands (the
   journal). A first load and v2's load tighten nothing, so they save none. There is no `--mirror-later`: §8.12 lists
   none for it.
   - **A number, not a path.** §2.4: "A registry version is a committed CSV file". A path would let a file from outside
     the release be loaded, and a stored version would no longer be exactly a committed file (ADR-005). A version the
     image does not hold is refused with an `AdminError` naming the file and the versions the image holds (also when
     version 1, the baseline of every later one, is missing). Nothing is opened outside the image.
   - **The refusals stay the loader's.** Refusal 1 (the file), refusal 2 (a loosening row), a different SHA-256 under a
     stored number, and a number below the newest stored are each a `RegistryRefusedError`. The command turns it into
     exit 1 with `registry version <n> refused: <the problems, joined>`, and the load's transaction has written nothing.
   - **A same-SHA reload is a no-op.** The loader returns `already_loaded` before any write. The command prints
     "already loaded, nothing changed", exits 0 and writes no row, no audit row either.
   - **`registry show`** prints, on standard output as `policy show` does, one line per stored version (number, the
     first 12 hex of its SHA-256, row count, `loaded_at`, note). Then it prints each committed version of the image as
     `stored`, `not stored` or `stored with another SHA-256`. It writes nothing.
2. **Production loads v1, then v2.** The loader allows a first load at any number, and the two orders admit the same
   pages: v2 differs from v1 only by `marketbeat.com`, out of scope (Q-31), which is unlisted under v1 and denylisted
   under v2, and neither admits it. v1 then v2 is chosen because `outlet_registry_versions` then holds the committed
   sequence, as every later version will add one row. It also runs §2.4's later-version path (refusal 2 against stored
   outlets, a new outlet) once in production, through the command the next version will use. And it is what the
   operator's words name. The launch checklist's L-9 records it.
3. **The time limits.** Each statement of a load runs under `es_api`'s 5 s `statement_timeout` (0003). The exclusive
   rights lock waits behind every shared holder, such as a worker batch. A wait past 5 s cancels the statement, the load's
   transaction rolls back, and the command exits 1 with the error named; it can run again. A later version that tightens
   a large outlet runs `reresolve_outlet` over its stored documents, as `outlet flag` does, and meets the same limit.
   Neither limit is this ticket's to change. The loader takes the exclusive lock before it compares the SHA-256, so
   even a same-SHA reload that would write nothing can meet the limit while worker batches hold the shared lock; it
   exits 1 and is run again. Measured: `registry load 1` of the committed file (439 rows) through
   `admin.main` as `es_api` took 0.318 s on the test server (`tests/db/test_registry_command.py`).
4. **No file is read while no version is stored (`registry_missing`).** `production_source` checks
   `outlet_registry_versions` before it builds the client, the host match or the extractor, and before `run_unit` reads
   the file's row. With no row it raises `RegistryMissingError`, a `PermanentJobError` subclass with code
   `registry_missing`, defined beside the CC-NEWS source. The job ends `failed` (§3.8), its `last_error` ends in
   `:registry_missing`, and the file's state, offset, counters and `started_at` are untouched.
   - **Why permanent, not retryable.** Every claim adds an attempt. With about 1,027 queued jobs cycling on §3.8's
     backoff, a retryable refusal would spend most of each job's eight attempts within minutes of a deploy. The 20-hour
     backfill would then have almost no retries left for real transient faults. A permanent refusal leaves the file
     untouched for the reset to queue again. It is loud, and it never reads a file with an empty matcher. Nothing
     resumes on its own after a load: the operator sees the loss and queues it again in one audited step.
   - **Not a client refusal, so `jobs-failed` counts it.** It subclasses `PermanentJobError` directly, never
     `RealClientRefusedError`, whose codes must each sit in `es.vendors.factory`'s two sets. ADR-087's configuration set
     (`ccnews_client_disabled`) does not gain it. An empty registry in production is a fault the operator must see, and
     this alert would have caught the H19 loss in its first hour.
   - **The poll is not guarded.** `ccnews_list` only lists files and queues their jobs, and those jobs meet the guard.
   - The guard sits in the production source only. The evaluation and test sources build their own host match from a
     registry they load (`eval/es_eval/s1.py`, `tests/support/pipeline.py`); no test drove `production_source`, so no
     ingest test changed.
5. **The backfill commands refuse while no version is stored.** `backfill seed`, `backfill seed --file` and `backfill
   reset` each raise `AdminError`: "no outlet registry is loaded: run es-admin registry load 1 first (Part 02 §2.4)".
   They write nothing. The seed checks before it reads the window's listing, so a refused seed builds no client, makes
   no network call and needs no contact URL: its message wins over a missing `ES_CCNEWS_CONTACT_URL`. `backfill_seed`
   and `backfill_file` also check inside their own transaction, so a direct caller cannot bypass the check.
6. **`es-admin backfill reset (--reason <text> | --dry-run)`**, §4.14 "Reset", which is also §3.11.3's cold-path step
   4. It reads CC-NEWS files only (`adapter_id = 1`); an Episteme unit is not a backfill file.
   - **The rule.** A file is a candidate when it is (a) `done`, `processing` or `failed`, and either read before the
     first stored version (`started_at < min(loaded_at)`) or the current origin of no stored document; or (b) `listed`,
     with its `ingest_file` job absent, `failed` or `dead`. Clause (b) covers a `registry_missing` refusal, a refusal
     whose finished job row was purged after 7 days, and a cold path's restored `listed` rows. Those last come about
     because the user-state copy holds no `jobs` and the seed never queues a row that exists.
   - **What is never a candidate.** A `skipped` file. A file whose job is `cancelled`: that is the operator's act, in
     either clause. A `listed` file whose job is `queued`, or `running`: a claim that has committed no batch, which the
     reaper returns to the queue (§3.8). A read in flight, meaning a job `running` under a lease that has not expired,
     is listed by the dry run as "in flight, not reset" and left alone. A `running` job whose lease has expired, a
     stopped worker's, is a candidate under clause (a). A `listed` file under such an expired `running` job is not a
     candidate under clause (b): that is the reaper's, and the reaper runs in the worker, so on a host whose worker
     stays stopped the file waits for the worker's start. This reads the contract's "a candidate like any other" as
     clause (a)'s, a reading beyond its words. A path with no CC-NEWS name time is never selected, so one odd row
     cannot abort the whole reset.
   - **The window split.** A candidate whose name time lies inside the window (the seed's `name_time(p) > start`) is
     queued afresh. Outside the window, an unfinished candidate (`processing`, or clause b) is recorded `skipped` with
     `before_window`, as the seed records the polled months' old files, and its open job is cancelled. Otherwise
     `backfill_state`'s "Done" could never hold: H19's seed took files from 2026-09-30 on a 90-day window, and the window
     moves about 11 files a day. A finished candidate outside the window is left as it is.
   - **Why the evidence is the database, not the counters.** A file read under an empty matcher has `unlisted` =
     `captures`, but a cold path restores the copy's counters while the corpus is gone, so the counters are evidence of
     neither case. Two facts are: the first version's `loaded_at` against the file's `started_at`, and whether any
     stored document names the file as its origin.
   - **"No stored document" reads each document's current `origin_file_id`.** A material recapture rewrites it to the
     later file (`write.py` `_REPLACE`). So a file whose documents were all recaptured later, or one that legitimately
     admitted nothing, is a candidate too, and is read again with fresh counters. That is harmless and rare, and §4.14's
     Reset row covers it. Such a file stays a candidate for every later reset.
   - **The effect.** The file goes back to `listed` with `state_reason`, `etag`, `size_bytes`, `started_at` and
     `finished_at` cleared, `resume_offset` 0 and `counters` `{}`. `listed_at` is kept, because `backfill_state` selects
     the backfill's files by it. Its job is `queued` with `attempts` 0, `generation` + 1, the lease and `last_error`
     cleared, `finished_at` null, and `run_after` newest first as the seed orders it. Its `payload` is exactly
     `{"file_id", "path"}`, with no `counted_through` and no `counted_etag`, and its `priority` is kept, so a poll file
     stays at 10. A file with no job gets one through `enqueue` at 100. One `NOTIFY jobs` wakes the worker at commit.
   - **No double counting.** Counters, offset and the counted prefix are cleared in one transaction, and the bumped
     generation fences any older claim (§4.13 "stale worker commits"). So the re-read adds each record's counts once,
     to an empty object. Tested: a file read to `done`, and a `processing` file under an expired older claim, end with
     the counters of a single fresh read (the `cost` group excepted); the old claim's next batch raises
     `StaleClaimError` and commits nothing.
   - **The undercount of a re-read file that did store documents.** Only "read before the first version" can select
     one: a file part-read under the empty matcher, then resumed after a load (the old release's path, before the
     guard). Its stored records come back as redeliveries, which add nothing to the counters (`write.py`
     `_redelivered`). So such a file ends with fewer counts than a fresh read: in the test, the same `captures` and fewer
     `admitted`. Its pages are all stored once, and no document is duplicated (tested). The alternative, deleting stored
     documents to recount them, is a corpus change no reset should make.
   - **The lock order (§3.4).** The command reads the selection, then locks the candidates' `jobs` rows in `job_id`
     order, then their `ingest_files` rows in `file_id` order. A worker batch takes them in that order too: the fence,
     then `write_batch`'s `ingest_files … FOR UPDATE`. So the two cannot deadlock. The command reads the selection again
     under those locks, and acts only on the files whose job it locked: a job queued since the first read by a
     concurrent seed or poll is left alone. A lock wait past `es_api`'s 5 s timeout cancels the statement, rolls the
     transaction back and exits 1 with the error named. The command can then run again. Both are tested.
   - **Audit.** One `audit_log` row per file, actor `es-admin`, action `backfill_reset`, object `ingest_file` (the
     path). `old` holds the state, `resume_offset`, the counters, the clause and the job's state. `new` holds `listed`,
     or `skipped` with `before_window` and the cancelled job, and the reason.
   - **`--dry-run`** needs no reason. It prints one line per file on standard output (path, state, clause with the job's
     state and error code, then `requeue`, `skip` or `in flight, not reset`), then the totals: `reset <k> files (before
     the registry <a>, no stored document <b>, listed without a live job <c>); <s> outside the window skipped; <f> in
     flight left`. It writes nothing. It is the live part's pre-state (BM-PROD-01). Without it, `--reason` is required.
   - **Idempotent.** A second reset right after the first selects nothing. Every file it queued is `listed` with a
     `queued` job, and every file it skipped is `skipped`. It writes nothing and says so.
   - It needs no CC-NEWS client and makes no network call. That is why it is not an option of `backfill seed`: a reset
     must work with no network.
7. **The contact URL on `api`.** `compose.prod.yaml`'s `api` gains `ES_CCNEWS_CONTACT_URL: ${ES_CCNEWS_CONTACT_URL:-}`,
   exactly as `worker` has it, from the same `--env-file /etc/es/host.env` of every `compose` run. `Settings.from_env`
   validates the value at every start (an `https` URL with no credentials, query, spaces or parentheses). So an invalid
   value now stops the `api` as well as the `worker`. The two share one validated value from one file. The validation is
   not weakened.
8. **RB-5's cold path and the checklist.** A real cold path's step 5 opens with `es-admin registry show`, which must
   list a stored version, once step 4 has started the stack (`es-admin` runs in `api`). The user-state copy holds
   `outlets` and `outlet_registry_versions` (`ops/vm/lib/es_host/userstate.py` `TABLES`), so a copy made after the first
   load restores the registry. If none is listed, each committed version is loaded in order from 1. Then come
   `backfill reset --dry-run`, `backfill reset --reason "cold path"` and `backfill seed`. RB-4 and RB-1 gain no step: a
   snapshot holds the whole database, and a deploy never empties the registry. `ops/launch-checklist.md` gains L-9.

## Consequences

- Production can load its registry through an audited, role-bound command, and an empty registry can no longer
  silently consume a backfill: the first `ingest_file` claim fails loudly and `jobs-failed` fires within the hour.
- The post-merge deploy restarts the stopped worker before any load (`es-deploy` recreates `worker`). Under the guard
  that is harmless: each queued `ingest_file` job fails `registry_missing` and leaves its file; `jobs-failed` fires (an
  `ops.alert` line each hour, A2's mail). The operator accepted it as written (GATE DECISIONS 2026-12-29T09:01:56Z).
- A reset must follow any load that comes after files were read without a registry, and the cold path gains that step.
- A file that legitimately admits nothing is read again by every reset (harmless, rare).
- A re-read of a file part-read before the guard undercounts its admitted pages (accepted, above).
- What stays live-unverified: production's loads, the reset of H19's files, the seed by the runbook's plain
  `compose exec api` (the contact URL), and the backfill to its end (D-M4c.10b-1, the orchestrator's after the merge).

## Alternatives considered

- **A path argument to `registry load`.** Rejected: a stored version would no longer be exactly a committed file
  (ADR-005), and the command would open a file outside the release.
- **v2 alone.** Equivalent pages, but `outlet_registry_versions` would not hold the committed sequence and the
  later-version path would never run in production before the next real version.
- **A retryable `registry_missing`.** Rejected: it burns the attempts the backfill needs, and nothing would hold the
  files back for an explicit, audited re-queue.
- **Adding `registry_missing` to ADR-087's configuration set.** Rejected: an empty registry in production is a fault.
- **Deleting stored documents to recount a re-read file.** Rejected: a corpus change no reset should make.
- **A `reset` option of `backfill seed`.** Rejected: the seed needs the network; the reset must work without it.
- **Counters as the reset's evidence.** Rejected: a cold path restores counters while the corpus is gone.
- **A `compose stop worker` after the deploy.** Not chosen by the operator; it needs new words and gains nothing under
  the guard.

## Revisit trigger

- A registry version that tightens an outlet with enough stored documents that its load passes `es_api`'s 5 s timeout
  (the load exits 1; the command then needs a bounded re-resolve or the worker role).
- The reset's selection on a production-sized `ingest_files` passing 5 s (the `documents_origin_file` index is its
  bound).
- A second document source whose files a backfill reads (the reset reads `adapter_id = 1` only).
- Any change to §3.4's lock order or to the fence.

Not taken here: OPEN FINDINGS 2026-12-28's drill-VM row (es-drill's `es-snapshot-sweep.timer` and
`es-reboot-window.timer` not gated by `/etc/es/drill`, and RB-5 step 1's `pd-standard` disk). Its trigger is the next
insert touching `ops/vm`, and this one does not.
