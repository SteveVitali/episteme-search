# M4c.7y: one noisy check does not silence another

Implements `docs/tickets/74a_M4c.7y__one-noisy-check-does-not-silence-another.md` (inserted after M4c.7a on OPEN
FINDINGS 2026-12-31T23:46:20Z). At dispatch the operator approved Q-117 (a) and pre-authorized D-M4c.7y-1 (GATE
DECISIONS 2027-01-01T03:52:59Z). Spec v1.12 → v1.13 under Q-117 (Part 09 §9.11 and REQ-D1-27; manifest § Spec
amendments applied, 2027-01-01). Decision record: ADR-096, with a dated "Superseded in part" note on ADR-075.

Base: the chain tip `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes` @ 6fef111. PR #93 was merged to
`main` as 1272525, and the tip carries docs-only commits after that merge.

- **Requirement ids:** none owned. Cited: REQ-D1-27 (amended in place by Q-117), REQ-C6-32, REQ-C1-29.
- **DEFERRALS:** opened D-M4c.7y-1 (V: `pulumi preview`/`up` of the split, five test lines, and the operator's word
  that the emails arrived; owner: the orchestrator on the recorded yes, which expires 2027-01-08T00:00Z) and D-M4c.7y-2
  (V: the application half read after M4c.7b's D-M4c.7b-1 deploy, RB-10 step 2 included). Both are scoped to GATE-G3.
  None closed.
- **Production:** none. No `pulumi`, `gcloud`, deploy or es-vm act.

## Summary

From 2026-12-24, A2, the one log-match policy for every alert line, reached Cloud Monitoring's 20 alerts a day on 7 of
8 days. On 2026-12-31 `jobs-failed` spent that allowance before `ccnews_stalled` could open an alert. This PR fixes
both causes:

1. **The split (Q-117).** A2 splits into five log-match policies with disjoint filters: A2 the rest, A7 deploy and
   capper, A8 the feed, A9 data and backups, A10 renewals. Every check id the code can write is matched by exactly
   one of them.
2. **The worker's throttle survives a restart.** It is kept in a state file in the container, so a crash loop writes
   at most one line per check an hour.
3. **The repeat slows while a check stays breached.** Lines come at 0, 1, 3, 7, 15, 31 and 55 h, then daily. Every
   wait is at least an hour, which stays inside §9.11's "at most once an hour".

## What changed

- `ops/infra/es_infra/alerts.py`: `ROUTES` (the id groups) renders `LOG_FILTERS`, five `condition_matched_log`
  policies, each with A2's label extractors, the 300 s rate limit and every channel. A2 stays `es-alert-a2` with its
  display name (an in-place update), and any id not in `ROUTES` falls to A2. `A2_FILTER` is gone.
- `es/obs/ops_alert.py`:
  - `Throttle` keeps `(last, since, seen)` per check. The rule is
    `now − last ≥ max(interval, min(24 h, (last − since) + 1 h))`.
  - A gap of more than 2 h between `due` calls starts a new breach, and so does a future `last` or `since`.
  - `dump` writes `{check: {last, since, seen}}`, and `load` also reads the old `{check: iso}`.
  - `AlertBridge(state=…)` loads at start and saves after the line (temp file, then `os.replace`). An unreadable file
    loads empty, and a failed save is ignored.
- `es/worker/__main__.py`: the worker passes `ALERT_STATE = /tmp/es-ops-alert/worker.json`. The api and `es-admin`
  are unchanged.
- The spec (`docs/spec_src/`, then `BUILD.sh`): §9.11's table (A2's row, A7 to A10, a sentence on the cap), §9.2's
  capper row and §9.9's failure paragraph (A7), §9.13's RB-3 (A1–A10), REQ-D1-27, Appendix B (Q-115, Q-116, Q-117),
  Appendix D, Part 0 (v1.13), `requirements.csv`, and `check_spec.py`'s Q pin.
- Docstrings (`es_infra/__init__.py`, `settings.py`) and runbooks RB-03 (A1 to A10) and RB-07 (`capper.stopped` is A7).
- Tests: `tests/unit/test_infra_alerts.py`, `tests/unit/test_ops_alert.py` (the shared `a2_matches` now means "matched
  by exactly one log-match policy", read by a test-local filter matcher), `tests/unit/test_ingest_units.py` (the real
  state path is redirected), `tests/unit/test_host_ops_check.py` (one wait, see Deviations).

