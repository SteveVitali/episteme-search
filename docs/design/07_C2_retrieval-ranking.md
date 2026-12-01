# 07_C2 — Retrieval and ranking

**Stream:** C
**Ledger rows covered:** C2
**Researched:** 2026-12-01
**Author:** row worker (C2)
**Depends on notes:** 01_A1, 02_A2, 03_A3, 04_B1, 05_B2
**Confidence overall:** medium. Lexical quality and latency are measured on real CC-NEWS text (A1's sample) and on a
1-million-document index built from it. Vector sizes, build times and latencies are measured on 1 million synthetic
vectors. No Voyage call was made (Q-41), so embedding quality, binary-quantisation loss, rerank quality and Voyage
latency are documented or assumed, never measured. Every timing comes from a laptop container capped at 2 CPUs and 6 GB
on a busy host, not from the VM; section 7 derates them.

## Summary

episteme-search retrieves from **one self-managed Postgres 18 with pgvector 0.8.7 and no other extension**. A search
runs a lexical leg and a dense leg in one snapshot, collapses syndicated copies, fuses the two by rank, reranks a short
window with Voyage, applies a mild recency prior and freezes the top 100 for paging.

| Stage | Decision | Deciding evidence |
|---|---|---|
| Lexical leg | Built-in full-text search. Match on a full-body `tsvector` (GIN). **Rank with `ts_rank` (never `ts_rank_cd`) on a small inline "head" vector** (headline, description, first 120 words). AND first, then one relaxation to ⌈0.6·n⌉-of-n over the 8 rarest terms when AND finds fewer than 20. Rank at most the 5,000 newest matches. | Known-item proxy on 15,958 real articles: MRR@10 0.822 (headlines) and 0.695 (3 keywords), against BM25's 0.846 and 0.670 (F3, F4). Ranking on the full-body vector reads TOAST at about 1 ms per match when cold; on first passes at 1 M the head vector cut p50 from 190–1,775 ms to 29–154 ms (F5). |
| BM25 extensions | None at launch. `pg_textsearch` (PostgreSQL licence) is the named upgrade behind the same interface. `pg_search` and VectorChord-bm25 are rejected: AGPL-3.0, and AGPL-3.0 or ELv2. | F2 |
| Dense leg | `voyage-4-lite`, 1,024-dimension float stored as `halfvec(1024)`. **Exact Hamming scan** over 1,024-bit codes in a narrow table, top 200, then **cosine rescoring**. No ANN index at launch. | At 1 M: p50 112–123 ms, p95 152–186 ms, exact under every filter. HNSW over binary codes averaged 0.69 recall of the exact path (minimum 0.00) and took 0.4–5 s p50 under date filters (F8, F9). |
| Embedding input | One vector per document over headline, description and body, cut at **512 tokens**; no chunks. | Halves embedding spend against whole documents (F11). Same window as Episteme-r2's same-event view (F12). |
| Filters | Every hard filter is a SQL predicate in both legs before any `LIMIT`. `listable` is written in the same transaction as a suppression; hydration and later pages re-check. | A3 F2, B2 D7 |
| Syndicated copies | **One result per group, with alternates** (`copy_count` on the card, `copies[]` on the document). `collapse_syndicated=false` returns copies separately. | A1 F10: 11% of US articles are copies. |
| Fusion and recency | Integer RRF, k = 60. Lists of 200; 10 slots reserved per list in a rerank window of 50; ties broken on `doc_id`. Recency multiplier 0.75 + 0.25·2^(−age/72 h), off when the caller sets a date bound. | A3 F1, F12 b |
| Rerank | `rerank-3-lite` on the window of 50, each document cut at 256 tokens: about 13,400 tokens, **$0.00027 per search**. Deadline 1 s, then `rerank-skipped`. | F6, F11 |
| Paging and similar | Frozen set of ≤ 100 per search, kept ≥ 10 min. Similar documents use the stored vector and make no Voyage call. | B1 D14, EP-04 |
| `sections` filter | **Dropped from v1.** 72.9% of US articles declare a section, but only 36.9% map to a usable vocabulary. | F10 |
| Latency (VM p95, derived) | `lexical` about 0.45 s; `hybrid` with rerank about 1.2 s (two serial Voyage calls); later pages under 0.1 s. | Section 7 |

## 1. What binds this note

- **Q-35 (with Q-34).**
  - Every admitted document is embedded, and the AI-use gate applies to Claude input only.
  - This note reads that as covering Voyage **reranking** too.
  - REQ-B2-11 ("never sent to any third-party model API … indexed lexically only") is superseded and needs a fold
    amendment (open question 3).
- **Q-33.** Wire and paywalled pages are teaser-only. Their lexical vectors, embedding input and rerank text use
  headline and teaser.
- **Q-22.** The publisher description is stored and **indexed**. Indexing is a search use; its display is off (B2 D1).
- **Q-41.** No Voyage calls here. The build's first Voyage call waits for the operator to switch off Voyage training on
  inputs.
- **Q-30 and Q-42.** The corpus is the US slice of CC-NEWS, about 1.0 M documents over 90 days (planning range
  0.85–3.0 M).
- **B1 §13.** C2 owns:
  - the match semantics of `q`;
  - fusion, rerank and collapse;
  - the meaning of `score`;
  - the determinism tie-break.
- **A3.**
  - RRF with quotas (REQ-A3-05).
  - Filters before any cut (REQ-A3-04).
  - No result on a compressed score alone, with ρ ≥ 0.97 (REQ-A3-06).
  - `space_id` (REQ-A3-07).
  - Collapse after filter (REQ-A3-03).
  - Deadlines and loud degradation (REQ-A3-24).

---

## 2. Findings

### F1 — Build on Postgres 18; pgvector 0.8.7 ships for Postgres 13–19

**Claim:** Postgres 19.0 was released on 2026-11-19 and 18.7 is current. pgvector 0.8.7 images exist for Postgres 13–19.
Among the BM25 extensions, `pg_textsearch` supports 17–19, `pg_search` ships "Postgres 15+" packages and
VectorChord-bm25 publishes images for 17 and 18.
**Status:** VERIFIED
**Evidence:**
- https://www.postgresql.org/support/versioning/: 19.0 first released 2026-11-19; 18.7 supported to 2030-11-14.
- Docker Hub tags for `pgvector/pgvector`: `0.8.7-pg19` pushed 2026-11-20, `0.8.7-pg18` on 2026-11-12.
- The pgvector README installs `v0.8.7`.
- The extension pages listed under F2.

**Retrieved:** 2026-12-01T18:24Z–18:30Z
**Implication for the spec:** Postgres 18 (seven minor releases in, supported by every candidate). Moving to 19 is a
later item for D1's runbook. C1 owns the final choice; nothing here needs 19.

### F2 — BM25 extensions: one permissive candidate, two copyleft

**Claim:** Built-in ranking has no IDF and reads each matching document's vector. Three extensions add BM25 with top-k
pruning. Only `pg_textsearch` is permissively licensed.
**Status:** VERIFIED (documentation). No extension was measured, because none is an allowed download for this row.
**Evidence:**

| | Built-in FTS | `pg_textsearch` | `pg_search` (ParadeDB) | VectorChord-bm25 |
|---|---|---|---|---|
| Licence | PostgreSQL | PostgreSQL | AGPL-3.0 (Community), commercial (Enterprise) | AGPL-3.0 or ELv2 |
| Postgres | all | 17, 18, 19 | 15+ (.deb/.rpm for Debian 12/13, Ubuntu 24.04/26.04, RHEL 9/10) | 17, 18 images |
| Ranking | `ts_rank`/`ts_rank_cd`, no IDF; "Ranking can be expensive since it requires consulting the `tsvector` of each matching document" | BM25, Block-Max WAND, `ORDER BY col <@> 'q' LIMIT k` | BM25 (Tantivy) | BM25, Block-WeakAnd, `bm25_limit` 100 |
| Tokens | text search configs | text search configs | own | `pg_tokenizer` models; "only tested against English" |
| Filters | exact (GIN bitmap AND B-tree) | other `WHERE` clauses post-filter after scoring; v1.6.0 runs "eligible Boolean filters" in the scan | not read | not read |
| Setup | none | `shared_preload_libraries` | `shared_preload_libraries`; needs pgvector from 0.25.0 | needs `pg_tokenizer` |
| Maturity | decades | GA v1.0.0 on 27 March; v1.6.0 on 23 November (year not shown; v1.6.0 adds Postgres 19, so 2026) | longer production record (Episteme-r2: unverified) | 92 commits; no stability statement |

Sources:
- https://www.postgresql.org/docs/18/textsearch-controls.html
- https://github.com/timescale/pg_textsearch (and its releases page)
- https://github.com/paradedb/paradedb
- https://www.paradedb.com/docs/operate/deploy/self-hosted/extension.md
- https://github.com/tensorchord/VectorChord-bm25

**What AGPL means for a hosted service.** AGPL §13: "if you modify the Program, your modified version must prominently
offer all users interacting with it remotely through a computer network … an opportunity to receive the Corresponding
Source". "Modify" excludes "the making of an exact copy" (§0).
- **Unmodified use:** `pg_search` running unmodified behind our own API owes no source offer under the plain text.
- **Any patch:** even a one-line fix in our build must be offered to every API user.
- **The merge:** the licence travels into the Episteme merge, and many organisations ban AGPL outright.
- **ELv2:** it forbids providing the software "as a hosted or managed service" that exposes "any substantial set of the
  features or functionality". A search API is arguably outside that clause, but it is a judgement call.
- **Who decides:** Q-40 leaves both licences to the operator. A PostgreSQL-licensed engine avoids the question.

Sources: https://www.gnu.org/licenses/agpl-3.0.txt; https://www.elastic.co/licensing/elastic-license.

Episteme-r2 fixes only the family ("Postgres-native BM25 extension") and defers the product to a benchmark on its own
corpus (`docs/adr/ADR-0039-stack-lexical.md`).
**Retrieved:** 2026-12-01T18:28Z–18:33Z; the releases page at 18:50Z
**Implication for the spec:** Launch on built-in FTS (D1). `pg_textsearch` is the one extension that needs no licence
ruling.

### F3 — On real news text, OR + `ts_rank` equals BM25; `ts_rank_cd` collapses under OR; AND misses a third of long queries

**Claim:** In a known-item test on A1's articles, OR matching ranked by `ts_rank` comes within 0.02 MRR of BM25. Under
OR, `ts_rank_cd` falls to a third of that. AND (the default of `websearch_to_tsquery`) finds nothing for 34.7% of
headline-length queries.
**Status:** VERIFIED (measured; a proxy task, not relevance labels)
**Evidence:**
- **Corpus:** 15,958 English articles of 100+ words, re-extracted with trafilatura 2.0.0 from A1's four CC-NEWS files.
- **Index:** article **bodies only**.
- **Queries:** for 495 US-outlet articles, the headline (with a trailing "| Outlet" removed) and 3 random content
  words of the headline.
- **Target:** the source article; a syndicated copy with the same text hash also counts.
- **BM25:** `bm25s` 0.3.17 with the Snowball English stemmer and stop words.

| Method | Headline MRR@10 | recall@100 | zero hits | 3 keywords MRR@10 | recall@100 |
|---|---|---|---|---|---|
| AND + `ts_rank_cd` (norm 0) | 0.569 | 0.600 | 34.7% | 0.665 | 0.838 |
| AND + `ts_rank` (norm 1) | 0.568 | 0.602 | 34.7% | 0.661 | 0.840 |
| OR + `ts_rank_cd` (norm 1 / 32) | 0.299 / 0.210 | 0.909 / 0.871 | 0 | 0.180 / 0.149 | 0.776 / 0.754 |
| **OR + `ts_rank` (norm 1)** | **0.841** | 0.992 | 0 | 0.651 | 0.945 |
| BM25 (k1 1.2, b 0.75 / k1 0.9, b 0.4) | 0.846 / 0.856 | 0.992 / 0.990 | 0 | 0.670 / 0.667 | 0.945 / 0.947 |

At 16 k documents, OR queries already took a median of 80–106 ms, against 0.3 ms for AND.
**Retrieved:** 2026-12-01T18:33Z (measured)
**Implication for the spec:**
- Rank with `ts_rank` and normalisation 1, never `ts_rank_cd`.
- Use neither plain AND (loses long queries) nor plain OR (unaffordable at 1 M documents, F5).

### F4 — AND-then-relax reaches BM25 quality, and ranking on a small head vector loses nothing

**Claim:** "AND; if fewer than 20 hits, add ⌈0.6·n⌉-of-n over the 8 rarest lexemes" reaches BM25 quality on the same
proxy. Ranking by a head vector (description plus the first 120 body words) instead of the full body is as good or
better.
**Status:** VERIFIED (measured; 298 targets)
**Evidence:**
- **Rarity order:** lexemes sorted by document frequency from a `ts_stat` table.
- **Relaxed query:** an OR of the ⌈0.6·n⌉-term AND combinations, which GIN evaluates directly.
- **Order:** AND hits stay ahead of relaxed hits.

| Strategy | Ranked by | Headline MRR@10 / recall@100 | 3 keywords | 2 keywords |
|---|---|---|---|---|
| AND only | full body | 0.608 / 0.654 | 0.647 / 0.836 | 0.474 / 0.846 |
| AND then relax | full body | 0.828 / 0.943 | 0.673 / 0.933 | 0.474 / 0.846 |
| **AND then relax** | **head vector** | **0.822 / 0.943** | **0.695 / 0.930** | **0.544 / 0.842** |
| BM25 (F3) | full body | 0.846 / 0.992 | 0.670 / 0.945 | — |

Sizes and relaxation rates:
- **Head vector:** 1,007 bytes on average (compressed), stored inline. The full-body vector is 3,188 bytes and goes to
  TOAST.
- **Relaxation needed** at 16 k documents: 97% of headline queries, 72% of 3-keyword queries and 43% of 2-keyword
  queries. At 1 M documents, AND alone almost always sufficed: 0 of 39 headline queries relaxed (F5).

**Retrieved:** 2026-12-01T18:47Z, 19:30Z (measured)
**Implication for the spec:** D2. D3's golden set re-checks the method against an offline `bm25s` run over its frozen
corpus. That run costs nothing and makes the `pg_textsearch` trigger measurable.

### F5 — At 1 M documents, ranking on the full-body vector is TOAST-bound; on the head vector it is not

**Claim:** At 1 M documents, ranking matches by the full-body vector costs about 1 ms per match cold and about 25 µs warm.
Its 3.7 GB of TOAST cannot stay cached on an 8 GB VM. Ranking by an inline head vector cut first-pass p50 by 1.7–14×.
**Status:** VERIFIED (measured; synthetic corpus, caveat below)
**Evidence:**
- **Corpus.** 1,000,000 documents. Each is one of A1's real articles with its sentences shuffled and 30% of them
  swapped for other articles' sentences. Dates are uniform over 90 days; 150 Zipf-distributed outlets. Term frequencies
  scale about linearly, which is pessimistic: each source article has about 63 relatives.
- **Sizes and builds (2 CPUs).**
  - Load: about 2,200 documents a second (two writers).
  - Heap: 445 MB; `tsvector` TOAST (pglz): 3,685 MB.
  - GIN: 615 MB, built in 5 min 9 s (`maintenance_work_mem` 1 GB). It grew to 1,439 MB after one full-table `UPDATE`,
    so set a fillfactor for HOT updates (section 5).
  - B-trees: 1.4 s each. `ts_stat` over 1 M rows: 141.5 s.
- **Latency per pass** (39 headline, 39 three-keyword and 39 two-keyword queries plus 6 broad ones; rank cap 5,000; 20 s
  timeout; p50 / p95):

| Query kind | Full-body ranking (first pass) | Head ranking (first pass) | Head ranking (second pass) | Matches ranked p50 / p95 |
|---|---|---|---|---|
| headline | 190 / 724 ms | 113 / 550 ms | **95 / 207 ms** | 89 / 692 |
| 3 keywords | 406 / 3,759 ms | 29 / 276 ms | **21 / 88 ms** | 629 / 5,001 |
| 2 keywords | 1,775 / 10,967 ms | 154 / 16,402 ms (one timeout) | **72 / 1,070 ms** | 3,007 / 5,001 (14 of 39 capped) |
| broad ("police", "trump tariffs" …) | 531 / 2,204 ms | 282 / 410 ms | **321 / 432 ms** | 5,001 (capped) |
| all 123 | — | 92 / 1,216 ms | **64 / 494 ms** | — |

- **Cold against warm** (full-body vector, "school board", 5,000 ranked): 5.4 s cold, then 168 and 203 ms warm.

**Caveat:** the 1 M head vector is headline plus description only (`ts_filter(tsv, '{a,b}')`, 330 B), because the
synthetic documents keep no text. The production head adds 120 words and is about 1 KB, also inline. The remaining
tail is 2-word queries matching thousands of documents, where the match-and-sort step visits every matching heap row.
**Retrieved:** 2026-12-01T18:51Z–19:49Z (measured)
**Implication for the spec:**
- D2 ranks only on the head vector and caps ranking at the 5,000 newest matches.
- The full-body TOAST (3.7 GB per million documents) stays on disk, read only for phrase re-checks.
- `search_text` must stay cached (section 6).
- The 2-keyword tail is the trigger to watch for `pg_textsearch` (D1).

### F6 — Voyage documentation for `voyage-4-lite` and `rerank-3-lite`

**Claim:** `voyage-4-lite` has a 32 k-token context and outputs 2,048, 1,024 (default), 512 or 256 dimensions as float,
int8, uint8, binary or ubinary. `rerank-3-lite` takes ≤ 1,000 documents with a 32 k-token query-plus-document limit.
Both cost $0.02 per million tokens, with 200 M free tokens per account.
**Status:** VERIFIED (documentation). Quality by dimension and type is UNVERIFIED: nothing is published for
`voyage-4-lite`.
**Evidence:**
- **Embeddings** (https://docs.voyageai.com/docs/embeddings): `input_type` `query`/`document` prepends a prompt (the two
  stay compatible); 1,000 texts and 1 M tokens per request; truncation on by default; voyage-4 models are mutually
  compatible.
- **Dimensions and quantisation** (https://docs.voyageai.com/docs/flexible-dimensions-and-quantization):
  - Matryoshka: "the first k entries of a 2048-dimensional embedding also form a valid k-dimensional embedding".
  - Binary: "values less than or equal to zero will be quantized to a binary zero, and positive values to a binary
    one", packed most-significant bit first.
  - No quality figures.
- **voyage-4 announcement** (https://blog.voyageai.com/2026/01/15/voyage-4/): `voyage-4-lite` "approaches the retrieval
  accuracy of `voyage-3.5`".
- **voyage-3.5 announcement** (https://blog.voyageai.com/2025/05/20/voyage-3-5/), for `voyage-3.5-lite` against
  OpenAI-v3-large: int8 at 2,048 dimensions +6.35%; binary at 1,024 +1.29%; full-precision rescoring of binary results
  "up to … 6.89%" better than binary alone.
- **Reranker** (https://docs.voyageai.com/docs/reranker): `rerank-3-lite` allows 32 k tokens per pair, 8 k query tokens
  and 600 K per request. Tokens = "query tokens × the number of documents + sum of the number of tokens in all
  documents".
- **Pricing** (https://docs.voyageai.com/docs/pricing): $0.02 per million tokens for both, with 200 M free tokens
  ("free for every account"; whether the allowance renews is not stated).
- **Rate limits** (https://docs.voyageai.com/docs/rate-limits): tier 1 requires a payment method; 16 M TPM for
  embeddings and 4 M TPM for rerank, 2,000 RPM each.

**Retrieved:** 2026-12-01T18:26Z–18:28Z
**Implication for the spec:** Request float at 1,024 dimensions. pgvector has no int8 type, so Voyage's int8 and binary
outputs add nothing; Postgres derives the binary code with the same sign rule (F7). Rerank cost grows with window ×
(query + document tokens).

### F7 — pgvector 0.8.7: types and limits

**Claim:** HNSW indexes `vector` up to 2,000 dimensions, `halfvec` up to 4,000 and `bit` up to 64,000. A `halfvec`
takes 2·d + 8 bytes. `binary_quantize` maps values > 0 to 1 and values ≤ 0 to 0, the same rule as Voyage.
**Status:** VERIFIED (documentation and a SQL check)
**Evidence:**
- **README** (https://github.com/pgvector/pgvector/blob/master/README.md):
  - The limits and the size formula.
  - The binary-quantisation example re-ranks candidates by the original vectors.
  - Defaults: `ef_search` 40, `m` 16, `ef_construction` 64.
  - Iterative scans: `hnsw.iterative_scan` (`strict_order`/`relaxed_order`), `hnsw.max_scan_tuples` 20,000.
  - With approximate indexes, filtering happens after the index scan.
- **Licence:** PostgreSQL License (https://raw.githubusercontent.com/pgvector/pgvector/master/LICENSE).
- **SQL check:** `binary_quantize('[0,-1,1,0.5]'::halfvec)` returns `0011`.

**Retrieved:** 2026-12-01T18:29Z; SQL check at 18:56Z
**Implication for the spec:**
- `halfvec(1024)` (2,056 B) is the stored truth. It needs `SET STORAGE PLAIN`; at 2,056 B it would otherwise cross the
  TOAST threshold.
- The code is `binary_quantize(emb)::bit(1024)`.
- A 2,048-dimension `vector` could not be HNSW-indexed.

### F8 — 1 M synthetic vectors: the exact binary scan is predictable; HNSW over binary codes is not

**Claim:** An exact Hamming scan over a narrow 1 M-row code table, with cosine rescoring of 200, answers in 112–123 ms p50
and 152–186 ms p95 on 2 CPUs, and is exact. HNSW over the same codes recovered on average 0.69 of the exact path's top
200 (minimum 0.00). HNSW over a continuous `halfvec(512)` recovered 1.00.
**Status:** VERIFIED for sizes, builds and latency. Recall is synthetic (caveat below).
**Evidence:**
- **Data:**
  - 1,000,000 vectors at 1,024 dimensions.
  - 5,000 Zipf "stories", each alive for a few days.
  - Document = normalise(mean + story centre + noise), with Matryoshka-like decaying per-dimension variance.
  - Same-story cosine 0.75, other 0.30.
  - 200 queries (story centre plus noise).
- **Truth:** the exact cosine top 100, recomputed in numpy from the seeded generator; it matched Postgres on 6 of 6
  queries checked.

| Object (1 M rows unless noted) | Size | Build, 2 CPUs |
|---|---|---|
| Heap: `halfvec(1024)` PLAIN plus filter columns | 2,605 MB | 222 s load |
| HNSW on `binary_quantize(emb)::bit(1024)` (m 16, ef_c 64) | 414 MB | 254 s |
| Narrow code table (id, date, outlet, flag, `bit(1024)`) | 182 MB | 70 s |
| HNSW on `halfvec(512)` at 250 k (1.30 KB per vector) | 326 MB, so about 1.3 GB per million | 165 s, about 12 min per million (derived) |

| Dense strategy (40 queries, warm) | p50 | p95 | Recall of the exact path it approximates |
|---|---|---|---|
| Exact float scan, no index | 9,005 ms | 14,759 ms | 1.00 |
| Exact Hamming top 200, no worker / 1 worker | 193 / 99 ms | 247 / 139 ms | — |
| **Exact Hamming top 200 + cosine rescoring** | **112–123 ms** | **152–186 ms** | 0.98 (the ceiling set by Hamming ties) |
| Exact Hamming top 400 + rescoring | 291 ms | 951 ms | 0.99 |
| HNSW binary, top 200–400 + rescoring, `ef_search` 200 | 63–145 ms | 129–317 ms | 0.69 (min 0.00) |
| HNSW `halfvec(512)`, 250 k, `ef_search` 100 | 7.0 ms | 13.6 ms | 1.00 against exact 512-d (min 1.00) |

**Caveat:** recall against the float truth for the binary paths (0.44–0.72) says nothing about Voyage. Isotropic
synthetic noise plus a shared mean make sign bits weak, whereas Voyage trains with quantisation in mind and reports that
rescoring recovers most of the loss (F6). Only REQ-C2-09's ρ gate, with real vectors, settles it.
**Retrieved:** 2026-12-01T18:47Z–19:30Z (measured)
**Implication for the spec:**
- D3 (exact binary scan plus rescoring) is the launch design.
- HNSW over binary codes is rejected.
- HNSW over the `halfvec(512)` prefix is the graduation path.

### F9 — Filtered approximate search is the dangerous case

**Claim:** With HNSW on binary codes and the filter columns in the wide heap, date filters took seconds. The exact scan
answers the same filters in 54–107 ms. For single-outlet filters the planner already chose the B-tree and an exact sort.
**Status:** VERIFIED (measured; stories correlate with time, so a date filter is anti-correlated with older-story
queries, as in news)
**Evidence:**

| Filter (eligible rows) | HNSW binary + rescore 400, p50 / p95 (ef 100–400) | Exact Hamming + rescore 200, p50 / p95 | Plan chosen with HNSW present |
|---|---|---|---|
| none (1,000,000) | 25–294 / 98–504 ms | 123 / 186 ms | HNSW |
| last 7 days (137,863) | 413–1,580 / 1,462–7,973 ms | 107 / 165 ms | HNSW |
| 30 days and 3 outlets (24,350) | 1,024–5,373 / 3,940–9,025 ms | 54 / 84 ms | HNSW |
| outlet #40 (5,189) | 20–23 / 25–37 ms | 20 / 29 ms | B-tree, exact |
| outlet #140 (1,618) | 9–10 / 12–16 ms | 11 / 19 ms | B-tree, exact |

All runs returned 100 of 100. The iterative scan fills by visiting up to `max_scan_tuples` heap rows.
**Retrieved:** 2026-12-01T19:05Z–19:25Z (measured)
**Implication for the spec:** Any approximate path needs an exact path for selective or anti-correlated filters, and an
under-fill fallback (REQ-C2-26). The exact scan needs neither.

### F10 — Section metadata: declared on 73% of US articles, usable on 37%

**Claim:** 72.9% of 2,775 US-outlet articles declare a section, but the values are 529 distinct strings over 102
domains. Mapped onto a 16-slug vocabulary, 36.9% get a slug.
**Status:** VERIFIED (measured)
**Evidence:**
- **Declared:** 51.9% in meta (`article:section` and similar), 48.0% in JSON-LD `articleSection`, 72.9% in either.
- **Other sources:** trafilatura `categories` 67.3%; a plausible first URL path segment 64.0%.
- **Mapped shares:** sports 11.0%, entertainment 7.5%, business 4.9%, local 3.8%, politics 2.5%, national 2.1%, world
  1.7%, and every other slug under 1%.
- **Unusable:** unmapped values 36.0% (led by "news" at 9.3%, then "trending", "npr-news" and team names); no section
  27.1%.

**Retrieved:** 2026-12-01T18:29Z (measured)
**Implication for the spec:** The wave-1 fold's bar (about half the documents) is not met for a usable filter (D12).

### F11 — Token sizes for embedding and rerank inputs

**Claim:** A US article's embedding input (headline, description, body) averages about 1,024 tokens. A 512-token cap
averages 471 tokens and truncates 74% of articles. A 256-token rerank text averages 253 tokens.
**Status:** PARTIALLY VERIFIED. Word counts are measured; 1.3 tokens per word is an **assumption** (Voyage's tokenizer
is not an allowed download).
**Evidence:** 2,775 US-outlet articles.
- **Body:** 752 words mean, 538 p50, 1,398 p90, 4,199 p99.
- **Headline:** 12.6 words. **Description:** 25.0 words (present on 94.9%).
- **Whole input:** mean 1,024 tokens, p50 746, p90 1,855, p99 5,499.
- **Mean embedded at each cap:** 253 (cap 256, 95% truncated), 471 (512, 74%), 721 (1,024, 28%), 880 (2,048, 9%).

**Retrieved:** 2026-12-01T18:30Z (measured)
**Implication for the spec:** These feed section 6. D2 replaces the 1.3 ratio with `usage.total_tokens` from the first
real Voyage calls.

### F12 — Episteme-r2 precedents

**Claim:** Episteme-r2 ratified hybrid retrieval with RRF (configurable `rrf_k` and pool), an optional rerank of the fused
top N with a +0.03 nDCG@10 promotion gate, and a same-event embedding window of "title + lede + first N sentences" at
about 512 tokens.
**Status:** VERIFIED (read, Episteme-r2 at `e1a536ed`)
**Evidence:**
- `docs/adr/ADR-0097-hybrid-retrieval-rerank.md`
- `docs/research/I5_embeddings_retrieval.md` (the `event` view)
- `docs/adr/ADR-0039-stack-lexical.md`
- `docs/adr/ADR-0094-neardup-syndication-lineage.md` (a `syndication_lineage_id`; `common_source_overlap` kept apart
  from `near_dup`)

**Retrieved:** 2026-12-01T18:40Z
**Implication for the spec:**
- D9 adopts the gate.
- D4 adopts the window.
- D6 collapses only `near_dup` groups.

---

## 3. Decisions

### D1 — Lexical engine: built-in FTS at launch; `pg_textsearch` is the named upgrade

**Decision:** Postgres built-in full-text search (`english` configuration), behind a `LexicalRetriever` interface whose
launch implementation is SQL over `search_text` (section 5).
**Alternatives rejected:**
- *`pg_search`*: AGPL-3.0, so it needs an operator licence ruling under Q-40. It is also heavier to run.
- *VectorChord-bm25*: AGPL-3.0 or ELv2. It does not use Postgres text configurations, is tested on English only and is
  young.
- *`pg_textsearch` now*: a strong candidate, but GA for eight months, it needs `shared_preload_libraries`, its
  post-filtering risks under-fill under outlet filters, and it could not be measured here.
- *RUM indexes*: not evaluated.

**Why:** AND-then-relax with head ranking is within 0.024 MRR of BM25 on headlines and above it on 3-keyword queries
(F4). It adds no dependency and raises no licence question, and the rerank reorders the top 50 anyway.
**Revisit when:** the lexical leg's p95 on the VM benchmark exceeds 400 ms (REQ-C2-23), or D3 finds lexical-only
nDCG@10 at least 0.03 below an offline BM25 run on the same frozen corpus. Either one opens a one-ticket `pg_textsearch`
spike behind the same interface.

### D2 — Lexical matching and ranking

**Decision:**
1. **Parsing:** `websearch_to_tsquery('english', q)`: `"phrases"` become `<->`, `-term` becomes NOT, `or` becomes `|`.
   This is B1's `q` syntax.
2. **Matching vector:** `tsv` = headline A ‖ description B ‖ body D, GIN-indexed. It stays in TOAST and is read only on
   phrase or lossy-bitmap re-checks.
3. **Ranking vector:** `tsv_head` = headline A ‖ description B ‖ the first 120 body words D, kept inline.
4. **Teaser-only documents:** headline A ‖ teaser B for both vectors.
5. **Level 1:** the AND query.
6. **Level 2:** if level 1 gives fewer than 20 eligible matches and there are at least 3 positive lexemes outside
   phrases, add the matches of ⌈0.6·n′⌉-of-n′ over the n′ = min(n, 8) rarest lexemes (from `lexeme_df`). Phrases and
   negations stay ANDed into every clause, and level-1 hits stay first.
7. **Rank cap:** each level ranks at most its **5,000 newest** eligible matches. Hitting the cap is a metric, not a
   notice.
8. **Ranking:** `ts_rank(tsv_head, q, 1)` with the default weights {D 0.1, C 0.2, B 0.4, A 1.0}. Ties go to
   `published_at` descending, then `doc_id`. The list holds at most 200.

**Alternatives rejected:**
- *`ts_rank_cd`*: F3.
- *Ranking on `tsv`*: F5.
- *Multi-step relaxation* (n−1, n−2, …): more queries for no measured gain.
- *Stripping positions*: phrases need them.

**Why:** F3 to F5.
**Revisit when:** D1's triggers fire, or D3 measures a better relaxation fraction, hit threshold or head length. All
three are configuration.

### D3 — Dense leg: exact Hamming scan with cosine rescoring; no ANN index at launch

**Decision:**
- **Model:** `voyage-4-lite`, `output_dimension` 1024, `output_dtype` float, `input_type` `document` or `query`.
- **Stored truth:** `doc_embeddings.emb halfvec(1024)` with a `space_id`.
- **Code:** `search_docs.code = binary_quantize(emb)::bit(1024)`, written in the same transaction.
- **Candidates:** the exact top C = 200 by Hamming distance under the request's filters (a scan of the narrow
  `search_docs`).
- **Rescoring:** by cosine against `emb`, with ties broken by `doc_id`. No candidate is returned on its Hamming score.
- **Parallelism:** `max_parallel_workers_per_gather` = 1 on 2 vCPUs.

**Alternatives rejected:**
- *HNSW on binary codes*: graph recall 0.69 with a minimum of 0, and seconds under date filters (F8, F9).
- *HNSW on `halfvec(1024)`*: about 2.3 GB per million (2,056 B + 270 B graph overhead, derived from F8), too much for
  8 GB.
- *Exact float scan*: 9 s.
- *Voyage int8 output*: pgvector has no int8 type.
- *2,048 dimensions*: not HNSW-indexable as `vector`, double the storage, unpublished gain.
- *512-dimension storage only*: saves 1 GB but closes the rescoring path.

**Why:**
- Exact under every filter.
- No index build: a model change recomputes one column (70 s per million).
- 182 MB of RAM per million documents.
- Linear, predictable latency.
- It is the prior private design input's "flat exact scan" first stage (A3 F3).

**Revisit when:** the dense p95 on the VM exceeds 350 ms, or the corpus passes 1.5 M. Then graduate to REQ-C2-26 (HNSW
on `(subvector(emb, 1, 512)::halfvec(512)) halfvec_cosine_ops`). If ρ fails (REQ-C2-09), raise C to 400–1,000 before
graduating.

### D4 — One vector per document over a 512-token lead (fold: whole document against chunks)

**Decision:**
- **Input:** headline ⏎⏎ description ⏎⏎ body, cut at **512 tokens** by the model's tokenizer before the call, so the
  cost is set on our side.
- **Teaser-only documents:** headline and teaser.
- **One vector per document, no chunks.**
- **Re-embedding:** only on material change (REQ-A3-08). A changed cap or template is a new `space_id`.

**Alternatives rejected** (11.5 k documents a day, $0.02 per million tokens):

| Option | Mean tokens | Per month | 90-day backfill | Verdict |
|---|---|---|---|---|
| Whole document | 1,024 | $7.07 | $17.2 | Twice the cost, for depth the full-body lexical index already covers; long bodies dilute one vector |
| Chunks of about 400 tokens, best chunk wins | about 1,100 | $7.6 | $18.8 | K4 forbids passages, so chunks buy no output, and they multiply scan cost and RAM 2.5× |
| 256 cap | 253 | $1.75 | $1.2 | Truncates 95% of articles |
| **512 cap** | **471** | **$3.25** | **$5.75** | chosen |

**Why:** News leads carry the topic, Episteme-r2 uses the same window (F12), and the cap halves a monthly budget line.
**Revisit when:** D3's "deep detail" slice shows dense recall@100 trailing lexical by more than 0.1. Then move to a
1,024-token cap as a new space.

### D5 — Filters before the top-k cut, and removals

**Decision:**
- **Predicates in both legs before any `LIMIT`:**
  - `listable`;
  - `published_at ≥ window_start` and the request's date bounds;
  - `source_id = ANY(sources)` and `NOT (source_id = ANY(exclude_sources))`;
  - `space_id = active` (dense leg only).
- **SQL per request:** built with only the predicates in use.
- **`listable`:** one materialised flag, false for a `remove` suppression, outside the window, with no rights record
  (REQ-B2-07) or under `search=no`.
- **Who writes it:** only one function, called by the suppression command, the rights resolver and the retention job in
  the same transaction as their own record. Host and prefix scopes update every matching row in that transaction.
- **Hydration:** every page and surface re-checks the current suppression predicate (REQ-B2-19). Failures are skipped
  and the page fills from later ranks.

**Alternatives rejected:**
- *Joining the suppression table inside the legs*: host and prefix scopes make it a scan per query.
- *Post-filtering after fusion*: under-fill, and ineligible documents holding ranks.

**Why:** The exact scan and the GIN bitmap with B-trees are both exact under any filter.
**Revisit when:** an approximate path ships (REQ-C2-26).

### D6 — Syndicated copies: one result with alternates (fold settled)

**Decision:**
- **Groups:** C3's star clusters of `near_dup` lineage (`syn_group_id`). Never `common_source_overlap`, never same-URL
  revisions.
- **Collapse** (`collapse_syndicated=true`, the default; always on for Ask and similar): each leg's list collapses by
  group **after filters and before fusion**, keeping the member with the best rank in that list.
- **Representative:** the elected canonical if it passed the filters, else the best-fused member; ties go to the
  earliest `published_at`, then `doc_id`.
- **`copy_count`:** currently listable members. It describes the group and does not depend on the request's filters.
- **Copies:** `GET /v1/documents/{id}` lists ≤ 20 (B1).
- **`false`:** returns every eligible copy separately.

**Alternatives rejected:**
- *Separate results, representative first*: one AP story on 20 member sites would fill two pages with the same text and
  be counted 20 times in fusion and in Ask's pack.
- *Dropping copies at ingest*: breaks outlet filters (REQ-A3-03).

**Why:** A1 F10 (11% copies); B1 already carries `copy_count` and `copies[]`. Because collapse follows the filters, a
query filtered to the syndicating outlet returns that outlet's copy.
**Revisit when:** users ask for per-outlet listings by default; the parameter exists.

### D7 — Rank fusion

**Decision:**
- **Lists:** RRF over the collapsed lexical list L and dense list V, each ≤ 200.
- **Score:** `score(g) = Σ ⌊10⁹ / (60 + rank)⌋` in integers; equal weights (configuration).
- **Rerank window** (W = 50): first the top 10 of L and the top 10 of V (deduplicated), then fused order.
- **Frozen set:** the window, then fused order up to 100.
- **Ties:** broken on `doc_id`.
- **Single-leg cases:** `lexical` and `semantic` use one list; a degraded `hybrid` uses L alone with
  `retrieval-degraded`.

**Alternatives rejected:**
- *Convex score combination*: needs calibrated scores.
- *No quotas*: a rare identifier found only by the lexical leg at rank 3 lands near fused rank 70 (A3 F1).

**Why:** A3 F1; Episteme-r2 ADR-0097.
**Revisit when:** D3 shows convex fusion or other weights win by at least 0.02 nDCG@10.

### D8 — Recency prior

**Decision:**
- **Multiplier:** `m(age) = 0.75 + 0.25 · 2^(−age / 72 h)`: 1.0 at the watermark, 0.875 at 3 days, 0.80 at 7 days, about
  0.75 at 30 days.
- **Age:** measured from `freshness.ingested_through`, not the wall clock, so ordering stays deterministic at a
  watermark.
- **Where applied:** to rerank scores, or to fused scores when rerank is skipped or the mode is `lexical`.
- **Off:** when a date bound is given, for similar documents and for `sort=newest`.
- **Never a filter:** it never adds or relaxes one (A3 F12 b).

**Alternatives rejected:**
- *Recency as a third RRF list*: floods the window with fresh, weak matches.
- *An implicit default window*: a filter the caller did not ask for.

**Why:** News decays, but a 25% ceiling keeps a much better older match above a weak fresh one.
**Revisit when:** D3 tunes the floor (0.6–0.9) and the half-life (24 h–14 d) on a time-sensitive slice.

### D9 — Reranking with `rerank-3-lite`

**Decision:**
- **Modes:** `hybrid` and `semantic` only; `lexical` makes no Voyage call (B1).
- **Input:** the query `q` and the W = 50 window (configurable 20–100), each document as headline ⏎ description ⏎ body
  lead, cut at 256 tokens (teaser-only: headline and teaser).
- **Output:** the window reordered by `relevance_score × m(age)`; ranks 51–100 follow in fused order.
- **Failure:** deadline 1.0 s and no retry. On a timeout, error or exhausted budget the fused order stands and
  `rerank-skipped` is added.
- **Cost:** about 50 × (15 + 253) ≈ 13,400 tokens, $0.00027 per first page; later pages reuse the frozen set.
- **Budget:** spend meters into a global Voyage budget (REQ-C2-16), and rerank is the first thing switched off.
- **Promotion gate:** rerank ships on only if D3 measures at least +0.03 nDCG@10 over the fused order (REQ-C2-28,
  Episteme-r2 ADR-0097).

**Alternatives rejected:**
- *A window of 100*: double the tokens and latency for ranks beyond page five.
- *Full-text input*: about 4× the tokens.
- *No rerank*: drops the stage that ADR-0097 (citing BEIR) credits with most of the quality gain, which costs under $1 a
  day below about 3,700 searches a day.

**Why:** F6, F11; B1 D14 anticipated a depth of 50.
**Revisit when:** the gate fails (off); rerank p95 exceeds 600 ms (W = 30); or the budget binds daily (W = 30, then off
for MCP-originated searches first).

### D10 — The frozen result set behind B1's paging

**Decision:**
- **Contents:** the first page writes up to 100 representatives to `search_sets`: ordered `doc_ids`, `scores`, the
  served mode, notices, `params_hash`, `read_model_watermark` and `expires_at` (≥ 10 min).
- **Storage:** an UNLOGGED table, about 1.5 KB per set, swept every minute. A crash empties it, which B1 already covers
  as `400 invalid-cursor`.
- **Paging:** a later page slices after the cursor's rank, re-checks suppressions and never re-ranks or calls Voyage.
- **`sort=newest`:** re-orders the stored set by `published_at` descending, then `doc_id`.
- **Similar documents:** use the same table.
- **Ownership:** C1 owns its DDL and the sweep; this note fixes its contents.

**Alternatives rejected:**
- *Re-running the query per page*: pages drift and Voyage is paid again.
- *Process memory*: lost on deploy and not shared between workers.

**Why:** B1 D14, REQ-B1-19.
**Revisit when:** the sweep costs more than 1% of a CPU.

### D11 — Similar documents

**Decision:**
- **Pipeline:** D3's, on the stored vector, with EP-04's filters.
- **Exclusions:** the document and its group (`syn_group_id IS DISTINCT FROM g`).
- **Left out:** no lexical leg, no rerank, no recency.
- **Score:** cosine to 4 decimal places.
- **Collapse and freeze:** as D6 and D10.
- **Embedding still queued:** `409 similar-not-available` (`no_embedding`), a transient state under Q-35.
- **Cost:** no Voyage call (REQ-B1-24).

**Alternatives rejected:**
- *Reranking with the headline as the query*: spends tokens on a read B1 keeps free of model calls.

**Why:** B1 EP-04, Q-35.
**Revisit when:** D3 finds "more like this" lagging; then add the lexical leg with the headline as query.

### D12 — `sections` filter dropped from v1 (fold settled)

**Decision:**
- **Removed:** the `sections` parameter from EP-01, EP-04 and Ask, and `query.sections` from Monitors.
- **Kept:** `section` on cards, as the publisher-declared value normalised to a slug, or null.
- **Later:** re-adding the parameter is additive.

**Alternatives rejected:**
- *Keep it with documented partial coverage*: `sections=politics` would silently miss "national-politics" and the 63%
  of US articles with no usable section (F10).
- *Embedding-based classification*: a model feature with its own evaluation.

**Why:** F10 against the fold's bar.
**Revisit when:** a mapping or classifier assigns a slug to at least 50% of documents with at least 0.9 precision on 200
labelled articles.

### D13 — Ask retrieval (C2's part)

**Decision:**
- **Pipeline:** Ask runs the hybrid pipeline with the request's filters.
- **Context pack:** walk the frozen order, skip `ai_input = deny` (counted for `ai-input-excluded`), and take the first
  `max_documents`. Teaser-only documents contribute headline and teaser only (Q-33).
- **Under-fill:** if the 100 hold too few eligible documents, re-run the legs with `ai_input` as a hard predicate.
- **Ownership:** C4 owns the pack's text and its cut.

**Alternatives rejected:**
- *A hard predicate from the start*: the notice could then not count what was excluded.

**Why:** B1 EP-06 step 1. A2 puts 93% of documents at `ai_input = allow`, so the fallback should be rare.
**Revisit when:** C4 prefers the hard predicate. The count then becomes unknown and the notice is dropped.

### D14 — Degradation, determinism and `score`

**Decision:**
- **Query embedding:** deadline 0.8 s, no retry, falling back to lexical with `retrieval-degraded`
  (`served: "lexical"`).
- **Rerank:** as D9.
- **Database error:** 503.
- **Filters and removals:** never degrade.
- **Determinism:** every SQL order ends in `doc_id`, RRF is integer, recency age is measured from the watermark, and
  test fakes are deterministic.
- **`score`:** monotone in rank within a set and in (0, 1].
  - Reranked items: `relevance_score × m`.
  - The fused tail: scaled below the lowest reranked score.
  - Lexical mode or rerank skipped: `m × fused / max fused`.
  - Similar documents: raw cosine.
  - Never comparable across sets.

**Why:** B1 §13, REQ-A3-24, REQ-B1-21/22.

---

## 4. The search pipeline (normative)

| # | Step | Notes |
|---|---|---|
| 1 | Validate, authenticate, take quota | B1, C6 |
| 2 | Open one `REPEATABLE READ` transaction; read `read_model_watermark` and `freshness` | One snapshot for both legs (C1) |
| 3 | Concurrently: (a) the lexical leg (D2) on that connection; (b) the Voyage query embedding (`hybrid`/`semantic`). The embedding first checks a process LRU (10,000 entries, 24 h, keyed by a hash of the normalised `q` and `space_id`; no query text is persisted, Q-28) | Embedding deadline 0.8 s |
| 4 | Dense leg (D3) in the same transaction | Exact Hamming top 200, then rescoring |
| 5 | Collapse each list (D6); fuse (D7) | Python, ≤ 400 rows |
| 6 | Rerank the window of 50 (D9) | Deadline 1.0 s |
| 7 | Recency (D8); assemble ≤ 100; write the frozen set (D10) | |
| 8 | Hydrate the page with the suppression re-check; compute `copy_count` | Skipped rows fill from later ranks |
| 9 | Meter Voyage tokens and the request (REQ-C2-16, C6) | |

```sql
-- Lexical leg, level 1 (level 2 substitutes the relaxed tsquery). Outlet predicates appear only when requested.
WITH m AS MATERIALIZED (
  SELECT doc_id FROM search_text
  WHERE tsv @@ $tq AND listable AND published_at >= $lo AND published_at < $hi
  ORDER BY published_at DESC LIMIT 5001)                                  -- rank cap
SELECT t.doc_id, t.syn_group_id, t.syn_canonical, ts_rank(t.tsv_head, $tq, 1) AS r
FROM m JOIN search_text t USING (doc_id)
ORDER BY r DESC, t.published_at DESC, t.doc_id LIMIT 200;

-- Dense leg (search and similar; similar adds doc_id <> $self AND syn_group_id IS DISTINCT FROM $g).
SELECT c.doc_id, c.syn_group_id, c.syn_canonical, 1 - (e.emb <=> $qv) AS cos
FROM (SELECT doc_id, syn_group_id, syn_canonical FROM search_docs
      WHERE listable AND space_id = $space AND published_at >= $lo AND published_at < $hi
      ORDER BY code <~> binary_quantize($qv::halfvec(1024))::bit(1024), doc_id LIMIT 200) c
JOIN doc_embeddings e USING (doc_id)
ORDER BY e.emb <=> $qv, c.doc_id LIMIT 200;
```

---

## 5. Retrieval index DDL (normative; C2 owns it)

C1 owns `documents`, `sources`, the suppression store, `search_sets` and the document key. This DDL assumes
`documents.doc_id bigint`, the internal surrogate behind the public `doc_` UUIDv7. C1 may rename it but must keep
`search_docs` narrow: unfiltered dense queries read all of it.

```sql
CREATE EXTENSION IF NOT EXISTS vector;                -- pgvector 0.8.7: the only extension retrieval needs

CREATE TABLE embedding_spaces (                       -- REQ-A3-07
  space_id smallint PRIMARY KEY, model text NOT NULL,           -- 'voyage-4-lite'
  dimension int NOT NULL, output_dtype text NOT NULL,           -- 1024, 'float' (stored as halfvec)
  input_template text NOT NULL,                                 -- 'title\n\ndescription\n\nbody|cap=512|v1'
  active boolean NOT NULL DEFAULT false);

-- Narrow scan table: filters plus the binary code (182 MB per million, measured).
CREATE TABLE search_docs (
  doc_id        bigint PRIMARY KEY REFERENCES documents (doc_id) ON DELETE CASCADE,
  source_id     bigint      NOT NULL,
  published_at  timestamptz NOT NULL,
  listable      boolean     NOT NULL DEFAULT false,
  ai_input      boolean     NOT NULL DEFAULT false,             -- effective ai_input = allow (Q-34)
  teaser_only   boolean     NOT NULL DEFAULT false,             -- wire or paywall (Q-33)
  syn_group_id  bigint,                                         -- C3 near_dup star cluster; NULL = single
  syn_canonical boolean     NOT NULL DEFAULT true,
  space_id      smallint REFERENCES embedding_spaces,           -- NULL until embedded
  code          bit(1024),                                      -- binary_quantize(emb)::bit(1024)
  CHECK ((space_id IS NULL) = (code IS NULL))
) WITH (fillfactor = 90);                                       -- room for HOT updates of listable
CREATE INDEX search_docs_pub     ON search_docs (published_at);
CREATE INDEX search_docs_src_pub ON search_docs (source_id, published_at);
CREATE INDEX search_docs_group   ON search_docs (syn_group_id) WHERE syn_group_id IS NOT NULL;

-- Lexical: full vector for matching (TOAST, cold) and an inline head vector for ranking.
CREATE TABLE search_text (
  doc_id        bigint PRIMARY KEY REFERENCES documents (doc_id) ON DELETE CASCADE,
  source_id     bigint      NOT NULL,                           -- filter columns duplicated from search_docs,
  published_at  timestamptz NOT NULL,                           -- written by the same function (D5)
  listable      boolean     NOT NULL DEFAULT false,
  syn_group_id  bigint,
  syn_canonical boolean     NOT NULL DEFAULT true,
  tsv           tsvector    NOT NULL,   -- setweight(title,'A') || setweight(description,'B') || setweight(body,'D')
  tsv_head      tsvector    NOT NULL    -- setweight(title,'A') || setweight(description,'B') || setweight(first 120 words,'D')
) WITH (fillfactor = 90);
ALTER TABLE search_text ALTER COLUMN tsv SET COMPRESSION lz4;
CREATE INDEX search_text_tsv     ON search_text USING gin (tsv);
CREATE INDEX search_text_pub     ON search_text (published_at);
CREATE INDEX search_text_src_pub ON search_text (source_id, published_at);

-- Stored truth for rescoring and similar documents (2,056 B per vector, inline).
CREATE TABLE doc_embeddings (
  doc_id        bigint PRIMARY KEY REFERENCES documents (doc_id) ON DELETE CASCADE,
  space_id      smallint NOT NULL REFERENCES embedding_spaces,
  emb           halfvec(1024) NOT NULL,
  input_tokens  integer NOT NULL,                               -- from Voyage usage; feeds D2's worksheet
  embedded_at   timestamptz NOT NULL DEFAULT now());
ALTER TABLE doc_embeddings ALTER COLUMN emb SET STORAGE PLAIN;

-- Lexeme document frequencies for relaxation order, rebuilt daily from a sample.
CREATE TABLE lexeme_df (word text PRIMARY KEY, ndoc integer NOT NULL, built_at timestamptz NOT NULL);
-- INSERT … SELECT word, ndoc, now() FROM ts_stat('SELECT tsv FROM search_text TABLESAMPLE SYSTEM (10)');
```

**Session settings for the API role:**
- `work_mem = 64MB`, so GIN bitmaps stay exact;
- `max_parallel_workers_per_gather = 1`;
- `jit = off`.

**Write paths:**
- **Ingest (C3):** `documents`, `search_text` and `search_docs` in one transaction. A row becomes `listable` once its
  rights record exists.
- **Embedding worker:** `doc_embeddings` plus `search_docs.space_id` and `code`, in one transaction.
- **Suppressions, rights and retention:** the D5 function.
- **Purge:** cascades from `documents`.
- **Model migration:** a new space; backfill into a side table; one transaction swaps the active space and rewrites
  `code` (70 s per million measured).

---

## 6. Cost and size, for D2 and D1

Token counts are derived from measured words × an **assumed** 1.3 tokens per word. Prices are documented (F6).

| Line | Basis | Value | Per month at 11.5 k documents a day | Range |
|---|---|---|---|---|
| Document embedding, 512 cap | 471 tokens | $0.0000094 per document | $3.25 | $2.71–$7.83 (9.6–27.7 k a day) |
| 90-day backfill | 1.035 M × 471 = 487 M tokens, less 200 M free | $5.75 once | — | $4.0–$24.3 (0.85–3.0 M documents) |
| Query embedding | about 25 tokens with Voyage's prompt | $0.0000005 per search | $0.02 at 1,000 searches a day | — |
| Rerank, W 50, 256-token cut | 50 × (15 + 253) ≈ 13,400 tokens | $0.000268 per first page | $8.04 at 1,000 a day; $2.41 at 300 | $0.80 (100 a day) – $40 (5,000 a day) |
| Rerank free allowance | 200 M ÷ 13,400 | about 14,900 first pages | — | — |
| Similar, later pages, `lexical` | no Voyage call | $0 | $0 | — |

Throughput: the backfill needs at least about 30 minutes at 16 M TPM, and rerank allows about 300 first pages a minute.
Neither binds.

| Object per 1 M documents | Size | Hot for latency? |
|---|---|---|
| `search_docs` | 182 MB (measured) | yes: read in full by unfiltered dense queries |
| `search_text` heap with inline head | about 1.2 GB (derived) | mostly: matched rows are visited |
| GIN on `tsv` | 615 MB built (synthetic vocabulary; budget 1 GB; bloats on updates) | yes |
| `tsv` TOAST | 3.7 GB (pglz) | no: phrase re-checks only |
| `doc_embeddings` | 2.6 GB | partly: 200 random rows per query |
| HNSW `halfvec(512)`, if graduated | about 1.3 GB | yes |

The hot set at 1 M is about 2–2.5 GB plus C1's metadata, which fits 8 GB with `shared_buffers` at 2 GB. At 2.5–3 M
documents it does not fit, which is a D1/D2 trigger for a 16 GB shape.

## 7. Latency budget on 2 vCPUs

Measured figures come from 2 laptop cores (arm64) on a loaded host. The VM column applies an **assumed** derate of up to
×2 for an e2-class vCPU (one hyperthread) and persistent-disk reads. REQ-C2-23 re-measures on the VM.

| Step | Measured p50 / p95 | VM p95 budget | Evidence class |
|---|---|---|---|
| Parse, authenticate, quota, snapshot | — | 10 ms | assumed |
| Lexical leg at 1 M (head-ranked) | 64 / 494 ms (headline 95 / 207; 2-keyword 72 / 1,070) | 400 ms | measured, derated |
| Voyage query embedding (concurrent with the lexical leg) | not measured (Q-41) | 300 ms (deadline 0.8 s) | assumed |
| Dense leg at 1 M | 112–123 / 152–186 ms | 350 ms | measured, derated |
| Collapse, fusion, recency | — | 5 ms | derived |
| Voyage rerank, 50 × 270 tokens | not measured (Q-41) | 400 ms (deadline 1.0 s) | assumed |
| Frozen-set write and hydration of 10 cards | — | 20 ms | assumed |
| **First page, `hybrid` with rerank** | | **about 1.2 s** (10 + max(400, 300) + 350 + 5 + 400 + 20) | derived |
| First page, `hybrid` without rerank; `lexical` | | about 0.8 s; about 0.45 s | derived |
| Later pages; similar documents | | about 0.05 s; about 0.4 s | derived |

Thesis T1 (p95 under about 500 ms) holds for `lexical` mode and later pages. It does not hold for a reranked hybrid first
page: its two serial Voyage round trips cost about 700 ms on their own (open question 1). One search uses about
0.2–0.3 CPU-seconds, so 2 vCPUs serve several searches a second, far above free-tier traffic.

## 8. Fold items settled

| Fold item | Settlement |
|---|---|
| Syndicated copies (C2, B1) | One result per group with alternates; separate results only with `collapse_syndicated=false` (D6) |
| Sections filter (C2) | Dropped from v1; `section` stays as metadata (D12) |
| Whole document against chunks (row guidance) | One vector per document over a 512-token lead (D4) |
| Q-35 against REQ-B2-11 | Every admitted document is embedded **and reranked**; REQ-B2-11 needs amending (open question 3) |
| Frozen-set lifetime (B1 placeholder) | ≥ 10 min holds; at 1.5 KB a set, 30 min is also cheap (D10) |
| B1 D14 "depth falls to 50" | The frozen set stays 100; the rerank window is 50 (D9) |

## Open questions

1. **(operator)** Latency target. With reranking on, a hybrid first page costs about 1.2 s p95 (two serial Voyage calls),
   not thesis T1's 500 ms. Accept about 1.2 s for reranked first pages (recommended: rerank is the main quality lever,
   and later pages stay under 0.1 s)? Or default `hybrid` to no rerank (about 0.8 s) and make rerank opt-in?
2. D2 sets the Voyage budget line and its pacing, from section 6's formulas and REQ-C2-16's switch-off order.
3. **(coordinator fold)** Q-35 is read as covering reranking, so `ai_input = deny` text goes to Voyage for rerank as it
   does for embedding. REQ-B2-11 needs amending. If the operator meant embedding only, D9 instead skips denied documents
   in the window and keeps their fused positions.
4. VM shape and disk. The 1 M hot set (2–2.5 GB) fits 8 GB; 2.5–3 M does not. The ×2 derate is assumed. D1 measures on
   the VM class; random reads of `doc_embeddings` and `search_text` favour an SSD-class persistent disk.
5. D13 walks the frozen set and skips denied documents instead of filtering inside each leg. That departs from the letter
   of REQ-A3-04 in order to count exclusions. C4 confirms, or drops the count and uses the hard predicate.
6. Unmeasured until the first Voyage call (Q-41): ρ for `voyage-4-lite` binary codes (REQ-C2-09), Voyage embedding and
   rerank latency, and the tokens-per-word ratio (1.3 assumed).
7. C1 coordination: the key type and table names of section 5, and the single function that writes `listable` to both
   retrieval tables.
8. B1 and C5 drop the `sections` parameter and `Monitor.query.sections` (D12). C5 may reuse the lexical `tsquery` and a
   cosine against a stored query vector for its match rule.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance check |
|---|---|---|---|---|
| REQ-C2-01 | MUST | M0 | Retrieval runs on Postgres 18 with pgvector ≥ 0.8.7 (0.8.x) as the only extension; no BM25 extension at launch. | Image check: extensions are `plpgsql` and `vector`; `extversion` ≥ 0.8.7. |
| REQ-C2-02 | MUST | M1 | The retrieval schema is section 5's: `search_docs` (narrow, binary code), `search_text` (`tsv` with GIN, inline `tsv_head`), `doc_embeddings` (`halfvec(1024)`, PLAIN), `embedding_spaces`, `lexeme_df`. | Migration test; a schema snapshot pins types, storage and fillfactor. |
| REQ-C2-03 | MUST | M1 | The lexical leg parses with `websearch_to_tsquery('english', q)`, matches on `tsv`, ranks with `ts_rank(tsv_head, q, 1)` (never `ts_rank_cd`, never on `tsv`), breaks ties by `published_at` descending then `doc_id`, and returns ≤ 200. | Fixtures for phrases, `-term` and `or`; a code check finds no `ts_rank_cd` and no ranking on `tsv`. |
| REQ-C2-04 | MUST | M1 | If AND yields fewer than 20 eligible matches and there are ≥ 3 positive free lexemes, one relaxed level adds ⌈0.6·n′⌉-of-n′ over the ≤ 8 rarest lexemes, keeping phrases and negations hard and AND hits first. | Fixture: a 12-word headline with no AND match finds its article. Known-item MRR@10 ≥ 0.80 for headlines on a committed fixture drawn from A1's sample. |
| REQ-C2-05 | MUST | M1 | Each lexical level ranks at most the 5,000 newest eligible matches; reaching the cap is counted. | A broad query on the 1 M benchmark meets the lexical budget; the counter moves. |
| REQ-C2-06 | MUST | M1 | `lexeme_df` is rebuilt daily (a 10% sample is allowed). If it is missing, every lexeme is treated as equally rare. | Job test; relaxation still answers with an empty table. |
| REQ-C2-07 | MUST | M0 | Embeddings use `voyage-4-lite`, 1,024 dimensions, float, `input_type=document`. Input is headline, description and body (teaser-only: headline and teaser), cut at 512 tokens by the model tokenizer, one vector per document, with `input_tokens` stored from usage. | Input-builder unit test; a fake client sees ≤ 512 tokens; one row per document. |
| REQ-C2-08 | MUST | M1 | The dense leg takes the exact Hamming top 200 over `search_docs.code` under every request filter and rescores by cosine on `emb`, breaking ties by `doc_id`. No candidate is returned on Hamming score alone. | Trace shows rescoring; a property test against a numpy brute-force reference on a small fixture. |
| REQ-C2-09 | MUST | M1 | Before public launch, ρ = recall@100(binary top C + rescoring) ÷ recall@100(exact float) ≥ 0.97 on D3's golden queries with real vectors. Otherwise C rises in steps to 1,000, then REQ-C2-26's HNSW path ships. | A committed ρ report for the shipped C. |
| REQ-C2-10 | MUST | M1 | Every hard filter (`listable`, window, date bounds, `sources`, `exclude_sources`, `space_id`) is a predicate inside both legs before any `LIMIT`. Every page's hydration re-checks suppressions and skips failures without re-ranking. | Property test with random filters and suppressions: no ineligible document holds a rank (REQ-B1-20). |
| REQ-C2-11 | MUST | M1 | `listable` on both retrieval tables is written only by one function, called in the same transaction as each suppression, rights change and retention expiry. | Remove-then-search test, including page 2 of an earlier set; a check rejects any other writer. |
| REQ-C2-12 | MUST | M1 | With collapse on (the default; always for Ask and similar), each leg's list collapses by `syn_group_id` after filters and before fusion, with the D6 representative and `copy_count` = listable members; `collapse_syndicated=false` returns every copy. | Fixtures: a 20-outlet story takes one slot; a filter to the syndicating outlet returns its copy; `common_source_overlap` is not collapsed. |
| REQ-C2-13 | MUST | M1 | Fusion is integer RRF (k = 60) over lists of ≤ 200, with the top 10 of each list reserved in a window of 50, then fused order to 100, and ties broken on `doc_id`. | Rare-identifier fixture (lexical rank 3 only) enters the window (REQ-A3-05). |
| REQ-C2-14 | SHOULD | M1 | The recency multiplier `0.75 + 0.25·2^(−age/72 h)`, with age from `freshness.ingested_through`, applies after rerank (or to fused scores); it is off with date bounds, for similar and for `sort=newest`. Its parameters are configuration. | Unit tests; D3 records the tuned values. |
| REQ-C2-15 | MUST | M1 | `hybrid` and `semantic` rerank the window with `rerank-3-lite` (documents ≤ 256 tokens; teaser-only: headline and teaser), deadline 1.0 s, no retry; on failure, deadline or budget the fused order stands with `rerank-skipped`. | Fault injection for timeout, 5xx and budget; the fake client sees ≤ 50 documents of ≤ 256 tokens. |
| REQ-C2-16 | MUST | M1 | Every Voyage call meters `usage.total_tokens` by purpose against a global monthly Voyage budget with daily pacing. Near exhaustion: rerank off first, then query embedding (lexical with `retrieval-degraded`), then the document-embedding queue pauses (documents stay lexically searchable). | A budget-boundary test walks the three stages; ledger sums equal the fake's tokens. |
| REQ-C2-17 | MUST | M1 | Search and similar write one frozen set (≤ 100 ids, scores, mode, notices, parameter hash, watermark, expiry ≥ 10 min). Later pages slice it and never re-rank or call Voyage. | REQ-B1-19's test; zero Voyage calls on page 2. |
| REQ-C2-18 | MUST | M2 | Similar uses the stored vector through REQ-C2-08, excludes the document and its group, has no lexical leg, rerank or recency, scores by cosine to 4 decimal places, and answers 409 `similar-not-available` while the embedding is pending. | Zero Voyage calls (REQ-B1-24); a fixture where group copies never appear. |
| REQ-C2-19 | MUST | M1 | `retrieval=lexical` makes no Voyage call. | Fake client records zero calls. |
| REQ-C2-20 | MUST | M1 | The same request at the same `read_model_watermark` returns the same ordered ids. | REQ-B1-21's 200-query replay with deterministic fakes. |
| REQ-C2-21 | MUST | spec | v1 has no `sections` parameter on EP-01, EP-04, Ask or Monitors; `section` stays a nullable metadata field. | OpenAPI and contract test. |
| REQ-C2-22 | MUST | M3 | Ask walks the hybrid frozen order, skipping `ai_input = deny` (counted into `ai-input-excluded`), and re-runs the legs with `ai_input` as a hard predicate if the 100 hold fewer than `max_documents` eligible. | Fixtures: denied documents ranked first are skipped and counted; an all-denied top 100 triggers the fallback. |
| REQ-C2-23 | SHOULD | M4 | A benchmark job builds the 1 M synthetic lexical and vector fixtures (generators committed, data not) and reports p50 and p95 per leg on the VM class against section 7. | The report is committed at deploy; a breach opens a graduation ticket. |
| REQ-C2-24 | SHOULD | M1 | Query embeddings are cached in process (LRU 10,000, 24 h) by a hash of the normalised query and `space_id`; query text is never persisted. | A hit makes no Voyage call; no query-text column exists. |
| REQ-C2-25 | MUST | M1 | `score` is monotone in rank within a set, in (0, 1], and documented as not comparable across sets; similar documents carry cosine. | Contract test over 200 fixture queries. |
| REQ-C2-26 | SHOULD | M4 | Graduation. **Dense:** when VM p95 exceeds 350 ms or the corpus passes 1.5 M, add HNSW on the `halfvec(512)` prefix for requests with ≥ 150,000 eligible rows (relaxed iterative scan), keeping the exact path below that and as the under-fill fallback. **Lexical:** when VM p95 exceeds 400 ms or the BM25 gap is ≥ 0.03, spike `pg_textsearch`. | E1's graduation map lists both; an under-fill test for the HNSW path. |
| REQ-C2-27 | MUST | M0 | Teaser-only documents (Q-33) build `tsv`, `tsv_head`, embedding input and rerank text from headline and teaser only. | Fixtures (AP dateline; `isAccessibleForFree:false`): no body tokens in any of the four. |
| REQ-C2-28 | SHOULD | M3 | Rerank is on by default only if D3 measures ≥ +0.03 nDCG@10 over fused order. | D3's evaluation report. |

## Register deltas

**Glossary:**
- *head vector* (`tsv_head`): ranks lexical matches.
- *AND-then-relax*: AND, then one ⌈0.6·n⌉-of-n level.
- *rank cap*: the 5,000 newest matches ranked.
- *exact binary scan*.
- *rescoring depth C* (200).
- *rerank window W* (50).
- *per-list quota* (10).
- *recency multiplier*.
- *syndication group*, *representative*.

**Sources:**
- Postgres versioning and textsearch-controls pages.
- pgvector README and LICENSE.
- `pg_textsearch` repository and releases.
- ParadeDB repository and self-hosted page.
- VectorChord-bm25 repository.
- AGPL-3.0 and ELv2 texts.
- Voyage embeddings, flexible-dimensions, reranker, pricing and rate-limit pages, and the voyage-4 and voyage-3.5
  announcements.
- Docker Hub `pgvector/pgvector` tags.
- Episteme-r2 ADR-0039, -0094, -0097 and `docs/research/I5_embeddings_retrieval.md`.

**Risks:**

| Id | Risk | Mitigation |
|---|---|---|
| RK-C2-1 | Every leg is fast only when its hot set is cached; persistent-disk random reads cost hundreds of milliseconds (F5, F8). | Section 6; REQ-C2-23 |
| RK-C2-2 | Binary-quantisation loss for `voyage-4-lite` is unknown. | REQ-C2-09 |
| RK-C2-3 | Rerank cost scales with traffic ($8 a month at 1,000 searches a day). | REQ-C2-16 |
| RK-C2-4 | Voyage latency is unmeasured and sits twice on the critical path. | Deadlines; degraded modes |
| RK-C2-5 | The lexical tail on 2-word, high-match queries (p95 about 1 s measured). | Rank cap; the `pg_textsearch` trigger |

## Appendix — method

- **Containers.** `pgvector/pgvector:0.8.7-pg18` (Postgres 18.7, arm64), capped at 2 CPUs and 6 GB.
  - Settings: `shared_buffers` 1.5 GB, `work_mem` 32 MB, `maintenance_work_mem` 1 GB, `max_parallel_maintenance_workers`
    1, `jit` off, `random_page_cost` 1.1, `synchronous_commit` off.
  - Data sat on a host bind mount.
  - Other agents' containers shared the 12-core host (load average about 16), so timings are noisy and pessimistic.
  - Both containers and their data were removed afterwards.
- **Texts.** A1's four CC-NEWS files (read-only) were re-read at A1's recorded offsets. trafilatura 2.0.0 extracted
  15,969 English articles of 100+ words in 60 s on 8 processes. US labels came from A1's outputs.
- **Lexical quality.** Postgres built-in FTS against `bm25s` 0.3.17 with PyStemmer 3.1.0 (F3, F4).
- **Lexical scale.** 1 M synthetic documents built inside Postgres through unlogged staging tables (F5). There were 123
  queries per pass with a 20 s timeout.
- **Vectors.**
  - 1 M seeded synthetic vectors, loaded by binary `COPY` with `pgvector` 0.5.1 for Python.
  - Truth recomputed in numpy (6 of 6 queries matched Postgres).
  - Index recall measured against an exact binary-plus-rescoring reference.
- **Cost.** No paid API call: **$0**. Downloads: PyPI packages into a scratch environment, and the `pgvector/pgvector`
  images.
