# ADR-081: M4c.9: the benchmark job and its report, the backfill state report, the replay comparison, and the reranked pass

- **Status:** Accepted
- **Date:** 2026-12-24
- **Ticket:** M4c.9
- **Requirement ids:** REQ-C2-26, REQ-C3-18, REQ-D3-29 (code for M4c.7's REQ-C2-23, REQ-C3-19, REQ-D3-25)
- **Spec:** Part 10 §10.13, §10.14, §10.12, §10.5; Part 05 §5.12; Part 04 §4.14, §4.9, §4.13; Part 01 §1.10,
  §1.13.3; Part 09 §9.13 (RB-9); Part 11 §11.4.1, §11.4.4, §11.11.1

## Context

M4c.9 writes what M4c.7 runs on the VM, and proves it on fixtures. The contract
(`docs/tickets/67_M4c.9__launch-readiness-code-on-fixtures.md`, Notes) makes three things this ticket's decisions:
the benchmark report's layout within §10.13's fields, the backfill state report that M4c.7 and GATE-G3 row 7 read,
and the replay comparison with its report path, which RB-9 cites. Building them raised more questions. §10.13's search
row wants `hybrid` "with and without rerank" from one API client, but EP-01 has no per-request rerank switch (§1.10),
and the shipped `rerank_enabled` is false (REQ-C2-28, since M3.9). §10.13 wants Voyage latency, which a client cannot
see. §8.12's command table is closed. And D-M0.8-5 (a re-run file's counters) is closed by the recorded three-file
test.

## Decision

1. **The benchmark job** is `es_eval.vmbench` (`es-eval bench run`), an httpx client of the deployed service. Its key
   is `ES_EVAL_BENCH_KEY` from the environment file it is given (`es_eval.keys.read_environment_file`). It refuses a
   file that holds a vendor key under any name or shape. Per query set, every pass runs `semantic` first, so the
   first request of each query is the one that embeds it; then `hybrid`, then `lexical`. The broad queries run
   `hybrid` and `lexical`. Page 2 is read for every GS-T `hybrid` first page. The seeds of similar and document
   reads are the top hits of GS-K's `lexical` pages, at most 100. The passes are: the first or cold pass at
   concurrency 1; two warm passes at 1 and 4; one public pass of GS-T; then the 30 Asks streamed one at a time. The
   cold state (a restart and the OS cache dropped) is an operator step the report lists (`OPERATOR_STEPS`); the job
   never does it.
2. **The report layout** (`es-bench/1`, `eval/reports/bench-<date>.json`, `validate`):
   - one row per (bench, set, mode, pass, concurrency, via), each with p50, p95, p99, n, cache state, outcome counts
     (`ok`, `not-served`, `refused`, `unavailable`; percentiles over `ok` only), its §5.12.1 or §10.13 target and
     whether that target was breached;
   - the two leg budgets, read off the warm `lexical` and `semantic` pages. No response carries a leg's own time,
     and a page adds §5.12.1's fixed steps (about 35 ms of budget), so each leg figure, the cold dense row and the two
     VM-p95 graduation triggers are labelled an upper bound (`bound`). A flag raised from them is confirmed before
     its move is taken;
   - Voyage; the Asks, whose first-sentence sample is every Ask that served a sentence and whose turn sample is every
     opened stream however it ended (a slow error or a cut counts; a refusal before the stream does not); the
     graduation flags, the breaches, the operator steps, and what the run made through the service.
   No query or article text is written: queries are named by item id.
3. **Voyage latency is derived.** It is each query's first embedding request minus the same request at concurrency 1
   in warm pass 2, which is a cache hit. That includes what a cold cache adds, so the report labels it an upper bound.
4. **The reranked pass is not run**, and the job refuses `--rerank on`. With rerank off, as shipped, every pass is
   "without rerank". The reranked rows and Voyage's rerank latency read `not_run` with the reason. With rerank on,
   every `hybrid` and `semantic` page of every pass would rerank. That breaks §10.13's "the other passes make no
   rerank call" and goes past plan `bench`'s `rerank_daily`. A response cannot show whether it was reranked:
   `rerank_daily` appears in `Episteme-Quota` only when it bites (S-14), and rerank off gives no notice. This is
   raised with the operator before M4c.7, beside the plan-change problem in item 5.
5. **No plan-change command.** Neither §8.12 nor §8.3 changes an account's plan after `account create`, so none is
   added. The operator steps say so.
6. **The query file stays outside git.** GS-K's queries come from S1's headlines. `bench queries` writes the file on
   the build machine; `bench run` reads it on the VM. It holds GS-T's 120 dev and test items by id and GS-K's 400.
   It holds the 100 broad pairs, built deterministically from the set texts: pairs of the 40 words of four or more letters (stopwords left out) that most texts contain, commonest first. And it
   holds GA's 30 dev questions.
