# 13_D2 — Capacity and cost worksheet

**Stream:** D
**Ledger rows covered:** D2. Also the wave-1 fold items "Corpus size" and D2's share of "Placeholders", and these
cross-row questions: C1 open question 1, C2 open question 2, C3 open questions 2 and 7 (in part), C4 open questions 2
and 6, and C5 open question 6.
**Researched:** 2026-12-01
**Author:** row worker (D2)
**Depends on notes:** 01_A1, 04_B1, 05_B2, 06_C1, 07_C2, 08_C3, 09_C4, 10_C5, 11_C6, 12_D1
**Confidence overall:** medium. Every number sits in a regenerable worksheet with its evidence class (136 inputs: 35
measured, 47 documented, 23 derived, 31 assumed).
- **Measured or documented:** prices (vendor pages, read here or in 07_C2, 09_C4 and 12_D1), Claude cost per call
  (09_C4's paid sample) and storage per document, which this row measured for C2's tables on real US article text.
- **Assumed:** traffic, Answer demand, the VM CPU factor and Voyage's tokens per word. They wait on the first real
  calls and the VM benchmark, and REQ-D2-07 replaces them.

## Summary

The deliverable is three files under `docs/design/capacity/`:
- `assumptions.csv`: one row per input, with name, value, unit, evidence class, source, range and note;
- `worksheet.py`: standard-library Python 3 that reads the CSV and writes the output; `--check` fails on a stale
  output;
- `output.md`: the generated result. Section numbers below (§n) refer to it.

| Topic | Decision | Deciding number (§ of `output.md`) |
|---|---|---|
| Corpus (D1) | C3's reconciled **1.06 M documents** (0.94–2.02 M), **11,800 a day**. This replaces the wave-1 range of 0.85–3.0 M, which the sweep keeps to show where the system breaks. | §2, §12.1 |
| Storage (D2) | C2's retrieval representation, **11,800 B a document** (measured for C2's tables, F1). **19.8 GB** on disk at 1.06 M. The 50 GiB data disk holds **2.32 M** documents under the 70% alert. | §3 |
| RAM (D3) | C1's memory plan stands. Hot set **2.90 GB** of the 4.0 GB usable cache, so the 8 GB VM holds **1.46 M** documents. Three C2 levers raise that to **2.15 M**, which covers C3's whole range. A 16 GB VM is affordable only with a CUD. | §4, §12.1 |
| CPU (D4) | **1.1%** of 2 vCPU in steady state. Backfill **20.5 h** (13.7–34.1 h over the VM-factor range). | §5 |
| Voyage (D5) | Demand **$10.04 a month**, of which rerank is $7.50. **`voyage_month` $11**, paced daily. A new soft **`rerank_daily` 250** per account. Backfill **$3.41** once. | §6, §11 |
| Claude (D6) | Expected **$0.0402 per Ask** and **$0.0150 per summary** at `low` effort with a 30% prompt-cache hit rate. C4's reservations ($0.097 and $0.047) are unchanged. | §7 |
| Fixed lines | GCP and edge **$63.50** on demand ($67.34 high); **$45.41** with the 1-year resource CUD. | §8 |
| The cap (D7) | **A (launch, on demand):** GCP $63.50 + other $0.27 + Voyage $11 + **LLM $20** = $94.77, with **$5.23** headroom. **B (after the CUD):** $45.41 + $0.27 + $11 + **LLM $35** = $91.67, with $8.33 headroom. Under all three tests, the bill stays ≤ $100. | §9 |
| Quotas (D8) | **`ask_daily` 2 / `summary_daily` 4** in phase A; **4 / 8** in phase B. Both follow one rule: an account at full quota uses ≤ 25% of an even day. Every other B1 placeholder is kept. | §11 |
| Placeholders (D9) | Frozen-set lifetime **30 min**. Match retention 30 d, secret overlap 24 h and suspension 72 h are confirmed, at no capacity cost. | §3 |
| Q-26 input (D10) | The CUD is what funds thesis T4's ~$30 LLM line: $20 on demand against $35 with the 1-year resource CUD. | §12.5 |

**Verdicts on the theses:**

| Thesis | Verdict |
|---|---|
| T1 (one small VM) | Holds for capacity to 1.46 M documents as designed, or 2.15 M with C2's levers. Latency is C2's. |
| T3 (infrastructure + Voyage ≈ $70) | $74.77 on demand (GCP $63.50 + Voyage cap $11 + other $0.27); $56.68 with the CUD. |
| T4 (~$30 for Opus) | $20 on demand; $35 with the CUD. At the assumed demand of 20 Ask turns and 40 summaries a day ($42.70 a month) the cap binds, and pacing serves 47% (A) or 82% (B) of that demand (§12.3). |

**Cost of this row:** no paid API calls ($0) and no Voyage or Claude call. Downloads were PyPI packages (trafilatura
2.0.0, warcio, psycopg) into a scratch environment and the `pgvector/pgvector:0.8.7-pg18-trixie` image. The local
container and its data were removed afterwards.

## Inputs and method

- **Notes:**
  - 06_C1: F1–F7, D8–D15, the RAM and disk budget, open question 1.
  - 07_C2: F5–F11, D3, D4, D9, D10, sections 5–7, open question 2.
  - 08_C3: F1–F5, F11–F13, D10, D11, D13, REQ-C3-22.
  - 09_C4: F1–F5, D7, D8, D11–D16, sections 6 and 8, open questions 2 and 6.
  - 10_C5: F7, F13, D10, section 6.
  - 12_D1: F6–F13, D2–D4, D10–D12, the cost lines.
  - 11_C6: D2, D6–D8.
  - 04_B1: D7, D8, §9, §13, open question 4.
  - 05_B2: F2.
  - 01_A1: the worksheet summary and F1.
  - The ledger: §Q and the wave-1 fold. The brief.
- **Vendor page read in this row:** https://docs.voyageai.com/docs/pricing (F2). Every other price comes from the note
  that read it, and the CSV names that note.
- **Measurement (F1).**
  - Text: A1's 2,775 US-outlet records were re-extracted at their WARC offsets from A1's sample files with
    trafilatura 2.0.0, keeping 2,741 articles of 100+ words.
  - Tables: C2's section 5 DDL was built at 100,000 rows in PostgreSQL 18.7 with pgvector 0.8.7, in a local container
    limited to 2 CPUs and 6 GB.
  - Sizes: per-row sizes were read with `pg_relation_size`, `pg_indexes_size` and `pg_column_size`.
