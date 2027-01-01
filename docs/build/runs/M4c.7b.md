# Run ledger — M4c.7b (the search speed: diagnosis, the fix the evidence supports, a gated re-measurement)

- **Spec:** `docs/tickets/74b_M4c.7b__the-search-speed.md`
- **Base:** chain tip `build/m4c.7y-one-noisy-check-does-not-silence-another` @ d5f0026 (PR #94 merged to `main` as
  67c785c); the contract names M4c.7a's branch, and M4c.7y was inserted between them (manifest § Plan extensions
  2027-01-01)
- **Branch:** `build/m4c.7b-the-search-speed`, created from d5f0026
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line), read with GATE DECISIONS
  2026-12-31T20:14:13Z as the go for the one optional item (the drill copy: "Yes, one copy (Recommended)")
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2027-01-01T04:45:04Z

## Boundary read before the start (2027-01-01T04:46Z)

- `ci-boundary.sh --ticket M4c.7y --stack --no-wait`: `ci: pass #94@a41fe6e (test 53088803980; images 53088804068;
  eval-replay 53088803969)`; #94 merged.
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` rows (seq 73, 73a; OPEN
  FINDINGS 2026-12-30). With both left out of a working copy (restored by `git checkout`): `external: expected —
  chain-merged(M4b.4 … M4c.7a, M4c.7y)` under `ext:merge-in-order`; origin/main @ 67c785c.
- `pauseRequested: false`, `blockedOn` empty, no uncommitted LEDGER edit, `harness:` names this session: no switch.
- Gate status: the drill's yes is GATE DECISIONS 2026-12-31T20:14:13Z (expires at this ticket's close; void above $1, a
  step outside RB-5's path, or any write on es-vm).
- **Coordination (the driving session, 2027-01-01T04:46Z, cross-session message; not the operator's words):** the Mac
  is shared; heavy local work (image builds, the S1 timing runs and contention replay, any full pytest suite) waits
  for a slot it confirms, expected about 08:30Z; full suites run in CI only; targeted tests at most 2 workers; no edit
  under `ops/capper` or `ops/infra` unless the fix needs it. Acknowledged; this run follows it.

## Deferrals read

Read first (2027-01-01T04:50Z): D-M4c.7a-1 (this ticket's live part discharges it), D-M4c.7-4 (gets a dated note:
the Voyage lowering after the re-measurement), D-M4c.7-5 (DONE by M4c.7a under (b)), D-M1.4-1 (DONE with
D-M4c.10c-1), D-M4c.7y-2 (carried by D-M4c.7b-1's deploy), D-M4c.7z-1 (DONE 2026-12-31). No OPEN row is closable by this
run itself: every production reading waits for D-M4c.7b-1's deploy.

## Requirements

None owned. Cited: REQ-C2-23 and REQ-D3-25 (the VM benchmark and its graduation items), REQ-C2-09 and REQ-D3-14 (ρ, if
the dense leg changes), REQ-C2-29 (the early measurement's order of fixes), REQ-E1-14 (the trigger values).

## Acceptance criteria

1. Diagnosis report committed; each named breach has a cause marked shown or inferred; D-1 to D-4 in bounds, recorded
   with the pre-state (live-executed).
2. The fix follows deliverable 2's order; each rung taken or skipped with its reason; no graduation move, resize,
   moved target or changed §5.1.3 or §3.1.1 rule, or stop-and-ask with the numbers (engineered).
3. Quality held on S1 and `eval-replay` (identical ids, or §10.9's rules), reserve unread (fixture-verified).
4. Each part of the fix has a test that fails if it is removed (fixture-verified).
5. Evidence before the deploy recorded: S1 timings, D-3, the drill's figures, what only the deploy can prove
   (fixture-verified; staging-verified for the drill).
6. D-M4c.7b-1 exists with every act's path, pre-state and rollback, its spend, its rule without a yes and its addendum
   rule (engineered).
7. The universal phase-gate AC.

## Evidence log — production reads on es-vm (R-1's path and session)

Path: IAP SSH under the operator's login; `compose exec -T -e PGAPPNAME=es-speed -e PGOPTIONS='-c
default_transaction_read_only=on -c max_parallel_workers_per_gather=0 -c statement_timeout=30s' db psql -X -q -w -d es
-U es_api` (the runbook's `compose exec`; `es_api` by the db container's local connection, no secret read). Every
session read back `es_api, on, 0, 30s`. Query texts and vectors were bind parameters (`\bind`) streamed over the
session's stdin, so none was written on es-vm (the contract allows a 0600 temporary file; none was needed). Outputs
(tsquery texts, ids, timings) are kept outside git on the build machine (0600).

**Pre-state (04:47:55Z to 04:50Z):** `/healthz` 200 in 0.118 s, release `sha256:90b14d78970a…`,
`worker_heartbeat_age_s` 14; load 0.06, 0.21, 0.16 (2 vCPUs, 7.9 GB, no swap); containers up 6 h (`es-proxy-1` 25 h);
`pg_stat_statements` since 2026-12-25T23:21:37Z (0 deallocations), `es_api` mean 17.774 ms over 512,725 calls.

**D-1, statistics (04:50Z to 04:58Z), read, never reset:** captured in the report (`eval/reports/speed-2027-01-01.md`).
`es_api`'s role settings `work_mem=64MB, max_parallel_workers_per_gather=1, jit=off, statement_timeout=5s`; extensions
`plpgsql`, `vector` 0.8.7, `pg_stat_statements` 1.12 (no `pgstattuple` or `pageinspect`, so a GIN pending list cannot
be read without adding one: a write, not done); `es.ops.triggers` at 04:57Z: hot set 2.45 GB, CPU 8.3%, Dense, Lexical
and Rescoring "no data".

**D-4, logs (04:58Z):** journald for 2026-12-31T03:33Z to 04:33Z. Postgres: 51 `canceling statement due to statement
timeout`, the first 04:01:43Z, the last 04:27:03Z, every one on the level-2 statement (51 of 51 `STATEMENT` blocks hold
`document_id <> ALL ($3`); 1 unrelated `column "kind" does not exist`. The api: no `database unavailable` or `internal
error` line (the search route's 503 logs nothing, the contract's anchor); `client-ip-lost` lines (D-M4c.7-5). The
benchmark's `unavailable` count over both concurrency-4 passes is also 51 (20 + 20 GS-K `hybrid`, 5 + 3 GS-K `lexical`,
1 + 1 GS-T `hybrid`, 0 + 1 GS-T `lexical`). The api's `ops.metrics` lines at 04:33:28Z: `search_dense_serial` 0 and 3
(the two workers), `search_lexical_relaxations` 2,303 and 232 (= the level-2 statement's 2,535 calls),
`search_lexical_rank_cap_reached` 662 and 66.

**D-2, timings and plans (04:53Z to 05:02Z):** parse of 521 queries (GS-K 400, GS-T 120) in one session, 4.4 s; level
1 for the 400 GS-K (786 statements with the `lexeme_df` reads), 8 sessions, 0 failed; level 2 for the 184 §5.2.4
relaxes, 5 sessions, 0 failed; `EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON)` of the 20 slowest and 5 typical
lexical statements; the dense scan for 10 GS-K vectors from M1.9's cache (unnamed, then a named prepared statement
as psycopg runs it from its sixth execution), `pg_prepared_statements`, and EXPLAIN of 5. `/healthz` 200 in ≤ 0.143 s
before and after every session. One statement failed on my own error (an `EXPLAIN (GENERIC_PLAN)` sent with zero
bind values, 08P01), and one on a column PostgreSQL 18 lacks (`generic_plan_calls`, 42703).

**D-3, session experiments (05:03Z to 05:11Z) — a deviation from R-1's stop rule, recorded here.** The first D-3
session ran five `SET LOCAL` variants on the five slowest level-2 statements. The variant `enable_sort = off` tips the
level-2 plan to the `search_text_pub` index walk (ADR-026's failure; plan cost 146,914 against 2,250), and four of them
ran to the 30 s limit (cancelled 05:04:05Z, 05:05:19Z, 05:06:32Z, 05:07:44Z). The driver then ran `ON_ERROR_STOP` off
and applied the stop rule only between sessions, and each pause after a cancel (a `pg_sleep` as long as the statement)
was itself cut by the same 30 s limit. So R-1's rule "two statements in a row are cancelled" was met at 05:04:35Z and
not applied. I ended the session at 05:08:20Z (`pg_cancel_backend`) and 05:08:39Z (`pg_terminate_backend`), both on its
own `application_name`; no psql or `docker exec` process was left on es-vm. `/healthz` read 200 in 0.123 s at 05:08:47Z,
and load was 0.92, 0.77, 0.52. Each cancelled statement used one core of the two for 30 s; nothing was written. The
tool was fixed before any further read: `es_eval.speed.run_steps` now stops a session at its first error or cancel,
sleeps the statement limit, holds the in-session pause under the limit, and stops the run after two failed steps in a
row or an unhealthy `/healthz`; a unit test pins it. The variants that could tip a plan (`random_page_cost = 4`,
`enable_sort = off`, `enable_seqscan = off`) were then read by plan-only `EXPLAIN` (no execution), and the safe ones
timed (05:11Z: 15 level-2 and 15 dense statements, 0 failed).

## Progress

- 04:45Z — orient, boundary read, branch.
- 04:47Z to 05:12Z — D-1 to D-4 on es-vm (above); `eval/es_eval/speed.py` written for D-2 and D-3.

## Evidence log — the drill copy (RB-5 snapshot path, the yes of 2026-12-31T20:14:13Z)

- 05:13:12Z disk `es-drill-data` from `es-data-us-central1-a-20270101040859-zm8gwf7z` (the newest, pd-balanced);
  05:13:58Z VM `es-drill` (e2-standard-2); 05:15:11Z the marker `/etc/es/drill` first (Q-111), before anything else
  ran; 05:15:26Z release 0189eb2 copied to es-drill. **Deviation from step 4's path, recorded for the yes's
  condition:** the release tarball was streamed from es-vm over IAP (a read of `/opt/es/current`, piped), not written
  to a `/tmp` file on es-vm, so nothing was written there; 05:16:21Z `install.sh` exit 0, the snapshot-sweep timer
  inactive (`ConditionResult=no` on the marker); 05:16:53Z external address removed, the disk attached and mounted;
  05:17:01Z to 05:17:37Z `es-secrets` and `es-stack` with `db` only (`es_stack_s` 36). 789,725 search docs.
- The measurements (psql as `es_api` by the db container's local connection, read only, production's role settings
  unless marked `parallel 0`; outputs outside git):
  - E1a: the recursive at-least form (125 operands at n′ = 8) against the shipped combinations on the 184 relaxed GS-K
    statements: identical rows 184 of 184; p95 1,637 → 475 ms.
  - E1b and E5: the halves form (48 operands). E5 is the final `es.search.lexical.at_least` text, re-run at 05:38Z:
    identical rows (ids, `ts_rank`, `matched`) 184 of 184; p50 123 → 32, p95 1,264 → 204, max 1,931 → 290 ms.
  - E2: four concurrent sessions of 40 GS-K each (dense, level 1, level 2): combinations at parallel 1, level 2 p95
    5,839 ms, 10 of 79 over 5 s; halves at parallel 1, p95 1,439 ms, 0 over 5 s; halves at parallel 0, p95 852 ms,
    dense p50 about 1.5 s throughout (CPU-bound on two vCPUs).
  - E3: the dense statement by `EXPLAIN ANALYZE`, cold p50 549 ms against warm 452 (parallel 1) and 418 (parallel 0).
  - E4: one hybrid's two streams side by side: parallel 1, dense p50 497 / p95 623, level 1 p95 137, level 2 p95 434;
    parallel 0, dense p50 336 / p95 688, level 1 p95 42, level 2 p95 246 ms.
- 05:39:28Z `gcloud compute instances delete es-drill` (its boot disk with it), 05:40:21Z done; 05:40:23Z
  `gcloud compute disks delete es-drill-data`. `instances list` then shows only `es-vm`; `disks list` only `es-data`
  and `es-vm`. Cost about $0.04 (27 minutes of e2-standard-2 and a 50 GB pd-balanced disk), under the yes's $1; no
  write on es-vm; every step on RB-5's path apart from step 7's `es-drill` itself, which the yes did not need, and the
  streamed copy above. Record: `docs/ops-log/2027-01.md`.

## Evidence log — similar documents on es-vm (05:31Z to 05:32Z, R-1)

60 seeds from S1's GS-K documents present in production: the anchor read p50 4.0 ms; §5.3.5's scan with the
similar predicates p50 453, p95 562, max 753 ms, 0 reads in its five plans (warm CPU). 0 failed; `/healthz` 200.

## The fix (rung 1) and Q-118

1. `es/api/routes/search.py`: `_unavailable(step, exc)` logs `database unavailable on EP-01 <step>: <class>` (a
   `RetrievalUnavailableError`'s cause's class), never the text, before each of the four 503s.
2. `es/db/migrations/0004_api_no_parallel_workers.sql`: `ALTER ROLE es_api SET max_parallel_workers_per_gather = 0`
   (§3.1.1's design value, tuned on the VM at M4c). Pinned by `tests/db/test_roles.py` and
   `tests/images/test_migrated_db.py`.
3. `es/search/lexical.py`: `at_least(k, lexemes)` writes §5.2.4 step 3's query by halves: the same documents, the same
   distinct lexemes and top operator, so the same `ts_rank`. Pinned by `tests/unit/test_lexical_parse.py` (truth tables,
   n′ 3 to 8) and `tests/db/test_lexical_leg.py` (identical rows and `ts_rank` against every combination, with and
   without hard parts). **A spec erratum:** step 3 names the form ("OR of every k-lexeme AND combination… at most 56
   clauses"), so the change needs the amendment protocol. Asked as Q-118 (the driving session, about 05:35Z; not yet
   answered at this line).

Not taken, with reasons in ADR-093: `API_POOL_MIN` (3 serial fallbacks in the bench); a longer statement timeout;
the D-3 settings; RB-8 lever 2 (0 reads, time scales with operands); RB-8 step 3 (2.45 GB < 4.0 GB); §5.12.2 (changes
results, reaches only the cold read); §5.12.1's W (rerank off). **Stop-and-ask with the numbers (not acted on):** the
dense leg's exact scan sets `semantic` cold (warm alone about 420 ms against 350), similar (p95 562 against 400), and
first pages at concurrency 4 (four scans p50 about 1.5 s on two vCPUs): §5.12.3's HNSW or a larger VM, the operator's
at a ticket.

## Tests run locally (at most 2 workers; no Docker)

- `tests/unit/test_lexical_parse.py` 51 passed; `tests/unit/test_eval_speed.py` 10 passed (the stop rule with a fake
  site, bind quoting, output reading, the statements are the product's); `tests/unit/test_search_unavailable_log.py`
  4 passed. ruff, format and mypy clean on every changed file.
- Not run locally (Docker's database, a heavy slot or CI): `tests/db/test_lexical_leg.py`, `tests/db/test_roles.py`,
  `tests/images/test_migrated_db.py`, `tests/contract/test_search_endpoint.py`.

## Progress (continued)

- 05:12Z to 05:40Z — the drill (above), similar on es-vm, the fix's three parts and their tests.
- 05:35Z — Q-118 and the heavy-slot request sent to the driving session; waiting.
- 05:40Z to 05:50Z — the report `eval/reports/speed-2027-01-01.md` (+ `.json`), ADR-093 (Proposed until Q-118),
  D-M4c.7b-1 appended to DEFERRALS, the drill's ops-log record, `adr-index.sh docs/adr`.

## Fresh-context review (a subagent with the code, not my conclusions; ended about 2027-01-01T05:56:03Z)

No blocker. Dispositions:
- **S1, a pause up to 10% short for a statement over 0.9 × the limit:** fixed. `run_steps` sleeps what the in-session
  pause left short; tested. No statement in D-2 to E5 came near 27 s (the longest 7.7 s on the drill, 2.1 s on
  es-vm), so no pause was in fact short.
- **S2, the runner applies part of R-1's stop rule:** `check_settings` now refuses a session whose statement limit is
  not the asked one (tested). The role's-means doubling and the 3-hour cap are named as the caller's (`healthy`) in
  the docstring. On es-vm the driver's `healthy` read `/healthz` (200 within 1 s) before each session. It did not
  compute the role's means, and no pass ran longer than 60 s. The driver itself (the IAP/psql session and the
  step lists) stayed outside git, because it holds local paths. Its steps are `Step`s built by
  `level_statement`, `dense_statement` and `relaxed_for` over the bench query file and M1.9's vectors.
- **S3, three of the four 503 paths untested:** fixed. A parametrized contract test breaks `resolve_sources`,
  `freeze` and `lookup` with `QueryCanceled` and asserts each line. It runs in CI, or in the slot, because it needs
  a database.
- **S4, §5.1.1 still says 1 worker:** sent to the driving session as a Q-118 addendum (item ii), with a fallback to
  spec reconciliation if the operator approves only item i. The PR does not merge before Q-118 is ruled.
- **Nits:** N1 (the `\bind` line's space-collapsing touched values) fixed; N2 (the marker now comes before
  `BEGIN`; tags are checked unique and single-line) fixed; N3 (no pause after a failed last step) fixed; N4 fixed.
  The route's line now reads `database unavailable on EP-01 <step>: <class>`, like `es.api.app`'s edge line, with
  the endpoint from `ENTRY.ep_id`, so one journald search finds both.

## Q-118 ruled; the spec amended (2027-01-01T07:19:49Z)

- **The ruling.** The driving session relayed it at about 07:18Z; the operator answered 07:17:50Z. Part (i) approved:
  "Yes, use the shorter form (Recommended)" (chat, AskUserQuestion). It is recorded verbatim in GATE DECISIONS as a
  `decision` row, with the question and the option. Scope: §5.2.4 step 3 only, and no deploy.
- **Part (ii) was not asked** (§5.1.1's parallel-worker sentence), so it is not approved. Migration 0004 stands on
  §3.1.1's tuning rule alone, and §5.1.1 with `07_C2`'s two mentions becomes a dated OPEN FINDINGS line at closeout,
  for reconciliation.
- **The amendment.**
  - The spec went from v1.13 to v1.14. Edits: §5.2.4 step 3; Appendix B (the header's dates and row Q-118); Part 0
    (the status line, the delta, the synthesis line and the Appendix B row); `check_spec.py` (Q pin 117 → 118).
  - `BUILD.sh` and `BUILD.sh --check` PASSED with 0 failures and 483 ids.
  - The manifest's `## Spec amendments applied` has its line.
  - ADR-093 is now Accepted, and the ADR index is regenerated.
