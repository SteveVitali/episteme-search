# ADR-036: M1.9 pass 4: Luna fails calibration on repeat agreement, the gate unions go to Opus, and how §10.9's checks run

- **Status:** Accepted
- **Date:** 2026-12-10
- **Ticket:** M1.9
- **Requirement ids:** REQ-D3-03, REQ-D3-10, REQ-D3-14, REQ-F3-10, REQ-F3-11, REQ-A3-06, REQ-C2-06, REQ-C2-09,
  REQ-C2-14
- **Spec:** Part 10 §10.7 (GS-K's queries, the reserve), §10.8 ("Luna counts only when all hold", "Luna fails"),
  §10.9 (metrics, gates and triggers), Appendix G "M1.9"; Part 05 §5.3.5 (ρ), §5.4 (relaxation, REQ-C2-06)

## Context
Pass 4 had the retest (8 packets, 2026-12-10T18:00Z). It had to calibrate Luna against the Opus reference, measure σ
and ρ, run §10.9's checks and the tuning variants, and record Appendix G's measurements. Five questions came up that
neither the spec nor the contract settles.

1. Luna's repeat judgment of the 714 reference pairs agrees with its first judgment on 81.7% of pairs (same grade
   twice). §10.8 asks for 0.90. Every other figure holds: binary κ 0.901 (lower bound 0.855), quadratic κ 0.897, bias
   −0.070, Opus retest κ 1.000.
2. With that verdict recorded, the judge harness refuses any further Luna judging
   (`fingerprint.require_calibrated`). The planned top-up of the pools with the variants' new documents can't run.
3. §10.7 defines a GS-K `rare-keywords` query as "its 3 rarest keywords". It doesn't say rarest by what measure, or
   in what order.
4. S1's `lexeme_df` table is empty: the daily job never ran on the evaluation database. REQ-C2-06's fallback
   applies, so relaxation treats every lexeme as equally rare.
5. §10.9 says relaxation and head length are "adopted only at ≥ +0.01 on dev that holds on test", measured on
   GS-T + GS-K. It doesn't say how the two sets combine.

## Decision
1. **The calibration verdict stands as measured.** Repeat agreement is the landed tool's figure: M1.8b's
   `calibration.agreement`, the share of pairs given the same grade twice (ADR-024). The repeat judged the same 714
   pairs in fresh Batch calls, with another seeded grouping and order (`es-eval repeat`). §10.8 fixes the
   threshold, and it is not re-read to fit the result. `eval/calibration.jsonl` records `fail`. GATE-G1 row 3 fails,
   and row 4 applies. The report also gives the per-tag κ, so the operator can see where the instability sits.
2. **Opus labels the gate-deciding unions.** A union is the top 10 of `hybrid` and of `hybrid_rerank` from the first
   judged runs, which are the runs of §10.9's corrected rerank estimator. A copy stands for its judged member.
   Documents the judge view can't show are left out. The reference slice already holds the whole union of each of its
   40 queries (`searchruns.slice_documents`). `es-eval unions` therefore exports only the other 56 gate queries:
   828 pairs in 83 packets, outside git. The leak check is clean. With the slice's 72 packets, that's 155 packets
   against §10.8's estimate of 144. The sitting needs the operator's word: the 2026-12-09 pre-authorization names
   sittings 2 and 3 and the retest only.