- **Worksheet.** One model function per line (storage, memory, CPU, Voyage, Claude, fixed lines, split, quotas) runs
  at the central inputs, at the CSV's low and high values, and over seven sweeps (§12). The output is deterministic
  and carries the CSV's SHA-256, so CI can check that it is current.
- **Not read:** Episteme-r2 directly. Its precedents reach this row through 09_C4 (ADR-0337, ADR-0058) and 12_D1
  (`infra/budgets/budgets.ts`, `infra/config/monitoring.ts`).

## Findings

### F1 — C2's retrieval tables, measured on real US text: 2,734 hot bytes a document

**Claim:** C2's section 5 tables, built from real US articles with C3's teaser-only mix, cost:

| Table | Per document |
|---|---|
| `search_text` | **1,107 B** heap (inline head vector), **64 B** of B-trees, and **4,435 B** of `tsv` TOAST per full-text document (lz4) |
| `search_docs` | **234 B** heap and **80 B** of indexes |
| `doc_embeddings` | **2,757 B** |

With C1's 245 B of `documents` indexes, the latency-critical hot tier is **2,734 B a document**.

**Status:** VERIFIED (measured, 100,000 rows from 2,741 real articles)
**Evidence:**

| Object | Measured | C2 or C1 figure | Note |
|---|---|---|---|
| `search_text` heap per row | 1,107 B (30.1% teaser rows) | about 1,200 B derived (07_C2 §6) | full-text head 995 B, teaser head 318 B (`pg_column_size`); 220 B base derived |
| `tsv` TOAST per full-text row | 4,435 B lz4 / 4,573 B pglz | 3,685 B pglz, synthetic (07_C2 F5); 4,520 B (06_C1 F3) | C2's DDL sets lz4, which is 3% smaller here |
| `search_text` B-trees | 64 B (PK 22.6, `published_at` 18.3, `(source_id, published_at)` 23.0) | not measured | |
| GIN on `tsv` | 711 B at 100 k replicated rows | 615 B at 1 M synthetic; budget 1,000 B (07_C2) | replication understates vocabulary growth; the budget stands |
| `search_docs` heap | 234 B | 182 B (07_C2 F8, a narrower table without `ai_input`, `teaser_only` and the group columns) | |
| `search_docs` indexes | 80 B (PK 36.3, `published_at` 18.3, `(source_id, published_at)` 23.0, group 2.7) | not measured | |
| `doc_embeddings` | 2,734 B heap + 22.6 B PK | 2,605 B (07_C2 F8) | `halfvec(1024)` PLAIN fits three rows a page |

- **Sample check:** body words mean 770 and p50 537, title 12.8 words, description present on 94.9%. This matches
  07_C2 F11 (752, 538, 12.6, 94.9%).

**Retrieved:** 2026-12-01T20:38Z–20:46Z (measured)
**Implication for the spec:**
- The worksheet uses these values.
- The hot tier is C2's narrow scan table, the `search_text` heap and B-trees, GIN and the `documents` indexes:
  2,734 B. The `documents` heap (800 B) is warm, because it is read only to hydrate a page.
- `doc_embeddings` is warm: 200 random rows per dense query.

### F2 — Voyage's free tokens: 200 M for the embedding family and 200 M for the reranker family, per account; renewal unstated

**Claim:**
- The first 200 M tokens of the voyage-4 models, `voyage-4-lite` included, are free "for every account". The first
  200 M tokens of `rerank-3` and `rerank-3-lite` are free "for each account".
- Both cost $0.02 per million tokens after that.
- Free credits do not apply to the Batch API.
- The page does not say whether the allowances renew, nor whether one allowance is shared across a family's models.

**Status:** VERIFIED (read). Renewal is UNVERIFIED.
**Evidence:** https://docs.voyageai.com/docs/pricing. It also lists no free tokens for older models such as
`rerank-2.5-lite`.
**Retrieved:** 2026-12-01T20:36Z
**Implication for the spec:**
- The worksheet treats both allowances as **one-time** (the conservative reading, as C3 D10 does).
- The backfill uses up the embedding allowance (371 M tokens against 200 M).
- The rerank allowance lasts about **16 days** at the design traffic.
- If the allowances renew monthly, steady Voyage spend falls to about $0 at the design point and `llm_month` could
  rise by up to $10 (open question 4).

### F3 — Per-document embedding tokens: C2's template governs, at 349 tokens, not 305

**Claim:** Two notes give different figures for the embedding input:

| Note | Template | Tokens a document |
|---|---|---|
| 07_C2 D4, REQ-C2-07 | headline, description and body cut at **512 tokens** | 471 per full-text document |
| 08_C3 D10 | template `t1`, body cut at 2,000 characters | **305**, averaged over the teaser mix |

C3 open question 2 gives C2 the decision. C2's 512-token lead, averaged over C3's mix (71.1% full text at 471 tokens,
28.9% teaser-only at 49), is **349 tokens a document**. Over the tokenizer range it is 336–373.

**Status:** PARTIALLY VERIFIED. The words are measured (07_C2 F11). Voyage's tokens per word are assumed at 1.3, with a
range of 1.2–2.1 (09_C4 open question 6).
**Evidence:** §6 and §12.6. The 512-token cap bounds the tokenizer uncertainty: at 2.1 tokens a word the full-text
mean rises only to about 493, and the mix to 373.

| Line | 349 tokens (central) | 305 (`t1`) | 373 (2.1 tokens a word) |
|---|---|---|---|
| 90-day backfill | 371 M tokens, **$3.41** beyond the free 200 M | $2.48 | $3.93 |
| Steady embedding a month | 127 M, **$2.53** | $2.21 | $2.71 |
| Cold-path re-embed, whole corpus | **$7.41** | $6.48 | $7.93 |

**Retrieved:** 2026-12-01T20:55Z (worksheet run)
**Implication for the spec:**
- REQ-C3-22's "305 tokens a document" reads 349 (REQ-D2-14).
- 12_D1 D11's cold-path estimate of "about 800 M Voyage tokens (roughly $16)" reads **371 M tokens, $7.41**.

### F4 — At free-tier traffic the prompt cache is mostly cold: +8% on an Ask, +26% on a summary

**Claim:** Rerun at the design point, C4's measured usage gives these costs at `low` effort:

