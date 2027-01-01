# M4c.7a: ρ on the production corpus, the read-only production path, and two small fixes

Implements `docs/tickets/74a_M4c.7a__rho-on-the-production-corpus-and-two-small-fixes.md` (inserted after M4c.7 on
GATE DECISIONS 2026-12-31T08:19:09Z; dispatch answers GATE DECISIONS 2026-12-31T20:14:13Z: D-M4c.7-5 by (b), R-1 on
es-vm). Spec unchanged: Part 05 §5.3.5 and §5.12.3, Part 10 §10.9 and §10.13, Part 11 §11.9 and §11.11.1. Decision
record: ADR-092.

Base: `main`. PR #92 was merged as 0189eb2. The branch also carries the chain tip's docs-only commits after that
merge (the M4c.7y insert and the D-M4c.7z-1 records).

- **Requirement ids:** REQ-C2-09 and REQ-D3-14 (late clauses: ρ on the production corpus). Cited: REQ-C3-18,
  REQ-F1-08, REQ-C6-16, REQ-D3-25.
- **DEFERRALS:** closed D-M4c.7-2 (ρ measured) and D-M4c.7-5 (by (b), the runbook). Opened D-M4c.7a-1 (V): the
  `backfill_state` fix read in production after a deploy (owner: the orchestrator, on the operator's yes; trigger:
  M4c.7b's D-M4c.7b-1).
- **Production:** reads only. One R-1 run on es-vm, 2027-01-01T00:27:47Z to 00:48:25Z (1,238 s, 35 passes, every
  statement in `BEGIN READ ONLY`, no cancel, `/healthz` 200 throughout). No deploy, no restart, no write, no Voyage call.
  A first run (00:22:30Z to 00:26:22Z) was stopped by the agent to change its statements; it read only (run ledger).

## Summary

**ρ on the production corpus at C = 200 is 0.9864 over 531 queries** (GS-T 0.9924, n 211; GS-K 0.9823, n 320), ≥ 0.97:
GATE-G3 row 5 and §11.11.1's Rescoring trigger now have a value. S1's grades are carried to production by `url_key`,
and every query and every relevant document carries over (100% coverage), so the primary measure holds. The grades
are model-labelled, not human-validated.

## What changed

1. **`es/ops/backfill_state.py`:** the report reads in its own REPEATABLE READ, READ ONLY transaction with a
   transaction-local `statement_timeout` of 60 s (`read_transaction`). The role's 5 s stays for the rest of the session.
   In production it stopped at 9.2 s over 789,213 documents (OPEN FINDINGS 2026-12-31T02:46:20Z).
2. **`es-eval rho-prod prepare | run | rescore`** (`eval/es_eval/rhoprod.py`, wired in `cli.py`):
   - `prepare` takes query vectors from M1.9's cache only. A miss or a reserve item refuses.
   - `run` renders the shipped leg from `es.search.dense.scan_sql` and the exact leg from `searchruns._EXACT`'s
     predicates. It reads them over R-1 (IAP SSH, `psql` as `es_api` in the `db` container) within the contract's
     bounds: a calibrated statement limit, pauses as long as each pass, 10-minute reads, the stop rule and a 3-hour cap.
     It pins the watermark, the window, the space digest and the statement hashes.
   - `rescore` rebuilds the report from the lists kept outside git.
   - The tool refuses from 2027-02-08, when S1's first day leaves production's window.
3. **`eval/README.md`:** §10.13's loopback leg pages `client-ip-lost`, and that is expected for the run's window.
   This is the operator's choice (b). No product change.
4. **Report:** `eval/reports/rho-prod-2027-01-01.json` and `.md`. Records: ADR-092, the M4c-EXIT addendum, DEFERRALS
   rows, the run ledger.

## Design decisions (ADR-092)

- The lists are the two legs' own rows, not the pipeline's collapsed list. On S1 the two readings agree: 0.9918
  against M1.9's 0.9915.
- The exact scan is batched: one pass over `doc_embeddings` per batch of 32 queries. It is bounded per query by the
  shipped leg's 200th distance, and the result equals `_EXACT`'s (DB test; 30 of 30 S1 queries).
- The 90% carry-over bar has a labelled fallback ("ρ on the covered queries"). It was not needed.

## Verification

- `tests/unit/test_eval_rhoprod.py` 20 passed; `tests/db/test_eval_rhoprod.py` 2 passed (the statements equal
  `SqlDenseRetriever` and `ExactDenseRetriever` on Postgres); `tests/db/test_backfill_state.py` 6 passed (2 new, as
  `es_api`).
- `make pytest`: 6,565 passed, 4 skipped, 1 failed. The failure is
  `tests/unit/test_compose.py::test_the_db_digest_lives_in_one_file`, caused by two gitignored local files on the
  build machine, not by the tree. The serial leg passed 22 of 22.
- ruff, mypy, `python -m tests.lint`: clean.
- S1 end to end through the same R-1 path (a local container): ρ 0.9918. Scoring M1.9's recorded lists reproduces
  0.991530118948632 exactly.
- `es-eval rho-prod rescore` reproduces the committed report byte for byte.
- Not run: `make contract`, `make canary`, eval-replay (no API, write-path or label change).

## Acceptance criteria → evidence

| AC | Evidence | Layer |
|---|---|---|
| 1 report + rescore | `eval/reports/rho-prod-2027-01-01.json`; rescore byte-identical | live-executed |
| 2 R-1 in bounds | run ledger, "Evidence log — the production R-1 run" (pre-state, limit 72.7 s, 35 passes with pauses, the 10-minute read, total) | live-executed |
| 3 offline tests | `tests/unit/test_eval_rhoprod.py`, `tests/db/test_eval_rhoprod.py` | fixture-verified |
| 4 `backfill_state` | `tests/db/test_backfill_state.py`; production read D-M4c.7a-1 | fixture-verified |
| 5 (b) | `eval/README.md` paragraph | fixture-verified |
| 6 records | M4c-EXIT addendum, DEFERRALS, OPEN FINDINGS, ADR-092 | live-executed |
| 7 universal | this PR; BUILD_INDEX and LEDGER at closeout | agentic |

Deviation: about 1,420 changed lines of code and tests, against the ≤ 1,000 budget. The tool is one module with its
steps.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
