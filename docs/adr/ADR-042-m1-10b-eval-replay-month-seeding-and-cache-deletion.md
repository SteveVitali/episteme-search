# ADR-042: M1.10b: `eval-replay`'s new UTC month seeded from the previous month's copy, and the deletion job on `main`

- **Status:** Accepted
- **Date:** 2026-12-14
- **Ticket:** M1.10b
- **Requirement ids:** REQ-D3-21, REQ-D3-22 (indexed to M1.10; this ticket changes how `main` keeps the cache warm
  across a month and owns no id); REQ-D3-02 and REQ-E1-05 cited (the 97-day bound per copy, the CI cache named)
- **Spec:** Part 10 §10.12 ("Materialize", the tier-2 paragraph), §10.6 (the retention row "Article text: … the CI
  cache …" and the text-copy bullets); Part 04 §4.3 (the rate for `data.commoncrawl.org`; "Parallel ranges are not
  used"); Part 11 §11.6 (the `eval-replay` row, "Minutes"), §11.4.4 (the "Locator" row)
- **Supersedes in part:** ADR-039 §3's claim that a copy is at most a month old, and its Consequence that a new UTC
  month leaves pull requests cold until `main` runs; ADR-040 §2's last sentence ("a copy is at most a month old"), its
  Consequences "The month boundary", "The month-seeding option" and "Actions cache use", and its Alternative "Deleting
  old partial entries"

## Context

ADR-040 made the materialization resumable within a UTC month. Each new month's key starts from nothing, and the
archive throttles. On `main` the slice grew by 3 to 295 records a run (median about 30), and a run costs about 12
minutes (`docs/build/readouts/GATE-G1.md`, addendum 3). Refilling 1,367 records each month therefore takes about 5 runs
at the best rate and about 46 at the median: about 60 to 550 minutes of the 1,800-minute throttle, every month.

The operator's words, ledger GATE DECISIONS, verbatim:

- 2026-12-14T20:41:38Z (GATE-G1, "ADR-040 seeding"): "Yes, seed from last month (Recommended)".
- 2026-12-14T21:38:06Z (M1.10b, deliverable 4): "Keep 7 as a standing rule (Recommended)". Kept here only as the
  fallback reading below.
- 2026-12-14T21:56:59Z (M1.10b, deliverable 4, attempt 2): "CI deletes last month's copies (Recommended)".

The seed must not let any copy outlive its 97-day bound (§10.6, Q-57; REQ-D3-02, REQ-E1-05) in the copy cache or in
any Actions cache entry. An entry is a copy of what it holds. Attempt 2 of this ticket read the repository's cache
list (2026-12-14T21:40Z to 21:41:57Z): 24 of 43 entries were unused for more than 7 days and still present, the oldest
11 d 14 h. GitHub's eviction of unused entries therefore bounds nothing, so the bound is held by deleting entries.

§10.12 keys the cache by (manifest hash, `extraction_vid`, UTC month) and says only `main` writes it; §10.6 sets 97 days
per copy from fetch. Seeding keeps the key tuple and the writer, and the prune and the deletion below keep the bound.
So it departs from ADR-039 and ADR-040, not from §10.12's or §10.6's text.

## Decision

1. **One definition.** `ops/ci/eval_replay_cache.py` (standard library, the runner's Python 3.12) defines the month
   arithmetic, `SEED_WINDOW` (7 days), `DELETION_CADENCE` (1 day), `DELETION_MARGIN` (2 days), the horizon and the key
   grammar (`eval-replay-<16 hex>-<vid>-<YYYY-MM>[-partial-<run>-<attempt>]`). `eval/es_eval/replay.py` imports it
   (`from ops.ci import eval_replay_cache`; `.` is on the path in CI and in pytest), and `replay.cache_key` and
   `PARTIAL_SEPARATOR` are its. The deletion job runs the same file.
2. **The keys, from one clock reading.** `es-eval replay key --github-output` writes `key`, `seed_key` (the same tuple,
   the previous UTC month; January's is December of the year before), `seed_allowed` and `horizon`. The later steps
   read them and never recompute the month, so a run that crosses a month's end keeps one month. `--month` still prints
   that month's key and is refused with `--github-output`. The `eval-replay` job exports `key` as a job output.
3. **The restore order** (`replay.restore_choice`, which the workflow mirrors): the current month key exactly, then
   the current month's newest partial (ADR-040 §2, unchanged); then, only on `main`, while `seed_allowed` is true and
   when the first restore's `cache-matched-key` is empty, a separate step, "Restore last month's copy as a seed (main
   only)": `key: seed_key`, `restore-keys: seed_key-partial-`. That is the previous month key exactly, else its newest
   partial. GitHub's "Dependency caching" reference (github/docs
   `content/actions/reference/workflows-and-actions/dependency-caching.md` @ 62dbf412a8af) gives the order: the exact
   `key`, then prefix matches of `key`, then `restore-keys`, the most recently created first. The step therefore uses
   ADR-040's explicit form rather than the bare key's own prefix match. `actions/cache` @ 55cc8345863c (v6.1.0) sets
   `cache-hit` only on an exact match and `cache-matched-key` only when something was restored (`restore/README.md`,
   `src/restoreImpl.ts`, `src/stateProvider.ts`). A pull request never takes the seed restore, and the seed restore
   never crosses a manifest hash or an `extraction_vid`.
4. **The seed window.** The first 7 days of a UTC month, from 00:00:00Z on day 1 up to 00:00:00Z on day 8.
5. **The admission horizon, from the deletion's timing.** The horizon of month M is the first instant of M+1 +
   `SEED_WINDOW` + `DELETION_CADENCE` + `DELETION_MARGIN`. December's is 2027-01-11T00:00:00Z, January's
   2027-02-11T00:00:00Z, February's 2027-03-11T00:00:00Z, March's 2027-04-11T00:00:00Z. The terms:
   - M's entries stay readable as a seed until M+1's window ends;
   - the deletion job runs on every scheduled run on `main` (daily, 04:53 UTC), gated by neither the throttle nor the
     `eval-replay` job's result, so the first run after the window falls within a day;
   - the margin is a judgment: one scheduled run delayed or dropped, and one failed deletion retried. GitHub's
     `schedule` documentation (`data/reusables/actions/schedule-delay.md` @ 6e33ce1553a5) says: "The `schedule` event
     can be delayed during periods of high loads … If the load is sufficiently high enough, some queued jobs may be
     dropped."

   GitHub's unused-entry eviction is not a term. The answer of 2026-12-14T21:38:06Z survives only as the fallback
   reading: the repository's retention setting read `{"max_cache_retention_days":7}` (2026-12-14T21:01:41Z and
   21:40:32Z, and again at 22:15:44Z); attempt 2 saw unused entries outlive it. If no run on `main` happens for longer
   than the margin, that eviction is the only other removal, and it is not a bound. The original contract's
   stop-and-ask on a longer retention setting is retired, because no term depends on it.
6. **The prune** (`es-eval replay prune`, `replay.prune`), on every run on `main`, after both restores and before the
   status count and any save, against the key step's horizon. It is an allowlist in two stages: `CopyCache.purge()`,
   then every name in the cache directory is deleted except `CACHEDIR.TAG` and the `.bin`/`.json` pairs of the records
   kept. That includes stray records, orphan `.bin` files, temporary files and directories. A record is kept only if it
   is in the slice, passes `record_verified` (unexpired; its bytes match their SHA-256 and the manifest's digest; its
   metadata readable), and its fetch time + 97 days is at or after the horizon. Seeding never resets a fetch time. A
   pruned record counts as missing and is fetched again at §4.3's rate, and a fresh fetch meets the horizon by
   construction (97 days ahead against at most about 41). On a current-month restore the prune deletes nothing unless
   a record went bad. The step writes `seeded` and `restored_from`, a notice, and a step-summary line. Pull requests
   prune nothing, because they never save.
7. **The save rule, computed.** A `Save decision` step (`if: always() && steps.status.outcome == 'success'`) calls
   `replay.save_decision` with the event, the ref, the current-month `cache-hit`, `seeded`, and the latest `complete`,
   `grew` and `have` (after the fetch when it ran). It writes `save` as `month`, `partial` or `none`:
   - `month`: the copy is complete and verified and the current month key was not an exact hit. A complete seed is
     saved under the current month key in the run that restored it, and that run measures;
   - `partial`: the copy is incomplete and either grew, or the run seeded and the pruned copy holds a record (so the
     first seeded run gives the month an entry of its own);
   - `none`: anything else, and always off `main`.

   The save steps read only `steps.save.outputs.save` and `refs/heads/main`, and save only under `steps.key.outputs.key`
   (the month key, or `…-partial-<run>-<attempt>`), never `seed_key`. `decide` reads only the current-month restore's
   `cache-hit`: a seed's exact hit is never "warm", never suppresses the month-key save and never lets a pull request
   measure. The measure still runs only on a complete, verified slice.
8. **The deletion job, `cache-cleanup`.** It is a separate job: `needs: [minutes, eval-replay]` and
   `if: ${{ !cancelled() && github.event_name != 'pull_request' && github.ref == 'refs/heads/main' }}`, so it runs on
   every scheduled or dispatched run on `main`, including when the throttle skipped `eval-replay` or `eval-replay`
   failed. `timeout-minutes: 5`; the workflow's `concurrency` group keeps two runs on `main` apart. Its steps are the
   pinned checkout with `persist-credentials: false`, and one `run`, `python3 ops/ci/eval_replay_cache.py --repo
   "$GITHUB_REPOSITORY"`, with no dependency install, no `setup-uv` and no cache step. Its env is `GITHUB_TOKEN:
   ${{ github.token }}` and `EVAL_REPLAY_KEY: ${{ needs.eval-replay.outputs.key }}`. The key arrives only through
   `env`, and a value that is not a month key of the grammar reads as empty: the `eval-replay` job installs
   dependencies and runs pull-request-reachable code, so its output is untrusted to a job holding a write permission.

   It is a separate job because job permissions are static: `actions: write` in the `eval-replay` job would reach
   every step that runs third-party code and the measure, and on pull requests.

   **The command** reads the clock once. It lists every `eval-replay-` entry of every ref with `key=eval-replay-`,
   `sort=created_at`, `direction=asc` and 100 a page across all pages. `created_at` is stable while the list is paged;
   the default order, last access, moves under a concurrent restore. GitHub's REST description
   (github/rest-api-description `api.github.com.json` @ e8d05c0d8816: `actions/get-actions-cache-list` with its `key`
   "explicit key or prefix" and `ref` filters, `page`/`per_page` at most 100; the `id`, `key`, `ref`, `created_at`,
   `last_accessed_at` fields) is the source. The command then computes `eval_replay_cache.plan` and deletes by id
   (`actions/delete-actions-cache-by-id`, 204). A 404 counts as already gone. Any other failure is reported per key,
   the rest are still attempted, and the job then fails. The plan is recomputed from the live list on every run, so a
   failed or skipped deletion is retried by the next run on `main`. A failed list is an `::error` and fails the job.
   Keys are escaped (`%`, CR, LF) inside workflow commands. The token is never printed, and the transport follows no
   redirect, so it never leaves `api.github.com`. The key grammar reads the vid non-greedily, so a partial suffix is
   never read into the vid.

   **The plan.** M is the instant's UTC month, and W the end of M's seed window. "M is complete" means `main` holds the
   entry whose key is the run's month key, of month M. Only `main`'s entries decide what is kept, because a pull
   request can save any key under its own ref.
   - a. Earlier months: when M is complete or at or after W, every entry of every earlier month goes, whatever its
     tuple or ref. Before then, months before M−1 go. Of M−1, each tuple keeps only what the seed restore reads on
     `main`: its month key, else its newest partial by `created_at`.
   - b. Among `main`'s entries of M, per tuple: every partial goes once the month key exists, else all but the newest
     partial.
   - c. Keys that do not start with `eval-replay-` are never listed or deleted. An `eval-replay-` key outside the
     grammar is not deleted: on `main` it is an error and the job fails, and on another ref it is a warning.
   - d. A deletion of month L at or after L's horizon is still made, reported as an `::error`, and fails the job.
   - e. A month after M is treated as rule c treats a key outside the grammar.

   **The fail-safe.** If a deletion fails or is skipped, the seed restore still runs only while `seed_allowed` is true.
   The window's end is before the previous month's horizon at every hour of 2026-12 to 2028-12 (a unit test). Every
   restored record is pruned against the current month's horizon, and the measure needs a complete, verified copy. So
   no measure runs on a seed whose bound has passed.
9. **The permission, pinned** (`tests/unit/test_workflows.py`):
   - the workflow-level `permissions` stay exactly `contents: read`, `actions: read`;
   - `cache-cleanup` alone holds `actions: write`, with exactly `{actions: write, contents: read}`;
   - no other job in any workflow holds a write permission, a `write-all`/`read-all` string, or widens its workflow's
     permissions;
   - the job's `if` is the exact string above, and it has `needs` on `eval-replay`;
   - the job reads no `secrets.` or `vars.`;
   - no `${{` appears in its `run`, and `needs.eval-replay.outputs.key` appears only in its `env`;
   - its only `uses:` is the pinned checkout without credentials or `ref`, and its only `run` is `python3
     ops/ci/eval_replay_cache.py` with no `uv`, `pip`, `make` or cache action;
   - there is no `pull_request_target`, `workflow_run` or `workflow_call` trigger;
   - the module imports only the standard library and parses as Python 3.12.

   The sources, as read:
   - The REST permission data (github/docs `src/github-apps/data/fpt-2022-11-28/server-to-server-permissions.json` @
     f05abc66006e): deleting a cache by id or by key needs the "Actions" repository permission at `write`, for
     installation (server-to-server) tokens, with no additional permission.
   - The `GITHUB_TOKEN` "is a GitHub App installation access token" (`content/actions/concepts/security/github_token.md`
     @ 25d85ce313f1).
   - `jobs.<job_id>.permissions` sets a job's own `GITHUB_TOKEN` permissions, and `actions: write` "permits an action to
     cancel a workflow run" (`data/reusables/actions/github-token-scope-descriptions.md` @ d1a0081f2407).
   - GitHub's own "Managing caches" how-to (`content/actions/how-tos/manage-workflow-runs/manage-caches.md` @
     1484a08c7c56) deletes caches from a job with `permissions: actions: write` and `GH_TOKEN: ${{ github.token }}`.
   - The repository's settings, read 2026-12-14T22:15:44Z with the operator's `gh` login:
     `{"default_workflow_permissions":"read","can_approve_pull_request_reviews":false}` and
     `{"enabled":true,"allowed_actions":"all",…}`, on a public, user-owned repository, so no organization or enterprise
     ceiling applies.
   - "How permissions are calculated for a workflow job" (`workflow-syntax.md` @ 83f52e288f5c): the default, "then
     adjusted based on any configuration within the workflow file, first at the workflow level and then at the job
     level". So the job's `actions: write` takes effect over the read-only default.

