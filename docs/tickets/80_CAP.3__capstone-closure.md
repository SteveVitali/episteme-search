# CAP.3 — capstone closure

- **Sequence:** 80 of 86 (capstone 3) · **Phase:** capstone · **Kind:** capstone
- **Tag:** capstone
- **base_branch:** current checkout
- **Depends on:** CAP.2
- **Run:** `implement-spec spec=docs/tickets/80_CAP.3__capstone-closure.md`
- **Gate status:** none
- **Live stage:** offline-only
- **Production mutations:** none
- **Size budget:** ≤ 800 changed lines excl. generated/fixtures; each closure a small scoped change — over budget → split via `decompose-spec mode=extend` first · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 20k of 90k tokens.

## Goal
Close the real gaps CAP.1/CAP.2 routed to closure, consciously accept the sound deviations,
and produce the list the operator signs at `GATE-ACCEPT`, headlined with two honest sums.

## Load (read these — do not re-read others)
- `docs/tickets/00_MANIFEST.md`: this row, § Cross-cutting invariants, § Operating rules, § Phase gates & ownership notes. `docs/tickets/DEFERRALS.md` (first, every run).
- `docs/build/CAPSTONE_GAP_ANALYSIS.md`, `docs/build/COVERAGE_MATRIX.csv`,
  `docs/build/COMPOSED_E2E_REPORT.md` (the routed gaps and deviations).
- `docs/tickets/DEFERRALS.md` (rows to close or add).
- `docs/episteme-search-spec.md` for the sections the closures touch, plus §11.7 (migration
  ownership) when a closure needs a schema change, and Appendix B (decision register) for any
  deviation that touches an operator ruling.

## In scope — deliverables
1. Close each routed gap on the branch `<user>/episteme-search-capstone` (forked from the chain
   tip) — CODE gaps fixed + tested; VERIFICATION gaps run offline — each a small scoped change.
   A gap whose closure needs a vendor call, operator time or the deployed host is not closed
   here: it becomes an OPEN D-row (owner, trigger, the claim withheld) and its verdict stays
   below MET.
2. Consciously accept each sound deviation with its reasoning, and write an ADR for every
   MET-DIFFERENTLY verdict and every SHOULD-level deviation.
3. `docs/build/CAPSTONE_CLOSURE.md`, headlined with two sums recomputed from the matrix:
   - *engineering closed* = MET + MET-DIFFERENTLY + MET-ENGINEERED;
   - *requirement satisfied* = MET + MET-DIFFERENTLY.
   MET-ENGINEERED is never counted as MET. The list for the operator's signature has three parts:
   (a) accepted deviations (MET-DIFFERENTLY + ADR; each row: id, what deviates, why it is sound,
   the compensating control); (b) scoped-out owed legs (MET-ENGINEERED + D-rows with owner and
   trigger); (c) waivers requested (each needs an ADR quoting the operator). The headline also
   states the highest layer (BM-STATUS-01) the build reached, and lists apart, outside the
   signature list, the ids open by schedule with their live home (M4c.8's, §11.10). Update the
   matrix verdicts as rows close.

## Out of scope
- The gap analysis (CAP.1) and composed run (CAP.2). Reconciliation backlog/spec/integration
  (REC.1–REC.3). Signing the deviations (the operator does that at `GATE-ACCEPT`).
- Merging, deploying or starting `deploy.yml` (Q-77): a closure reaches production only when the
  operator lands the PR and deploys. Amending the spec (REC.2 proposes; the operator ticks).
- Any item on the out-of-scope list of §11.10, even when a gap points at it: such a gap is an
  accepted deviation or a waiver request, never a build.

## Acceptance criteria
- [ ] every gap CAP.1/CAP.2 routed to closure is closed or moved to an ACCEPTED/DEFERRALS row with reason *(deterministic · layer: engineered)*
- [ ] `CAPSTONE_CLOSURE.md` carries the three-part list for signature, and its two sums and highest layer recompute from the matrix *(deterministic · layer: engineered)*
- [ ] no MET-ENGINEERED row is counted as MET anywhere in the headline *(deterministic · layer: engineered)*
- [ ] an ADR exists for every MET-DIFFERENTLY verdict and every SHOULD-level deviation *(deterministic · layer: engineered)*
- [ ] every closure that changed code has a test that fails without it, and a schema change is a new additive, linted migration with the next free number (§11.7) *(deterministic · layer: fixture-verified)*
- [ ] *(live-read)* The artifact this row writes cites the live state it describes: the CI read of every open PR in the stack (`ci-boundary.sh --stack --no-wait` output with its `read_at` — BM-CI-01); where the build has a production surface, a probe-run record (id, `date -u`, result, sha256) no older than 24 h at the commit. A statement about production state with no such citation is removed, not written. *(deterministic · layer: engineered)*
- [ ] verification green; every new behaviour has a test that fails if it is removed; requirement ids stamped in the PR; anything not automatically verifiable is a `DEFERRALS.md` row with its compensating control; ADRs written for every deviation and owned decision; `BUILD_INDEX.md` row and `LEDGER.md` advanced; operating clauses met — dates from the clock, PR checks read and recorded, AC layers stated, no living-record pins, protected records only appended, gate words verbatim, harness in the run-ledger header. *(agentic — the universal phase-gate AC)*

## Requirement IDs to satisfy and stamp in the PR
None of its own. The PR body names the ids whose verdict this ticket moves (to MET or otherwise),
by reference to the matrix; the owning seam stays the one the manifest index names.

## Cross-cutting invariants
- Cited from `docs/tickets/00_MANIFEST.md § Cross-cutting invariants`. Every closure re-checks
  I-1 to I-16; I-7 (migrations additive and linted) and I-11 (additive wire shapes) bind any
  closure that touches the schema or the API.

## Operating clauses
- Cited from `docs/tickets/00_MANIFEST.md § Operating rules`; the gap table has one row per clause.

## Notes
- This ticket owns `CAPSTONE_CLOSURE.md` and the list for signature. `GATE-ACCEPT` is the next
  chain row; do not mark the build DONE here.
- A closure reuses the decision its owning seam made (§11.2: the earlier seam owns it; the
  manifest's `## Phase gates & ownership notes` names them). A closure that would change such a
  decision is an ADR and a deviation row, not a silent edit.
- **Run-time cut.** The closure set is unknown until CAP.1/CAP.2 run. If the routed closures
  exceed the size budget, insert scoped closure rows (`80a_…`) by `decompose-spec mode=extend`
  before starting; this ticket then keeps only the closure record and the list.
- CI minutes (§11.6): if the month's minutes run out, record "locally-green" and claim no CI result.
