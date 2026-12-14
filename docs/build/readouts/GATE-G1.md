# GATE-G1 readout
Status: PENDING

> An operator or authorized human record supplies the decision; an agent must not sign or assume silence is
> approval.

Marker: `docs/tickets/31_GATE-G1__search-quality-after-m1.md` (chain row 31). Drafted by the orchestrator at the
marker row (orchestrate-build §2.1, BM-GATE-03) from the evidence the marker names: M1.9 after its last pass, M1.10,
M1.11, the HUMAN rows H3, H4, H5 and H20, and the M1 exit report with its canary coverage.

## Criterion (verbatim)
Spec §11.9, opening paragraph (as quoted in the marker):

(E1 12.) Each gate is a marker file that stops the chain. It quotes its table below verbatim. The thresholds are
approved by the operator at ratification (Q-58, Q-94), as Q-80, Q-87 and Q-88 restate them, and are fixed before the gated
work. The readout, in `docs/build/readouts/`, gives each row's value and its source. Only the operator disposes of it,
in the operator's own words: passed, skipped by the operator, or not passable with what would pass it. If the last run
that the evaluation budget can pay for fails a row, the gate is not passed and the operator decides (Q-80). A gate does
not pass while an open deferral is scoped to its stages: M0 and M1 for GATE-G1, M2 and M3 for GATE-G2, M4a, M4b and
M4c for GATE-G3 (Q-98). The measurement methods are the cited sections'; label figures
are model-labelled, not human-validated.

**GATE-G1, after M1**

| # | Criterion | Threshold | Method |
|---|---|---|---|
| 1 | ρ on GS-T + GS-K with real vectors, on S1 | ≥ 0.97 at a C of the rescoring ladder; below it at the ladder's end the gate is not passable and the operator decides (Q-88) | Part 10 §10.9; Part 05 §5.3 |
| 2 | Known-item MRR@10 | ≥ 0.80 | Part 10 §10.9 |
| 3 | Luna against the Opus reference | binary κ ≥ 0.60 with a 90% lower bound ≥ 0.45; quadratic-weighted κ ≥ 0.65; mean grade bias within ±0.25; repeat agreement ≥ 0.90 | Part 10 §10.8 |
| 4 | If row 3 fails | Opus labels the gate-deciding unions; Luna labels no gate input | Part 10 §10.8 |
| 5 | Opus retest κ | ≥ 0.70, and Luna's κ at most 0.10 below it; a retest below 0.70 voids the reference and the operator is asked | Part 10 §10.8 |
| 6 | Two `eval-replay` passes | identical ranked ids | Part 10 §10.12 |
| 7 | Canary suite at M1 exit | green, full coverage | §11.5 |

## Evidence (per item: source, `date -u` of the read, layer reached)
Read 2026-12-12T22:40Z to 22:42Z (clock reads 22:40:37Z, 22:41:41Z) on the build machine, from the tree at `build/m1.10-eval-replay-ci-gate` @ 49577bd
and from GitHub (`gh`). Every label figure is model-labelled, not human-validated.

- Row 1 (ρ) — `eval/reports/m1.9-search-gates.md` § "rho" (M1.9 pass 6, PR #33, on `main` @ 94971cb): ρ 0.9915 at
  C = 200, "≥ 0.97: yes"; GS-K at C = 200 ρ 0.9833 over 320 queries; GS-T at C = 200 ρ 1.0079 over 211 queries, read
  on Opus's labels of the gate-deciding unions only. Shipped C: 200 (the ladder's first rung). — read
  2026-12-12T22:40Z — layer: live-executed (S1, real vectors).
- Row 2 (known-item MRR@10) — `eval/reports/m1.9-search-gates.md` § "Known items": "Headline MRR@10 0.8450 against
  0.8: passes" (`production` run, 320 GS-K queries; all GS-K dev and test 0.8034). GS-K's labels are by construction
  (`construction:anchor-syndication`, Q-105). — read 2026-12-12T22:40Z — layer: live-executed.