- **D-M4c.7b-1**, my own row, not yet landed, gained three points the driving session asked for:
  - The release adds a migration, so `es-deploy` step 2 takes `predeploy-<git_sha>`, and the yes must name it.
  - What a rollback does with 0004 applied: the runner accepts a database ahead of its code (`es/db/migrate.py`),
    and the role keeps 0, which changes no result. The reversal is the `ALTER ROLE` act.
  - The operator reads the report's "Still missed" section before the yes.
- **The report** gained "Still missed after this fix" with the concurrency-4 numbers.
- **The heavy slot** is set for about 09:45Z, held until the driving session says "GO". The conditions: memory ≥ 22%
  free to start, stop at 18%; the image pulled at the slot's start; `es-s1-db` stopped afterwards, its container and
  volume kept.

## The heavy slot, first part (09:42Z to 10:00Z; GO from the driving session)

Pre-state: 26% memory free, 29 GiB disk free. The pinned `pgvector/pgvector:0.8.7-pg18-trixie` was pulled. The test
database ran on 127.0.0.1:55453, because 55433 is `episteme-jobs-db-1`'s and was left alone.

- **DB and contract tests (`-n 2`):** `tests/db/test_lexical_leg.py`, `tests/db/test_roles.py` and
  `tests/contract/test_search_endpoint.py`: 70 passed in 13.6 s. That includes the halves-against-combinations
  equivalence test and the four 503 log tests. Then 35 more `tests/db` files touching the lexical leg, roles or
  migrations: 662 passed, 1 skipped (bm25s, the eval extra).