## Consequences

- **The limit of the lint.** The lint pins `main`'s file. A same-repository pull request runs its own edited copy of
  the workflow, and its author could widen that copy's permissions for their own run. No lint prevents this, and the
  trust boundary is the set of people with write access. A fork's pull request gets a read-only token whatever its
  file says: "if the workflow was triggered by a pull request event other than `pull_request_target` from a forked
  repository, and the **Send write tokens to workflows from pull requests** setting is not selected, the permissions
  are adjusted to change any write permissions to read only" (`workflow-syntax.md` @ 83f52e288f5c;
  `data/reusables/actions/forked-write-permission.md` @ 071ed75ada2d).
- **The residual risk: no run on `main` at all.** If the schedule is delayed, dropped or disabled ("In a public
  repository, scheduled workflows are automatically disabled when no repository activity has occurred in 60 days",
  `events-that-trigger-workflows.md` @ 872a25a87f9d) and no one dispatches, nothing deletes and nothing flags. The
  entries stay until a run on `main` resumes; that run deletes them and goes red (rule d). GitHub's eviction may
  remove them sooner, but it bounds nothing here. This is an unbounded leftover risk, not a bound. Its control is the
  red check on the next run (BM-CI-01) and the recorder's reading of the `eval-replay` runs on `main`.
