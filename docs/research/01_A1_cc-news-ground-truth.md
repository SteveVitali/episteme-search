# 01_A1 — CC-NEWS ground truth

**Stream:** A
**Ledger rows covered:** A1
**Researched:** 2026-12-01
**Author:** row worker (A1)
**Depends on notes:** none
**Confidence overall:** medium. The volumes, timings, extraction and metadata numbers are measured on 3.1 GB of
real November 2026 CC-NEWS data and are solid. The US share is the weakest number: it rests on hand-labelled
domains and four time slices, and it moves by about ±30% with time of day and month.

## Summary for the capacity worksheet (D2)

CC-NEWS currently delivers about **240,000 HTML captures a day** (11.5 files of about 1.07 GB, roughly 21,100
captures each). Of these, **86%** extract to an article of 100 words or more, and **31%** of those articles are
English. Only about **5.4%** of captures come from US outlets (range 4.5–7.8%). That is **about 13,000 US-outlet
articles a day, or about 11,500 after syndication duplicates are collapsed**. Over a 90-day window this is
**about 1.0 million documents** (planning range 0.85–2.5 million). Extracted text averages **4.7 KB** per
US-outlet article (about 2.0 KB gzip-compressed). Articles reach a public CC-NEWS file a median of **about 3 hours**
after the publisher's timestamp, and 95% arrive within 24 hours. AI-use opt-out signals are almost absent from the
HTML and HTTP headers. The real opt-out is upstream: publishers that block CCBot in robots.txt are missing from
CC-NEWS entirely, and that covers many large US outlets.

| Quantity (for `assumptions.csv`) | Central | Range | Unit | Evidence class | Finding |
|---|---|---|---|---|---|
| CC-NEWS files per day (Oct 18 – Nov 30, 2026) | 11.5 | 8–15 (weekday 12.5, weekend 9.1) | files/day | measured | F1 |
| CC-NEWS files per day, last 12 months (monthly mean) | 11.4 | 11.4 (Nov 2026) – 19.1 (Nov 2025) | files/day | measured | F1 |
| CC-NEWS compressed bytes per day | 12.3 | 8.6–16.1 | GB/day | measured | F1 |
| Captures (response records) per full file | 21,130 | 21,062–21,199 | records/file | measured | F3 |
| Captures per day | 242,000 | 170,000–400,000 | records/day | derived (F1 × F3) | F3 |
| Compressed WARC bytes per capture | 50.7 | — | KB | measured | F3 |
| Share of captures that are HTML with HTTP 200 | 99.9 | — | % | measured | F3 |
| Share of HTML that extracts to ≥ 100 words | 86.0 | 84–87 per file | % | measured | F4 |
| English share of articles | 30.9 | 28.0–33.3 per file | % | measured | F5 |
| US-outlet share of all captures | 5.4 | 4.5 (US night) – 7.8 (US daytime) | % | measured + derived | F6 |
| US aggregator share of captures (newsbreak, us.headtopics, marketbeat), if A2 admits them | +1.3 | 0–4.3 | % | measured | F6 |
| US-outlet articles per day, before dedup | 13,000 | 10,900–18,900 | docs/day | derived | F6 |
| Exact and near duplicates among US-outlet articles | 12 | ≥ 12 (lower bound) | % | measured | F10 |
| Unique US-outlet articles per day | 11,500 | 9,600–16,600 at the current file rate; up to 27,700 at the Nov 2025 rate | docs/day | derived | F6, F10 |
| 90-day US-outlet corpus | 1.0 M | 0.85–2.5 M | docs | derived | F6 |
| Extracted text per US-outlet article (UTF-8) | 4,673 mean / 3,167 p50 / 8,354 p90 | — | bytes | measured | F7 |
| Same, gzip level 6 | 1,968 | — | bytes | measured | F7 |
| Words per US-outlet article | 768 mean / 550 p50 / 1,400 p90 | — | words | measured | F7 |
| Raw HTML per US-outlet capture (never stored) | 332 mean / 212 p50 | — | KB | measured | F7 |
| Metadata row per article (title, URLs, outlet, author, dates, description, hashes) | 600 | 400–1,000 | bytes | assumed | F7 |
| Publication → capture lag, US outlets | 1.3 p50 / 16.5 p90 | 94.7% ≤ 24 h | hours | measured | F2 |
| Capture → public file lag | 1.0–1.5 p50 | 0.2–2.6 max | hours | measured | F2 |
| Trafilatura CPU per HTML document | 32 mean / 21 p50 / 163 p99 | — | ms (dev laptop, not the VM) | measured | F4 |
| Bare warcio pass over one 1.07 GB file | 6.6 | — | CPU-seconds (dev laptop) | measured | F4 |

