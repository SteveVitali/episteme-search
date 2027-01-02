# Part 05 — Retrieval and ranking

This part defines how a query becomes a ranked list: the lexical and dense legs, filters, syndication collapse, fusion,
reranking, recency, the frozen result set, similar documents, and the retrieval that Ask uses. It owns REQ-C2-01 to
REQ-C2-28 and the rules of the tables `embedding_spaces`, `search_docs`, `search_text`, `doc_embeddings`, `lexeme_df`
and `search_sets`. Their definition is `0001_init.sql` (Part 03 §3.2).

Elsewhere: the wire shapes of EP-01 and EP-04 (Part 01 §1.10), snapshots and the clock (Part 03 §3.4), the window and
the read predicates (Part 03 §3.5), ingest writes (Part 04), the context pack (Part 06 §6.2), the monitor match rule
(Part 07 §7.1), admission and quotas (Part 08 §8.6), budgets and evaluation gates (Part 10).

Governing notes: 07_C2, as amended by 17_F2, 18_F3, 15_E1, 13_D2 and 09_C4. "O1" marks a point no note settles, decided
here inside the existing scope; "O2" one that the review decided.

## 5.1 Engine, tables, the one flag writer

### 5.1.1 Engine

Retrieval runs on the one self-managed Postgres 18 with pgvector 0.8.x. `pg_stat_statements` is also installed, for
operations. There is no BM25 extension and no approximate-nearest-neighbor (ANN) index at launch (07_C2 D1, D3).

- **Lexical:** built-in full-text search, behind a `LexicalRetriever` interface whose launch implementation is the SQL
  of §5.2. On real news text, AND-then-relax with head-vector ranking reached MRR@10 0.822 (headlines) and 0.695
  (three keywords) against BM25's 0.846 and 0.670 (measured, known-item proxy, 07_C2 F3, F4). A BM25 extension would
  add a license question (`pg_search`, VectorChord-bm25) or an unmeasured dependency (`pg_textsearch`) for that gain.
- **Dense:** an exact scan over binary codes, then exact cosine rescoring (§5.3). HNSW over binary codes recovered on
  average 0.69 of the exact path (minimum 0.00) and took seconds under date filters (measured on synthetic vectors,
  07_C2 F8, F9).

The code lives in `es/search/` (`lexical`, `dense`, `fuse`, `collapse`, `rerank`, `recency`, `frozen`, `similar`,
`pipeline`). Only `es/vendors/voyage` talks to Voyage.

The API role sets `work_mem = 64MB`, `max_parallel_workers_per_gather = 1` and `jit = off`; the server defaults of
Part 03 §3.2 hold for every other role. 64 MB keeps GIN bitmaps exact, and one parallel worker fits two vCPUs.

### 5.1.2 Tables and writers

| Table | Role | Rows written by |
|---|---|---|
| `embedding_spaces` | the identity of a vector space; one row is `active` | seeded at M0; the migration of §5.3.6 |
| `search_docs` | narrow scan table: filter columns plus the 1,024-bit code | inserted by ingest (Part 04 §4.13); `space_id` and `code` by the embedding worker; the mirrored columns by `sync_search_rows` only |
| `search_text` | `tsv` (GIN, TOAST, matches) and `tsv_head` (inline, ranks) | inserted by ingest; the mirrored columns by `sync_search_rows` only; both vectors again on a material re-capture (Part 04 §4.9) |
| `doc_embeddings` | `halfvec(1024)`, the stored truth for rescoring and similar documents | the embedding worker (Part 04 §4.12) |
| `lexeme_df` | document frequency per lexeme, orders the relaxation | the daily job of §5.2.5 |
| `search_sets` | frozen result sets (UNLOGGED) | §5.7 |

`search_docs` stays narrow on purpose: an unfiltered dense query reads all of it. Its per-document size, and the hot
set, are in Part 10 §10.2.

**`listable` has one writer.** It says only that the document is live. It carries no time: the window is a bound on
`published_at` in each query (§5.4). Both tables receive it, with the other mirrored columns, from
`sync_search_rows(ids)` (defined in 0001, rules in Part 03 §3.5). The call runs in the same transaction as the change.

| Change | Call |
|---|---|
| publication (`pending` to `live`), with or without a vector | yes |
| suppression, lift, or host and prefix scope: every matching document | yes |
| rights change, `ai_off`, registry reload: every affected document | yes |
| change of publication date, outlet, syndication group or group canonical | yes |
| retention expiry; a change of `window_days` | none: no row changes |
| purge | none: rows cascade from `documents`; `purge_documents` syncs the heirs itself |

### 5.1.3 One search, step by step

| # | Step | Detail | Bound |
|---|---|---|---|
| 1 | Admit | validation, authentication, limits and quota (Parts 01, 08) | — |
| 2 | Prepare | in one short read: the active `space_id`, the Voyage budget rows and the opt-out date (§5.11) | — |
| 3 | Embed the query | `hybrid` and `semantic` only: cache, else Voyage (§5.3.4). **No transaction is open** | 0.8 s |
| 4 | Open the snapshot | one `REPEATABLE READ READ ONLY` transaction; read `ingest_clock.seq`, `now() - search_window()` and `ingested_through` once and export the snapshot (Part 03 §3.4); set `$lo` and `$hi` (§5.4) | — |
| 5 | Legs | lexical (§5.2) here and dense (§5.3) on a second connection that imports the snapshot, both at once (Q-78), each filtered, each at most 200 rows; the second transaction then ends | — |
| 6 | Combine | collapse (§5.5), fuse, choose the window and the representatives (§5.6); still inside the snapshot, in Python, at most 400 rows | — |
| 7 | Read rerank text | the window's documents, then **commit** | — |
| 8 | Rerank | §5.6.3. No transaction is open | 1.0 s |
| 9 | Order | recency, at most 100 items, scores (§5.6.4, §5.7) | — |
| 10 | Freeze and hydrate | one `READ COMMITTED` transaction: insert the set, read page 1 through `listable_documents`, compute `copy_count` | — |
| 11 | Meter | Voyage tokens (§5.11) and the request (Part 08 §8.6); a metering failure is logged and never fails the search, but a lost Voyage row stops further Voyage calls (§5.11.2) | — |

Steps 3 and 8 stay outside the snapshot because REQ-C1-07 forbids an external call while it is open. 07_C2 §4 ran the
query embedding beside the lexical leg inside it; the snapshot rule's owner governs, so the embedding comes first. §5.12
gives the effect on latency.

A `hybrid` request takes the second connection only when one is free at once; otherwise the dense leg follows the
lexical one on the first, with the same rows, and a counter moves (O2). A request that cannot have two connections
therefore never waits while it holds one. `lexical`, `semantic` and similar documents use one.

If the active space read in step 4 differs from the one embedded in step 3, the request is served as if the embedding
had failed (§5.11): a query uses one space (O1).

Step 7 is the one read path that joins `document_texts`, always through `listable_documents`: `SELECT d.document_id,
d.title, d.publisher_description, left(t.body, 4000) FROM listable_documents d LEFT JOIN document_texts t USING
(document_id) WHERE d.document_id = ANY ($ids)`. A document missing here leaves the window. The text goes only to
Voyage, never to a response (Part 02 §2.1).

