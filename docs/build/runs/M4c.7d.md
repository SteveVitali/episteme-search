# Run ledger — M4c.7d (the benchmark with rerank on, an alert for a refused Claude key, the long query)

- **Spec:** `docs/tickets/74d_M4c.7d__bench-with-rerank-key-alert-long-query.md` (Part 10 §10.5, §10.13; Part 05
  §5.6.3, §5.11.3, §5.12.1; Part 09 §9.8, §9.11; Part 06 §6.2 step 4, §6.10, §6.11; Part 01 §1.6.3; Part 11 §11.9)
- **Base:** chain tip `build/m4c.7c-r6-on-every-item-with-the-reserve` @ 3b9ff93 (PR #96 merged to `main` as ee94691);
  the ticket's branch carries the orchestrator's docs-only commits 963ea18, 755327f and a593ccc on top
- **Branch:** `build/m4c.7d-bench-with-rerank-key-alert-long-query` (checked out at a593ccc)
- **Config:** implement-spec full; `autonomous=true` (headless). Production mutations: none in this run.
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2027-01-02T06:26:32Z

## Boundary read before the start (2027-01-02T06:27Z)

- `ci-boundary.sh --ticket M4c.7c --stack --no-wait`: `ci: pass #96@3b9ff93 (test 53248946521; eval-replay
  53248946523)`.
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` rows (OPEN FINDINGS
  2026-12-30). With those rows left out of a working copy (restored by `git checkout`) it reads `external: expected —
  chain-merged(M4b.4 … M4c.7c); rebased-onto-default(build/m4c.7b-the-search-speed)` under `ext:merge-in-order`, with
  origin/main @ ee94691.
- `pauseRequested: false`, `blockedOn` empty. The ledger's `harness:` names this session's harness and model
  (`claude-code/claude-opus-5-5/headless`), so this is not a harness switch.
- **Gate status** (GATE DECISIONS, copied into the contract's first commit):
  - Q-120: **"Yes, hourly in the web service (Recommended)"** (2027-01-02T06:25:19Z) → (a): deliverable 2 is built.
  - Q-119: **"Yes, show the meaning results (Recommended)"** (2027-01-02T06:25:19Z) → (a): deliverable 3 is built
    inside its size limit.
  - D-M4c.7d-1: **"Yes, deploy and test, up to $2 (Recommended)"** (2027-01-02T06:01:21Z), a pre-authorization for
    the orchestrator's live part; nothing of it runs here.
- **Coordination** (the driving session, 2027-01-02T06:27Z; a cross-session message, not the operator's words): the
  live part is the driving session's; targeted tests only at 18% free memory or more, one run at a time, at most 2
  workers, stop at 12%; full suites in CI only; open a draft PR and mark it ready only when final, closed out and
  green; then send it the PR number, full head, what was built or cut, and each `rerank-rows` invocation's printed
  bound. Acknowledged; this run follows it.

## Deferrals read

- D-M4c.7c-1 (V, OPEN): the bench against the reranking deployment. This run narrows it (a dated note) and opens
  D-M4c.7d-1, which closes it.
- D-M4c.7-4 (P, OPEN): the Voyage limits lowering, after the benchmark; untouched (a note follows from D-M4c.7d-1).
- D-M4c.7b-1 (V, DONE): the model for D-M4c.7d-1's acts.
- D-M4c.2a-1: the operator's waiver for launch (GATE DECISIONS 2027-01-02T06:01:21Z); not this ticket's.

## Requirements

1. D1 — the bench against a reranking deployment: the mismatch check (injectable reader, both ways, exit 2, value and
   `/healthz` release recorded); `--plan rerank-rows` with `--rerank on` only; warm-ups (4, alternating c1/c4, new
   connections, `semantic` with a clamped `published_before`); `rerank: on|off` + `reranked` per search row;
   `not-reranked` with reason, out of percentiles; 1,200 ms target for a reranked `hybrid` row; the rerank leg per pass
   and the derived estimate against `--baseline` at the same concurrency; `--voyage-cap-usd` per invocation with a
   per-pass upper bound; `rerank_daily` refusal; what stands from `bench-2027-01-01.json` named; docstring.
2. D2 — the key check: builder of the smallest `CountRequest`; `Claude.check_key()` → ok / refused / unknown /
   suspended through the one `count_tokens` site (10 s, retries off, `NO_DOCUMENT_CONTENT`); 401/403 refused, the rest
   unknown and quiet; an api lifespan task in production under the real-client rule; one owner via an
   `instance_state` row `anthropic_key_check` (5-minute tries; 55/70-minute rules); `ALERT anthropic-key-refused:
   status <code>` through the api's bridge; routed to A2 with no `ops/infra` change; the key in no log.
3. D3 — the long query: a `SAVEPOINT` around the lexical leg of `hybrid` (parallel and serial); on `QueryCanceled`
   alone, `ROLLBACK TO SAVEPOINT` and serve `semantic` from the dense leg of the same snapshot with
   `retrieval-degraded`, `served: "semantic"`; every other case unchanged; the amended §1.6.3 message.
4. D4 — ADR-098 and a note on ADR-081.
5. D5 — D-M4c.7d-1 opened (V); D-M4c.7c-1 noted (narrowed).
6. Q-119 and Q-120 applied by the spec amendment protocol (§5.11.3, §1.6.3, §9.11, Appendix B, status, delta,
   `BUILD.sh --check`).

## Acceptance criteria

See the contract's list (AC-1 to AC-9); the gap table below has one row each.

## Plan

1. D1 first (it lands in every case): `eval/es_eval/vmbench.py` gains `Plan.name`/`passes`/`voyage_cap_usd`/
   `baseline`, the `rerank-rows` schedule (4 warm-ups, then one measured pass), `pass_bound`, `refuse`, the per-pass
   cap in `run_rerank_rows`, the rows' `rerank`/`reranked`/`not-reranked`, `_rerank_leg`, `_validate_rerank`, and the
   CLI (`--plan`, `--passes`, `--voyage-cap-usd`, `--baseline`, the injectable `deployed_rerank` reader, the printed
   bounds). Tests in `tests/unit/test_vmbench.py` with a fake service; one DB test in `test_vmbench_stack.py`.
2. D2: `key_check_request` in the builder; `Claude.check_key` through a refactored `_count_call` (the one
   `count_tokens` site); `es/llm/key_check.py` (the claim upsert, the tick, the loop); the api lifespan task; unit
   tests through a fake SDK transport, a DB test for the claim, the inventory assertion.
3. D3 (Q-119 (a)): `_lexical_leg` with a savepoint in both forms of `_legs`; `Degraded(served=…)` and the amended
   message; DB tests with a cancelling connection wrapper.
4. Q-119 and Q-120 by the amendment protocol; ADR-098 and the note on ADR-081; the manifest line; DEFERRALS.

## Test matrix

| AC | Test | Layer |
|---|---|---|
| AC-1 rerank-rows against a reranking deployment | `tests/db/test_vmbench_stack.py::test_rerank_rows_against_a_reranking_deployment_reranks_each_measured_page_and_no_warm_up`; `tests/unit/test_vmbench.py` (warm-ups then the measured pass, page 2) | fixture-verified (DB test in CI) |
| AC-2 mismatch both ways; RerankOnError; full plan unchanged | `test_vmbench.py` (the command mismatch via the injected reader, both ways, exit 2 and no report; the rerank-on refusals); the existing `test_vmbench_stack.py` test unchanged | fixture-verified |
| AC-3 not-reranked, 1,150/1,250, derived estimate | `test_vmbench.py` (reasons; the breach pair; the same-concurrency baseline) | fixture-verified |
| AC-4 cap, rerank_daily, the bound | `test_vmbench.py` (the cap refusal and `refused_by_cap`, report valid; `rerank_daily`; GS-T's bound × 100 ≥ 1,072,209); the DB test (bound ≥ the fake's counted tokens) | fixture-verified |
| AC-5 key check statuses, bridge, owners, suspended | `tests/unit/test_key_check.py` (401/403 refused → one line, throttled; 400/429/500/504/529/connect/read-timeout/spend-refusal quiet; the deadline; suspended; lost claim → no call); `tests/db/test_key_check.py` (two owners at 54/56/69/71 minutes; suspended via `open_claude`) | fixture-verified |
| AC-6 sentinel key | `test_key_check.py` (the sentinel sent as the bearer, in no record, arg, exc_text, alert line or result repr) | fixture-verified |
| AC-7 routing; no ops/infra; prompt-rights lint | `tests/unit/test_infra_alerts.py` (inventory + A2); `git diff --stat`; `python -m tests.lint` | engineered |
| AC-8 the lexical timeout | `tests/db/test_lexical_timeout.py` (parallel and serial: same ids and watermark as `semantic`, the notice, the metric; `lexical` 503, dense-leg 503, other error 503; an untouched search); existing pipeline tests unchanged | fixture-verified (DB test in CI) |
| AC-9 ADR, amendments, DEFERRALS | ADR-098, the ADR-081 note, `BUILD.sh --check`, the manifest line, D-M4c.7d-1 and the D-M4c.7c-1 note; `check-build-memory.sh` | engineered |

## Progress

- 2027-01-02T06:30Z–06:45Z: D1, D2 and D3 built with their tests; size trimmed from 1,539 to 1,415 changed lines.
- Q-119 and Q-120 applied (v1.15); `BUILD.sh` and `BUILD.sh --check` pass, 0 failures.
- ADR-098 written, ADR-081 noted, the ADR index regenerated (`adr-index.sh docs/adr`); the manifest's amendment line;
  D-M4c.7d-1 opened and D-M4c.7c-1 noted (2027-01-02T06:48:57Z).

- Phase 3 (a fresh-context review, 2027-01-02): no blockers. Applied: a test of the lifespan wiring (`_key_check`
  returns a `KeyCheck` only where the rule allows, and None without a Claude client); the stack test now proves the
  warm-ups embed (`0 < embed ≤ measured`) and are served (`ok` for every warm-up page); `rerank-rows` refuses a run
  without `--baseline`; `--passes` accepts only `c1` and `c4`; the lifespan awaits its cancelled tasks. Recorded in
  ADR-098: a hand cancel (`pg_cancel_backend`, the same SQLSTATE) of the lexical leg is served the same way. Left as
  nits: the savepoint's two short statements on the `hybrid` path; a served page with no texts counted as reranked
  (the ledger control in D-M4c.7d-1 step 5 catches it).

## Gap table

| Clause | Status | Evidence |
|---|---|---|
| AC-1 rerank-rows against a reranking deployment | met in code; DB test in CI | `test_rerank_rows_against_a_reranking_deployment_reranks_each_measured_page_and_no_warm_up` (collected locally; no local Postgres); unit: warm-ups then measured pass with page 2 |
| AC-2 mismatch both ways; RerankOnError; full plan unchanged | met | unit tests pass; the existing stack test untouched |
| AC-3 not-reranked, 1,150/1,250, derived at the same concurrency | met | unit tests pass |
| AC-4 cap, rerank_daily, bound ≥ counted and ≥ 1,072,209 | met (the counted-tokens half in CI) | unit tests pass; the stack test asserts bound ≥ the fake's counted tokens |
| AC-5 key check statuses, bridge, owners, suspended | met (the owner SQL in CI) | `tests/unit/test_key_check.py` 19 pass; `tests/db/test_key_check.py` collected |
| AC-6 sentinel key | met | the sentinel test |
| AC-7 routing in A2; no ops/infra, ops/vm, compose.prod.yaml; prompt-rights lint | met | `test_infra_alerts.py` pass; `git diff --stat` empty there; `python -m tests.lint` clean (29 rules, prompt-rights among them) |
| AC-8 lexical timeout served semantic; 503 cases; existing tests unchanged | met, with a deviation | `tests/db/test_lexical_timeout.py` passed in CI's first run; two existing DB tests asserted the replaced rule (a `hybrid` lexical `QueryCanceled` → 503; the synthetic-load bench's `hybrid` `timeout`) and failed there; both changed to Q-119's rule in daf1539 (ADR-098); no test of a search that completes changed |
| AC-9 ADR-098 + ADR-081 note; Q-119/Q-120 by protocol; BUILD.sh --check; DEFERRALS | met | ADR-098; ADR-081's note is an appended `Superseded by ADR-098 (2027-01-02) in part` line, the one form BM-ADR-01 lets a landed ADR gain (a `> Amended` note failed `check-build-memory.sh --staged`), as ADR-074, ADR-075 and ADR-048 did; the index regenerated, the manifest line, spec v1.15, `BUILD.sh --check` 0 failures, D-M4c.7d-1 OPEN, D-M4c.7c-1 noted |
| Universal: verification green | met | targeted: 209 + 58 unit tests, ruff, mypy, lint harness; CI pass #97@daf1539 |
| Universal: each new behaviour has a failing-if-removed test | met | the matrix above; the lifespan wiring added in Phase 3 |
| Universal: requirement ids in the PR | met | none owned; cited in the PR body |
| Universal: not automatically verifiable → DEFERRALS | met | D-M4c.7d-1 (the production readings) |
| Universal: ADR for every deviation and owned decision | met | ADR-098 (decisions 1–4; the size deviation) |
| BUILD_INDEX row, LEDGER advanced | met | this closeout |
| Operating: dates from `date -u`; PR checks read; AC layers stated; no living-record pins; protected records appended; gate words verbatim; harness header | met | this ledger; GATE DECISIONS quoted verbatim in the contract, manifest, Appendix B, DEFERRALS |
| Production (BM-PROD-01) | none in this run | no deploy, no es-vm, no vendor call, no Docker |
| Size ≤ 1,300 | deviation | 1,442 changed lines of code and tests (704 / 549 / 189); no cut rule fires; ADR-098 |

## Evidence log

- `pytest -n 2` (targeted unit, 12 files): 209 passed in 10.20 s; after Phase 3, `test_vmbench.py` and
  `test_key_check.py`: 58 passed in 2.92 s. Free memory 20–23% throughout.
- `pytest --collect-only` on the three DB files: 13 collected.
- CI, first run at 87d2967 (PR #97, draft): `eval-replay` pass; `test` fail (run 53263150140), 2 failures, both
  asserting the rule Q-119 replaced: `test_search_pipeline.py::test_a_database_error_in_a_leg_is_503_and_leaves_no_transaction_open`
  (DID NOT RAISE in `hybrid`) and `test_synthetic_load.py::test_measure_records_every_failure_as_an_outcome_and_replaces_an_ended_connection`
  (`hybrid` `timeout` 0, `refused` 2). Every new DB test passed. Fixed in daf1539.
- `ruff check .`: all checks passed. `mypy`: no issues in 795 source files. `python -m tests.lint`: clean.
- `docs/spec_src/BUILD.sh` and `BUILD.sh --check`: PASS, 0 failures.
- `git diff --stat HEAD -- ops/infra ops/vm compose.prod.yaml`: empty.
- The printed bound, from the query file of 2027-01-01 (GS-K 400, GS-T 120, broad 100), for `--passes c1` and for
  `--passes c4` alike: four warm-ups at $0.000765 each (38,251 embed tokens), `warm-rerank` $0.230376 (11,480,550
  rerank tokens, 38,251 embed tokens); **invocation $0.233436, cap $0.30**.

## Evidence report

All three deliverables are built; none is cut. The bench can measure GATE-G3 row 2's "with rerank" values at
concurrency 1 and 4 within a $0.30 cap a date. A refused Anthropic key alerts through A2 within about an hour. A
`hybrid` search whose lexical leg times out is served from meaning. The DB-layer tests run in CI only; the production
readings are D-M4c.7d-1's.

## Close

- PR #97 (draft until this closeout is green), base `main`; head daf1539 before this closeout.
- **ci: pass #97@daf1539 (eval-replay 53264604827; test 53264604810)** (`ci-boundary.sh --pr 97`).
- Built: all three deliverables; nothing cut. Layer: fixture-verified; production's reading is D-M4c.7d-1's.
- Next: GATE-G3 (a gate: a pause for the operator's readout).

Closed: 2027-01-02T07:25:13Z
