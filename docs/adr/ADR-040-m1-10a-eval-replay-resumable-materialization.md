# ADR-040: M1.10a: `eval-replay`'s materialization resumable across runs on `main`

- **Status:** Accepted
- **Date:** 2026-12-14
- **Ticket:** M1.10a
- **Requirement ids:** REQ-D3-21, REQ-D3-22 (indexed to M1.10; this ticket completes their live stage on `main`);
  REQ-E1-10 cited (the minutes throttle, M0.1's)
- **Spec:** Part 10 §10.12 ("Materialize", the tier-2 paragraph); Part 04 §4.3 (the archive's rate and backoff,
  "parallel ranges are not used"); Part 11 §11.6 (the `eval-replay` row, "Minutes"), §11.4.3 (the socket guard and
  the `network` marker audit), §11.4.4 (the per-copy 97-day bound)
- **Supersedes in part:** ADR-039 §2 (materialization as the job's `network` test) and §4 (the cold rule)

## Context
ADR-039 restored the slice's copy cache by its exact month key and saved it only after a materialize step that
succeeded outright. The archive answers range reads that miss its CDN with `503 SlowDown`: `eval-replay` run
49340756689 on `main` (dispatched 2026-12-14T16:54:04Z) failed after 3.5 minutes on eight tries of one record, and
M1.10's own local fetch saw 61 `206` against 104 `503` (`docs/build/runs/M1.10.md`, Block). Every throttled run threw
away what it had fetched, so the 1,367-record slice could never finish inside §10.12's 15-minute step, and §10.12's "on
`main` the cache must be warm" could not be met. The operator decided (GATE DECISIONS 2026-12-14T17:13:04Z, GATE-G1
row 6) that the fetch be made resumable so that "scheduled and dispatched runs accumulate" until the slice is complete.

## Decision
1. **Partial copies under immutable, run-unique keys.** A run on `main` whose copy grew but is still incomplete saves
   it as `<month key>-partial-<github.run_id>-<github.run_attempt>` (`replay.PARTIAL_SEPARATOR` = `-partial-`). An
   Actions cache entry is immutable, so a fixed partial key could be written once only; a run-unique key never
   collides. The save runs under `always()`, so it follows a failed or timed-out fetch, and after a cancellation when
   the runner allows it, and only when the status step says the copy grew (`grew == 'true'`, a string output:
   workflow conditions compare outputs as strings).
2. **The restore prefix stays inside the month tuple.** The restore asks for the month key and, after an exact miss,
   `restore-keys: <month key>-partial-`, newest first. The Actions cache already prefix-matches `key` itself after an
   exact miss, so the bare month key would restore a partial too; `restore-keys` states the intent. Either way the
   prefix is the month key, so only a copy of the same (manifest hash, `extraction_vid`, UTC month) is restored, and
   a copy is at most a month old (ADR-039 §3).
3. **Complete means every record verifies, and only that is measured.** `es-eval replay status` counts the slice's
   records that are cached, under 97 days old, byte-identical to their recorded SHA-256 and whose payload matches the
   manifest's digest (`replay.slice_status`); it prints `materializing: k of 1,367` or `complete: 1,367 of 1,367` and
   writes `have`, `total`, `complete` (and, with `--since`, `grew`). The total is the slice's count. `decide` reads the
   restore's `cache-hit` (true only on an exact month-key match, never `cache-matched-key`) and `complete`: a pull
   request measures only on an exact hit with a complete slice, else "not run, cold cache"; `main` measures a complete
   slice (an exact hit, or a restored partial that is already whole) and otherwise materializes. The month-key save
   needs `main`, a complete slice and no exact hit. The measure step runs only when the status says complete, and
   `replay run` itself refuses an incomplete cache before it touches a database.
4. **The materialization ends itself.** The job's network step is `es-eval replay materialize` (no longer the
   `network`-marked test, which stays the local full check, unchanged). It fetches the missing records one at a time
   in the slice's order through the archive client: single ranged reads, the process's one host bucket (§4.3's 3 a
   second), the client's backoff (full jitter, base 2 s, cap 5 min, 8 tries), all unchanged. An in-step deadline
   (`replay.MATERIALIZE_DEADLINE_S`, 10 minutes) binds inside a retry chain: the bucket is wrapped so a request
   starts only before the deadline (`DeadlineBucket`, which still takes every token from the host bucket), and the
   client's backoff sleeper raises instead of sleeping past it (`deadline_sleeper`). 10 minutes leaves the slowest
   request the client can make (30 s to connect, 30 s to write, then the response and two body reads at up to 60 s
   each, 240 s) and the process's start inside the step's `timeout-minutes: 15`, which stays the hard stop; the
   workflow lint checks that sum against the client's own timeouts. When the client ends a record's chain
   (`UpstreamUnavailableError`) the record's chain is begun again after the wait the chain's ninth try would have had
   (full jitter up to 256 s, as the queue's retry waits in production); a body read that broke
   (`ReadInterruptedError`, a timeout inside the body) is begun again after a base-step jittered wait. Both waits go
   through the deadline-bound sleeper. Nothing raises the rate. A run stopped
   by throttling or by its deadline exits 0; any other error fails the step (a digest mismatch, another status, a
   missing contact URL, a code error).
5. **No torn copy.** `CopyCache.put` writes the data and then the record each to a temporary file in the same
   directory and renames it into place. A record that is missing or unreadable reads as absent (`CopyCache.entry`
   returns None) and the copy is fetched again; `purge` (run at the start of each materialize) also deletes temporary
   files a killed write left. The 97-day bound, the key rule and `CACHEDIR.TAG` are unchanged.
6. **Concurrency on `main` never cancels.** `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`: two runs
   on `main` never fetch at once (§4.3's rate is per host, not per job), and a run is never cut off by a newer one
   before its partial save. GitHub keeps one running and at most one pending run per group, a newer pending run
   replacing an older one, so a burst of dispatches collapses to one run. Pull requests still cancel.
7. **The throttle counts only a measured run of this month.** `ops/ci/minutes.py --work-step "<step>"`: a run counts
   as completed only when the work job succeeded, that step succeeded and the run was created in the current UTC
   month. `eval-replay.yml` passes `--work-step "Replay, egress blocked"`. A materializing run (measure skipped)
   therefore leaves `main` "changed", and the next scheduled run continues; the first scheduled run of a new month
   works too, because the month key is new and cold. The warrant is §10.12's "on `main` the cache must be warm" and
   the operator's words of 2026-12-14T17:13:04Z ("scheduled and dispatched runs accumulate"). The cadence rule (daily,
   weekly above 1,800 minutes in the UTC month) and the hand-dispatch rule are unchanged, and `nightly` passes no work
   step.
8. **Materialize-only runs start no database.** The test database starts under the measure's own condition.

## Consequences
- **Outcomes.** A run on `main` that ends with the slice incomplete logs a notice and the step-summary line
  `eval-replay: not run, materializing: k of 1,367 (n fetched this run)`; it is not a failure unless a non-throttle
  error failed the fetch, and it never prints `eval-replay: PASS`. A pull request reads "not run, cold cache" whenever
  the month key is not an exact hit, with `main`'s count so far; it never fetches and never saves.
- **The month boundary (a departure from an assumption, not from a requirement).** Accumulation restarts at each new
  UTC month's key, so every month re-fetches the slice over as many runs as the archive's throttle requires. §11.6's
  minutes table assumed `eval-replay` at 465 minutes in a busiest month (Part 10 §10.12, "assumed"), which allowed one
  cold materialization of 15 minutes. The measured rate is what the throttle allows: M1.10's local log read 61 `206`
  to 104 `503` (a request succeeds about 37% of the time), run 49340756689 fetched nothing in 3.5 minutes, and
  M1.10a's local check of `es-eval replay materialize` (2026-12-14T17:48:08Z, 4 records missing, a 240 s deadline)
  fetched 3 in 212 s, beginning one chain again, then stopped at its deadline: about one record a minute under the
  throttle. A materializing run bills its setup plus up to 15 minutes, about 20 minutes; at k records a run the
  month's slice needs ⌈1,367 / k⌉ runs and about 20 · ⌈1,367 / k⌉ minutes: about 220 minutes at k = 130, 920 at
  k = 30, and at k below about 16 the 1,800-minute throttle turns the schedule weekly before the slice completes. The
  local reading (about 10 records in a 10-minute window) is below that line, so if the runner sees the same throttle,
  a month's slice does not complete on the daily schedule alone inside the throttle: the month-seeding option below
  and the first runs on `main` decide it. The 1,800-minute throttle stays the binding rule; the GATE-G1 unit replaces
  this estimate with the first runs on `main`.
- **The month-seeding option, for the operator.** Seeding a new month's key from the previous month's complete copy
  would cut the monthly re-fetch to the records past 97 days of age, but it changes ADR-039's "at most a month old"
  rule (§10.12's UTC month in the key), so it is out of this ticket's scope: the GATE-G1 unit raises it in its readout
  as a question.
- **Actions cache use.** Partial entries grow to at most one slice each (about 83 MB, the local copy cache's size at
  M1.10). The repository's 10 GB cap applies with least-recently-used eviction (shared with setup-uv's cache), and
  GitHub evicts an entry unused for 7 days; the job holds no `actions: write`, so it never deletes an entry itself.
- **I-6 holds by construction.** Every copy keeps its own fetch time across saves and restores; a chain of partial
  copies lives inside one UTC month, so no copy in it is near 97 days, and an expired copy would count as missing.
- **D-M1.10-1's check changes shape.** The completing run may skip the fetch (a complete partial restored): the check
  is now the status step reading complete, the month-key save succeeding (or the month key an exact hit) and the
  measure logging `eval-replay: PASS` with identical passes within 360 s.
- The local full check (`make eval-replay-materialize`, the `network` test) still fails on the first error; it is not
  run in CI.

## Alternatives considered
- **One fixed partial key, overwritten.** Actions cache entries are immutable: the second save would fail.
- **Deleting old partial entries.** Needs `actions: write`, which the job does not hold; eviction is GitHub's.
- **Raising the rate, or parallel ranges, to finish in one step.** §4.3 forbids both ("parallel ranges are not used,
  because Common Crawl answers bursts with 503").
- **Lengthening the 15-minute limit.** §10.12 fixes it; a change is the operator's (stop-and-ask in the contract).
- **A deadline only between records.** One record's chain can run about 4 to 12 minutes (up to 254 s of jittered
  sleeps over 8 tries plus read timeouts), so a between-records check would let the hard stop kill the step and lose
  the partial save's `grew` reading; the deadline binds inside the chain instead.
- **Treating `cache-matched-key` as warm.** A prefix match restores a partial copy; only the status step's count says
  whether it is complete.
- **Seeding a month from the previous one.** See Consequences; out of scope.

## Revisit trigger
- The first runs on `main` (the GATE-G1 unit's reading): records per run far from the estimate, or a month that does
  not complete inside the 1,800-minute throttle.
- The operator rules on month seeding.
- M3.8 extends this job with the Ask replay (it inherits these decisions).
- §10.12's materialize limit, the cache key tuple or §4.3's rate or backoff changes.

Superseded by ADR-042 (2026-12-14) in part, M1.10b: §2's last sentence ("a copy is at most a month old"); the Consequences "The month boundary", "The month-seeding option" and "Actions cache use" (a new month seeds from the previous month's copy, and a `main`-only job deletes earlier months' entries); and the Alternative "Deleting old partial entries".

Superseded by ADR-049 (2026-12-15) in part, M3.4b: decision 4, "a body read that broke (`ReadInterruptedError`, a timeout inside the body) is begun again after a base-step jittered wait". A broken body is first resumed inside the read, through the same bucket and sleeper; the record is begun again only when the read has spent its 8 tries or cannot be resumed.
