# Run ledger — M4c.7y (one noisy check does not silence another)

- **Spec:** `docs/tickets/74a_M4c.7y__one-noisy-check-does-not-silence-another.md`
- **Base:** chain tip `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes` @ 6fef111 (PR #93 merged to
  `main` as 1272525; the chain tip carries docs-only commits after the merge)
- **Branch:** `build/m4c.7y-one-noisy-check-does-not-silence-another`
- **Config:** implement-spec full, `autonomous=true`. Q-117 answered (a) and D-M4c.7y-1 pre-authorized at dispatch
  (GATE DECISIONS 2027-01-01T03:52:59Z). Full suites run in CI only: the orchestrating session asked this run not to
  run a full local `make pytest` or `make test`, because the Mac's memory is booked by other builds (cross-session
  message, 2027-01-01, as the contract's deliverable 4 also says). Local runs are targeted files, at most 2 workers.
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2027-01-01T03:57:22Z
- **Closed:** 2027-01-01T04:28:05Z
- **ci:** `ci: pass #94@f05ffec (test 53086921425; images 53086921452; eval-replay 53086921477)` — the full suites (test 53086921425) ran in CI only

## Boundary read before the start

- PR #93 (M4c.7a) merged to `main` as 1272525 at 2027-01-01T01:32:03Z (gh); its close recorded
  `ci: pass #93@63711fd (test 53065380720; eval-replay 53065380708)`.