- **Not run here:** `tests/images/test_migrated_db.py`. It needs the compose stack's built db image; CI's images job
  runs it.
- **`make eval-replay-measure`:** identical ranked ids on all 120 queries; GS-T mean nDCG@10 0.666416 and GS-K MRR@10
  0.995, as the baseline. It failed only on the plan pin. On 2 GS-T queries (gs-t-087c7ef55e, gs-t-0ed5c4b2da),
  level 2 now plans a Bitmap Index Scan on `search_text_tsv`, where the 280-operand combinations form planned a Seq
  Scan. **The plan pin was re-baselined in its own commit:** `--write-baseline` with the reason; `baseline.json`'s
  metrics unchanged; `plans.json` records the two new plan shapes and their buffers. The rerun PASSED.
- **The S1 variants runs did not complete.** The base GS-T run (`es-eval variants --group base`, with an empty key
  file so that a cache miss cannot call Voyage) sat at 0% CPU for about 10 minutes. Its two S1 connections were idle,
  and I killed it at 10:00Z.
  - **The cause, read afterwards from the code and the data:** the GS-T cache holds 96 query vectors, from M1.9's run
    of 96 queries, while dev and test now hold 212 items. The 116 misses make the client factory fail, so
    `QueryEmbedder` degrades the search to lexical, as §5.11.3 wants. `variants._run` then retries every search not
    served in its mode `RERANK_RETRIES` = 3 times with a 2 s sleep: about 18 s per missing query over the three
    non-lexical variants. So the run was asleep, not hung.
  - **Ruled out:** the S1 database's log holds no failed login in the window, so my first guess (es_api's auth on S1)
    was wrong. A refused login cannot hang the product code either: `pool.wait()` raises `PoolTimeout`, and the search
    route maps it to a logged 503.
  - Not a product defect, and no finding. The contract says "a miss refuses that query and stops the run to ask", and
    `variants` degrades quietly instead. That is the evaluation tool's behaviour, noted here.