- **What a seed saves, and when records are re-fetched.** With December complete, January's first run restores
  December's month key and prunes nothing: December's copies were fetched from 2026-12-14 on, so their bounds fall from
  2027-03-21, past January's horizon. It saves January's month key and measures, and its `cache-cleanup` deletes
  December's entries in the same run. The horizon drops a record two to three months after its fetch. A record
  fetched in the first days of a month (days 1 to 3 for December and January, 1 to 2 for February) drops in the second
  month after; later ones drop in the third. December's copies on `main` are all re-fetched in March, because March's
  horizon (2027-04-11T00:00:00Z) drops every record fetched before 2027-01-04T00:00:00Z. Against about 60 to 550
  minutes a month today, a full refill now comes about once every two to three months. A seeded month in between
  costs one run's minutes once the previous month was complete.
- **A red `cache-cleanup` also turns the throttle off for the next run.** `ops/ci/minutes.py` counts a run as completed
  only when the whole run concluded `success` (`?status=success`, then the measure step). A run on `main` that
  measured but whose `cache-cleanup` went red therefore leaves `main` "changed", and the next scheduled run fetches
  and measures again. If the red persists (a key on `main` it cannot place, a 403, deletions late every run), that
  repeats daily, costing about 12 minutes a run, until the operator acts on the red check. This is deliberate. The red
  is the control for the bound, and `minutes.py` is out of this ticket's scope. The cost is the alarm's.
