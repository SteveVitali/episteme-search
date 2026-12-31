# REC.1 — backlog and operational readiness

- **Sequence:** 82 of 86 (reconcile 1) · **Phase:** reconcile · **Kind:** reconcile
- **Tag:** reconcile
- **base_branch:** current checkout
- **Depends on:** GATE-ACCEPT
- **Run:** `implement-spec spec=docs/tickets/82_REC.1__backlog-and-readiness.md live_verification=false`
- **Gate status:** none
- **Live stage:** operator-gated: $0 — read-only reads of the deployed service (alert policies, uptime check, last restore-drill record, budget configuration), under the operator's login or from reads the operator exports; no write, no billed call
- **Production mutations:** none
- **Size budget:** ≤ 200 changed lines excl. the records it generates (`BACKLOG.csv`, `BACKLOG.md`, `OPERATIONAL_READINESS.md`) · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 11k of 90k tokens.

> **Tail line (spec §11.10, required by `tail=full`):** "REC.1 reads live state (the deployed
> service's alerts, uptime check, last restore drill and budget configuration), because the chain
> ends in a public deploy. REC.2 reads committed state only. REC.3 reads Episteme-r2 at a pinned
> commit for E-1 to E-7."

## Goal
Turn everything the build left owed into one deduplicated backlog and an operational-readiness
picture of the deployed service, so nothing owed is lost and the path from launch to steady
operation is explicit.

## Load (read these — do not re-read others)
- `docs/tickets/00_MANIFEST.md`: this row, § Cross-cutting invariants, § Operating rules, § Phase gates & ownership notes. `docs/tickets/DEFERRALS.md` (first, every run).
- **Invoke `reconcile-build mode=backlog`** and follow it completely.
- `docs/build/COVERAGE_MATRIX.csv` (non-MET rows), `docs/build/CAPSTONE_CLOSURE.md` (the two
  sums), `docs/build/readouts/GATE-ACCEPT.md`, `docs/tickets/DEFERRALS.md` (OPEN/PARTIAL),
  `docs/build/LEDGER.md § OPEN FINDINGS`, every ADR `## Revisit trigger`.
