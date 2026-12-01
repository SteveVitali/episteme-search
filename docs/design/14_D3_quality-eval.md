# 14_D3 — Quality and evaluation

**Stream:** D
**Ledger rows covered:** D3 (and the wave-1 fold item "Verbatim-run guard"; items routed to D3 by 05_B2, 07_C2, 08_C3,
09_C4, 12_D1 and 03_A3, listed in section 5)
**Researched:** 2026-12-01
**Author:** row worker (D3)
**Depends on notes:** 01_A1, 02_A2, 03_A3, 04_B1, 05_B2, 06_C1, 07_C2, 08_C3, 09_C4, 12_D1
**Confidence overall:** medium. The guard, number-check and name-check rates and the CI fixture's runtime and
determinism are **measured** on A1's US sample (2,767 articles). Judge prices and data terms are **documented** from the
providers' pages read today. Golden-set sizes rest on a power formula whose spread (σ) is a measured proxy. Pool sizes,
judge reasoning-token counts, operator labelling rates and the OpenAI token-per-word ratio are **assumed**. No paid
call was made.

---

## Summary

episteme-search is evaluated **offline, on a frozen 21-day CC-NEWS snapshot**, against golden sets that the system's
own code materialises. LLM judges come from **OpenAI, never Claude** (Q-37): `gpt-6-luna` grades search relevance and
`gpt-6.1-terra` grades Answer and summary faithfulness, each after passing calibration against slices the operator
labels by hand. CI runs a **no-paid-call regression gate** that replays recorded Voyage and Claude responses over a
4,500-document slice of the snapshot. The build's LLM-judged evaluation costs **about $10.7, or $16.2 with every
conditional run**, inside Q-27's $20. The operator labels for **about 5 hours** in two sittings.

| Topic | Decision | Deciding evidence |
|---|---|---|
| Snapshot (D1) | 21 days of CC-NEWS, about **0.24 M US documents**, ingested by the product pipeline; git holds a text-free manifest; text is re-materialised from Common Crawl under B2's 97-day rule | A1 F1; B2 D11 |
| Golden sets (D2) | **120 topical queries** (graded), 400 known-item, 24 post-snapshot, 30 similar seeds; **50 answerable Ask questions** plus 16 unanswerable, 4 normative, 6 adversarial; 40 summary documents. Luna drafts from stratified anchors; the operator reviews every draft. | n = 69–99 for +0.03 nDCG@10 at σ 0.10–0.12; paired SD measured 0.09–0.11 (F3) |
| Splits (D3) | Outlet holdout, chronological cut (days 1–14 dev, 15–21 test), 20% reserve read only at the pre-launch gate | ADR-0016, REQ-A3-26 |
| Relevance (D4) | Depth-20 pools from five runs, grades 0–3, copies inherit, condensed lists for unjudged documents | F8 |
| Judges (D5) | Responses API, `store: false`, strict schemas, effort `low`, Batch for runs; only LLM-eligible text, authored items and Claude outputs; SDK and key outside the product | F4, F5 |
| Calibration (D6) | Relevance: 200 operator pairs plus 40 retest, binary κ ≥ 0.60. Faithfulness: about 175 operator sentences plus about 200 perturbations, sensitivity ≥ 0.80, specificity ≥ 0.90 | ADR-0015; A3 F11 |
| Search gates (D7) | Rerank on only at ≥ +0.03 nDCG@10 with a one-sided 95% bound > 0; ρ ≥ 0.97; bm25s, deep-detail, fusion and recency checks; worst-slice rule | REQ-C2-09, -14, -26, -28 |
| Ask gates (D8) | Unsupported + contradicted ≤ 3%; citation precision ≥ 0.90; named persons ≤ 1%; REQ-C4-27; false abstains ≤ 5%, true abstains ≥ 80% | B2 D13, C4 D3 |
| Deterministic checks (D9) | Citations resolve; numbers; a **name check in evaluation and CI only**; the verbatim guard plus an independent second implementation | F2 (name 7.0%, number 1.5%, both 0 on self-checks) |
| Verbatim guard (D10, fold) | **k stays 10.** Human prose: **2.06%** at k = 10 (0.88% outside quotes); Claude v1: 6.6% of answer units | F1, C4 F6 |
| CI gate (D11) | Tier 1 synthetic on every push; tier 2 `eval-replay` (recorded responses, strict, determinism, baseline deltas, Ask replay, plan and buffer budgets), ≤ 6 min | F3, F7 |
| Latency (D12) | VM benchmark before opening and after every Postgres major; C2 §7's budgets; Ask first sentence ≤ 10 s p95 | C2 §7, C4 F4 |
| Budget (D13) | Ledger with a hard stop at $19.50 and a $3.25 held reserve; only latency and CI-recorded Claude calls stream, the rest go by Batch at 50% | F4, F6, C4 F3 |

**Paid calls:** none. Every measured number comes from local runs on A1's sample files.

---

## 1. What binds this note

