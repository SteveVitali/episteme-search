# M4c.7d: the bench with rerank on (`rerank-rows`), an alert for a refused Claude key, and the long query served from meaning

Contract: `docs/tickets/74d_M4c.7d__bench-with-rerank-key-alert-long-query.md` · run ledger: `docs/build/runs/M4c.7d.md`
· ADR-098 (ADR-081 superseded by it in part) · spec v1.15 (Q-119, Q-120).

## What is here

- **The bench against a reranking deployment** (`eval/es_eval/vmbench.py`; D-M4c.7c-1):
  - `command` reads the deployed `rerank_enabled` (the image's `config/search.toml`, injectable). A `--rerank` that
    differs, either way, is refused before any request (`RERANK_MISMATCH`, exit 2). The report records the value and
    `/healthz`'s release. `--rerank on` with the full plan is still `RerankOnError`.
  - `--plan rerank-rows --passes c1|c4`: four unmeasured warm-ups (concurrency 1, 4, 1, 4, `Connection: close`, each
    `q` in `semantic` with `published_before=1970-01-01`, so the window is empty and rerank is `NOT_RUN`), then one
    measured pass of the `hybrid` first pages of GS-T and GS-K and GS-T's page 2.
  - Rows carry `rerank` and `reranked`. `rerank-skipped` pages are `not-reranked` with a reason and are left out of the
    percentiles. A reranked `hybrid` row is held to 1,200 ms.
  - `voyage.rerank`: per-pass counts, and a derived estimate against `--baseline` (required) at the same concurrency.
  - `--voyage-cap-usd` (required): an upper bound per pass at `config/prices.toml`'s prices. The pass that would cross
    the cap, and every later pass, is refused (`refused_by_cap`, exit non-zero, report still written). A run over
    `[plan.bench] rerank_daily` is refused before it starts.
  - **Printed bound from the query file of 2027-01-01** (GS-K 400, GS-T 120, broad 100): warm-ups $0.000765 each,
    measured pass $0.230376, **$0.233436 per invocation for c1 and for c4**, against the proposed $0.30.
- **The key check** (Q-120 (a); `es/llm/key_check.py`, `Claude.check_key`, `key_check_request`): an hourly free
  `count_tokens` call through the one `count_tokens` site (10 s, no retries, no document), made by one api process that
  owns `instance_state`'s `anthropic_key_check` row (55-minute recheck, 70-minute takeover). 401 or 403 logs `ALERT
  anthropic-key-refused: status <code>`, which the api's bridge throttles and A2 routes. Nothing changes under
  `ops/infra/`. Every other outcome is quiet. The key is in no log, as a sentinel test shows.
- **The long query** (Q-119 (a); `es/search/pipeline.py`): the lexical leg of a `hybrid` search runs in a savepoint.
  On a statement timeout alone, the search is served `semantic` from the same snapshot, with `retrieval-degraded`
  (`served: "semantic"`) and `search_lexical_timeout`. A `lexical` request, a dense-leg timeout and every other error
  are still 503.
- **Spec v1.15:** §5.11.3, §1.6.3 and §9.11 amended, Appendix B rows Q-119 and Q-120, and `BUILD.sh --check` passes.

## Requirements

None owned. Cited, not stamped: REQ-C2-26, REQ-C2-23, REQ-D3-25, REQ-C2-28, REQ-D2-04, REQ-D1-27, REQ-C4-01,
REQ-C4-22, REQ-D1-15 (unchanged), REQ-C1-06, REQ-C2-16.

## Deferrals

- Opened: D-M4c.7d-1 (V), the deploy and the two `rerank-rows` invocations on es-vm, on the operator's yes (GATE
  DECISIONS 2027-01-02T06:01:21Z).
- Noted: D-M4c.7c-1 is narrowed to the `hybrid` rows at c1 and c4; D-M4c.7d-1 closes it.

## Production

None in this PR. The release adds no migration, no host-carried file and nothing under `ops/vm/` or `ops/infra/`.

## Deviations

- 1,442 changed lines of code and tests against the contract's 1,300 (704 / 549 / 189). No cut rule fires (ADR-098).
- Two existing DB tests asserted the rule Q-119 replaced and were changed to it (ADR-098):
  `test_search_pipeline.py::test_a_database_error_in_a_leg_is_503_and_leaves_no_transaction_open` (the `hybrid` case
  now raises a non-timeout database error) and `test_synthetic_load.py`'s `hybrid` rows (the timed-out query now
  counts `refused`/`NotServed`, served `semantic`). First CI run: those two failed, everything else passed.
- The DB tests (`test_key_check.py`, `test_lexical_timeout.py`, the new `test_vmbench_stack.py` test) run in CI only:
  no local Postgres and no Docker on the build machine.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