- `check-build-memory.sh .`: exit 0 (reqindex warnings only).
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` BUILD_INDEX rows (OPEN
  FINDINGS 2026-12-30). With that id's rows left out of a working copy (restored by `git checkout`): `external:
  expected — chain-merged(M4b.4 … M4c.7z, M4c.7a)` under `ext:merge-in-order`; origin/main @ 1272525. Not a block.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session (the 03:53Z gate entry was
  the interactive orchestrator's, which is not this row's harness): no switch.

## Deferrals read

`docs/tickets/DEFERRALS.md`, the OPEN rows touching alerts: D-M4c.3b-2 (the alert path live on es-vm, M4c.10 and
GATE-G3), D-M4c.10-10 (alert noise before HUMAN-H19), D-M4c.7z-1 (the worker fix live). None is closed by this run:
each needs a production read this run may not make. D-M4c.10-10's noise is what this ticket bounds; its live reading
belongs to D-M4c.7y-1 and D-M4c.7y-2, which this run opens.

## Gate status (copied from GATE DECISIONS 2027-01-01T03:52:59Z)

- [x] Q-117 (the policy split): "Yes, split into five (Recommended)" (chat, AskUserQuestion) → (a): deliverable 1 is
  built and Q-117 applied by the protocol.
- [x] D-M4c.7y-1 (the policies applied live): "Yes, apply when green (Recommended)" (chat, AskUserQuestion) →
  pre-authorization for the orchestrator after the merge; expires 2027-01-08T00:00Z. Not this run's act.
- [x] ADR-095's open read: "Yes, I got them" (chat, AskUserQuestion): the `jobs-failed` emails of 2026-12-31 arrived,
  so the daily cap alone silenced `ccnews_stalled`.

## Requirements

1. The split (under (a)): five disjoint log-match policies A2 (rest), A7 (deploy, capper), A8 (feed), A9 (data,
   backups), A10 (renewals); the id groups one constant; filters rendered from it; A2 the same resource; every policy
   keeps the label extractors, the 300 s rate limit and every channel; `a2_matches` means "matched by exactly one".
   Docstrings and RB-07 name the new policies.
2. The worker's throttle in `/tmp/es-ops-alert/worker.json`: loaded at start; saved after the line when `due` is true
   or a `seen` moves ≥ 1 min; temp file then `os.replace`; unreadable → empty; failed save ignored; a future `last`
   or `since` is due and starts a new breach; only the worker passes a path.
3. The doubling in `Throttle`: `now − last ≥ max(interval, min(24 h, (last − since) + 1 h))`; a breach restarts after
   more than 2 h without a `due` call; three times per check in the state; the old form loads; an old loader drops
   the new form.
4. Tests (deliverable 4's list).
5. Records: ADR-096, the note on ADR-075, Q-117 by the protocol, the OPEN FINDINGS line, BUILD_INDEX `74ay`.
6. D-M4c.7y-1 and D-M4c.7y-2 opened as deliverable 6 writes them.

## Acceptance criteria

- AC-1 infra tests (fixture-verified) · AC-2 restart and store failures (fixture-verified) · AC-3 doubling, breach
  restart, edge-mode, old form, old loader; callers and host tests unchanged (fixture-verified) · AC-4 diff scope
  (engineered) · AC-5 ADR, amendment, `BUILD.sh --check`, D-rows (engineered) · AC-6 the universal phase-gate AC.

## Plan

- Anchors re-read at the base (6fef111): `alerts.py` `A2_EVENTS`/`A2_FILTER` :28–29, the policy list :116;
  `ops_alert.py` `Throttle` :63, `AlertBridge` :96, `install_alert_bridge` :124; `es/worker/__main__.py` :62;
  `test_ingest_units.py` :112. No drift that changes the design. Found at build time: `userstate-refused`
  (`alert_line("…")` in `es_host/userstate.py`), the renewals ids (a tuple in `OpsCheck.renewals`, not a `Breach("…")`
  literal) and `max_tokens-<feature>` over 0001's `spend_feature` (anthropic: `summary`, `ask`).
- `es/obs/ops_alert.py`: `Throttle` keeps `(last, since, seen)`; the doubling rule; the breach restart; the two state
  forms. `AlertBridge(state=…)` loads and saves; `install_alert_bridge(state=…)`.
- `es/worker/__main__.py`: `ALERT_STATE = /tmp/es-ops-alert/worker.json`, passed to the bridge.
- `ops/infra/es_infra/alerts.py`: `ROUTES` → `LOG_FILTERS` → five log-match policies; A2's resource and display name
  kept.
- Q-117 by the protocol: §9.11, §9.2, §9.9, §9.13, §9.15, Appendix B (Q-115 to Q-117), Appendix D, Part 0,
  `requirements.csv`, `check_spec.py`; the manifest line; ADR-096 and ADR-075's note; RB-03, RB-07; the docstrings.

## Test matrix

| AC | test |
|---|---|
| AC-1 | `test_infra_alerts.py`: `test_every_check_the_code_can_write_is_matched_by_exactly_one_log_match_policy` (inventory of literals, constants and hand-listed composed ids; a test-local matcher; an unknown id → A2; A8 to A10 name only inventoried ids), `test_a_deploy_failure_or_a_capper_stop_is_matched_by_a7_alone`, `test_the_log_matches_keep_a2s_labels_and_its_5_minute_limit`, the ten-policy assertions |
| AC-2 | `test_ops_alert.py`: `test_a_restarted_bridge_keeps_its_throttle_in_its_state_file`, `test_an_unreadable_state_file_or_a_failing_save_still_lets_the_line_out`, `test_the_bridge_saves_a_checks_seen_once_it_moved_a_minute` |
| AC-3 | `test_ops_alert.py`: `test_a_breach_that_lasts_repeats_at_0_1_3_7_15_31_55_h_then_daily`, `test_the_state_form_old_and_new_and_a_rollback_s_loader`; the callers `test_edge_alerts.py`, `test_host_ops_check.py`, `tests/db/test_ops_check.py` |
| AC-4 | `git diff --stat` |
| AC-5 | `BUILD.sh --check`; ADR-096; DEFERRALS rows |

## Progress

- 2027-01-01T04:00Z: code and tests written; targeted suites green (79 passed, `-n 2`).
- A host test needed one change: `test_host_ops_check.py::test_the_control_file_is_fetched_every_5_minutes_…` waited
  61 min for a breach's third line; the doubling puts it at 136 min (the breach began at the first run, and 76 min
  between its calls keeps one breach). The wait became 136 min. This departs from AC-3's "the host's existing tests
  pass unchanged": the test pinned the hourly repeat that deliverable 3 replaces (ADR-096 Consequences).
- Mutation pass in a scratch copy (12 mutants, each killed): no load; save only when due; no doubling; no breach
  restart; no daily ceiling; a future time not due; a failing save raising; the old form dropped; A2 without its
  `NOT`; a typo in A10; A7 without `capper.stopped`; another rate limit.
- `make lint` clean (ruff, format, mypy 785 files, the repo lint); `BUILD.sh` and `BUILD.sh --check` PASSED (Q: 117 rows).

- Self-review pass 2, fresh context (a sub-agent given the contract and the diff only), 2027-01-01T04:09Z: 1 blocker,
  4 should-fix, 3 nits. All closed or recorded:
  - **B1 (blocker), fixed.** `ruff format` under the project's py314 target had written PEP 758's unparenthesized
    `except A, B:` in `es/obs/ops_alert.py` (two places). The host carries that module and runs it on Debian 13's
    Python 3.13, where it is a `SyntaxError`, which would have silenced the host half of the ops check after the next
    RB-10. The parentheses are restored. `pyproject.toml` now gives the nine `es/` files `install.sh` carries a `py313`
    target. A new test, `tests/unit/test_vm_install.py::test_every_python_file_the_host_carries_parses_with_the_vms_python`,
    parses every installed host file with `feature_version=(3, 13)`. `python3.13 -m py_compile` of the nine files passes,
    and the unparenthesized form fails it.
  - **S1, fixed.** The inventory's `"ALERT …"` pattern skipped every literal containing `%`. Now `(?!%)`; 70 ids, and a
    grep of every `"ALERT <id>` literal finds none missing.
  - **S2, recorded.** The host test's changed wait is a deviation (this Progress, ADR-096, the PR body).
  - **S3, recorded.** The capacity model and §10.5 still price four alert policies. Opened D-M4c.7y-3 (D) for the
    operator: the cascade reaches §10.5's cap table and §9.2's $64 budget, which Q-117's words did not cover.
  - **S4, recorded.** The size overrun (Deviations below).
  - **Nits:** the stale "A2" in `ops/capper/es_capper/core.py`, `es/ingest/freshness.py` and `tests/unit/test_capper_gcp.py`
    now name A7 or A8. `ops/vm/lib/es_host/deploy.py:31` stays (no file under `ops/vm/`; ADR-096 Consequences). No
    `fsync` before `os.replace`: accepted, since a torn file loads empty and costs an extra line. The drill-mode
    subprocess in `tests/unit/test_userstate.py:248` reads, never writes, the real path.
