# 08_C3 — Ingest pipeline

**Stream:** C
**Ledger rows covered:** C3
**Researched:** 2026-12-01
**Author:** row worker (C3)
**Depends on notes:** 01_A1, 02_A2, 03_A3, 04_B1, 05_B2, 06_C1
**Confidence overall:** medium-high. The corpus reconciliation, field coverage, rights shares, version comparison and
dedup behaviour are measured on 4,787 admitted documents from five real CC-NEWS slices. CPU figures come from a
heavily shared laptop, not the VM, so the VM projection carries an assumed factor. Voyage behaviour is documented,
not measured (Q-41).

## Summary

The ingest is a **CC-NEWS adapter** (discover, stream, pre-filter, extract) feeding a **source-independent document
pipeline** (identity, admission, rights, dedup, write, embed, publish) through C1's `DocumentSource` port. The
Episteme adapter enters the same pipeline later at its first stage (D14). Nothing is fetched from publishers (Q-42).

| Topic | Decision |
|---|---|
| Poller (D2) | hourly; two months' `warc.paths.gz`; unique insert per new path |
| Reader (D3) | ≤ 64 MiB byte-range segments, resumable at any record, nothing on disk |
| Outlet filter (D4) | A2's allowlist; denylist and `crawl_blocked` skipped; English; ≥ 100 words |
| New outlets (D4) | review only, with a daily report and 14-day late re-ingest |
| Extraction (D5) | trafilatura 2.0.0 behind Episteme's gate, plus its quality guard, in an offline child |
| Metadata (D6) | Episteme's precedence plus a named-meta date rung; `first_seen_at` = first capture |
| URLs (D7) | `url_canon/1`, ported rule for rule |
| Dedup (D8) | `dedup@1`; MinHash rung cross-outlet only; review band recorded, never linked |
| Rights (D9) | registry class, page `noai` and `ai-input=no` deny Claude input; TDMRep recorded; wire and paywall teaser-only |
| Embedding (D10) | `voyage-4-lite`, template `t1`, 128 per request, blocked until the training opt-out is recorded |
| Backfill (D11) | 1,071 files, 1.15 TB, newest first, about 21 h on the VM |
| Restart (D12) | fenced batch commits with a resume offset; every effect keyed |

**Corpus reconciliation (the fold item), measured over five slices with A2's allowlist plus English:**

| Quantity | Value | Evidence |
|---|---|---|
| Admitted share of captures (English, ≥ 100 words), by slice | 4.75%, 3.74%, 6.29% (US daytime) · 3.31% (US night) · 7.99% (US evening) | measured (F1) |
| Time-weighted daily share | **4.88%** | derived (F2) |
| Admitted documents a day | **≈ 11,800** (10,500–13,500 at today's file rate) | derived (F2) |
| 90-day corpus | **≈ 1.06 M** (range 0.94–2.0 M; the top end assumes the 1.66× higher file rate of November 2025) | derived (F2) |
| Pilot outlets present | **12** distinct across the five slices (3–10 per slice); 0 of the 64 CCBot-blocking registry rows | measured (F3) |
| Teaser-only | **28.9%** of admitted: 12.9% wire, paywall or `metadata_only` outlet, plus 16.3% that fail the quality guard (mostly video pages) | measured (F8, F10) |

- **Why A1 said 5.4% and A2 said 13.1%.** A2 counted all US pages, of any length, in the US-evening file, where the
  share peaks: there the allowlist keeps 12.9%, but only 8.0% are English pages of 100+ words (most of the rest are
  short NPR audio pages). A1 blended day and night slices and counted lifestyle, league and music-radio domains A2
  left out. The share follows the US clock, so the daily figure is a capture-weighted blend.
- **CPU:** about **12 s per file plus 47 ms per allowlisted page** (Apple M3 Pro, heavily shared): about 14
  CPU-minutes a day, or 21 on the VM at an assumed 1.5× (F5).
- **The cascade found a real defect.** With `dedup@1` seeds on raw trafilatura output, 589 of 615 MinHash links
  joined unrelated pages of the same outlet, because some extracted bodies are navigation menus or templates.
  Episteme's content-quality guard plus a cross-outlet-only MinHash rung leave 771 links (754 across outlets)
  and 5 review-band pairs (F10, D5, D8).

No paid API calls ($0). No Voyage call (Q-41). Downloads: Python packages from PyPI into a scratch environment. The
`pgvector/pgvector:0.8.7-pg18-trixie` image was already present locally; its container was removed afterwards.

## Inputs and method

- **Read:**
  - notes 01_A1, 02_A2, 03_A3 (F4–F8, F12, F14–F20, F26–F27), 04_B1 (§4.5–§4.6, §6–§7, §13), 05_B2 (F9, Q-22, D1–D7,
    D9, D11) and 06_C1 (all, including its DDL), with their requirements;
  - the ledger's §Q and wave-1 fold, and `us-outlets.csv`;
  - Episteme-r2 at `e1a536ed` (under `src/main/scala/com/episteme/` unless noted):
    - `pipeline/frontier/UrlCanonicalizer.scala` and `pipeline/dedup/*`;
    - `extraction/{NearDup,QuoteExtractor,ExtractionConfig,AccessRouting,ContentQualityGuard,MetadataExtractor}.scala`
      and `rights/RightsSignalParser.scala`;
    - `sidecar/extraction/{extractor.py,benchmark_gate.py,configs.json,gate.json,requirements.in}`.
- **Data.** A1's four sample files (two full files of 2026-11-24 and -29; the first 850 MB of a 2026-11-30 day file;
  the first 120 MB of a 2026-11-30 night file), plus A2's 2026-11-30 evening file as a fifth slice to reconcile A2 on
  its own data. A1's listings and HEAD sizes were also used. All of it is read-only wave-1 scratch.
- **Prototype.**
  - A scratch Python 3.14.10 environment (warcio 1.8.2, trafilatura 2.4.0 and 2.0.0, py3langid 0.4.0, tldextract
    5.4.0 with its bundled suffix list, lxml 6.2.1), run with `python -I`, applied this note's stages to every
    response record.
  - Pass 1 used 2.4.0 without the guard. Pass 2 re-extracted the admitted pages with 2.0.0 plus a port of Episteme's
    guard. Pass 3 repeated pass 2's ladder with rung 3 limited to cross-outlet pairs.
  - No article text left memory.
- **Machine.** Apple M3 Pro (6 performance and 6 efficiency cores, 36 GB), macOS 14.4. It was shared with other work
  (load average 38–53 on 12 cores) and the processes ran at nice 5. CPU times are therefore conservative, and wall
  times are not reported (F5).
- **Database.** `pgvector/pgvector:0.8.7-pg18-trixie` (`sha256:ab49524d…`, PostgreSQL 18.7), limited to 2 CPUs and
  6 GB with C1 D2's settings and C1's DDL as written. The container held real text and random vectors, and was removed
  afterwards.
- **Times.** Measurements 2026-12-01T19:10Z–19:53Z; web reads (Voyage docs, PyPI) 19:10Z–19:12Z.

## Findings

### F1 — The admitted share follows the US clock: 3.3% at night, 4–6% by day, 8% in the evening

**Claim:** A2's allowlist plus English (≥ 100 words) admits 3.3%–8.0% of captures, depending on the hour.
**Status:** VERIFIED (measured)
**Evidence:**

