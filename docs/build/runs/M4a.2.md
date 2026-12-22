# Run ledger — M4a.2 (the sweep, the match rule, EP-13 polling, metrics, θ's procedure)

- **Spec:** `docs/tickets/46_M4a.2__sweep-match-rule-polling.md` (+ Part 07 §7.1, §7.2, §7.3, §7.7, §7.8; Part 01
  §1.12.4; Part 03 §3.6.1, §3.8.1, §3.10; Part 09 §9.8, §9.11; Part 10 §10.8, §10.15; Part 11 §11.1, §11.5)
- **Base:** `build/m4a.1-monitors-api-lifecycle` @ cd56d82 (the chain tip). PR #51 was merged to `main` as fcc0640 at
  2026-12-22T07:22:26Z, and cd56d82 is in it, so this PR's base is `main`
- **Branch:** `build/m4a.2-sweep-match-rule-polling`, created 2026-12-22T07:22:01Z
- **Config:** implement-spec full; autonomous
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-22T07:22:01Z
- **Closed:** 2026-12-22T08:32:14Z
- **ci:** pass #52@6332e0c (eval-replay 51008423970; test 51008424016; images 51008424039)

## Boundary read before the start

- `ci: pass #51@cd56d82 (test 50996753278; images 50996753158)` (`ci-boundary.sh --ticket M4a.1 --stack`).
- External state: expected (`chain-merged(…)`, pre-authorized; `external-state.sh` exit 0). The only open PR was #51.
- Harness: the ledger's `harness:` names this session (claude-code/claude-opus-5-5/headless); no switch.

## Gate status

None for this ticket (contract: "Gate status: none"). Offline only; no production mutation, no vendor call.

## Deferrals read

`docs/tickets/DEFERRALS.md`: the rules and every `OPEN` row. This ticket closes D-M4a.1-1 (the cap stop with EP-13's
dropped count), D-M4a.1-2 (zero Voyage calls in evaluation) and D-M4a.1-3 (no match from a suspended time), all kind H
and opened by M4a.1 for M4a.2. D-M4a.1-4 stays OPEN: it belongs to the space-migration ticket (M4c.6). No other
`OPEN` row is unblocked by this ticket. No row is opened.

## Requirements

