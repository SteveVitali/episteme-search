# ADR-038: M1.9 pass 6: how GS-T grows to the derived n, which labels its added items carry, and how the BM25 gap is settled

- **Status:** Accepted
- **Date:** 2026-12-11
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-03, REQ-D3-15, REQ-F3-11, REQ-C2-09, REQ-D3-14, REQ-C2-26
- **Spec:** Part 10 §10.7 ("Power", "Splits", "Shares", "Anchors", the topic cap), §10.8 ("Luna fails", "GS-T draft
  review"), §10.9 (the BM25 gap, judged@10); Part 11 §11.11.1 ("Lexical leg")

## Context
Pass 5 re-read σ of the first judged runs on Opus's labels of the gate-deciding unions: 0.1961 > 0.13, so §10.7's
"Power" rule says GS-T grows to n = ((1.645 + 0.842) × σ ÷ 0.03)² = 265 (D-M1.9-11). The operator ruled on
2026-12-10T23:23:52Z to grow it before M3.9 and, on 2026-12-11T03:15:50Z, pre-authorized two Opus sittings: the
grown items' gate unions and `bm25s`'s unlabelled top 10 over the 96 gate queries (D-M1.9-10). The spec says the set
grows; it does not say whether n counts the set or the gate queries, how the added anchors are drawn after a draw
that already ran (with reserve and deep-detail top-ups), how the frozen items are treated, which labels the added
items carry while Luna fails calibration, or what happens to the readings §10.9 already reported on 96 queries.

## Decision
1. **n is the set's size.** §10.7 compares n with "120 planned", the set; GS-T grows to 265 items at the 60/20/20
   shares (159 dev, 53 test, 53 reserve), so it adds 145 (87, 29, 29). The M3 rerank gate then reads dev + test (212
   queries) and adds the reserve at R6 (265), as §10.7's "Use" row reads for 120.
2. **The target stays 265.** Once the `bm25s` sitting added 427 Opus labels to the 96 gate queries, σ on every Opus
   label reads 0.1891 (n 246): the new relevant documents raise some queries' ideal DCG. The growth keeps n = 265,
   the reading of the union labels the operator's ruling and the pre-authorization name; 265 covers 246. σ and n are
   re-read on the grown set and reported, and the set is not grown again in this ticket (revisit trigger). Re-read
   on the grown set's 212 gate queries with every Opus label, σ is 0.1861 and n 239, so 265 is not short.
3. **Draw past everything drawn; keep the frozen items.** `es-eval grow gs-t draft` draws with
   `drafting.top_up_splits` from every LLM-eligible anchor not yet drawn (`searcheval.drawn_gs_t`: the main draw, its
   reserve top-ups, the deep-detail top-up, drafts dropped for copying or a missing tag), with the main draw's seeded
   held-out outlets (so the outlet holdout and the day split hold across old and new items) and the topic cap counted
   over n, 1.6 drafts a kept item per split (§10.7 "about 1.6"). Luna drafts under the main draw's style prompts;
   Opus reviews in a sitting like sitting 1 (`es-eval review --only`, the 600-word view). `grow gs-t select` chooses
   the 145 from the kept drafts (each split to its share of 265, each style toward its share of the grown split), and
   `grow gs-t freeze` appends them to `eval/golden/gs-t.jsonl`, writing only if the grown set validates. The 120
   frozen items are never changed or re-chosen.
4. **Labels.** The added items carry Luna's pool grades as the frozen ones do (provisional; the tuning pools), and
   their gate-deciding unions (top 10 of `hybrid` and `hybrid_rerank`) are labelled by Opus in a sitting
   (`es-eval unions`), so σ and GS-T's part of ρ read no Luna grade on the grown set either (REQ-F3-11, ADR-037 §1).
5. **The BM25 gap is settled on the 96 frozen gate queries.** The `bm25s` packets hold exactly the pairs the gap's
   judged@10 reads (`searchgates.bm25_unions`: the list collapsed by group as the report scores it, denied documents
   removed first, its top 10, less every Opus label): 427 pairs, under the operator's words for the 96 queries.
   `es-eval bm25` is not re-run over the grown set, so the gap stays a reading of those 96 queries; §10.9's other
   tuning checks also stay as measured at 120 (their variants were not re-run). The gap holds, so the
   `pg_textsearch` spike opens: a graduation move (Part 11 §11.11.1, "a ticket"; REQ-C2-26) that this build's
   decomposition puts out of scope, carried as a DEFERRALS row for the operator.

## Consequences
- GS-T holds 265 items; every report that read `gs-t.jsonl` before pass 6 names the 120-item file by its sha256.
  The CI slice's 20 GS-T items are unchanged (frozen items are never changed).
- The gate readings are re-read on the grown set: σ 0.1861 over 212 gate queries (n 239); ρ 0.9915 at C = 200 (GS-T
  over 211 queries); deep detail over 25 queries (dense recall@100 0.5288 against lexical 0.4767). The known-item
  headline (GS-K) is unchanged at 0.8450. The first judged runs (`dense`, `dense_exact`, `hybrid`, `hybrid_rerank`,
  `lexical`) carry 212 queries in the report; the BM25 gap (+0.1453, lower bound +0.0994, `bm25s` judged@10 1.000)
  and the tuning variants are over the 96 of the frozen set, and their adoptions are unchanged.
- New Opus sittings and Luna pools cost $0 API and a few cents of Luna and Voyage, inside Q-27 and §10.14.

## Alternatives considered
- n as gate queries (dev + test = 265, a set of 331): rejected; §10.7 compares n with the set's 120 and the operator
  was asked about 145 added items.
- Growing to 246 after the `bm25s` labels: rejected for this pass; the operator's words name the union reading, and
  the larger set is never short of the smaller n.
- Re-running `bm25s` and the tuning variants over the grown set: rejected; the `bm25s` words name the 96 queries, and
  re-tuning on the grown set is no deliverable of the growth (it serves the rerank gate's power).

## Revisit trigger
σ re-read on the grown set gives n above 265; M3.9's gate is underpowered at dev + test; or the operator opens the
`pg_textsearch` spike ticket (its result may change §10.9's lexical baseline).