| Route | Cache warm | Cache cold | Expected at a 30% hit rate |
|---|---|---|---|
| Ask | $0.0385 | $0.0430 | $0.0416 (blended with 10% sentinel replies: **$0.0402**) |
| Summary | $0.0119 | $0.0163 | **$0.0150** |

The 30% hit rate is a planning assumption: 20 Ask turns and 40 summaries a day are about one call every 24 minutes,
against the cache's 5-minute TTL.
**Status:** VERIFIED for the inputs (09_C4 §8, calls 19, 29, 30 and 33–35). The hit rate is assumed.
**Evidence:** §7 and §12.7. The cost formula reproduces C4's measured means exactly. For example, the Ask with a warm
cache is 0.2 × 929 + 4 × 6,007 + 20 × 715 = 38,514 µ$.
**Retrieved:** 2026-12-01T20:55Z (worksheet run)
**Implication for the spec:**
- Budget with the expected figure, not C4's warm-cache "typical" ($0.035).
- The pack budget is the larger lever: 4,000 tokens saves $0.008 an Ask, and 8,000 adds $0.008.
- Caching still pays at any hit rate above 21% (09_C4 F5).

### F5 — GCP and edge: $63.50 on demand, $45.41 with the 1-year CUD

**Claim:**
- 12_D1's lines, recomputed with this row's disk and traffic model, come to **$63.50** expected and **$67.34** high
  on demand, and **$45.41 / $49.24** with the 1-year E2 resource CUD.
- **The VM is 77% of the GCP line.** Every other GCP line is fixed to within $4.

**Status:** PARTIALLY VERIFIED. The prices are documented (12_D1 F6–F10). Snapshot churn and traffic are assumed.
**Evidence:** §8. Three differences from 12_D1's table:

| Line | Here | 12_D1 | Why |
|---|---|---|---|
| Alerting | $1.40 from launch | $0.00 expected | Billing starts 2027-09-01, inside the first year, so it is carried now. |
| Snapshots | $2.14 | $2.50 | Computed from 18.4 GiB used × 0.8 + 2 GiB a day × 14 days. |
| Egress in the high case | $0.67 | $1.70 | Computed: 7.9 GiB a month at the design traffic. |

- **What does not move:** egress (62 GiB at 10× traffic) and logging (6 GiB) stay inside the free tiers across the
  traffic sweep (§12.2). GCP spend is therefore effectively fixed.

**Retrieved:** 2026-12-01T20:55Z (worksheet run; prices as read by 12_D1 at 19:12Z–19:30Z)
**Implication for the spec:**
- The GCP budget amount (REQ-D1-34) is **$64** on demand and **$46** with the CUD.
- The capper's 120% stop falls at $76.80 and $55.20.

### F6 — The hot set bounds the corpus at 1.46 M on 8 GB, and an on-demand 16 GB VM leaves no LLM line

**Claim:**
- **At 1.06 M documents** the hot set is **2.90 GB** of C1's 4.0 GB usable cache. It reaches 4.0 GB at **1.46 M**.
- **Above that, as designed,** the next shape is e2-highmem-2: +$17.07 on demand, or $41.57 with a 1-year CUD (12_D1
  F6). On demand that pushes GCP to $80.81 and **`llm_month` to $0**. With the CUD it leaves $25.
- **C2's three levers** together bring the hot tier to 1,864 B a document, which holds **2.15 M** on the 8 GB VM:
  1. count the `documents` indexes as warm;
  2. GIN at its 1 M measurement;
  3. a 60-word head vector.

**Status:** PARTIALLY VERIFIED. The per-document bytes are measured (F1, 06_C1). The 4.0 GB usable cache is 06_C1's
derivation. The 60-word head is derived by linear interpolation between the measured 318 B teaser head and the 995 B
120-word head.
**Evidence:** §4 (the lever table) and §12.1:

| Lever | Hot bytes per document | Largest corpus on 8 GB |
|---|---|---|
| As designed | 2,734 | 1.46 M |
| `documents` indexes warm (they serve ingest probes and hydration, not the retrieval legs) | 2,489 | 1.61 M |
| GIN at 615 B (07_C2 F5, 1 M synthetic) | 2,349 | 1.70 M |
| Head vector cut to 60 words | 2,494 | 1.60 M |
| All three | 1,864 | 2.15 M |
| Downside: GIN at its post-UPDATE size of 1,439 B | 3,173 | 1.26 M |

- **Rescoring reads.** At 1.06 M, the cache left over holds 37% of `doc_embeddings`. Each dense query's 200 rescoring
  reads therefore hit disk about 126 times.

**Retrieved:** 2026-12-01T20:55Z (worksheet run)
**Implication for the spec:**
- This corrects 06_C1's "T1 holds to about 1.75 M", which used C1's default slots, not C2's inline head vector.
- At C3's central volume the design fits with a 27% margin. The top of C3's range (2.02 M) needs the levers.
- The order is set by D3 and REQ-D2-09: levers first, then a 16 GB VM only with a CUD.
- C2's REQ-C2-23 must measure the dense leg with a cold `doc_embeddings` on the VM (open question 8).

### F7 — Voyage at the design traffic: about $10 a month, three-quarters of it rerank

**Claim:**
- At 1,000 first-page searches a day (90% hybrid), plus Ask retrieval, 920 first pages a day are reranked.
- Monthly cost: **$7.50** rerank, **$2.53** document embedding, $0.01 query embeddings. That is **$10.04** in all.
- Rerank scales with traffic: $0.90 at 100 searches a day, $22 at 3,000 and $74 at 10,000.

**Status:** PARTIALLY VERIFIED. Prices are documented (F2) and token sizes derived (07_C2 F11, D9). Traffic is assumed.
**Evidence:** §6, §12.2. Under an $11 cap the rerank stage serves every first page up to about 1,040 a day, 38% at
3,000 and 11% at 10,000. Search itself continues in fused order with `rerank-skipped` (REQ-C2-15, -16).
**Retrieved:** 2026-12-01T20:55Z (worksheet run)
**Implication for the spec:**
- Voyage needs daily pacing (D5).
- A per-account soft rerank allowance keeps one heavy caller from spending the shared pool (REQ-D2-04).
- Voyage documents no spend cap, only rate limits (12_D1 F12), so the software cap is the only bound (RK-D2-4).

## Decisions

### D1 — Corpus: C3's reconciled 1.06 M (0.94–2.02 M), swept to 3.0 M

