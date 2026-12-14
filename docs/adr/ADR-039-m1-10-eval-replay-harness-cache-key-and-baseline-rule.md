# ADR-039: M1.10: the `eval-replay` harness and job, its cache key and `main`-only write, and the baseline update rule

- **Status:** Accepted
- **Date:** 2026-12-12
- **Ticket:** M1.10
- **Requirement ids:** REQ-D3-21, REQ-D3-22, REQ-D3-24
- **Spec:** Part 10 §10.12 (`eval-replay` in CI: every row except "Ask replay"); Part 04 §4.3 (the archive's request
  rate); Part 11 §11.4.3 (the socket guard and the `network` mark), §11.4.5 (FakeVoyage replay), §11.6 (the
  `eval-replay` row and the minutes rule)

## Context
§10.12 lists what tier 2 does (materialize, ingest, search twice, compare, invariants, latency proxy) but not how the
job is cut into steps, how the cache key is spelled, which cache action writes it, how a pull request learns that the
cache is cold, how the baseline is rewritten, or what clock the replay ranks against. The ticket owns three of those
decisions outright (its `## Notes`): the replay harness and job that M3.8 extends with the Ask replay (REQ-D3-23), the
`baseline.json` update rule, and the cache key with its `main`-only write. Building it also forced choices the spec
leaves open: the recency clock, what a rerank miss does in a pipeline that degrades on vendor errors, and how the
filter and suppression invariants run when rerank scores exist only for the recorded superset.

## Decision
1. **One command, four steps.** `es-eval replay key | decide | materialize | run` (`eval/es_eval/replay.py`; the
   measure in `eval/es_eval/replay_run.py`). The workflow (`.github/workflows/eval-replay.yml`) calls them in that
   order; `make eval-replay-materialize` and `make eval-replay-measure` run the same steps locally. M3.8 adds the Ask
   replay as a further part of `run` (or a fifth step) and its own baseline file; nothing here changes for it.
2. **Materialization is a `network`-marked test.** `tests/network/eval_replay/test_materialize.py` is the job's only
   step outside the socket guard (§11.4.3's marked network step), and it reads only through the archive client
   (`CcNewsClient`, host pinned to `data.commoncrawl.org`, §4.3's host bucket and backoff), one ranged read a record,
   each payload checked against S1's manifest digest. It writes the copy cache (`es.ops.copy_cache`), whose per-entry
   fetch time refuses a read past 97 days (§11.4.4, I-6).
3. **The cache key** is `eval-replay-<first 16 hex of the manifest SHA-256>-<extraction_vid, non-alphanumerics as
   '-'>-<UTC YYYY-MM>` (`replay.cache_key`). The directory is the copy cache's base under
   `$RUNNER_TEMP/xdg-cache`, exported as `XDG_CACHE_HOME` through `GITHUB_ENV` by the job's first step after the
   checkout (a job-level `env` cannot read the `runner` context; no home path is written in the repository). The job restores with `actions/cache/restore` and saves with `actions/cache/save` under
   `github.ref == 'refs/heads/main'`; the combined `actions/cache` (whose post step saves on any ref) is not used, and
   the workflow lint asserts both.
4. **The cold rule** (`replay.decide`): a cache hit measures; a miss on a pull request, or on any ref but `main`,
   reports **"not run, cold cache"** (a notice and the step summary) and measures nothing; a miss on `main`
   (scheduled or dispatched) materializes, saves, then measures. A cold pull request therefore passes visibly
   without measuring, which is what §10.12 asks for.
5. **The measure runs with egress blocked for the whole process.** `replay run` installs
   `tests.support.netguard.block_process_egress()` before anything else and refuses a non-loopback DSN; libpq is
   held to loopback by that check (the guard cannot see C sockets). FakeVoyage runs in strict replay for embeddings
   *and* rerank (`rerank_replay_key`); because the search pipeline degrades on a vendor error rather than raising
   (§5.6.3), every miss is also recorded in `FakeVoyage.misses`, and the run fails on any miss and on any search not
   served `hybrid` + reranked. No vendor key is read and no real client is built (the measure imports only the
   fake).
6. **The recency clock is S1's.** The replay sets `instance_state.ingested_through` to S1's recorded value
   (`replay.S1_INGESTED_THROUGH`, 2026-12-01T02:29:56Z) and the opt-out time to the one the recordings were paid under
   (read from `eval/reports/m1.9-ci-recordings.json`), so recency's age (Part 05 §5.6.4) and therefore the ranking
   are the same on any calendar day.
7. **The invariants run with rerank off.** Filtered and post-suppression result lists contain documents whose rerank
   pairs the superset never recorded, so those searches use the shipped settings with `rerank_enabled = false`;
   the filters (sources, excluded sources, a two-day date window) are checked on 20 queries, the suppression removes
   each of those queries' top document through `apply_suppression` and searches again (last, since it changes the
   corpus), and the teaser-only check reads the index directly. Each invariant also fails when it was not exercised
   (no filtered result read, no teaser-only document, nothing suppressed, or a search not served `hybrid`), because
   an empty or degraded list holds every invariant vacuously (`replay.invariant_failures`).
8. **The latency proxy explains the legs' own statements.** A recording cursor captures each statement the lexical and
   dense legs send for 10 queries (`replay.plan_query_ids`: the first 4 GS-T, 3 GS-K headline and 3 GS-K rare-keyword
   queries by id), each is run twice under `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` as `es_api` and the second (warm)
   reading kept: node types in pre-order, index names on index scans, shared buffers hit plus read. Before it the
   fresh database gets `VACUUM (FULL, ANALYZE)`, not a plain `VACUUM (ANALYZE)`: with the plain one, two fresh
   databases put a small lexical statement's shared buffers 35 and 25 apart (read 2026-12-12 on the local warm
   run), because the embed stage's updates, page pruning and autovacuum leave free space where their timing puts it;
   the full rewrite makes the layout a function of the data, and the 25% tolerance then measures the plan.