Sample: four files and 3.1 GB of compressed WARC. Two were full files: 2026-11-24 16:15 UTC (Tuesday) and
2026-11-29 16:29 UTC (Sunday). The other two were range-truncated: the first 850 MB of the 2026-11-30 17:53 UTC
file (Monday) and the first 120 MB of the 2026-11-30 06:36 UTC file (US night). Together they hold 60,997
response records and 52,203 articles of 100 words or more. Listings cover September 2026 to 2026-12-01, plus
spot months back to November 2025. HEAD requests went to all 513 files from 2026-10-18 to 2026-12-01. No paid
API calls were made (cost $0). The method is in the appendix.

## Findings

### F1 — Volume: about 11.5 fixed-size files a day, and the rate swings by up to 1.7× month to month

**Claim:** CC-NEWS publishes about 11.5 WARC files a day (12.3 GB). Each file rolls over at about 1.07 GB, so the
number of files, not their size, carries the volume. Over the past year the daily rate has ranged from 11.4 to
19.1 files.
**Status:** VERIFIED
**Evidence:** Listings `https://data.commoncrawl.org/crawl-data/CC-NEWS/<YYYY>/<MM>/warc.paths.gz` were read for
2025-11, 2026-03, 2026-06, 2026-08, 2026-09, 2026-10, 2026-11 and 2026-12. A HEAD request went to each of the 513
files dated 2026-10-18 to 2026-12-01 (Content-Length and Last-Modified). Results:
- **Files per day** over the 44 complete days, Oct 18 – Nov 30: mean 11.48, min 8, max 15. Weekdays average
  12.48 and weekends 9.08. Bytes per day average 12.27 GB (8.58–16.09).
- **File size:** median 1,072,852,950 bytes. Five short files (134–983 MB) fall where the file counter resets,
  which looks like a crawler restart.
- **Files per month:** Nov 2025 574 (19.1/day), Mar 2026 394, Jun 2026 359, Aug 2026 490, Sep 2026 374,
  Oct 2026 369, Nov 2026 341 (11.4/day).
- **Rate by time of day:** files are slowest to fill at 22:00–04:00 UTC (2.6–3.4 h each) and fastest at
  09:00–17:00 UTC (1.5–1.8 h each).

Note the request rate: un-paced requests for the listings returned HTTP 503 "SlowDown". Pacing at about 3
requests a second with backoff worked.
**Retrieved:** 2026-12-01T17:27:09Z (listings), 2026-12-01T17:27Z–17:31Z (HEADs), 2026-12-01T17:31Z (older listings)
**Implication for the spec:** Size ingest for about 12 GB a day of download (about 370 GB a month, all inbound to
GCP), with headroom for 19 files a day. The poller should work from listings, treat files as immutable and of
variable count, and back off on 503.

### F2 — Lag: an article is usually in a public file about 3 hours after the publisher's timestamp

**Claim:** For US-outlet articles, the median time from publication to capture is 1.3 hours (p90 16.5 hours; 94.7%
within 24 hours). Capture to public file adds a median of 1.0–1.5 hours (at most 2.6 hours). Files are uploaded by
an hourly job at about :05 past the hour.
**Status:** VERIFIED (measured)
**Evidence:**
- **Publication → capture.** Measured as WARC-Date minus the page's own timestamp (`article:published_time` or
  an equivalent meta tag with a time zone) on 1,785 US-outlet articles: p10 0.3 h, p25 0.7 h, p50 1.3 h,
  p75 2.6 h, p90 16.5 h; none over 7 days. Across all 25,739 such articles in every language the p50 is 1.4 h
  and the p90 12.6 h, but 5.3% are more than 7 days old (see F9).
- **Capture → public file.** Each sampled file's Last-Modified minus the WARC-Date of its records: p50 0.98 h
  (2026-11-24), 1.39 h (2026-11-29) and 1.53 h (2026-11-30).
- **Upload cadence.** All 513 Last-Modified values are at hh:05. The lag from the timestamp in a file's name (its
  first record) to its upload is p50 2.5 h and at most 5.3 h, across 513 files.