**Decision:**
- **Carried values:**
  - `docs_per_day` 11,800 (10,500–22,500);
  - `window_days` 90;
  - `full_text_share` 0.711;
  - `allowlisted_per_admitted` 1.254;
  - CC-NEWS 11.5 files a day of 1.073 GB;
  - backfill 1,071 files.
- **Corpus** = documents a day × 90 = **1.06 M** (0.94–2.02 M).
- **The sweep** (§12.1) adds 1.5 M and 3.0 M so the breaking points are visible.

**Alternatives rejected:**
- *Keeping 0.85–3.0 M:* C3 F2 replaced it with a time-weighted measurement over five slices.
- *A1's 1.0 M:* it counted domains A2 excluded (08_C3 F2).

**Why:** 08_C3 F2, REQ-C3-22. The fold assigned the reconciliation to C3 and the carrying to D2.
**Revisit when:** 30 days of `ingest_files.counters` give the real admitted rate (REQ-D2-07), or CC-NEWS's monthly file
count leaves 9–15 a day.

### D2 — Storage: C2's representation, 11,800 B a document, a 50 GiB data disk

**Decision:**
- **Representation.** The worksheet models C2's section 5, which supersedes C1's default `documents.lex` and HNSW
  slots (C1 D10 gives them to C2). The per-document lines are in §3.
- **Corpus tables:** 11,800 B a document × 1.2 bloat = **15.0 GB** at 1.06 M.
- **Operational state: 0.74 GB.** This uses C5's measured 46 matches a monitor a day, not C1's assumed 10, for 1,000
  monitors.
- **WAL and temporary files:** 4 GB. Total data on disk **19.8 GB** (18.4 GiB).
- **Disks.** 12_D1's 50 GiB pd-balanced data disk stands. It holds **2.32 M** documents under the 70% alert, and the
  3.0 M case needs 70 GiB.
- **Not hot.** The cold tier (bodies and `tsv` TOAST, 5.5 KB a document) and the warm tier (`documents` heap,
  `doc_embeddings`) are not in the hot set.

**Alternatives rejected:**
- *06_C1's per-document budget:* it assumed C1's default slots. C2 replaced them with a narrow binary-code table and an
  inline head vector.
- *A larger disk at launch:* performance does not scale below about 500 GB (12_D1 D3), and the disk grows online.

**Why:** F1, 06_C1 F1–F6, 07_C2 §5–6, 10_C5 §6.
**Revisit when:** the data disk passes 70% (RB-8), or the measured bloat exceeds 1.4.

### D3 — RAM: C1's plan stands; the corpus bound is 1.46 M; levers before a resize, and a 16 GB VM only with a CUD

**Decision:**
- **Memory plan.** C1's plan for 8,192 MiB is kept: OS 500, Caddy 50, API 500, worker 700, `shared_buffers` 2,048 and
  backends 800 MiB, leaving 3,594 MiB of page cache and **4.0 GB usable** for the hot set.
- **Deploys.** 12_D1 D10's second API colour borrows 500 MiB of page cache for a few minutes during a deploy, which is
  acceptable.
- **The hot tier** is `search_docs` (heap and indexes), the `search_text` heap and B-trees, GIN on `tsv` and the
  `documents` indexes: **2,734 B a document**, or 2.90 GB at 1.06 M.
- **The alert.** C1's REQ-C1-29 alert at 4.0 GB stays, computed over this tier. A ticket opens at 3.5 GB (about
  1.28 M documents).
- **The response ladder** when the hot set nears 4 GB, in order:

  | Step | Action | Owner |
  |---|---|---|
  | 1 | Confirm on the VM that latency, not arithmetic, is degrading (REQ-C2-23) | C2 |
  | 2 | Apply C2's levers: a 60-word head vector as a new lexical space; tune GIN (`fastupdate`, `gin_pending_list_limit`, a `REINDEX` after bulk updates); let the `documents` indexes go warm. Together they reach about **2.15 M**. | C2 |
  | 3 | Only then move to **e2-highmem-2**, and only with a 1-year resource CUD ($41.57; `llm_month` falls to $20–25), or by an operator ruling that lowers `llm_month` | operator |

**Alternatives rejected:**
- *Resizing first:* on demand, e2-highmem-2 takes the whole LLM line (F6).
- *Holding the corpus below 1.46 M by policy:* it would drop outlets for capacity, not rights.

**Why:** F1, F6, 06_C1's RAM budget, 12_D1 F6.
**Revisit when:** the hot-set metric (REQ-D2-08) passes 3.5 GB, or REQ-C2-23 shows a VM p95 over the C2 budget with the
hot set under 4 GB. The latter means the derate, not the cache, is the problem.

### D4 — CPU: steady state is about 1% of the VM; the backfill takes about 21 hours

**Decision:**
- **Steady state: 1,932 CPU-s a day (1.1% of 2 vCPU).**

  | Work | CPU-s a day | Basis |
  |---|---|---|
  | CC-NEWS adapter | 1,255 | 08_C3 F5 × 1.5 |
  | Database writes and publish | 115 | 08_C3 F12 × 1.5 |
  | Monitor sweep | 45 | 10_C5 F13 × 1.5 |
  | Searches, similar documents and Ask retrieval | 330 | 07_C2 §7 |
  | Reads | 186 | assumed |

- **Backfill:**
  - 36.9 CPU-h, **20.5 h** at 1.8 usable vCPU;
  - 13.7–34.1 h over the VM-factor range of 1.0–2.5;
  - 1.15 TB at **15.6 MB/s**.

  This matches C3 D13 (about 21 h).
- **Sensitivity.** The VM factor never moves the steady state above 2%. CPU is not a capacity constraint at any swept
  traffic: 3.8% at 10,000 first pages a day (§12.2).

**Alternatives rejected:**
- *Sizing CPU from search traffic:* at 0.25 CPU-s a first page, 2 vCPU serves about 690 k first pages a day, far
  beyond the swept range.

**Why:** 08_C3 F5, F12, D13; 10_C5 F13; 07_C2 §7.
**Revisit when:** REQ-C3-19's VM benchmark differs from the 1.5× factor by more than 2×, or the backfill passes 72 h
(C3 D11 then resizes for the backfill only).

### D5 — Voyage: `voyage_month` $11, paced daily, with rerank switched off first and softly capped per account