Harvested rules implemented here: REQ-A3-03 (§5.5), REQ-A3-04 (§5.4), REQ-A3-05 (§5.6), REQ-A3-06 and -07 (§5.3),
REQ-A3-24 (§5.11).

### 5.1.4 Constants

"Setting" rows are application settings under `search.` (names O1); a change is a reviewed configuration change, and a
change to ranking updates the replay baseline (Part 10 §10.12). Other rows are code constants.

| Constant | Value | Kind | Evidence |
|---|---|---|---|
| text search configuration | `english` | constant | 07_C2 D2 |
| list length per leg | 200 | constant | 07_C2 D2, D3 |
| rank cap per lexical level | 5,000 newest matches | constant | 07_C2 F5 (measured) |
| `relax_min_hits` | 20 | setting | 07_C2 F4 (measured) |
| `relax_fraction` | 3/5 | setting | 07_C2 F4 (measured) |
| relaxation lexemes | at most 8, at least 3 | constant | 07_C2 D2 |
| `head_words` | 120 | setting; a change rebuilds `tsv_head` | 07_C2 F4 (measured) |
| `dense_candidates` (C) | 200, up to 1,000 | setting (REQ-C2-09) | 07_C2 F8; ρ unmeasured |
| embedding cap | 512 tokens | part of the space identity | 07_C2 D4; quality unmeasured |
| RRF k; `rrf_weights` | 60; 1 : 1 | constant; setting | 07_C2 D7 |
| reserved per list | 10 | constant | 07_C2 D7 |
| `rerank_window` (W) | 50, range 20 to 100 | setting | 07_C2 D9 |
| rerank document cut | 256 tokens | constant | 07_C2 D9 |
| `rerank_enabled` | true (Q-50), subject to REQ-C2-28 | setting | unmeasured until M3 |
| frozen set | at most 100 items | constant | Part 01 §1.10 |
| `recency_floor`, `recency_half_life_h` | 0.75, 72 | settings | 07_C2 D8 (assumed until tuned) |
| query-embedding deadline; rerank deadline | 0.8 s; 1.0 s, no retry | constants | assumed (Voyage latency unmeasured) |
| query-embedding cache | 10,000 entries, 24 h, per process | constant | 07_C2 §4 |
| frozen-set lifetime | Part 10 §10.5 (REQ-D2-10) | — | — |

## 5.2 The lexical leg

### 5.2.1 What is indexed

Both vectors are built by the publishing code with `to_tsvector('english', …)` from stored fields:

| Vector | Content |
|---|---|
| `tsv` | headline, weight A; then description, weight B; then body, weight D |
| `tsv_head` | headline, weight A; then description, weight B; then the first 120 whitespace-delimited body words, weight D |

A teaser-only document (Q-33) has no body, so both vectors hold headline and teaser (`publisher_description`) only. The
publisher description is indexed although its display is off (Q-22): indexing is a search use.

Matching reads `tsv` through GIN. Ranking reads only `tsv_head`, which is stored inline: ranking on `tsv` read TOAST
at about 1 ms a match when cold, and the head vector lost no quality (measured, 07_C2 F4, F5). `tsv` itself is read
only for phrase or lossy-bitmap re-checks.

### 5.2.2 Parsing `q`

`SELECT websearch_to_tsquery('english', $q)::text` runs once per request. `"phrases"` become `<->`, `-term` becomes
NOT, `or` becomes `|`. Stop words vanish. A hyphenated or path-like word parses to a phrase (checked on the pinned
image: `covid-19` gives `'covid' <-> '-19'`). The Python parser reads this canonical text (precedence `!`, `<->`, `&`,
`|`) into:

| Part | Definition |
|---|---|
| `branches` | the operands of the top-level `\|`; one branch when there is none |
| `free` | the distinct bare positive lexemes among the AND operands of a single-branch query; empty when the query has `\|` |
| `hard` | phrases and negations of a single-branch query |
| `usable` | true when every branch holds at least one positive lexeme or phrase |

When the query is empty or not `usable` (only stop words, only negations, or an `or` branch that is only a negation),
the lexical list is empty and no match query runs: an unanchored negation would read most of the corpus (O1). An empty
lexical list is a normal result, not a degradation. In `lexical` mode it gives 200 with no edges.

`-term` and phrases act on the lexical leg only. The dense leg and the reranker receive `q` as typed.

### 5.2.3 Level 1: AND

```sql
WITH m AS MATERIALIZED (
  SELECT document_id, published_at FROM search_text
  WHERE tsv @@ $tq AND listable AND published_at >= $lo AND published_at < $hi   -- outlet predicates only if requested
  ORDER BY published_at DESC, document_id LIMIT 5001),
k AS (SELECT document_id FROM m ORDER BY published_at DESC, document_id LIMIT 5000)
SELECT t.document_id, t.syndication_group_id, t.is_group_canonical, t.published_at,
       ts_rank(t.tsv_head, $tq, 1) AS r, (SELECT count(*) FROM m) AS matched
FROM k JOIN search_text t USING (document_id)
ORDER BY r DESC, t.published_at DESC, t.document_id LIMIT 200;
```

- `$tq` is the parsed query, with the default weights `{D 0.1, C 0.2, B 0.4, A 1.0}` and normalization 1. `ts_rank_cd`
  is never used: under OR matching it fell to a third of `ts_rank`'s MRR (measured, 07_C2 F3).
- **Rank cap.** Row 5,001 only detects the cap. `matched = 5001` increments a counter; it is not a notice.
- The inner orders end in `document_id` so that the cap is deterministic (07_C2 D14); 07_C2 §4's text stopped at
  `published_at`.
- Both legs are sent with only the predicates in use.

### 5.2.4 Level 2: one relaxation

Level 2 runs when level 1 returned fewer than 20 rows and `free` holds at least 3 lexemes.

1. Sort `free` by `lexeme_df.ndoc` ascending (a lexeme missing from the table counts 0), then by lexeme text. Keep the
   first n′ = min(n, 8).
2. k = ⌈0.6·n′⌉, computed as `(3·n′ + 4) // 5`: 2 of 3, 3 of 4, 3 of 5, 4 of 6, 5 of 7, 5 of 8.
3. The relaxed query is `(at least k of the n′ lexemes) & hard`, built as tsquery text with quoted lexemes (they are
   already stemmed) and cast with `::tsquery`. "At least k" means the OR of every k-lexeme AND combination (at most 56
   clauses). It is written by halves: at least i of the first half AND at least k − i of the second, ORed over i, and
   recursively inside each half (Q-118). That form matches exactly the same documents and, having the same distinct
   lexemes and the same top operator, gets the same `ts_rank`, in 48 operands at n′ = 8 where the combinations take
   280. A GIN scan's work grows with the operands (ADR-093).
4. Run §5.2.3's statement with that query as `$tq` and the extra predicate `document_id <> ALL ($level1_ids)`, with its
   own rank cap.
5. Append its rows after the level-1 rows and cut at 200.