- **Listing freshness.** The December listing fetched at 17:27Z already included a file uploaded at 17:05Z. That
  is one observation of under 22 minutes.
**Retrieved:** 2026-12-01T17:27Z–18:00Z
**Implication for the spec:** Polling the current month's listing every 30–60 minutes is enough. Freshness of
about 3 hours (median) to about 1 day (p95) is the most CC-NEWS can offer, and the product copy and the Monitors
contract should say so. The newest month's listing must be read across a month boundary: files from early on
2026-12-01 sit under `2026/12/`.

### F3 — Records: one request and one response per URL, all HTTP 200 HTML, and no URL is captured twice

**Claim:** Each file holds about 21,100 request/response pairs. Every response is HTTP 200 and 99.9% are HTML. No
URL recurred across the four sampled files, so CC-NEWS does not recrawl articles to pick up updates.
**Status:** VERIFIED
**Evidence:**
- **Record counts:** 21,199 and 21,062 responses in the two full files, plus a warcinfo record (and once a
  resource record).
- **Status and type:** 58,486 of 58,486 responses were status 200; 58,440 were HTML, and the rest were XML,
  Markdown, JSON or had no type.
- **No recrawl:** zero fetched URLs were shared between any pair of the four files, and at most 21 extracted texts
  were.
- **Crawler policy:** the warcinfo record says `description: Crawl of selected news sites`,
  `software: StormCrawler 3.7.0` and `robots: checked by crawler-commons 1.6`.
- **Bytes per capture:** 1,073,934,355 compressed bytes / 21,199 captures = 50.7 KB. Uncompressed HTTP payload
  averages 256 KB (median 193 KB).
**Retrieved:** 2026-12-01T17:31Z–18:03Z
**Implication for the spec:** The ingest can skip status and content-type branching beyond a guard. Corrections and
updates will not arrive through CC-NEWS, so a stored document is final unless the Episteme adapter later supplies
versions. "Freshness" means new documents only.

### F4 — Extraction: trafilatura succeeds on 99.5% of pages, 86% give an article of 100+ words, and it is cheap

**Claim:** Trafilatura 2.4.0 returns text for 99.5% of HTML captures; 86.0% yield 100 words or more. It costs a mean
of 32 ms of CPU per page on a development laptop. Reading a whole file with warcio costs 6.6 CPU-seconds.
**Status:** VERIFIED (measured; CPU times are from an Apple-silicon laptop, not the target VM)
**Evidence:**
- **Success rate:** `trafilatura.bare_extraction(html, url, with_metadata=True)` ran on all 58,440 HTML
  responses. Text came back for 58,149 (99.5%), with no exceptions. 50,251 pages (86.0%) gave 100 words or more.
- **Length:** words per extracted page, mean 473, p10 73, p50 354, p90 987.
- **CPU:** process time per page, mean 32.1 ms, p50 21.1, p90 63.1, p99 163.1.
- **Bare read:** a warcio pass reading every response payload of the 2026-11-24 file (5.43 GB uncompressed) took
  6.6 CPU-seconds.
**Retrieved:** 2026-12-01T17:31Z–18:05Z
**Implication for the spec:** Filter by URL and domain before parsing. Only about 7% of captures (the US candidates)
then need HTML parsing, which is roughly 17,000 pages a day × 32 ms, or about 9 CPU-minutes a day before any VM
slowdown factor. Full-day ingest fits easily on 2 vCPUs, and a 90-day backfill (about 1,000 files) is a matter of
hours of CPU; the download, not the parsing, is the bottleneck. C3 should re-measure on the VM class.

### F5 — Language: under a third of articles are English

**Claim:** 30.9% of articles are English by py3langid. Spanish (12.6%), Russian (12.4%), Italian, German and Turkish
follow.
**Status:** VERIFIED (measured)
**Evidence:** py3langid ran on the first 2,000 characters of the extracted text (or title plus text when the text
was under 200 characters). Of 50,251 articles, 15,507 were English; the per-file share was 28.0%–33.3%. The
English set is concentrated: 728 registrable domains, with the top 10 carrying 41.5% of English articles.
**Retrieved:** 2026-12-01T18:01Z
**Implication for the spec:** A language check is cheap, but the domain filter does most of the work. The language
detector is a backstop for multilingual outlets.

### F6 — US share: about 5% of captures come from US outlets, and simple metadata rules are not enough

