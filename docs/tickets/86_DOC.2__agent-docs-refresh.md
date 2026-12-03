# DOC.2 — agent docs refresh

- **Sequence:** 86 of 86 (docs 2) · **Phase:** docs · **Kind:** docs
- **Tag:** docs
- **base_branch:** current checkout
- **Depends on:** DOC.1
- **Run:** `implement-spec spec=docs/tickets/86_DOC.2__agent-docs-refresh.md live_verification=false`
- **Gate status:** none
- **Live stage:** none
- **Production mutations:** none
- **Size budget:** ≤ 600 changed lines of agent docs · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 16k of 90k tokens.

## Goal
Converge episteme-search's agent-facing docs (the AGENTS.md hierarchy) onto the composed build,
including the "Build memory" section, so a fresh agent can start productive work cold.

## Load (read these — do not re-read others)
- `docs/tickets/00_MANIFEST.md`: this row, § Cross-cutting invariants, § Operating rules, § Phase gates & ownership notes. `docs/tickets/DEFERRALS.md` (first, every run).
- **Invoke `agent-docs`** (refresh mode) and follow it completely.
- The composed final tree; `docs/build/README.md` (the build-memory marker) so the
  "Build memory" section is generated where the marker is present.
- `docs/episteme-search-spec.md` §11.3 (repository layout, import and clock rules) — the source
  of the package map the hierarchy describes.

## In scope — deliverables
1. The AGENTS.md hierarchy refreshed against the composed build, including a "Build memory"
   section (where `docs/tickets`, `00_MANIFEST.md`, `DEFERRALS.md`, `BUILD_INDEX.md` and ADRs
   live; "read `DEFERRALS.md` first every run" as a Critical Gotcha; the append-only and
   stacked-PR rules), and the state after the build: the next round is planned with
   `decompose-spec mode=extend` from `docs/build/planning/` (REC.3's memo).

## Out of scope
- Human-facing docs (DOC.1 owns those). Architectural decisions (agent-docs documents what IS).
- Weakening a root `AGENTS.md` rule: the privacy rule (K13, `date -u`), the unlinked rule (K10),
  cite-don't-copy, the gates stopping the chain and the build-memory rules are kept, reworded at
  most. A research-phase rule the build made obsolete may be retired, named in the PR with why.

## Acceptance criteria
- [ ] `agent-docs`' freshness detector reports 0 critical issues after the run *(deterministic · layer: engineered)*
- [ ] the AGENTS.md "Build memory" section is present in a repo carrying the marker *(deterministic · layer: engineered)*
- [ ] the kept rules above are still present in the root `AGENTS.md` (reworded at most), and every retired rule is named in the PR with why *(deterministic · layer: engineered)*
- [ ] *(live-read)* The artifact this row writes cites the live state it describes: the CI read of every open PR in the stack (`ci-boundary.sh --stack --no-wait` output with its `read_at` — BM-CI-01); where the build has a production surface, a probe-run record (id, `date -u`, result, sha256) no older than 24 h at the commit. A statement about production state with no such citation is removed, not written. *(deterministic · layer: engineered)*
- [ ] verification green; every new behaviour has a test that fails if it is removed; requirement ids stamped in the PR; anything not automatically verifiable is a `DEFERRALS.md` row with its compensating control; ADRs written for every deviation and owned decision; `BUILD_INDEX.md` row and `LEDGER.md` advanced; operating clauses met — dates from the clock, PR checks read and recorded, AC layers stated, no living-record pins, protected records only appended, gate words verbatim, harness in the run-ledger header. *(agentic — the universal phase-gate AC)*

## Requirement IDs to satisfy and stamp in the PR
None of its own.

## Cross-cutting invariants
- Cited from `docs/tickets/00_MANIFEST.md § Cross-cutting invariants`. Most at stake: I-12 and
  I-3 (the import and clock rules an agent must follow are stated as the lints enforce them), K10,
  K13.

## Operating clauses
- Cited from `docs/tickets/00_MANIFEST.md § Operating rules`; the gap table has one row per clause.

## Notes
- The last tail row. After it lands and every gate is signed, `projectStatus: DONE` per
  BM-TAIL-03 — which also needs every chain row landed, so DONE waits for the skeleton M4c.8
  (runs within 30 days of opening, §11.11.3) when it has not landed by then.
