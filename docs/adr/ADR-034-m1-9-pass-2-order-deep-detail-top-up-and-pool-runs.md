# ADR-034: M1.9 pass 2: the order of the sittings, the deep-detail top-up, and how the pool runs are configured

- **Status:** Accepted
- **Date:** 2026-12-09
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-04, REQ-D3-06, REQ-D3-15
- **Spec:** Part 10 §10.6 (the copy rule), §10.7 (sets, shares, tag minimums), §10.8 (pools, judge view, reference
  labeling), §10.14 (Q-27 line 2)

## Context
On 2026-12-09T14:22:20Z the operator decided "Run pass 2 now, stop at sittings". The decision asks the pass to import
sitting 1's labels, freeze GS-T, get as far as it can (pools, Luna's judging, the reference and retest packets), and
then pause at the next sitting. Sitting 1 reviewed 178 drafts: 113 accepted, 51 edited, 14 rejected. That left 164
kept items, but only 4 of them carry `deep-detail`. §10.7 asks for at least 20. Pass 1's selector looked only at
shares and styles and would have chosen none of the four. So GS-T cannot be frozen from sitting 1's labels as they
stand, and the reference slice cannot be drawn either: §10.8 samples its 40 queries from the frozen set.

## Decision
1. **The selector honors the tag minimums.**
   - `drafting.select_items` weighs each tag minimum by how scarce it is among the kept items (the minimum divided by
     the supply). It shuffles with the seed, then sorts stably on that weight, so the scarce tags are taken first.
   - Shares and styles still bind.
   - If a minimum cannot be met, the selector raises an error naming the tag (`deep-detail: N items, at least 20`). It
     does not freeze a short set.
2. **A deep-detail top-up drafts on long anchors.**
   - `es-eval draft-deep gs-t` draws new anchors from each split's own pool, keeping the draw's rules: held-out test
     days, the topic cap, and no anchor drawn before. An anchor is admitted only if its body runs to at least 700
     words at the draw watermark.
   - Luna drafts these with the `draft-gs-t-<style>-deep-1` prompts, which ask for a fact past word 600. A draft that
     comes back without the tag is dropped.
   - Opus reviews them in sitting 2 with `review-gs-t-deep-1`, on the 2,000-word view. That prompt rejects a draft
     whose fact sits before word 400.
   - 32 drafts were made and 26 kept, at $0.012837 on Q-27 line 1.
3. **The sittings are in order.**
   - Sitting 2 reviews the deep-detail drafts: 2 packets.
   - The next pass then freezes GS-T with `es-eval freeze gs-t`. The freeze refuses any unreviewed draft. It drops an
     edited item whose text now copies its anchor (§10.6). It then selects to §10.7.
   - Once frozen, `es-eval slice gs-t` exports the 72 reference packets and the 8 retest packets. Sitting 3 labels the
     reference packets, and the retest runs at least a day after that.
4. **The pool runs.**
   - `dense_exact` is an exact cosine scan over `search_docs` joined to `doc_embeddings` at the watermark, with no ANN
     candidate stage. This is §10.8's "dense with exact float", and the same rank ρ divides by.
   - Recency is neutral (`recency_floor` 1.0) in every run except `production`. §10.8 names recency only for the
     production configuration, so the other runs show retrieval alone.
   - All six runs read one watermark (the manifest's) and share one query-embedding cache, so the dense, hybrid and
     production runs rank the same query vector. Each run's `url_key` list is written outside git, and the report
     records their SHA-256s.
5. **Luna judges before calibration.**
   - The pools are judged with `judges.open_session(calibrating=True)`, labeler `judge:gpt-6-luna@rel-1`, on the
     Batch API, 10 documents a call, rounds of retries.
   - The grades stay provisional. They are the input that calibration checks: §10.8's reference slice compares Opus's
     grade with Luna's on the same pairs.
   - A group's judged member that the audit cannot read hands the group to its first readable copy, in pool order.
     The member and the other copies inherit that copy's grade. On S1, 1,013 full-text documents from five outlets
     fail the eligibility view, and the 1,432 `deny` documents never pool as judged members.
   - The run covers all 164 kept items before the freeze, so the toolchain is exercised live now. That costs roughly
     $0.2 for items the freeze may not keep. The deep-detail items are judged after the freeze, resuming over the
     grades already held (`--grades`).
6. **GS-K's modes** are headline and rare keywords, half each. They are assigned in a seeded shuffle, one per drawn
   anchor. Git keeps the anchor, its group and its mode. The query is computed at run time (§10.6).
7. **GS-U and GS-M are deferred.**
   - GS-U needs anchors from the 7 days after S1 ends, so it needs a post-snapshot ingest, which this pass does not
     run.
   - GS-M's 30 seeds (stratified documents) are drawn in the pass that freezes GS-T. Their labels are the judged top
     10 of the similar-documents endpoint, EP-04, which M2.1 builds (D-M1.9-3). No GS-M file is committed before then.

## Consequences
- GS-T's freeze waits on sitting 2, which is two packets. The reference slice and the retest move one sitting later
  than the operator's reading of the decision.
- The selector's new error and the top-up are covered in `tests/unit/test_eval_drafting.py` and
  `tests/db/test_eval_searcheval.py`. The exact dense scan is checked against brute force, and the runs' single
  watermark and Luna's retries, unreadable documents, resume and failed-batch salvage are covered in
  `tests/db/test_eval_searchruns.py`.
- Two limits are kept, not fixed.
  - `es-eval runs` holds its lists in memory until every query has run, so an abort loses the run's Voyage spend.
    That spend was about $0.07, outside Q-27, once on S1. A rerun takes one fresh vector a query, shared by all six
    runs, so a rerun is consistent within itself.
  - A Batch interrupted from the keyboard is not cancelled (`judges._poll` catches `Exception`). The live runs were
    detached, and a resume judges only what no saved grade covers.
- Spend on Q-27 lines 1 and 2 is recorded per call in `eval/ledger.jsonl`. Voyage's query embeddings and reranks fall
  outside Q-27 (§10.14).

## Alternatives considered
- **Freezing with 4 deep-detail items:** this breaks §10.7's minimum and §10.9's deep-detail dense-recall check.
- **Drawing the reference slice from the 164 kept items before the freeze:** Opus's labels could land on items the
  freeze drops, and the deep-detail items would be missing from the sample.
- **Recency on in every run:** this would make the pool reflect the production ranker's recency prior rather than
  retrieval.

## Revisit trigger
Sitting 2 keeps fewer than 16 of the 26 deep-detail drafts, which with the 4 already kept would leave the minimum of 20
unmet. Or the pools' `judged@10` falls below 0.95 for a reported run.
