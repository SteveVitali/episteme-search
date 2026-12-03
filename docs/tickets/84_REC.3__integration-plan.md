# REC.3 — integration plan

- **Sequence:** 84 of 86 (reconcile 3) · **Phase:** reconcile · **Kind:** reconcile
- **Tag:** reconcile
- **base_branch:** current checkout
- **Depends on:** REC.2
- **Run:** `implement-spec spec=docs/tickets/84_REC.3__integration-plan.md live_verification=false`
- **Gate status:** none
- **Live stage:** none (reads GitHub check state and Episteme-r2 read-only; no production read)
- **Production mutations:** none
- **Size budget:** ≤ 200 changed lines excl. the records it generates (`INTEGRATION_PLAN.md`, the release-notes draft, the planning memo) · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 13k of 90k tokens.

> **Tail line (spec §11.10, required by `tail=full`):** "REC.1 reads live state (the deployed
> service's alerts, uptime check, last restore drill and budget configuration), because the chain
> ends in a public deploy. REC.2 reads committed state only. REC.3 reads Episteme-r2 at a pinned
> commit for E-1 to E-7."

## Goal
Give the operator a copy-pasteable plan to land what remains of the chain and release it: the PR
graph, a read-only merge dry-run, strategies, rollback, post-merge verification, the state of the
Episteme items E-1 to E-7 at a pinned Episteme-r2 commit, and the seed of the next round.

## Load (read these — do not re-read others)
- `docs/tickets/00_MANIFEST.md`: this row, § Cross-cutting invariants, § Operating rules, § Phase gates & ownership notes. `docs/tickets/DEFERRALS.md` (first, every run).
- **Invoke `reconcile-build mode=integration`** and follow it completely.
- `docs/build/BUILD_INDEX.md` (the PR graph and bases), `docs/build/LEDGER.md` (`mergePolicy`,
  `chainTip`, `pinnedBaseSha`), `docs/build/BACKLOG.csv` (what lands later),
  `docs/build/SPEC_RECONCILIATION_PLAN.md` (amendments applied or pending).
- `docs/episteme-search-spec.md` §11.1 (landing on `main`), §11.6 (`deploy` and `images` jobs),
  §11.12 (Episteme switch-on), Part 03 §3.12 (E-1 to E-5), Part 08 §8.13 (E-6, E-7), Part 01
  §1.15 (merge alignment), Part 09 §9.9 (deploy, rollback, probe).

## In scope — deliverables
1. `docs/build/INTEGRATION_PLAN.md` — the PR graph with each PR's current check state
   (`merge-dryrun.sh --ci`: pass / fail with the check and first failing line / pending / none,
   and the `date -u` of the read); the external state (`main`'s head, chain PRs already landed
   on `main` under §11.1 and PRs merged since the chain began — who, when —, open PRs that are not
   chain rows, whether the chain descends from `main`); a **read-only** merge dry-run of the PRs
   still open (never merges); merge strategies; a copy-pasteable operator procedure in which a
   step that merges a red PR says so, followed by the operator's `deploy.yml` dispatch for the
   tail's code changes (Q-77); rollback (the `rollback` action of §11.6 and Part 09 §9.9);
   post-merge verification (the operator's probe where Part 09 §9.9 calls for it, `nightly`).
2. An **Episteme section** in the same file: Episteme-r2 read at one pinned commit (full sha and
   `date -u` recorded; compared with the commit §11.12 cites), a row per item E-1 to E-7 —
   present / absent / partial, with the path at that sha as evidence and the section of this
   spec that defines it — and whether §11.12's precondition for planning the merge (the full
   diff of Part 01 §1.15's name catalogs against Episteme-r2) has been done.
3. A release-notes draft derived from `BUILD_INDEX.md`.
4. `docs/build/planning/<date -u +%F>_decision-memo.md` (skeleton) seeding the next
   `decompose-spec mode=extend` round: the Episteme round of §11.12 (its first items from the
   Episteme section), the graduation candidates in the backlog (§11.11), and M4c.8 if it has not
   landed.

## Out of scope
- Actually merging (the operator does that), starting `deploy.yml`, and fixing CI (reading it is
  in scope — the *(live-read)* AC). The backlog (REC.1) and spec reconciliation (REC.2).
- Any write to Episteme-r2 (no branch, PR, issue or comment), and building adapter 2 or enabling
  `sources.episteme.enabled` (§11.10 out of scope; §11.12).

## Acceptance criteria
- [ ] `INTEGRATION_PLAN.md` shows the PR graph with every PR's check state and the date of the read, the external state, and a read-only merge dry-run that performs no merge *(deterministic · layer: engineered)*
- [ ] the Episteme section names one pinned Episteme-r2 sha with its read date, and has exactly one row per item E-1 to E-7 with evidence at that sha *(deterministic · layer: engineered)*
- [ ] a release-notes draft and a `planning/<date -u +%F>_decision-memo.md` seed exist *(deterministic · layer: engineered)*
- [ ] *(live-read)* The artifact this row writes cites the live state it describes: the CI read of every open PR in the stack (`ci-boundary.sh --stack --no-wait` output with its `read_at` — BM-CI-01); where the build has a production surface, a probe-run record (id, `date -u`, result, sha256) no older than 24 h at the commit. A statement about production state with no such citation is removed, not written. *(deterministic · layer: engineered)*
- [ ] verification green; every new behaviour has a test that fails if it is removed; requirement ids stamped in the PR; anything not automatically verifiable is a `DEFERRALS.md` row with its compensating control; ADRs written for every deviation and owned decision; `BUILD_INDEX.md` row and `LEDGER.md` advanced; operating clauses met — dates from the clock, PR checks read and recorded, AC layers stated, no living-record pins, protected records only appended, gate words verbatim, harness in the run-ledger header. *(agentic — the universal phase-gate AC)*

## Requirement IDs to satisfy and stamp in the PR
None of its own.

## Cross-cutting invariants
- Cited from `docs/tickets/00_MANIFEST.md § Cross-cutting invariants`. The dry-run is read-only;
  it never merges. K10 binds the memo and the release notes. K13 binds the external state:
  "who" merged is recorded by role (the operator, the operator's merge tool, another account),
  never by a person's name or handle.

## Operating clauses
- Cited from `docs/tickets/00_MANIFEST.md § Operating rules`; the gap table has one row per clause.

## Notes
- This ticket owns `INTEGRATION_PLAN.md` and seeds the next round's `planning/` memo.
- If Episteme-r2 cannot be read, the Episteme section records the blocker and what would close it,
  and states no item's status; it never reuses §11.12's older finding as a current read.