**Decision:**
- **The cap.**
  - `voyage_month` = the design-point demand rounded up to a dollar: **$11**.
  - It covers $2.53 of embedding, $0.01 of query embeddings and about 1,040 reranked first pages a day.
  - In the launch month the cap also absorbs the one-time backfill ($3.41), while public traffic is still near zero.
- **Pacing (a C1 amendment).** A `voyage_day` row is added.
  - At 00:00Z, `voyage_day.cap = floor(1.5 × (voyage_month.cap − committed) / days_left)`, the same rule as C4 D14's
    `llm_day`.
  - REQ-C2-16's order applies against both rows: rerank off first, then query embedding, then the document queue.
- **Reserve for embedding.** The document queue must not be the victim of rerank traffic. The rerank stage is
  therefore refused while `voyage_day`'s remaining amount is below the day's expected embedding spend, about $0.08 (a
  configuration value derived from §6).
- **Per-account soft allowance `rerank_daily` = 250.**
  - Derivation: floor to 50 of 25% × the 1,038 reranked pages a day the cap affords.
  - Beyond it, that account's hybrid and semantic first pages are served in fused order with `rerank-skipped`, reason
    `quota`, never a 429.
  - Counted in `quota_counters` like the other daily quotas. It appears in `Episteme-Quota` only when it bites.

**Alternatives rejected:**
- *`search_daily` cut to 250, as a hard limit, to protect rerank:* it would cut search, the core product, to protect an
  optional stage.
- *No pacing:* a busy morning could spend the month's rerank allowance and pause the embedding queue.
- *The Batch API for the backfill:* free tokens do not apply to it and it saves about $1 once (08_C3 D10).

**Why:** F2, F7, REQ-C2-16, 07_C2 open question 2, C1 D12's budget rows.
**Revisit when:** a month ends with rerank refused on more than 10% of eligible first pages while `llm_month` is
underspent. Then move dollars from `llm_month` to `voyage_month` (one configuration change; the cap is unchanged).
Also revisit if the free allowances turn out to renew (open question 4).

### D6 — The Claude cost model for budgeting

**Decision:**
- **Planning cost.** The worksheet budgets with the **expected** cost per call: C4's measured usage priced at F1's
  list prices, with a 30% prompt-cache hit rate and 10% sentinel replies. That gives **$0.0402 per Ask** and
  **$0.0150 per summary** at `low` effort.
- **Enforcement** stays exactly as C4 has it: reserve the worst case ($0.0969 and $0.0470), then settle from usage.
- **Effort** stays `low` (C4 D7). The sweep (§12.4) prices `medium` at $0.0477 an Ask (+19%) and $0.0250 a summary
  (+67%). At B's cap that buys 733 Asks a month instead of 870.
- **Measured replacements.** The monthly reconciliation (REQ-C4-29) feeds the measured per-call means and hit rate
  back into `assumptions.csv` (REQ-D2-07).

**Alternatives rejected:**
- *C4's "typical" $0.035:* that is the warm-cache figure, and at launch traffic most calls start cold (F4).
- *Budgeting at the reservation:* it overstates spend about 2.4×.

**Why:** F4, 09_C4 F1–F5, D12.
**Revisit when:** the measured hit rate or the per-call means move by more than 15% from the CSV.

### D7 — The cap split: A on demand, B with the CUD, three tests and $5 steps

**Decision:**
- **The rule (§9):**
  - `voyage_month` = Voyage design demand rounded up to a dollar.
  - `llm_month` = the largest **$5 step** that passes three separate tests, each a different failure, never
    stacked:

    | Test | Condition |
    |---|---|
    | (a) every cap reached, headroom kept | GCP expected + other + `voyage_month` + `llm_month` ≤ $100 − $5 |
    | (b) every cap reached with GCP at its high | GCP high + other + `voyage_month` + `llm_month` ≤ $100. The high is Episteme using up the shared free tiers, with snapshot churn at 4 GiB a day. |
    | (c) the ledger fails | GCP expected + other + `voyage_month` + 1.1 × `llm_month` ≤ $100: Anthropic's workspace limit (`llm_month` + 10%, 12_D1 D2) still holds the bill under the cap |

  - `variable_month` = `voyage_month` + `llm_month`.
- **The values:**

  | Line (USD a month) | A: launch, on demand | B: after the 1-year resource CUD |
  |---|---|---|
  | GCP and edge (expected / high) | 63.50 / 67.34 | 45.41 / 49.24 |
  | Other fixed (DMCA 0.17, restore drill 0.10, GitHub Actions 0) | 0.27 | 0.27 |
  | `voyage_month` | 11 | 11 |
  | **`llm_month`** | **20** | **35** |
  | `variable_month` | 31 | 46 |
  | Headroom with every cap reached | 5.23 | 8.33 |
  | Tests (a) / (b) / (c) before rounding | 20.23 / 21.40 / 22.93 | 38.33 / 39.50 / 39.39 |
  | Anthropic workspace limit (`llm_month` × 1.1) | 22.00 | 38.50 |
  | GCP budget amount (expected, rounded up); capper stop at 120% | 64; 76.80 | 46; 55.20 |
  | Expected bill at the design point | 93.81 | 90.71 |

- **The switch.** Phase B begins when the CUD is bought (12_D1 D4: at deploy + 60 days). Budgets and quotas move in
  one configuration change with a changelog notice (REQ-D2-13).
- **One-time items** sit outside the run rate:
  - the backfill embedding, $3.41, inside the launch month's `voyage_month`;
  - Q-27's evaluation budget, ≤ $20 over the build;
  - a cold-path re-embed, $7.41. It is funded by moving that amount from `llm_month` to `voyage_month` that month, so
    the cap never rises (REQ-D2-12).

**Alternatives rejected:**
- *T4's $30 on demand:* it fails test (a) by about $10.
- *Stacking tests (b) and (c):* GCP high and a failed ledger together give a $15 LLM line. Two unrelated failures at
  once is not the design case.
- *$1 steps:* the configuration churns monthly, and test (a) already sits at $20.23.
- *A pooled variable budget with no Voyage sub-cap:* rerank traffic could then starve Ask.

**Why:** K6, D7 and D19; 12_D1 D2 and D4; 09_C4 D14; F5, F7.
**Revisit when:** any of the following:
- a fixed line's bill differs from §8 by more than $2 (REQ-D2-11);
- Q-26 is decided;
- the alerting charge starts (already carried);
- Voyage's free allowance proves to renew.