- **Memory free fell to 17% at 10:00Z** (other sessions were active), below the 18% stop. Docker work stopped:
  `es-s1-db` stopped (container and volume kept), the test database removed. The S1 timings did not run.
- **Hybrid and semantic sameness is inferred, not run:** the lexical hits plus unchanged dense and fusion code (the
  diff touches neither `es/search/dense.py` nor the fusion). The second slot compares the lexical leg on S1 directly,
  through the product's `SqlLexicalRetriever`, for every GS-T and GS-K dev/test query, then times the relaxed ones
  (a script outside git: connect 10 s, statement 30 s, an 11-minute wall clock, results written as it goes).

## Handoff if this session ends (2027-01-01T11:55:47Z)

The driving session warned that the Mac may be restarted. Everything in the repository is committed on
`build/m4c.7b-the-search-speed`, not pushed. The scripts and their outputs (query texts, tsquery texts, ids and
timings; no key or password) were copied out of the temporary directory into the operator's evaluation cache, under
`m4c.7b-s1/` (mode 700, outside git). The second heavy slot's run and the closeout are left, in this order:

1. **The S1 lexical comparison (needs a heavy slot).** The driving session sends GO; start at 22% memory free or more,
   stop at 18%. Then:
   - `docker start es-s1-db` (loopback 55434; the container and its volume stay).
   - From the repository root: `.venv/bin/python <cache>/m4c.7b-s1/s1_ids.py`, where `<cache>` is the
     evaluation cache directory. Limits: connect 10 s, statement 30 s, an 11-minute wall clock (`WALL_S`).
   - Phase 1 writes `s1-out/ids.jsonl` (one line a query: identical or not) and prints
     `{"phase": "ids", "queries", "identical", "relaxed"}`. Phase 2 writes `s1-out/times.jsonl` and prints the
     relaxed queries' leg p50, p95 and max for both forms.
   - `docker stop es-s1-db`, then message the driving session with the results (before writing anything up).
   - Pass: `identical` equals `queries`. Any difference is a stop: the halves form's equivalence claim (Q-118 (i),
     ADR-093) would be false on S1.