- Row 3 (Luna against Opus) — `eval/reports/m1.9-calibration.md` (M1.9 pass 4, PR #31): binary κ 0.901 (≥ 0.6: yes);
  90% query-cluster bootstrap lower bound 0.855 (≥ 0.45: yes); quadratic-weighted κ 0.897 (≥ 0.65: yes); mean grade
  bias −0.070 (within ±0.25: yes); repeat agreement 0.817 (≥ 0.9: **no**); "**Verdict: Luna fails.**" Reference: 714
  pairs over 40 GS-T queries; Luna's repeat 714 pairs; bootstrap 10,000 resamples, seed 20261210. ADR-036. — read
  2026-12-12T22:40Z — layer: live-executed.
- Row 4 (if row 3 fails) — the same calibration report: "The fallback (Opus labels the gate-deciding unions,
  REQ-F3-11) was taken." `eval/reports/m1.9-search-gates.md` header: "sigma and GS-T's part of rho read only the Opus
  labels of the gate-deciding unions (`reference:claude-opus-5.5-xhigh@rel-1`), GS-K's labels are by construction
  … the tuning comparisons read Luna's pool grades (Luna keeps the tuning pools)". DEFERRALS D-M1.9-8 DONE
  2026-12-11 (sitting 4: 828 Opus labels over 83 union packets) and D-M1.9-11 DONE 2026-12-11 (the grown-union
  sitting, 1,655 pairs; ADR-038). — read 2026-12-12T22:40Z — layer: live-executed.
- Row 5 (Opus retest) — `eval/reports/m1.9-calibration.md`: Opus retest κ (binary) 1.000 (≥ 0.7: yes) over 80
  retest pairs; "Luna's binary κ against the Opus retest κ −0.099 … at most 0.1 below: yes". — read
  2026-12-12T22:40Z — layer: live-executed.