**Claim:** Hand-labelled US outlets, plus a corrected estimate for the unlabelled long tail, make up 5.3%–7.8% of
captures in US-daytime files and 4.5% in a US-night slice; 5.4% is taken as the daily central value. The proposed
first-cut metadata rule has precision 0.69 and recall 0.82, which is not good enough to define the corpus.
**Status:** PARTIALLY VERIFIED. The shares are measured. The labels are the row worker's judgement from domain
knowledge and sample URLs. The daily blend is derived.
**Evidence:**
- **Labels.** The 250 English domains with the most articles across the three daytime files (88% of English
  articles) were labelled as US outlet (U, 101 domains), US aggregator or automated feed (A: newsbreak.com,
  the `us.` subdomain of headtopics.com, marketbeat.com), non-US (N, 137), not news or stale archive (X:
  menafn.com press-release pages, brighteon.com, tes.com, quran.com, modernfix.com reviews dated 2004,
  mymmanews.com listicles, splashtop.com), or mixed platform (M: substack.com, freedombunker.com).
- **First-cut rule.** The rule was: Episteme-r2 pilot US domain, or a `.us` TLD, or `og:locale` / `<html lang>` of
  en-US on a generic TLD, or a K/W call-sign domain. Scored against the labels it had TP 3,505, FP 1,563, FN 753:
  precision 0.69, recall 0.82. Its false positives are mostly non-US sites declaring `en_US` (hindustantimes.com,
  livemint.com, punchng.com, dailysabah.com, tehrantimes.com). Its false negatives are US broadcast sites with no
  locale tag (boston25news.com, abc15.com, tampabay28.com, tmz.com, cbssports.com).
- **Unlabelled tail.** In the daytime files the tail is estimated as (rule-positive count) × precision / recall.
  For the night slice, all 123 tail articles were hand-labelled instead: 76 were US, mostly NPR member stations
  and local TV.
- **Per-slice results:**

| Slice (UTC) | Captures | Articles | English | U | Tail est. | U share of captures | A |
|---|---|---|---|---|---|---|---|
| Tue 2026-11-24 16:15–17:53 | 21,199 | 18,502 | 5,178 | 852 | 340 | 5.6% | 470 |
| Sun 2026-11-29 16:30–18:53 | 21,062 | 18,149 | 5,798 | 907 | 200 | 5.3% | 323 |
| Mon 2026-11-30 17:53–19:15 (850 MB) | 16,225 | 13,600 | 4,531 | 1,016 | 242 | 7.8% | 690 |
| Mon 2026-11-30 06:36– (120 MB, US night) | 2,511 | 1,952 | 462 | 37 | 76 (labelled) | 4.5% | 0 |

- **Daily blend.** The daytime mean is 6.2% and the night value 4.5%; the central daily value is 5.4%.
  Multiplied by 242,000 captures a day, that gives about 13,000 US-outlet articles a day (10,900–18,900).
  Aggregators would add about 1.3 points if A2 admits them.
- **Large US outlets are mostly absent.** Of the 136 US domains in Episteme-r2's pilot list
  (`docs/build/reports/R2-source-pilot.csv`), only 6 appear (breitbart.com, cbsnews.com, fox5dc.com, law360.com,
  scrippsnews.com, townhall.com). That list marks 35 of its 73 US news-type outlets (outlet, wire, local TV,
  local radio, trade publisher) as blocking CCBot, and none of those 35 appear.
- **What the US slice is made of:** local TV and radio (Scripps, Cox and Hearst groups), NPR member stations,
  sports (si.com, cbssports.com, nfl.com, nhl.com), entertainment and tech (heavy.com, tmz.com, engadget.com,
  tomshardware.com) and some national titles (cbsnews.com, latimes.com, thedailybeast.com).
**Retrieved:** 2026-12-01T18:01Z–18:04Z
**Implication for the spec:** Thesis T2 holds only partly. CC-NEWS gives roughly 10,000–15,000 US articles a day,
which is plenty for search, but the outlet mix is skewed toward local broadcast, sports and entertainment, and
most national papers and the big wires are missing. The product copy should say so. The US filter must be an
explicit domain allow-list (A2), not locale metadata. Aggregators (newsbreak, headtopics, marketbeat) need an
explicit admit-or-exclude decision.

### F7 — Size: about 4.7 KB of text per US article; never store the HTML

