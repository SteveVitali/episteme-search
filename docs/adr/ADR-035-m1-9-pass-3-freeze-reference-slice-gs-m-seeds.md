# ADR-035: M1.9 pass 3: GS-T's freeze, the pools of its new items, the reference slice, and GS-M's seeds

- **Status:** Accepted
- **Date:** 2026-12-09
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-03, REQ-D3-15, REQ-F3-09, REQ-F3-19
- **Spec:** Part 10 §10.6 (where labels and text live), §10.7 (GS-T, GS-M), §10.8 (pools, the reference slice, the
  retest)

## Context
Sitting 2 reviewed the 26 deep-detail top-up drafts: 17 accepted, 6 edited and 3 rejected. With the 4 deep-detail
items sitting 1 kept, 27 are kept, above §10.7's minimum of 20, so ADR-034's revisit trigger (fewer than 16 kept) did
not fire. GS-T can now be frozen, and the reference slice can be drawn from it.

Pass 2 ran the six pool runs and Luna's judging over the 164 items sitting 1 kept. The freeze picks 120 of the 187
items now kept, and 23 of those (the deep-detail items) have no runs and no grades yet. `es-eval freeze` with
`--grades` refuses a chosen item without grades.

ADR-034 decision 7 has GS-M's 30 seeds drawn in the pass that freezes GS-T. Their labels are the judged top 10 of
EP-04, which M2.1 builds. A golden file without labels would fail the validator and would say less than it seems to.

## Decision
1. **The freeze runs twice, at one seed.** A first freeze without grades (outside git) names the 120 items. The 23
   chosen items without runs are run through the six runs in their own file. That file reads the same watermark,
   186458, and is merged with pass 2's lists, with no query in both. Luna then judges the frozen set's 120 pools
   (`es-eval judge`, resuming over every saved grade, so only the new pools' documents are sent). The second freeze,
   with `--grades` and `--pools`, writes `eval/golden/gs-t.jsonl`. Its item ids are identical to the first freeze's.
   Both freezes run at seed 20261209.
2. **Both judging reports are kept.** A Batch round left 2 calls failed after two rounds. A resume, which reads the
   saved grades, judged them. The resume rewrote the report, so the first run's report is restored as
   `m1.9-judging-gs-t-frozen.json`, and the resume's is kept as `m1.9-judging-gs-t-frozen-resume.json`.
3. **The reference slice is the frozen set's.** `es-eval slice gs-t` gives 40 queries, 714 pairs in 72 packets, and
   80 retest pairs in 8 packets. The packets hold no run, rank, score or judge data, and a leak check over all 80
   packets confirms it. Sitting 3 labels them under the operator's pre-authorization of 2026-12-09T17:05:36Z. The
   retest is scheduled no earlier than a day after sitting 3's last session (§10.8; `reference.check_retest`).
4. **Labels stay where §10.6 puts them.** Opus's reference labels and Luna's grades live outside the repository, beside
   the packets and runs, because §10.6 keeps judge verdicts and Claude outputs out of git. Git holds the run records:
   model, effort and packet hash a packet (REQ-F3-09). It also holds the reports with the SHA-256 of each file kept
   outside. The frozen GS-T carries Luna's grades as `provisional`, labeller `judge:gpt-6-luna@rel-1`, until
   calibration passes.
5. **GS-M's seeds are a text-free record, not a golden file.** `es-eval draw gs-m` draws 30 anchors with GS-T's and
   GS-K's rules (`drafting.draw_anchors`: LLM-eligible documents, scope quotas with local at least 30%, the topic cap,
   chronological splits for reporting) at S1's watermark. It writes `eval/reports/m1.9-gs-m-seeds.json`, which holds
   `url_key`, outlet, scope, date, topic and split. It has no label and no query text. M2.1 makes the GS-M golden
   file once EP-04's top 10 are judged. None of the 30 seeds is a GS-T or GS-K anchor. That holds for this draw and
   was checked against both golden files. It is not guaranteed and not enforced: the draws are seeded separately by
   set name, and §10.7's rule for GS-M (stratified documents) does not ask for it.
6. **GS-U waits for the next pass.** The post-snapshot fetch is approved, but it is new work: a separate read of a
   second CC-NEWS week, drafting prompts, pools, and Luna's and Opus's confirmations. This pass's work was the freeze
   and the reference slice, which the retest's day-long wait depends on.

## Consequences
- `eval/golden/gs-t.jsonl` is GS-T's frozen file: 120 items, splits 72/24/24, deep-detail 27, and validator clean.
  ρ, σ and §10.9's checks read it.
- The retest runs from a detached script, unattended, on the operator's account. Pass 4 confirms that it ran, or
  runs it.
- An unattended retest can hit the account's usage limit. The script waits 30 minutes and tries again, at most 12
  times, and `label` resumes.
- Three URL slugs in the frozen set and the slice report match the public-safety lint's token and legal-posture
  shapes. Each has a per-occurrence allowlist entry.

## Alternatives considered
- **Re-running all six runs over the 120 frozen items:** this re-spends Voyage on 97 queries whose lists are already
  held at the same watermark. The lists would not change.
- **A GS-M golden file with empty labels:** the validator would refuse it, and it would claim a labelled set that
  does not exist.
- **Committing the reference labels:** §10.6 keeps Claude outputs out of git. The record and the hashes are what is
  committed.

## Revisit trigger
The retest's agreement with sitting 3 falls below §10.8's threshold, which voids the reference, and the operator is
asked. Or M2.1 finds that GS-M's seeds need a rule this draw does not apply, such as an embedding-eligible seed.
