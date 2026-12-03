# CAP.1 — capstone gap analysis

- **Sequence:** 78 of 86 (capstone 1) · **Phase:** capstone · **Kind:** capstone
- **Tag:** capstone
- **base_branch:** current checkout
- **Depends on:** M4c.7 (the last runnable implement-spec ticket landed), GATE-G3 (its readout recorded). It does not wait for the skeleton M4c.8 (spec §11.10, Skeleton row).
- **Run:** `implement-spec spec=docs/tickets/78_CAP.1__capstone-gap-analysis.md gap_analysis=true live_verification=false`
- **Gate status:** none
- **Live stage:** none
- **Production mutations:** none
- **Size budget:** ≤ 150 changed lines excl. the two records it generates (`COVERAGE_MATRIX.csv`, `CAPSTONE_GAP_ANALYSIS.md`); no product code · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 10k of 90k tokens.

> **Independence is the point.** This is the one place the build is judged as a *whole*. Do
> the verdicts in a fresh context, from the composed final tree and the spec — **before**
> reading any per-ticket run ledger — so a per-ticket lens cannot hide a cross-cutting gap.

## Goal
Prove, or disprove with evidence, that the composed build of 57 runnable implement-spec
tickets (M0.1 to M4c.7 in chain order, with the seed's cuts and merge listed in the manifest's
Decomposition decisions; the skeleton M4c.8 apart) satisfies `docs/episteme-search-spec.md` as a whole: one verdict per requirement id, a
coverage matrix, and a seam hunt that a per-ticket gap analysis structurally cannot see.

## Load (read these — do not re-read others)
- `docs/episteme-search-spec.md`, read by Part: the id spine is `docs/spec_src/requirements.csv`
  (stage and disposition per id) and Appendix A; every Part's requirement table; §11.1 (stage
  exits, "Clauses that close later", landing), §11.2 (seams and the decisions that sit in an
  earlier seam), §11.10 (invariants I-1 to I-16, out of scope), §11.11, Appendix G (open
  measurements by resolving stage).
- `docs/tickets/00_MANIFEST.md` (the chain, the requirement-ID → ticket index, the invariants, § Phase gates & ownership notes).
- The composed final tree: `git diff <pinnedBaseSha>...<chainTip>` and the real final files
  (chain pull requests land on `main` oldest first while the build runs, §11.1; the tree is
  `main` plus any chain PR not yet landed).
- `docs/tickets/DEFERRALS.md` (what was consciously owed); `docs/build/readouts/GATE-G1.md` to
  `GATE-G3.md` (gate evidence for the `ag` ids). **Do not** read `docs/build/runs/*` until every
  verdict is recorded — that is the anti-bias rule.

## In scope — deliverables
1. `docs/build/COVERAGE_MATRIX.csv` — one row per requirement id the spec defines (every id of
   `requirements.csv`: the stage counts are §11.1's "One stage per id" table, void and `spec`
   ids included), columns EXACTLY:
   `id, level, spec_section, class, verdict, evidence, owning_tickets, tests, adrs, routing, note,
   required_domain, achieved_domain, owed_legs, accepted_scope` (the last four appended, never
   renamed). `verdict` ∈ BM-VERDICT-01: MET / MET-DIFFERENTLY(ADR-nnn|RISK-id) /
   MET-ENGINEERED(D-id;…) / PARTIAL / MISSING / AT-RISK-INTEGRATION / WAIVED(ADR-nnn) /
   N/A-RATIONALE, parameters `;`-separated; domains are BM-STATUS-01 layer words; `evidence` is
   never blank for MET or MET-DIFFERENTLY (a `path:line`, a test node id, a readout row, or an
   ADR id). `owning_tickets` follows the manifest index; for an id with a late-closing clause
   (§11.1) it also names the closing seam(s).
2. `docs/build/CAPSTONE_GAP_ANALYSIS.md` — method + commands; a roll-up by verdict, by family
   (A1 … F3) and by stage (M0 … M4c, spec, void); the **seam hunt** (inter-ticket seams of §11.2,
   the earlier-seam decisions it lists and whether each later seam reused them, dual-owned
   fields, cross-cutting requirements "subsumed by" something else, the §11.1 late clauses and
   whether each closing seam discharged its clause, any composed path never run green end to
   end); a per-invariant table I-1 to I-16 with evidence; an Appendix G table (each item resolved
   at its stage: result recorded where, or open); and the top gaps with the routing decision for
   each (fix in CAP.3 / accept as deviation / defer with a `DEFERRALS.md` row).

## Out of scope
- Closing the gaps (CAP.3 owns closure) and composed execution (CAP.2 owns it). Reconciliation
  backlog/spec/integration (REC.1–REC.3 own those). Running M4c.8 (its own chain row).
- Re-measuring any gated number: the `ag` ids are judged from GATE-G1 to GATE-G3 readouts and the
  recordings their seams committed; no vendor call (decomposition-prompt "Money").

