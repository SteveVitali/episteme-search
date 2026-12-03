# DOC.1 — repo docs refresh

- **Sequence:** 85 of 86 (docs 1) · **Phase:** docs · **Kind:** docs
- **Tag:** docs
- **base_branch:** current checkout
- **Depends on:** REC.3
- **Run:** `implement-spec spec=docs/tickets/85_DOC.1__repo-docs-refresh.md live_verification=false`
- **Gate status:** none
- **Live stage:** none
- **Production mutations:** none
- **Size budget:** ≤ 1,000 changed lines of documentation; served docs change only through their source and generator · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 26k of 90k tokens.

## Goal
Converge episteme-search's human-facing docs onto what the composed build actually does, so a
reader following the README, guides and examples gets a correct result.

## Load (read these — do not re-read others)
- `docs/tickets/00_MANIFEST.md`: this row, § Cross-cutting invariants, § Operating rules, § Phase gates & ownership notes. `docs/tickets/DEFERRALS.md` (first, every run).
- **Invoke `refresh-repo-docs`** and follow it completely, honoring `docs/README.md`'s mode
  table (`generated` → fix source/regenerate; `frozen`/`historical`/`append-only` →
  report-only; `docs/tickets/` and `docs/build/` default to historical).
- `docs/build/BUILD_INDEX.md` and `docs/build/COVERAGE_MATRIX.csv` for what shipped;
  `docs/build/INTEGRATION_PLAN.md` for what is released and what is still to land.
- `docs/episteme-search-spec.md` §11.6 (which `docs/` paths are build inputs) and §11.5.1 (the
  committed OpenAPI documents are the wire contract).

## In scope — deliverables
1. README(s), `docs/` (living), the repository's CHANGELOG, guides, examples corrected against
   the composed build — stale fixed, cruft removed, gaps filled, every claim verified against
   the code. The root README's status line is among the known stale claims (it predates the build).
2. `docs/README.md`'s mode table extended with any living or generated docs the build added.

## Out of scope
- Agent-facing docs (`AGENTS.md` / `CLAUDE.md`) — DOC.2 owns those. Historical/frozen build
  memory, the spec and `docs/spec_src/`, the research ledger, `docs/research/` and `docs/design/`
  are report-only, never rewritten.
- `docs/api/openapi-<version>.json` and other generated docs: never hand-edited; a wrong
  generated doc is fixed at its source and regenerated, and a wire-shape change is not a docs fix.
- The rendered Terms, Acceptable Use and Privacy texts (the operator approved them under H14), the
  product's public changelog entries and notices (M4b.3's surfaces; the opening entry is the
  operator's, §11.9), and the coverage page's data: report-only here.
- Starting `deploy.yml`: served docs reach production only on the operator's deploy (Q-77).

## Acceptance criteria
- [ ] `refresh-repo-docs`' detector reports no broken references after the run *(deterministic · layer: engineered)*
- [ ] every changed claim is verified against the current code (no fabricated content) *(agentic · layer: engineered)*
- [ ] the docs build from the OpenAPI document stays green, and no generated or historical file is hand-edited *(deterministic · layer: engineered)*
- [ ] *(live-read)* The artifact this row writes cites the live state it describes: the CI read of every open PR in the stack (`ci-boundary.sh --stack --no-wait` output with its `read_at` — BM-CI-01); where the build has a production surface, a probe-run record (id, `date -u`, result, sha256) no older than 24 h at the commit. A statement about production state with no such citation is removed, not written. *(deterministic · layer: engineered)*
- [ ] verification green; every new behaviour has a test that fails if it is removed; requirement ids stamped in the PR; anything not automatically verifiable is a `DEFERRALS.md` row with its compensating control; ADRs written for every deviation and owned decision; `BUILD_INDEX.md` row and `LEDGER.md` advanced; operating clauses met — dates from the clock, PR checks read and recorded, AC layers stated, no living-record pins, protected records only appended, gate words verbatim, harness in the run-ledger header. *(agentic — the universal phase-gate AC)*

## Requirement IDs to satisfy and stamp in the PR
None of its own (the product-docs ids belong to M4b.3, §11.2).

## Cross-cutting invariants
- Cited from `docs/tickets/00_MANIFEST.md § Cross-cutting invariants`. Never hand-edit a
  generated doc; fix its source and regenerate. Most at stake: I-1 and I-6 (an example shows no
  article text: synthetic fixtures and reserved domains only), I-8 (no key, even a sample that
  parses as one), and K10, K13.

## Operating clauses
- Cited from `docs/tickets/00_MANIFEST.md § Operating rules`; the gap table has one row per clause.

## Notes
- Runs after reconciliation so the docs describe the reconciled build, not a mid-flight state.
- A change under `docs/api/`, `docs/site/` or the other build-input paths of §11.6 runs `test`;
  a docs-only change skips it.