## Design decisions (ADR-096)

- A file, not a database row. The bridge is a synchronous logging handler, a crash loop that involves the database
  would lose the row, and the module is host-carried with the standard library only.
- The doubling, not a slower fixed rate after the first day. At one line an hour, a check spends 24 notifications on
  its first day, more than a policy's 20.
- Q-115 and Q-116 get Appendix B rows (answered and not applied; reserved and not asked), so the register stays whole
  without renumbering the operator's Q-117.

## Verification

- Targeted unit suites, at most 2 workers: 397 passed, 2 skipped. The files were `test_infra_alerts`, `test_ops_alert`,
  `test_edge_alerts`, `test_host_ops_check`, `test_ingest_units`, `test_vm_install`, `test_capper_gcp`,
  `test_public_lint`, `test_runbooks` and `test_infra_*`.
- **The full suites ran in CI only.** The Mac's memory was booked by other builds. The CI run is named in the run
  ledger's `ci:` line.
- Mutation pass in a scratch copy: 12 of 12 mutants killed. They removed the state-file load, the save on `seen`, the
  doubling, the breach restart, the daily ceiling, the future-time rule, the save's error handling and the old-form
  load, and broke A2's `NOT`, an id in A10, A7's events and the rate limit.
- `make lint` clean (ruff, format, mypy, the repo lint). `docs/spec_src/BUILD.sh --check` PASSED, with 117 Q rows.
- `python3.13 -m py_compile` passes on the nine host-carried `es/` files.
- The fresh-context review found one blocker, now fixed. Formatting under the py314 target had written
  `except A, B:` in `ops_alert.py`, which the host's Python 3.13 cannot parse. The host-carried files now have a
  `py313` target and a grammar test.

## Acceptance criteria → evidence

| AC | layer | status | evidence |
|---|---|---|---|
| Infra: exactly one policy per inventoried id, A7 alone for the two events, every named id exists | fixture-verified | met | `test_every_check_the_code_can_write_is_matched_by_exactly_one_log_match_policy` (70 ids), `test_a_deploy_failure_or_a_capper_stop_is_matched_by_a7_alone` |
| A restarted bridge writes no second line inside the hour (fails on the base); unreadable file and failing save still let the line out | fixture-verified | met | `test_a_restarted_bridge_keeps_its_throttle_in_its_state_file`, `test_an_unreadable_state_file_or_a_failing_save_still_lets_the_line_out` |
| The doubling, the breach restart, `edge-mode`, the old form, the old loader's refusal; callers and host tests pass | fixture-verified | met, one deviation | `test_a_breach_that_lasts_repeats_…`, `test_the_state_form_old_and_new_…`; one host-test wait changed (Deviations) |
| Nothing under `ops/vm/`; `ops/infra/` only `alerts.py` and two docstrings | engineered | met | `git diff --stat` |
| ADR-096 with ADR-075's note; Q-117 by the protocol, `BUILD.sh --check`; D-M4c.7y-1 and -2 opened | engineered | met | `docs/adr/`, `docs/spec_src/`, the manifest, `docs/tickets/DEFERRALS.md` |
| The split live; the application half live | live-executed | met-engineered (D-M4c.7y-1, D-M4c.7y-2) | the rows, after the merge and after M4c.7b's deploy |

## Found, for the operator

- D-M4c.7y-3 (D): the capacity model and Part 10 §10.5 still price four charged alert policies. If they were carried
  through, §10.5's "Same, GCP high" case would sit exactly at the $100 cap, and §9.2's $64 GCP budget would round to
  $65. Q-117's words did not cover these changes, so they are not made here.

## Deviations

- Size: code and tests about 536 changed lines, plus about 43 in the spec, against ≤ 400. The declared cut
  (deliverable 1 as M4c.7y-b) was not taken: the run's working set fit, and everything landed green together.
- `tests/unit/test_host_ops_check.py`'s control-file test now waits 136 min, not 61, for a breach's third line. The
  contract said the host's tests would pass unchanged, but this one pinned the hourly repeat that the doubling
  replaces.
- `ops/vm/lib/es_host/deploy.py`'s docstring still says A2 matches `deploy.failed`. The ticket changes no file under
  `ops/vm/`, so that docstring stays as it is.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