9. **The comparison reads the ranked ids as well as the metrics.** §10.12's tolerances apply as written, with "any
   query loses 0.2 or more" read over GS-T's nDCG@10 and GS-K's MRR@10 alike. Beyond them, `baseline.json` holds a
   digest of each query's whole ranked list (`ranked_ids`, 16 hex digits of SHA-256 over the served `url_key`s in
   order). A changed list fails unless the metrics improved with no failure, in which case it passes with an
   annotation. REQ-D3-21's acceptance, "a changed RRF tie-break fails", needs this: rerank orders the 50-document
   window by its replayed scores, so a fusion tie-break never moves a grade and shows only in the fused tail past the
   window. On the local warm run a planted tie-break (ties broken by the larger document id) passed with metric-only
   and top-10 comparisons, and fails with the whole-list digest. The stricter reading means a small within-tolerance
   drop that also reorders fails too; in a deterministic replay every reorder comes from a code or data change, which
   §10.12 asks to land with a rewritten baseline.
10. **The path filter is wider than §10.12's list.** Besides `es/search`, `es/llm`, `es/ingest`, the migrations and
   `eval/`, it names what else moves the replayed ranking: `config/search.toml`, `es/config/**`, `es/sources/**`,
   `es/db/**`, `es/domain/**` and `tests/fakes/voyage.py`.
11. **The baseline update rule.** `baseline.json` and `plans.json` are rewritten only by
   `make eval-replay-measure ARGS="--write-baseline --reason '<why>, see eval/reports/<report>'"`: the reason must cite
   an existing file under `eval/reports/`, and the files are written only from a run with no failure. Each carries its
   provenance (writing time, reason, commit, the slice's and the recordings' SHA-256), and a unit test fails when the
   committed baseline does not belong to the committed slice and recordings. A deliberate ranking change commits the
   rewritten files in the same pull request (§10.12 "Compare").

## Consequences
- A ranking, filter, index or determinism fault in `es/search`, `es/ingest` or the migrations fails a pull request
  whose cache is warm, with no key and no paid call; the local warm run read 117.2 s for the whole measure against the
  360 s limit.
- The cache can be warm only after the job has run on `main` with `ES_CCNEWS_CONTACT_URL` set (the archive's user
  agent; D-M1.4-1's repository variable, not yet set). Until then every pull request reads "not run, cold cache", and
  the first green run on `main` is owed (D-M1.10-1; GATE-G1 row 6).
- A quiet `main` can leave pull requests cold: the scheduled run materializes only when `main` changed (the minutes
  rule of §11.6), so after a new UTC month or the Actions cache's eviction of an unused entry, pull requests read
  "not run, cold cache" until something lands on `main` or the operator dispatches the job there (§10.12 O2). That
  is visible, not silent, and the job then measures on `main` after the merge.
- The slice saturates known-item recall (GS-K MRR@10 0.995 here), so the job catches mechanical faults only, as
  §10.12 says; quality decisions stay with the snapshot evaluation.
- Pinning the recency clock means the replay never sees a fault that only shows with a moving `ingested_through`;
  the recency unit tests own that.
- Plan shapes depend on the planner's statistics; the fresh database is `VACUUM (FULL, ANALYZE)`d over the whole
  slice (smaller than the sample), so they are reproducible on the pinned image, but a Postgres image change may need
  a new `plans.json` (an update under rule 11). The proxy reads a compacted layout, not the one production's
  incremental writes leave; it is a plan check, and production latency is measured on the VM (§10.13).

## Alternatives considered
- **`actions/cache` (restore + automatic save).** Its post step saves on any ref, including pull requests; rejected
  for §10.12's `main`-only write.
- **Materializing on a cold pull request.** A pull request's cache is readable only by its own re-runs, so it would
  re-fetch from the archive on every pull request; rejected (§10.12).
- **Rerank in projection mode for the invariants.** Projection scores differ from the recordings, so the invariant
  searches would not exercise the shipped ranking either; rerank off is the plainer, recorded-only choice.
- **The wall clock for recency.** Rankings would drift day by day and the comparison would fail without a code change.
- **A separate egress mechanism (a network namespace or firewall on the runner).** More moving parts and not testable
  locally; the §11.4.3 guard is the project's one mechanism and is unit-tested.

- **Metrics only, as §10.12's "Compare" lists them.** The planted tie-break passed; REQ-D3-21's acceptance clause
  could not be met.
- **Exact equality of every ranked list with no tolerance or improvement path.** It would contradict §10.12's
  "an improvement passes with an annotation".

## Revisit trigger
- M3.8 adds the Ask replay (REQ-D3-23) to this job.
- The CI slice, its recordings, the extractor or the Postgres image changes (a new key, baseline or plans).
- The first runs on `main` show the measure past 6 minutes on the 2-core runner, or plan shapes that differ from the
  local ones.

Superseded by ADR-040 (2026-12-14) in part, M1.10a: §2 (the job's network step is now `es-eval replay materialize`, resumable; the `network` test stays the local full check) and §4 (the cold rule also reads the slice's completeness; `main` saves partial copies under run-unique keys); the cache key (§3) and the `main`-only write stand.

Superseded by ADR-042 (2026-12-14) in part, M1.10b: §3's docstring claim that a copy is "at most a month old" (a copy under a month key is now at most about 97 days old, never past its bound; the key tuple is unchanged), and the Consequence that a new UTC month leaves pull requests cold until `main` runs (a seeded month is warm after its first run on `main` if the seed is still complete after the prune).