**Claim:** A US-outlet article has a mean of 768 words and 4,673 bytes of UTF-8 text (about 1,968 bytes
gzip-compressed). The HTML it came from averages 332 KB.
**Status:** VERIFIED (measured); the metadata row size is assumed
**Evidence:**
- **US outlets (2,775 articles):** words mean 768, p50 550, p90 1,400. Text bytes mean 4,673, p50 3,167, p90
  8,354. gzip level 6 mean 1,968. Raw HTML payload mean 331,816, p50 212,453.
- **All articles (50,251):** text mean 4,097 bytes, gzip 1,639.
- **Metadata row:** 600 bytes is an assumption for title, two URLs, outlet, author, dates, description, hashes and
  a simhash. Field lengths were not measured.
**Retrieved:** 2026-12-01T18:03Z
**Implication for the spec:**
- **Text:** at 1.0 million documents, text is about 4.7 GB raw. Postgres TOAST (pglz, weaker than gzip) should
  land between 2 and 4.7 GB.
- **Metadata:** about 0.6 GB.
- **HTML:** keeping it would cost about 330 GB per million documents, so the spec must not keep it. Store the
  WARC filename and offset if re-extraction is ever needed; CC-NEWS keeps the file.

### F8 — Metadata: nearly every US article has a date, outlet, canonical URL and description

**Claim:** Among US-outlet articles the following are present: a publication date in explicit page metadata (96.4%),
with a time zone (64.3%), an author (90.8%), og:site_name (95.4%), a canonical link (100%) and an og or meta
description (94.9%).
**Status:** VERIFIED (measured)
**Evidence:** Head `<meta>` and `<link>` tags and JSON-LD were parsed with a regex scanner, alongside trafilatura's
metadata.

| Field | US outlets (n = 2,775) | All articles (n = 50,251) |
|---|---|---|
| Publication date: explicit meta or JSON-LD `datePublished` | 96.4% | 87.6% |
| Publication datetime with zone (meta) | 64.3% | 51.2% |
| Any date from trafilatura (includes URL and text heuristics) | 100% | 100% |
| Author (trafilatura, meta or JSON-LD) | 90.8% | 87.3% |
| Outlet name: og:site_name / with trafilatura fallback | 95.4% / 100% | 78.1% / 100% |
| Canonical link / canonical or og:url | 100% / 100% | 96.1% / 99.4% |
| Canonical differs from fetched URL | 9.4% | 9.7% |
| og:description / og or meta description | 94.9% / 94.9% | 93.1% / 97.6% |
| JSON-LD Article-family markup | 86.2% | 84.0% |

**Retrieved:** 2026-12-01T18:03Z
**Implication for the spec:**
- **Date:** publication date should be required, falling back from JSON-LD to meta to trafilatura, and recorded
  with its source.
- **Canonical URL:** the canonical link is the document's identity key. In 9–10% of articles it differs from the
  fetched URL.
- **Publisher blurb:** the blurb of D13 exists for about 95% of US documents, so Q-22's answer decides the result
  card for nearly the whole corpus.

### F9 — Stale captures: 10% of all articles are more than 90 days old, but they are almost all off-scope

**Claim:** 9.8% of all articles carry a date more than 90 days before capture. They come almost entirely from a few
archive-sweeping or non-news hosts; among US outlets the figure is 0.7%.
**Status:** VERIFIED (measured)
**Evidence:**
- **All articles:** trafilatura's date compared with the capture date. 81.2% were the same or previous day, 12.1%
  more than 7 days old, 9.8% more than 90 days, and 1.1% dated in the future.
- **Where the stale ones come from:** in the 2026-11-24 file, 2,094 stale articles came mostly from bombardir.ru
  (570), brighteon.com (502), history.ru (406), indiatodayne.in (233) and mehrnews.com (148).
- **US outlets:** 96.0% same or previous day, 1.1% more than 7 days, 0.7% more than 90 days.
**Retrieved:** 2026-12-01T18:01Z
**Implication for the spec:** Admit a document to the 90-day window by its publication date, not its capture date.
Reject future dates more than a day ahead.

### F10 — Duplicates: low overall, but 11% of US articles are syndicated copies

**Claim:** Across all articles, 5.5% are exact text duplicates of an earlier one and a further 2.6% are simhash
near-duplicates. Among US outlets, 11.1% of articles share their exact text with another domain, and exact plus
near duplicates together remove about 12%.
**Status:** VERIFIED (measured; a lower bound for a full day, because the sample covers about 8 hours across 3
days)
**Evidence:**
- **Method.** The exact key is SHA-1 of the lower-cased word sequence. The near-duplicate key is a 64-bit simhash
  over word unigrams minus stop-words plus all bigrams, weighted 1 + ln(tf); pairs at Hamming distance ≤ 3 were
  found by 4 × 16-bit banding and joined by union-find. This feature definition restates the prior private design
  input.
