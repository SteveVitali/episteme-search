# Run ledger — M4c.10 (live acceptance after the first deploy)

- **Spec:** `docs/tickets/72_M4c.10__live-acceptance-after-first-deploy.md` (Part 11 §11.1 "Clauses that close later",
  §11.2 the M4c.10 row; Part 09 §9.1, §9.3, §9.4, §9.9, §9.10, §9.13, §9.15; Part 03 §3.14)
- **Base:** chain tip `build/m4c.9d-the-probe-reads-the-whole-issuer` @ db76f1b (PR #84 merged to `main` as 6702bb8;
  the chain tip carries docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.10-live-acceptance-after-first-deploy`, created 2026-12-28T16:35:29Z
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line) read with the operator's
  pre-authorization of mutations 1 to 6 as the plan's go-ahead (GATE DECISIONS 2026-12-28T16:17:01Z); a new fact
  outside it stops the run for the operator
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-28T16:38:44Z
- **Closed:**
- **ci:**

## Boundary read before the start

- `ci: pass #84@9ec2ec0 (images 51990832206; test 51990832218)` (`ci-boundary.sh --ticket M4c.9d --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.9d)` under `ext:merge-in-order`; origin/main @ 6702bb8.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.
- Nightly run 52224716014 (2026-12-28, main @ 6702bb8) failed in three jobs (OPEN FINDINGS 2026-12-28); not this
  ticket's to fix; its drill Compose failure is read against the live drill below.

## Gate status

Copied into the contract's Gate status block in the first commit from GATE DECISIONS 2026-12-28T16:17:01Z (three
rows): H8, H12, H15 and H18 ticked in the operator's words; H11 open (M4c.10 runs without it; its parts are D-rows);
mutations 1 to 6 pre-authorized for this worker, each by its named path with pre-state first, expiring at this
ticket's close; the live capper test in December 2026. No HUMAN marker box is ticked by this run.

## Deferrals read

## Requirements

## Acceptance criteria

## Plan

## Test matrix

## Progress

## Gap table

## Evidence log

## Evidence report