Level-1 hits therefore stay first. A query with `or` is not relaxed (O1: it has no single set of required lexemes).
The relaxation counter and the number of added rows are metrics.

### 5.2.5 `lexeme_df`

A daily job rebuilds the table in one transaction: delete all rows, then
`INSERT INTO lexeme_df SELECT word, ndoc, now() FROM ts_stat('SELECT tsv FROM search_text TABLESAMPLE SYSTEM (10)')`.
A full pass over a million rows took 141.5 s (measured, 07_C2 F5), so the 10% sample is the default. With an empty table
every lexeme counts 0 and the order falls back to lexeme text, so relaxation still answers.

### 5.2.6 Modes

| `retrieval` | Lexical leg | Dense leg | Voyage calls |
|---|---|---|---|
| `lexical` | yes | no | none |
| `semantic` | no | yes | query embedding, rerank |
| `hybrid` (default) | yes | yes | query embedding, rerank |

## 5.3 Embedding input and the dense leg

### 5.3.1 Space identity

A vector belongs to one row of `embedding_spaces`. The launch space is `space_id` 1:

| Column | Value |
|---|---|
| `provider`, `model` | `voyage`, `voyage-4-lite` |
| `dimension`, `output_dtype` | 1024, `float` |
| `input_template_version` | the string below the table |
| `digest` | SHA-256 of `provider`, `model`, `dimension`, `output_dtype` and `input_template_version` joined by line feeds, UTF-8 (O1) |
| `status` | `active` (at most one row, by unique index) |

```text
title\n\ndescription\n\nbody|cap=512|v1
```

The string is stored exactly as printed: each `\n` is a backslash and an `n`.

A change of model, dimension, output type, template or cap is a new space. A query embeds with the active space and
reads only rows with that `space_id`; the query encoder refuses any other space.

### 5.3.2 The document input

One vector per document; no chunks. No endpoint may show passages (K4), so chunks would buy no output and would multiply
the scan (07_C2 D4).

1. Fields, in order: headline, publisher description, body. Teaser-only: headline and teaser only. Drop empty fields.
2. Join with a blank line.
3. Cut at the end of the 512th token of the model's tokenizer, before the call, so the cost is set on this side.
4. Send with `input_type = document`, `output_dimension` 1024, `output_dtype` float; truncation stays on as a backstop.

Document mean: 471 tokens for a full-text article and 349 over the corpus mix (derived from measured words at an
**assumed** 1.3 tokens a word, 07_C2 F11, 13_D2 F3). Batches, pacing, retries and the spend rows of the embedding worker
are Part 04 §4.12. Every admitted document is embedded, `ai_input = deny` included (Q-35).

The tokenizer file is an image artifact pinned by hash and loaded from disk; no process downloads it (outbound clients
are pinned, Part 09 §9.7). No note verified that the file can be obtained and shipped: open item 4.

### 5.3.3 Storing a vector

The worker writes one transaction: `doc_embeddings` (`emb`, `space_id`, `input_tokens` from the reported usage, source
hashes) and, on `search_docs`, `space_id` and `code = binary_quantize(emb)::bit(1024)`. `emb` is `halfvec(1024)` with
`STORAGE PLAIN`. The float vector is the stored truth; the code is derived from it, so a code never needs a Voyage call.

### 5.3.4 The query embedding