- **All articles (50,251):** canonical URL (query removed) repeated 3.4%; exact text beyond first 5.5%; exact
  text on more than one domain 2.4%; simhash beyond first 2.6% of distinct texts; cross-domain near-duplicate
  clusters 1.3%.
- **US outlets (2,775):** canonical repeated 6.7%; exact text beyond first 8.8%; exact text on more than one domain
  11.1%; simhash beyond first 3.5%; cross-domain near clusters 1.6%.
- **Examples:** the same AP story with the same path ID on wokv.com, boston25news.com and wpxi.com (Cox Media
  Group); the same NPR story on wamc.org, kmuw.org and boisestatepublicradio.org; us.headtopics.com reprinting
  breitbart.com wire copy.
**Retrieved:** 2026-12-01T18:03Z
**Implication for the spec:** Exact-text hashing plus 64-bit simhash at k ≤ 3 is enough at this scale; one Postgres
table with four 16-bit band columns, or an in-memory index of about 1 million entries, will do. Collapse
syndicated copies at query time (C2) rather than dropping them at ingest, so each outlet's copy can still be
filtered and attributed. Expect the full-day syndication rate to be higher than 11%.

### F11 — Opt-out signals: almost none in the HTML or headers; the effective opt-out is the CCBot block

**Claim:** In 50,251 articles there are no `noai` or `noimageai` robots directives (meta or X-Robots-Tag) and no
named-bot meta tags. 0.1% carry a TDMRep `tdm-reservation: 1` in meta and 0.1% in the HTTP header. Among US outlets
it is 11 articles (0.4%), all from one site.
**Status:** VERIFIED (measured)
**Evidence:**
- **Checks:** head meta tags and WARC HTTP headers on every article. `<meta name="robots">` and the named-bot
  variants (googlebot, ccbot, gptbot, claudebot, anthropic-ai) were tested for `noai` and `noimageai`. Also
  tested: `X-Robots-Tag`, `tdm-reservation` and `tdm-policy` in meta and as HTTP headers, and `Link` headers
  naming TDM.
- **All articles:** noai 0, noimageai 0, X-Robots-Tag noai 0, named-bot meta tags 0, meta `tdm-reservation=1` 51,
  `tdm-policy` meta 16, HTTP `tdm-reservation` 52. The sources were ragusaoggi.it, la-croix.com, segre.com,
  pymnts.com, clubalfa.it and tt.com.
- **Other directives:** X-Robots-Tag is present on 1.1% (mostly `noarchive` or index/follow), meta robots
  `noindex` on 2.5% and `nosnippet` / `max-snippet:0` on 0.1%.
- **US outlets:** `tdm-reservation=1` in meta on 11 articles, all from pymnts.com; nothing else.
- **What a WARC cannot show.** robots.txt groups naming AI crawlers and `/.well-known/tdmrep.json` are not in the
  WARC. Episteme-r2 resolves TDMRep in the order file, then header, then meta
  (`docs/adr/ADR-0889-the-rights-cascade-core-tdmrep-channel-precedence-the-curated-wire-list-the-conservative-write-rule-the-replay-through-it-and-admission-keeping-a-supplied-rights-block.md`),
  so the file channel needs a separate fetch.
- **The upstream filter.** The warcinfo record shows robots.txt is checked, so CCBot-blocking publishers never
  enter the corpus (F6).
**Retrieved:** 2026-12-01T18:03Z
**Implication for the spec:**
- **Per document:** honour the meta and header signals (TDMRep `tdm-reservation=1`, `noai` / `noimageai`) by
  excluding those documents from LLM input. They are rare, so this costs almost no coverage.
- **Per outlet:** the robots.txt and `tdmrep.json` signals belong to the outlet (A2). The ingest can read them with
  a small number of periodic fetches per admitted domain.

### F12 — Terms: Common Crawl grants a limited licence to the service and data, but no rights in the articles

