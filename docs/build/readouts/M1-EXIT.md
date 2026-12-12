# M1 exit report
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Form (M0.9's; ADR-010): a stage exit report is `docs/build/readouts/<stage>-EXIT.md`, written by the last row of its
stage from the READOUT template. The `Criterion` section quotes §11.1's exit row. The `Evidence` section gives one line
per numbered criterion, with its ticket, tests, CI run, the `date -u` of the read and the layer reached. The
agent-drafted block holds the verdict per criterion, the open deferrals scoped to the stage and the landing state
read. Nothing here claims a merge: the landing barrier is the operator's act (§11.1). M1.10 writes it as the last
runnable M1 row (manifest § Phase gates & ownership notes, Stage barriers).

## Criterion (verbatim)
Spec §11.1, "Exit: all hold", row M1: "(1) EP-01, EP-07, EP-16 and EP-17 pass the contract tests; the canary is
green on every registry entry. (2) Removal and filter property tests pass (REQ-C2-10), as do the window fixtures
(REQ-C1-13, REQ-F2-16, -17): at 89, 91 and 98 days with `window_days` 90, and at 59, 61 and 89 days with
`window_days` 60. (3) The 200-query replay is deterministic (REQ-C2-20). (4) S1 is built (REQ-D3-01). Luna is
calibrated against the Opus reference, or Opus labels the gate unions (REQ-D3-10, REQ-F3-11). ρ is reported
(REQ-C2-09). Known-item MRR@10 ≥ 0.80 (REQ-C2-04). (5) `eval-replay` is live (REQ-D3-21). (6) The early measurement is
reported (REQ-C2-29)."

## Evidence (per item: source, `date -u` of the read, layer reached)
Read 2026-12-12T21:00Z to 21:45Z on the build machine, from the tree at this branch and from GitHub (`gh`).

- (1) M1.1a (EP-16, PR #10), M1.1b (EP-17 and the contract suite, PR #11), M1.6b (EP-01 and EP-07, PR #18), M1.3
  (the canary, PR #14). The registry holds exactly these four endpoints (`es/api/registry.py`, `(EP_01, EP_07, EP_16,
  EP_17)`). Contract tests: `tests/contract/test_search_endpoint.py` (EP-01), `tests/contract/test_sources_endpoint.py`
  (EP-07), `tests/unit/test_api_endpoints.py` (EP-16), `tests/contract/test_openapi_document.py` (EP-17), plus the
  registry-wide `tests/contract/test_endpoints.py`, `test_responses.py`, `test_auth_matrix.py` and
  `test_k4_conformance.py`. Canary coverage (M1.3's coverage file `tests/canary/coverage.py`, written by `make canary`
  to `build/canary/report.json`, git-ignored): `surfaces` names `endpoint:EP-01`, `EP-07`, `EP-16`, `EP-17` and six
  log sinks, each mapped to a test; every registry entry is present. `make canary` passed again on this branch (7 passed,
  2026-12-12T22:07Z; run ledger, evidence log). CI: `ci` run 48742209941 on `main` @ 94971cb, success (its `test` job runs
  `make contract` and `make canary`). Layer: fixture-verified.
- (2) M1.6b (PR #18) and M1.7b (PR #21): `tests/db/test_frozen_sets.py::test_no_ineligible_document_holds_a_rank` (a
  Hypothesis property), `tests/contract/test_search_endpoint.py::test_a_removal_injected_after_retrieval_is_absent_from_pages_1_and_2`
  and `::test_a_filtered_out_document_never_appears_even_when_it_would_rank_first` (REQ-C2-10). M1.7a (PR #20):
  `tests/db/test_window.py`, `AGES = (59, 61, 89, 91, 98)`, with
  `test_every_read_path_drops_the_61_and_89_day_rows_at_60_in_the_next_transaction_with_no_row_rewritten` and the
  boundary tests (REQ-C1-13, REQ-F2-16, -17). CI: the same `ci` run. Layer: fixture-verified.
- (3) M1.6b (PR #18): `tests/db/test_search_replay.py::test_200_queries_replay_to_identical_top_10_ids_with_scores_monotone_in_rank`
  (`QUERIES = 200`). CI: the same `ci` run. Layer: fixture-verified.
- (4) M1.9 (PRs #27, #29 to #33) and M1.9a (PR #28). S1: `eval/reports/m1.9-s1.md` (186,078 documents, below §10.6's
  derived range, accepted by the operator, ADR-029). Calibration: `eval/reports/m1.9-calibration.md`, "**Verdict: Luna
  fails.**" (repeat agreement 0.817 against ≥ 0.9; every other figure holds), so Opus labels the gate unions (passes 5
  and 6). ρ: `eval/reports/m1.9-search-gates.md`, 0.9915 at C = 200 (≥ 0.97: yes). Known-item: the same report,
  "Headline MRR@10 0.8450 against 0.8: passes". Layer: live-executed (on S1; model-labelled, not human-validated).
- (5) M1.10 (this ticket, ADR-039): `.github/workflows/eval-replay.yml` and `es-eval replay`. Local warm run on the
  materialized slice (1,367 records from the copy cache; egress blocked; loopback database), 2026-12-12T21:33Z to
  21:44Z at 26a9b16: `eval-replay: PASS`, two passes identical over 120 queries (240 searches served hybrid and
  reranked), the step 118.3 s against 360 s; a no-op against the committed `baseline.json` and `plans.json` passes; a
  planted RRF tie-break fails ("the ranked ids changed on 5 queries … with no metric improvement"), a dropped sources
  predicate fails (294 filter violations), a dropped GIN index fails the plan check (14 statements). Layer:
  locally-green (fixture-verified). The first run on `main` is owed: D-M1.10-1 (OPEN).
- (6) M1.11 (PR #19) and M1.11a (PR #25): `eval/reports/early-vm-2026-12-08.md` ("This report passes no gate": text
  and vectors synthetic), from an e2-standard-2 VM created and deleted the same UTC day (D-M1.11-1 DONE 2026-12-08).
  Layer: live-executed.

<!-- agent-drafted:begin sha256=601e1ca11a0643e9d478e843aa721d453522677c1b90374cb7e0c3e1b0099985 -->
**Reading (agent-drafted, M1.10, 2026-12-12T21:40Z): criteria 1 to 4 and 6 hold at the layers above, with two
caveats; criterion 5 holds locally-green only and is owed on `main` (D-M1.10-1). M1's exit is therefore not complete
until D-M1.10-1 closes, and GATE-G1 cannot pass before then (manifest § Milestone gates, row 6).**

- Criterion 4's calibration clause is met by its second branch: Luna failed calibration (repeat agreement 0.817
  against 0.9), so Opus labels the gate-deciding unions (§10.8 "Luna fails"; ADR-036). The readings are
  model-labelled, not human-validated.
- Criterion 4's known-item MRR@10 is met on S1 (0.8450); REQ-C2-04's nightly CI measurement is not yet running:
  `nightly` run 48931271487 on `main` (2026-12-12T04:32:16Z) failed with "ES_CCNEWS_CONTACT_URL is not set"
  (D-M1.4-1, an operator act). The same repository variable gates D-M1.10-1's materialize step.

**Open DEFERRALS rows from M1 tickets** (`docs/tickets/DEFERRALS.md`, status cells read 2026-12-12T21:19Z). §11.9: a
gate does not pass while an OPEN row is scoped to its stages, and GATE-G1 closes M0 and M1.

| row | kind | owed by | before GATE-G1? |
|---|---|---|---|
| D-M1.2a-1 | H | M4c.3a (production role passwords) | after GATE-G1 in the chain: a GATE-G1 hazard |
| D-M1.4-1 | P | operator: the repository variable `ES_CCNEWS_CONTACT_URL` | yes (it also gates D-M1.10-1) |
| D-M1.5-1 | D | operator ruling or a spec amendment (re-enqueue a dead embed backlog) | its trigger names GATE-G1 |
| D-M1.7a-1 | H | M3.2 (idempotency-store TTL test) | its text says before GATE-G1; M3.2 follows GATE-G1 |
| D-M1.7a-2 | H | M4a.1 (monitor `q` TTL test) | its text says before GATE-G1; M4a.1 follows GATE-G1 |
| D-M1.7a-3 | H | M4c.3a (host request-log TTL test) | its text says before GATE-G1; M4c.3a follows GATE-G1 |
| D-M1.7a-4 | H | M4c.6 (window runbook) | no: before GATE-ACCEPT |
| D-M1.7b-1 | H | M2.1 (suppressed by-id read over HTTP) | its text says before GATE-G1; M2.1 follows GATE-G1 |
| D-M1.8a-1 | V | M3.8/M3.9 (the synchronous `store: false` echo); Gemini half WONTFIX | not stated: a GATE-G1 hazard |
| D-M1.8c-1 | P | operator, with HUMAN-H6 (Astra's price read) | not stated: a GATE-G1 hazard |
| D-M1.9-3 | H | M2.1 (GS-M similar P@5) | not stated; M2.1 follows GATE-G1 |
| D-M1.9-5 | P | operator: the 97-day bound of M1.9's copies (2027-03-15T08:49:56Z; future-ok: real-world: a deadline) | not stated: a GATE-G1 hazard |
| D-M1.9-6 | P | operator: HUMAN-H5's transcripts confirmation and ticks | not stated: a GATE-G1 hazard |
| D-M1.9-12 | D | operator: the `pg_textsearch` spike (graduation, outside this build) | not stated; it withholds nothing in this build |
| D-M1.10-1 | V | operator: land M1.10, set `ES_CCNEWS_CONTACT_URL`, then the first `eval-replay` on `main` | yes (criterion 5; GATE-G1 row 6) |

Read literally, §11.9 and DEFERRALS rule 4 hold GATE-G1 shut on every row above, including the four whose closers
(M2.1, M3.2, M4a.1, M4c.3a) come after GATE-G1 in the chain. §11.1's "Clauses that close later (O2)" covers a clause
whose closing seam follows the gate; whether these rows are such clauses, or need WONTFIX, a re-scope or a waiver by
ADR, is the operator's question at GATE-G1, not a block on this report.

**Landing state read 2026-12-12T21:19Z.** `origin/main` is 94971cb, the merge of PR #33 (`ci` run 48742209941,
success). M1.1a to M1.9 (PRs #10 to #33, M1.11 and M1.11a included) are on `main`; M1.10 is this report's own pull
request. This report claims no merge.
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority. -->
