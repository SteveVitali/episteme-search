# ADR-037: M1.9 pass 5: the gate readings move to Opus's labels, how the CI recordings are made, and how GS-U is drafted and confirmed

- **Status:** Accepted
- **Date:** 2026-12-11
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-01, REQ-D3-10, REQ-D3-14, REQ-D3-15, REQ-F3-09, REQ-F3-10, REQ-F3-11, REQ-F3-19,
  REQ-C2-09
- **Spec:** Part 10 §10.6 (copies, the 97-day bound), §10.7 (GS-U, "Exempt", the topic cap, "Power"), §10.8 ("Luna
  fails", "GS-U confirmation"), §10.9 (the BM25 gap, judged@10), §10.12 ("Slice", "Recordings"), §10.14

## Context
Pass 5 opened after HUMAN-H5 sitting 4: Opus labelled the 83 gate-union packets (828 pairs). The operator ruled on
2026-12-10 (GATE DECISIONS 2026-12-10T23:23:52Z) that Luna's failed calibration stands, that GS-U is confirmed by
Opus alone, and that GS-T grows before M3.9 if σ still needs it. Four questions came up that neither the spec nor the
contract settles.

1. §10.8 "Luna fails" says Opus labels the gate-deciding unions and Luna labels no gate input, but Luna's pool grades
   still exist and still drive the tuning sections. The spec does not say which readings switch to Opus's labels and
   which keep Luna's.
2. §10.12 asks for "a rerank-score superset over the top 200 of both legs" for the CI slice. It does not say how to
   compute the slice's legs without changing S1, or how to show that the recordings are complete.
3. The recordings are binary files (`.npz`). The evaluation-text lint read only text files, so a recording could hold
   article text unseen.
4. GS-U needs anchors S1 does not hold (D-M1.9-7). §10.7 gives the set's size, days and the "nothing relevant" rule
   only. It does not say how to fetch those days, what pool the confirmation reads, or how a disagreeing item is
   replaced.

## Decision
1. **Gate readings read Opus's labels only; the tuning sections keep Luna's.** `es-eval gates --opus` takes the
   imported union and reference labels, with syndication copies inheriting their member's grade as in the pools. σ
   (the per-query Δ nDCG@10) and ρ read only Opus's labels. The BM25 gap and the deep-detail trigger read Opus's
   grade where one exists and Luna's otherwise, and the report labels each section with its source. Luna's σ is
   reported beside Opus's as the "judge reading", never as the gate figure. The tuning sections (relaxation, head
   length, fusion, recency) stay on Luna's pools, per §10.8 ("Luna keeps the tuning pools").
2. **The CI slice is a template clone of S1, purged to the slice.** `es-eval ci-slice select` picks 20 GS-T items by
   seeded greedy fill over the style shares, the split shares and a floor of 3 for each category tag (never the
   reserve). It also picks 100 GS-K items (half in each mode, in split proportion), their pools and known items, and
   500 seeded distractors, refusing past 1,800 documents. It writes only `url_key`s, positions and counts.
   - `db` creates `es_eval_ci_slice` as `CREATE DATABASE … TEMPLATE es_eval_s1` and deletes everything outside the
     slice through the product's `purge_documents`.
   - `record` runs the product's pipeline over the slice, capturing both legs' top 200. It reranks their union through
     a caching client and writes the vectors as float16, keyed by FakeVoyage's strict replay key.
   - Completeness is shown, not assumed. Two passes must agree, and a third pass through a replay-only client must
     serve all 120 queries from the written files alone; an unrecorded call raises.
   - Vectors are re-checked by re-embedding 64 inputs (cosine > 0.9999). `ci-slice verify` checks, with no vendor
     call, that every slice document's replay key is recorded with its stored vector. A syndicated copy whose input it
     shares with a sibling is served the sibling's vector, which differs only by Voyage's call-to-call variation. The tokenizer's count is reported as a
     histogram only, because the local tokenizer counts 0 to 6 tokens over Voyage's.
   - The `.npz` writer is byte-stable: fixed member times, sorted keys, and inputs read in `url_key` order.
3. **The evaluation-text lint reads `.npz`.** It loads each array with `allow_pickle=False` and allows only numeric
   arrays and string arrays of 64-hex keys or short lowercase kinds. Anything else is a violation, so text cannot ride
   in a recording.