- After the fixes: 397 passed, 2 skipped (`-n 2`) over `test_infra_alerts`, `test_ops_alert`, `test_edge_alerts`,
  `test_host_ops_check`, `test_ingest_units`, `test_vm_install`, `test_capper_gcp`, `test_public_lint`, `test_runbooks`
  and `test_infra_*`; `make lint` clean.

## Gap table

| item (spec §) | required layer | achieved layer | status | evidence |
|---|---|---|---|---|
| D1 the split, five disjoint log matches, A2 the same resource | fixture-verified | fixture-verified | met | `ops/infra/es_infra/alerts.py` `ROUTES`, `LOG_FILTERS`, `log_matches`; `test_every_check_the_code_can_write_is_matched_by_exactly_one_log_match_policy`; `test_the_log_matches_keep_a2s_labels_and_its_5_minute_limit` (`es-alert-a2` kept) |
| D1 A7 alone for `deploy.failed`, `capper.stopped` | fixture-verified | fixture-verified | met | `test_a_deploy_failure_or_a_capper_stop_is_matched_by_a7_alone` |
| D1 `a2_matches` keeps its name, means "exactly one"; three callers unchanged | fixture-verified | fixture-verified | met | `tests/unit/test_ops_alert.py` `a2_matches`; `test_edge_alerts.py`, `test_host_ops_check.py` pass; `tests/db/test_ops_check.py` unchanged (CI) |
| D1 docstrings and RB-07 name the new policies | engineered | engineered | met | `es_infra/__init__.py`, `settings.py`, RB-07 (A7), RB-03 (A1 to A10) |
| D2 the worker's throttle in a state file; atomic save; failures never lose the line | fixture-verified | fixture-verified | met | `AlertBridge(state=…)`, `_save`, `_read_throttle`; `test_a_restarted_bridge_keeps_its_throttle_in_its_state_file` (fails on the base: mutant "no load" killed), `test_an_unreadable_state_file_or_a_failing_save_still_lets_the_line_out`, `test_the_bridge_saves_a_checks_seen_once_it_moved_a_minute` |
| D2 only the worker passes a path; tests never write the real one | engineered | engineered | met | `es/worker/__main__.py` `ALERT_STATE`; `es/api/__init__.py` and `es/ops/admin.py` unchanged; `test_ingest_units.py` redirects it |
| D2 production reading | live-executed | fixture-verified | met-engineered(D-M4c.7y-2) | the row, after D-M4c.7b-1's deploy |
| D3 the doubling, breach restart, future times, edge-mode | fixture-verified | fixture-verified | met | `Throttle.due`; `test_a_breach_that_lasts_repeats_at_0_1_3_7_15_31_55_h_then_daily` |
| D3 state form old and new; rollback loader | fixture-verified | fixture-verified | met | `Throttle.dump`/`load`; `test_the_state_form_old_and_new_and_a_rollback_s_loader` |
| D4 the tests | fixture-verified | fixture-verified | met | the above; mutation pass, 12 of 12 killed |
| D5 ADR-096, ADR-075's note | engineered | engineered | met | `docs/adr/ADR-096-…`, ADR-075's last line; `docs/adr/README.md` regenerated |
| D5 Q-117 by the protocol; `BUILD.sh --check` | engineered | engineered | met | `docs/spec_src/` edits, the manifest's `## Spec amendments applied` line 2027-01-01; `BUILD.sh --check` PASSED |
| D5 the OPEN FINDINGS line; BUILD_INDEX `74ay` | engineered | engineered | met | the closeout commit |
| D6 D-M4c.7y-1 and D-M4c.7y-2 opened as deliverable 6 writes them | engineered | engineered | met | `docs/tickets/DEFERRALS.md` |
| D6 the split live | live-executed | fixture-verified | met-engineered(D-M4c.7y-1) | the row, on the operator's pre-authorization |
| AC-4 scope: nothing under `ops/vm/`; `ops/infra/` only `alerts.py` and two docstrings | engineered | engineered | met | `git diff --stat` |
| AC-3 "the host's existing tests pass unchanged" | fixture-verified | fixture-verified | partial (deviation) | one wait in `test_host_ops_check.py` changed, because it pinned the hourly repeat deliverable 3 replaces; ADR-096 |
| Out of scope: no `pulumi`/`gcloud`/deploy/es-vm act; api and admin throttles; no threshold change | engineered | engineered | met | no such act in this run; `git diff` |
| I-1 the state file holds ids and times only | fixture-verified | fixture-verified | met | the restart test reads the file's keys and finds no detail |
| I-8 no address or project id in the program or tests | fixture-verified | fixture-verified | met | `test_the_address_comes_only_from_the_stack_configuration` passes |
| Found: the capacity model prices four policies | — | — | recorded | D-M4c.7y-3 (D), for the operator |