- **ADR-039's pull-request consequence changes.** A new month is warm for pull requests after its first run on `main`
  only if the seed is still complete after the prune.
- **Actions cache use.** The job no longer leaves every removal to GitHub. `main` keeps at most the current month's
  month key or newest partial, plus the previous month's seed-readable entry until the window ends. Other refs'
  earlier-month entries are deleted too.
- **Retention dates (deliverable 8).** The dates recorded in `DEFERRALS.md` and the ledger cover M1.9's copies on the
  build machine: 2027-03-15T08:49:56Z (`es_eval_s1`, the packets, `es_eval_ci_slice`), 2027-03-18T00:15:10Z
  (`es_eval_post`), and the sample's own expiry. None covers the CI copy cache, so the prune applies no recorded date.
- **Landing.** The PR lands before 2027-01-01T00:00Z, or January fills from the archive as today and February seeds
  from January. If it lands after December's horizon, its first run on `main` deletes December's entries late, and
  that red check is the record. The live read (AC-8) is a `DEFERRALS.md` row.

## Alternatives considered

- **Count GitHub's eviction (7 days + 1, or 30 days with a monthly operator check).** Attempt 2's reads show unused
  entries outliving 7 days by an amount nothing bounds; the operator chose deletion.
- **`actions: write` on the `eval-replay` job.** It would reach the steps that run third-party code, and pull-request
  runs of a same-repository branch. A separate `main`-only job with no install keeps the write to one standard-library
  file.