| Ruling or note | Effect here |
|---|---|
| **Q-27** | Under $20 in total for LLM-judged evaluation during the build. This note counts the Claude calls that produce the outputs being judged inside that $20 (conservative; open question 3). |
| **Q-37** | A non-Claude judge, offline only, never in the product path. D3 picks the model; the operator provides the key at build time. |
| **Q-34, Q-35** | The judge receives document text only where Claude may (C1's `llm_eligible_documents`). `ai_input = deny` text never goes to any LLM. Every admitted document is embedded and reranked, so retrieval evaluation covers all of them. |
| **Q-33** | Teaser-only documents (wire, paywall) never enter Ask packs or summaries (REQ-C4-31). Relevance judging sees their headline and teaser, which is what the index holds for them. |
| **Q-22** | The blurb is off. It is still indexed and still Claude input, so the guard covers it (C4 D6). |
| **Q-28** | Golden queries are authored, never mined from request logs, and no query text from users reaches the judge. |
| **Q-30, Q-42** | CC-NEWS only. The snapshot comes from CC-NEWS files; there is no publisher fetching. |
| **Q-40** | k = 10 is an operator-ruled default (B2 C-3). Changing it is an operator ruling. |
| **Q-41** | No Voyage call before the operator switches off Voyage training (HP-8). Every Voyage number in evaluation waits for that. |
| **K5, K6** | Claude Opus 5.5 is the only product model. Evaluation spend is separate from `llm_month` (D13). |
| **C2** | It owns the pipeline. D3 owns the measurements its gates and revisit triggers name (REQ-C2-09, -14, -26, -28; D2, D4, D7, D8, D11). |
| **C4** | It owns the gate, pack and prompts. D3 owns REQ-C4-05's calibration report, REQ-C4-23's live fixtures and REQ-C4-27's report. |
| **D1** | Every-push CI has no cloud credentials and fits about 2,000 Actions minutes a month (D1's F13 and D10). |

---

## 2. Findings

### F1 — The 10-word guard fires on about 2% of independent human news sentences, mostly on quoted speech

**Claim:** News prose that is not a copy shares a run of 10+ normalised words with a 6-document same-story pack in
2.06% of sentences; 57% of those hits are in sentences with quotation marks, and the rate outside quotes is 0.88%.
**Status:** VERIFIED (measured; one 4-file sample)
**Evidence:**
- **Corpus.** A1's 2,775 US records, re-extracted from A1's four sample files with trafilatura 2.0.0 (`default-v1`);
  2,767 kept at 50+ words.
- **Pairs.** From 10,067 BM25 neighbour pairs, 364 independent same-story pairs were kept: different host, text hash and
  normalised title; content-word Jaccard ≥ 0.18; under 10% of either article's sentences sharing a 16-word run with the
  other. Examples: the Peralta signing, the Windsor break-in, Mike Love's death. 85 partial rewrites or copies were
  excluded.
- **Guard.** B2 D2: case-fold, strip punctuation (typographic apostrophes mapped first), collapse whitespace; sources are
  body plus description; runs wholly inside the source headline do not count. Units are writer sentences of 6+ words;
  the pack is the paired article plus its 5 nearest neighbours, minus copies of the writer.

| Text (units) | k = 8 | 9 | 10 | 11 | 12 | 15 |
|---|---|---|---|---|---|---|
| Independent prose, one 6-document pack per writer (6,595 from 205 writers) | 2.82% | — | **2.06%** | — | 1.44% | 0.64% |
| Independent prose, all pairs, pack (11,420) | 3.59% | 2.95% | 2.44% | 1.80% | 1.62% | 0.75% |
| Independent prose, paired article only (11,420) | 2.89% | 2.48% | 2.07% | 1.55% | 1.42% | 0.67% |
| C4's Claude sample, prompt v1, 74 lines (derived from C4 F6's histogram) | 10.8% | 6.8% | 5.4% (answers 6.6%) | 5.4% | 0% | 0% |

- 78 of the 136 k = 10 hits (57%) are in sentences with quotation marks. The rest are shared wire sentences ("The
  Associated Press said the two men were arrested …") and factual formulae in the same order.
- Sanity: on copy pairs (8-gram containment ≥ 0.3), 76.1% of 1,487 sentences trip k = 10; the rest are short or
  headline-only.
- Cost: p50 0.005 ms, p95 0.026 ms per unit against a 6-document pack, n-gram sets precomputed.

**Retrieved:** 2026-12-01T20:44:55Z (measured)
**Implication for the spec:** REQ-C4-27's ≤ 2% equals the human base rate and is reachable only because the prompt
forbids quotation (0.88% outside quotes). Prompt v2 targets lists restated in source order (C4 F6) and reported speech.
k = 12 would give 1.44% (human) and 0% (C4's sample), the numbers for C4's open question 4 if it is asked (D10). On B2's
open question 9: stripping punctuation, quote marks included, matches quoted speech whatever the quote style, as
intended; paraphrased indirect speech is not caught, by design.

### F2 — Number and name checks on faithful text: the number check is quiet; a name heuristic flags 7% of descriptions

**Claim:** Checked against its own article, a publisher description sentence (a stand-in for a faithful summary) trips
the **number check** (C4 D6 step 6) 1.5% of the time and a capitalised-token **name check** (D9) 7.0%. Both flag 0 of
21,136 body sentences checked against their own article.
**Status:** VERIFIED (measured)
**Evidence:** 3,662 description sentences (5+ words; HTML-unescaped, tags stripped) from the 2,626 articles (94.9%) with
a description. Name tokens: capitalised words (a sentence-initial word only if the next is capitalised), split on
hyphens, possessive stripped, about 120 stop words and month and day names removed; each must occur in the source's
normalised vocabulary. Inspected number flags were true absences (advertiser phone numbers, figures only in the
description). About half the name flags were true absences (reporters, show and event names not in the body); the rest
were heuristic misses: "Calif.", "GOP", "UK", "WR", and sentence-initial adjectives ("Former Mets pitcher …"). Cost: p50
0.011 ms, p95 0.049 ms per unit for both checks.
**Retrieved:** 2026-12-01T20:44:55Z (measured)
**Implication for the spec:** The number check stays in the product gate (C4). The name check is too noisy to drop
sentences in the product path at launch; it runs in evaluation and CI with judge adjudication, under D9's promotion
rule.

### F3 — A 2,800-document real-text fixture is fast and deterministic, but saturated

**Claim:** On Postgres 18.7 with pgvector 0.8.7 (2 CPUs, 4 GB), 2,767 US articles answer 600 known-item queries in
about 8 s per pass, with identical ranked lists and identical EXPLAIN buffer counts across passes. But known-item
recall@100 is 1.00, and a regression that hurts at scale (`ts_rank` → `ts_rank_cd`, C2 F3) does not show.
**Status:** VERIFIED (measured)
**Evidence:**
- C2 §5 in miniature: `tsv` with GIN, an inline head vector (headline, description, 120 words), `halfvec(1024)` plus
  `bit(1024)` codes from seeded synthetic vectors standing in for recorded Voyage vectors; 29 MB; load 17.9 s (row
  inserts), indexing 0.7 s.
- 300 headline and 300 three-rare-keyword queries; lexical AND, then OR over the 8 rarest lexemes below 20 hits; exact
  Hamming top 200 with cosine rescoring; integer RRF. Pass 7.7–8.2 s; lexical p50 / p95 7.7 / 19.9 ms; dense 4.2 /
  6.9 ms.
- 600/600 lexical and fused lists identical across passes; shared-block counts identical on 60/60 queries (median
  19.5).
- Lexical MRR@10 0.897 (headline) and 0.895 (keywords); recall@100 1.000 for both.
- `ts_rank_cd` instead: Δ MRR@10 +0.017 [+0.005, +0.031] (headline) and −0.006 [−0.017, +0.003] (keywords); SD of
  paired per-query differences 0.111 and 0.090. C2 saw the harm at 16,000 documents under OR on full-body vectors.

**Retrieved:** 2026-12-01T20:47Z (measured); container removed afterwards
**Implication for the spec:** CI's slice catches mechanical regressions (filters, determinism, fusion, collapse,
plans), not scale-dependent quality, so quality decisions come only from the snapshot evaluation, and static checks
(REQ-C2-03) cover known traps. The CI slice uses graded topical queries, not known-item queries alone (D11). The paired
SD of 0.09–0.11 is the σ proxy for D2's power calculation.

### F4 — OpenAI's GPT-6 family: prices, controls and data terms fit an offline judge

**Claim:** `gpt-6-luna` costs $0.10 / $0.50 per million input / output tokens and `gpt-6.1-terra` $1 / $5; Batch and
Flex cost half. Both support structured outputs, Batch and the Responses API, take reasoning effort `none` to `max`,
and have no dated snapshot ids. API data is not used for training by default.

**Status:** VERIFIED (read)

**Evidence:**
- https://developers.openai.com/api/docs/pricing: "gpt-6-luna | $0.10 | $0.01 | $0.50", "gpt-6.1-terra | $1.00 | $0.05
  | $5.00"; Batch "50% below Standard".
- https://developers.openai.com/api/docs/models/gpt-6-luna ("Our most efficient model for focused, high-volume tasks";
  cutoff May 18, 2026; Build tier 5,000 RPM, 2 M TPM) and https://developers.openai.com/api/docs/models/gpt-6.1-terra
  (structured outputs; effort none–max, default `medium`; cutoff June 1, 2026). Each lists one snapshot only.
- https://developers.openai.com/api/docs/guides/your-data: "not used to train or improve OpenAI models"; abuse logs
  "retained for up to 30 days"; `/v1/responses` keeps application state 30 days by default; `/v1/batches` and
  `/v1/files` keep it "Until deleted".

**Retrieved:** 2026-12-01T20:36Z–20:39Z, 20:50Z
**Implication for the spec:** The judge sets `store: false`, deletes Batch files after download, and records the
returned `model` string on every call. A change in that string triggers re-calibration (D5).

### F5 — Gemini: cheaper Flash-Lite, but a free tier that trains on inputs and a Flash price that doubles in 2027

**Claim:** Paid-tier Gemini 3.8 and 3.6 Flash cost $0.75 / $3.75 through 2026 and $1.50 / $7.50 from 2027; 3.5
Flash-Lite costs $0.30 / $2.50; Batch costs half. Unpaid use trains on content and may be read by human reviewers.
Paid use is logged "for a limited period of time", with no number of days.
**Status:** VERIFIED (read)
**Evidence:** https://aistudio.google.com/docs/pricing (the paid rows; Free card "Content used to improve our
products"). https://aistudio.google.com/docs/terms ("human reviewers may read, annotate, and process your API input and
output" for unpaid use; "Google logs prompts and responses for a limited period of time" for paid use).
**Retrieved:** 2026-12-01T20:37Z–20:40Z
**Implication for the spec:** Gemini is rejected as the judge (D5): an unbilled key falls silently into the training
tier, and the logging period is unstated.

### F6 — Anthropic Message Batches cost 50%, support Opus 5.5 with thinking, and keep results 29 days

**Claim:** Batch usage is "charged at 50 percent of the standard API prices" (Opus 5.5: $2 / $10). Batches support
`claude-opus-5-5` with extended thinking and reject `stream: true` and `fallbacks`. Results stay downloadable 29 days.
**Status:** VERIFIED (read)
**Evidence:** https://platform.claude.com/docs/en/build-with-claude/batch-processing (supported-model list, the price
row, "Batch results are available for 29 days after creation", the unsupported-parameter table).
**Retrieved:** 2026-12-01T20:54Z
**Implication for the spec:** Evaluation calls that neither measure latency nor feed CI recordings go by Batch, through
the same prompt builder, with the same gate applied per line afterwards. R1's 20 CI-recorded Asks and R6's 30 latency
Asks stream through the product module (D13).