## Evidence log

- `pytest -n 2` targeted (see Progress): 397 passed, 2 skipped. Full suites: **CI only** (see Config); the run is named
  in the `ci:` line at close.
- Mutation pass: 12 of 12 killed (Progress).
- `make lint`: ruff, format (859 files), mypy (785 source files), `tests.lint` clean.
- `bash docs/spec_src/BUILD.sh` then `--check`: PASSED, 0 failures (`registers: Q: 117 rows, every reference
  defined`).
- `python3.13 -m py_compile` over the nine host-carried `es/` files: clean.
- Not run locally: `tests/db/test_ops_check.py` (needs the test database; its bridge test writes at 0, 1, 2 and 63 min,
  which the doubling keeps), and the rest of the DB, contract, canary, images and eval-replay suites. CI runs them.

## Deviations

- Size: code and tests about 536 changed lines (452 insertions, 84 deletions, including `pyproject.toml` and the
  blocker's guard test), plus about 43 in `docs/spec_src/`, against ≤ 400. The declared cut (deliverable 1 as
  M4c.7y-b) was not taken: the working set fit one context and the parts landed green together.
- AC-3: one host test's wait changed (see Progress).
- `ops/vm/lib/es_host/deploy.py:31` still says A2 matches `deploy.failed` (out of scope by AC-4).

## Evidence report

See `docs/build/pr/M4c.7y.md`.