**Claim:** Common Crawl's terms of use (last updated 2024-03-07) grant a limited, non-exclusive, non-transferable
licence to use the service. They require lawful use, warn that crawled content may carry its owners' own terms,
make the user agree to respect third-party copyrights, recommend legal advice before any use (commercial use
included), and require the user to indemnify Common Crawl for claims arising from use in connection with AI or ML.
They set no rate limit beyond not disrupting the service.
**Status:** VERIFIED (read)
**Evidence:**
- **Terms of use** at `https://commoncrawl.org/terms-of-use`:
  - Section 1 grants "a limited, non-assignable, non-transferable, non-sublicensable, non-exclusive, limited
    license".
  - Section 2 requires compliance with applicable laws, notes that crawled content "may be subject to separate
    terms of use or terms of service from the owners", and prohibits items (a)–(m), including violating
    intellectual-property rights and disrupting the service.
  - Section 3: "BY USING THE CRAWLED CONTENT, YOU AGREE TO RESPECT THE COPYRIGHTS AND OTHER APPLICABLE RIGHTS OF
    THIRD PARTIES", and a recommendation to get legal advice "before making any use, including commercial use".
  - Section 6 disclaims warranties.
  - Section 9(ii) requires indemnity for claims from "use of Crawled Content in connection with artificial
    intelligence, machine learning, or other similar technologies".
- **CCBot page** at `https://commoncrawl.org/ccbot`: gives the robots.txt block rule (`User-agent: CCBot`,
  `Disallow: /`) and links to an opt-out registry.
- **Dataset announcement** at `https://commoncrawl.org/blog/news-dataset-available` (2016-10-04): describes CC-NEWS
  as news articles from news sites worldwide, crawled with StormCrawler, with WARC files "released on a daily
  basis".
- **Get-started page** at `https://commoncrawl.org/get-started`: data outside AWS is fetched from
  `https://data.commoncrawl.org/`.
**Retrieved:** 2026-12-01T17:28Z (terms, announcement), 2026-12-01T18:04Z (CCBot, get-started)
**Implication for the spec:** Downloading and processing CC-NEWS is permitted. Using the article text, and
especially sending it to an LLM, rests on our own copyright posture, not on Common Crawl's terms. K4 (no verbatim
output) and the opt-out exclusion are the right controls, and B2 and counsel should note the indemnity clause.
The opt-out registry was not read in this row.

## Open questions

1. (operator) CC-NEWS's US slice leans toward local broadcast, NPR member stations, sports and entertainment; most
   national papers and the big wires block CCBot and are absent (F6). Is a US-news search product with that mix
   acceptable for the free-tier launch, with national coverage waiting for the Episteme adapter? This bears on
   thesis T2 and the product copy.
2. (operator) Should US aggregators and automated feeds (newsbreak.com, us.headtopics.com, marketbeat.com) be
   indexed? They add about 25% more volume but repeat other outlets' copy, and some is machine-generated. The
   recommendation is to exclude them and let A2 confirm.
3. The US share was measured on four time slices from one week in November 2026. Does it hold in months when
   CC-NEWS volume is 1.7× higher (Nov 2025)? D2 should carry the 0.85–2.5 million range until ingest measures a
   full month.
4. Trafilatura and warcio CPU times were measured on a laptop; C3 should re-measure on the VM class.
5. The metadata row size (600 bytes) is assumed; C1 should measure it from the schema once fixed.

## Spec requirements emitted

- **REQ-A1-01** (MUST, M0) — The CC-NEWS poller discovers files only from the monthly `warc.paths.gz` listings,
  reading the current and the previous month. It treats each file as immutable, records which files it has
  processed, and retries HTTP 503 with exponential backoff and at most about 3 requests a second. *Check:* a
  recorded-fixture test with a month boundary and an injected 503 processes every file exactly once.
- **REQ-A1-02** (MUST, M0) — Ingest filters records by registrable domain against the admitted-outlet list
  (A2) before any HTML parsing, then confirms English by language detection. *Check:* on a recorded WARC fixture,
  non-admitted domains are never passed to the extractor.
- **REQ-A1-03** (MUST, M0) — A document's publication date comes from JSON-LD `datePublished`, then
  `article:published_time` or equivalent meta, then trafilatura, and its source is recorded. Window admission uses
  the publication date. Documents dated more than 90 days ago, or more than 24 hours in the future, are rejected.
  *Check:* fixture tests for each source and both rejections.
- **REQ-A1-04** (MUST, M0) — The document identity key is the canonical link (falling back to og:url, then the
  fetched URL), normalised. The fetched URL is kept as well. *Check:* a fixture whose canonical differs from the
  fetched URL is stored once under its canonical.