| Slice (UTC) | US band | Captures | Allowlisted (any length or language) | Admitted (English, ≥ 100 words) | Outlets present |
|---|---|---|---|---|---|
| Tue 11-24 16:15–17:53 | day | 21,199 | 1,193 (5.63%) | 1,008 (4.75%) | 175 |
| Sun 11-29 16:30–18:52 | day | 21,062 | 882 (4.19%) | 787 (3.74%) | 159 |
| Mon 11-30 17:53–19:15 (first 850 MB) | day | 16,225 | 1,127 (6.95%) | 1,020 (6.29%) | 161 |
| Mon 11-30 06:36–06:55 (first 120 MB) | night | 2,511 | 87 (3.46%) | 83 (3.31%) | 37 |
| Mon 11-30 23:38 – Tue 12-01 02:30 (A2's file) | evening | 23,644 | 3,048 (12.89%) | 1,889 (7.99%) | 264 |

- **Other registry outcomes.** Denylisted captures were 5.1%–17.0% (Q-31). No `crawl_blocked` outlet appeared, and
  0–55 captures per slice came from out-of-scope rows (Q-32).
- **On A2's own file** the allowlist keeps 12.89%, against A2's 13.1%. The gap to the admitted 7.99% is short pages:
  37% of that slice's English allowlisted pages have under 100 words. 805 of its 1,060 pages of 50–99 words are
  NPR-network audio stories on member stations, canonical on `npr.org`; most of the rest are CBS video and fantasy
  items.

**Retrieved:** 2026-12-01T19:36Z–19:39Z
**Implication for the spec:** Daily volume must be time-weighted (F2). The 100-word floor (D4) is what keeps
duplicated audio teasers out.

### F2 — Reconciled: about 11,800 documents a day and 1.06 M in the window

**Claim:** Weighted by when captures happen, 4.88% of about 241,000 daily captures are admitted: about 11,800
documents a day and 1.06 M over 90 days.
**Status:** PARTIALLY VERIFIED (shares measured; the blend is derived)
**Evidence:**
- **Weights.** The start times and sizes of A1's 513 HEAD-checked files (Oct 18 – Nov 30) give 241,187 captures a
  day. Their shares by band: US night (04–12 UTC) 33.3%, US day (12–22) 48.9%, US evening (22–04) 17.8%.
- **Blend.** 0.333 × 3.31% + 0.489 × 4.81% (capture-weighted mean of the three day slices) + 0.178 × 7.99% = 4.88%,
  giving 11,761 documents a day.
- **Range.**
  - The lowest and highest day slices give 4.35%–5.60%, or 10,500–13,500 a day.
  - The night band rests on 2,511 captures (±0.7 points).
  - November 2026 has the year's lowest file rate (11.4 a day against 19.1 in November 2025, A1 F1). At the high rate
    the top becomes about 22,500 a day, or 2.0 M.
- **Stored documents equal admitted documents.** Copies are kept (D8), and only 2 of 4,787 admitted documents shared
  a `url_key` after canonicalization.
- **Against A1.** A1 labelled as US some domains A2 left out: lifestyle and food (tastingtable.com), leagues
  (nfl.com), music radio (kiss104fm.com) and entertainment (inquisitr.com). They are 0.9%–1.6% of daytime captures
  and 0.3% in the evening. With A1's tail estimate, that is most of the gap between 5.4% and 4.88%.

**Retrieved:** 2026-12-01T19:39Z
**Implication for the spec:** D2 carries **1.06 M documents (range 0.94–2.0 M)** and 11,800 a day, replacing
0.85–3.0 M. C1's hot set fits at the central value (T1 holds to 1.75 M, C1). The top of the range needs C1 open
question 1 only if CC-NEWS returns to last year's volume.

### F3 — Twelve pilot outlets appear; none of the CCBot-blocking ones

**Claim:** 12 of the registry's 119 Episteme-r2 pilot news rows appear across the five slices: 10, 7, 5, 3 and 9 per
slice. None of the 55 pilot government rows and none of the 64 rows marked as blocking CCBot appear.
**Status:** VERIFIED (measured)
**Evidence:**
- **Present:** breitbart.com, cbsnews.com, commondreams.org, fox5dc.com, latimes.com, law360.com, propublica.org,
  scrippsnews.com, spglobal.com, thedailybeast.com, thenation.com and townhall.com.
- **A1's four files alone give 11.** A1 counted 6 against its 136-domain extract.
- **A2's file gives 9 in scope.** A2's 10 included elnuevodia.com, which is now out of scope under Q-32.

**Retrieved:** 2026-12-01T19:39Z
**Implication for the spec:** The coverage page (Q-30) can say so plainly. The registry's `crawl_blocked` rows cost
nothing, as A2 F2 predicted.

### F4 — Unlisted English candidates are many but mostly non-US; call-sign matches are tiny

**Claim:** The candidate ledger takes in a lot, but the outlets an automatic rule could safely add carry almost no
volume.
**Status:** VERIFIED (measured)
**Evidence:**
- **Candidates.** Unlisted domains with a non-foreign TLD and an English declaration in the first 8 KB came to 181–226
  domains per daytime slice and 207 in the evening, or 6%–17% of captures. They are led by Indian and other non-US
  English sites on `.com` (indiatimes.com, hindustantimes.com, livemint.com) and by aggregators (marketbeat.com,
  menafn.com).
- **Call-sign or public-media matches (A2's R6)** were 2–7 domains and 9–44 captures per slice, at most 0.21% of
  captures.

**Retrieved:** 2026-12-01T19:39Z
**Implication for the spec:**
- Auto-admitting R6 would add at most about 4% of volume, so review-only admission loses little (D4).
- The first reviews must mark the recurring non-US domains `rejected`, so the daily report shrinks to new names.
- `marketbeat.com` (Q-31) belongs on the denylist.

### F5 — CPU: about 12 s per file plus 47 ms per allowlisted page, extraction two-thirds of it

**Claim:** The whole adapter path costs about 12 s per 1.07 GB file plus 47 ms per allowlisted page, measured as
process CPU time on an Apple M3 Pro.
**Status:** VERIFIED (measured; not on the VM)
**Evidence:**

| Slice | Bytes | Allowlisted | CPU total | Extract | Access and wire | HTML parse | Metadata | Language | Sketch | Untimed (gzip, record skipping, output) |
|---|---|---|---|---|---|---|---|---|---|---|
| Tue 11-24 | 1.07 GB | 1,193 | 65.4 s | 33.2 | 8.4 | 4.9 | 3.1 | 2.1 | 1.3 | 10.0 |
| Sun 11-29 | 1.07 GB | 882 | 53.8 s | 24.8 | 7.1 | 4.0 | 2.3 | 2.0 | 1.0 | 10.3 |
| Mon 11-30 day | 0.85 GB | 1,127 | 61.5 s | 31.8 | 8.1 | 5.0 | 3.2 | 2.1 | 1.4 | 8.0 |
| Mon 11-30 evening | 1.07 GB | 3,048 | 155.7 s | 101.8 | 18.1 | 10.5 | 7.1 | 3.4 | 2.0 | 10.1 |

- **The model.** A line through the smallest and largest full files (882 and 3,048 allowlisted pages) gives CPU ≈
  12.3 s + 47 ms × allowlisted pages; it predicts the third full file within 5%.
- **The guard** (D5) adds 5.5 ms per page. Pass 2 measured 2.0.0's extraction at 20.1 ms per admitted page.
- **Conditions.** Trafilatura 2.4.0 without metadata; 2.0.0 is about 20% cheaper (F6). The processes ran at nice 5
  under load 38–53, and on the same 150 pages they cost 1.29× what A1 recorded, so these figures are high.
- **Per day** at the current volume: 11.5 files × 12.3 s + about 14,800 allowlisted pages × 47 ms ≈ 840 CPU-s.

**Retrieved:** 2026-12-01T19:19Z–19:41Z
**Implication for the spec:** Assume **1.5×** for an e2-standard-2 vCPU (assumed, range 1–2.5×): about
1,250 CPU-s a day, under 1% of two vCPUs. The VM benchmark (REQ-C3-19) replaces the factor.

### F6 — trafilatura 2.0.0 and 2.4.0 differ on enough pages to need a pin; 2.0.0 is cheaper

**Claim:** The two versions produce identical bodies on 77.7% of a 300-page English sample (short pages included) and
on 89.1% of the 4,787 admitted pages. 2.0.0 costs about 20% less CPU. Both run on Python 3.14.
**Status:** VERIFIED (measured; extraction quality against ground truth not measured)
**Evidence:**
- **Agreement.** The sample was 150 English pages from the Nov 24 file and 150 from the evening file.
  - Word-bag F1 between the versions: mean 0.938, p10 0.61, and one page under 0.5.
  - Mean words were 489 (2.0.0) and 486 (2.4.0).
- **CPU, mean (p50):**

  | Version | Without metadata | With metadata |
  |---|---|---|
  | 2.0.0 | 25.0 ms (16.5) | 37.9 ms |
  | 2.4.0 | 31.0 ms (19.0) | 48.6 ms |

- **Installation.** Both installed and ran under Python 3.14.10 with lxml 6.2.1.
- **Release dates (PyPI):** 2.0.0 on 2024-12-03; 2.4.0, the latest, on 2026-11-23.
- **The gate.** Episteme-r2 pins 2.0.0, and its committed gate result for `default-v1` is mean F1 0.9575 (A3 F19).

**Retrieved:** 2026-12-01T19:10:43Z (PyPI); 2026-12-01T19:30Z (comparison)
**Implication for the spec:** Pin 2.0.0 (D5). An upgrade is a new `extraction_vid` that must pass the gate first. The
benchmark itself is not a permitted download in this row, so 2.4.0's F1 is unmeasured.

### F7 — Metadata, dates, language and length

**Claim:** US pages carry rich head metadata, and Episteme's date sources plus one named-meta rung date 96.8% of
documents.
**Status:** VERIFIED (measured over 4,787 admitted documents)
**Evidence:**

| Field | Coverage | Note |
|---|---|---|
| Title | 100% | JSON-LD `headline` 82.3%, `og:title` 17.7% |
| Description | 96.9% | JSON-LD 54.8%, `og` 42.0%; 4.5% are over 300 characters |
| Authors | 80.6% | |
| Section | 63.4% | C2's filter clears C1's 50% bar |
| Modified time | 80.1% | |
| Published date, Episteme's four sources | 82.7% | JSON-LD 82.0%, `og` 0.6%, microdata 0.1%; a URL-path date adds only 0.06% |
| …plus `parsely-pub-date`, `sailthru.date` | **96.8%** | 675 of 827 undated documents recovered: 671 by named meta, 4 by JSON-LD on a non-Article object. The other 152 (3.2%) fall back to the crawl date. Scripps stations publish only `parsely-pub-date` |
| Zoned datetime | 99.5% | 0.44% naive, with a median lag of 5.2 h against 1.5 h: local US time read as UTC |
| Publication to capture (zoned) | p10 0.3 h, p50 1.5 h, p90 11.2 h | 85 negative, all from one outlet, within 24 h |
| Older than 90 days at capture | 0.25% | |
| Language | detector and declared `lang` agree on 99.5% | 9 detected English but declared otherwise; 14 the reverse |
| Allowlisted English pages under 100 words | 1,353 (22%) | 134 under 50 words |
| Body | mean 4,117 B, p50 2,862, p90 7,432; 655 words | HTML mean 277 KB, never stored |

**Retrieved:** 2026-12-01T19:39Z–19:44Z
**Implication for the spec:**
- D6 adds the named-meta rung.
- Naive times are rare enough to flag rather than fix.
- C1's body constant (4,779 B for full text) stands, but D2 uses 71.1% full text (F10), not 93.3%.

### F8 — Rights at ingest: 12.9% teaser-only before the guard, AI-input denials rare

**Claim:** Before the quality guard, 12.9% of admitted documents are teaser-only and 0.8% are `ai_input = deny`.
**Status:** VERIFIED (measured; the detectors are Episteme's heuristics)
**Evidence:**
- **Wire, 7.8%:** AP 7.5%, UPI 0.3%, AFP 0.02%. Detected by byline (6.9%) or dateline (0.9%). Led by Cox stations,
  breitbart.com and ksl.com.
- **Hard paywall, 2.6%:** JSON-LD on si.com, thedailybeast.com, latimes.com and pymnts.com.
- **Metered, 2.2%:** DOM markers on Future plc sites (tomshardware.com, space.com and others). Probably false
  positives of `tp-modal` and `metered`, as A2 F6 suspected.
- **Registration:** 0.1%.
- **AI-input denials:** `metadata_only` outlets 0.8% (thedailybeast.com); page `noai` 0.
- **Other signals:** `tdm-reservation: 1` on 0.31% (pymnts.com, recorded only); `max-snippet:-1` 18.6%; `nosnippet`
  0; `noarchive` 2.3%; `noindex` 0.04%; `Content-Signal` 0.

**Retrieved:** 2026-12-01T19:39Z
**Implication for the spec:**
- 87.1% of documents keep their body before the guard, and 71.1% after it (F10).
- The Future plc false positives cost body and LLM eligibility on about 2% of documents, which stay searchable (open
  question 4).

### F9 — Canonical links: one in five points across domains, almost all NPR member stations

**Claim:** `rel=canonical` outcomes over 4,787 admitted documents were:

| Outcome | Share |
|---|---|
| Same as the fetched key | 78.1% |
| `syndicates_from` (another domain) | 21.5% |
| Adopted (same domain, different key) | 0.33% |
| Refused as a section root | 0.04% |

**Status:** VERIFIED (measured)
**Evidence:**
- The cross-domain canonicals are NPR network stories on member stations pointing to `npr.org`.
- The canonical key differs from the fetched key in only 0.33% of documents, against 9.5% for the raw strings (A1, C1
  F10): canonicalization absorbs the tracking parameters.

**Retrieved:** 2026-12-01T19:39Z
**Implication for the spec:** `syndicates_from` is a strong syndication hint that D8 uses (×0.85 thresholds). EP-03
lookups by a fetched URL with tracking parameters resolve through `canonicalize()` alone.

### F10 — The dedup ladder needs the quality guard and a cross-outlet MinHash rung; then the review band is 5 pairs

**Claim:** On raw extraction the `dedup@1` seeds link unrelated pages of the same outlet, because some extracted
bodies are navigation menus or templates. With the guard and a cross-outlet MinHash rung, 754 of 771 links are
cross-outlet syndication.
**Status:** VERIFIED (measured)
**Evidence:**
- **Pass 1** (2.4.0, no guard; 4,787 documents in crawl order) gave these rungs:

  | Rung | Links | Same outlet |
  |---|---|---|
  | Exact | 731 | 63 |
  | Simhash | 129 | 92 |
  | MinHash | 615 | 589 |

  - There were 1,328 review pairs, and linked pairs spanned up to 154 h.
  - Spot-checked links shared 70–151 identical lines such as "Watch Now / Menu / Local / National": the site's
    navigation, returned as the body (Scripps video pages).
  - The top review pairs were unrelated stories from one station.
- **Pass 2** (2.0.0 with Episteme's guard: lede agreement ≥ 0.3, link density ≤ 0.3, boilerplate containers ≤ 0.2):
  - 780 documents (16.3%) fail the guard and are not sketched. Of these, 662 are `/video/` pages, and 37 outlets
    (mostly Scripps stations) fail on half or more of their documents.
  - The rungs then gave exact 708 (4 same outlet), Simhash 51 (13), MinHash 93 (81 same outlet: sports
    player-news and station template pages) and 723 review pairs.
- **Pass 3** kept pass 2 and limited rung 3 to cross-outlet pairs:
  - exact 708 (4 same outlet), Simhash 51 (13) and MinHash 12, all cross-outlet;
  - **5 review pairs** (0.12% of sketched documents), each the same story rewritten by two outlets;
  - 16.1% of documents linked, in groups of up to 88 copies (one NPR story);
  - linked pairs crawled within 25.5 h of each other (p50 0.5 h, p99 2.3 h).

**Retrieved:** 2026-12-01T19:44Z–19:52Z
**Implication for the spec:**
- The guard is required (D5), and a guard failure is teaser-only with no body sketch (D8).
- Rung 3 compares only cross-outlet pairs (D8).
- The review band is recorded, not linked: at 0.1% and made of genuine rewrites, a second bar would add a handful of
  links and need tuning data nobody has.
- The 7-day window has ample margin.
- D2 uses **71.1% full text**.

### F11 — Voyage's documented limits and prices

**Claim:**
- **Limits:** a `voyage-4-lite` embedding request takes at most 1,000 texts and 1M tokens. Tier 1 (a payment method
  added) allows 16M tokens and 2,000 requests a minute. 429 is the rate-limit error.
- **Price:** $0.02 per million tokens after 200M free tokens. The Batch API is 33% cheaper, with a 12-hour window,
  and the free tokens do not apply to it.

**Status:** VERIFIED (read)
**Evidence:**
- **https://docs.voyageai.com/reference/embeddings-api:**
  - "The maximum length of the list is 1,000"; "at most 1M for `voyage-4-lite`";
  - `input_type` `query` or `document`;
  - `output_dimension` 256, 512, 1024 or 2048; `output_dtype` `float`, `int8`, `uint8`, `binary` or `ubinary`;
  - `truncation` defaults to true.
- **…/docs/rate-limits:** 16M TPM and 2,000 RPM at Tier 1; HTTP 429; backoff with jitter (max 60 s, 6 attempts);
  batches of 128 in the example.
- **…/docs/pricing:** $0.02 per million and 200 million free tokens "for every account", without saying whether they
  renew; the Batch API's "33% discount" and "12-hour completion window"; "Free token credits do not apply to Batch API
  usage".
- **…/docs/embeddings:** 32,000-token context.
- **…/docs/tokenization:** "an average of 5 characters" per token.
- **…/docs/batch-inference:** up to 100K inputs per batch.

**Retrieved:** 2026-12-01T19:11Z–19:13Z
**Implication for the spec:** D10's batch and pacing values. With the guard, template `t1` averages **305 tokens a
document**, against 696 for whole bodies:

| Volume | Template `t1` | Whole bodies |
|---|---|---|
| Per day | 3.6M tokens | 8.2M tokens |
| Per 30 days | 108M tokens (≈ $2.15 a month once the free tokens are gone) | 245M tokens |
| 1.06 M-document backfill | 324M tokens (≈ $2.50 beyond the 200M free) | 737M tokens (≈ $11) |
| 2.0 M-document backfill | 611M tokens (≈ $8) | 1.39B tokens (≈ $24) |

### F12 — A document costs about 2 ms of database CPU to write and 3–6 ms to embed and publish

**Claim:** On C1's DDL in a 2-CPU container, server CPU per document was:

| Rows | Insert | Embed and publish |
|---|---|---|
| 0–10k | 1.76 ms | 3.2 ms |
| 10–20k | 1.98 ms | 4.6 ms |
| 20–30k | 2.24 ms | 5.65 ms |

The embed-and-publish cost rises with the HNSW graph.
**Status:** VERIFIED (measured with cgroup CPU; random vectors)
**Evidence:**
- **Batches.** Each batch of 250 inserted `documents` (default `tsvector` plus GIN, Simhash blocks, unique
  `url_key_hash`), `document_texts` and `dedup_sketches`. A second transaction inserted `embeddings`
  (`halfvec(1024)` with the binary-code HNSW) and published with the clock.
- **The client was the bottleneck,** so wall times are omitted. The run stopped at 33,000 rows on a bug in the
  benchmark script: Python integers bound as `smallint` overflowed when added.

**Retrieved:** 2026-12-01T19:33Z–19:50Z
**Implication for the spec:** Steady state costs about 2 CPU-minutes a day. Assuming about 12 ms at 1 M documents,
the backfill costs 4–7 CPU-hours on the VM (D13). C2 may bulk-build backfill partitions' indexes instead (C1 D8).

### F13 — The backfill is 1,071 files and 1.15 TB

**Claim:** The 90 days before 2026-12-01T15:04Z listed 1,071 files (11.9 a day) of about 1.15 TB.
**Status:** VERIFIED (counted from listings; 513 sizes measured, the rest at the median 1,072,852,950 B)
**Evidence:**
- A1's listings for 2026-08 to 2026-12 and its HEAD sizes, re-aggregated.
- The file counter resets within a month (crawler restarts), so sequence numbers cannot detect gaps.

**Retrieved:** 2026-12-01T19:27Z
**Implication for the spec:** D11 and D13.

## Decisions

### D1 — Two halves behind C1's port

**Decision:** Everything that knows about WARC files or HTML lives in the CC-NEWS adapter (`adapter_id = 1`).
Everything after an `Observation` exists (C1 D16) is shared, so the Episteme adapter later feeds the same stages
(D14).

| Half | Stage | Input → output | Runs in |
|---|---|---|---|
| **Adapter** | S1 discover (D2) | listings → `ingest_files` rows and `ingest_file` jobs | worker scheduler |
| | S2 stream (D3) | one WARC file in byte-range segments → response records | worker reader thread |
| | S3 pre-filter (D4) | host → registry row; qualifying unlisted hosts → candidate ledger | worker reader thread |
| | S4 extract (D5, D6) | HTML → `Observation` (fields, transient body, signals, origin) | offline extraction child |
| **Pipeline** | P1 identity (D7) | `url_canon/1` → `url_key`, `url_key_hash`, `document_id` (C1 D5) | worker |
| | P2 admit (D4) | outlet, language, length, window, suppression, index axis | worker |
| | P3 rights (D9) | `content_class`, `teaser_reason`, `ai_input` and basis, blurb fields | worker |
| | P4 dedup (D8) | rung, group, election key | worker |
| | P5 write (D12) | `pending` rows, texts, sketches, counters, resume offset: one transaction per batch | worker |
| | P6 embed and publish (D10) | Voyage batch → `embeddings`; `pending → live` with `ingest_seq` (C1 D6–D7) | worker embed slot |

**Alternatives rejected:** an adapter that writes rows itself (two write paths drift and T6 fails).
**Why:** K3, T6, REQ-A3-29, REQ-C1-20.
**Revisit when:** a third source appears; it implements S1–S4 only.

### D2 — The poller: listings only, hourly

**Decision:**
- **Schedule.** `ccnews_list` runs hourly at :20 UTC (uploads land at :05, A1 F2), with natural key
  `ccnews_list:<hour>` (C1 D11).
- **Listings read.** `https://data.commoncrawl.org/crawl-data/CC-NEWS/<YYYY>/<MM>/warc.paths.gz` for the current and
  the previous UTC month. A file started late on a month's last day is listed there hours later (A1 F2). Requests
  are conditional GETs.
- **Untrusted input.** Lines must match `^crawl-data/CC-NEWS/\d{4}/\d{2}/CC-NEWS-\d{14}-\d{5}\.warc\.gz$` in the
  listing's month, or they are counted and ignored; listings over 5 MB are refused.
- **New files.** `INSERT INTO ingest_files … ON CONFLICT (path) DO NOTHING RETURNING` enqueues one `ingest_file` job
  per new path, at priority 10. Sequence numbers reset after crawler restarts (F13), so they are not used for gap
  detection.
- **Politeness.** One token bucket for `data.commoncrawl.org` covers poller and reader: at most 3 requests a second,
  one file stream in steady state, two during the pre-launch backfill. 503 `SlowDown`, 429, 5xx and timeouts back
  off with full jitter (base 2 s, cap 5 min, 8 tries), then the queue retries (REQ-A1-01). A fixed product user agent
  carries a contact URL.
- **Stall alert.** `ccnews_stalled` fires after 6 h without a new path (A1: at most 5.3 h to upload).
- **Freshness.** `freshness.ingested_through` (B1 §4.6) is the last WARC-Date of the newest file that has no
  unfinished listed file before it; it is kept in `instance_state`.

**Alternatives rejected:** faster polling (files appear hourly); probing guessed names (the listing is
authoritative); AWS S3 APIs (they need AWS credentials).

**Why:** A1 F1–F2 and F12, Q-42.
**Revisit when:** the listing layout changes, or the stall alert fires twice in a month.

### D3 — The reader: byte-range segments, never a file on disk

**Decision:**
- **HEAD first.** `HEAD` the file and store `Content-Length` (`size_bytes`) and the `ETag`.
- **Segments.** Each is a `GET` with `Range: bytes=<resume_offset>-` and `If-Range: <etag>`, streamed through
  `warcio.ArchiveIterator`. Every WARC record is its own gzip member, so every record offset is a restart point.
  A1's partial files (exactly 850,000,000 and 120,000,000 bytes) were fetched this way.
- **A 200 instead of a 206** means the object changed: the file is marked `failed: object_changed` and an alert
  fires.
- **Segment end.** A segment ends at the first record boundary after 64 MiB of compressed input or 200 admitted
  documents. The batch commits (D12) with `resume_offset` = segment start + offset + length of the last record. A
  1.07 GB file is about 17 segments.
- **Memory only.** Only the current record is held. Payloads over 16 MiB (Episteme's sidecar cap) are skipped and
  counted. There are no temporary files and no HTML in Postgres (REQ-A1-05).
- **End of file.** A clean EOF or `resume_offset = size_bytes` marks the file `done` and advances
  `source_cursors {month, last_path}` (C1 D16). A corrupt member skips to the next member boundary within 1 MiB, or
  ends the file as `corrupt_tail`.
- **Single-record reads** (`Range: bytes=<offset>-<offset+length−1>`) serve late outlet admission (D4) and put-back
  after a lifted suppression (REQ-B2-17).

**Alternatives rejected:** downloading to disk (against "never store the WARC"); one long request per file (a
crash restarts at byte 0); parallel ranges (Common Crawl answers bursts with 503).

**Why:** A1 F1, F3, F7; REQ-A1-05.
**Revisit when:** TLS setup exceeds 5% of reader time.

### D4 — The outlet filter and new outlets

**Decision:**
- **Pre-filter (S3, before parsing).** The host is matched to a registry row by exact host, then without `www.`,
  then by registrable domain (the Public Suffix List snapshot pinned in the image, never fetched). Each outcome is
  counted per file:

| Outcome | Rule | Action |
|---|---|---|
| `allowlisted` | `in_scope = yes`, not `crawl_blocked` | extracted |
| `denylisted` | `in_scope = no` (Q-31 aggregators and content sites; Q-32 non-English outlets) | skipped |
| `crawl_blocked` | registry evidence that CCBot is disallowed (64 rows) | skipped (B2 D5, registry only under Q-42) |
| `unlisted` | no row | skipped; a candidate-ledger row if the TLD is not a foreign ccTLD and the first 8 KB declare English |

- **Admission (P2).** All of the following must hold; otherwise the document is counted under the first failing
  reason:

| Check | Rule | Measured (F1, F7) |
|---|---|---|
| outlet | `in_scope`, not `crawl_blocked` (re-checked against the current registry version) | — |
| language | `py3langid` on the first 2,000 characters (title plus body under 200 characters) returns `en` | agrees with the declared `lang` on 99.5% |
| length | ≥ 100 words of extracted body, every content class | removes 22% of allowlisted English pages, mostly duplicated NPR audio teasers |
| window | window date (C1 D14) + 90 d > now + 1 h | 0.25% stale |
| suppression | no `remove` suppression on `url_key_hash` or host (C1 D13) | — |
| index axis | no `Content-Signal` `search=no` / `index=no` on the outlet row or page (Episteme's index axis) | 0 outlets |

- **Denylist.** `marketbeat.com` (Q-31) joins the denylist in registry version 2.
- **Candidate ledger and daily report.** `candidate_records` keeps each qualifying unlisted capture's domain, path,
  offset, length and WARC-Date for 14 days. A 06:00 UTC job writes `outlet_candidates`: volumes over 1 and 14 days,
  days seen, locales and `en-US` share, and the R6 match. The admin page lists them by volume and hides `rejected`
  domains; there is no email.
- **Admission rule: review only.** The operator admits with an admin command that writes a registry version with an
  explicit `scope` and `rights_class` (REQ-C1-10). That enqueues single-record re-ingest of the domain's
  `candidate_records`, so its pages arrive up to 14 days late instead of never. R6 matches are pre-ticked.

**Alternatives rejected:**
- *Auto-admitting R6:* it would add at most 0.2% of captures (F4). An unreviewed outlet has no explicit class, and
  Episteme treats an unreviewed classification as deny on every axis (A3 F17).
- *Locale or TLD heuristics:* precision 0.23–0.69 (A1 F6, A2 F3).
- *Robots reads for new outlets:* Q-42.

**Why:** A2 F3 and its rules 1–2, Q-31, Q-32, Q-42, F1, F4.
**Revisit when:** pre-ticked R6 volume exceeds 10% of admitted documents for four weeks.

### D5 — Extraction: trafilatura 2.0.0, guarded, in an offline child

**Decision:**
- **Extractor.** `trafilatura==2.0.0`, hash-locked, with Episteme's immutable `default-v1` (`include_comments=False,
  include_tables=True, favor_precision=False, favor_recall=False`), called as
  `bare_extraction(tree, url, with_metadata=False, …)`. D6's head parser supplies metadata, which saves about a third
  of extraction CPU (F6). `extraction_vid = trafilatura-2.0.0/default-v1`.
- **Gate.** CI ports `sidecar/extraction/benchmark_gate.py` and `gate.json` unchanged: the pinned 181-page
  benchmark, mean body F1 ≥ 0.928, at most 2% of pages under 0.5.
  - Any version or parameter change is a new `extraction_vid`, shipped only with a committed PASS and an A/B on the
    recorded CC-NEWS fixtures.
  - A per-host `prune_xpath` profile, which Episteme's configs allow, is such a change. It is the remedy if one
    outlet's pages keep failing the guard.
  - 2.4.0 (2026-11-23) has no gate result and differs on 11–22% of pages (F6).
  - Stored documents keep their vid and age out.
- **Content-quality guard (required).** A port of `extraction/ContentQualityGuard.scala` runs on every body:
  - lede agreement: the share of the description's character 4-grams found in the body's first 1,000 characters,
    ≥ 0.3;
  - link density: the share of body characters in paragraphs that are a link's whole text, ≤ 0.3;
  - boilerplate: the share copied from comment, related, newsletter, promo, sidebar or share containers, ≤ 0.2.

  It passes when one check passes and none fails. A failure admits the document as `teaser_only` with a new
  `teaser_reason = extraction`: no body stored, and embedded and sketched on title plus description (D8). It fails
  16.3% of documents, 85% of them video pages whose "body" is the site menu (F10).
- **Isolation.** The child is spawned with an empty environment (no database URL, no keys) and installs an audit hook
  like Episteme's sidecar (A3 F19), refusing `socket.connect`, `subprocess`, `os.system`, `os.exec*`, `os.posix_spawn` and
  `ctypes.dlopen`. It runs under `RLIMIT_AS` 1 GiB and 10 CPU-seconds per record, and is recycled every 5,000
  records. It takes `(uri, headers, payload)` and returns an `Observation`. After a crash the batch is re-run record
  by record, and the fatal record is skipped and counted with its offset.

**Alternatives rejected:**
- *Episteme's HTTP sidecar as a sixth container:* its reason (a JVM host) is gone and C1 fixes five services.
- *Extraction in the worker process:* a parser fault would stop the queue, and an exploit would hold the keys.
- *No guard:* navigation menus would enter the index, the embeddings and the dedup groups (F10).

**Why:** A3 F19, REQ-A3-28, F5, F6, F10.
**Revisit when:** an lxml or libxml2 advisory affects HTML parsing (move the child into a sidecar with
`network_mode: none`), a newer version passes the gate, or an outlet's guard failure rate passes 50% on non-video
pages.

### D6 — Metadata and named clocks

**Decision:** Episteme's field precedence (`extraction/MetadataExtractor.scala`) governs, so CC-NEWS and Episteme
copies of an article carry the same values. Read B1 §7's source lists as sets, not orders.

| Field | Sources, first present wins | Rule |
|---|---|---|
| `title` | JSON-LD Article `headline` → `og:title` → `<title>` | ≤ 300 characters; a `<title>` suffix equal to `og:site_name` stripped |
| `authors` | JSON-LD `author[].name` → `article:author` → `meta[name=author]` | names only (REQ-B2-16): values with `@`, `http` or only digits dropped; ≤ 10 × 100 characters |
| `section` | JSON-LD `articleSection` → `article:section` | lowercase slug or null |
| `publisher_description` | JSON-LD `description` → `og:description` → `meta[name=description]` | never from the body (B2 D1); cut to 300 characters at a word; stored while Q-22 keeps display off |
| `blurb_max_chars` | `nosnippet` → 0; `max-snippet:N` → N; `-1` → null | meta robots and `X-Robots-Tag`, most restrictive |
| `published_at` (`metadata`) | JSON-LD `datePublished` → `article:published_time` → `meta[itemprop=datePublished]` → `meta[name=pubdate]` → `meta[name=parsely-pub-date]` → `meta[name=sailthru.date]` | the last two are added here (F7); a value more than 24 h after `crawled_at` is skipped |
| `published_at` (`url`, `crawl`) | a `/YYYY/MM/DD/`, `/YYYY-MM-DD` or `/YYYYMMDD/` path date; else the WARC-Date | `Last-Modified` and text heuristics never (REQ-A3-25) |
| `modified_at` | JSON-LD `dateModified` → `article:modified_time` → `meta[itemprop=dateModified]` | may be null |
| `crawled_at` | the response record's WARC-Date | Common Crawl's clock |
| `first_seen_at` | the earliest `crawled_at` of any capture of the `url_key` | never the ingest time, so a backfilled document gets no fresh window (C1 D14) |
| `indexed_at` | the publishing transaction's `now()` | this service's clock |
| origin | `origin_file_id`, `origin_offset`, record length, WARC-Record-ID | REQ-A1-05, REQ-B2-17 |

- **Time zones.** Zoned values convert to UTC, and date-only values are midnight UTC. A naive date-time is read as
  UTC and flagged `naive` in `rights_signals.published_precision`: 0.44% of documents, typically 4–5 h early (F7).

**Alternatives rejected:** trafilatura's date (`htmldate` mixes in text heuristics, so the basis could not be named);
assuming a US zone for naive times (the registry has no zones).
**Why:** A1 F8, B1 §4.5 and §7, A3 F12, REQ-A1-03, C1 D14, F7.
**Revisit when:** crawl-dated documents exceed 5% (3.2% today) or naive ones exceed 5%.

### D7 — URL canonicalization: `url_canon/1`, ported rule for rule

**Decision:** One pure `canonicalize(raw)` serves the ingest and B1's EP-03 lookup. It is ported from
`pipeline/frontier/UrlCanonicalizer.scala`:

| Rule | Behaviour |
|---|---|
| RFC 3986 | http or https only; lower-case scheme and host; IDN to ASCII; trailing host dot, user info and default port dropped; percent hex upper-cased; unreserved characters decoded; dot segments removed; empty path is `/` |
| Query | the fragment and the tracking deny-list dropped (`fbclid gclid dclid gbraid wbraid msclkid yclid igshid mc_cid mc_eid _ga _gl _hsenc _hsmi mkt_tok ref_src cmpid ocid ncid smid sr_share`, every `utm_*`); other parameters kept in order, unless the host has an `id_params` rule naming those to keep |
| Key and version | `url_key` = the canonical URL without its scheme; `url_key_hash` = SHA-256(`url_key`)[0:16]; version `url_canon/1`, or `url_canon/1+idp.<8 hex>` for a host with an `id_params` rule; stored as `url_canon_vid` |
| Redirects | not applicable: CC-NEWS stores final 200 responses (A1 F3) and nothing is fetched (Q-42) |
| `rel=canonical` | adopted on the same registrable domain unless it is a site or section root; adopted across domains for AMP caches (`ampproject.org`, `bing-amp.com`); otherwise a `syndicates_from` hint (D8), never a merge. `og:url` is not consulted |

- **Registrable domain** comes from `tldextract` with its bundled suffix list and remote updates off. The snapshot is
  recorded in `pipeline_versions`.
- **Tests.** Episteme's `UrlCanonicalizerSpec` cases (about 44) become fixtures.
- **Stored:** `url`, `url_key`, `url_key_hash`, and `fetched_url` (never rewritten).

**Alternatives rejected:** an `og:url` fallback (REQ-A1-04: keys would diverge from Episteme's, and
`rel=canonical` is on 100% of US pages); stripping queries or `www.` (merges distinct articles).

**Why:** A3 F14, REQ-A3-01, F9.
**Revisit when:** distinct `?id=` articles merge on a host (add an `id_params` rule).

### D8 — The dedup ladder (`dedup@1`) and the review band

**Decision:** The ladder of `pipeline/dedup/DedupStage.scala` and `NearDupDecision.scala`, with the seeds of
`ExtractionConfig.scala` as versioned configuration:

| Rung | Test | Outcome |
|---|---|---|
| 0 `url_key` | `url_key_hash` already stored | a recapture: identical or cosmetic (Simhash ≤ 3) changes nothing; material re-extracts, re-embeds and drops the summary (A3 F5) |
| 1 exact | normalized `body_sha256` equal (NFC, whitespace collapsed, lower-cased) | link |
| 2 Simhash | prose Simhash within Hamming 3, ≥ 20 prose shingles each; candidates from C1's four 16-bit block indexes | link |
| 3 MinHash | **pairs from different outlets only**; a shared band (64 hashes, 16 bands of 4, 5-word shingles), ≤ 500 candidates crawled within 7 days. The decision uses exact prose shingle sets: resemblance ≥ 0.70 or containment ≥ 0.80 (containment only with ≥ 20 prose shingles each). Thresholds × 0.85 when one side's `rel=canonical` names the other's `url_key` | link; `review` if the larger measure ≥ 0.50; else `common_source_overlap` or independent |

- **Prose** is the body's 5-word shingles minus those of its quoted spans (double-quoted, 1–600 characters), as in
  `QuoteExtractor`.
- **Wire and paywalled documents** are sketched from the transient body (hashes only, as Episteme's `Sketch`), so
  wire copies link by rungs 1–2. Rung 3 needs both stored bodies, so it skips teaser-only documents, as Episteme's
  stage does.
- **Guard-failed documents** are sketched, and their `body_sha256` taken, over title plus description, so they match
  only identical teasers.
- **Cross-outlet rung 3.** Same-outlet templates (player-news and station pages) fooled MinHash in 81 of 93 pass-2
  links. Syndication is cross-outlet by definition, and an outlet's own repeat is caught by rungs 1–2 (F10).
- **Stars.** A document joins the group of the document it matched; it never becomes a hub. The election key is the
  earliest `published_at`, then `crawled_at`, then `document_id`; C2 applies its incumbent margin. Copies are kept
  (REQ-A1-06, REQ-A3-03).
- **Review band (fold item): recorded, never linked, no second bar.** Rows go to `dedup_review_pairs` (both ids,
  measures, version) for 30 days as D3's calibration sample. Pass 3 found 5 such pairs, all real cross-outlet
  rewrites.
- **Window.** Sketches are kept 7 days (C1 D14); every measured link fell within 25.5 h.

**Alternatives rejected:**
- *A second link bar:* there is no data to set it, and it would add a handful of links.
- *The prior private design input's 0.80 / 0.90:* matching Episteme matters more (A3 F15).
- *A1's unigram-plus-bigram Simhash:* Episteme's prose shingles keep the two systems clustering alike.
- *Episteme's exact MurmurHash MinHash family:* the systems never share a band index. This service uses a fixed-seed
  multiply-shift family with the same shingles, bands and thresholds.

**Why:** A3 F6, F15, REQ-A3-02, C1 D17, F10.
**Revisit when:** D3's near-duplicate golden set exists, or review pairs exceed 1% of documents.

### D9 — Rights, opt-outs and content class (Q-33, Q-34, Q-35, Q-42)

**Decision:** P3 resolves each document from its outlet row and its page, most restrictive first, and stores every
raw signal with its channel and observation time in `rights_signals` (REQ-B2-07, REQ-A2-09).

| Signal | Effect | Ruling |
|---|---|---|
| Outlet `rights_class = metadata_only` | `ai_input = deny`, basis `outlet` | A2, C1 D7 |
| Outlet `crawl_blocked` | not ingested; stored documents stay listable, `ai_input = deny` | B2 D5, registry only |
| Page `noai` (meta robots, a named-bot meta or `X-Robots-Tag`) | `ai_input = deny`, basis `page_signal` | Q-34 |
| Page or header `Content-Signal` with `ai-input`, `ai-use`, `ai`, `genai` or `inference` = no | `ai_input = deny`, basis `page_signal` | Q-34 (Episteme's AI-input keys) |
| `Content-Signal` `search=no` or `index=no` | not ingested | Episteme's index axis |
| TDMRep `tdm-reservation: 1`; `ai-train=no`; `use=reference` or `use=immediate`; `noimageai`, `noindex`, `noarchive`; AI-crawler robots groups; `LLM-Policy` | recorded only | Q-34 |
| `nosnippet`, `max-snippet:N` | `blurb_max_chars` | Q-22 guard |
| Wire: JSON-LD `sourceOrganization`, `provider` or `copyrightHolder`, a byline, a `PLACE (AGENCY) —` dateline or AP's footer, for Episteme's 14 agencies (`extraction/AccessRouting.scala`) | `teaser_only`, reason `wire` | Q-33 |
| JSON-LD `isAccessibleForFree: false` or a paywalled `hasPart`, else Episteme's DOM markers | `teaser_only`, reason `paywall`, `metered` or `registration` | Q-33 |
| Quality guard fails (D5) | `teaser_only`, reason `extraction` | F10 |
| `remove`, `ai_off` or `blurb_off` suppression | not ingested; `ai_input = deny`; `blurb_allowed = false` | C1 D13 |

- **Teaser-only documents** get no `document_texts` row. The transient body serves only the sketches and
  `word_count`. They are embedded on title plus description (Q-33, Q-35) and never reach Claude, because C1's
  `llm_eligible_documents` requires `fulltext`.
- **Every admitted document is embedded,** whatever its `ai_input` (Q-35).
- **No robots or `tdmrep.json` reads (Q-42).** A2's registry as read on 2026-12-01 governs, including the 82
  unreachable hosts (C1 open question 2: confirmed). It changes only by a registry version or a publisher request. A
  CC-NEWS capture itself shows CCBot was allowed at fetch time (A1 F3).
- **Superseded** (REQ-C3-23): REQ-B2-08 and REQ-A2-06 (Q-42); REQ-B2-11 (Q-35); the TDMRep and `use=` denials of
  REQ-B2-09 and REQ-A1-07 (Q-34); `use=immediate` in REQ-B2-12. REQ-A2-07 and REQ-B2-13 apply from registry evidence
  only.

**Alternatives rejected:**
- *B2 D4's stricter mapping:* overridden by Q-34 and Q-35.
- *Failing closed on never-read hosts:* impossible under Q-42.
- *Honouring `noindex`:* Episteme does not read it, and it appears on 0.04% of pages.

**Why:** Q-33 to Q-35, Q-42; A2 F4–F6; B2 D5–D7; C1 D7, D13; F8.
**Revisit when:** the Episteme adapter delivers rights blocks (most restrictive of both, REQ-B2-41).

### D10 — Embedding batches on Voyage

**Decision:**
- **Opt-out gate.** The embed slot refuses to run until the operator sets `policy_config.voyage_training_opt_out_at`
  (Q-41, REQ-B2-26). Until then documents stay `pending`, and C1 D7's 6-hour sweep publishes them lexical-only. Tests
  use a fake client.
- **Template `t1`** (C2 may replace it as part of the space identity, C1 D10):
  - full text: `title`, `publisher_description`, then the body cut at a word after 2,000 characters;
  - teaser-only: `title` and `publisher_description`.

  Fields are joined by blank lines. Requests set `model = voyage-4-lite`, `input_type = document` and
  `truncation = true`; C2 sets the dimension and type.
- **Batches.** At most 128 documents and 100k estimated tokens (characters ÷ 5) per request, well inside the
  documented 1,000 texts and 1M tokens. Each batch is one job, `embed:<first document_id>`, over `pending`
  documents in `first_seen_at` order.
- **Pacing.** Tier 1 (the payment method the opt-out needs) allows 16M TPM and 2,000 RPM. The worker uses at most
  4M TPM and 200 RPM, leaving room for queries and reranking.
- **Retries.**
  - 429, 5xx and 30 s timeouts back off with full jitter: 1 s base, 60 s cap, 6 tries. The queue then retries.
  - A 400 bisects the batch to isolate the document, which is marked `embed_failed` and left to the lexical-only
    sweep.
- **Writes.** `ON CONFLICT (document_id, space_id, window_week) DO NOTHING` with `input_tokens` from the reported
  usage, then a publish that takes the clock first (C1 D6). A crash re-pays for at most one batch.
- **Money.**
  - Each batch writes a `spend_calls` row (C1 D12).
  - `voyage_free_tokens_remaining` starts at 200M and counts down by reported usage; cost accrues at $0.02 per
    million only after that. The design assumes the allowance is one-time.
  - Before each batch the worker checks `voyage_month` and `variable_month`. When over budget it stops embedding and
    alerts; documents go lexical-only.

**Alternatives rejected:**
- *The Batch API:* free tokens do not apply to it, its 12-hour window delays freshness, it is a second code path,
  and it saves about $1 once.
- *Whole bodies:* 696 tokens a document against 305 (F11).
- *1,000-document requests:* a larger retry blast radius and multi-MB responses.

**Why:** Q-35, Q-41, B2 F9 and D9, F11.
**Revisit when:** C2 fixes the template or the dimension, Voyage changes its limits, or embedding exceeds 10% of the
variable budget.

### D11 — The 90-day backfill

**Decision:**
- **Scope.** Every listed file whose name time falls in the last 90 days at start: 1,071 files, about 1.15 TB (F13).
  Documents already out of the window are skipped before extraction when the head's date shows it.
- **Order.** Newest file first, at priority 100 against the live poller's 10, so recent weeks become searchable
  first. Ids (C1 D5), `first_seen_at` (D6) and group elections (D8) do not depend on order.
- **Concurrency.** Before launch: two streams and two extraction processes. Afterwards, C1 D3's one and one.
- **Embedding.** About 324M tokens at 1.06 M documents, the first 200M free: about $2.50 once, or $8 at 2.0 M.
- **Duration.** About 21 h on the VM, CPU-bound (D13).
- **Done when** every backfill file is `done` or `skipped` and nothing is `pending`. The runbook (D1) then opens the
  launch gate.
- **Recovery.** A restore whose corpus is behind (C1 D15) re-runs the job from the restored cursors with identical
  results.

**Alternatives rejected:** oldest first (useless until the end); a growing 30-day launch window (two window code
paths).

**Why:** K3, A1 F1, D13.
**Revisit when:** the backfill exceeds 72 h on the VM. Then resize to e2-standard-4 for the backfill only (D1 prices
it).

### D12 — Idempotency and restart

**Decision:** Every effect is keyed, and every batch commits with its resume point.

| Failure | Behaviour |
|---|---|
| Worker killed mid-segment | lease expires; the job is reclaimed with `generation + 1` and resumes at the committed `resume_offset` (at most 64 MiB re-read) |
| Stale worker commits | its fence `UPDATE jobs … WHERE generation = $g` touches 0 rows and it rolls back (C1 D11) |
| A record seen twice (replay, restore) | the same `document_id` (C1 D5); `ON CONFLICT (url_key_hash) DO NOTHING`; real recaptures go to rung 0 |
| A listing read twice | unique `ingest_files.path`, and the job natural key is the path |
| Child crash or hang | the batch is re-run record by record; the poison record is skipped with its offset |
| Voyage down or over budget | documents stay `pending` and are published lexical-only after 6 h; a late vector bumps `ingest_seq` (C1 D7) |
| Database restored | the restore gate (C1 D15); ingest resumes from the restored cursors with the same ids; seen-sets stop re-delivery |
| Object changed | `If-Range` returns 200; `failed: object_changed`; alert |

- **The batch transaction (P5):** fence; insert documents, texts, sketches, review pairs and group changes; add the
  counters; set `resume_offset`; commit.
- **Per-file counters** (REQ-A1-10) in `ingest_files.counters`: captures, allowlisted, denylisted, crawl_blocked,
  unlisted, candidate, parse_fail, extract_error, payload_too_large, not_english, too_short, stale, suppressed,
  index_no, guard_fail, admitted, teaser-only by reason, `ai_input` deny by basis, rungs, review pairs, and CPU by
  stage.

**Why:** A3 F8, REQ-A3-17, C1 D5–D7, D11, D15.
**Revisit when:** never: this is what the tests pin.

### D13 — Throughput and budget on 2 vCPUs

**Decision:**

| Work | Per day (steady) | 90-day backfill | Evidence |
|---|---|---|---|
| Download | ≈ 12.3 GB | ≈ 1.15 TB | A1 F1, F13 |
| Adapter CPU (stream, filter, extract, guard, sketch) | ≈ 1,300 CPU-s (21 min) | ≈ 31 CPU-h | F5 × 1.5 (assumed) |
| Database CPU (insert with GIN, publish with HNSW) | ≈ 2–3 CPU-min | ≈ 4–7 CPU-h | F12 × 1.5; HNSW growth assumed |
| Voyage tokens (`t1`) | ≈ 3.6M | ≈ 324M (611M at 2.0 M documents) | F11 |

- **Steady state** uses under 1% of the VM, so C1 D3's slots stand.
- **Backfill.** With about 1.8 usable vCPUs it takes **about 21 h** (14–34 h over the factor range). The download then
  needs a sustained 16 MB/s, which is assumed for a GCP VM over HTTPS; D1 measures it.
- **On the VM.** The M0 deploy runs the recorded-fixture benchmark (REQ-C3-19), and D2 replaces the factor with its
  result.

**Why:** F5, F12, F13.
**Revisit when:** the VM measurement differs from the assumption by more than 2×.

### D14 — The Episteme adapter enters at P1

**Decision:** Once E-2 exists (C1 D16), Episteme `Observation`s skip S1–S4. Only these stages change:

| Stage | Difference |
|---|---|
| P1 | re-canonicalized unless `urlCanonVersion = url_canon/1`; Episteme's `document_id` kept, and a matching CC-NEWS id becomes an alias |
| P2 | outlet by `episteme_source_id` (E-4); the language and length checks are unchanged |
| P3 | Episteme's rights block is combined with the page signals, most restrictive (REQ-B2-41); no `bodyRef` or non-free `access` → teaser-only (`adapter`) |
| P4 | a supplied `simhash64` is recorded, not trusted; sketches are recomputed from the delivered body; the guard still runs |
| Tombstones | `remove` suppressions with Episteme's stated basis |

**Why:** T6, C1 D16, REQ-A3-29, REQ-B2-41.
**Revisit when:** E-2's contract is published.

## Fold items settled

| Fold item | Resolution |
|---|---|
| Corpus size: A1's 5.4% against A2's 13.1%, and pilot presence | The admitted share is 3.3%–8.0% by hour; the blend is 4.88%, giving ≈ 11,800 a day and 1.06 M in 90 days (0.94–2.0 M). 12 pilot outlets appear (F1–F3). |
| Dedup review band | Recorded for 30 days, never linked, no second bar. The guard and the cross-outlet rung 3 remove the false links (D8, F10). |
| New outlets | Review only: a daily report, a 14-day ledger, and late re-ingest on admission. R6 carries ≤ 0.2% of captures (D4, F4). |
| An explicit rights class for every outlet | The registry's class, including the 82 unreachable hosts. Nothing is auto-admitted (D4, D9). |
| trafilatura version | 2.0.0 behind Episteme's gate (D5, F6). |
| CPU on the VM class | 12 s per file plus 47 ms per page on an M3 Pro (F5); 1.5× assumed until REQ-C3-19 measures it. |
| C1 open question 2 | Confirmed: the registry governs; REQ-B2-08 and REQ-A2-06 are void under Q-42 (D9). |

## Open questions

1. **(operator)** New outlets enter only when the operator reviews the daily candidate report (D4). Will the operator
   review it about weekly, or should the registry stay frozen at A2's 426 in-scope rows until the Episteme adapter
   arrives? The frozen option drops the report and the candidate ledger from M4. The registry reviewed this way
   misses about 1% of captures that A1 counted as US (F2).
2. C2 owns the embedding input. Template `t1` (D10) is a cost-driven default, at 305 tokens a document against 696
   for whole bodies. C2 may change it as part of the space identity.
3. C1's schema needs these additions:
   - `ingest_files.resume_offset` and `etag`, and a record length beside `origin_offset`;
   - a `teaser_reason` value `extraction`;
   - the tables `candidate_records`, `outlet_candidates` and `dedup_review_pairs`;
   - the `policy_config` keys `voyage_training_opt_out_at` and `voyage_free_tokens_remaining`.

   The synthesis folds them into migration 0001.
4. Episteme's DOM paywall markers flag Future plc sites as metered (2.2% of documents, F8). Should a per-host
   exception list be a new access-rules version here, and should it also go to Episteme?
5. The benchmark gate for 2.4.0 has not been run, because the benchmark was not a permitted download in this row.
   The build's CI runs it.
6. The VM CPU factor (assumed 1.5×) and the 16 MB/s backfill download rate are unmeasured until the M0 deploy
   (REQ-C3-19, D1).
7. Is Voyage's 200M free allowance one-time or renewing? The pricing page does not say, and D10 assumes one-time.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-C3-01 | MUST | M0 | Ingest splits at C1's port: adapter stages S1–S4, pipeline stages P1–P6 that take only `Observation`s (D1). | REQ-C1-20's suite runs P1–P6 on a recorded WARC and on a fake change feed; no pipeline module imports warcio or lxml. |
| REQ-C3-02 | MUST | M0 | The poller follows D2 (hourly, two months, validated lines, unique insert, conditional GET, ≤ 3 requests a second, backoff). | Recorded listings across a month boundary plus an injected 503 enqueue each file once; a bad line is counted. |
| REQ-C3-03 | MUST | M0 | The reader follows D3 (`Range` plus `If-Range` segments, resume offset per batch, 200 instead of 206 fails the file, 16 MiB cap, nothing on disk). | A fixture server: kill after segment 2, resume, identical rows; a changed ETag fails; no temporary file appears. |
| REQ-C3-04 | MUST | M0 | The registry pre-filter (host, `www.`, pinned-suffix-list domain) runs before parsing and counts each outcome. | Extractor calls equal the allowlisted count on a mixed fixture. |
| REQ-C3-05 | MUST | M0 | Admission follows D4; each rejection is counted under its first failing reason. | One fixture per reason. |
| REQ-C3-06 | SHOULD | M4 | The candidate ledger (14 days), the daily report, the admin admit command (registry version with an explicit class) and late single-record re-ingest; rejected domains hidden. | A fixture domain is reported, admitted and back-filled by ranged reads; a rejected one disappears. |
| REQ-C3-07 | MUST | M0 | `trafilatura==2.0.0` with `default-v1`, hash-locked; `extraction_vid` per document; Episteme's benchmark gate in CI for every vid in use. | A committed gate result per vid; a version change without a new vid fails. |
| REQ-C3-08 | MUST | M0 | The content-quality guard (D5) on every body; a failure gives `teaser_only` with reason `extraction`. | A recorded menu-only video page fails and stores no body; an article passes. |
| REQ-C3-09 | MUST | M0 | The extraction child runs as D5 says: spawned with an empty environment, under the audit hook, with memory and CPU limits and recycling; a poison record is skipped with its offset. | `socket.connect` in the child is refused; a looping fixture is killed and counted; the environment holds no secret. |
| REQ-C3-10 | MUST | M0 | Metadata and named clocks follow D6, including the named-meta date rung and `first_seen_at` from the first capture. | Fixtures for each date source, naive, date-only, future-dated, URL and crawl cases; a backfilled fixture keeps its WARC-Date. |
| REQ-C3-11 | MUST | M0 | `url_canon/1` per D7, as one function for both the ingest and EP-03. | Episteme's ported `UrlCanonicalizerSpec` cases match; EP-03 resolves a tracking-parameter URL. |
| REQ-C3-12 | MUST | M0 | The dedup ladder per D8: `dedup@1` seeds as configuration, rung 3 cross-outlet only, stars and the election key, teaser and guard rules, review pairs recorded and never linked. | An AP story on three stations forms one group; menu pages and one outlet's template pages do not link; a quote-sharing pair does not link; a review pair writes a row. |
| REQ-C3-13 | MUST | M0 | Rights per D9's table, raw signals stored with channel and time, no publisher fetch. | Table-driven fixtures (TDMRep → allow and recorded; `noai` → deny; `search=no` → not ingested); an egress test allows only Common Crawl and C1's services. |
| REQ-C3-14 | MUST | M0 | Teaser-only documents have no text row and are embedded on title plus description. | An AP-dateline fixture's body canary never reaches the fake Voyage client. |
| REQ-C3-15 | MUST | M1 | Embedding per D10: blocked until the opt-out is recorded, versioned template, batch limits, pacing, retries, 400 bisection, idempotent writes, spend rows, free-token counter, budget stop. | Fake-client tests for each behaviour. |
| REQ-C3-16 | MUST | M0 | Each batch commits in one fenced transaction with rows, counters and resume offset (D12). | A killed-and-resumed run equals an uninterrupted one in rows, ids and counters. |
| REQ-C3-17 | MUST | M0 | D12's per-file counters are stored and exported as metrics. | A metrics test after a fixture run. |
| REQ-C3-18 | MUST | M4 | The backfill per D11, with progress reporting; the launch gate waits for it. | A three-file recorded backfill gives the same rows forwards and backwards. |
| REQ-C3-19 | MUST | M4 | A fixture benchmark prints CPU per file and per page on the deployed VM; D2 takes its output. | The runbook records the VM's numbers. |
| REQ-C3-20 | SHOULD | M1 | `freshness.ingested_through` and the 6-hour `ccnews_stalled` alert (D2). | Clock fixtures. |
| REQ-C3-21 | SHOULD | spec | Registry version 2 adds `marketbeat.com` to the denylist (Q-31). | The row exists. |
| REQ-C3-22 | MUST | spec | D2 uses: 11,800 documents a day; 1.06 M (0.94–2.0 M); 71.1% full text; 305 tokens a document; 12 s per file plus 47 ms per allowlisted page × 1.5 (assumed). | `assumptions.csv` rows cite 08_C3 with their evidence classes. |
| REQ-C3-23 | MUST | spec | The synthesis records the dispositions of D9 for REQ-B2-08, -09, -11, -12, -13, REQ-A2-06, -07 and REQ-A1-07, and drops REQ-A1-04's `og:url` fallback. | The requirement index shows them. |
| REQ-C3-24 | SHOULD | M1 | Single-record reads serve put-back (REQ-B2-17) and late admission. | A lift-and-re-ingest fixture. |

## Register deltas

- **Glossary:**
  - *segment:* a ranged read ending at a record boundary;
  - *candidate ledger:* unlisted English captures kept 14 days for late admission;
  - *content-quality guard:* Episteme's three-check test that a body is the article;
  - *template `t1`:* the embedding input;
  - *review band:* near-duplicate measures between 0.50 and the link thresholds;
  - *admitted share:* admitted documents ÷ captures.
- **Sources:** docs.voyageai.com (embeddings-api, rate-limits, pricing, embeddings, tokenization, batch-inference);
  pypi.org/pypi/trafilatura/json; the Episteme-r2 files under Inputs.
- **Risks:**
  - *R-C3-1:* a trafilatura change alters 11–22% of bodies (F6); the gate and the vid contain it.
  - *R-C3-2:* heuristic paywall markers take bodies from about 2% of documents (F8).
  - *R-C3-3:* the VM CPU factor is assumed.
  - *R-C3-4:* Common Crawl throttling or a layout change stalls ingest; the stall alert catches it.
  - *R-C3-5:* without operator review the outlet set never grows.
  - *R-C3-6:* the guard is the only defence against menu text in the index and the groups.
