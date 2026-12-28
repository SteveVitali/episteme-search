# Run ledger — M4c.10a (the drill and rebuild paths pull their images, and M4c.10's other fixable findings)

- **Spec:** `docs/tickets/72a_M4c.10a__the-drill-and-rebuild-paths-pull-their-images.md` (Part 09 §9.1, §9.9, §9.10,
  §9.11, §9.13; REQ-D1-05, -21, -22, -23, -27, REQ-C1-17, -19, REQ-F2-12, REQ-B2-23; Appendix B Q-45, Q-109)
- **Base:** chain tip `build/m4c.10-live-acceptance-after-first-deploy` @ 0cab0c8 (PR #85 merged to `main` as
  cd2f158; the chain tip carries two docs-only commits after the merge). The PR targets `main`.
- **Branch:** `build/m4c.10a-the-drill-and-rebuild-paths-pull-their-images`, created 2026-12-28T19:01Z
- **Config:** implement-spec full; `autonomous=false` (the contract's Run line) read with the operator's answers at
  GATE DECISIONS 2026-12-28T17:53:24Z and 19:00:33Z as the go-ahead; this worker makes no production mutation (the
  deploy, the install and the drill come after the merge, the orchestrator's, D-M4c.10a-1)
- **Harness:** claude-code/claude-opus-5-5/headless
- **Skills:** ca89962
- **Started:** 2026-12-28T19:09:59Z
- **Closed:** (at close)
- **ci:** (at close)

## Boundary read before the start

- `ci: pass #85@8282644 (images 52352169879; test 52352169865; federation refused 52352169910; outside scan
  52352169910)` (`ci-boundary.sh --ticket M4c.10 --stack --no-wait`).
- `external-state.sh`: `external: expected — chain-merged(M4b.4 … M4c.10)` under `ext:merge-in-order`; origin/main @
  cd2f158.
- `pauseRequested: false`; `blockedOn` empty; the ledger's `harness:` names this session: no switch.

## Gate status

Copied into the contract's Gate status block in the first commit from GATE DECISIONS 2026-12-28T19:00:33Z (two rows):
the post-merge deploy, RB-10 step 2 on es-vm and ONE RB-5 drill pre-authorized for the orchestrator after the merge
(expires when D-M4c.10a-1 is verified); the write clauses of D-M4c.5a-1 and D-M4c.5b-2 verified at first real use
(the operator's rule-5 choice). The three rows of 17:53:24Z were already copied by the planner.

## Deferrals read

DEFERRALS read first (rows of deliverable 10): D-M4c.10-1, -5, -8, -9, -10 OPEN; D-M4c.6-3 OPEN; D-M4c.5a-1 OPEN
(DEFERRED-AGAIN 2026-12-28); D-M4c.5b-2 PARTIAL (DEFERRED-AGAIN 2026-12-28); D-M4c.3b-2 PARTIAL. Read only:
D-M4c.10-2, -3, -4, -6, -7.

## Deliverable 11 first: the Compose drill test on the base

The base tree (`git archive 0cab0c8`) with images built from it (`es-app:m4c10a-base`, `es-db:m4c10a-base`,
built 2026-12-28T19:01Z to 19:05Z), `ES_COMPOSE_LOG_DRIVER=json-file` (the Mac's Docker has no journald):
`pytest -m compose tests/images/test_drill_compose.py` three consecutive times: 6 passed in 58.96 s (19:06:34Z),
6 passed in 61.51 s (19:07:34Z), 6 passed in 64.60 s (19:08:37Z). OPEN FINDINGS 2026-12-28 (b)'s
`SafetyStoreError` at the gate does not reproduce: environmental, as the finding supposes. The 2026-12-29 nightly
does not exist yet (the clock reads 2026-12-28).