- **REQ-A1-05** (MUST, M0) — Raw HTML is not stored. Each document records its source WARC filename, record
  offset and WARC-Date so it can be re-extracted. *Check:* the schema has no HTML column; re-extraction from the
  recorded offset reproduces the text hash.
- **REQ-A1-06** (MUST, M0) — Every document carries an exact-text hash and a 64-bit simhash (unigrams minus
  stop-words plus bigrams, weighted 1 + ln tf, fixed seed). Near duplicates are pairs at Hamming distance ≤ 3.
  Duplicates are stored and clustered, not dropped, so search can collapse them. *Check:* the syndicated-copy
  fixtures (the same wire story on three domains) form one cluster.
- **REQ-A1-07** (MUST, M0) — Per-document opt-out detection reads `tdm-reservation` (HTTP header and meta),
  `noai` / `noimageai` (meta robots, named-bot meta and X-Robots-Tag), and records each signal with its channel.
  Any positive signal excludes the document from LLM input. *Check:* one fixture per channel sets the exclusion
  flag.
- **REQ-A1-08** (SHOULD, spec) — The capacity worksheet uses this note's values: central 11,500 unique US
  documents a day and 1.0 million in the window (range 0.85–2.5 million), 4.7 KB of text and 0.6 KB of metadata per
  document, and about 12 GB a day of download. *Check:* `assumptions.csv` rows cite 01_A1 with these values and
  evidence classes.
- **REQ-A1-09** (SHOULD, M4) — Public documentation states that CC-NEWS coverage is roughly 3 hours behind
  publication at the median, up to a day at p95, and excludes publishers who block Common Crawl's crawler.
  *Check:* the docs page contains both statements.
- **REQ-A1-10** (SHOULD, M0) — Ingest logs per-file counts (captures, admitted, English, extracted, duplicates,
  opt-outs, stale) so the shares in this note can be re-measured continuously. *Check:* a metrics test asserts the
  counters after processing a fixture.

## Register deltas

- **Glossary:**
  - *Capture:* one CC-NEWS response record.
  - *US outlet:* a domain on A2's admitted list.
  - *Syndicated copy:* the same article text on more than one domain.
  - *Stale capture:* an article whose publication date is more than 90 days before its capture.
- **Sources:**
  - CC-NEWS listings `https://data.commoncrawl.org/crawl-data/CC-NEWS/<YYYY>/<MM>/warc.paths.gz`
  - `https://commoncrawl.org/terms-of-use`
  - `https://commoncrawl.org/ccbot`
  - `https://commoncrawl.org/blog/news-dataset-available`
  - `https://commoncrawl.org/get-started`
- **Risks:**
  - *R-A1-1 Coverage skew:* large US national outlets and wires block CCBot.
  - *R-A1-2 Volume drift:* CC-NEWS daily file count varies 11–19 a month, and the crawler restarts occasionally.
  - *R-A1-3 No updates:* CC-NEWS captures each URL once, so corrections never arrive.
  - *R-A1-4 Rate limiting:* data.commoncrawl.org returns 503 SlowDown to bursts.

## Appendix — method

1. **Listings and HEADs.** Listings were fetched over HTTPS. Then a sequential HEAD went to each of the 513 files
   dated 2026-10-18 to 2026-12-01, paced at about 0.3 s with backoff on 503.
2. **Downloads.** The four sample files were downloaded with curl into a scratch directory outside the repository,
   two of them range-limited. The total was 3.11 GB.
3. **Parsing.** Each WARC was read in a scratch Python 3.12 virtual environment (warcio, trafilatura 2.4.0,
   py3langid, run with `python -I`): the reader fed a 10-process pool. For each response record the script kept:
   - status, content type and HTTP opt-out headers;
   - head meta, link and JSON-LD fields from a byte-level regex scan;
   - trafilatura `bare_extraction` with metadata, plus its CPU time;
   - word count, UTF-8 and gzip text sizes;
   - py3langid on the text;
   - SHA-1 of the normalised text and the 64-bit simhash.

   No article text was retained.
4. **Aggregation.** Aggregation computed the shares above. The US estimate joined the hand-labelled top-250
   domain list to the Episteme-r2 pilot list and to the first-cut rule.
5. **Bare pass.** A separate pass timed warcio alone.

The scripts were scratch tooling and are not committed. C3's recorded-fixture tests should reproduce the method on
a small committed sample.
