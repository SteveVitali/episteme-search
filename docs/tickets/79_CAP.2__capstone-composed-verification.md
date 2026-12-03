# CAP.2 — capstone composed verification

- **Sequence:** 79 of 86 (capstone 2) · **Phase:** capstone · **Kind:** capstone
- **Tag:** capstone
- **base_branch:** current checkout
- **Depends on:** CAP.1
- **Run:** `implement-spec spec=docs/tickets/79_CAP.2__capstone-composed-verification.md`
- **Gate status:** none
- **Live stage:** offline-only (the composed run uses the Compose stack and the fakes of spec §11.4.5; production state is cited from operator records, never driven — see Notes)
- **Production mutations:** none
- **Size budget:** ≤ 600 changed lines excl. generated/fixtures (composed test wiring + the report) · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 21k of 90k tokens.

> Each additive ticket only ever exercised its own slice; the fully-composed path may never
> have run green. This ticket runs the **whole build as one unit**.

## Goal
Exercise the composed build of 57 runnable implement-spec tickets end to end and record the
result, so "episteme-search works as a whole" is proven empirically, not inferred from
per-ticket greens.

## Load (read these — do not re-read others)
- `docs/tickets/00_MANIFEST.md`: this row, § Cross-cutting invariants, § Operating rules, § Phase gates & ownership notes. `docs/tickets/DEFERRALS.md` (first, every run).
- `docs/build/CAPSTONE_GAP_ANALYSIS.md` and `docs/build/COVERAGE_MATRIX.csv` (CAP.1's output —
  especially the AT-RISK-INTEGRATION rows and the seam hunt).
- `docs/episteme-search-spec.md` §11.1 (stage exit criteria M0 to M4b; M4c's exit is GATE-G3's
  readout), §11.4 (layers, database tests, socket guard, fixtures, fakes), §11.5 (contract tests,
  canary, the blurb switch in both states), §11.6 (jobs, network marks, minutes).
- `docs/tickets/DEFERRALS.md` (the consciously-unwired seams); `docs/build/readouts/GATE-G3.md`.

## In scope — deliverables
1. A composed-final-state verification on one database and one Compose stack, exercising the
   fully-wired path the additive tickets never covered:
   - the stage exit criteria of §11.1 for M0 to M4b re-run together on the composed tree (each
     is a suite a seam already built; reuse it, never fork it);
   - the canary suite at full coverage of every registry entry, MCP tool, webhook event, console
     route and log sink, with the blurb switch off and on (§11.5.2, §11.5.3), and the contract
     tests of §11.5.1;
   - at least one journey that crosses every stage's surface in one run: sign-in on the fake
     GitHub and a key (M4b), search, documents and similar (M1, M2), Ask and a summary on the fake
     Claude (M3), a monitor whose match is delivered to a loopback receiver through the
     SSRF-guarded client and the same tools over MCP (M4a), then account deletion and export
     (M4b) — with the money paths (reservation, budgets, quotas) live in the composed run;
   - the `nightly` Compose tests (§11.6) and `eval-replay` on the composed tree.
2. `docs/build/COMPOSED_E2E_REPORT.md` — what was driven, what was observed, and why it proves
   the behaviour; every unwired seam is an `xfail`/skip whose reason **starts with a
   `DEFERRALS.md` id**; an environment-blocked composed run is recorded (the exact blocker +
   what would close it) and routed to the operator — **never a fabricated green**. A section
   "Production" cites, without re-running, GATE-G3's readout and the operator's latest
   `ops/vm/es-probe` record (Part 09 §9.9).

## Out of scope
- Closing new gaps found here (route them to CAP.3). Reconciliation (REC.1–REC.3).
- Any vendor call, any spend, any request to the deployed service, starting `deploy.yml`
  (decomposition-prompt "Money" and "Landing"; Q-77). Re-measuring gated numbers (the readouts own them).

## Acceptance criteria
- [ ] the composed path runs green, or every non-green is an xfail/skip whose reason starts with a `D-*` id *(deterministic · layer: fixture-verified)*
- [ ] the canary reports full coverage on the composed tree with the switch off and on, and every canary only in its allowed stores *(deterministic · layer: fixture-verified)*
- [ ] the cross-stage journey runs in one database with the socket guard on (loopback only) *(deterministic · layer: fixture-verified)*
- [ ] `COMPOSED_E2E_REPORT.md` records commands + observed signals for each composed scenario *(agentic · layer: fixture-verified)*
- [ ] any environment block is recorded with what would close it and routed to the operator *(agentic · layer: engineered)*
- [ ] *(live-read)* The artifact this row writes cites the live state it describes: the CI read of every open PR in the stack (`ci-boundary.sh --stack --no-wait` output with its `read_at` — BM-CI-01); where the build has a production surface, a probe-run record (id, `date -u`, result, sha256) no older than 24 h at the commit. A statement about production state with no such citation is removed, not written. *(deterministic · layer: engineered)*
- [ ] verification green; every new behaviour has a test that fails if it is removed; requirement ids stamped in the PR; anything not automatically verifiable is a `DEFERRALS.md` row with its compensating control; ADRs written for every deviation and owned decision; `BUILD_INDEX.md` row and `LEDGER.md` advanced; operating clauses met — dates from the clock, PR checks read and recorded, AC layers stated, no living-record pins, protected records only appended, gate words verbatim, harness in the run-ledger header. *(agentic — the universal phase-gate AC)*

## Requirement IDs to satisfy and stamp in the PR
None of its own (§11.2 assigns every M0–M4c id to a seam). The report names the ids each composed
scenario exercises, by reference to the matrix.

## Cross-cutting invariants
- Cited from `docs/tickets/00_MANIFEST.md § Cross-cutting invariants`. Most at stake here: I-1
  (canary), I-5 (no network in tests), I-6 (no third-party text: synthetic fixtures only), I-8
  (no secret anywhere), I-10 (one registry), I-13 (reserve before calling, on the fakes).

## Operating clauses
- Cited from `docs/tickets/00_MANIFEST.md § Operating rules`; the gap table has one row per clause.

## Notes
- This ticket owns `COMPOSED_E2E_REPORT.md` and the composed-journey test it adds. It reuses,
  never forks, the harnesses their seams own (§11.2: the earlier seam owns a shared decision):
  the endpoint registry (M1.1a), the canary harness `tests/canary/` (M1.3), the database clone
  harness (M0.2), the fixture generator and server (M0.5), the fakes and source port (M0.8),
  `eval-replay` (M1.10), the `es-deploy` Compose test (M4c.4b).
- **Why offline-only** (the template default is operator-gated): a request to the deployed
  service or a vendor would spend budget or need a key, and only the `ag` seams of §11.2 may do
  that. Production is covered by M4c.10, M4c.7 and GATE-G3; this ticket cites them.
- Never mutate canonical/production state; use tagged/throwaway fixtures and clean up
  shared-store records from a written list.
- CI minutes (§11.6): if the month's minutes run out, record "locally-green" and claim no CI result.
