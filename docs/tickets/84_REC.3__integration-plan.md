# REC.3 — integration plan

- **Sequence:** 84 of 86 (reconcile 3) · **Phase:** reconcile · **Kind:** reconcile
- **Tag:** reconcile
- **base_branch:** current checkout
- **Depends on:** REC.2
- **Run:** `implement-spec spec=docs/tickets/84_REC.3__integration-plan.md live_verification=false`
- **Gate status:** none
- **Live stage:** none (reads GitHub check state read-only; no production read)
- **Production mutations:** none
- **Size budget:** ≤ 200 changed lines excl. the records it generates (`INTEGRATION_PLAN.md`, the release-notes draft, the planning memo) · Ceiling (manifest § Decomposition decisions, "Phase-4 adversarial review"): within it, working set ≈ 12k of 90k tokens (no other repository to read).

> **Tail line (spec §11.10 as amended by Q-114, required by `tail=full`):** "REC.1 reads live
> state (the deployed service's alerts, uptime check, last restore drill and budget
> configuration), because the chain ends in a public deploy. REC.2 reads committed state only.
> REC.3 reads committed state and the check state of the chain's pull requests."

## Goal
Give the operator a copy-pasteable plan to land what remains of the chain and release it: the PR
graph, a read-only merge dry-run, strategies, rollback, post-merge verification, a release-notes
draft, and the seed of the next round, aimed at the bounded public run on CC-NEWS.

## Load (read these — do not re-read others)
- `docs/tickets/00_MANIFEST.md`: this row, § Cross-cutting invariants, § Operating rules, § Phase gates & ownership notes. `docs/tickets/DEFERRALS.md` (first, every run).
- **Invoke `reconcile-build mode=integration`** and follow it completely.
- `docs/build/BUILD_INDEX.md` (the PR graph and bases), `docs/build/LEDGER.md` (`mergePolicy`,
  `chainTip`, `pinnedBaseSha`), `docs/build/BACKLOG.csv` (what lands later),
  `docs/build/SPEC_RECONCILIATION_PLAN.md` (amendments applied or pending).
- `docs/episteme-search-spec.md` §11.1 (landing on `main`), §11.6 (`deploy` and `images` jobs),
  §11.11 (graduation triggers, switches and the first-month fold), Part 09 §9.9 (deploy,
  rollback, probe).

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
2. A short **Episteme note** in the same file holding exactly this wording and nothing else
   about the other repository: "§11.12's Episteme switch-on and adapter 2 are withdrawn by
   operator ruling 2026-12-30. episteme-search continues on CC-NEWS. Episteme rebuilds retrieval
   independently." (spec Q-114).
3. A release-notes draft derived from `BUILD_INDEX.md`.
4. `docs/build/planning/<date -u +%F>_decision-memo.md` (skeleton) seeding the next
   `decompose-spec mode=extend` round, in three parts:
   - (a) **The bounded public run** on CC-NEWS: a 60 to 90 day measurement window from the
     public opening (proposed in the planning hand-off, not yet a ruling: the memo asks the operator to confirm it; quoted in `docs/build/LEDGER.md`'s
     PHASE LOG entry of 2026-12-30 on REC.3); the questions real usage must answer,
     each with the metric or record that answers it, drawn from §11.11.1's triggers, §11.11.3's
     items and the backlog's open measurement rows; and the legal and sign-in items still open,
     each by its id and status at the run's read (the HUMAN markers not ticked, among them H13;
     REQ-B2-23 waived by Q-112; the open `DEFERRALS.md` rows on the legal texts, `es-legal` and
     the GitHub sign-in deploy).
   - (b) **One pointer**, one sentence and no more: graph and entity experiments run in a
     separate private sandbox repository on the frozen evaluation snapshot (confirmed by the operator, GATE DECISIONS 2026-12-30T09:27:24Z; wording in
     the same PHASE LOG entry). No name, path, link, commit, design or status of it.
   - (c) The graduation candidates of §11.11 in the backlog, and M4c.8 if it has not landed.
   Its lessons-learned links point only at public measurement records committed in this repo at
   the run's commit: the evaluation reports `eval/reports/*.md` and the gate and exit readouts
   `docs/build/readouts/GATE-*.md` and `docs/build/readouts/*-EXIT.md`. No lessons-learned link
   goes anywhere else; part (a) may cite this repo's backlog, deferrals and spec by path.

## Out of scope
- Actually merging (the operator does that), starting `deploy.yml`, and fixing CI (reading it is
  in scope — the *(live-read)* AC). The backlog (REC.1) and spec reconciliation (REC.2).
- Any read of, write to or detail about another repository beyond deliverable 2's wording and
  deliverable 4 (b)'s one sentence; building adapter 2 or enabling `sources.episteme.enabled`
  (§11.10 out of scope; §11.12, withdrawn by Q-114).

## Acceptance criteria
- [ ] `INTEGRATION_PLAN.md` shows the PR graph with every PR's check state and the date of the read, the external state, and a read-only merge dry-run that performs no merge *(deterministic · layer: engineered)*
- [ ] `INTEGRATION_PLAN.md`'s Episteme note is deliverable 2's wording verbatim and nothing more; deliverable 4 (b) is one sentence; beyond those two, neither file says anything about another repository (no name, path, commit, link, design or status) *(deterministic · layer: engineered)*
- [ ] a release-notes draft and a `planning/<date -u +%F>_decision-memo.md` seed exist; the memo has parts (a) to (c), and every lessons-learned link resolves to a committed `eval/reports/*.md`, `docs/build/readouts/GATE-*.md` or `docs/build/readouts/*-EXIT.md` *(deterministic · layer: engineered)*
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
- The memo is a skeleton: headings, the sources each part reads and their ids. It decides
  nothing; the next round's `decompose-spec mode=extend` and the operator do.

> Amended 2026-12-30: before it ran, per `00_MANIFEST.md` § Spec amendments applied, the 2026-12-30 Q-114 entry
> (spec v1.12; ADR-091), on GATE DECISIONS 2026-12-30T09:27:24Z (OPEN FINDINGS 2026-12-30, REC.3). Deliverables 1
> and 3 are unchanged; the Goal and the Size budget's working set follow. Deliverable 2's section on E-1 to E-7 at a pinned commit became the short note; the Live stage,
> the Load list (§11.12, Part 03 §3.12, Part 08 §8.13, Part 01 §1.15 out; §11.11 in), its acceptance clause, the
> Notes and the out-of-scope lines lost the read of the other repository; the tail line quotes §11.10 as amended;
> deliverable 4 is aimed at the bounded public run, one sandbox pointer and §11.11's candidates.