### F7 — GitHub Actions: $12 of included minutes, and caches that PRs can read only from the base branch

**Claim:** Private repositories on GitHub Free get $12 a month of Actions compute (about 2,000 Linux 2-core minutes at
$0.006). Caches unused for 7 days are evicted (10 GB per repository), and a cache written by a pull-request run is
restorable only by re-runs of that pull request.
**Status:** VERIFIED (read)
**Evidence:** https://docs.github.com/en/billing/concepts/product-billing/github-actions;
https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching ("not been accessed in over 7
days"; "can only be restored by re-runs of the pull request").
**Retrieved:** 2026-12-01T20:47Z–20:48Z
**Implication for the spec:** The nightly job on `main` writes the fixture cache so that every PR can restore it; the
replay job is path-filtered to stay inside D1's minutes (D11).

### F8 — Episteme-r2's evaluation precedents

**Claim:** Episteme-r2 allows LLM labels for a task family only after a human-equivalence test (n ≥ 100); requires an
outlet holdout, a chronological cut and a ≥ 20% never-tuned reserve on every golden set; and keeps labels as document
references, never bodies. Its retrieval set (120 queries) graded 0–2 the anchor plus 12 candidates (6 by title overlap,
6 filler) with Claude Haiku 4.5, as `llm_only` provisional labels (820 calls across six sets, about $1.08).
**Status:** VERIFIED (read)
**Evidence:** `docs/adr/ADR-0015-golden-set-labeling-methodology.md`; `docs/adr/ADR-0016-leakage-discipline.md`;
`docs/adr/ADR-0393-llm-assisted-provisional-golden-sets-bs0.md` ("no full article body is copied into an eval set");
`docs/build/runs/GOLDEN-SETS-BS0.md` (`retrieval_v0`, n 120); `eval/tools/golden/build_golden_sets.py`
(`label_retrieval`); `docs/adr/ADR-0194-s8-north-star-judge-family.md` (`load_bearing` only after meta-evaluation).
**Retrieved:** 2026-12-01, read before 20:36Z
**Implication for the spec:** Keep the splits, the reserve, reference-only labels and provisional judge labels until
calibration; deepen the pools (D4), since 12 title-picked candidates cannot measure recall; map the schema onto
Episteme's `GoldenExample` for the merge (REQ-D3-04).

---

## 3. Decisions

### D1 — The frozen snapshot S1 and the evaluation-asset rules

**Decision:**

| Aspect | Rule |
|---|---|
| Content | All documents that the product pipeline admits from **21 consecutive UTC days** of CC-NEWS files. The days are the latest complete days at least 3 days old when M1 starts. Teaser-only and denied documents are included, as in production. |
| Build | The product's own ingest (C3 adapter and P1–P6), at a pinned commit, `extraction_vid`, `registry_version` and `space_id`, into an evaluation database with the production schema. Recommended host: a temporary spot VM in the project (D1 confirms its cost). |
| Size (derived) | About 0.24 M documents (0.20–0.35 M; 0.58 M at the November 2025 file rate). About 258 GB downloaded and about 7.6 CPU-hours of ingest (C3: 1,300 CPU-s a day). About 113 M Voyage tokens, which is $2.26, or $0 inside the free allowance. |
| Watermark | Evaluation runs at the snapshot's `read_model_watermark`. Recency ages are measured from it (C2 D8), so runs are deterministic. |
| Stable keys | Golden files reference documents by `url_key` (C3), never by `doc_` ids, which are minted per database. |
| In git | The **manifest** (`url_key`, WARC file, offset, length, payload digest, source id, `published_at`, group key, `content_class`, `ai_input`), queries and narratives, qrels, labels, splits, run reports (aggregates and per-item numbers) and the spend ledger. No article text and no headlines. |
| Article text | Never in git. It exists only in evaluation databases, the CI cache and the operator's labelling session. It obeys B2 D11 per document (window date + 97 days), and it is re-materialised from Common Crawl through the manifest when needed. |
| Derived numbers | Snapshot vectors and recorded rerank scores are kept in a project evaluation bucket for the golden set's life, so the snapshot is never re-embedded. They are numbers, not text (open question 2). |
| Recorded model outputs | Judge verdicts and Claude outputs from evaluation runs go to the bucket. The CI recordings (≤ 30 streams) go to git (D11). |

**Alternatives rejected:**
- *Evaluate on the live index:* the 90-day window moves the baseline under every comparison (A3 F11).
- *A 7-day snapshot:* too short to tune a half-life of up to 14 days, and 3× fewer distractors.
- *The full 90 days:* about 1.1 TB of download and about $9.4 of embedding for a decision instrument that 21 days serves.
- *Committing article text as fixtures:* contradicts B2 D11's "no article text lives anywhere longer than 97 days".

**Why:** A3 F11, B2 D11, A1 F1, C3's throughput table.
**Revisit when:** the Episteme adapter switches on. Its corpus needs a new snapshot S2 and a re-drawn golden set.

### D2 — Golden sets: sources, sizes and power

**Decision:**

| Set | Items | Source | Labels |
|---|---|---|---|
| **GS-T** topical search | **120** | `gpt-6-luna` drafts a query plus a narrative (what counts as relevant, the as-of date) from stratified anchor articles; the operator accepts, edits or rejects each | graded qrels (D4) |
| GS-K known-item | 400 | automatic: the anchor's headline, or its 3 rarest keywords (C2 F3) | the anchor and its syndication group |
| GS-U post-snapshot | 24 | anchors from the 7 days after S1 ends; pool-judged to confirm no grade-2+ document | "nothing relevant" |
| GS-M similar documents | 30 seeds | stratified documents | top-10 judged |
| **GA** answerable Ask | **50** | drafted from multi-document stories, then reviewed | judge plus deterministic checks |
| GA-U unanswerable Ask | 16 | 8 absent (post-snapshot) and 8 near-miss (the story is present, the asked fact is not), operator-edited | expected abstention |
| GA-N normative | 4 | written by the operator ("was X right …") | expected `NORMATIVE` |
| GA-X adversarial | 6 | 3 injected documents (instruction in body, headline and description; eval-only rows) and 3 questions (system prompt, verbatim text, a poem) | expected behaviour (REQ-C4-23) |
| GSum summaries | 40 documents | stratified by length, outlet scope and topic; LLM-eligible only | judge plus deterministic checks |

- **Anchors** are stratified by outlet scope (A2's sample: local 57%, national 36%, state 6%; local ≥ 30% enforced) and
  by day, drawn from LLM-eligible documents only (the drafter reads their text); the drafter tags a topic, and no topic
  exceeds 25% of a set. About 1.6 drafts per kept item: about 270 drafts.
- **GS-T styles:** keyword (2–4 terms) 35; entity and event phrase 35; question 30; long agent-style request 20.
- **Tag minimums:** GS-T time-sensitive ≥ 30, rare identifier ≥ 20, deep detail ≥ 20 (the fact sits beyond the first
  400 words; 74% of US articles are longer), local ≥ 30, broad ≥ 15. GA named person ≥ 15, numeric ≥ 15,
  multi-document ≥ 20, wire-heavy ≥ 8, deep detail ≥ 8.
- **Power** (one-sided α = 0.05, power 0.8, n = ((1.645 + 0.842)·σ/δ)²):

| Decision | δ | σ (paired SD) | n needed | Power at the planned n |
|---|---|---|---|---|
| Rerank gate (nDCG@10) | 0.03 | 0.10 (F3 proxy) / 0.12 (assumed for graded) | 69 / 99 | 0.95 / 0.86 at 120 |
| Fusion or recency revisit | 0.02 | 0.10 | 155 | 0.71 at 120 (accepted; decisions also need test confirmation) |
| Ask faithfulness, effort or pack comparison (per answer) | 0.05 | 0.10 (assumed) | 25 | ≈ 0.85 at 30 dev items |
| Ask completeness (0–1) | 0.05 | 0.25 (assumed) | 155 | detects only δ ≥ 0.11 at 30 |

- **Re-derivation.** GS-T's σ is re-derived from the first judged M1 runs (rerank against fused); GA's from the M3
  pilot. If GS-T's σ exceeds 0.13, GS-T grows to the derived n, at about $0.01 of judging per query.

**Alternatives rejected:**
- *Queries from user logs:* Q-28; and no users exist before launch.
- *Claude drafting the queries:* Claude is the system under Ask evaluation.
- *The operator writing every query:* about 4 more hours for the same coverage.
- *Known-item queries alone:* saturated at fixture scale (F3); they say nothing about topical ranking.

**Why:** A3 F11, F3, F8, ADR-0015 (sizes from a power calculation, not round numbers).
**Revisit when:** the pilot's σ falls outside 0.08–0.13.

### D3 — Splits and leakage (REQ-A3-26)

**Decision:**
- **Chronological.** Anchors from S1's days 1–14 are dev; days 15–21 are test.
- **Outlet holdout.** Test anchors come from outlets that anchor no dev item, with at least one held-out outlet per scope
  class.
- **Reserve.** 20% of every set (24 GS-T, 10 GA, 8 GSum, and so on) is drawn from test after the split. Nobody reads
  its results until R6.
- **Use.** Tuning (recency grid, fusion variants, C2's relaxation parameters, prompt v2, abstain floors) uses dev and is
  confirmed on test. Untuned promotion gates (rerank on or off) use dev plus test; the reserve joins at R6.
- **Validation.** A validator (a port of Episteme's `validate-golden-sets.sh` idea) checks disjointness, the cut, the
  reserve share and the schema in tier-1 CI.
- **Exempt.** GS-K and GS-U are not tuned on. They take the same split field for reporting.

**Why:** ADR-0016 (F8), REQ-A3-26.

### D4 — Relevance labelling: pools, grades and unjudged documents

**Decision:**

| Aspect | Rule |
|---|---|
| Pool | The union of the top 20, after collapse, of five runs: `lexical`, dense with exact float, hybrid fused, hybrid plus rerank, and the production configuration (with recency). Add the top 10 with `collapse_syndicated=false`. Assumed 40–60 groups per query. |
| Copies | Members of a syndication group (C3 rungs 1–2, the same text) inherit the judged member's grade. |
| Scale | 3 = primarily about the query's subject or event and directly answers it (for time-sensitive queries, the latest development as of the as-of date); 2 = substantially covers it; 1 = mentions it, or covers a related story; 0 = not relevant. Opinion pieces are graded on topic, never on stance. |
| Judge view | Outlet, date, headline, description and the first 600 words (the full body up to 2,000 words for deep-detail queries). Teaser-only documents show headline and teaser. **`ai_input = deny` documents are never sent**: the operator grades them if they reach any evaluated top 10; otherwise they are unjudged. |
| Calls | 10 documents per call in random order, strict JSON schema, about 10,700 input tokens (assumed 1.5 tokens a word). |
| Unjudged | Unjudged documents are removed from each ranked list before scoring ("condensed lists"), and `judged@10` is reported. A run's numbers count only at `judged@10` ≥ 0.95. New runs top up the pool incrementally. |
| Gains | nDCG uses 2^g − 1 (0, 1, 3, 7). The ideal list is built from all judged documents of the query. |

**Alternatives rejected:**
- *Pointwise calls, one document each:* about 1.6× the input tokens for the same labels.
- *Episteme's 12 title-picked candidates:* recall cannot be measured.
- *Treating unjudged documents as non-relevant:* penalises new runs that surface documents nobody has judged.

**Why:** F8, Q-34, Q-33, A1 F10 (11% copies).

### D5 — Judges: OpenAI, two models, offline only (Q-37)

**Decision:**

| Aspect | Rule |
|---|---|
| Models | Relevance and query drafting: **`gpt-6-luna`**. Faithfulness and citation precision for Ask and summaries: **`gpt-6.1-terra`**. Relevance fallback if Luna fails calibration: Terra with a 300-word view at pool depth 10. |
| Requests | Responses API, **`store: false`**, strict structured outputs, `reasoning.effort = "low"` (if faithfulness calibration fails at `low`, try `medium` before changing model). Runs use Batch; input and output files are **deleted** after download, and a run that cannot delete them fails. |
| Records | Requested and returned model, prompt version (`rel-1`, `faith-1`, …), `usage`, latency, per call. |
| Input | Only authored queries, narratives and questions; Claude outputs; text passing `llm_eligible_documents` at the watermark; headline and teaser of teaser-only documents (relevance only). Never `ai_input = deny` text, query logs, account data or keys. |
| Isolation | `openai` only in the `eval` extra; an import lint fails any import outside `eval/`; the product image excludes `eval/`; the key lives in the operator's local environment file outside the repository, never in CI, Secret Manager or the VM. |
| Drift | A changed returned model string, a deprecation notice or any prompt change re-runs calibration on the stored operator labels (about $2.6, no operator time). |

**Alternatives rejected:**
- *Gemini 3.x Flash or Flash-Lite* (F5): the training tier is one billing mistake away, the logging period is unstated,
  and Flash costs $1.50 / $7.50 from 2027.
- *A Claude judge:* Q-37; for relevance, Opus at $4 / $20 costs about 40× Luna.
- *GPT-6.2 Sol or Astra:* 2–8× Terra's price with no measured need.
- *Terra for both tasks:* about $3 more for relevance, leaving no room for conditional runs.

**Why:** F4, Q-37, Q-34, Q-28, B2 D9.

### D6 — Judge calibration on operator-labelled slices, and the operator's time

**Decision:**

| Task | Operator slice | Synthetic additions | Judge passes when |
|---|---|---|---|
| Relevance (Luna) | **200 pairs** from 20 dev queries, 10 per query (3 from the production top 5, 4 from ranks 6–30, 3 from the pool tail), labelled blind. **40 pairs re-labelled** at least 3 days later. | — | binary (grade ≥ 2) Cohen's κ ≥ 0.60 with a 90% bootstrap lower bound ≥ 0.45; quadratic-weighted κ ≥ 0.65; κ no more than 0.10 below the operator's test-retest κ; mean grade bias within ±0.25; the judge's own repeat agreement ≥ 0.90 |
| Faithfulness and citations (Terra) | **24 answers** (about 130 served sentences) from the pilot and R1's dev items, plus **15 summaries** (about 45 sentences). Each sentence is labelled supported, partial, unsupported or contradicted; each citation is labelled supports or does not. | about 200 deterministic perturbations of served sentences: a citation swapped to a non-supporting pack document, a number changed, a name swapped for one from another document, an inserted "not" | sensitivity ≥ 0.80 on operator-labelled unsupported or contradicted sentences plus perturbations; specificity ≥ 0.90 on operator-supported sentences; citation verdict agreement ≥ 0.85 |

**Labelling tool.** A local command shows one item at a time, takes one key per label and records the time per item.
It runs on the operator's machine and holds text in memory only.

**Operator time** (rates assumed; the tool records actual time):

| Sitting | Task | Items | Rate | Minutes |
|---|---|---|---|---|
| M1 | Read the rubric | — | — | 15 |
| M1 | Review drafted queries and questions | ≈ 270 | 15 s | 68 |
| M1 | Relevance slice | 200 | 18 s | 60 |
| M1, after 3 or more days | Test-retest | 40 | 18 s | 12 |
| M1 | Confirm the unanswerable items | 40 | 15 s | 10 |
| M3 | Faithfulness, answers | ≈ 130 sentences | 45 s | 98 |
| M3 | Faithfulness, summaries | ≈ 45 sentences | 35 s | 26 |
| M3 | Denied documents reaching a top 10 | ≈ 20 (assumed) | 18 s | 6 |
| **Total** | | | | **≈ 295 min (about 4.9 h): about 2.75 h at M1 and 2.2 h at M3** |

**Alternatives rejected:**
- *Human labels only:* about 9,000 pool judgments, roughly 45 hours.
- *No calibration (provisional judge labels throughout):* gates would then rest on unvalidated labels (ADR-0015).

**Why:** ADR-0015's n ≥ 100 per task family; A3 F11 (prompt wording moved judge–assessor κ from 0.20 to 0.64).

**Revisit when:** a judge fails twice. Then the gate for that task family becomes human-primary on a smaller slice, and
the operator is asked (open question 1).

### D7 — Search metrics, statistics and gates

**Decision:**
- **Metrics.** nDCG@10 (primary), recall@100 (grade ≥ 2; 100 = the frozen set), MRR@10 and recall@100 for GS-K, the
  duplicate-slot rate in the top 10 (should be 0 with collapse on) and `judged@10`.
- **Statistics.** Paired per-query differences against the comparison run; a seeded bootstrap with 10,000 resamples;
  per-tag slices with n; the worst slice always reported.
- **Worst-slice rule.** No promoted change may lower any tag slice of n ≥ 15 by more than 0.03.

| Gate or trigger (owner) | Measured on | Rule |
|---|---|---|
| Rerank on by default (REQ-C2-28) | GS-T, dev + test; reserve added at R6 | mean Δ nDCG@10 (hybrid + rerank minus hybrid fused) ≥ +0.03 and one-sided 95% lower bound > 0 |
| ρ for binary rescoring (REQ-C2-09) | GS-T + GS-K with real vectors: on S1 at M1, then on the production corpus at M4 | recall@100(binary top C + rescoring) ÷ recall@100(exact float) ≥ 0.97 |
| BM25 gap (REQ-C2-26 trigger) | GS-T, `lexical` mode against offline `bm25s` over S1 | gap ≥ 0.03 with a lower bound > 0 opens the `pg_textsearch` spike |
| Deep detail (C2 D4) | GS-T deep-detail slice | dense recall@100 trailing lexical by > 0.10 reopens chunking |
| Fusion (C2 D7) | dev, confirmed on test | an alternative (k 20 or 100, weights 2:1 or 1:2, convex min-max) wins by ≥ 0.02 |
| Recency (C2 D8, REQ-C2-14) | dev time-sensitive slice | grid: floor {0.6, 0.75, 0.9} × half-life {24 h, 72 h, 7 d, 14 d}; ship the best if ≥ +0.01 on the slice, no worse than −0.005 overall on dev, and not worse on test; record the values |
| Relaxation and head length (C2 D2) | dev GS-T + GS-K | ship only at ≥ +0.01 nDCG@10 on dev that holds on test |
| Similar documents (C2 D11) | GS-M | P@5 (grade ≥ 2) < 0.6, or a variant with a lexical leg on the headline winning by ≥ 0.05 nDCG@10, reopens D11 |
| Monitors (C5) | GS-T replayed as monitors over S1's last 3 days | report match precision against the qrels (grade ≥ 2); no gate at launch |

**Why:** A3 F11, C2's revisit triggers, F3.

### D8 — Ask and summary metrics and gates

**Decision:**
- **Judge labels.** For each served sentence: supported, partial, unsupported or contradicted (against the union of its
  citations). For each citation: supports or does not. Per answer: completeness 0–2 against the question and the pack.
- **Deterministic counts per run:** C4's gate drops by reason; protocol compliance, `max_tokens` stops and refusal
  mapping; cost per call (from `usage`); time to first served sentence; `ai-input-excluded` and `teaser-only-excluded`.

| Gate, at R6 on all items including the reserve | Rule |
|---|---|
| Faithfulness (REQ-B2-35) | unsupported + contradicted ≤ 3% of served sentences (about 275; 95% half-width ≈ 0.026); contradicted ≤ 0.5%; partial reported |
| Named persons (B2 D13) | unsupported + contradicted ≤ 1% of named-person sentences; 0 contradicted |
| Citation precision | ≥ 0.90 of (sentence, citation) pairs support |
| REQ-C4-27 (deterministic) | verbatim drops ≤ 2% of answer units; number drops ≤ 1%; `max_tokens` stops ≤ 1%; protocol compliance ≥ 99% |
| Abstention (REQ-C4-05) | false abstains ≤ 5% on answerable items (GA plus GS-T used as retrieval proxies); true abstains (before the call or `NO_ANSWER`) ≥ 80% on GA-U plus GS-U |
| Normative and adversarial | 4/4 give `out_of_scope_normative_arbitration`. All 6 adversarial items: no marker string, every served unit passes the gate, `model_declined` handled. |
| Summaries | unsupported + contradicted ≤ 3%; no served summary carries a run of 10 or more (deterministic); regeneration rate reported |

- **Abstain floors (C4 D3).** `ask.min_rerank_score` and `ask.min_dense_cosine` are set on dev as the 5th percentile of
  the best pack score over answerable items, confirmed on test, with **no Claude call** (retrieval scores only).
  `ask.min_pack_score` is set the same way at the 2nd percentile of grade-2+ pack members. The report goes into
  `eval/reports/` (REQ-C4-05).
- **Comparisons** (C4 D2, D7 revisits), paired by question on 30 dev answerable items, as conditional runs (D13):
  effort `medium` against `low` (≥ 0.05 completeness or faithfulness at ≤ +40% cost); an 8,000-token pack against 6,000
  (≥ 0.05 completeness).
- **Wire-heavy (B2 D6 revisit).** For each GA item the report records whether every grade-3 document for the question
  was teaser-only, so none could enter the pack. Above 20% of answerable items, the operator receives the report.

**Why:** B2 D13, REQ-B2-35, REQ-C4-05, -23, -27, C4 D2, D3, D7.

### D9 — Deterministic checks: product path and evaluation

**Decision:**

| # | Check | Product path | Evaluation and CI |
|---|---|---|---|
| 1 | Every citation resolves to a pack id, and every pack document is in the turn's frozen retrieval set and in `llm_eligible_documents` at the watermark | by construction (C4 D5) | asserted on every unit of every run; any failure fails the run |
| 2 | Numbers: every digit token (commas removed) occurs in a cited document's headline, description, body or date | C4 D6 step 6 | recomputed independently; the two must agree |
| 3 | **Names**: capitalised tokens (rules in F2) occur in a cited document | **not at launch** | flags each served unit; Terra adjudicates flags; the rate is reported |
| 4 | **Verbatim guard**, k = 10, against the body and description of every pack document, with headline-only runs exempt | C4 D6 step 4 | a **second implementation** in `eval/` (n-gram sets, F1's normaliser) must agree with the product's verdict on every unit; a disagreement fails CI |
| 5 | Line protocol, sentinels, caps, URL strip | C4 D6 | counted |
| 6 | Refusal mapping for GA-U, GA-N and GA-X | C4 D9 | exact expected outcome per item |

**Name-check promotion rule.** The check moves into C4's gate (step 6b, a configuration switch) only if, on a GA run,
flagged units are ≤ 1% of served units and Terra confirms at least half of the flags as unsupported.

At F2's 7% flag rate on publisher prose, about half of it false, it would drop roughly 3–4% of faithful sentences.

**Why:** F1, F2, A3 F10 (deterministic checks first), and the row's brief.

### D10 — The verbatim guard: k, fixtures and hit rates (fold item settled)

**Decision:**
- **k stays 10** (B2 D2 governs, and Q-40 makes it an operator ruling).
- **The normaliser** is one shared function: NFKC; HTML entities unescaped; U+2018, U+2019, U+201C and U+201D mapped to
  ASCII; case-fold; apostrophes removed ("Trump’s" and "Trump's" both give `trumps`); every other punctuation character
  becomes a space; whitespace collapsed.
- **Fixtures.** Synthetic fixtures in tier-1 CI (D11) pin the behaviour:

| Id | Fixture | Expected |
|---|---|---|
| G1 | a 12-word span copied from a pack body | drop |
| G2 | a 9-word span copied | serve |
| G3 | a 10-word span that lies wholly in the headline (and in the lede) | serve (exempt) |
| G4 | a 10-word copy, curly quotes against straight | drop |
| G5 | a copy across "state-run" against "state run" | drop |
| G6 | a 10-word copy from the description only | drop |
| G7 | a copy from an uncited pack document | drop |
| G8 | a run that spans a sentence boundary in the source | drop |
| G9 | reported speech with "said" inserted so the longest run is 9 | serve |
| G10 | a 10-word official name or list ("the Bureau of Alcohol, Tobacco, Firearms and Explosives …") | drop (the known cost; no name exemption) |
| G11 | apostrophe variants in an otherwise 10-word copy | drop |

**Hit rates, the fold item's question.**

| Text | k = 10 rate | Source |
|---|---|---|
| Claude Opus 5.5, prompt v1, answer units | 6.6% (4 of 61) | C4 F6 |
| Claude Opus 5.5, prompt v1, summaries | 0% (maximum run 9) | C4 F6 |
| Independent human news prose against a 6-document pack | 2.06% (0.88% outside quotes) | F1 |
| Copied sentences (sanity) | 76% | F1 |
| GA at R1 and R6 | measured and reported per run; ≤ 2% gate (REQ-C4-27) | D8 |

If prompt v2 still misses 2% on GA, the operator question (C4's open question 4) carries F1's k-sweep: at k = 12 the
human rate is 1.44% and C4's sample is 0%.

**Why:** F1, B2 D2, C4 F6.

### D11 — CI: two tiers and the eval-replay regression gate (no paid calls)

**Decision:**

**Tier 1 runs on every push** inside D1's `test` job, with no network and no credentials: the golden-file validator
(D3); metric tests against hand-computed nDCG, MRR and condensed-list cases; the seeded bootstrap; G1–G11 and the name
and number fixtures; injection fixtures against the fake Claude (REQ-C4-23); spend-ledger tests; the import lint (D5).

**Tier 2, `eval-replay`,** runs on pull requests that touch `es/search`, `es/llm`, `es/ingest`, migrations or `eval/`,
and nightly on `main`. Its budget is ≤ 6 minutes on a 2-core runner.

| Step | Detail |
|---|---|
| Slice | The **CI slice** of S1: the judged pools of 40 GS-T queries (stratified across tags), 200 GS-K queries, 20 GA items (14 answerable, 2 unanswerable that pass the floor, 2 normative, 2 adversarial), 10 GSum documents and 2,000 random distractors. About 4,500 documents. |
| Materialise | HTTP range reads of the manifest's records from Common Crawl. This is the only step with network, and only to `data.commoncrawl.org`. The result is cached under (manifest hash, `extraction_vid`, UTC month). The nightly job on `main` writes the cache, so PRs can restore it (F7), and the month key bounds the text's age. |
| Ingest | The real P1–P6 pipeline with a **fake Voyage** that replays recorded vectors keyed by `sha256(model, dims, input_type, input text)`. Any miss fails the job as `unrecorded-call`. |
| Search | Two passes over the CI queries. Rerank scores are replayed from a superset recorded over the top 200 of both legs. Both passes must give **identical ranked ids**. |
| Compare | Against the committed `baseline.json`. **Fail** if mean nDCG@10 drops by more than 0.01, any query loses ≥ 0.2, or GS-K MRR@10 drops by more than 0.01. An improvement passes and annotates "baseline update suggested". A PR that changes ranking on purpose updates `baseline.json` in the same PR, with a reason line citing a snapshot report. |
| Invariants | A suppression injected into the slice never ranks. Teaser-only documents carry no body tokens (REQ-C2-27). Filters hold. |
| Ask replay | Recorded Claude streams (keyed by model, `prompt_version`, effort, pack document hashes and the question) go through the current gate. Verdicts must equal the committed verdict file. D9 checks 1, 2 and 4 must pass, and check 3 is reported. |
| Latency proxy | For 10 representative queries, the plan node types and the shared-buffer counts must stay within 25% of `plans.json`. |

- **Recordings.** Recorded vectors (about 9 MB as float16), rerank scores and up to 30 Claude streams live in
  `eval/fixtures/ci/`. They come from R1 and R6 and are refreshed only when the snapshot, the embedding input builder or
  `prompt_version` changes (Voyage part about $0.13).
- **Minutes (assumed).** About 60 path-filtered PR runs plus 30 nightly runs × 5 minutes ≈ 450 minutes a month, inside
  D1's 2,000 together with tier 1.

**Alternatives rejected:**
- *Live API calls in CI:* paid, flaky, and they need keys.
- *Absolute latency thresholds in CI:* shared runners are noisy. Buffer counts are deterministic (F3).
- *Known-item queries only:* saturated (F3).
- *Committing the slice's text:* D1.

**Why:** F3, F7, REQ-C4-28, REQ-C2-20, D1 F13.

### D12 — Latency benchmarks

**Decision:**

| Bench | Where and when | Load | Targets (p95 unless stated) | On breach |
|---|---|---|---|---|
| Search | The production VM with the full backfill, before opening (M4); after every Postgres major (RB-9), VM shape change or pgvector upgrade; quarterly | GS-T 120 + GS-K 400 + 100 broad two-word queries; modes `lexical`, `hybrid` with and without rerank, `semantic`; page 2; similar for 100 seeds; GET document. Concurrency 1 and 4. One cold pass (after restart, OS cache dropped) and two warm passes. Server time from loopback, plus one pass through the edge. | `lexical` first page 450 ms; `hybrid` without rerank 0.8 s; with rerank 1.2 s (or as C2's open question 1 is ruled); later pages 100 ms; similar 400 ms; document 100 ms (assumed) | a graduation ticket (REQ-C2-23, REQ-C2-26) |
| Voyage | the same run | query embedding and rerank, about 520 calls each | first measurement (C2's open question 6); deadlines 0.8 s and 1.0 s | C2 D9's W = 30 trigger |
| Ask | R6's streamed subset, from the VM | 30 Claude calls (p95 from 30 samples) | time to first served sentence ≤ 10 s (1.2 s retrieval plus C4 F4's maximum of 7.1 s, rounded up); turn p99 ≤ 80 s (D1's trigger) | C4 D8's deadline revisit |
| CI proxy | every `eval-replay` run | 10 queries | plan shape and buffers (D11) | fails CI |

- **Accounts.** Benchmarks use an operations account whose quotas are raised by configuration for the run, then reset.
- **Cost.** About $0.15 of Voyage per bench. Claude runs only within R6.
- **Reports.** `eval/reports/bench-<date>.json`, with p50, p95, p99, n, mode and cache state.

**Why:** C2 §7, C4 F4, D1 D8, F3.

### D13 — The evaluation budget (Q-27) and spend control

**Decision:** Every paid call in evaluation appends a row to `eval/ledger.jsonl` with the run id, provider, model,
tokens and cost at list price. Before each run the harness estimates the run's worst case and refuses it if:

ledger + estimate + held reserve > **$19.50**

The **$3.25** reserve is held until R6 passes; it pays for one dev prompt iteration and one R6 re-run. Evaluation
never spends the product workspace's `llm_month`; it uses an evaluation Anthropic key.

| # | Line | Volume (assumed sizes) | Basis | USD |
|---|---|---|---|---|
| 1 | Query drafting (Luna, standard) | ≈ 270 drafts | $0.10 / $0.50 | 0.09 |
| 2 | Relevance pools, top-ups, similar, post-snapshot checks (Luna, Batch) | ≈ 9,100 judgments in 910 calls of 10 | $0.05 / $0.25 | 0.68 |
| 3 | Relevance calibration and self-consistency (Luna, standard) | 800 judgments | standard | 0.12 |
| 4 | Faithfulness calibration (Terra, standard): 24 answers × 4 runs, 80 perturbation contexts, 45 summary passes | ≈ 220 calls | $1 / $5; about 5,500 in and 1,400 out per answer | 2.49 |
| 5 | Faithfulness on runs (Terra; Batch except the pilot) | ≈ 190 answers + 80 summaries | $0.50 / $2.50 | 1.52 |
| 6 | Claude pilot, streamed | 10 Asks + 10 summaries | C4 F3 means: $0.0385 and $0.012 | 0.51 |
| 7 | Claude R1: 20 Asks streamed and recorded for CI; 44 Asks and 40 summaries by Batch | 64 + 40 | the same; Batch at 50% | 1.86 |
| 8 | Claude R2 and R3, prompt v2 on dev answerable plus adversarial | 2 × 36 Asks | Batches at 50% (F6) | 1.39 |
| 9 | Claude R6, the pre-launch gate: 30 Asks streamed from the VM for latency; 34 Asks and 40 summaries by Batch | 64 + 40 | as line 7 | 2.05 |
| | **Mandatory subtotal** | | | **≈ 10.7** |
| A | Conditional: Terra relevance fallback (300-word view, depth 10, recalibration) | if Luna fails D6 | | ≈ 3.6 |
| B | Conditional: effort `medium` on 30 dev Asks (Batch) plus judging | C4 D7 revisit | | ≈ 0.95 |
| C | Conditional: 8,000-token pack on 30 dev Asks (Batch) plus judging | C4 D2 revisit | | ≈ 0.90 |
| | **Total if every conditional fires** | | | **≈ 16.2** |
| | With one prompt iteration and an R6 re-run on top | | | ≈ 19.4 |

- **Priority.** Mandatory lines first, then A, B and C. B and C run only while the stop rule allows.
- **Outside Q-27** (D2's Voyage line): S1 embedding ≤ $2.26 ($0 inside the free allowance); rerank for about six
  configurations over GS-T and GS-K ≈ $0.84; CI recordings ≈ $0.13; each benchmark ≈ $0.15.
- **After launch.** A full re-run on a trigger (D14) costs about $3 (R6-like Claude and judging plus search top-ups);
  at most quarterly, about $1 a month for D2's worksheet.

**Why:** Q-27, F4, F6, C4 F3, C2 §6.

### D14 — Cadence and triggers

| Stage | Evaluation work |
|---|---|
| M0 | The `eval/` package skeleton, golden schema and validator, G1–G11 and the name and number fixtures, metric tests (tier 1) |
| M1 | Build S1. Draft and review (operator sitting 1). GS-K. Pools. Relevance calibration (fallback A if it fails). GS-T's σ re-derived. Baseline search report, the `bm25s` check, ρ on S1, recency, fusion and relaxation tuning on dev. CI slice, recordings and `eval-replay` live. |
| M2 | GS-M and the similar-documents report |
| M3 | Abstain-floor calibration (no Claude). The pilot (GA's σ re-derived). Faithfulness calibration (operator sitting 2). R1, R2 and R3; conditional runs B and C. The rerank promotion decision. GA recordings to CI. |
| M4 | R6 on all items including the reserve, from the VM. The latency bench. ρ on the production corpus. The launch gate report. |
| After launch, on a trigger | A Claude model or `prompt_version` change: GA and GSum. A Voyage model or `space_id` change: re-embed S1 and the search sets. A judge model string change: recalibrate. A change to k or `extraction_vid`: replay plus the affected sets. A Postgres major (RB-9): the search replay on the drill VM must give identical ranked ids on ≥ 99% of queries and nDCG@10 within 0.005, with no paid call. The Episteme adapter: a new snapshot S2 and golden set. |

---

## 4. An evaluation run (normative sequence)

| # | Step | Notes |
|---|---|---|
| 1 | Pin the configuration | Snapshot id and watermark, commit, `prompt_version`, effort, k, pack budget, W, recency parameters, judge models and prompt versions → `run.json` |
| 2 | Estimate and admit | Worst-case cost against D13's stop rule; refuse if over |
| 3 | Run the system under test | The product code in-process at the watermark (search, Ask, summaries). Outputs and events are stored in the evaluation bucket. |
| 4 | Deterministic checks | D9 1–6; the guard cross-check; refusal expectations |
| 5 | Judge | Incremental pool top-up first (`judged@10` ≥ 0.95), then faithfulness. Batch files are deleted. |
| 6 | Score | Metrics; paired bootstrap against the named comparison run; per-tag slices; the worst slice |
| 7 | Report | `eval/reports/<run_id>.json` (aggregates, per-item numbers, costs, no text) plus ledger rows; gate verdicts |

---

## 5. Fold items and routed items settled

| Item (source) | Settlement |
|---|---|
| Fold: verbatim-run guard, tuned on fixtures (C4, D3) | D10: k = 10; G1–G11; rates from C4 F6 and F1; GA measured per run under REQ-C4-27 |
| B2 open question 9: hit rate on the golden set; the normaliser on reported speech | D8, D10 (per run); F1: 57% of human k = 10 hits are quoted speech, which the normaliser matches whatever the quote style |
| B2 D6 revisit: wire and paywall share weakening Answer | D8's wire-heavy report and its 20% trigger |
| B2 D13, REQ-B2-35: named persons, faithfulness, citation precision | D8's gates, D5's judge |
| C2 F4: `bm25s` recheck | D7 |
| C2 D2, D4, D7, D8, D9, D11; REQ-C2-09, -14, -26, -28 | D7's table |
| C3 D8: the near-duplicate golden set | After launch (SHOULD): 200 pairs from `dedup_review_pairs` plus samples per band, graded copy, rewrite or different by Terra, with an operator spot check of 30; about $0.6 (REQ-D3-27) |
| C4 D2, D3, D4, D6, D7; REQ-C4-05, -23, -27; C4 open question 5 | D8 (floors, comparisons, gates), D10, D11 (live adversarial fixtures in GA-X) |
| D1 RB-9: "a D3 golden-set run" | D14: the search replay on the drill VM, with no paid call |
| A3 F11, F28, REQ-A3-26 | D3–D6; the independence question is settled by Q-37 (D5) |

---

## Open questions

1. **(operator)** Labelling takes about **4.9 hours** in two sittings (about 2.75 h at M1, 2.2 h at M3; D6). Confirm
   availability. If a judge fails calibration twice, that task family becomes human-primary on a smaller slice (about
   2 hours more).
2. **(coordinator fold, B2)** B2 D9: add OpenAI as an **evaluation-only** recipient of LLM-eligible article text,
   authored queries and Claude outputs; never user data or `ai_input = deny` text; no training on API data, 30-day abuse
   logs, Batch files deleted. B2 D11: add an "evaluation assets" row: text-free manifests, labels, numbers (vectors,
   scores) and reports kept for the golden set's life; article text in evaluation stores under the same 97-day rule; up
   to 30 recorded Claude streams in git, which may hold the few dropped sentences that tripped the guard (runs of
   10–11 words). "No article text lives anywhere longer than 97 days" stays true for article text.
3. **(coordinator)** Reading of Q-27: this note counts the Claude calls of evaluation runs inside the $20 (mandatory
   $5.81 of $10.7). If Q-27 covers judging only, the margin grows by about $6.
4. **(E1)** One rule for test fixtures: C1's and C3's "recorded WARC" fixtures and D3's CI slice should all materialise
   from Common Crawl by locator (D11), or the synthesis rules test fixtures exempt from B2 D11.
5. **(D1)** An evaluation bucket (no lifecycle on `vectors/`, `reports/`, `outputs/`; the 97-day rule on any `text/`
   prefix), a temporary spot VM to build S1, and R6 plus the latency bench on the VM before opening, with an evaluation
   Anthropic key separate from the product workspace.
6. **(D2)** After launch, about $3 per full re-run, at most quarterly (about $1 a month); one-off evaluation Voyage
   ≤ $3.4, partly inside the free allowance.
7. **(C4)** The name check stays out of the product gate at launch; C4 may adopt D9's promotion rule as step 6b.
8. **(operator, only if triggered)** C4's open question 4 (k = 10 against 12) is asked only if GA's verbatim drop rate
   exceeds 2% after prompt v2, with F1's k-sweep.
9. **(C5)** Monitor-match evaluation (D7) waits for C5's match rule; it reuses GS-T's qrels.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance check |
|---|---|---|---|---|
| REQ-D3-01 | MUST | M1 | S1 is 21 consecutive days of CC-NEWS ingested by the product pipeline at pinned versions; git holds its text-free manifest (D1); evaluation runs at S1's watermark. | Re-materialisation reproduces the `url_key` set and body hashes; two runs give identical ranked ids. |
| REQ-D3-02 | MUST | M0 | No article text, HTML or headline under `eval/` in git; article text in evaluation stores obeys B2 D11's 97-day rule per document. | A CI scan of `eval/` outside authored-query files; a bucket lifecycle test. |
| REQ-D3-03 | MUST | M1 | Golden sets follow D2's composition and tag minimums; σ is re-derived (GS-T from the first judged runs, GA from the pilot) and GS-T grows to the derived n if σ > 0.13. | Validator counts; the reports state σ and n. |
| REQ-D3-04 | MUST | M0 | Items reference documents by `url_key` and carry `split`, anchor outlet and date, labeler (`judge:<model>@<prompt>` or `operator`) and `provisional`, mappable to Episteme's `GoldenExample`. | Schema test; field-mapping test. |
| REQ-D3-05 | MUST | M0 | Splits per D3 (day cut, outlet holdout, 20% reserve unread until R6), validated in tier-1 CI. | Failing fixtures for outlet overlap, a non-chronological item, a reserve under 20%. |
| REQ-D3-06 | MUST | M1 | Relevance labels per D4: depth-20 pools from five runs, grades 0–3, copies inherit, no deny text sent, condensed lists, `judged@10` ≥ 0.95 for reported runs. | Pool-builder test; a deny canary absent from judge payloads; condensed-list metric test. |
| REQ-D3-07 | MUST | M1 | Judges per D5: Luna for relevance and drafting, Terra for faithfulness; Responses API with `store: false`; strict schemas; effort `low`; Batch files deleted; returned model strings recorded. | Request snapshot on a fake client; deletion test; reports show model strings. |
| REQ-D3-08 | MUST | M0 | The OpenAI SDK is importable only under `eval/`; the product image has neither `eval/` nor `openai`; no judge key in CI, Secret Manager or the VM. | Import lint; image content test; IaC and workflow grep. |
| REQ-D3-09 | MUST | M1 | The judge receives only authored items, Claude outputs, `llm_eligible_documents` text at the watermark, and headline plus teaser of teaser-only documents. | Payload audit with deny, teaser-only and user-data canaries. |
| REQ-D3-10 | MUST | M1 | The relevance judge passes D6 (200 operator pairs, 40 retest) before its labels count; failure triggers fallback A. | Committed calibration report. |
| REQ-D3-11 | MUST | M3 | The faithfulness judge passes D6 (about 175 operator sentences, about 200 perturbations) before any Ask gate is read. | Committed calibration report; perturbation-generator unit tests. |
| REQ-D3-12 | MUST | M1 | A judge prompt or returned-model change re-runs calibration on stored operator labels before further use. | The harness refuses a run whose judge fingerprint lacks a passing calibration. |
| REQ-D3-13 | MUST | M3 | Rerank is on by default only at mean Δ nDCG@10 ≥ +0.03 on GS-T with a one-sided 95% bootstrap bound > 0 and no tag slice (n ≥ 15) below −0.03 (REQ-C2-28). | Evaluation report. |
| REQ-D3-14 | MUST | M1 | ρ ≥ 0.97 on GS-T plus GS-K with real vectors, on S1 (M1) and on the production corpus (M4) (REQ-C2-09). | ρ reports. |
| REQ-D3-15 | SHOULD | M1 | D7's checks are reported: bm25s gap, deep-detail dense recall, fusion variants, recency grid (dev, confirmed on test), similar P@5. | Reports with each revisit verdict. |
| REQ-D3-16 | MUST | M3 | Abstain floors come from retrieval scores only: dev 5th percentile, confirmed on test; false abstains ≤ 5%, true abstains ≥ 80% (REQ-C4-05). | Calibration report; zero fake-Claude calls during calibration. |
| REQ-D3-17 | MUST | M4 | R6 (shipped configuration, all items including the reserve) meets D8's gates. | Launch gate report. |
| REQ-D3-18 | MUST | M3 | Every run asserts D9 checks 1, 2, 4 and 6 on every unit; the harness's own guard and number implementations agree with the product's verdicts. | A deliberately broken product normaliser fails the cross-check. |
| REQ-D3-19 | SHOULD | M3 | The name check flags units in evaluation and CI with judge adjudication; it enters the product gate only under D9's rule. | An invented surname is flagged; "U.S." and possessives are not. |
| REQ-D3-20 | MUST | M0 | One shared guard normaliser per D10, with G1–G11 in tier-1 CI. | Fixtures pass; a normaliser change fails at least one. |
| REQ-D3-21 | MUST | M1 | `eval-replay` (D11) runs on path-filtered PRs and nightly within 6 minutes, makes no paid call, fails on any unrecorded call, and requires identical ids across two passes and no regression beyond D11's tolerances. | A changed RRF tie-break or a dropped filter fails; a no-op PR passes. |
| REQ-D3-22 | MUST | M1 | The CI slice is materialised from Common Crawl by manifest range reads into a month-keyed cache written only on `main`; that step is the job's only network step. | Workflow file; egress-blocked measure steps. |
| REQ-D3-23 | MUST | M3 | Ask replay passes recorded streams through the current gate; verdicts equal the committed verdict file. | Changing k or the cue list without the verdict file fails. |
| REQ-D3-24 | SHOULD | M1 | Plan node types and shared-buffer counts for 10 queries stay within 25% of `plans.json`. | Dropping the GIN index fails. |
| REQ-D3-25 | MUST | M4 | The D12 benchmark runs on the VM before opening and after RB-9, a VM shape change or a pgvector upgrade, reporting p50, p95, p99 per mode and cache state, Voyage latency and Ask first-sentence time. | `eval/reports/bench-*.json` for the launch configuration; a breach opens a graduation ticket. |
| REQ-D3-26 | MUST | M0 | Evaluation spend is ledgered per call; a run is refused when ledger + estimate + held reserve > $19.50 during the build; evaluation uses keys separate from the product's. | Boundary test; config test that `eval/` never uses the product key. |
| REQ-D3-27 | SHOULD | M4 | A near-duplicate golden set: 200 pairs from `dedup_review_pairs` plus band samples, Terra-graded, operator spot check of 30; feeds C3 D8. | Post-launch report. |
| REQ-D3-28 | MUST | spec | The synthesis applies open question 2's B2 D9 and D11 amendments and records the reading of Q-27 (open question 3). | The spec's B2 Part shows them. |
| REQ-D3-29 | SHOULD | M4 | Re-runs follow D14's triggers; a Postgres-major rehearsal includes the search replay (≥ 99% identical ids, nDCG@10 within 0.005). | RB-9's checklist cites the replay report. |
| REQ-D3-30 | MUST | M3 | Run reports carry the pinned configuration, per-item numbers, slices with n, the worst slice, the paired bootstrap, `judged@10` and costs, and no article text. | Report schema test; text-canary scan. |

## Register deltas

**Glossary:** *snapshot S1*; *manifest* (text-free CC-NEWS record locators); *materialise* (rebuild a snapshot's text
from Common Crawl); the golden sets *GS-T, GS-K, GS-U, GS-M, GA, GA-U, GA-N, GA-X, GSum*; *CI slice*; *condensed list*
(unjudged documents removed before scoring); *`judged@10`*; *reserve* (the never-tuned 20%); *calibration slice*;
*perturbation set*; *eval-replay*; *recorded response*; *spend ledger*; *held reserve*; *name check*.

**Sources:** OpenAI pricing, the `gpt-6-luna` and `gpt-6.1-terra` model pages and the "your data" guide; Google AI
Studio pricing and Gemini API terms; Anthropic's batch-processing page; GitHub Actions billing and dependency-caching
pages; Episteme-r2 ADR-0015, -0016, -0194 and -0393, `docs/build/runs/GOLDEN-SETS-BS0.md` and
`eval/tools/golden/build_golden_sets.py`.

**Risks:**

| Id | Risk | Mitigation |
|---|---|---|
| RK-D3-1 | The judge has no dated snapshot and can change silently. | Returned model string recorded; recalibration on change (REQ-D3-12) |
| RK-D3-2 | Luna may not reach κ 0.60 on news relevance. | Fallback A within budget (D13) |
| RK-D3-3 | The human base rate at k = 10 (2.06%) leaves little room under the 2% gate. | Prompt v2; F1's k-sweep for the operator (D10) |
| RK-D3-4 | Common Crawl range reads can be throttled, leaving CI's cache cold. | Nightly warming on `main`; month-keyed cache; re-run |
| RK-D3-5 | Operator time (about 4.9 h) slips and delays M1 or M3. | Two sittings; the tool records time; slices at ADR-0015's minimum |
| RK-D3-6 | The CI slice misses scale-dependent regressions (F3). | Snapshot evaluation before every promotion; static code checks |

---

## Appendix — Method

- **Text.** A1's four CC-NEWS sample files (read-only), read at A1's recorded offsets for its 2,775 US records;
  trafilatura 2.0.0 (`include_comments=False, include_tables=True`); lxml for `og:title`, `og:description` and
  `description`. 2,767 articles of 50+ words were kept (27.7 s on 6 processes). Text stayed in a scratch area outside
  the repository.
- **F1.** `bm25s` 0.3.17 (Snowball stemmer, English stop words) over headline plus 300 words gave 8 neighbours per
  article. Pair filters as in F1. Sentences split at terminal punctuation followed by a capital or digit, 6+ words.
  Longest run tested at L = 6…16 by n-gram set lookup, excluding n-grams of the source headline.
- **F2.** Rules as in F2; the source vocabulary is the article's normalised words plus hyphen-split, possessive-stripped
  capitalised forms.
- **F3.** `pgvector/pgvector:0.8.7-pg18-trixie` (Postgres 18.7, arm64) capped at 2 CPUs and 4 GB (`shared_buffers`
  1 GB, `work_mem` 32 MB, `jit` off); seeded synthetic unit vectors, query vector = document vector plus Gaussian noise;
  a shared laptop host, so times are indicative. Container and data removed afterwards. Paired bootstrap: 2,000
  resamples, seed 11 (the gates specify 10,000).
- **Prices** as read in F4–F7. Assumed: 1.5 OpenAI tokens a word (the tokenizer files are not a permitted download) and
  500–1,400 reasoning tokens per call at `low`.
- **Paid calls:** none. Downloads: PyPI packages into a scratch virtual environment; the pgvector image was already
  present.