### D8 — Per-feature quotas derived from the cap

**Decision:** One rule sets the two LLM quotas. An account at full quota may use at most **25% of an even day's
`llm_month`** (`fairness_share`), split **60/40** between Ask and summaries by dollars, each rounded half up and at
least 1. At least four fully active accounts then fit in every even day before pacing refuses calls. The other quotas
are not money-bound and keep their B1, C5 and C6 values.

| Quota | B1 placeholder | C4 working | **A** | **B** | Basis |
|---|---|---|---|---|---|
| `ask_daily` | 5 | 3 | **2** | **4** | 0.6 × 0.25 × even day ÷ $0.0402 = 2.45 (A), 4.29 (B) |
| `summary_daily` | 20 | 10 | **4** | **8** | 0.4 × 0.25 × even day ÷ $0.0150 = 4.38 (A), 7.67 (B) |
| `ask_concurrent` | 1 | 1 | 1 | 1 | C4 D8; process-wide 6 Claude streams |
| `search_daily` | 500 | — | 500 | 500 | No LLM; rerank is capped softly. CPU at full quota is 125 CPU-s an account. |
| `rerank_daily` (soft, new) | — | — | **250** | **250** | D5 |
| `read_daily` | 5,000 | — | 5,000 | 5,000 | database only; about 40 MB of egress an account at full quota |
| `rate_minute` | 60, burst 10 | — | 60, burst 10 | 60, burst 10 | C6 D6. One account at full rate on searches uses about 12% of the CPU, and `search_daily` bounds the duration. |
| `monitors_active` | 3 | — | 3 | 3 | C5 D10; `monitors_global` 5,000 (≤ 6 VM-minutes a day) |
| `keys_active` | 3 | — | 3 | 3 | no cost |
| Sign-up budgets | — | — | per IP: T 8 h, burst 3; global: T 1 min, burst 60 | same | C6 D2. Not money-bound: the global caps bound spend however many accounts exist. These protect availability. |

**Checks (§11):**

| Check | A | B |
|---|---|---|
| Even day | $0.66 | $1.15 |
| One account's allowance | $0.16 | $0.29 |
| Typical cost of an account at full quota | $0.140 | $0.281 |
| Fully active accounts a day | 4.7 | 4.1 |
| `llm_day` on day 1 (1.5× pacing) | $1.00 | $1.75 |

**Alternatives rejected:**
- *C4's 3 / 10 at A:* $0.27 an account, so 2.4 fully active accounts drain an even day.
- *B1's 5 / 20:* $0.50 an account, 1.3 accounts.
- *Per-account dollar allowances:* callers count calls, not dollars (C4 D13).