## Acceptance criteria
- [ ] every requirement id matching `REQ-(A[1-3]|B[12]|C[1-6]|D[1-3]|E1|F[1-3])-[0-9]{2}` that the spec defines has exactly one matrix row with a verdict, and the row count equals `requirements.csv`'s *(deterministic · layer: engineered)*
- [ ] every MET / MET-DIFFERENTLY row cites concrete evidence (path:line / test / readout row / ADR) *(deterministic · layer: engineered)*
- [ ] every MET-DIFFERENTLY row names an existing ADR or RISK row that names the id *(deterministic · layer: engineered)*
- [ ] every MET-ENGINEERED row has non-empty `owed_legs`, each an OPEN/PARTIAL D-row that names the id *(deterministic · layer: engineered)*
- [ ] no MET row cites an OPEN/PARTIAL D-row, and `achieved_domain ≥ required_domain` for every MET row *(deterministic · layer: engineered)*
- [ ] every WAIVED row names an accepted ADR that quotes the operator verbatim and has a `## Revisit trigger` *(deterministic · layer: engineered)*
- [ ] every non-MET row has exactly one live home (a chain ticket — CAP.3 when routed to closure, M4c.8 for its own ids — or an OPEN D-row) *(deterministic · layer: engineered)*
- [ ] the seam hunt covers every §11.2 earlier-seam decision and every §11.1 late clause, and the invariant table covers I-1 to I-16 *(deterministic · layer: engineered)*
- [ ] the verdicts were recorded before any `docs/build/runs/*` was read (stated in the report) *(agentic · layer: engineered)*
- [ ] *(live-read)* The artifact this row writes cites the live state it describes: the CI read of every open PR in the stack (`ci-boundary.sh --stack --no-wait` output with its `read_at` — BM-CI-01); where the build has a production surface, a probe-run record (id, `date -u`, result, sha256) no older than 24 h at the commit. A statement about production state with no such citation is removed, not written. *(deterministic · layer: engineered)*
- [ ] verification green; every new behaviour has a test that fails if it is removed; requirement ids stamped in the PR; anything not automatically verifiable is a `DEFERRALS.md` row with its compensating control; ADRs written for every deviation and owned decision; `BUILD_INDEX.md` row and `LEDGER.md` advanced; operating clauses met — dates from the clock, PR checks read and recorded, AC layers stated, no living-record pins, protected records only appended, gate words verbatim, harness in the run-ledger header. *(agentic — the universal phase-gate AC)*

## Requirement IDs to satisfy and stamp in the PR
None of its own: §11.2 assigns every M0–M4c id to a seam and the `spec` ids are discharged by the
spec (§11 term table). The PR stamps no id; the matrix judges all of them.

## Cross-cutting invariants
- Cited from `docs/tickets/00_MANIFEST.md § Cross-cutting invariants` (I-1 to I-16, spec §11.10) —
  the matrix and the invariant table re-check each. Out-of-scope list: §11.10; a scheduled item
  from it found in the tree is a gap.

## Operating clauses
- Cited from `docs/tickets/00_MANIFEST.md § Operating rules`; the gap table has one row per clause.

## Notes
- This ticket owns `COVERAGE_MATRIX.csv`'s column set and applies the BM-VERDICT-01 vocabulary;
  CAP.2, CAP.3, REC.1 to REC.3 and M4c.8 consume them by name and never rename columns. A scoped
  operator acceptance never raises a verdict (`accepted_scope` set ⇒ verdict ≤ MET-ENGINEERED).
- **M4c.8 is open by design.** Until it runs (within 30 days of opening, §11.11.3), its three
  ids are reported open (§11.10, O1): verdict MISSING, live home the M4c.8 chain row, no D-row.
  The late clauses that close at M4c.8 (§11.1: the first month's record for REQ-C4-29 and
  REQ-D2-11) leave those two ids at most MET-ENGINEERED or PARTIAL with the same home. When M4c.8
  lands it updates those rows' verdicts, never the columns.
- **Void and `spec` ids.** A void id (`requirements.csv` disposition) is N/A-RATIONALE. A
  `spec`-stage id is judged on the artifact that discharges it (the spec, the marker files, the
  validator run), not on product code.
- **Run-time cut (headless).** The spec is about 10,500 lines and the matrix has one row per id.
  Work family by family, appending to the matrix and recording progress in the run ledger, so a
  compaction loses nothing; read-only subagents may judge families in parallel, the matrix is
  written single-threaded. If it still overflows, `orchestrate-build` may split this row by family
  at run time (inserts after 78), this ticket keeping the column set.
- Production statements here can only cite an operator-run `ops/vm/es-probe` record (Part 09
  §9.9 — the probe runs on the VM, by the operator) or a gate readout; no ticket runs the probe.
