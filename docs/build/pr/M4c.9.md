# M4c.9: launch-readiness code on fixtures

Implements `docs/tickets/67_M4c.9__launch-readiness-code-on-fixtures.md`. Spec: Part 10 §10.5, §10.12, §10.13, §10.14;
Part 05 §5.12; Part 04 §4.9, §4.13, §4.14; Part 11 §11.4.1, §11.4.4, §11.11.1; Part 09 §9.13 (RB-9). Decision
record: ADR-081. Base: `build/m4c.6-runbooks-launch-checklist-reconciliations` (PR #79, open), stacked.

**Requirement ids:** REQ-C2-26, REQ-C3-18, REQ-D3-29.

**Code for M4c.7's ids (named, not stamped):** REQ-C2-23 and REQ-D3-25, the benchmark job (`es_eval.vmbench`);
REQ-C3-19, the fixture CPU benchmark (`es_eval.cpubench`).

**DEFERRALS:** D-M0.8-5 DONE (a re-run file now ends with an uninterrupted run's counters). None opened.

**Nothing here touches production or a vendor, and no latency is claimed.** Every check runs on fixtures, fakes or a
test database. M4c.7 runs this code on the VM.

## For the operator, before M4c.7

1. **No plan-change command.** §10.13 says the operator's account "returns to `free`" after the benchmark, and §8.3
   sets the plan only at `account create`. §8.12 names no command to change it. This PR adds none, as the contract
   says. The benchmark needs the account on plan `bench` for the run (6,000 requests a minute), then back on `free`.
2. **The reranked pass cannot run against one deployment.** §10.13 wants `hybrid` with and without rerank, and the
   other passes making no rerank call. EP-01 has no per-request rerank switch (§1.10), so one deployment reranks every
   `hybrid` and `semantic` page or none. A response cannot show which: `rerank_daily` appears in `Episteme-Quota` only
   when it bites (S-14), and with rerank off there is no notice. The shipped `rerank_enabled` is false (REQ-C2-28,
   M3.9). So the job runs with `--rerank off`: the reranked rows and Voyage's rerank latency read `not_run` with the
   reason, and `--rerank on` is refused (ADR-081 decision 4). If rerank is turned on before launch, the choice is
   between a request switch (a spec amendment) and a second deployment configuration.

## Summary

- **Benchmark job** `es-eval bench run` (`eval/es_eval/vmbench.py`): an httpx client of the deployed service with
  `ES_EVAL_BENCH_KEY` only. It refuses a vendor key under any name or shape, and a deployment that reranks.
  - Passes: the first (or operator-prepared cold) pass at concurrency 1, then two warm passes at 1 and 4. Each runs
    `semantic`, `hybrid` and `lexical`, the broad pairs, page 2, and similar and document reads for 100 seeds.
  - Then one pass through the public name, and the 30 Asks streamed one at a time.
  - Report `eval/reports/bench-<date>.json` (`es-bench/1`, `validate`): per row p50, p95, p99, n, cache state,
    outcomes, target and breach. It also holds the legs, Voyage, the Asks, the graduation flags, the operator steps
    and the calls made. It holds no query or article text.
  - `bench queries` writes the query file outside git on the build machine.
- **Graduation flags** (REQ-C2-26, `vmbench.graduation`): dense p95 > 350 ms, corpus > 1.5 M, lexical p95 > 400 ms,
  and the BM25 gap ≥ 0.03 with a lower bound > 0. Each flag names its move and who decides; nothing is built. Leg
  figures come from pages, so they are labelled upper bounds. m1.9's measured gap (0.1453, lower 0.0994) opens the
  lexical spike flag.
- **Fixture CPU benchmark** `es-eval cpu-bench` (`eval/es_eval/cpubench.py`): S2 to S4 of the pipeline fixture,
  timed in thread CPU after a warm-up pass. It prints `assumptions.csv`'s row format (`fixture_cpu_per_file_s`,
  `fixture_cpu_per_allowlisted_ms`, and with `--reference` `vm_cpu_factor`), which `worksheet.load` reads. It never
  edits the CSV.
- **Backfill state** `python -m es.ops.backfill_state [--json]` (REQ-C3-18): §4.14's open, done or
  `ended-with-failures`, with progress, stalled files and failed files. Backfill files are the rows the seed's
  transaction wrote, so the report does not depend on job retention. It exits 0 only when done.
- **Three-file backfill** `tests/pipeline/test_three_file_backfill.py` (REQ-C3-18): three synthetic WARC files go
  forwards into one database and backwards into another. The rows agree outside §4.9's two exceptions:
  - the recaptured `url_key` ends with the later text and the earliest `first_seen_at`;
  - a document matching two groups (Simhash 2 bits from each, the groups 4 apart) joins one forwards and never merges
    them. Backwards it becomes a star's hub.
- **D-M0.8-5** (`es/ops/admin.py`, `es/ingest/run.py`, `es/ingest/write.py`, `es/sources/ccnews/reader.py`):
  `backfill seed --file` keeps the counters, and the job carries `counted_through` and `counted_etag`.
  - On the same object, the reader ends a segment at the cursor and the batches up to it add nothing.
  - Another object starts the counters afresh.
  - A second rerun keeps the larger cursor.
- **Postgres-major replay** `es-eval replay compare-major --before --after` (REQ-D3-29,
  `eval/es_eval/majorreplay.py`): it passes on at least 99% identical ranked ids, nDCG@10 within 0.005, and no
  unrecorded call. It writes `eval/reports/pg-major-replay-<date>.json`, and RB-9 step 2, Verify and Record cite it.
  `eval/README.md` points at §10.14's re-run triggers.

## Design decisions (ADR-081)

1. The job as an API client with the bench key.
2. The report layout.
3. Voyage latency derived as an upper bound.
4. The reranked pass not run, and `--rerank on` refused.
5. No plan-change command.
6. The query file outside git.
7. The backfill state report and its file set.
8. The replay comparison.
9. The CPU benchmark in `eval/`.
10. The rerun counters.
11. **AC 1 is met differently: the stack test is in-process.** `ask_world`'s application runs over
    `httpx.ASGITransport`, not Compose, because the images hold no fakes.

## Tests

- `tests/unit/test_vmbench.py` (27)
- `tests/db/test_vmbench_stack.py`: one full plan through the application with the fakes, the account on plan
  `bench`, and rerank as shipped (no rerank call).
- `tests/pipeline/test_cpubench.py` (3)
- `tests/pipeline/test_three_file_backfill.py` (4)
- `tests/db/test_backfill_state.py` (4)
- `tests/db/test_es_admin.py` (2 changed or new)

## Verification

See the run ledger `docs/build/runs/M4c.9.md` (Evidence log) for the local runs and the CI line.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
