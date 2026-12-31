# Run ledger — M4c.7a (ρ on the production corpus, the read-only production path, and two small fixes)

- **Spec:** `docs/tickets/74a_M4c.7a__rho-on-the-production-corpus-and-two-small-fixes.md`
- **Base:** chain tip `build/m4c.7-launch-readiness-run` @ 1278ea5 (PR #91 merged to `main` at 2026-12-31T05:27:10Z;
  the chain tip carries docs-only commits after the merge)
- **Branch:** `build/m4c.7a-rho-on-the-production-corpus-and-two-small-fixes`, not created (the run stopped at the
  boundary read, before Phase 0.2)
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line), its two dispatch questions answered in
  GATE DECISIONS 2026-12-31T20:14:13Z
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-31T20:15:15Z
- **Closed:** 2026-12-31T20:19:36Z (blocked)
- **ci:** `ci: pass #91@d69feff (test 52907147452; images 52907147510; eval-replay 52907147480)` (the base's; this
  attempt pushed no code)

## Boundary read before the start

- `ci-boundary.sh --ledger docs/build/LEDGER.md --ticket M4c.7 --stack --no-wait`: `ci: pass #91@d69feff (test
  52907147452; images 52907147510; eval-replay 52907147480)`. PR #91 is merged (2026-12-31T05:27:10Z).
- `check-build-memory.sh .`: one violation, `docs/build/LEDGER.md.drive-lock` (the loop's own lock directory, known;
  not a real violation), 122 warnings.
- `external-state.sh`: `chain-merged-partial`, the known false reading of HUMAN-H19's `n-a` BUILD_INDEX rows (OPEN
  FINDINGS 2026-12-30). With those rows left out of a working copy (restored by `git checkout`): `external: expected —
  chain-merged(M4b.4 … M4c.10d, M3.9, M4c.7)` under `ext:merge-in-order`; origin/main @ dadfe20. Not a block.
- `pauseRequested: false`; `blockedOn` empty; no uncommitted LEDGER edit; the ledger's `harness:` names this session:
  no switch.
- Gate status: both dispatch questions answered (GATE DECISIONS 2026-12-31T20:14:13Z): D-M4c.7-5 by (b), the runbook;
  R-1 on es-vm.

## Evidence log

- 2026-12-31T20:18:05Z — es-vm (IAP SSH under the operator's login, read only): load 0.45; `es-api-1`, `es-db-1`
  (healthy), `es-extract-1`, `es-proxy-1` up 17 hours; **`es-worker-1` `Restarting (1)`**.
- `docker inspect es-worker-1`: RestartCount **926**, state `restarting`, exit code 1, container created
  2026-12-31T02:43:02Z (M4c.7's mutation 1, the restart).
- `docker logs es-worker-1` (read 2026-12-31T20:18:50Z): **927** `RuntimeError: worker loop ops-check died`, the first
  at **2026-12-31T04:33:21Z**, then about once a minute to now. Between restarts the other loops run (e.g. job 35668
  `monitors_eval` succeeded at 20:13:37Z). The cause, read from the traceback:
  `es/ops/ops_check.py:209` `write_metrics_line("worker", extra={"llm": llm})` → `es/obs/metrics.py:79`
  `json.dumps(body, …)` fails "when serializing dict item 'cost_micro_usd'" in `llm.routes.ask`.
- The defect, read in the code at the chain tip: `_LLM_METRICS` (`es/ops/ops_check.py:121`) returns
  `coalesce(sum(settled_micro_usd), 0)`, and a `sum` over `bigint` is `numeric`, so the driver hands back a `Decimal`;
  `llm_metrics` puts it in `routes[feature]["cost_micro_usd"]` (`:152`), and `json.dumps` refuses a `Decimal`. The
  first `ask` spend rows in production are the benchmark's (2026-12-31T03:33Z to 04:32Z); the first metrics line after
  them is the first crash. `ops_check.run` writes the metrics line on the first pass after every start
  (`_metrics_at` is `None`), outside the `try` that guards `llm_metrics`, so each new worker dies on its first pass.
  It stays this way while a settled `ask` or `summary` row is inside the 7-day window (at least to 2027-01-07).
- No record holds it: M4c.7's journald scan ran at 2026-12-31T04:34:18Z for eight patterns (0 matches), a minute after
  the first crash, and its PHASE LOG entry reads the VM as up. OPEN FINDINGS has no line for it.

## Outcome

**Blocked before Phase 0.2.** Production contradicts its records: the worker has crash-looped for about 15.75 hours,
and its fix is a product change plus a deploy, which this ticket may not make (Production mutations: none; out of
scope). R-1 would add a three-hour read load to a production stack in an unexplained degraded state. The orchestrate-build
§4 stop rule ("production contradicts a record") applies. No branch, no code, no read of `doc_embeddings`, no statement
on the database. Nothing was written on es-vm.

What would unblock (the operator's choice):
1. a fix ticket (insert before M4c.7a, or a scoped addition to M4c.7a on the operator's words): `llm_metrics` returns
   plain numbers (`int(...)` on the sums, or `::bigint` in `_LLM_METRICS`), `ops_check.run` keeps the metrics line
   from ending the loop, and a DB test with a settled row; then a deploy on the operator's yes;
2. or the operator's word that R-1 may run while the worker restarts.

Then clear `blockedOn` (PHASE LOG `repair`), and a fresh worker runs M4c.7a from Phase 0.2, appending an "Attempt 2"
section here.

## Evidence report

Blocked at the boundary read: no AC was attempted. ci: the base's `pass #91@d69feff`; this attempt pushed no code.