3. **Luna keeps the tuning pools; nothing more is judged.** §10.8 says so. The tuning comparisons (fusion,
   recency, relaxation, head length) read the frozen pools' Luna grades. A variant's unjudged documents are
   condensed away (§10.9's condensed lists), and each comparison reports its `judged@10`. The top-up is not run.
4. **ρ, known-item MRR, σ and the triggers.** ρ is reported on GS-T + GS-K as §10.9 asks. It is also reported on
   GS-K alone, whose labels are made by construction, not by Luna. GS-K alone is the reading that holds if the
   operator rules Luna's GS-T grades out as gate input. At C = 200 both hold: 0.987 overall and 0.983 on GS-K alone.
   The known-item MRR uses construction labels only. σ, the BM25 gap and the deep-detail trigger use Luna's pool
   grades and are labelled provisional: they size and trigger work, and they decide no gate.
5. **Rare keywords.** A GS-K `rare-keywords` query is the 3 headline words whose English lexemes have the fewest
   documents in S1 (`ts_stat` over listable documents, `es-eval ndoc`). Ties go to the lexeme. Each lexeme is used
   once, stop words never, and the words keep their headline order with punctuation stripped from their ends. The
   query is computed at run time and never written (§10.6).
6. **The empty `lexeme_df` stays empty.** The shipped production run measures the product as S1 holds it, through
   REQ-C2-06's fallback. A `relax_ndoc` variant measures relaxation with S1's full lexeme frequencies, so the gap
   is reported. Filling the table on S1 would have measured a state the deployment doesn't yet have.
7. **Relaxation and head length are read per measure.** A variant is adopted when one of GS-T nDCG@10 and GS-K
   MRR@10 gains at least +0.01 on dev, the other is not below 0 on dev, the gaining measure's test delta is above 0,
   the other's test delta is not below 0, and GS-T's worst-slice rule holds (`searchgates.tuning_verdict`).
8. **The variants run on the evaluation side.** `es_eval.variants` drives the product's `SearchPipeline` with swapped
   settings, a swapped `fuse` for the k, weight and min-max variants, and a head-length lexical retriever. Nothing
   in `es/` changes unless a variant is adopted. A caching Voyage client keys vectors as the strict-replay fake does
   (`sha256(model, dims, input_type, text)`) and rerank scores by `sha256(model, query, document)`. Every variant
   therefore reuses the base runs' answers, and only unseen documents are sent. The cache lives outside git. It is
   the source M1.10's recordings can be cut from.
9. **The writer-side reads sit in one module.** The head-length variants rebuild `tsv_head`. The tokens-a-word
   measurement reads the embed stage's input. The full lexeme frequencies need all of `search_text`. These are
   writer-side reads (§3.5.4's last row), and the read lints refuse them on the request side, which includes
   `eval/`. The three statements live in `eval/es_eval/writerside.py`. The read lints name that module beside the
   writer side, with its reason, so the rest of the evaluation stays under the request-side rules.
10. **The recency grid ships one value.** Floor 0.75 with a 336-hour half-life gains +0.0167 on the dev
    time-sensitive slice (n 52), +0.0131 on all of dev (one-sided lower bound +0.0055) and +0.0051 on test. No slice
    of n ≥ 15 loses more than 0.03; the worst is deep-detail at −0.0013. It is the only grid point that passes all
    three tests, so `config/search.toml` changes `recency_half_life_h` from 72 to 336 in this PR (§10.9: "ship the
    best"). The code's default stays the spec's assumed 72, and the floor stays at 0.75. Every fusion, relaxation
    and head-length variant misses its rule, so those settings are unchanged. C stays 200.
11. **Two triggers fire on provisional labels and are recorded, not acted on.** The BM25 gap is +0.0895 (lower bound
    +0.0374), which would open the `pg_textsearch` spike. But `bm25s`'s lists are judged at 0.549 in the top 10,
    because no top-up could join them to the pools. A run counts only at judged@10 ≥ 0.95 (§10.8), so the report
    calls the verdict undecided. The same rule now guards adoption: a variant whose run does not count is never
    adopted, though its rule outcome is still shown. σ is 0.195 against §10.7's 0.13, which grows GS-T to n = 261. Both
    rest on Luna's grades, which count only for tuning now. Each is an open row for the next pass (D-M1.9-10,
    D-M1.9-11), to be confirmed on Opus-labelled unions or after a re-calibration.
12. **The reserve is not read.** Every pass-4 run covers dev and test only: GS-T's 96 queries and GS-K's 320.
   `variant_queries` refuses the reserve before R6 (§10.7).

## Consequences
- GATE-G1 row 3 fails. Row 4 is met only once Opus has labelled the 83 union packets. Until then σ, the BM25 gap and
  the deep-detail trigger stay provisional, and ρ has the GS-K-only reading.
- The recency change alters ranking for queries without a date bound. M1.10's `baseline.json` is built after it,
  from this PR's settings.
- The tuning results rest on pools that the variants' new documents did not join, so a variant that surfaces many
  unjudged documents is under-measured. Each comparison's `judged@10` shows how far.
- The M1.10 recordings, and GS-U's fetch, drafting and confirmations, move to the next pass with the union sitting.
  The union import, the recordings and GS-U all depend on that sitting or come after it.

## Alternatives considered
- **Re-reading repeat agreement as binary agreement (grade ≥ 2):** it would likely pass, but it would read the
  threshold to fit the result. That is a spec amendment, and it is the operator's to make (Q-94: thresholds don't
  move).
- **Repeating with the first run's grouping and order:** it would measure Luna against an identical request. The
  spec's "the same pairs judged twice" is a stability measure, and a fresh grouping is the condition the pools are
  judged under.
- **Opus labelling the whole recall@100 sets for ρ:** thousands of pairs. GS-K alone settles ρ without Luna.
- **Filling `lexeme_df` on S1 before the runs:** it would measure a deployment state that doesn't exist yet, and
  `relax_ndoc` reports the difference anyway.

## Revisit trigger
The union sitting's σ, or the BM25 gap on judged lists, lands on the other side of its line. Or the operator rules
on the repeat-agreement reading, or on ρ's Luna-free reading. Or the union sitting's labels move
a gate figure: the corrected rerank Δ at M3, or a provisional trigger crossing its line.