- Row 6 (two `eval-replay` passes) — M1.10 (PR #34, open, not merged): local warm run at 26a9b16,
  2026-12-12T21:33Z to 21:44Z, `eval-replay: PASS`, two passes identical over 120 queries (M1-EXIT.md criterion 5;
  `docs/build/runs/M1.10.md`). On GitHub: PR #34's `eval-replay` check (run 49034721287 @ 49577bd, success) logs
  "eval-replay: not run, cold cache … only the job on main writes it"; `gh run list --workflow eval-replay.yml`
  shows no run on `main`; `gh variable list` returns no repository variable (`ES_CCNEWS_CONTACT_URL` unset);
  `origin/main` @ 94971cb (PR #33). DEFERRALS D-M1.10-1 OPEN. — read 2026-12-12T22:41Z — layer: locally-green
  (fixture-verified); the run on `main` that the row's method reads is owed.
- Row 7 (canary at M1 exit) — `make canary` re-run by the orchestrator on this tree: 7 passed in 6.43 s, between
  the clock reads 2026-12-12T22:40:37Z and 22:41:41Z; `build/canary/report.json` (git-ignored) maps `endpoint:EP-01`, `EP-07`, `EP-16`, `EP-17` (the
  whole registry, `es/api/registry.py`) and six log sinks each to a test (two log sinks, `es/api/__init__.py` and
  `es/api/__main__.py`, run in `make pytest`); M1-EXIT.md criterion 1; `ci` on `main` run 48742209941 @ 94971cb
  success; PR #34 `test` run 49034721352 @ 49577bd success (`ci-boundary.sh`: "ci: pass #34@49577bd"). — read
  2026-12-12T22:41Z — layer: fixture-verified.
- Dependencies of the marker — M1.10 done (PR #34 open, CI green); M1.11 done (D-M1.11-1 DONE 2026-12-08,
  `eval/reports/early-vm-2026-12-08.md`); HUMAN-H4 readout `Status: SIGNED`; HUMAN-H3 readout `Status: PENDING`
  (item 3 unticked in its marker; M1.9 pass 1 performed it); HUMAN-H20 readout `Status: PENDING` (item 3 unticked;
  evidence appended for the operator's tick); HUMAN-H5 readout `Status: PENDING` (no item ticked; D-M1.9-6 OPEN:
  the transcripts confirmation and the ticks). — read 2026-12-12T22:42Z — layer: none (records).
- Open deferrals scoped to M0 and M1 — `docs/tickets/DEFERRALS.md`, status cells of every `D-M0.*` and `D-M1.*` row,
  read 2026-12-12T22:41Z: 20 OPEN (listed in the reading below). — layer: none (records).

<!-- agent-drafted:begin sha256=1a7694d481e1c88c696194b1056d0b03cc0e33842587a51e56b6a1d9f00a3d1d -->
**Reading (agent-drafted by the orchestrator, claude-code/claude-opus-5-5/headless, 2026-12-12T22:42Z). It is not a
disposition; only the operator disposes of this gate.**

| # | value | threshold | reading |
|---|---|---|---|
| 1 | ρ 0.9915 at C = 200 | ≥ 0.97 at a C of the ladder | meets |
| 2 | headline MRR@10 0.8450 | ≥ 0.80 | meets |
| 3 | repeat agreement 0.817; the other four figures hold | all five | **fails** (repeat agreement) |
| 4 | Opus labelled the gate unions; gate inputs read Opus or construction labels | applies because row 3 fails | meets |
| 5 | Opus retest κ 1.000; Luna's κ 0.901, 0.099 below | ≥ 0.70; at most 0.10 below | meets (margin 0.001) |
| 6 | locally two identical passes; no run on `main` | identical ranked ids | **not yet measured where the method reads it** (D-M1.10-1) |
| 7 | 7 passed; every registry entry covered | green, full coverage | meets |

Notes on the rows.

- Rows 3 and 4 read as a pair: row 4 is the table's own branch for a failed row 3, and it was taken (ADR-036). The
  alternative, literal reading is §11.9's "If the last run that the evaluation budget can pay for fails a row, the
  gate is not passed and the operator decides (Q-80)". Which reading holds is the operator's (question 1 below).
- Row 4's "Luna labels no gate input": the gate inputs here are σ and GS-T's part of ρ (Opus's union labels) and
  GS-K (construction). Luna drafted queries for GS-T's growth (each reviewed in an Opus sitting) and graded the
  tuning pools, which §10.8 leaves to her. The search-gates report's BM25 gap and deep-detail checks read Luna's
  grade where Opus has none; they are §10.9 revisit checks, not GATE-G1 rows, and the BM25 gap was settled on
  Opus's labels in pass 6 (judged@10 1.000).
- Row 5 holds by 0.001 (0.099 against 0.10) on 80 retest pairs.
- Row 6 is owed on `main`: land PR #34 (merge tool), set the repository variable `ES_CCNEWS_CONTACT_URL`, then the
  first `eval-replay` on `main` (scheduled 04:53 UTC, or `gh workflow run eval-replay.yml --ref main`) must read
  PASS with identical passes; the recorder then closes D-M1.10-1.

**Open DEFERRALS rows scoped to M0 and M1 (20).** §11.9 and DEFERRALS rule 4: the gate does not pass while any is
OPEN. §11.1 "Clauses that close later (O2)" lets a gate wait only for a closing seam that precedes it; these rows are
DEFERRALS entries, not O2 clauses, so each needs one of: closed (DONE), WONTFIX with a reason, a re-scope or spec
amendment through the manifest's protocol, or a waiver by ADR.

| row | kind | owed by (its `unblocked by`) | in the chain before GATE-G1? |
|---|---|---|---|
| D-M0.1-2 | V | the first docs-only pull request or push to `main` (a read of CI) | possibly closable now by a read; not checked here |
| D-M0.7-2 | H | the decision to switch rung 3 on | no (outside the chain's order) |
| D-M0.8-2 | D | enabling the Episteme adapter (§11.12) | no (outside the chain) |
| D-M0.8-4 | D | enabling the Episteme adapter, or a spec amendment | no |
| D-M0.8-5 | X | M4c.9, or the first operator rerun of a failed file | no |
| D-M1.2a-1 | H | M4c.3a (production role passwords) | no |
| D-M1.4-1 | P | operator: the repository variable `ES_CCNEWS_CONTACT_URL` | yes: an operator act now |
| D-M1.5-1 | D | operator: a ruling naming a ticket, or a spec amendment; trigger: GATE-G1 | yes: due at this gate |
| D-M1.7a-1 | H | M3.2 | no |
| D-M1.7a-2 | H | M4a.1 | no |
| D-M1.7a-3 | H | M4c.3a | no |
| D-M1.7a-4 | H | M4c.6 | no |
| D-M1.7b-1 | H | M2.1 | no |
| D-M1.8a-1 | V | M3.8 / M3.9 (the synchronous `store: false` echo; Gemini half WONTFIX) | no |
| D-M1.8c-1 | P | operator, trigger HUMAN-H6 | no |
| D-M1.9-3 | H | M2.1 (GS-M similar P@5) | no |
| D-M1.9-5 | P | operator: drop or renew M1.9's text copies before 2027-03-15T08:49:56Z (future-ok: real-world: a deadline) | not a chain row |
| D-M1.9-6 | P | operator: HUMAN-H5's transcripts confirmation and ticks | yes: an operator act now |
| D-M1.9-12 | D | operator: the `pg_textsearch` spike (graduation, outside this build) | no |
| D-M1.10-1 | V | operator: land #34, set the variable, the first `eval-replay` on `main` | yes: row 6 |

On D-M1.5-1: the manifest's title of row 29a (M1.9a) says "the 6-hour sweep re-enqueues documents left in no job";
whether that discharges D-M1.5-1 (a document whose `embed` job is `dead`) was not checked by this readout.

**Questions for the operator (each answer is recorded verbatim in GATE DECISIONS).**

1. Rows 3 and 4: is the gate read with row 4 standing in for a failed row 3 (the fallback taken), or does row 3's
   failure make the gate not passable under Q-80?
2. Row 6 and D-M1.10-1: land PR #34, set `ES_CCNEWS_CONTACT_URL` (it also closes D-M1.4-1 when `nightly` next runs
   green), and say when the first `eval-replay` on `main` is green.
3. D-M1.5-1 (trigger: GATE-G1): a ruling naming the ticket that re-enqueues a dead `embed` backlog, a spec
   amendment, or WONTFIX with a reason.
4. HUMAN-H5 (D-M1.9-6): confirm the label sessions' transcripts are deleted and tick the checklist; HUMAN-H3 item 3
   and HUMAN-H20 item 3 await your ticks.
5. The fifteen rows owed by later seams or outside the chain (D-M0.7-2, D-M0.8-2, D-M0.8-4, D-M0.8-5, D-M1.2a-1,
   D-M1.7a-1 to -4, D-M1.7b-1, D-M1.8a-1, D-M1.8c-1, D-M1.9-3, D-M1.9-5, D-M1.9-12) and D-M0.1-2: for each, a
   re-scope to its closing seam's gate (a spec amendment or an ADR waiver for GATE-G1), WONTFIX, or keep GATE-G1
   shut until it closes.

**What would pass it (the orchestrator's reading).** Row 6 green on `main` (D-M1.10-1 DONE); question 1 answered as
"row 4 stands in"; and every one of the 20 OPEN rows closed, WONTFIX, re-scoped or waived by the operator. Until then
the reading is NOT-PASSABLE-YET; the operator may instead record SKIPPED-BY-OPERATOR or NOT-PASSABLE in their own
words. The chain (M2.1 next, behind the M1 landing barrier) does not move until the operator dispositions this gate.
<!-- agent-drafted:end -->

## Signature
<!-- Appended only when the operator has answered; an agent never writes these lines on its own authority:
Operator decision (verbatim, received <date -u +%FT%TZ> via <channel>): "<exact words>"
GATE DECISIONS row: <date -u +%FT%TZ> | GATE-G1
Operator confirmation of agent-drafted text (verbatim, <date -u +%FT%TZ>): "<words>" — covers sha256:<first 12>
Signed by: the operator. Recorded by <harness/model>, which does not sign.
-->

<!-- agent-drafted:begin sha256=53bee95350c5046f35eba759e2fdd71387929494b6dd1132f0e4ecab4daf3402 -->
**Addendum (agent-drafted by the orchestrator, claude-code/claude-opus-5-5/headless, 2026-12-12T22:45:29Z): a fact read after the
reading above was drafted.** PR #34 (M1.10) was merged to `main` by the operator's account at 2026-12-12T22:41:04Z
(`origin/main` @ 2f6f877; its `ci` push run 49035735865 in progress at 2026-12-12T22:45:10Z). Row 6 is still owed:
`eval-replay` runs on `main` on its schedule or by dispatch, not on push; no `eval-replay` run on `main` exists at
2026-12-12T22:45:10Z, and `gh variable list` still returns no repository variable (`ES_CCNEWS_CONTACT_URL` unset). Of
question 2, the landing is done; the variable and the first green run on `main` remain (D-M1.10-1 OPEN).
<!-- agent-drafted:end -->

<!-- agent-drafted:begin sha256=a3c85a5f989ef74009092a11923c6ea96d2dcd7658f13c6faabbf0f0fca7c702 -->
**Addendum 2 (agent-drafted by the orchestrator, claude-code/claude-opus-5-5/headless, 2026-12-14T18:49:26Z): facts read since
addendum 1.** The operator answered questions 1, 2, 3 and 5 (GATE DECISIONS 2026-12-14T16:53:10Z) and decided row 6's
path (17:13:04Z). Q1: row 4 stands in for the failed row 3. Q2: the recorder set `ES_CCNEWS_CONTACT_URL`
(2026-12-14T16:54:03Z) and dispatched `eval-replay` on `main` (run 49340756689); it failed on the archive's 503
SlowDown, as did the two scheduled runs before it (on the unset variable). Q3: D-M1.5-1 is re-scoped to M3.4a
(GATE-G2). Q5: the recorder wrote ADR-041 (2026-12-14T18:49:26Z), which waives 16 rows for GATE-G1 and re-scopes each to
its closing gate (each row carries a dated note). The 17:13:04Z decision inserted M1.10a, which ran (PR #35, open,
base `main`, ci pass @ aa0a8da). Read at 2026-12-14T18:49:26Z: PR #35 is unmerged (`origin/main` @ 2f6f877); no `eval-replay`
run on `main` since 49340756689; no `nightly` since the variable was set (next scheduled 04:23 UTC). OPEN rows
scoped to M0/M1 that still hold this gate shut: D-M1.4-1 (the first green `nightly`), D-M1.10-1 and D-M1.10a-1
(row 6: PR #35 landed, then runs on `main` that accumulate and complete the slice), and D-M1.9-6 (question 4:
HUMAN-H5's confirmation and ticks; the H3 and H20 item-3 ticks also remain). Still owed in the operator's own words:
question 4, ADR-040's month-seeding question (whether a new month's key may be seeded from the previous month's copy),
the gate's disposition, and the confirmation of the agent-drafted hashes (1a7694d481e1, 53bee95350c5 and this
block's).
<!-- agent-drafted:end -->

<!-- agent-drafted:begin sha256=9bab524ac765f3302f7b6c5a6e9cd0a9b53336faf3b9ffc1826392ccc6bc3b0c -->
**Addendum 3 (agent-drafted by the orchestrator, claude-code/claude-opus-5-5/headless, 2026-12-14T20:30:39Z): row 6, read on
`main` after PR #35 landed.** PR #35 (M1.10a) was merged to `main` by the operator's account at 2026-12-14T18:47:09Z
(`origin/main` @ eab1509). Under the leave of GATE DECISIONS 2026-12-14T16:53:10Z (Q2) and 17:13:04Z, the recorder
dispatched `eval-replay` on `main` eight times, one at a time (none queued or in progress at each dispatch). Every
run concluded success; each fetch stopped at its in-step deadline and saved a run-unique partial key that the next
run restored. Slice after each run (of 1,367): 49365268859 15; 49367707586 310; 49370379866 496; 49372997194 531;
49375672665 534; 49377800780 560; 49380370942 745; 49382974552 768 (20:30:11Z). The growth per run varied from 3 to
295 records (the archive's 503 SlowDown). D-M1.10a-1 is DONE: its two-run check is met by the first two runs. D-M1.10-1
stays OPEN: the slice is incomplete, so no measure has run. The minutes report of the last run reads 1,261 Linux job
minutes this month against the 1,800 throttle; a run costs about 12 minutes. 599 records remain: about 3 more runs at the best rate seen (295 per run), about 20 at the
median (about 30). The month key changes at 2027-01-01T00:00Z, and a new month's key starts from nothing unless
ADR-040's seeding question is answered yes. Row 6 then reads the first run whose slice is complete and whose
measure logs `eval-replay: PASS` with identical passes. The scheduled run (04:53 UTC daily) and further recorder
dispatches under the same leave continue the accumulation.
<!-- agent-drafted:end -->

**Disposition (operator, 2026-12-14T20:41:38Z): SKIPPED-BY-OPERATOR.** The operator's words, verbatim: "Skip G1 now" (chat, 2026-12-14T20:41:38Z),
answering whether GATE-G1 should hold until it can pass, be skipped now, or be recorded not passable. Open at the
skip: D-M1.4-1 (the first green `nightly`), D-M1.10-1 (row 6: slice 768 of 1,367 on `main`), D-M1.9-6 (question 4:
"Not yet, I'll do it later"). ADR-040's seeding question: "Yes, seed from last month (Recommended)" → insert M1.10b.
The skip confirms none of the agent-drafted blocks above (1a7694d481e1, 53bee95350c5, a3c85a5f989e, 9bab524ac765).
GATE-G1 stays on `returnPass` and is re-presented once those rows close.