**Why:** K6 ("tight per-user quotas"), D19, B1 §9, 09_C4 D13–D14, F4.
**Revisit when:**
- `llm_month` changes: re-run the worksheet; the quotas follow.
- A month ends with more than 25% of `llm_month` unspent while accounts hit `ask_daily`: raise `fairness_share` to
  0.33 (C4 D13's trigger, restated).
- The operator rules otherwise (open question 3).

### D9 — Placeholders: frozen-set lifetime 30 minutes; C5's three confirmed at no capacity cost

**Decision:**

| Placeholder (B1 open question 4) | Value | Capacity effect |
|---|---|---|
| Frozen-set lifetime | **30 min** (B1 assumed 10; C2 "≥ 10 min holds; 30 min is also cheap") | at 10,000 first pages and 3,000 similar first pages a day, about 270 live sets × 2.1 KB: under 1 MB, UNLOGGED |
| Monitor match retention | 30 days (C5 D10) | 0.35 GB per 1,000 monitors typical; 1.5 GB at the 200-a-day cap |
| Webhook-secret overlap | 24 h (C5 D10) | none |
| Webhook suspension threshold | 72 h (C5 D10) | none |
| Quota values | D8 | — |

**Alternatives rejected:**
- *Keeping 10 minutes:* agents that page slowly through results would hit `invalid-cursor` for no saving.

**Why:** B1 D14, 07_C2 D10, 06_C1 F6, 10_C5 D10.
**Revisit when:** `search_sets` passes 50 MB, or the `invalid-cursor` rate on later pages exceeds 1%.

### D10 — Input to Q-26: the CUD funds the LLM line

**Decision:** The worksheet gives the operator the numbers for Q-26 (12_D1 D4):

| Option | GCP expected | `llm_month` | Quotas (Ask / summary) | Commitment |
|---|---|---|---|---|
| On demand | $63.50 | $20 | 2 / 4 | none |
| 1-year flexible CUD | $49.81 | $30 | 4 / 7 | $422.65 |
| **1-year E2 resource CUD** | **$45.41** | **$35** | **4 / 8** | **$369.82** |
| 3-year E2 resource CUD | $36.60 | $45 | 6 / 10 | $792.48 |

D2 agrees with 12_D1: launch on demand, then buy the 1-year resource CUD at deploy + 60 days, once C3's real volume
and the hot set confirm the shape. The resource CUD also covers e2-highmem-2 if D3's ladder ever reaches step 3. That
is a further reason to prefer it over the flexible CUD.
**Why:** F5, 12_D1 F7 and D4.
**Revisit when:** the operator answers Q-26.

### D11 — What the sweeps show, and the triggers they set

| Sweep (§) | Result | Trigger |
|---|---|---|
| Corpus (12.1) | Disk, CPU and Voyage grow gently: at 2.02 M, backfill $10.14 and embedding $4.83 a month. The hot set is the cliff at 1.46 M; with the levers, 2.15 M. | hot set ≥ 3.5 GB → D3 step 2 |
| Search traffic (12.2) | GCP and CPU are flat to 10× traffic. Rerank is the only traffic-driven cost: $0.90–73.53 a month for 100–10,000 first pages a day. The $11 cap serves every reranked page to about 1,040 a day. | rerank refused on > 10% of eligible pages for a month → D5's revisit |
| Answer volume (12.3) | 5 Ask turns a day (plus 10 summaries) cost $10.67; 20 (+40) cost $42.70; 80 (+160) cost $171. A serves 47% of 20-a-day demand, B 82%. | `llm-budget-exhausted` on more than 5 days a month → the operator weighs a higher cap against K6 |
| Effort (12.4) | `medium` costs +19% an Ask and +67% a summary. The quotas fall to 2/3 (A) and 4/5 (B). | C4 D7's quality trigger |
| VM pricing (12.5) | D10 | Q-26 |
| Embedding tokens (12.6) | From `t1` to 2.1 tokens a word: −$0.32 to +$0.18 a month, −$0.93 to +$0.52 once | first 10,000 documents' `input_tokens` |
| Claude levers (12.7) | The pack budget moves an Ask by ±20%; the cache hit rate by −8% to +4% | REQ-D2-07 |

### D12 — The worksheet is a build artifact

**Decision:**
- **Where.** `docs/design/capacity/` is committed with the spec.
- **CI.** CI runs `python3 docs/design/capacity/worksheet.py --check` (REQ-D2-01).
- **Configuration.** The budget and quota values in `config/quotas.toml` and the budget rows are asserted equal to
  `output.md`'s §9 and §11 for the configured phase (REQ-D2-02, REQ-D2-05).
- **Updates.** After launch, the assumed inputs are replaced from the service's own ledgers (REQ-D2-07):
  `spend_calls`, `usage_daily`, `doc_embeddings.input_tokens`, `ingest_files.counters`, REQ-C3-19's benchmark and
  billing exports. Each change is a dated CSV edit and a regenerated output, not prose.

**Alternatives rejected:**
- *A spreadsheet:* not diffable and not checkable in CI.
- *Numbers only in this note:* they would drift from the configuration.

**Why:** K11, REQ-C1-28, REQ-C3-22, REQ-D1-34.
**Revisit when:** never: this is how the numbers stay honest.

## Fold items settled

| Fold item | Settlement |
|---|---|
| Corpus size (D2, C3): carry 0.85–3.0 M until C3 reconciles | C3 reconciled it. D2 carries **1.06 M (0.94–2.02 M)** and sweeps to 3.0 M (D1, §12.1). |
| Placeholders (D2, C4, C5): quota values, frozen-set lifetime 10 min, match retention 30 d, secret overlap 24 h, suspension 72 h | Quotas derived (D8). Set lifetime **30 min** (D9). C5's three confirmed, at no capacity cost (D9). |
| C1 open question 1 (operator, conditional on D2): near 3.0 M, a 16 GB VM or a capped corpus? | Not at C3's central volume. The bound is 1.46 M as designed and 2.15 M with C2's levers, which covers C3's range. The 16 GB VM is step 3 and needs the CUD (D3; open question 2). |
| C2 open question 2: the Voyage budget line and pacing | `voyage_month` $11, `voyage_day` pacing, an embedding reserve and the `rerank_daily` soft allowance (D5) |
| C3 open question 2: who owns the embedding template | C2's 512-token lead governs: 349 tokens a document (F3) |
| C3 open question 7 / F2: is the free allowance one-time? | Unstated on the vendor page (read here). Treated as one-time (F2; open question 4). |
| C4 open question 2: confirm `llm_month` $30, pacing 1.5, quotas 3/10 | `llm_month` **$20 (A) / $35 (B)**; pacing 1.5 kept; quotas **2/4 (A), 4/8 (B)** (D7, D8) |
| C4 open question 6: Voyage tokens per word 1.3–2.1 | Carried as 1.2–2.1. The 512-token cap bounds the effect to 336–373 tokens a document (F3, §12.6). |
| C5 open question 6: storage and egress lines | Carried: 46 matches a monitor a day, 250 B rows, 30 days, 0.85 KB a match (§3, §8) |
| REQ-C1-28, REQ-C3-22, REQ-D1-34: rows citing the notes | `assumptions.csv` cites 06_C1, 08_C3 and 12_D1 row by row, with evidence classes |

## Open questions

1. **(operator)** **Q-26 and the LLM line.** On demand the cap leaves `llm_month` **$20**, with quotas Ask 2 and
   summary 4. The 1-year resource CUD ($369.82 committed) lifts it to **$35**, with 4 and 8. The recommendation, with
   12_D1, is to launch on demand and buy the CUD at deploy + 60 days. The alternative is to buy it at launch, if the
   operator is confident the e2-standard-2 shape holds for a year.
2. **(operator, conditional)** If the corpus passes about 1.45 M documents, which happens only if CC-NEWS returns to
   its late-2025 volume, D3's ladder applies C2's levers first. Should the 16 GB VM (step 3) ever be needed: accept
   `llm_month` at $20–25 under a CUD, or cap the corpus (for example by a shorter window) and keep the LLM line?
3. **(operator)** Confirm the fairness rule: one account at full quota uses ≤ 25% of an even LLM day. It gives
   `ask_daily` **2** at launch, below C4's 3 and Episteme's 5. The alternative keeps C4's 3/10 and accepts that about
   2.4 fully active accounts use up an even day.
4. Does Voyage's 200 M free allowance renew? (C3 open question 7; F2.) The operator can see this in the Voyage
   dashboard after the first month. If it renews, steady Voyage spend at the design point is about $0, and up to $10
   can move to `llm_month`.
5. **(coordinator fold)** `rerank_daily` (D5) is a new soft quota class. B1 needs the `rerank-skipped` reason `quota`,
   and C6's endpoint registry and headers need the class. C1 needs a `voyage_day` budget row.
6. The design traffic (1,000 first pages, 20,000 calls, 20 Ask turns and 40 summaries a day) is assumed. The first 30
   days of `usage_daily` replace it (REQ-D2-07). The cap split does not depend on it, except through `voyage_month`.
7. GitHub Actions is modelled at $0, inside the included $12 (12_D1 F13). E1 must keep CI under about 2,000 minutes a
   month, or the overage comes out of the headroom.
8. At 1.06 M documents only 37% of `doc_embeddings` stays cached, so rescoring reads about 126 random pages a dense
   query. C2's REQ-C2-23 must measure the dense leg with a cold `doc_embeddings` on the VM. If it misses C2's budget,
   C2's options are fewer rescoring candidates or a 512-dimension rescoring copy (1 KB a document).
9. GIN on real text at 1 M documents is unmeasured: the budget is 1,000 B, 615 B was measured on synthetic text and
   711 B at 100 k replicated real rows. REQ-D2-07 measures it on the backfilled corpus at M4.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-D2-01 | MUST | spec | `docs/design/capacity/` holds `assumptions.csv` (name, value, unit, evidence class, source, low, high, note), `worksheet.py` (standard library only) and the generated `output.md`. CI runs `worksheet.py --check`. | A CI step fails when the CSV changes without a regenerated output; the script imports only the standard library. |
| REQ-D2-02 | MUST | M3 | Budget rows are configured from §9 for the active phase: `llm_month` $20 (A) or $35 (B); `voyage_month` $11; `variable_month` = their sum; `llm_day` and `voyage_day` paced at 1.5 × remaining ÷ days left. | A configuration test compares `config/` with `output.md` §9 for the configured phase. |
| REQ-D2-03 | MUST | M1 | `voyage_day` is a C1 budget row with C4 D14's pacing. Rerank is refused while the day's remaining amount is below the configured embedding reserve, and REQ-C2-16's order applies to both rows. | A clock-fixture test: rerank stops first, the embedding queue keeps running, and a month boundary resets both rows. |
| REQ-D2-04 | SHOULD | M1 | `rerank_daily` (250) is a soft per-account allowance. Beyond it, hybrid and semantic first pages are served in fused order with `rerank-skipped`, reason `quota`. It is never a 429. | The 251st first page of an account makes no rerank call, carries the notice and returns 200. |
| REQ-D2-05 | MUST | M3 | `config/quotas.toml` holds D8's values for the active phase: Ask 2/4 (A) or 4/8 (B) with summaries; `ask_concurrent` 1; `search_daily` 500; `read_daily` 5,000; `rate_minute` 60, burst 10; `monitors_active` 3 and `monitors_global` 5,000; `keys_active` 3. Changing `llm_month` means re-running the worksheet rule. | A configuration test against §11. A test changes `llm_month` and asserts the quota values follow the rule. |
| REQ-D2-06 | MUST | M4 | The GCP budget amount is `ceil(GCP expected)` for the phase ($64 or $46). The capper stops the VM at 120%. The Anthropic workspace limit is `llm_month` × 1.1 ($22 or $38.50). | IaC test of the budget amount. The deploy checklist records the workspace limit, and REQ-D1-33's check passes. |
| REQ-D2-07 | MUST | M4 | Within 30 days of launch, the assumed inputs are replaced by measured ones in dated CSV edits: `vm_cpu_factor` (REQ-C3-19); embedding tokens (mean of `doc_embeddings.input_tokens`); rerank tokens a search, Claude per-call means and the cache hit rate (`spend_calls`); traffic (`usage_daily`); GIN bytes on the real corpus; snapshot churn (billing). | The CSV shows each row as `measured` with a source and date, and the output is regenerated. |
| REQ-D2-08 | MUST | M4 | The hot-set metric is the sum of `pg_relation_size` over D3's hot tier. It alerts at 4.0 GB (REQ-C1-29) and opens a capacity ticket at 3.5 GB. | A fixture test computes the metric. The alert policy exists in 12_D1's monitoring code. |
| REQ-D2-09 | MUST | spec | D3's ladder: confirm the latency on the VM, then apply C2's levers, then e2-highmem-2 only with a 1-year resource CUD or an operator ruling that lowers `llm_month`. | Runbook RB-8 carries the ladder; E1's graduation map lists the trigger. |
| REQ-D2-10 | MUST | M1 | The frozen-set lifetime is 30 minutes (configuration). | REQ-B1-19's test pages at 29 min (200) and 31 min (`invalid-cursor`). |
| REQ-D2-11 | SHOULD | M4 | A monthly cost review compares each billed line (GCP billing export, Anthropic Console, Voyage dashboard) with `output.md` §8 and §9. A line off by more than 20% or $2 gets a CSV update. | A runbook entry, and the first month's record in the operations log. |
| REQ-D2-12 | MUST | M4 | A cold-path rebuild or an embedding-space migration raises `voyage_month` for that month by the re-embed cost (corpus × tokens a document × price, $7.41 at 1.06 M) and lowers `llm_month` by the same amount. `variable_month` and the cap never rise. | Runbook RB-5's cold-path step. A configuration test rejects a `voyage_month` raise without an equal `llm_month` cut. |
| REQ-D2-13 | SHOULD | M4 | When the CUD is bought (Q-26), `llm_month`, `ask_daily` and `summary_daily` move from phase A to phase B in one configuration change, with a changelog notice (C6 D9). | A changelog entry; REQ-D2-02's test passes for phase B. |
| REQ-D2-14 | MUST | spec | Embedding input follows REQ-C2-07 (a 512-token lead). 08_C3 D10's template `t1` is superseded. REQ-C3-22's "305 tokens a document" reads 349, and 12_D1 D11's cold-path estimate reads 371 M tokens, $7.41. | The synthesis shows the amendments. |

## Register deltas

- **Glossary:**
  - *phase A / phase B:* the cap split on demand, and after the 1-year resource CUD;
  - *hot tier:* the latency-critical relations of D3;
  - *even day:* `llm_month` ÷ days in the month;
  - *fairness share:* the share of an even day one account at full quota may use (0.25);
  - *the three cap tests:* D7's (a), (b) and (c);
  - *`rerank_daily`*;
  - *`voyage_day`*;
  - *embedding reserve:* the part of `voyage_day` that rerank may not spend.
- **Sources:** https://docs.voyageai.com/docs/pricing (read 2026-12-01T20:36Z); the capacity worksheet files.
- **Risks:**

| Id | Risk | Mitigation |
|---|---|---|
| RK-D2-1 | The hot-set cliff. Past about 1.46 M documents the as-designed hot set outgrows 8 GB, and an on-demand 16 GB VM leaves no LLM line. | D3's ladder; REQ-D2-08 and -09 |
| RK-D2-2 | Answer demand above the cap: at 20 Ask turns a day, 53% (A) of the demand meets `llm-budget-exhausted`. | Pacing; quotas; open question 3; the operator decides any rise against K6 |
| RK-D2-3 | The Voyage free allowance is one-time (assumed). If it renews, the plan is merely conservative; if Voyage pricing changes, the rerank line moves first. | F2; REQ-D2-11 |
| RK-D2-4 | Voyage documents no spend cap, so the software ledger is the only bound on rerank spend. | REQ-C2-16, REQ-D2-03; D1's project TPM and RPM limits bound the rate |
| RK-D2-5 | GCP lines move with Episteme's use of the shared free tiers, by up to $3.84 a month here. | Test (b) of D7 |
| RK-D2-6 | Snapshot churn (2 GiB a day) and GIN growth after updates are assumed. | REQ-D2-07; C2's fillfactor and HOT updates |