- **Delete by key (`DELETE …/actions/caches?key=…`).** It deletes every ref's entries of that key at once, including
  those of refs the plan must leave alone. Deleting by id deletes exactly what was planned.
- **The bare `seed_key` without `restore-keys`.** It is equivalent by GitHub's documented order; the explicit
  `restore-keys` states the intent, as ADR-040 §2 does.
- **Pruning on pull requests.** A pull request never saves, so a prune there protects nothing.
- **Drop seeding.** Rejected by the operator's answer of 2026-12-14T20:41:38Z.

## Revisit trigger

- AC-8's live read (`DEFERRALS.md`): the first January run on `main` does not seed, or December's entries are not
  gone by 2027-01-11T00:00:00Z, or the deletion is refused (403).
- Any `cache-cleanup` run on `main` reports a late deletion, or an `eval-replay-` key it cannot place, or stays red
  for more than one run (the throttle then runs `eval-replay` daily).
- The repository's cache-retention setting, its workflow-permission settings, or its owner (an organization ceiling)
  change; or GitHub changes the cache API's permission.
- The schedule changes from daily, or scheduled runs on `main` stop.
- §10.12's key tuple or limit, §10.6's 97 days, §4.3's rate, or the slice changes.
- M3.8 extends this job with the Ask replay (it inherits these decisions).
