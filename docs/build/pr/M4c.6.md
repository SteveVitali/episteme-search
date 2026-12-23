# M4c.6: runbooks, the launch checklist, reconciliations

Implements `docs/tickets/66_M4c.6__runbooks-launch-checklist-reconciliations.md`. Spec: Part 09 §9.2, §9.10, §9.11,
§9.13, §9.14; Part 10 §10.2, §10.4, §10.5; Part 06 §6.10, §6.13; Part 11 §11.8, §11.13. Decision record: ADR-080.
Base: `main`, which holds M4c.5b (PR #78, merged as 5199cfb, whose tree equals 955a71b).

**Requirement ids:** REQ-B2-23, REQ-C4-22, REQ-C4-29, REQ-D1-30, REQ-D1-31, REQ-D1-32, REQ-D1-33, REQ-D2-09,
REQ-D2-11, REQ-D2-12, REQ-E1-19, REQ-F1-23, REQ-F1-24, REQ-F3-04.

**Clauses discharged (owned by M4c.1, named not stamped):** REQ-D2-06's checklist clause (the checklist records the
Anthropic workspace limit and REQ-D1-33's check reads it) and REQ-F3-07's (the deploy checklist's row of the $64
budget, the $76.80 stop and the $22 workspace limit). M4c.1 opened no D-row for them (§11.1 late clauses).

**DEFERRALS:** D-M1.7a-4 and D-M4c.4b-4 DONE; D-M4c.5b-1 PARTIAL (the RB-5 half; M4c.10's first drill remains);
D-M4a.1-4 noted and routed to the operator (no chain row builds §5.3.6's switching transaction).
**Opened:** D-M4c.6-1 (P: REQ-D2-12's month move vs REQ-F3-01's budget pin), D-M4c.6-2 (P: the IaC after RB-4's disk
swap), D-M4c.6-3 (P: §9.13's drill re-ingest vs drill mode).

**Close later:** REQ-D1-33's after-backfill limits (M4c.7); REQ-C4-29's and REQ-D2-11's first records (M4c.8).

**Nothing here touches production or a vendor.** No runbook was run on a VM; every check is a file, a fake or a test
database. No budget, threshold or window value changed; no legal text was edited.

## Summary

- **Runbooks** `ops/runbook/RB-01.md` to `RB-13.md` and `RB-C6-1.md` (RB-12 is M4b.4's, unchanged), one format
  (`README.md`: Trigger, Steps, Verify, Record), every command real:
  - RB-1 and RB-2 name the release path's variables, `deployerLogin` into `/etc/es/deployer`, the re-run of a
    cancelled `test` run, step 8's `host_files` → RB-10; RB-2's damaged-data path runs the target release's `migrate`.
  - RB-4 unmounts, swaps `es-data`, mounts through `install.sh --mount-data`, puts the restored disk on `es-data-4h`.
  - RB-5: the drill marker first, the install with the temporary address, the address removed, the disk attached,
    `--mount-data`, `es-drill`; the drill VM with es-vm's OS Login and Shielded VM settings; a real cold path whose
    budget move comes before anything spends.
  - RB-7 holds the monthly LLM reconciliation (drift above 10% opens an incident) and the monthly cost review (a line
    off by more than 20% or $2 gets a CSV update), each with its operations-log record.
  - RB-8 carries §10.2's ladder verbatim with REQ-D2-08's metric, the tabletop (4.1 GB at 90 gives 75), the missing
    `window_days` re-seed, and the local heap-rebuild figure.
  - RB-9 cites 12_D1 F15 as its rehearsal until §9.12's trigger fires.
- **Launch checklist** `ops/launch-checklist.md`: every HP item mapped to its §11.8 row or marked closed, removed or
  void; launch rows L-1 to L-8 (both CAs, limits before and after the backfill, the live capper test,
  `probe_api_key`, the DMCA date); the budget row; the recorded-values table (`—` until the operator records).
- **Operations log** `docs/ops-log/<YYYY-MM>.md` (ADR-080 decision 4): kinds and keys in its README; no address,
  account id, key or secret.
- **Code:**
  - `es/ops/window_ladder.py` (`python -m`): §10.2 step 3 and 4 in integers; prints, never applies.
  - `es/ops/ledger_month.py` (`python -m`): one UTC month of the spend ledger, by `created_at` as `es.llm.spend`
    charges it.
  - `es/config/quotas.py`: `RATIFIED_BUDGETS`, `budget_rule_problems` (REQ-D1-33, REQ-D2-12; nothing of §10.5 rises).
  - `es/ops/ops_check.py`: the DMCA row alerts on the 60th day before the end (REQ-B2-23); the domain row keeps `< 14`.
  - `ops/vm/install.sh`: `--mount-data`, the drill VM's install without `es-data`, and a replaced disk's `fstab` line.
- **Tests:** `tests/unit/test_runbooks.py`, `test_launch_checklist.py`, `test_budget_rules.py`, `test_window_ladder.py`,
  `test_edge_privacy.py`, `test_vm_install.py` (drill install), `test_certificate_path.py` (RB-6 owns a mention of the
  ACME store); `tests/db/test_vendor_block_lifecycle.py`, `test_window_ladder.py`, `test_ledger_month.py`,
  `test_ops_check.py` (the DMCA and domain boundaries).

## Design decisions (ADR-080)

1. Runbook format; 2. every command parsed against its parser; 3. the reconciliations as RB-7 sections and the
`ledger_month` report; 4. the operations log in the repository; 5. the checklist layout; 6. budget rules applied by a
test, not the loader, never pinning the committed values; 7. the ladder module; 8. the DMCA lead day (an OPEN FINDING
on §9.11's "< 60 days" against REQ-B2-23 goes to the operator); 9. `install.sh --mount-data`; 10. the rebuild time as
a local figure.

## Acceptance criteria → evidence

| AC | Layer | Status | Evidence |
|---|---|---|---|
| Documentation test: RB-01 to RB-13, RB-C6-1, Trigger/Steps/Verify; RB-8 ladder; RB-9 rehearsal | engineered | met | `tests/unit/test_runbooks.py` |
| Checklist test: HP map, H-blocks, Voyage opt-out refusal | engineered | met | `tests/unit/test_launch_checklist.py` |
| Tabletop: 4.1 GB lowers `window_days` from 90 to 75 | engineered | met | `tests/unit/test_window_ladder.py`, `tests/db/test_window_ladder.py` |
| Configuration tests (REQ-D1-33, REQ-D2-12) | engineered | met | `tests/unit/test_budget_rules.py` |
| Vendor block: one call, 503 with no call, month turn, operator clear, alert, one writer | engineered | met | `tests/db/test_vendor_block_lifecycle.py` |
| DMCA alert 60 days before, not a day earlier | engineered | met | `tests/db/test_ops_check.py::test_req_b2_23_*` |
| Privacy text against §9.14; block entry > 30 days alerts | engineered | met; the GCP rule's half met-engineered(D-M4c.3b-1) | `tests/unit/test_edge_privacy.py` |
| Reconciliation and cost review with records and thresholds; the ADR names the log | engineered | met | `tests/unit/test_runbooks.py`, `tests/db/test_ledger_month.py` |
| REQ-D2-06's checklist clause | engineered | met | `test_llm_month_is_within_the_workspace_limit_the_checklist_records` |
| REQ-F3-07's checklist row | engineered | met | `test_the_budget_row_holds_the_configured_64_76_80_and_22` |

## Verification

Local, on a fresh test server (`make testdb ES_TEST_DB_PORT=55451`, pgvector 0.8.7 on Postgres 18.7), Python 3.14.10,
bytecode cleared, at host load 60 to 260 (other sessions on the machine):

- `make lint`: clean (ruff, format, mypy over 758 files, the repository lints including `public`).
- `make pytest`, second run after the review's fixes: 6,111 passed, 4 skipped, 1 failed:
  `tests/db/test_synthetic_load.py::test_the_parallel_row_runs_the_legs_at_once_on_two_connections` (233 ms against
  180 at load about 200). The first run had failed two `tests/db/test_ask_stream.py` deadline tests in the same way
  (7.59 s against 7.0 s). All three files plus the serial leg `tests/pipeline/test_poller.py` then ran alone:
  87 passed. None of them touches this change.
- The files edited after the second run started (runbook text, `test_budget_rules.py`, `test_launch_checklist.py`,
  `test_runbooks.py`) ran alone afterwards: 66 passed.
- `make contract`: 455 passed; `shapes: ok`. `make canary`: 18 passed.
- Mutations: `<=` back to `<` on the DMCA row fails `test_req_b2_23_*`; removing `install.sh`'s drill guard fails
  `test_the_drill_vm_installs_without_es_data_and_mounts_it_once_attached`.
- Not run: `make eval-replay-measure`. No write path, ingest, search or registry load changed: the code changes are
  two new read-only modules, a function no loader calls, one comparison in the ops check, and `install.sh`.
- The local rebuild measurement (deliverable 9): 100,000 synthetic documents (seed 7), window 90 → 75, 5,000 purged in
  2.7 s; the hot set 354,951,168 bytes before, unchanged after the delete, 334,135,296 after `VACUUM FULL search_docs`
  (0.3 s), `VACUUM FULL search_text` (41.6 s) and `REINDEX TABLE documents` (1.2 s); arm64, 12 CPUs, 6 GB for
  Docker. The scratch test was deleted, not committed.
- A fresh-context review (two passes) found 14 issues; 13 fixed, one accepted (the `--mount-data` test reads the
  script). See the run ledger's gap table.

## Deviations

- Size budget (≤ 1,500) exceeded and not split: about 2,300 changed lines outside `docs/build`, half of them tests.
- `python -m` modules rather than `es-admin` subcommands (ADR-075 decision 6).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