4. **GS-U comes from a second evaluation database, drafted like GS-T and confirmed by Opus alone over the five runs'
   top 10.**
   - The database is `es_eval_post`, built by `s1 create` and `s1 build` at S1's pinned commit over one seeded CC-NEWS
     file a day for 2026-12-01 to 12-07. Its window ends where GS-U's days end, and its opt-out date was recorded with
     the audited `es-admin policy set` before any embed. It is never part of S1, and its texts are copies under
     §10.6's 97-day bound.
   - Anchors are LLM-eligible documents published on S1's days 22 to 28, drawn by `drafting.draw_post_anchors`. That
     draw uses GS-T's outlet holdout, scope quotas, day round-robin and topic cap, without the day cut, because the
     set is not tuned on and its split is for reporting.
   - Luna drafts one query per anchor under `draft-gs-u-1`, using GS-T's schema and a prompt that asks for a
     development the anchor reports first. Drafting is not judging, so the failed calibration does not bar it.
   - The drafts run on S1 through `es-eval runs`. Each draft's confirmation union is the top 10 of §10.8's five runs;
     denied and unreadable documents are left out and never sent. Opus labels the union in `es-eval label` sessions,
     under the operator's pre-authorization.
   - A draft stands when Opus graded every readable member and none at 2 or more (`pools.gs_u_stands` with no Luna
     grade).
   - `es-eval gs-u freeze` fills each split to §10.7's 60/20/20 of 24 with standing drafts in draw order, within the
     25% topic cap, so a disagreeing draft is replaced by the next one drawn. A draft with no confirmation union
     never stands, and a confirmation exported from other drafts is refused. The items carry Opus's grades under
     `reference:claude-opus-5.5-xhigh@rel-1`, not provisional.

## Consequences
- The σ that sizes GS-T's growth (0.1961, n = 265) and ρ at C = 200 (0.9876) rest on no Luna grade. The BM25 gap
  (+0.1048, lower bound +0.0519) still reads bm25s's top 10 at judged@10 0.549. It stays undecided until an Opus
  sitting over that top 10, which needs the operator's words (D-M1.9-10).
- M1.10 can build its baseline from the committed recordings with no paid call. A future change to the slice's
  documents, the pipeline's legs or the rerank depth means re-recording: the replay-only pass will refuse it.
- GS-U is confirmed over more of S1 than the served list: the top 10 of all five runs (958 pairs for 46 drafts, 96
  packets). Opus found S1 relevant for 9 drafts, which were replaced; 24 stand (dev 14, test 5, reserve 5; local 19,
  national 5). A short set is never written, and `--more` extends the draw by later rounds without redrawing.
- The archive's throttle let in 996 of the 7 files' documents (every post day represented, 2026-12-06 thinly). The
  rest was skipped through the audited path, so `es_eval_post` is a partial read. That is enough for GS-U's anchors,
  but it is no snapshot.
- Each split fills to 60/20/20 in draw order. Without that, the dev anchors, drawn first, would fill the set alone.
- An `.npz` under `eval/` must have the recordings' one shape. Any other binary recording needs the lint widened
  first.
- `es_eval_post` and `es_eval_ci_slice` hold article text outside git. Both fall under §10.6's bound with S1's other
  copies (D-M1.9-5).

## Alternatives considered
- **Reading every section on Opus's labels.** Rejected: Opus labelled only the gate-deciding unions, so the tuning
  variants' pools would be mostly unjudged, and §10.8 keeps them on Luna.
- **Rebuilding the CI slice from its WARC records.** Rejected: it would re-fetch, re-extract and re-embed, could
  differ from S1 (ADR-029), and would cost more than cloning S1 and purging.
- **Confirming GS-U on the served list only (hybrid plus rerank, top 10).** Rejected: a document a run ranks just
  outside the served list would go unchecked, and "nothing relevant" is a claim about S1, not about one ranking.
- **Drafting GS-U with GS-T's per-style prompts.** Rejected: those prompts ask about the anchor's subject, which for
  a continuing story S1 already covers, and nearly every draft would be replaced.

## Revisit trigger
- A passing Luna re-calibration: the gate readings could again read Luna's grades.
- A change to S1, to the slice's selection rules, or to the pipeline's legs or rerank depth: the recordings are
  re-made.
- Fewer than 24 GS-U drafts standing after two drafting rounds: revisit the prompt or the confirmation pool.
