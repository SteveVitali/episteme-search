# 03_A3 — Harvest from the private inputs

**Stream:** A
**Ledger rows covered:** A3
**Researched:** 2026-12-01
**Author:** row worker (A3)
**Depends on notes:** none
**Confidence overall:** high on what the two inputs say (every item was read in this session); medium on the
micro-scale verdicts, which are engineering judgement that rows C1–C6 and D3 must confirm with measurements.

## How to read this note

Two private inputs were read with targeted greps and section reads, never in full:

- **The prior private design input**: a web-scale design specification of a search and retrieval API (its
  digest, then the Parts on processing, indexing, retrieval and serving, agentic products, the platform shell and the
  cross-cutting planes, and a handful of its decision records). Under K10 it is never named or linked here; it is
  cited as "prior private design input" with the topic it covers. Its external API contract is **not** restated:
  episteme-search designs its own contract (K1, K10, row B1). What is restated are mechanisms.
- **Episteme-r2**, read at commit `e1a536ed` (2026-12-01), cited by repository-relative path.

Part A lists the prior design input's ideas that survive at one-VM scale (F1–F12) and the ones dropped (one table,
F13). Part B restates what Episteme-r2 already decided or built for the same problems (F14–F25). Part C lists where
the two inputs disagree with each other or with the brief (F26–F29). Every finding ends with what the spec must do.

All reads happened in one session; the retrieval time given on each finding is the session's closing stamp
(`date -u` = 2026-12-01T17:31:40Z), and the reads ran from about 17:26Z to 17:35Z.

---

## Part A — Prior private design input: what survives and what is dropped

### F1 — Hybrid retrieval: lexical plus dense, fused by rank, with reserved slots

**Claim:** The prior design fuses a lexical list and a dense list by weighted reciprocal-rank fusion (k = 60) in
fixed point with a total-order tie-break, compares raw scores only *inside* one generator and ranks *across*
generators, and reserves the top q slots of each generator in the rerank window, because at k = 60 two-list agreement
dominates and a rare identifier that only lexical search finds (lexical rank 3, absent from dense) can land at fused
rank ≈ 70, outside the rerank window.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, retrieval-and-serving Part, fusion section (high-level design, deep dives
"score where comparable, rank where not" and "RRF, k and the rerank window: why reserved slots", trade-off table:
convex combination needs every candidate's missing score; per-query min-max or z-score normalisation rejected as
unstable on short or skewed lists).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep.** At micro scale this is a few lines of Python over two SQL result lists, needs
no score calibration and is deterministic. C2 adopts RRF (k = 60, tie-break by document id) over a lexical top-K and a
dense top-K, with a small reserved quota per list (for example the top 5 lexical and top 5 dense) admitted to the
rerank window before the fused fill. Convex combination is dropped until an evaluation slice shows it wins.

### F2 — Filters and removals before any top-k cut; re-check at hydration and at every cache read

**Claim:** In the prior design, hard filters and the removal deny set are correctness nodes that never degrade: they
run in-scan before each list's top-k, again before fusion assigns any rank ("filter, then collapse, then rank"), and
once more at hydration, because a removal can land mid-request; a cached result is re-filtered against the current
deny set at every hit, and the deny epoch is never part of the cache key.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, retrieval-and-serving Part: the request-runtime deep dive "correctness never
degrades; quality degrades loudly" (template checker rule: hard filter before any top-k, deny filter before the first
cut and after hydration); the fusion requirements (hard filters and deny applied to every merged list before rank
assignment, collapse or any cut; acceptance by a remove-then-read fixture and a property test on random lists with
ineligible and duplicate members); the caching deep dive.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep, and it gets simpler.** On one Postgres, removals, AI-use exclusions where they
apply, the 90-day window, and date and outlet filters are `WHERE` clauses inside both the lexical and the dense query,
so ineligible rows never consume a rank. If C2 chooses an approximate vector index, it must show that filters are
applied inside the scan (no post-filter under-fill); an exact scan (F3) avoids the question. Hydration re-checks the
removal table; any cache (query-embedding cache, summary cache, Answer cache) is re-filtered on read. REQ-A3-04.

### F3 — Compressed vectors with rescoring: keep the rule, defer the mechanism

**Claim:** The prior design keeps float vectors as the stored truth, derives int8 rescoring vectors and binary codes
from them, never returns a candidate on its compressed score alone, and gates any quantisation on a retention ratio
ρ = recall@k(codes + rescoring) ÷ recall@k(float) ≥ 0.97 per evaluation slice; its own first build stage serves every
tier with a flat exact int8 scan and turns the binary-code index on only at scale.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, indexing Part: embeddings section (representation ladder, "a candidate is
never returned on its code score alone", retention-ratio gate), vector-index requirements (staged prefix → full code
→ int8 rescoring; the first-stage requirement that the vector view is "a flat exact int8 scan" until the scale stage).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep the rule; adopt the mechanism only if C2 measures a need.** Derived sizes, using
an *assumed* corpus of 5×10⁵ documents and an *assumed* 1,024 dimensions (A1 measures the corpus; C2 picks the
dimension and output type): float32 ≈ 2.0 GB, int8 ≈ 0.5 GB, binary ≈ 64 MB (evidence class: derived from assumed
inputs). On 2 vCPUs an exact float scan of 2 GB per query may be too slow for the latency target, so binary codes in
RAM with exact rescoring of the top few hundred are a real candidate even at this scale. Whatever C2 picks: rescoring
precedes any returned score, and a quantised path ships only after the ρ gate on D3's golden set. REQ-A3-06.

### F4 — Embedding-space identity and model migration

**Claim:** The prior design treats a model name as insufficient identity: a vector's space is the digest of every
field that shapes the function (model, version, dimension, output type, input template); a request uses exactly one
space; a model change is a migration (dual-write, resumable backfill, atomic switch), never an in-place rewrite.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, indexing Part, embeddings section (space identity and numerical
equivalence; migration procedure).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep the identity, drop the machinery.** Each stored vector carries a `space_id`
(hosted model id, dimension, output type, input template version). A query never mixes spaces. A model change
re-embeds the 90-day corpus into a new column or table and switches in one transaction; at this corpus size that is a
batch job, not a migration programme. Runtime equivalence certificates are dropped (the model is hosted). REQ-A3-07.

### F5 — Re-embed only on material change, measured against the embedded source

**Claim:** The prior design classifies a new observation of a document against a named reference as identical
(projection hash equal), cosmetic (hash differs, 64-bit Simhash Hamming ≤ 3) or material (otherwise); embeddings
re-derive only on material change; the reference for a consumer is the observation its current output was derived
from ("source", not "previous"), so small edits cannot accumulate past the threshold across carries; a carry-forward
has a maximum age (proposed 90 days).
**Status:** VERIFIED (read)
**Evidence:** prior private design input, processing Part (IR projections and change classes) and the decision record
on the materiality vocabulary (three relations, one owner, two named references, one consumer map).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep.** News articles are updated after publication and CC-NEWS may capture a URL
more than once (A1 measures how often). The worker compares each new capture of a `url_key` with the capture whose
text was last embedded: identical → nothing; cosmetic → keep the vector and the cached AI summary; material →
re-embed, invalidate the summary cache and re-run the dedup ladder. This protects the Voyage free allowance and,
more importantly, the Claude budget spent on summaries. The 90-day carry limit coincides with the searchable window,
so it needs no separate rule. REQ-A3-08.