7. **The backfill state report** is `python -m es.ops.backfill_state [--json]`. It runs read-only in one
   REPEATABLE READ snapshot, as `es_api`. It follows ADR-075 decision 6's pattern, since §8.12's table is closed.
   Its definitions:
   - A backfill file is a row a seed wrote. The seed inserts its rows in its own transaction, so their `listed_at`
     equals the `at` of its `backfill_seed` audit row. Audit rows are kept 3 years, so the report does not depend on
     the `ingest_file` jobs, which are purged 7 days after they finish.
   - A file is pending while `listed` or `processing`. A pending file whose job is dead, cancelled or purged is shown
     as **stalled**.
   - Open means a pending file, or a document awaiting a first vector (`embed_failed_at` excepted). Done means open
     has ended with no failed file; `ended-with-failures` names the failed files and the two operator answers.
   - It exits 0 only when done.
   `es.ingest.embed.backfill_open` (the embed exemption) is unchanged. It reads the seed's jobs, so it does not see a
   stalled file; the two agree everywhere else, and the tests show both.
8. **The replay comparison** is `es-eval replay compare-major --before --after`. It reads two `replay run` reports
   and passes when:
   - the ranked-id digests are identical on at least 99% of queries;
   - mean GS-T nDCG@10 is within 0.005;
   - neither run reports an unrecorded call.
   It writes `eval/reports/pg-major-replay-<date>.json`, which RB-9 step 2 and its Record cite. Strict replay with
   egress blocked means no paid call.
9. **The fixture CPU benchmark** is `es-eval cpu-bench`, in `eval/` because it reuses `tests/support` and is not in
   the product image. It runs from a checkout on the VM. It times S2 to S4 of the pipeline fixture with thread CPU
   time and prints `assumptions.csv`'s row format: `fixture_cpu_per_file_s`, `fixture_cpu_per_allowlisted_ms`, and
   with `--reference` `vm_cpu_factor`. It never edits the CSV (M4c.8).
10. **A re-run's counters (D-M0.8-5).** `backfill seed --file` keeps the failed run's counters. The job carries
    `counted_through` (the old `resume_offset`) and `counted_etag` (the object that run read).
    - Reading the same object, the rerun's reader ends a segment at `counted_through`, so no batch straddles it even
      when segments end elsewhere (a segment also ends at 200 admitted documents, which a registry change moves).
      Its batches up to that point are reads of what was already counted (§4.13), so their counters are cleared. The
      file ends with an uninterrupted run's counters.
    - Reading another object (the etag differs), the old counters are not this object's: the rerun's first batch
      starts them afresh, as a new read.
    - A second rerun of the same object keeps the larger `counted_through`. One whose job row was purged (7 days
      after it finished) knows only the latest cursor.
11. **AC 1 is met differently: the stack test is in-process.** It runs the application `ask_world` builds (admission,
    metering, the search pipeline, the Ask, the fakes) over `httpx.ASGITransport`, not the Compose stack. The images
    hold no fakes, and a Compose stack with vendor keys absent serves no `semantic` page and no Ask.

## Consequences

- M4c.7 can run the benchmark at launch with rerank off. If REQ-C2-28 turns rerank on before then, the job refuses
  until the operator decides between a request switch (a spec amendment) and a second deployment configuration.
- The derived Voyage figure is an upper bound. A breach of its deadline is a prompt to look, not proof.
- The backfill report reads files and audit rows, not jobs. Only a stalled file's cause (dead or purged) is lost once
  its job row is purged.
- Leg figures from a client are upper bounds. A graduation flag raised from them is a prompt to confirm the leg,
  through the early-measurement method of §5.12.2, before the move.
- The three-file test pins §4.9's order dependence: backwards, a document that matches two groups becomes the hub of
  one star.

## Alternatives considered

- **Detect reranking from `Episteme-Quota`.** Wrong under S-14: the token means the allowance bit.
- **Run the reranked pass in a second invocation after flipping the setting.** The restart empties the query-vector
  cache, so the pairing would include an embedding. It also doubles the operator's steps.
- **A plan-change `es-admin` command.** The contract forbids one without an amendment.
- **Find backfill files through their priority-100 jobs.** They are purged 7 days after they finish, and then a
  failed file would drop out and the backfill would read done.
- **Extend `backfill_open` to cover stalled files.** That would change the embed exemption's behaviour, which is
  outside this ticket.
- **Run the stack test under Compose.** It needs fakes in the images.

## Revisit trigger

- `rerank_enabled` turns on (REQ-C2-28), or EP-01 gains a rerank parameter.
- §8.12 gains a plan-change command.
- `ingest_file` job retention or audit retention changes, or the seed stops inserting its rows in one transaction.
- The API gains per-leg server timing.
- §10.13's plan or §10.14's Postgres-major thresholds change.

Superseded by ADR-098 (2027-01-02) in part, M4c.7d: item 4's "not run" stands for the full §10.13 plan, which still refuses `--rerank on`; against the reranking deployment (ADR-097) the reranked rows are the `rerank-rows` plan, with its empty-window warm-ups, its Voyage cap and the mismatch check.