Stamped: REQ-A3-18, REQ-B1-31, REQ-C1-25, REQ-C5-01, REQ-C5-02, REQ-C5-03, REQ-C5-06, REQ-C5-15, REQ-C5-17.
Discharged here (owned elsewhere, named in the PR): REQ-C5-04, REQ-C5-07, REQ-C5-08 (the three D-M4a.1 rows);
REQ-F2-13, REQ-F3-03, REQ-B1-19, REQ-B2-02, REQ-B2-19 (§11.1's late clauses for M4a.2).

## Plan

1. `es/monitors/sweep.py`: `monitors_eval` (60 s, monitors slot), windows by `ingest_seq`, one `REPEATABLE READ`
   fenced transaction each (`JobContext.step(isolation=…)`, a keyword added to M0.3's `fenced_step`), §7.2's
   statement from M4a.1's rule expressions, the per-plan cap, the cursor and `monitor_eval_at` in the same
   transaction, conflict retries, the after-sweep seam.
2. `es/monitors/cursor.py` and EP-13 in `es/api/routes/monitors.py` (registry row 13), `cursor_key` as its own
   `es-app-keys` member (compose, Makefile, `API_SECRETS`).
3. `es/monitors/metrics.py` (counters, delivery outcomes, database gauges) and a per-sweep log line.
4. Retention steps for `monitor_matches` and terminal `webhook_deliveries` (absent before; checked).
5. `eval/es_eval/theta.py` and `es-eval theta`.
6. Tests per AC; ADR-062.

## Test matrix

| AC | tests |
|---|---|
| REQ-C5-01 | `test_monitor_sweep.py::test_each_mode_matches_by_its_rule` (head; body-only lexical only; θ ± 0.01; outlet include and exclude; removed and expired; teaser-only), `test_both_legs_give_both_and_match_seq_is_ingest_seq`, `test_the_30_day_bound_is_independent_of_window_days`, `test_documents_ingested_before_the_monitor_never_match` |
| REQ-C5-02 | `test_a_worker_killed_mid_window_leaves_no_duplicate_and_no_gap`, `test_concurrent_publishers_give_matches_in_commit_order`, `test_jobs_rows_are_the_same_at_10_and_at_1000_monitors`, `test_a_window_is_one_repeatable_read_transaction_opened_by_the_fence`, `test_windows_resume_from_the_cursor_across_jobs`, `test_a_conflicting_window_is_retried_then_the_job_fails`, `test_an_owner_edit_under_the_window_rolls_it_back_and_it_retries` |
| REQ-C5-03 | `test_a_20_outlet_story_gives_one_match_or_twenty` (and a re-embedded document adds nothing) |
| REQ-C1-25, REQ-A3-18 | `test_a_replayed_evaluation_adds_nothing_and_a_late_match_is_made_once`, `test_no_secret_column_exists` |
| REQ-B1-31, REQ-C5-15 | `test_monitor_matches.py` (9 tests: three sweeps, `resume_after`, score and basis, 31-day cursor, removed document hidden, cross-account 404, cap notice, every state) ; `tests/unit/test_monitor_cursor.py` |
| REQ-C5-06 | `test_with_theta_unset_hybrid_matches_on_the_head_alone`, `test_hybrid_with_theta_unset_is_served_lexically_with_the_notice`; M4a.1's refusal of `semantic`; `tests/unit/test_eval_theta.py` (10), `tests/db/test_monitor_theta.py` (3) |
| REQ-C5-17 | `tests/db/test_monitor_metrics.py` (the soak, the gauges) |
| REQ-C5-04, -07, -08 | `test_a_broad_monitor_stops_at_the_daily_cap`, `test_the_cap_is_configured_per_plan`, `test_the_cap_notice_carries_the_dropped_count`; `test_the_sweep_makes_no_voyage_call`; `test_no_document_of_a_suspended_time_is_matched` |
| REQ-F2-13 | `tests/db/test_monitor_shapes.py` (5: the statement, the insert, the page, the dry run, published relations only) |
| REQ-F3-03, REQ-B1-19 | `test_a_removed_or_out_of_window_document_is_hidden` |
| REQ-B2-02 | `tests/canary/test_canaries.py::test_monitor_matches_carry_no_canary`; `tests/contract/test_k4_conformance.py` now polls EP-13 |
| REQ-B2-19 | `tests/db/test_monitor_suppression.py` (hypothesis, 22 examples: suppressions before and after the sweep) |
| Canary and registry | `tests/canary/coverage.py` `endpoint:EP-13`; the registry-driven contract, metering and quota tests include EP-13 |
| Retention | `tests/db/test_retention.py::test_matches_and_terminal_deliveries_go_at_30_days` and the step order |

## Progress

- 2026-12-22T07:22:01Z — branch created; orient, boundary read, contract, deferrals, spec and ADR-061 read.
- 2026-12-22T07:45Z — the sweep, cursor, EP-13, metrics, retention and their tests passing; then the suppression
  property test, the EP-13 canary case and the θ command.
- 2026-12-22T07:53Z — first full local run: `make pytest` 2 failed (the registry-driven metering and LLM-budget
  tests did not yet cover EP-13), `make contract` 7 failed (the contract app had no `cursor_key`; the K4 conformance
  test's call list), canary green. Fixed: the test apps carry the test `cursor_key`; EP-13 joins the monitor
  exclusions and is polled by the K4 test over a swept monitor.
- 2026-12-22T07:58Z — Phase 3: the independent review (below); every finding fixed with a test.
- 2026-12-22T08:07Z — second full local run green (Evidence log).

## Gap table

| item (contract) | required layer | achieved layer | status | evidence |
|---|---|---|---|---|
| D1 the sweep: `monitors_eval`, window bounds, evaluated set, `REPEATABLE READ` with the fence first, §7.2's statement from M4a.1's expressions, `day_rank` ≤ cap with `last_match_at`, cursor and `monitor_eval_at` in the same transaction, conflict retry, no-evaluated-monitor rule, the after-sweep call point | fixture-verified | fixture-verified | met | `es/monitors/sweep.py`, `es/worker/queue.py` (`fenced_step(isolation=)`), `es/worker/kinds.py`; the REQ-C5-02 tests |
| D2 the match rule's five conditions, per-mode `score` and `match_basis`, 30-day bound, collapse, seen-set, `match_seq` = `ingest_seq`, derived `match_id` | fixture-verified | fixture-verified | met | `STATEMENT`, `_INSERT`; the REQ-C5-01 and -03 tests |
| D3 θ: leg from `monitor_theta`; unset ⇒ hybrid head-only and `retrieval-degraded`; the procedure under `eval/` with the §10.8 labeler, no deny document sent, writes θ with its report | fixture-verified | fixture-verified | met | `eval/es_eval/theta.py`, `es-eval theta`; `tests/unit/test_eval_theta.py`, `tests/db/test_monitor_theta.py`; the θ-unset tests |
| D4 EP-13: cursor sealed with `cursor_key` (its own member), page and hidden-match rules, both `resume_after` rules, one snapshot, 30-day `issued_at`, `invalid-cursor`, cap notice | fixture-verified | fixture-verified | met | `es/monitors/cursor.py`, `list_matches`; `tests/db/test_monitor_matches.py`, `tests/unit/test_monitor_cursor.py`, `tests/unit/test_secrets.py`, `tests/unit/test_compose.py` |
| D5 metrics of §7.8 with a soak; deliveries by outcome defined | fixture-verified | fixture-verified | met | `es/monitors/metrics.py`, the `monitors_eval done:` line; `tests/db/test_monitor_metrics.py` |
| D6 retention at 30 days (absent before: added) | fixture-verified | fixture-verified | met | `es/worker/retention.py`; `test_matches_and_terminal_deliveries_go_at_30_days` |
| D7 monitor query shapes of §3.10, one integration test each | fixture-verified | fixture-verified | met | `tests/db/test_monitor_shapes.py` |
| AC REQ-C5-01 | fixture-verified | fixture-verified | met | `test_each_mode_matches_by_its_rule` and the three bound tests |
| AC REQ-C5-02 | fixture-verified | fixture-verified | met | the kill test (raised after the window's last statement), commit order, `jobs` rows at 10 and 1,000 |
| AC REQ-C5-03 | fixture-verified | fixture-verified | met | `test_a_20_outlet_story_gives_one_match_or_twenty` |
| AC REQ-C1-25, REQ-A3-18 | fixture-verified | fixture-verified | met | the replay and late-match test; `test_no_secret_column_exists` |
| AC REQ-B1-31, REQ-C5-15 | fixture-verified | fixture-verified | met | `tests/db/test_monitor_matches.py` |
| AC REQ-C5-06 | fixture-verified | fixture-verified | met | θ-unset sweep and EP-13 tests; M4a.1's refusal; the procedure on fakes. "When θ is set, its committed calibration report" is discharged by the run that sets θ (M4c.7 or after opening): not a deferral, per the contract |
| AC REQ-C5-17 | fixture-verified | fixture-verified | met | the soak (no `q`, URL or account id in any series or line); "the alert policy names them" closes at M4c.3b (§11.1) |
| AC D-M4a.1-1/-2/-3 (REQ-C5-04, -07, -08) | fixture-verified | fixture-verified | met | the cap, no-Voyage and suspended-time tests; rows flipped DONE |
| AC late clauses REQ-F2-13, REQ-F3-03, REQ-B1-19, REQ-B2-02, REQ-B2-19 | fixture-verified | fixture-verified | met | the shapes, hidden-match, canary and suppression property tests |
| AC canary and registry | fixture-verified | fixture-verified | met | `endpoint:EP-13` case; `QUERY` only in `monitors` |
| AC universal phase-gate | agentic | agentic | met | this closeout |
| Out of scope: outbox, delivery slots, ping (M4a.4); θ on real vectors (M4c.7); alert policy (M4c.3b); MCP (M4a.5) | — | — | met | none built; `no_outbox` is the seam |
| I-2 listable reads, filters before `LIMIT`, re-check on EP-13 | fixture-verified | fixture-verified | met | `STATEMENT` reads `listable_documents`; the page joins it before `LIMIT`; the suppression property test |
| I-4 no Voyage call in evaluation | fixture-verified | fixture-verified | met | `test_the_sweep_makes_no_voyage_call` (client builders and every httpx send patched) |
| I-5, I-6 no network, synthetic text | engineered | fixture-verified | met | fakes only; synthetic fixtures |
| I-9 `q` never in metrics or EP-13 payloads | fixture-verified | fixture-verified | met | the soak and the EP-13 canary |
| I-10, I-11 one registry, additive shapes | fixture-verified | fixture-verified | met | registry row 13; `shapes: ok` |
| I-12 UTC days from the database clock | engineered | fixture-verified | met | `caps.record_day`; θ's UTC day (a +14 h session) |
| BM-CLOCK-01, BM-STATUS-01, BM-GATE-05…09, BM-PROD-01, BM-TEST-01, BM-HARNESS-01, BM-HIST-01 | — | — | met | dates from `date -u`; layers above; no gate; no production mutation, merge or vendor call; living tests edited only to add EP-13 to registry-driven lists (none weakened); harness unchanged; protected records only gain lines (the three D-rows' status cells flipped in place, as earlier rows) |
| BM-CI-01, BM-DIGEST-01 | — | — | see closeout | the `ci:` line; the digest only at a stop condition |

## Gap analysis (Phase 3, the independent review)

A fresh-context subagent, read-only, given the contract, the spec sections and the diff, found no correctness defect
in the sweep or EP-13 and returned five findings. Each was checked against the spec and the code:

| # | finding | kind | disposition | test |
|---|---|---|---|---|
| 1 | θ's check drew from each query's nearest 50 only, so precision was overstated | bug | fixed: calibrate on each query's nearest five, then read every candidate at or above the calibrated θ | `test_a_calibration_read_apart_is_used_as_given`; `limit` and `floor` asserted in `test_candidates_are_the_days_semantic_only_documents_nearest_first` |
| 2 | "denied" was `ai_input = deny` only; §10.15 admits less | deviation | fixed: `es_eval.audit.RELEVANCE_SENDABLE_SQL`, the audit's own relevance rule, membership only (the prompt-builder lint keeps the relation name in `audit.py`) | the candidates test's denied flags |
| 3 | θ's day used the session time zone | bug | fixed: UTC day bounds | the same test under a UTC+14 session |
| 4 | five tests would pass with their behaviour removed (kill before the cursor advance; owner edit without a conflict; the fence; the Voyage patch; `resume_after` at `after=0`) | test gaps | fixed: the kill is raised after the window's last statement; the conflict counter must rise by 1; the transaction must have written before the first read; every httpx send is patched; a cursor ahead of the sweep must be echoed | the named tests |
| 5 | the §7.8 gauges had no production caller | gap | fixed within §9.11's rule ("a log line or a database check"): one `monitors_eval done:` line a sweep; the gauges are the database check M4c.3b's ops check reads (ADR-062 decision 5) | the soak counts the lines and their matches |

## Evidence log

- Mutation checks (a throwaway shell function, each mutant restored after its run): the 30-day bound removed (2
  failed); `resume_after` = the sweep's cursor only (1 failed); no `REPEATABLE READ` (2 failed); θ draws denied
  documents (1 failed); θ steps 0.04 (1 failed); the cursor's 30-day check removed (unit 1 failed, EP-13 1 failed);
  EP-13's page joined to `documents` instead of `listable_documents` (the suppression property test failed). The
  cursor advance removed makes the sweep loop without end (the job never catches up); that run was stopped and the
  file restored from its copy (checked byte for byte).
- Full local suites, on the `make testdb` server (port 55441), local `.venv` Python 3.14.10, finished
  2026-12-22T08:07Z: `make lint` clean (ruff, format, mypy 563 files, the harness lint); `make pytest` 4,427 passed,
  2 skipped (251 s) + `tests/pipeline/test_poller.py` 22 passed; `make contract` 391 passed and `shapes: ok`
  (base 385); `make canary` 10 passed (base 9). locally-green; CI at close.
- OpenAPI: `make openapi` regenerated `docs/api/openapi-2026-12-03.json` (EP-13 added; additive, `shapes: ok`).
- Size: about 2,640 changed lines of product and test code (986 source with `Makefile` and `compose.yaml`, 1,653
  tests; the OpenAPI snapshot excluded) against 1,700 (ADR-062 decision 8).

## Evidence report

- **PR:** https://github.com/SteveVitali/episteme-search/pull/52 (body: `docs/build/pr/M4a.2.md`), base `main` @ fcc0640.
- **Acceptance criteria:** every AC met at fixture-verified, the universal AC agentic (the gap table).
- **Gap analysis:** the first implementation met every row on its tests; the full run then showed four
  registry-driven suites that had to learn EP-13, and the independent review found two bugs and a deviation in θ's
  candidate read, five weak tests and the unemitted gauges. All were fixed, each with a test.
- **Verification:** locally-green (above); 8 mutants caught (one by a hang).
- **Deviations:** size over budget (ADR-062 decision 8), recorded rather than cutting a deliverable. Otherwise none.
- **ci:** pass #52@6332e0c (eval-replay 51008423970; test 51008424016; images 51008424039)
- **For the operator:** nothing owed by this ticket. `cursor_key` is a new `es-app-keys` member: `LOCAL_SECRET_NAMES`
  (Makefile) creates it locally; any deployment must provision it, since the API refuses to start without it.