2. **Record the results.** Record them here and in `docs/build/pr/M4c.7b.md`: § Verification's S1 bullet and the
   quality AC row, now marked pending. If no slot comes, the driving session decides at about 15:00Z whether to close
   with the step recorded as not run.
3. **Push and PR.** `git push -u origin build/m4c.7b-the-search-speed`; a PR against
   `build/m4c.7y-one-noisy-check-does-not-silence-another` with the body `docs/build/pr/M4c.7b.md`. Send the PR
   number and full head SHA to the driving session, and push nothing after that. Read CI with
   `ci-boundary.sh --ticket M4c.7b`.
4. **Closeout** (implement-spec §6 and §6.5):
   - a BUILD_INDEX row;
   - CURRENT STATE: `lastCompleted: M4c.7b`, `nextTicket: M4c.7c`, `chainTip: build/m4c.7b-the-search-speed`, and
     M4c.7b added to `returnPass` for D-M4c.7b-1;
   - a PHASE LOG done entry with the `ci:` line;
   - the trace line (`build-trace.py record`);
   - `check-build-memory.sh .` and `--staged`;
   - the operator digest (`digest.sh`).

   The OPEN FINDINGS lines, the GATE DECISIONS row, D-M4c.7b-1, ADR-093 and the spec amendment are already committed.