### F6 — Simhash near-duplicates with verification and star clusters

**Claim:** The prior design keeps four separate dedup questions (URL seen; exact text across URLs by a 128-bit hash
of the main-text projection; near-duplicate by 64-bit Simhash candidates within Hamming 3, verified by MinHash
resemblance ≥ 0.80 or containment ≥ 0.90 with the shorter text ≥ 30% of the longer; per-URL change), pins the Simhash
features (word unigrams minus a stop-list plus all bigrams, weight 1 + ln tf, no idf so fingerprints never depend on
corpus statistics, fixed seed), forms star clusters around an elected canonical so chaining is impossible, and
collapses copies after filters rather than dropping them, because an index that keeps only the canonical silently
fails a query restricted to the syndicating outlet.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, processing Part, the dedup deep dives ("four dedup decisions and the
near-duplicate index"; "collapse, not drop: election, secondaries and filter-before-collapse") and the Simhash feature
requirement.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep the shape; take the concrete ladder and values from Episteme-r2 (F15)** so the
two systems cluster the same way when they merge. Drop the 20 permuted tables (sized for 10¹¹ fingerprints): four
16-bit blocks already guarantee that two fingerprints within Hamming 3 share a block (pigeonhole), which is how
Episteme-r2 indexes them. Keep star clusters, canonical election with an incumbent margin (so a result's id does not
flip between requests) and collapse-after-filter (REQ-A3-03).

### F7 — No hedging at one node; deadlines, one fallback, and loud degradation

**Claim:** The prior design hedges idempotent shard reads at the sliding p95 only to replicas holding the same
release, under a token budget, and states that hedging needs more than one replica; it keeps per-call deadlines,
lets only the client retry whole requests, and discloses every degradation (for example a skipped dense generator
yields lexical-only results with a reason code).
**Status:** VERIFIED (read)
**Evidence:** prior private design input, retrieval-and-serving Part, request-runtime requirements (hedging "needs
N > 1 replicas"; "only the SDK retries whole requests"; the executor does not retry shard or model calls) and the
fusion failure table ("dense generator times out → lexical-only with disclosure").
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Drop hedging** (one VM, one Postgres, no replicas). **Keep** the rest: each external
call (Voyage query embedding, Voyage rerank, Claude) has a deadline; on a Voyage failure the search falls back to
lexical-only, or skips the rerank, and says so in the response; filters and removals never degrade (F2); the server
makes at most one bounded retry per external call. REQ-A3-24.

### F8 — Idempotent jobs, fenced steps and cancellation

**Claim:** The prior design runs every long-running product on one job model: a job-creating request carries an
idempotency key (same key and same body hash → the original response; a different body → a conflict; first request
still running → a conflict with a retry hint; keys kept 24 h, proposed); each step's reserve, settle and post are
conditional on the job's state, its `state_version` and the current lease generation, so an appended cancel or stop
fences every later step; billing follows commit order; replay comes from state, not transcripts.
**Status:** VERIFIED (read)
**Evidence:** prior private design input: charter Part, idempotency-and-retries section; agentic-products Part,
"ten shared patterns"; the decision record on cancellation across the job runtime (one-transaction fan-out, the fence
condition).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep the discipline, drop the runtime.** episteme-search has small jobs: ingest one
CC-NEWS file, embed a batch, evaluate a Monitor, deliver a webhook, generate a summary. Each is idempotent on a
natural key (WARC file name and record offset; document id plus content hash plus `space_id`; monitor id plus ingest
sequence; event id), runs from a Postgres-backed queue with a lease and a generation number, and a step that commits
re-checks the generation (a worker that lost its lease cannot write). Cancellation is a state change the next step
reads; a client disconnect on a streaming Answer aborts the Claude call. The idempotency-key wire behaviour follows
Episteme-r2 (F21), not the prior design. REQ-A3-16, REQ-A3-17.

### F9 — Metering, quotas and reserve-before-spend

**Claim:** The prior design emits one metering event per billable effect with a deterministic id, delivered at least
once and deduplicated on that id, carrying no request content; never bills a non-2xx response or a request shed
before work; checks spend limits against committed **plus reserved** spend; and in its job products reserves an upper
bound before each paid step and settles the actual cost afterwards (settled ≤ reserved).
**Status:** VERIFIED (read)
**Evidence:** prior private design input: charter Part, cost-reporting-and-metering section (metering event, billing
rules (i) and the shed rule) and admission-control section; agentic-products Part, shared patterns ("reserve before
you spend, bill once").
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep; this is how K6's hard cap is enforced.** Before every Claude call the server
reserves the call's worst-case cost (input tokens × input price + `max_tokens` × output price, thinking included,
since thinking bills as output) against three budgets in one Postgres transaction: the key's daily quota, the global
monthly LLM budget and the overall monthly cap. If committed plus reserved would exceed any of them, the call is
refused before dispatch. After the call it settles from the response's reported usage. Concurrent requests therefore
cannot overshoot the cap by more than zero. Metering rows follow Episteme-r2's ledger shape (F22). Dropped: spend
leases, limiter shards, admission queues and exposed-key spend clamps, all of which exist for many gateway nodes or
paid plans. REQ-A3-14, REQ-A3-15.

### F10 — Grounded answers that do not fabricate

**Claim:** In the prior design, citations are server-resolved ids into the context pack the server built (the model
cannot introduce a source); deterministic checks run first and reject fabricated citation markers and swapped
numbers, which a natural-language-inference model can miss; abstention is a first-class outcome (no grounding → no
LLM call); article text is untrusted data (delimited and marked, the policy prompt precedes any caller prompt, the
verifier never sees the policy, links that do not resolve to a cited result are stripped); a model-based per-sentence
verifier gates the stream; no generative response cache is shared across tenants.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, agentic-products Part, Answer deep dives ("sentence-gated streaming", "a
cost-ordered grounding cascade", "caching and untrusted text") and the shared patterns.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep everything except the model-based verifier.** C4 builds the context pack from
eligible documents only (F2, F18), gives each passage a short server id, requires every citation to resolve to a
pack id (unresolvable markers are removed and counted), checks that every number in a cited sentence occurs in a cited
document, and returns an "insufficient evidence" answer without calling Claude when retrieval yields nothing usable.
The self-hosted cross-encoder verifier is dropped (no GPU; a second Claude call per answer would double the cost); D3
measures faithfulness offline on a sample instead. On caching: a summary of one public document contains no caller
data, so one shared summary cache per (document content hash, model, prompt version) is safe and is the main LLM cost
saver; it is invalidated by material change (F5) and by removal. REQ-A3-12, REQ-A3-13.

### F11 — Evaluation: frozen frames, paired per-slice comparison, judges calibrated on human labels

**Claim:** The prior design evaluates on retained frames over a closed corpus read as-of, not on the live index;
compares systems per query and per slice and reports the worst slice; sizes slices by n = ((z_α + z_β)·σ_d / δ)²;
uses LLM judges for breadth and human labels as anchors (prompt wording alone moved judge–assessor κ from 0.20 to
0.64 in its research); lets a judge gate only after a per-slice calibration report; forbids a judge from evaluating a
system that uses a model from the judge's excluded families (its own provider family included when that family
serves a product role); and requires human labels (≥ 50 per slice) for any release that adds or changes an LLM in
ranking, selection or verification.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, cross-cutting Part, evaluation deep dives ("statistics designed for
multiplicity", "judges for breadth, humans as anchors", "frozen frames, privacy and spend") and the decision records
on judges and on evaluation-gate evidence.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep the method at a small n.** D3 freezes a corpus snapshot (a list of document ids
and their texts) with the golden queries, because the 90-day window otherwise moves the baseline under every
comparison; compares by paired per-query differences; calibrates a Claude judge for search relevance against a
hand-labelled slice before trusting it. The independence rule collides with K5 for Answer faithfulness (Claude
judging Claude): see F28 and open question 2. Dropped: 25 gated slices of 1,000 queries, prediction-powered
inference, gate classes and the activation compare-and-swap.

### F12 — Smaller rules worth keeping

**Claim:** Several cross-cutting rules of the prior design carry over unchanged:
(a) every date names its clock; the publication date comes from ranked evidence families (typed structured data
`datePublished`, then OpenGraph `article:published_time`, then named meta, byline text, `time` elements, the URL path
date) and HTTP `Last-Modified` or sitemap `lastmod` is **never** the publication date; unknown stays unknown;
(b) hard constraints come only from the request; inferred values (a guessed date, a guessed outlet) are soft priors
and never relax or add a filter;
(c) fail loud: every degradation or omission that changes a response is disclosed;
(d) a backup restore re-applies the removal set before the restored copy serves anything;
(e) every capacity number comes from one regenerable worksheet (assumptions file → script → generated output).
**Status:** VERIFIED (read)
**Evidence:** prior private design input: processing Part, dates deep dive (precedence table and rules); invariant
register lines on inference never relaxing a hard constraint, fail loud, and "tested restores, deny set first"; the
requirements-and-capacity Part on the worksheet.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Keep.** (a) becomes C3's date rule, with the WARC capture time stored as its own
clock (REQ-A3-25); (b) and (c) are C2 and B1 rules; (d) is D1's restore runbook (REQ-A3-27); (e) is already D2's shape.

### F13 — Dropped at one-VM scale, with the reason

**Claim:** Most of the prior design's machinery exists for a scale (10¹¹ served documents, thousands of requests per
second, two regions) that episteme-search does not have, or for products it does not offer.
**Status:** VERIFIED (read; the verdicts are this note's judgement)
**Evidence:** prior private design input, digest and Parts as listed above.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** Do not carry any of the following into the spec. Each can return through E1's
graduation map when its trigger fires.

| Dropped idea | Why it does not survive one VM | Graduation trigger (for E1) |
|---|---|---|
| Release manifests published every ~60 s by fenced compare-and-swap; read-set binding | Postgres MVCC gives one consistent snapshot per request (one `REPEATABLE READ` transaction) | the index leaves Postgres |
| Value tiers, shards, scatter-gather fan-out, hedging, replica binding | one node, one table, no fan-out (F7) | corpus or QPS outgrows one VM |
| IVF over binary codes, codebooks, recall-floor alarms | an exact scan is affordable at 10⁵–10⁶ vectors (F3) | exact scan breaks the latency target |
| Self-hosted model plane, GPU pools, runtime equivalence certificates | K5: hosted Voyage and Claude | never at this budget |
| Light → heavy cross-encoder cascade, feature blend | one hosted rerank call on a small window | evaluation shows a second stage pays |
| Per-sentence cross-encoder grounding verifier | needs a GPU or a second Claude call per answer (F10) | faithfulness slice fails |
| LLM query routing and query-class taxonomy | adds Claude cost to every search | never under K6 |
| Passage highlights and verbatim excerpts | K4 forbids verbatim article text in outputs | counsel signs a ceiling (F23) |
| Knowledge engine, entity pages, claim extraction | not in K1's surfaces | Episteme merge |
| Deep research agents, verified collections, enrichments, batch | not in K1's surfaces | none planned |
| Tenant-private corpora, compliance profiles, zero-retention tenants | public free tier only (K2) | paid tier |
| Live fetch and the per-URL freshness state machine | K3: CC-NEWS is the only source; no crawler | Episteme adapter (F19) |
| Two regions, removal quorum, region failover | one VM (K7) | an availability target above one VM |
| Spend leases, limiter shards, admission queues, exposed-key clamp | one process family; immediate revocation in one database (F9, F24) | many gateway nodes |
| Result cache bound to a release | the corpus changes continuously; only small per-object caches pay (F10) | measured repeat-query rate |
| Commitment portfolio and a price book service | one VM; prices are one config file | Q-26 at deploy time |
| Its external API contract (paths, fields, profiles, tiers, aliases) | K1 and K10: the contract is Episteme-native (row B1) | never |

---

## Part B — Episteme-r2: what it already decided or built

### F14 — URL canonicalization, `url_canon/1`

**Claim:** Episteme-r2 has one versioned canonicalizer: RFC 3986 normalisation (lower-case scheme and host, IDN to
ASCII, upper-case percent-encoding hex, unreserved characters decoded, dot segments removed, default port dropped,
empty path → `/`, user info dropped); the fragment and a deny-list of tracking parameters dropped (`fbclid gclid
dclid gbraid wbraid msclkid yclid igshid mc_cid mc_eid _ga _gl _hsenc _hsmi mkt_tok ref_src cmpid ocid ncid smid
sr_share` and every `utm_*`), every other parameter kept unless the host has an `id_params` rule naming the ones to
keep; `url_key` = the canonical URL without its scheme; a version string `url_canon/1`, suffixed `+idp.<8 hex>` for a
host with an `id_params` rule; redirect chains bounded by the transport's hop limit with an SSRF check per hop; a
page's `rel=canonical` adopted only on the same registrable domain and only when it is not a section or home root and
not a 4xx, an AMP-cache page's canonical adopted across domains, and any other cross-domain canonical recorded as a
`syndicates_from` prior, never a merge. Its test suite has about 44 cases.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/pipeline/frontier/UrlCanonicalizer.scala` (193 lines, read in
full); `src/test/scala/com/episteme/pipeline/frontier/UrlCanonicalizerSpec.scala` (case count by grep).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** C3 ports `url_canon/1` to Python rule for rule and stores the version on each document,
so the Episteme adapter (F19) produces identical `url_key`s. The registrable domain needs a pinned public-suffix list
snapshot. Redirect chains mostly do not arise from CC-NEWS response records (A1 confirms); the `rel=canonical` rules do.
The Scala test cases become Python fixtures. REQ-A3-01.

### F15 — The dedup cascade `dedup@1`

**Claim:** Episteme-r2's dedup stage climbs a ladder per candidate: `url_key` (every same-URL capture is a revision of
one document, never a near-duplicate), then `payload_digest` and `body_sha256` (exact), then `simhash64` within the
governed distance (only when the prose has at least the minimum shingles), then a shared MinHash band, which leads to
an exact shingle-set decision. Sketches: 5-word shingles; 64 MinHash hashes in 16 bands; a Charikar Simhash over the
prose shingle hashes, indexed as four 16-bit blocks; quotes are removed from "prose" so two independent articles
sharing a long quotation are `common_source_overlap`, not `near_dup`. Seed values: resemblance 0.7, containment 0.8,
review floor 0.5, Simhash distance 3 (bounded to 0–3 by the four-block index), minimum 20 prose shingles; a declared
`syndicates_from` pair has both thresholds relaxed by ×0.85. Pairs between the floor and the thresholds are queued for
human review, never linked. All values are marked `unvalidated_fallback` until a sweep on a near-duplicate golden set.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/pipeline/dedup/DedupStage.scala` and `NearDupDecision.scala`
(read in full), `BandIndex.scala` (sketch doc comments), `src/main/scala/com/episteme/extraction/ExtractionConfig.scala`
(seed values) and `NearDup.scala` (shingle width 5).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** C3 implements this ladder and these seeds in Python (MinHash and Simhash are a few dozen
lines with a fixed seed), with the band keys in a Postgres table that the 90-day retention job prunes. With no human
reviewer, the review band is recorded with its measures and not linked (open question 6). The prior design's
verification thresholds (0.80 / 0.90) are not adopted: matching Episteme matters more than either set, and both are
unvalidated. A2 or C3 measures them on A1's sample. REQ-A3-02.

### F16 — Rights signals and opt-outs

**Claim:** Episteme-r2 records rights signals per Source (outlet), read alongside robots.txt: the `Content-Signal`
line, TDMRep (`/.well-known/tdmrep.json`, the `tdm-reservation` header and meta tag, resolved meta over header over
file), and an RSL `License:` directive's permits and prohibits. It composes them per axis (crawl, index, aiInput,
aiTrain, redistributeVerbatim), most-restrictive across protocols (deny > allow > unspecified), each axis from its own
signals only (aiInput never derived from aiTrain). A TDMRep reservation maps to **aiTrain = deny only**. A robots
group naming an AI crawler (GPTBot, ClaudeBot, CCBot, Google-Extended …) and `LLM-Policy` are recorded and enter no
composition. An explicit `ai-input=no` blocks LLM prompt input while storage and embedding are unaffected. Signals are
re-checked weekly for reference-tier sources and monthly otherwise.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/rights/RightsSignalParser.scala` (read in full),
`rights/RightsCascade.scala` (header and horizons), `pipeline/robots/CrawlPermission.scala` and `Robots.scala`
(headers); `docs/adr/ADR-0525-acquisition-access-floor.md` decision 4 (a)–(c).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** A2 classifies each seed outlet with this parser's rules (episteme-search crawls nothing,
so the robots *stop* rules do not apply, but the per-outlet signals do, and the worker can fetch an outlet's
robots.txt and `tdmrep.json` once a week as Episteme does). Per-page signals that CC-NEWS HTML carries (A1 measures
which) compose with the outlet's, most-restrictive. Whether a TDM reservation alone excludes a document from LLM input
is open: Episteme says no, the prior design said yes (F26, open question 1). REQ-A3-09.

### F17 — The effective permission is resolved fail-closed

**Claim:** Episteme-r2 resolves each axis per document as: the document's flag if set, else the outlet's flag if set,
else the rights-class policy default, and treats a record whose classification is a pending (unreviewed) proposal as
deny on every axis. The baseline policy table gives `crawled_fulltext` aiInput **allow** (300-character per-quote cap
before the display clamp of F23), `syndicated_wire` aiInput allow (150), `rss_summary` allow, and `metadata_only`,
`headline_teaser`, `licensed_fulltext`, `crawl_blocked` and `partner_revenue_share` aiInput **deny**; an unrecognised
class falls back to `metadata_only`.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/rights/RightsEnforcement.scala` (composition rule),
`rights/RightsEnforcementPolicy.scala` (baseline table, row argument order aiInput, aiTrain, redistribute),
`rights/AiInputGate.scala`.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** A2 must give every seed outlet an explicit rights class; an unclassified outlet would
fail closed and its documents could never feed Answer or summaries. The episteme-search schema stores per-document and
per-outlet flags and resolves them with this precedence at the LLM gate (F18). REQ-A3-09.

### F18 — Mandatory prompt rights at the one LLM call site

**Claim:** In Episteme-r2 every model-gateway request must carry `prompt_rights`: either one attribution per
document-derived content block, each resolved fail-closed by the AI-input gate, or an explicit "no document content"
declaration. The gateway refuses before routing, reservation or any provider attempt when the value is missing, when
the attribution list is empty, or when any entry is denied. The field has no default, so a call site that omits it
does not compile, and a CI guard script fails on any construction that omits it or sets it to none and lists the only
files allowed to make the declaration. Rights are enforced at two boundaries, display and generation input, never at
storage alone.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `docs/adr/ADR-0657-mandatory-prompt-rights-at-the-gateway.md` (decisions 1–6),
`docs/adr/ADR-0081-rights-enforcement-boundary.md`, `src/main/scala/com/episteme/rights/AiInputGate.scala`.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** **Adopt as is, in Python.** C4 has one function that calls Claude; it takes a required
`prompt_rights` argument (keyword-only, no default) and refuses before reserving budget (F9). A CI check (an AST scan,
or a test that every call path passes it) keeps it that way. This is the cheapest strong guarantee that an opted-out
document never reaches Claude. REQ-A3-10.

### F19 — The extraction sidecar

**Claim:** Episteme-r2's extractor is a stateless localhost-only Python service around trafilatura **2.0.0**
(`POST /v1/extract {html, url, config_id}` → text, title, author, date, sitename, categories, tags, status ok | empty |
error), with each `config_id` an immutable parameter set (`default-v1`: no comments, tables included, neither
precision nor recall favoured), a 16 MiB request cap, an audit hook that refuses outbound network, child processes
and ctypes loads (with the stated caveat that audit hooks are not a sandbox), a hash-locked dependency file, and a CI
benchmark gate on a pinned public article-extraction benchmark (181 pages): mean body F1 ≥ 0.928 and ≤ 2% of pages
below F1 0.5. The committed result for `default-v1` is mean F1 0.9575, PASS, run 2026-10-18.
**Status:** VERIFIED (read; the F1 figure is Episteme-r2's committed measurement, not re-run here)
**Evidence:** Episteme-r2 `sidecar/extraction/README.md`, `extractor.py`, `server.py`, `configs.json`, `gate.json`,
`requirements.in` (read in full); `eval/results/extraction.sidecar_benchmark/gh-39086412258-1-default-v1.json`.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** episteme-search is Python, so the sidecar's reason to exist (a JVM host) is gone: C3
should call `trafilatura.bare_extraction` in-process in the ingest worker with the same pinned version and the same
`default-v1` parameters, and keep the immutable `config_id` and the benchmark gate as a CI job. The no-network guard
is still worth having because the worker parses untrusted HTML: C3 decides between running extraction in a
subprocess with the same audit hook and accepting the risk in-process. A1 measures yield on CC-NEWS, which is a
different population from the benchmark. REQ-A3-28.

### F20 — The change feed, the future adapter's source

**Claim:** Episteme-r2's change feed is append-only with a server-assigned, strictly monotonic and **gapless**
`change_seq` from a single counter; a producer appends a change in the same write as its version; a read returns at
most `limit` entries with `change_seq > since` in one scope and at or above a materiality floor, ascending, with
`next_since` and a `truncated` flag; delivery is at-least-once and consumers dedupe on `change_seq`; a read fails
closed to an **empty page** (not an error) when the caller is not entitled to the scope. Entries carry the object
type, subject id and version, change class, materiality and scope refs, not content. The public `/v1` changes surface
filters every emitted id by the caller's rights. Document re-fetches are among the producers named.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/change/ChangeFeed.scala` (read in full),
`change/ChangeRecord.scala` (`PendingChange` fields), `src/main/scala/com/episteme/api/v1/V1ChangesService.scala`
(header).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** C1's document-source adapter interface is shaped so that this feed fits without a schema
change: the adapter persists its last `change_seq` cursor, consumes at least once, dedupes on the sequence, and upserts
documents by `url_key` (F14) so a CC-NEWS copy and an Episteme copy of one article converge. Two gaps: the feed carries
references only, so the adapter also needs a read that returns a document's extracted text, which Episteme's public
`/v1` does not serve under its zero-verbatim policy (F27); and the feed is scoped by story and entity anchors, so a
"all documents" scope must exist or be added on Episteme's side. REQ-A3-29.

### F21 — `/v1` conventions: versions, problems, pages, idempotency

**Claim:** Episteme-r2's `/v1` (a) is versioned by a dated `Episteme-Api-Version: YYYY-MM-DD` request header
(absent → latest); additive changes ship without a new version, breaking ones (removed or renamed field, type change,
nullability change) mint one; current and N−1 are served, with a ≥ 180-day deprecation window, `Deprecation`
(RFC 9745), `Sunset` (RFC 8594) and a `Link rel="deprecation"` header on a retiring version; (b) answers every error
as `application/problem+json` (RFC 9457) with `type` URIs under `https://episteme.live/problems/` that are never
renamed, plus `request_id` and `api_version` members and, on 429, `retry_after` and `quota_reset`; (c) pages lists
with Relay cursor connections (`edges[{node, cursor}]`, `page_info{has_next_page, has_previous_page, start_cursor,
end_cursor}`), opaque base64url keyset cursors (never offsets), `first` default 25 and maximum 100; (d) accepts
`Idempotency-Key` on every mutating POST, replaying the first result, with problem types `idempotency-key-reuse`
(422) and `idempotency-in-flight` (409); (e) commits a wire-shape snapshot per dated version
(`schemas/api/v1/wire-shapes/<version>.json`) and fails CI on a breaking diff without a new version; (f) serves an
OpenAPI 3.1 document derived from the endpoint catalog at `GET /v1/openapi.json`; (g) wraps single objects as
`{"data": …}` and requires a public `provenance` member (`source_id, source_version, retrieved_at, derivation ∈
{observed, extracted, resolved, inferred, generated}, method_kind, derived_from, citation_verdict`) on fact-asserting
responses, with model, prompt and run versions kept internal.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/api/v1/ApiVersioning.scala`, `Problems.scala`,
`V1Paging.scala`, `V1WireShapes.scala` (read in full), `V1OpenApi.scala` (header), `V1Projection.scala` (provenance
keys, internal-only keys), `V1Engine.scala` (response envelopes); `docs/adr/ADR-0281-api-versioning-errors-pagination.md`.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** B1 adopts (a)–(g) as the episteme-search `/v1` conventions (K1 requires them so the
service can merge into Episteme). The problem-type list is Episteme's plus whatever B1 adds for search (for example an
LLM budget exhausted type). An AI summary is served with `derivation: generated` and `method_kind` naming the LLM
method, which is an honest label B2 can lean on. REQ-A3-20, REQ-A3-21, REQ-A3-30.

### F22 — API keys, scopes and metering

**Claim:** Episteme-r2's API keys are scoped only (no unrestricted key type exists), revealed exactly once at
creation or rotation, stored as a fast cryptographic hash of the full-entropy secret (not a slow KDF, reasoned from
the secret's entropy) plus a display prefix, rotate with a dual-active grace window (default 7 days), and have status
active, rotating, revoked or expired. Usage is an append-only `ApiUsageEvent{call_id (dedup key, scoped by org),
org_id, key_id, endpoint_class, units, called_at, status confirmed | anomaly}` with a derived, rebuildable
`UsageCounter` per (org, key, period); quota checks read the durable counter, never an in-process rate limiter, which
may remain only for coarse abuse throttling. One authenticated `/v1` request or one MCP `tools/call` is one billable
request, weighted by endpoint class into published units (`cached_read` 1, `live_read` 2, `list_page` 2,
`snapshot_mint` 25, `synthesis` 100, `bulk_export` by rows), published per dated version. Cost ledgers hold money as
decimal strings, keyed by UTC month `YYYY-MM`, with counters re-derivable byte for byte. Rate-limit identity is the
load-balancer-appended client IP (second-from-last `X-Forwarded-For` entry), never a client-supplied value.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `docs/adr/ADR-0277-identity-apikey-metering.md`, `ADR-0283-api-scopes-metering.md`,
`ADR-0561-rate-limit-client-identity-and-admin-limit-classes.md` (decision 1);
`src/main/scala/com/episteme/identity/Metering.scala`; `src/main/scala/com/episteme/costaccounting/CostModels.scala`
(`BudgetCounter`).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** C6 adopts the key model and the ledger shape on Postgres, and B1 publishes a weight
table in the same form (search, documents, similar, Answer and summary as the `synthesis`-class item). Behind
Cloudflare (Q-24) the client-IP rule becomes "the address Cloudflare reports, trusted only from Cloudflare's published
ranges"; C6 specifies it. REQ-A3-15, REQ-A3-23.

### F23 — Content display: store aggressively, display conservatively, zero verbatim until counsel signs

**Claim:** Episteme-r2 stores full text internally and displays a summary plus a deep link, with no substantial
verbatim reproduction (ADR-0008). Its display boundary clamps the verbatim ceiling to **0 characters** for every
publisher rights class (including `rss_summary`, `crawled_fulltext` and `syndicated_wire`) until a versioned ceiling
record carries an operator and counsel sign-off and a separately tracked human decision is recorded as provided; a
blank or placeholder sign-off, a sign-off dated after the record took effect, or a missing record fails a deploy
check; the ceiling only ever tightens the per-class caps (effective cap = min(class cap, ceiling)); the rendered card
never exposes the rights class; the status that unlocks the ceiling cannot be constructed outside its package, and a
guard scans the repository for forgeries. `public_record` is outside the ceiling.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `docs/adr/ADR-0008-rights-store-aggressively-display-conservatively.md`,
`docs/adr/ADR-0456-n13-snippet-ceiling-gate-and-h2-conservative-default.md` (decisions 1–8),
`src/main/scala/com/episteme/news/trust/SnippetCeiling.scala` (lines 1–140).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** This is the content of K4's "match Episteme". The spec needs the same clamp as code, not
as a policy sentence: a display function that can emit article text only up to the effective ceiling, which ships at
0. It is also evidence for Q-22: Episteme applies the zero default to every publisher class including `rss_summary`,
so the strict reading treats a publisher's own description as verbatim publisher text; the ruling stays with B2 and the
operator. REQ-A3-11.

### F24 — Watchlists and alerts: the Monitor precedent

**Claim:** Episteme-r2's watchlists are org-owned CRUD resources (`/v1/watchlists`, create with `Idempotency-Key`,
`PATCH`, `DELETE`, and a per-watchlist changes feed), and alert subscriptions hang under a watchlist
(`/v1/watchlists/{id}/alerts`) with a channel (email, push or webhook) and a `materiality_min`. A webhook URL must be
https with no user info and a host that is not loopback, private, link-local or cloud metadata, checked at subscription
time, with a re-check after DNS resolution at send time recorded as deferred. Payloads are HMAC-SHA256 signed with a
per-alert secret derived from a master key, revealed once at creation and never stored; verification is
constant-time. The trigger payload is `{alert_id, watchlist_id, change_event_ref{change_seq, logical_id, …}}`;
transport, retry and dedup belong to a separate delivery component.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/api/v1/V1Endpoints.scala` (watchlist and alert endpoint
definitions), `V1ProductServices.scala` (watchlist and alert services, `V1Hmac`, `blockedHost`).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** Monitors follow this resource shape (B1, C5): a Monitor is a key-owned resource holding a
saved search, with webhook delivery signed per Monitor and the secret shown once, and a pollable list of matches keyed
by ingest sequence (Q-23: webhooks and polling, no email). The SSRF check runs at creation **and** after resolution at
send time (Episteme deferred the second check; episteme-search should not). The prior design adds two rules: evaluate
on the ingest clock, not wall-clock windows, so late-ingested documents are not missed, and keep a seen-set so a
document is never delivered twice for one Monitor. REQ-A3-18, REQ-A3-19.

### F25 — MCP: each tool is a façade over one `/v1` endpoint

**Claim:** Episteme-r2 serves MCP at `POST /v1/mcp` (JSON-RPC 2.0, Streamable HTTP, protocol 2025-06-18). Each tool
is a façade over exactly one `/v1` endpoint, with the same scope, metering, envelope and as-of semantics; tools are
annotated read-only, idempotent, non-destructive and closed-world; arguments are validated against the tool's
`inputSchema` (whose objects declare `additionalProperties: false`) before the endpoint runs; a result returns `structuredContent` conforming to `outputSchema` plus the
same JSON as a text block, `resource_link`s for listed objects, and `isError: true` for execution errors including
refusals. Requests carrying an `Origin` must come from an allowed origin (DNS-rebinding defence). Authentication is an
OAuth 2.1 resource server (RFC 9728 metadata, RFC 8707 audience check, PKCE S256 required, no token pass-through),
while REST uses the static API key; both resolve to the same entitlement and quota decision.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/api/v1/V1Mcp.scala` (auth config, tool type, tool-call
handler), `docs/adr/ADR-0282-api-mcp-surface.md`.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** C5 adopts the façade rule (one tool, one endpoint, one metering path), the annotations,
the structured-plus-text result and the origin check. Running an OAuth authorization server is heavy for this POC; the
ledger already says MCP authenticates by API key (C5), which diverges from Episteme's convention and is listed as open
question 3. REQ-A3-22.

---

## Part C — Where the inputs disagree

### F26 — Does a TDM reservation exclude a document from LLM input?

**Claim:** The prior design treats an AI-use reservation, `Content-Signal ai-input=no` and an express machine-readable
TDM reservation alike as a usage gate: the page stays searchable but is never an input to any generative stage.
Episteme-r2 maps a TDMRep reservation to the aiTrain axis only, so it does not block prompt input; only an explicit
ai-input signal (or an RSL prohibit on that axis) does.
**Status:** VERIFIED (both read)
**Evidence:** prior private design input, decision record on suppression lifecycle and usage preferences (per-surface
mapping table); Episteme-r2 `src/main/scala/com/episteme/rights/RightsSignalParser.scala` (`tdmFlags`) and
`docs/adr/ADR-0525-acquisition-access-floor.md` decision 4(b).
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** K4 says "explicit AI-use opt-out signals exclude a document from LLM input" and "match
Episteme". Matching Episteme means a TDM reservation does **not** exclude a document from Answer or summaries. That is
a legal-posture choice, so it goes to the operator at G1 with B2's analysis (open question 1). A2 records the TDM
signal either way so the rule can change without re-ingesting.

### F27 — The Episteme adapter needs a read Episteme's public API does not offer

**Claim:** Episteme-r2's public `/v1` is story-centred and serves no verbatim article text (F23), and its change feed
carries references only (F20); episteme-search needs full extracted text internally to embed and to ground Answer.
**Status:** VERIFIED (read)
**Evidence:** as F20 and F23; the brief's context note that Episteme's planned `/v1` has no document-search endpoints.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** T6 ("the corpus is swappable") holds only if Episteme exposes a service-to-service read of
document text and metadata, or the two services share storage. C1 specifies the adapter against an interface that
names this dependency, and E1's graduation map lists it as an Episteme-side prerequisite. Risk RK-A3-2.

### F28 — The judge-independence rule meets a single-provider constraint

**Claim:** The prior design forbids a judge from evaluating a system that uses a model from the judge's own provider
family; K5 allows only Claude (Opus 5.5) as the LLM, so any LLM judge of Answer faithfulness would be Claude judging
Claude. Episteme-r2 separately requires a pre-registered human-equivalence test (Krippendorff's α with a paired
bootstrap, TOST, n ≥ 100 or power-derived) before an LLM may label a task family, and mandates outlet-holdout plus
chronological splits with a ≥ 20% never-tuned reserve for every golden set.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, decision record on judges (independence item); Episteme-r2
`docs/adr/ADR-0015-golden-set-labeling-methodology.md`, `docs/adr/ADR-0016-leakage-discipline.md`.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** For search relevance a Claude judge is acceptable (no Claude model ranks results; Voyage
does), once it passes Episteme's equivalence test against a hand-labelled slice. For Answer faithfulness D3 either keeps
a human-labelled slice as the gate and uses the Claude judge for triage only, or the operator approves a second provider
for evaluation only (open question 2). D3 adopts the outlet-holdout and chronological split. REQ-A3-26.

### F29 — Small contract differences resolved in Episteme's favour

**Claim:** The prior design answers a reused idempotency key with a different body as a 409 conflict and pages lists
with a flat `{data, hasMore, nextCursor}` envelope; Episteme-r2 answers 422 (`idempotency-key-reuse`) and pages with
Relay connections (F21). The prior design collapses or expands syndicated copies per response profile; Episteme has no
document search and so no precedent.
**Status:** VERIFIED (read)
**Evidence:** prior private design input, charter Part (idempotency section, lists section); Episteme-r2 as F21.
**Retrieved:** 2026-12-01T17:31:40Z
**Implication for the spec:** Under K1 the Episteme convention wins wherever Episteme has one. How syndicated copies
appear in results (one result with alternates, or separate results) has no Episteme precedent and is B1's and C2's
call (open question 5).

---

## Open questions

1. **(operator)** Does a TDMRep (or other machine-readable TDM) reservation, on its own, exclude a document from LLM
   input (Answer and summaries)? Matching Episteme-r2 means **no** (it maps to the training axis only); the prior
   design treated it as yes. K4's wording "explicit AI-use opt-out signals" fits Episteme's reading. (F16, F26)
2. **(operator)** Answer faithfulness cannot be judged by an independent LLM family under K5. Accept a human-labelled
   slice as the only gate (Claude judge for triage), or approve a non-Claude model for offline evaluation only within
   Q-27's $20? (F11, F28)
3. **(operator)** MCP authentication: Episteme's convention is an OAuth 2.1 resource server; the POC plan is an API key
   bearer token. Accept the divergence for launch, with OAuth as a graduation item? (F25)
4. Q-22 (already open, operator): Episteme-r2's zero-verbatim default covers `rss_summary` and every other publisher
   class, which is evidence that a publisher's og/meta description counts as verbatim text under "match Episteme".
   (F23)
5. Syndicated copies in results: one result with alternates, or separate results after the representative? No Episteme
   precedent. (B1, C2; F6, F29)
6. Dedup review band: with no human reviewer, pairs between the review floor (0.5) and the thresholds are recorded and
   not linked. Confirm, or link them above some second bar? (C3; F15)
7. The Episteme adapter needs a document-text read and an all-documents change scope that Episteme's public `/v1` does
   not provide; who owns adding them, and when? (C1, E1; F20, F27)
8. Every seed outlet needs an explicit rights class, or it fails closed to `metadata_only` and never feeds Answer or
   summaries. (A2; F17)

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance check |
|---|---|---|---|---|
| REQ-A3-01 | MUST | M0 | URL canonicalization ports Episteme-r2's `url_canon/1` rule for rule (RFC 3986 normalisation, tracking deny-list and `utm_*`, `id_params`, scheme-less `url_key`, `rel=canonical` adopt / `syndicates_from` / refuse rules), and every document stores the canonicalizer version. | The Episteme-r2 `UrlCanonicalizerSpec` cases, ported as fixtures, give identical outputs. |
| REQ-A3-02 | MUST | M0 | Dedup runs Episteme-r2's `dedup@1` ladder (`url_key` → payload digest → body hash → Simhash ≤ 3 on ≥ 20 prose shingles → MinHash band → exact prose decision with the quote discount) with its seed values as versioned configuration. | Fixtures: mirror (exact), reprint with comments (containment), two originals sharing a long quote (`common_source_overlap`), trimmed wire copy (near-dup); the same inputs give the same fingerprints across runs. |
| REQ-A3-03 | MUST | M1 | Near-duplicate copies are clustered as stars around an elected canonical and collapsed after filters and before ranks; non-canonical copies are kept, never dropped. | A query filtered to a syndicating outlet returns that outlet's copy; a story syndicated to 20 outlets occupies one rerank-window slot. |
| REQ-A3-04 | MUST | M1 | Removals, LLM-ineligibility where it applies, the 90-day window and every request filter are applied inside each candidate query before its top-k cut, re-checked at hydration and on every cache read. | A property test on random candidate lists finds no ineligible item holding a rank; a remove-then-read test turns a cached hit into a miss. |
| REQ-A3-05 | SHOULD | M1 | Lexical and dense lists are fused by RRF (k = 60) with a deterministic tie-break and a reserved quota per list in the rerank window. | A rare-identifier fixture that only lexical search finds at rank 3 reaches the rerank window. |
| REQ-A3-06 | MUST | M1 | No result is returned on a compressed (binary or int8) vector score alone; a quantised path ships only after the retention ratio ρ ≥ 0.97 on D3's golden set. | A trace shows an exact rescoring step for every returned candidate; the ρ report exists for the shipped configuration. |
| REQ-A3-07 | MUST | M1 | Every vector carries a `space_id` (model, dimension, output type, input-template version); a query uses one space; a model change is a full re-embed and a one-transaction switch. | A test refuses a query encoder whose space differs from the stored vectors'. |
| REQ-A3-08 | SHOULD | M0 | A new capture of a known `url_key` is classified identical, cosmetic (Simhash Hamming ≤ 3) or material against the capture last embedded; only material change re-embeds and invalidates the summary cache. | Fixtures for each class; the Voyage call count stays flat on a cosmetic re-capture. |
| REQ-A3-09 | MUST | M0 | Rights signals (Content-Signal, TDMRep with meta > header > file, RSL) are parsed per outlet and per page and composed most-restrictive per axis, each axis from its own signals; named AI-crawler robots groups are recorded only; the effective permission resolves document → outlet → rights-class default, fail-closed. | Episteme-r2's parser cases, ported; an unclassified outlet resolves aiInput to deny. |
| REQ-A3-10 | MUST | M3 | The one function that calls Claude requires a `prompt_rights` argument (per-block attributions or an explicit no-document declaration) and refuses before any budget reservation if it is missing, empty or contains a deny. | A CI check fails on a call path without it; a fixture with one opted-out document is refused with no provider call. |
| REQ-A3-11 | MUST | M2 | The display boundary emits verbatim article text only up to an effective ceiling that ships at 0 and can be raised only by a versioned record with operator and counsel sign-off. | A test shows no response field carries article text; a placeholder sign-off fails the deploy check. |
| REQ-A3-12 | MUST | M3 | Answer citations resolve to server-issued context-pack ids; unresolvable markers and links are removed; with no usable evidence the server answers "insufficient evidence" without calling Claude. | Fixtures: a fabricated marker is stripped; an empty retrieval makes no Claude call. |
| REQ-A3-13 | MUST | M3 | Article text in prompts is delimited untrusted data under a policy prompt that precedes any caller text. | A prompt-injection fixture in an article does not change the system behaviour or the cited set. |
| REQ-A3-14 | MUST | M3 | Before each Claude call the worst-case cost (including thinking as output) is reserved against the key's quota, the global monthly LLM budget and the overall cap in one transaction; the call is refused if any would be exceeded; the reservation settles from reported usage. | A concurrency test at the cap boundary never exceeds it; settled ≤ reserved on every call. |
| REQ-A3-15 | MUST | M3 | Usage is an append-only ledger with a deterministic dedup id and no request content; counters are derived and rebuildable; quota checks read the durable counter; unserved (non-2xx) calls never count. | Rebuilding counters from the ledger reproduces them exactly; a 4xx leaves usage unchanged. |
| REQ-A3-16 | MUST | M4 | Every mutating POST accepts `Idempotency-Key` with Episteme's semantics (replay; 422 on a different body; 409 while in flight; 24 h retention). | A chaos test that retries creates through injected timeouts yields one resource. |
| REQ-A3-17 | MUST | M0 | Background work runs from a Postgres-backed queue with leases and generation fencing; every step is idempotent on a natural key; a cancel or disable is read by the next step. | Kill a worker mid-batch and restart: each document is ingested and embedded once. |
| REQ-A3-18 | MUST | M4 | Monitors evaluate on the ingest sequence, not wall-clock windows, and keep a per-Monitor seen-set so no document is delivered twice. | A late-ingested matching document is delivered once; a replayed evaluation delivers nothing new. |
| REQ-A3-19 | MUST | M4 | Webhooks are HMAC-SHA256 signed with a per-Monitor secret shown once; URLs must be https without user info; the SSRF guard runs at creation and after DNS resolution at send time. | Fixtures: private, loopback, link-local and metadata addresses, and a DNS name that resolves to one, are refused. |
| REQ-A3-20 | MUST | M1 | `/v1` follows Episteme's conventions: dated `Episteme-Api-Version` header with current and N−1, ≥ 180-day deprecation with `Deprecation`/`Sunset`; RFC 9457 problems under `https://episteme.live/problems/` with `request_id` and `api_version`; Relay cursor pagination (`first` 25 default, 100 maximum); `{data}` envelopes. | Contract tests from the OpenAPI document. |
| REQ-A3-21 | SHOULD | M1 | CI commits a wire-shape snapshot per dated version and fails on a breaking diff without a new version. | A planted field removal fails CI. |
| REQ-A3-22 | MUST | M4 | Each MCP tool is a façade over exactly one `/v1` endpoint with the same scope, metering and envelope, annotated read-only and idempotent, returning `structuredContent` plus a text copy, with an `Origin` allow-list. | One request through MCP and REST produces the same usage row and the same payload. |
| REQ-A3-23 | MUST | M4 | API keys are revealed once, stored as a hash of the secret plus a display prefix, scoped, rotatable with a dual-active grace window, and revocable with immediate effect. | The secret cannot be read back; a revoked key fails on its next request. |
| REQ-A3-24 | SHOULD | M1 | Each external call has a deadline and at most one bounded retry; a Voyage failure degrades search to lexical-only or no-rerank with a disclosure in the response; filters and removals never degrade. | Fault-injection tests for embed and rerank failures. |
| REQ-A3-25 | MUST | M0 | Dates name their clock: publication date from ranked evidence (structured data, OpenGraph, meta, byline, `time`, URL path), capture time from the WARC record, ingest time from the system; HTTP `Last-Modified` is never the publication date; unknown stays null. | Fixtures per evidence family and a no-date page. |
| REQ-A3-26 | SHOULD | spec | Golden sets use an outlet holdout plus a chronological split over a frozen corpus snapshot; an LLM judge labels only after passing a human-equivalence test on a hand-labelled slice. | D3's evaluation plan shows the split fields and the calibration report. |
| REQ-A3-27 | MUST | M4 | A restore re-applies the removal set before the restored database serves any request. | A restore drill with a removal made after the backup does not serve the removed document. |
| REQ-A3-28 | SHOULD | M0 | Extraction uses trafilatura 2.0.0 with Episteme's immutable `default-v1` parameters; a changed parameter set is a new `config_id`; CI runs the benchmark gate (mean F1 ≥ 0.928, ≤ 2% of pages below 0.5). | The CI gate result is committed for each `config_id` in use. |
| REQ-A3-29 | MUST | spec | The document-source adapter interface accepts a sequenced, at-least-once source: it persists a cursor, dedupes on the source sequence, and upserts by `url_key`, so Episteme's change feed can replace or join CC-NEWS without a schema change. | C1's interface admits a fake change-feed source in tests alongside the CC-NEWS source. |
| REQ-A3-30 | SHOULD | M2 | Fact-asserting responses carry Episteme's public `provenance` member; an AI summary is labelled `derivation: generated`. | Schema test on the documents endpoint. |

## Register deltas

**Glossary terms:** `url_key` (canonical URL without scheme, Episteme `url_canon/1`); *material change* (projection hash
differs and Simhash Hamming > 3 against the embedded source); *star cluster* (near-duplicate cluster of members around
one elected canonical); *deny before cut* (eligibility applied before any top-k); *prompt rights* (the required
attribution of every document-derived block in an LLM call); *reserve before spend*; *seen-set* (per-Monitor record of
delivered documents); *effective ceiling* (verbatim characters allowed at display, 0 until counsel signs).

**Sources indexed:** Episteme-r2 at commit `e1a536ed`: `pipeline/frontier/UrlCanonicalizer.scala`,
`pipeline/dedup/{DedupStage,NearDupDecision,BandIndex}.scala`, `extraction/ExtractionConfig.scala`,
`rights/{RightsSignalParser,RightsCascade,RightsEnforcement,RightsEnforcementPolicy,AiInputGate}.scala`,
`change/{ChangeFeed,ChangeRecord}.scala`, `api/v1/{ApiVersioning,Problems,V1Paging,V1WireShapes,V1OpenApi,V1Projection,
V1Mcp,V1Endpoints,V1ProductServices,V1ChangesService}.scala`, `identity/Metering.scala`,
`costaccounting/CostModels.scala`, `news/trust/SnippetCeiling.scala`, `sidecar/extraction/*`, ADR-0008, -0015, -0016,
-0081, -0277, -0281, -0282, -0283, -0456, -0525, -0561, -0657. Prior private design input (unnamed under K10).

**Risks:**
- RK-A3-1: the TDM-reservation mapping (F26) is a legal-posture choice; getting it wrong either feeds reserved text to
  Claude or needlessly starves Answer. Mitigation: record the signal per document; operator ruling at G1.
- RK-A3-2: T6 depends on Episteme-side work (a document-text read and an all-documents change scope) outside this
  repository (F27).
- RK-A3-3: Episteme-r2's dedup thresholds are unvalidated seeds; CC-NEWS wire copies may cluster too much or too
  little. Mitigation: measure on A1's sample before M1.
- RK-A3-4: Answer faithfulness has no independent LLM judge under K5 (F28).