- Input: `q` (or Ask's question) in Unicode NFC, trimmed, inner whitespace collapsed to one space; `input_type = query`.
- **Cache.** A per-process LRU keyed by SHA-256 of (normalized text, `space_id`). Entries hold the vector as 16-bit
  floats (2 KB each, about 20 MB a process when full; derived), never the text. Query text is never persisted (Q-28,
  Part 03 §3.7).
- **Deadline** 0.8 s from the start of the call, no retry. The SDK's own retries are off on this path.
- A cache hit makes no Voyage call and spends nothing.

### 5.3.5 The scan

```sql
SELECT c.document_id, c.syndication_group_id, c.is_group_canonical, c.published_at, 1 - (e.emb <=> $qv) AS cos
FROM (SELECT document_id, syndication_group_id, is_group_canonical, published_at FROM search_docs
      WHERE listable AND space_id = $space AND published_at >= $lo AND published_at < $hi
        -- and the outlet predicates, if requested
      ORDER BY code <~> binary_quantize($qv::halfvec(1024))::bit(1024), document_id LIMIT $c) c
JOIN doc_embeddings e USING (document_id)
ORDER BY e.emb <=> $qv, c.document_id LIMIT 200;
```

The inner query takes the exact Hamming top C = 200 under every filter. The outer query rescores by cosine on the stored
vector. No candidate is returned on its Hamming distance. A document without a vector is not in the dense leg and stays
findable by the lexical leg.

At a million synthetic vectors this took 112 to 123 ms p50 and 152 to 186 ms p95 on 2 CPUs (measured, 07_C2 F8), and it
is exact under any filter.

**ρ ladder (REQ-C2-09).** ρ = recall@100 (binary top C plus rescoring) ÷ recall@100 (exact float scan), on the golden
sets of Part 10 §10.7 with real vectors. While ρ is below 0.97, C rises through 400, 600, 800 and 1,000 (steps O1). If
ρ is still below 0.97 at 1,000, the launch gate cannot be passed, and the operator decides with the report in hand
(Q-88); REQ-C2-26's HNSW path is the prepared option. C = 400 measured 291 ms p50 and 951 ms p95 on the laptop container
(07_C2 F8), over the dense budget of §5.12, so any C above 200 re-runs the latency check before it ships.

### 5.3.6 Moving to a new space

1. A numbered migration adds a side table with the columns of `doc_embeddings`; a new `embedding_spaces` row is
   `building`.
2. A job embeds every stored document into the side table, resumable by `document_id`, inside the month's re-embed
   budget (REQ-D2-12, Part 10 §10.5). The old space serves throughout.
3. The embedding worker pauses; a catch-up pass fills documents published meanwhile.
4. One transaction replaces `doc_embeddings` with the side table, rewrites `search_docs.space_id` and `code` (70 s a
   million rows, measured, 07_C2 F8), retires the old row and activates the new one.
5. The worker resumes. `monitor_theta` of the new space is NULL, so the monitors' semantic leg is off until Part 07
   §7.1's procedure sets it, and stored monitor vectors are recomputed there.

## 5.4 Filters, the window bound, removals

Every hard filter is a predicate inside both legs, before any `LIMIT`. Filters and removals never degrade.

| Filter | Predicate | Note |
|---|---|---|
| live | `listable` | Part 03 §3.5 |
| window and `published_after` | `published_at >= $lo` | `$lo` = the later of the request's bound and `window_start` |
| `published_before` | `published_at < $hi` | `$hi` = `infinity` without a bound |
| `sources` | `outlet_id = ANY ($src)` | present but fully unresolved gives an empty array and no results, with the `unknown-source` notice; it never widens to all outlets (O1) |
| `exclude_sources` | `NOT (outlet_id = ANY ($ex))` | |
| space | `space_id = $space` | dense leg |
| similar | `document_id <> $self`, and the group rule of §5.8 | dense leg |
| Ask's re-run | `ai_input AND NOT teaser_only` on `search_docs` | §5.9 |

- **The window** is `now() - search_window()`, read once per request in step 4 of §5.1.3, with the clock and in the
  same snapshot (REQ-F2-16). It also fills `freshness.window_start` and the `window-clamped` notice. Nothing caches
  it. The legs use `>=` and the views use `>`; a document at the exact boundary is dropped by the re-check.
- **Every query on `search_docs` or `search_text` that serves a request** carries the window bound. A leg without it
  would lose ranks but not leak, because hydration re-checks (Part 03 §3.5).
- **Re-check.** Page 1, every later page and every other surface hydrates through `listable_documents`. A document that
  fails is skipped, and the page fills from later ranks. Nothing is re-ranked.
- **Removal.** A `remove` turns `listable` off in its own transaction (§5.1.2), so the next search cannot rank the
  document, and the re-check removes it from sets frozen before.

## 5.5 Syndication collapse

A syndication group is a star cluster of near-duplicate links (Part 04 §4.9). Only those groups collapse: never
`common_source_overlap` pairs, never re-captures of one URL. 11% of US articles in the sample are copies (measured,
01_A1 F10).

| Rule | Detail |
|---|---|
| When | `collapse_syndicated=true` (EP-01's default), and always for Ask and for similar documents |
| Key | `syndication_group_id`, or `document_id` when the document has no group; with `collapse_syndicated=false`, always `document_id` |
| How | after filters and before fusion, each leg's list keeps the first row of each key and drops the rest; ranks are then 1, 2, 3 … |
| Representative | the group's canonical document if it passes the request's filters; else the kept member with the larger RRF contribution (lower rank, §5.6.1); ties go to the earliest `published_at`, then `document_id` |
| Copies | never dropped from the index; with `false`, every eligible copy is a separate result |
| `copy_count` | listable members inside the window; it describes the group and ignores the request's filters (shape in Part 03 §3.10) |

Whether the canonical passes the filters is one indexed query in the snapshot, for the groups of the fused candidates:
`SELECT syndication_group_id, document_id, published_at FROM search_docs WHERE syndication_group_id = ANY ($groups) AND
is_group_canonical AND` §5.4's predicates (without the space predicate). The representative chosen here is the document
that is reranked, frozen and shown.

Because collapse follows the filters, a query limited to a syndicating outlet returns that outlet's copy. The
canonical is the stored `is_group_canonical`; no margin is applied at query time (08_C3 D8 expects one from 07_C2,
which defines none).

## 5.6 Fusion, rerank, recency

### 5.6.1 Fusion

L is the collapsed lexical list and V the collapsed dense list. For a key g:

`f(g) = Σ over the lists that hold g of w · ⌊10⁹ / (60 + rank)⌋`, in integers, with w = 1 for both lists.

Fused order is f descending, then the representative's `document_id` ascending. `lexical` and `semantic` use one list. A
`hybrid` request whose dense leg failed uses L alone and is served as `lexical` (§5.11).

### 5.6.2 The window and the set's members

1. **Window** (W = 50): the first 10 keys of L, then the first 10 of V not already in, then fused order until 50. The
   reserved slots keep a rare identifier that only one leg finds (07_C2 D7).
2. **Members of the frozen set:** the window, then fused order until 100.

### 5.6.3 Rerank

| Aspect | Rule |
|---|---|
| Model | `rerank-3-lite`, in `hybrid` and `semantic` mode while `rerank_enabled` |
| Documents | the window's representatives in fused order, at most W. Each is headline, description and body lead joined by line feeds (teaser-only: headline and teaser), cut at 256 tokens by the tokenizer of §5.3.2. Documents with `ai_input = deny` are included (Q-63) |
| Query | `q` as typed (Ask: the question) |
| Order of checks | `rerank_enabled`; a non-empty window; the opt-out date; the Voyage budget; one `rerank_daily` unit (from M3); then the call (§5.11) |
| Deadline | 1.0 s from the start of the call, no retry |
| Failure | a timeout, an error, or a response that does not score every document sent leaves the fused order standing, with `rerank-skipped`. An incomplete response was billed, so it is settled and keeps its `rerank_daily` unit |
| Cost | about 13,400 tokens, $0.00027 a first page (derived, 07_C2 D9); later pages cost nothing |
| `sort=newest` | reranks as usual, since `score` is part of the result |

`rerank_enabled = false` is a product setting, not a degradation: no notice. Q-50 sets it on; REQ-C2-28 keeps it on only
on the evidence of Part 10 §10.9.

### 5.6.4 Recency

`m(age) = floor + (1 − floor) · 2^(−age / half_life)`, with floor 0.75 and half-life 72 h: 1.0 at age 0, 0.875 at 3
days, about 0.80 at 7 days, about 0.75 at 30 days.

- **Age** is `max(0, ingested_through − published_at)`, with `ingested_through` read in the snapshot, so the order
  does not depend on the wall clock. If `ingested_through` is absent, m is 1 (O1).
- **Off** (m = 1) when the caller sets a date bound, with `sort=newest`, and for similar documents.
- It multiplies; it never filters, adds or relaxes.

### 5.6.5 Final order

| Case | Order |
|---|---|
| Reranked | the window by `relevance × m` descending, then `document_id`; then the remaining members in fused order |
| `lexical` mode, rerank off or skipped | all members by `f × m` descending, then `document_id` |

The 25% ceiling on m keeps a much better older match above a weak fresh one. Recency, fusion and relaxation values are
re-tuned on the development split and recorded (Part 10 §10.9).

## 5.7 Frozen sets, determinism, `score`

### 5.7.1 The frozen set

The first page of EP-01 and EP-04 writes one `search_sets` row; a search with no results writes one too. Ask does not
page, so it writes none and keeps its order in memory.

| Column | Content |
|---|---|
| `set_id` | `uuidv7()` |
| `account_id` | the caller; a set is readable only by its account |
| `kind`, `anchor_id` | `search` and NULL; `similar` and the anchor document |
| `retrieval` | the mode served, after any degradation; `semantic` for similar documents |
| `watermark` | the `ingest_clock.seq` of step 4 |
| `document_ids`, `scores` | at most 100 representatives in served order, and their scores, equal lengths |
| `notices` | the first page's notices, repeated on later pages |
| `params_hash` | SHA-256 of the canonical JSON of the endpoint id and every parameter except `first` and `after` (Part 01 §1.6), defaults filled in |
| `created_at`, `expires_at` | now; now plus the lifetime of Part 10 §10.5 |

Storage rules and the purge are Part 03 §3.4 (REQ-C1-23). The table is UNLOGGED: a crash empties it, and the next page
answers `invalid-cursor`.

**Later pages.** The cursor carries `set_id`, the last rank served and the parameter hash (Part 01 §1.6).

1. Look up `set_id` with this account and `expires_at > now()`, and compare the hash and the anchor. Any mismatch, a
   malformed cursor or a missing row is 400 `invalid-cursor`.
2. Read ids after that rank, in order, through `listable_documents`, until `first` documents pass or the set ends.
3. Answer with the set's watermark, its notices and the original ranks; a skipped document leaves a gap in `rank`. Later
   pages never re-rank and never call Voyage.

**`sort=newest`** stores the same members ordered by `published_at` descending, then `document_id`. It is not a
date-ordered scan of every match. `rank` is the position in that order, and each item keeps its relevance `score`.

### 5.7.2 Determinism

The same request at the same `read_model_watermark` returns the same ordered ids. Every SQL order ends in
`document_id`, RRF is integer, recency is measured from `ingested_through`, and the fakes are deterministic (Part 11
§11.4). Four inputs may change the result without a new watermark, and tests hold them fixed: the window's lower
bound, removals, `ingested_through` and the daily `lexeme_df` (O1). A cached and a fresh query vector count as the
same input.

### 5.7.3 `score`

| Item | Value before rounding |
|---|---|
| reranked | `relevance × m`, with `relevance_score` clamped to 0–1 (its range is assumed) |
| after the reranked window | `0.99 · s_min · f / f_max`, where `s_min` is the lowest reranked score and `f_max` the largest f in the tail (factor O1) |
| `lexical`, or rerank off or skipped | `m · f / f_max`, where `f_max` is the largest f in the set |
| similar documents | the group's best cosine (§5.8) |

Every value is rounded to 4 decimal places; search scores have a floor of 0.0001. In relevance order the score never
increases with rank and lies in (0, 1]. It compares only within one set. `relevance_score` before recency is kept in
memory for Part 06 §6.3; it is not stored and not on the wire.

## 5.8 Similar documents

EP-04 (Part 01 §1.10) uses the stored vector and makes no Voyage call.

1. In the snapshot, read the anchor through `listable_documents` (404 otherwise; a merged id follows Part 01 §1.10) and
   its `doc_embeddings` row in the active space. Without one the answer is 409 `similar-not-available`, reason
   `no_embedding`: a transient state, since every admitted document is embedded (Q-35).
2. Run §5.3.5's scan with the anchor's vector, EP-04's filters and `document_id <> $self`. **Only if the anchor has a
   group**, add `syndication_group_id IS DISTINCT FROM $g`.
3. Collapse (always), order by best cosine in the group descending, then the representative's `document_id`. Drop items
   whose rounded cosine is 0 or less (O1, so that `score` stays in (0, 1]). Keep at most 100.
4. Freeze and hydrate as §5.7. There is no lexical leg, no rerank and no recency.

The group predicate is conditional because `x IS DISTINCT FROM NULL` is false for every ungrouped row: with an ungrouped
anchor, 07_C2's unconditional form kept 30 of 299 candidates and dropped all 269 ungrouped ones (checked on 0001, O1).

## 5.9 Retrieval for Ask

Ask runs §5.1.3 in `hybrid` mode with the request's filters, collapse on and the question as `q`.

1. **Walk** the members in order. Read their eligibility once, through `llm_eligible_documents` (Part 03 §3.5). Skip
   an ineligible document: `ai_input = deny` counts into `ai-input-excluded`, teaser-only into `teaser-only-excluded`;
   the full order of causes is Part 06 §6.2. Counting stops where the walk stops. Stop at `max_documents` (Part 06
   §6.2).
2. **Under-fill.** If the members hold fewer than `max_documents` eligible documents, run steps 4 to 9 of §5.1.3 again
   with `ai_input AND NOT teaser_only` as a hard predicate, reusing the query vector. In the dense leg the predicate
   is on `search_docs`. `search_text` has neither column, so the lexical leg adds, inside `m`: `EXISTS (SELECT 1 FROM
   search_docs s WHERE s.document_id = search_text.document_id AND s.ai_input AND NOT s.teaser_only)`. The second
   order replaces the first and is walked the same way; the notices keep the first walk's counts. The re-run reranks
   under the same checks (O1). There is no third run.
3. **Hand over** to Part 06: the chosen documents, the served mode, whether rerank ran, each candidate's
   `relevance_score`, the lexical match count of each level, the top cosine, the watermark and the notices. Part 06
   §6.3 applies the evidence floor; §6.2 builds the pack.

Walking rather than filtering from the start lets the notice count what was left out (07_C2 D13, 09_C4 D2). Outlet-level
exclusions that `search_docs` does not mirror (`summary_disabled`, `crawl_blocked`) are caught by step 1's view in both
runs.

## 5.10 No `sections` filter

No endpoint, monitor or MCP tool has a `sections` parameter. `section` stays a nullable metadata field on cards. 72.9%
of US articles declare a section, but only 36.9% map to a usable vocabulary (measured, 07_C2 F10), so a filter would
silently miss most matches. Adding the parameter later is additive. It is reconsidered when a mapping or classifier
gives at least 50% of documents a slug with precision of at least 0.9 on 200 labeled articles.

## 5.11 Voyage metering and degradation order

### 5.11.1 Before a call

The product makes no Voyage call until `voyage_training_opt_out_at` is recorded (Part 02 §2.10, Q-41); until then
every Voyage stage counts as unavailable. Then `room = min(cap − committed − reserved)` over the current rows of
`voyage_day`, `voyage_month` and `variable_month`, read once in step 2 of §5.1.3. A missing row of the current period
is created as Part 06 §6.10 creates the LLM rows (O1). Caps, pacing and the embedding reserve are Part 10 §10.4 and
§10.5.

| Order | Yields | Refused while | Effect |
|---|---|---|---|
| 1 | rerank | `room` is below the embedding reserve | fused order, `rerank-skipped`, reason `budget` |
| 2 | query embedding | `room` is below $0.002, one full document batch (derived: 100,000 tokens, Part 04 §4.12; O1) | served `lexical`, `retrieval-degraded` |
| 3 | document embedding | `room` is below the next batch's estimated cost after free tokens; while a backfill is open, `room` leaves out `voyage_day` for this row only (Part 04 §4.14) | the queue pauses with an alert; documents stay lexically searchable (Part 04 §4.12) |

The order protects the corpus first: query embeddings cost about $0.01 a month, rerank about three quarters of Voyage
demand (13_D2 F7). Volume never lowers `llm_month` (18_F3 D3). Voyage checks and then commits, with no reservation, so
the overshoot is at most the calls in flight (06_C1 D12); Voyage documents no spend cap of its own (12_D1 F12).

**`rerank_daily`** (from M3; value in Part 10 §10.5) is a soft per-account allowance taken just before the rerank call,
Ask's included. It is given back only when the call leaves no `settled` row (an error, or a timeout recorded as
`orphaned`); the non-2xx refund of Part 08 §8.6 does not apply to it, so the rebuild and the counter agree. Beyond it
the page is served in fused order with `rerank-skipped`, reason `quota`, and status 200. Until M3 only `voyage_day`
bounds rerank.

### 5.11.2 After a call

Each call writes one `spend_calls` row (`provider` `voyage`; `feature` `embed_query`, `embed_documents` or `rerank`;
`model`; `state` `settled`; `reserved_micro_usd` 0; `settled_micro_usd`; `budgets`; `account_id` and `key_id` of the
caller, NULL for document embedding; `input_tokens` from `usage.total_tokens`; `document_ids` for rerank and documents;
no text), and one statement adds the cost to the budget rows under Part 03 §3.9's lock order: `voyage_day`,
`voyage_month` and `variable_month`, or the last two only for a batch of an open backfill, which `budgets` then names
(O2). The cost is tokens × the price in `config/prices.toml`, rounded up to a micro-dollar. Query embeddings and reranks
are charged from the first token; only document batches draw down `voyage_free_tokens_remaining` (Part 04 §4.12), so the
ledger errs high. A call that times out after sending is recorded as `orphaned` at its estimated tokens, because the
vendor may bill it (O1). Reranks that settle rebuild `rerank_daily` (Part 08 §8.6).

**A lost write closes the line (O2).** The ledger is the only bound on Voyage spend (Part 10 §10.4). When the write
fails, the process keeps the row, retries it every 10 s and alerts; until it succeeds, `room` is 0 in that process, so
rerank, query embedding and the queue stop as §5.11.1 orders them.

### 5.11.3 What the caller sees

| Cause | Served | Notice and details |
|---|---|---|
| query embedding: deadline, error, 429, budget, opt-out not recorded, space changed | `lexical`, for `hybrid` and `semantic` alike, with no rerank call | `retrieval-degraded`, `served: "lexical"` |
| rerank: deadline, error, incomplete response, opt-out not recorded | requested mode, fused order | `rerank-skipped`, `reason: "unavailable"` |
| rerank: budget; account allowance | requested mode, fused order | `rerank-skipped`, `reason: "budget"`; `"quota"` |
| statement timeout in the lexical leg of a `hybrid` request (Q-119) | `semantic`, from the dense leg of the same snapshot | `retrieval-degraded`, `served: "semantic"` |
| any other database error or statement timeout in a leg, in freezing or in hydration | 503 `service-unavailable` | — |
| lexical list empty (§5.2.2) | the other leg, or no results | none |

A degraded search is still admitted and counted once. A call is never retried on the request path. No filter, removal or
window rule is relaxed in any of these cases. The lexical leg of a `hybrid` request runs inside a savepoint, so its
statement timeout leaves the snapshot for the dense leg; `search_lexical_timeout` counts those requests, and Ask's
search (§5.9) inherits the row.

## 5.12 Latency budget, VM benchmark, graduation

### 5.12.1 Budget

Measured figures are from two laptop cores (arm64) on a loaded host; the VM column applies an **assumed** derating of up
to ×2 (07_C2 §7). Voyage latencies are assumed.

| Step | Measured p50 / p95 | VM p95 budget | Class |
|---|---|---|---|
| validation, authentication, quota, snapshot | — | 10 ms | assumed |
| query embedding | — | 300 ms | assumed |
| lexical leg at 1 M documents | 64 / 494 ms (two keywords: 72 / 1,070 ms) | 400 ms | target, assumed; below the laptop p95 of 494 ms |
| dense leg at 1 M documents | 112–123 / 152–186 ms | 350 ms | measured, derated |
| collapse, fusion, recency | — | 5 ms | derived |
| rerank, 50 documents | — | 400 ms | assumed |
| freeze and hydrate 10 cards | — | 20 ms | assumed |

| Page | Target (p95) | Sum of the step budgets, legs in parallel | The same, legs in series |
|---|---|---|---|
| `lexical` first page | 450 ms | 435 ms | 435 ms |
| `hybrid` without rerank | 0.8 s | 735 ms | 1,085 ms |
| `hybrid` with rerank, first page | 1.2 s (Q-50) | 1,135 ms | 1,485 ms |
| later pages | 100 ms | about 50 ms | — |
| similar documents | 400 ms | about 385 ms | — |

The targets are Part 10 §10.13's and the gate is Part 11 §11.9. The two legs run in parallel on one exported snapshot
(Q-78, §5.1.3), so the legs take the larger of their two budgets, 400 ms, instead of 750 ms. That holds only while each
leg has a core of its own: the VM has two, and the dense leg alone may use a parallel worker, so on a busy VM the sum
moves toward the last column. 07_C2 reached 1.2 s by overlapping the query embedding with the lexical leg, which
REQ-C1-07 forbids. Adding the p95 of independent steps also overstates the p95 of their sum, so the targets stand and
the VM decides: first the early measurement of §5.12.2, then M4c.7. If `hybrid` misses 1.2 s there, the order is: W =
30; then the operator's disposition at GATE-G3.

**Disclosed risk (Q-78).** The lexical sum leaves 15 ms and rests on a 400 ms leg that is below the laptop's measured
494 ms, so a `lexical` first page may miss 450 ms. The row stays as it is.

### 5.12.2 The early measurement and the benchmark job

**Early (REQ-C2-29, Q-78).** Once the search code exists (after M1.6), one throwaway VM of the production class
(e2-standard-2, the disk type of Part 09 §9.2) is created, measured once and deleted, at build time. Cost about $2 to $4
(Q-78). The prerequisite is H20 (Part 11 §11.8).

| Item | Rule (O2) |
|---|---|
| Data | a synthetic corpus of the size of the design point (Part 10 §10.2): 0001, the code of M1, and a seeded generator committed by M1.11, with the body lengths of 07_C2 F11, a Zipf vocabulary tuned so that one-, two- and three-keyword queries reach about the match counts of 07_C2 F5, and vectors as in 07_C2 F8; the report prints the achieved match counts. No article text, no vendor key and no production secret goes there |
| Measured | p50 and p95 of each leg alone, of both legs in parallel, and of both in series, against §5.12.1; the two-keyword lexical case; the dense leg at C = 200, 400 and 1,000, and with `doc_embeddings` out of cache; the free-connection fallback of §5.1.3 |
| Vendors | Voyage is the recorded fake, so the two Voyage rows stay assumed |
| Result | a committed report. It changes step budgets (C follows ρ, REQ-C2-09), and picks the order of fixes before M4c; it passes no gate, because text and vectors are synthetic |
| End | the VM and its disk are deleted on the same day, and the report says so |

**The benchmark job** is the search part of Part 10 §10.13, run on the VM over the backfilled corpus (about 1.06 M
documents), and reports p50 and p95 per leg against §5.12.1. It builds no synthetic corpus (O2): the production corpus
has the planned size and real text.

It also runs the dense leg with `doc_embeddings` out of cache: at the planned corpus only about 37% of that table stays
cached, so about 126 of 200 rescoring reads go to disk (derived, 13_D2 F6). If that misses the dense budget, the options
are fewer rescoring candidates or a 512-dimension rescoring copy.

### 5.12.3 Graduation

| Leg | Trigger | Move |
|---|---|---|
| Dense | VM p95 above 350 ms, or the corpus passes 1.5 M documents, or the operator so decides after a failed ρ ladder (Q-88) | HNSW on `(subvector(emb, 1, 512)::halfvec(512)) halfvec_cosine_ops` for requests with at least 150,000 eligible rows, relaxed iterative scan, exact cosine rescoring on `emb`. The exact scan stays for smaller requests and as the under-fill fallback. Embedding partitions return with it (Part 03 §3.5) |
| Lexical | VM p95 above 400 ms, or lexical nDCG@10 at least 0.03 below offline BM25 with a lower bound above 0 | a one-ticket `pg_textsearch` spike behind `LexicalRetriever` |

The HNSW index is hot: about 1.3 GB a million vectors (extrapolated from 250,000 synthetic rows, 07_C2 F8). At 1.5 M
documents with every lever of Part 10 §10.2 applied, the hot set would be about 2.8 + 1.95 = 4.75 GB, over the 4.0 GB
line (derived, O1). The window ladder of Part 10 §10.2 therefore comes first, and HNSW ships only at a corpus where
both fit.

## 5.13 Requirements

| Id | Level | Stage | Requirement | Acceptance | Source |
|---|---|---|---|---|---|
| REQ-C2-01 | MUST | M0 | Retrieval runs on Postgres 18 with pgvector ≥ 0.8.7 (0.8.x). `pg_stat_statements` is also installed. There is no BM25 extension at launch. | Image check: the extensions are `plpgsql`, `vector` and `pg_stat_statements`; `vector`'s `extversion` ≥ 0.8.7. | 07_C2; 17_F2 X5; Q-62 |
| REQ-C2-02 | MUST | M1 | The retrieval tables are 0001's `search_docs` (narrow, binary code), `search_text` (`tsv` with GIN, inline `tsv_head`), `doc_embeddings` (`halfvec(1024)`, PLAIN), `embedding_spaces` and `lexeme_df`. | Migration test; a schema snapshot pins types, storage and fillfactor. | 07_C2; 17_F2 X1–X6 |
| REQ-C2-03 | MUST | M1 | The lexical leg parses with `websearch_to_tsquery('english', q)`, matches on `tsv`, ranks with `ts_rank(tsv_head, q, 1)` (never `ts_rank_cd`, never on `tsv`), breaks ties by `published_at` descending then `document_id`, and returns ≤ 200. | Fixtures for phrases, `-term` and `or`; a code check finds no `ts_rank_cd` and no ranking on `tsv`. | 07_C2 D2; 17_F2 X1 |
| REQ-C2-04 | MUST | M1 | If AND yields fewer than 20 eligible matches and there are ≥ 3 positive free lexemes, one relaxed level adds ⌈0.6·n′⌉-of-n′ over the ≤ 8 rarest lexemes, keeping phrases and negations hard and AND hits first. | Fixture: a 12-word headline with no AND match finds its article. Known-item MRR@10 ≥ 0.80 for headlines on a committed locator fixture drawn from 01_A1's sample (text never committed). | 07_C2 D2, F4; 15_E1 D5, D6 |
| REQ-C2-05 | MUST | M1 | Each lexical level ranks at most the 5,000 newest eligible matches; reaching the cap is counted. | A fixture with more than 5,000 matches ranks the newest 5,000, and the counter moves. | 07_C2 D2, F5 |
| REQ-C2-06 | MUST | M1 | `lexeme_df` is rebuilt daily (a 10% sample is allowed). If it is missing, every lexeme is treated as equally rare. | Job test; relaxation still answers with an empty table. | 07_C2 |
| REQ-C2-07 | MUST | M0 | Embeddings use `voyage-4-lite`, 1,024 dimensions, float, `input_type=document`. Input is headline, description and body (teaser-only: headline and teaser), cut at 512 tokens by the model tokenizer, one vector per document, with `input_tokens` stored from usage. | Input-builder unit test; a fake client sees ≤ 512 tokens; one row per document. | 07_C2 D3, D4; REQ-D2-14; K5 |
| REQ-C2-08 | MUST | M1 | The dense leg takes the exact Hamming top 200 over `search_docs.code` under every request filter and rescores by cosine on `emb`, breaking ties by `document_id`. No candidate is returned on Hamming score alone. | Trace shows rescoring; a property test against a numpy brute-force reference on a small fixture. | 07_C2 D3; 17_F2 X1 |
| REQ-C2-09 | MUST | M1 | Before public launch, ρ = recall@100(binary top C + rescoring) ÷ recall@100(exact float) ≥ 0.97 on the golden queries (GS-T and GS-K) with real vectors: on S1 at M1, then on the production corpus (REQ-D3-14). Otherwise C rises in steps to 1,000. Below 0.97 at 1,000 the gate is not passable and the operator decides. | A committed ρ report for the shipped C. | 07_C2 D3; 14_D3 D7; Q-88 |
| REQ-C2-10 | MUST | M1 | Every hard filter (`listable`, window, date bounds, `sources`, `exclude_sources`, `space_id`) is a predicate inside both legs before any `LIMIT`. The window filter is `published_at >= $lo`, with `$lo` the later of the request's bound and `now() - search_window()`, read once per request. Every page's hydration re-checks suppressions and skips failures without re-ranking. | Property test with random filters and suppressions: no ineligible document holds a rank (REQ-B1-20). | 07_C2 D5; 17_F2 (am.); Q-43 |
| REQ-C2-11 | MUST | M1 | `listable` on both retrieval tables is written only by `sync_search_rows`, called in the same transaction as each suppression, publication, rights, date, outlet or group change. It means live only: retention expiry and a change of `window_days` need no call. | Remove-then-search test, including page 2 of an earlier set; a check rejects any other writer; lowering `window_days` hides documents with no row rewritten. | 07_C2 D5; 17_F2 D2, X29; 18_F3 |
| REQ-C2-12 | MUST | M1 | With collapse on (the default; always for Ask and similar), each leg's list collapses by `syndication_group_id` after filters and before fusion, with §5.5's representative and `copy_count` = listable members inside the window; `collapse_syndicated=false` returns every copy. | Fixtures: a 20-outlet story takes one slot; a filter to the syndicating outlet returns its copy; `common_source_overlap` is not collapsed; a member outside the window is not counted. | 07_C2 D6; 17_F2 (am.) |
| REQ-C2-13 | MUST | M1 | Fusion is integer RRF (k = 60) over lists of ≤ 200, with the top 10 of each list reserved in a window of 50, then fused order to 100, and ties broken on `document_id`. | Rare-identifier fixture (lexical rank 3 only) enters the window (REQ-A3-05). | 07_C2 D7 |
| REQ-C2-14 | SHOULD | M1 | The recency multiplier `0.75 + 0.25·2^(−age/72 h)`, with age from `freshness.ingested_through`, applies after rerank (or to fused scores); it is off with date bounds, for similar and for `sort=newest`. Its parameters are configuration. | Unit tests; the evaluation report records the tuned values (Part 10 §10.9). | 07_C2 D8; 14_D3 D7 |
| REQ-C2-15 | MUST | M1 | `hybrid` and `semantic` rerank the window with `rerank-3-lite` (documents ≤ 256 tokens; teaser-only: headline and teaser; every document, `ai_input = deny` included), deadline 1.0 s, no retry; on failure, deadline or budget the fused order stands with `rerank-skipped`. | Fault injection for timeout, 5xx and budget; the fake client sees ≤ 50 documents of ≤ 256 tokens. | 07_C2 D9; Q-50; Q-63 |
| REQ-C2-16 | MUST | M1 | Every Voyage call meters `usage.total_tokens` by purpose against the global `voyage_month` budget and its paced `voyage_day` row (REQ-D2-03), inside `variable_month`. Near exhaustion: rerank off first, while the remainder is below the embedding reserve, then query embedding (lexical with `retrieval-degraded`), then the document-embedding queue pauses (documents stay lexically searchable). A failed ledger write stops further Voyage calls until it succeeds. | A budget-boundary test walks the three stages; ledger sums equal the fake's tokens; with the ledger write failing, the next search makes no Voyage call and carries its notices. | 07_C2; 13_D2 D5; 18_F3 D3 |
| REQ-C2-17 | MUST | M1 | Search and similar write one frozen set (≤ 100 ids, scores, served mode, notices, parameter hash, watermark, expiry 30 min after creation, REQ-D2-10). Later pages slice it and never re-rank or call Voyage. | The page-2 removal case of REQ-C2-11 and REQ-C1-23; zero Voyage calls on page 2. REQ-B1-19's remaining cases join at M2. | 07_C2 D10; 13_D2 D9 |
| REQ-C2-18 | MUST | M2 | Similar uses the stored vector through REQ-C2-08, excludes the document and its group, has no lexical leg, rerank or recency, scores by cosine to 4 decimal places, and answers 409 `similar-not-available` while the embedding is pending. | Zero Voyage calls (REQ-B1-24); a fixture where group copies never appear; an ungrouped anchor still finds ungrouped documents. | 07_C2 D11; 17_F2 X1 |
| REQ-C2-19 | MUST | M1 | `retrieval=lexical` makes no Voyage call. | Fake client records zero calls. | 07_C2; 04_B1 |
| REQ-C2-20 | MUST | M1 | The same request at the same `read_model_watermark` returns the same ordered ids. | REQ-B1-21's 200-query replay with deterministic fakes. | 07_C2 D14 |
| REQ-C2-21 | MUST | M1 | v1 has no `sections` parameter on EP-01, EP-04, Ask or Monitors; `section` stays a nullable metadata field. | OpenAPI and contract test. | 07_C2 D12; 15_E1 D2 |
| REQ-C2-22 | MUST | M3 | Ask walks the hybrid frozen order, skipping documents that are not LLM-eligible: `ai_input = deny` counts into `ai-input-excluded`, teaser-only into `teaser-only-excluded`. It re-runs the legs with `ai_input AND NOT teaser_only` as a hard predicate if the 100 hold fewer than `max_documents` eligible. | Fixtures: denied and teaser-only documents ranked first are skipped and counted; an all-denied top 100 triggers the fallback; no teaser-only document is hydrated. | 07_C2 D13; 09_C4 D2; 17_F2 X28; Q-33 |
| REQ-C2-23 | SHOULD | M4c | The benchmark job of §5.12.2 reports p50 and p95 per leg on the VM, over the production corpus, against §5.12.1, with a cold `doc_embeddings` pass. | The report is committed at deploy and includes the broad two-word queries of Part 10 §10.13 against the lexical budget; a breach opens a graduation ticket. | 07_C2 §7; 13_D2 F6; §5.12.2 |
| REQ-C2-24 | SHOULD | M1 | Query embeddings are cached in process (LRU 10,000, 24 h) by a hash of the normalized query and `space_id`; query text is never persisted. | A hit makes no Voyage call; no query-text column exists. | 07_C2 §4; Q-28 |
| REQ-C2-25 | MUST | M1 | `score` is monotone in rank within a set in relevance order, in (0, 1], and documented as not comparable across sets; similar documents carry cosine. | Contract test over 200 fixture queries. | 07_C2 D14 |
| REQ-C2-26 | SHOULD | M4c | Graduation. **Dense:** when VM p95 exceeds 350 ms or the corpus passes 1.5 M, add HNSW on the `halfvec(512)` prefix for requests with ≥ 150,000 eligible rows (relaxed iterative scan), keeping the exact path below that and as the under-fill fallback. **Lexical:** when VM p95 exceeds 400 ms or the BM25 gap is ≥ 0.03 (REQ-D3-15), spike `pg_textsearch`. | The graduation map (Part 11 §11.11) lists both triggers. | 07_C2 D1, D3; 14_D3 D7; 15_E1 D15 |
| REQ-C2-27 | MUST | M0 | Teaser-only documents (Q-33) build `tsv`, `tsv_head`, embedding input and rerank text from headline and teaser only. | Fixtures (AP dateline; `isAccessibleForFree:false`): no body tokens in any of the four. | 07_C2; Q-33 |
| REQ-C2-28 | SHOULD | M3 | Rerank is on by default only if evaluation measures ≥ +0.03 nDCG@10 over fused order, by the corrected estimator of REQ-D3-13 and REQ-F3-12. | The evaluation report (Part 10 §10.9). | 07_C2 D9; 18_F3 D4; Q-50 |
| REQ-C2-29 | MUST | M1 | After the search code exists, the legs are measured once on a throwaway e2-standard-2 VM per §5.12.2, alone, in parallel and in series, over a synthetic corpus of the design size. | The report is committed; it names the VM class, the corpus size and the deletion of the VM. | Q-78; §5.12.2 |

### Withdrawn

| Id | Reason |
|---|---|
| — | No id of this part is void. REQ-B2-11 (denied documents kept from Voyage) is void in Part 02 under Q-35 and Q-63; REQ-C1-12 (embedding partitions) is void in Part 03 |

### Open items

| # | Open | Resolved at |
|---|---|---|
| 1 | ρ for `voyage-4-lite` binary codes; the shipped C | M1.9 on S1; M4c.7 on the production corpus |
| 2 | Voyage latency for query embedding and rerank, against the two deadlines | M1.9, first calls; M4c.7 from the VM |
| 3 | tokens a word (1.3 assumed), so cost per document and per rerank | the first 10,000 documents' `input_tokens` (Part 10 §10.4) |
| 4 | whether the Voyage tokenizer can be shipped offline. If not, recommended: cut by words at the worst assumed ratio, 2.1 tokens a word (243 words for 512 tokens, 121 for 256), as its own template version, with an amendment to REQ-C2-07 | M0.8, before the input builder is fixed |
| 5 | the ×2 derating; the dense leg with a cold `doc_embeddings` | M1.11 (REQ-C2-29); M4c.7 (REQ-C2-23) |
| 6 | whether the parallel legs of §5.1.3 meet 1.2 s p95 on two vCPUs | M1.11 on synthetic data; M4c.7; GATE-G3 |
| 7 | the two-keyword lexical tail (p95 about 1.07 s measured, budget 400 ms) | M1.11; M4c.7; the lexical trigger |
| 8 | `plan_cache_mode`: at 50,000 documents the prepared dense leg took 17 to 19 ms against 10 to 11 ms planned each time (17_F2, its open question 7). The server default stays; `force_custom_plan` for the API role is adopted only on a first-page gain | M1.5, confirmed at M4c.7 |
| 9 | peak backend memory with `work_mem` 64 MB against the plan of Part 03 §3.13; GIN size on real text at 1 M | M4c.7 |
| 10 | recency, fusion and relaxation values; the rerank default; the range of `relevance_score` | M1.9; M3.9 (REQ-C2-28) |