## Closed without the S1 run (the driving session's decision, 2027-01-01T15:00Z; received 2027-01-01T15:01:36Z)

Memory on the shared Mac stayed at 18 to 20% free from 11:00Z, under the 22% a heavy slot needs. The driving session
decided to close the ticket without the S1 comparison and timings. This is its call, not an operator waiver.
- **AC 3 (quality held) is NOT MET IN FULL.** Identical results are shown by `eval-replay` (120 of 120) and the drill
  (184 of 184 relaxed GS-K queries). The S1 comparison was not run.
- **AC 5 (evidence before the deploy) is NOT MET IN FULL** for its S1 timings. D-3, the drill's figures and what only
  the deploy proves are recorded.
- **D-M4c.7b-2 (V) is opened.** It holds the saved script, the command, and the pass rule (`identical` equals
  `queries`, and any difference is a stop to ask the operator). Its trigger is the first heavy slot, and in any case
  before M4c.7c's first S1 run or paid call.
- **D-M4c.7b-1's yes must be asked with this gap stated.** Its row says so.
- The full suites run in CI only; no Docker and nothing heavy on this Mac from here.

## Evidence report

- **PR:** #95 against `build/m4c.7y-one-noisy-check-does-not-silence-another`.
  `ci: pass #95@b8eabe6 (images 53155661693; eval-replay 53155661687; test 53155661711)`. The full suites ran in CI
  only.
- **ACs:**
  1. The report: met (live-executed), with the D-3 stop-rule deviation recorded.
  2. The order of fixes: met (engineered).
  3. Quality: **NOT MET IN FULL**. `eval-replay` 120 of 120 and the drill 184 of 184 identical; S1 not run
     (D-M4c.7b-2).
  4. A test for each part of the fix: met (fixture-verified).
  5. The evidence before the deploy: **NOT MET IN FULL**. The S1 timings were not run (D-M4c.7b-2).
  6. D-M4c.7b-1: met (engineered).
  7. The universal phase-gate AC: met, with AC 3 and AC 5 as stated.
- **Deferrals:** opened D-M4c.7b-1 (V) and D-M4c.7b-2 (V); closed none.
- **Deviations:** the D-3 stop rule; the drill's streamed release copy; the S1 step not run. Size: 825 changed lines of
  code and tests, against ≤ 1,200.
- **Layer:** fixture-verified. The live part is D-M4c.7b-1.
- **Finished:** 2027-01-01T15:12:20Z