- The spec-mandated registers with deferred rows: `docs/episteme-search-spec.md` Appendix G (open
  measurements; the rows resolved after launch), §11.11 (graduation triggers and switches; their
  current values in GATE-G3's readout, row 13), §11.11.3 (the first-month fold).
- For readiness: §11.13 (runbook and checklist placement) and the files it names
  (`ops/runbook/`, `ops/launch-checklist.md`); Part 09 §9.2 (spend-cap layers), §9.10
  (snapshots, drills), §9.11 (uptime, alerts); Part 10 §10.5 (budgets).

## In scope — deliverables
1. `docs/build/BACKLOG.csv` — columns `bl_id, title, type, sources, req_ids, package, blocks,
   landing, gate, size, status`; every OPEN/PARTIAL deferral, every ADR revisit trigger, every
   OPEN FINDINGS entry, every deferred register row (Appendix G after launch, §11.11 triggers and
   switches, §11.11.3 items), and every PARTIAL / MISSING / AT-RISK-INTEGRATION matrix row appears
   in exactly one `sources` cell (MET-ENGINEERED rows are homed through their owed-leg D-rows,
   WAIVED through their ADR; MET-DIFFERENTLY is not a source), in a row that is not `closed` while
   the source is owed. M4c.8's ids and items are homed on the M4c.8 chain row.
2. `docs/build/BACKLOG.md` — grouped by `landing`, then the REC sweeps: a dated revisit-trigger
   sweep (every ADR: quiet / fired-unanswered / fired-answered / superseded / dormant, with
   `date -u`), and the two sums recomputed from the matrix beside CAP.3's headline. The project
   keeps no risk register, so no `## Round <n> review` section is written (stated, not omitted).
3. `docs/build/OPERATIONAL_READINESS.md` — capability × {code, infra, human (owner, date), highest
   layer reached, proof}; capabilities include each runbook RB-1 to RB-13 and RB-C6-1, the launch
   checklist's blocking items, the alert set and uptime check, the spend-cap layers and budgets,
   snapshots and the last restore drill; a critical path with `ticket:` and `proof:` on every step;
   no TBD, and no production claim without a probe-run or `ci-boundary` citation no older than 24 h.
   Each live value (alert policies and their channel, the uptime check's state, the date and
   result of the last restore drill, the configured budgets against GATE-G3 row 10) carries its
   source, `date -u` of the read and sha256 of the captured output.
4. `check-backlog.sh` (reconcile-build) exits 0: complete, non-duplicating, live homes, verdicts
   consistent with DEFERRALS, sums equal to CAP.3's headline.

## Out of scope
- Spec reconciliation (REC.2) and the integration plan (REC.3). Implementing backlog items.
- Any write to the deployed service or its project: no alert, budget, schedule or instance change
  (BM-PROD-01); a gap found is a backlog row, and its fix is an operator act or a later ticket.

## Acceptance criteria
- [ ] every owed source (BM-VERDICT-01 gather rules) appears in exactly one BACKLOG source cell, in a live home, and `check-backlog.sh` exits 0 *(deterministic · layer: engineered)*
- [ ] `BACKLOG.md` carries the dated revisit-trigger sweep (one state per ADR) and the two sums *(deterministic · layer: engineered)*
- [ ] `OPERATIONAL_READINESS.md` critical path has `ticket:` + `proof:` on every step and no TBD *(deterministic · layer: engineered)*
- [ ] each of the four live reads named in the tail line is cited with source, `date -u` and sha256, or is absent from the artifact and recorded as an OPEN D-row (owner: operator, trigger, the claim withheld) *(deterministic · layer: live-executed)*
- [ ] *(live-read)* The artifact this row writes cites the live state it describes: the CI read of every open PR in the stack (`ci-boundary.sh --stack --no-wait` output with its `read_at` — BM-CI-01); where the build has a production surface, a probe-run record (id, `date -u`, result, sha256) no older than 24 h at the commit. A statement about production state with no such citation is removed, not written. *(deterministic · layer: live-executed)*
- [ ] verification green; every new behaviour has a test that fails if it is removed; requirement ids stamped in the PR; anything not automatically verifiable is a `DEFERRALS.md` row with its compensating control; ADRs written for every deviation and owned decision; `BUILD_INDEX.md` row and `LEDGER.md` advanced; operating clauses met — dates from the clock, PR checks read and recorded, AC layers stated, no living-record pins, protected records only appended, gate words verbatim, harness in the run-ledger header. *(agentic — the universal phase-gate AC)*

## Requirement IDs to satisfy and stamp in the PR
None of its own; `req_ids` cells of the backlog name the ids each item owes.

## Cross-cutting invariants
- Cited from `docs/tickets/00_MANIFEST.md § Cross-cutting invariants`. Most at stake: I-1 and
  I-9 (a captured log or alert read carries no body or query text — capture metadata only), I-8
  (no secret in a captured read or in the repository).

## Operating clauses
- Cited from `docs/tickets/00_MANIFEST.md § Operating rules`; the gap table has one row per clause.

## Notes
- This ticket owns `BACKLOG.csv`'s column set and `OPERATIONAL_READINESS.md`. Each source appears
  in exactly one item. REC.3 and the next round's planning read the backlog by these columns.
- **Why live state:** the chain ends in a public deploy (H18, GATE-G3), so readiness described
  from committed files alone would claim what the host may not hold. The worker holds no
  production credential (I-8); a read it cannot make is the operator's, recorded verbatim with
  its date, or the statement is left out.

> Amended 2026-12-30: per `00_MANIFEST.md` § Spec amendments applied, the 2026-12-30 Q-114 entry (spec v1.12;
> ADR-091). The tail line quoted at the top reads as §11.10 now does: its last sentence is "REC.3 reads committed state
> and the check state of the chain's pull requests." REC.3 no longer reads E-1 to E-7, which are withdrawn with §11.12.
> Nothing else in this ticket changes.
