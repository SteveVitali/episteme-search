# Part 04 — Ingest

This part turns Common Crawl's CC-NEWS files into rows of 0001 that Part 05 can search. It owns the rules of
`ingest_files`, `source_cursors`, `documents`, `document_texts`, `document_aliases`, `syndication_groups`,
`dedup_sketches` and `dedup_review_pairs`, the key `instance_state.voyage_free_tokens_remaining`, the metric
`ccnews_stalled`, the counters in `ingest_files.counters`, and `canonicalize()`. Column types are in 0001 (03 §3.2).

Evidence classes: **measured** (counted or timed on real data), **derived** (computed from measured values),
**assumed** (no measurement yet). Unless a row says otherwise, measurements come from 08_C3, made on five CC-NEWS
slices of 2026-11-24 to 2026-12-01 (4,787 admitted documents). "Ported" names a file of Episteme-r2 below
`src/main/scala/com/episteme/` unless the path starts elsewhere. The port keeps the rules and the values, not the code.

## 4.1 Source and coverage

The only enabled source is CC-NEWS, read from `https://data.commoncrawl.org`. Nothing is fetched from a publisher: no
page, no robots file, no `tdmrep.json` (Q-42). A capture in CC-NEWS shows that Common Crawl's crawler was allowed when
it fetched the page (01_A1 F3). The admitted outlets are the 426 in-scope rows of the frozen registry (02 §2.4, Q-51).
They never grow before the Episteme adapter, whose switch-on is withdrawn (Q-114); a registry version can only deny or
tighten.

| Quantity | Value | Evidence | Note |
|---|---|---|---|
| Files | 11.5 a day (8–15; 11.4–19.1 over the year) | measured | 01_A1 F1, 08_C3 F2 |
| File size | 1,072,852,950 B median | measured | 08_C3 F13 |
| Captures | about 21,100 a file, 241,000 a day | derived | 08_C3 F1, F2 |
| Admitted share of captures | 4.88% (3.3% at US night, 4–6% by day, 8.0% in the evening) | derived from measured shares | 08_C3 F1, F2 |
| Admitted documents | 11,800 a day (10,500–22,500) | derived | 08_C3 F2 |
| Corpus at the default `window_days` | 1.06 M documents (0.94–2.0 M) | derived | 08_C3 F2 |
| Full-text share | 71.1%; 28.9% teaser-only | measured | 08_C3 F8, F10 |
| Download | 12.3 GB a day | derived | 08_C3 D13 |
| Publication to capture | p50 1.3–1.5 h | measured | 01_A1 F2, 08_C3 F7 |
| Capture to file | 1.0–1.5 h more; about 3 h behind publication at the median, 94.7% within 24 h | measured | 01_A1 F2 |
| Repeat captures | 2 of 4,787 documents shared a `url_key` | measured | 08_C3 F2 |
| Pilot outlets present | 12; none of the 64 outlets whose robots file blocks Common Crawl | measured | 08_C3 F3 |

The public coverage page states the lag and the exclusions (08 §8.9). Outlets that block Common Crawl's crawler are
absent; the move to Episteme's corpus is withdrawn (11 §11.12; Q-114).

The worksheet (10 §10.1) reads its ingest inputs from this part and from 08_C3; 10 §10.2 and §10.3 hold the derived
capacity figures.

## 4.2 Two halves behind the port

Everything that knows about WARC files or HTML is in the CC-NEWS adapter (`adapter_id = 1`, `es/sources/ccnews/`).
Everything after an `Observation` is shared (`es/ingest/`). No module of `es/ingest/` imports `warcio` or `lxml` (11
§11.3). The port's types and contract are in 03 §3.12.

| Half | Stage | Input → output | Section | Runs in |
|---|---|---|---|---|
| Adapter | S1 discover | listings → `ingest_files` rows and `ingest_file` jobs | 4.3 | worker scheduler |
| | S2 stream | one WARC file in byte-range segments → response records | 4.4 | worker reader thread |
| | S3 pre-filter | host → registry row | 4.5 | worker reader thread |
| | S4 extract | HTML → `Observation` (fields, transient body, signals, origin) | 4.6, 4.7 | `extract` service |
| Pipeline | P1 identity | `canonicalize()` → `url_key`, `url_key_hash`, `document_id` (03 §3.3) | 4.8 | worker |
| | P2 admit | outlet, language, length, window, suppression, index axis | 4.5 | worker |
| | P3 rights | `content_class`, `teaser_reason`, `ai_input` and basis, blurb fields | 4.10 | worker |
| | P4 dedup | rung, group, election key | 4.9 | worker |
| | P5 write | rows, counters and resume offset in one transaction a batch | 4.11, 4.13 | worker |
| | P6 embed and publish | Voyage batch → `doc_embeddings`; `pending` → `live` (03 §3.5) | 4.12 | worker embed slot |

**Queue discipline.** Every job runs on the queue of 03 §3.8 (claim, lease, generation fence, reaper, cancellation).
Each step is idempotent on a natural key:

| Step | Natural key | Priority |
|---|---|---|
| `ccnews_list` | `ccnews_list:<UTC hour>` | 10 |
| `ingest_file` | the WARC path | 10 live; 100 backfill |
| `embed` | `embed:<first document_id>:<n>`, where n is 1 + the largest suffix among that document's terminal embed jobs (succeeded, failed, dead, cancelled), or 0 with none | as the file that queued it |
| a document | `url_key_hash` (unique) | — |
| a vector | `doc_embeddings.document_id` | — |

The suffix `n` lets a material change or a dead job be embedded again although the queue refuses a repeated key.

**Adapter contract.** A source may deliver at least once and in any order. The pipeline keeps the cursor of the unit it
commits, drops a source sequence it has already applied, and upserts by `url_key`. Nothing in the schema is specific to
CC-NEWS except `origin_*`, so a sequenced feed can replace or join it.

**The Episteme adapter** (`adapter_id = 2`) enters at P1, skips S1–S4, and is refused by configuration until E-2 exists
(03 §3.12, 11 §11.12; its switch-on is withdrawn, Q-114, so it stays off):

| Stage | Difference |
|---|---|
| P1 | re-canonicalized unless `urlCanonVersion = url_canon/1`; Episteme's id is kept, and a matching CC-NEWS id becomes a `document_aliases` row |
| P2 | the outlet is found by `episteme_source_id`; the language and length checks are those of 4.5, which an observation without a body meets on its title and description |
| P3 | Episteme's rights block is combined with the page signals, most restrictive (02 §2.5); no `bodyRef` or a non-free `access` → `teaser_only`, reason `adapter` |
| P4 | a supplied Simhash is recorded, not trusted; sketches are recomputed from the delivered body; the guard of 4.6 still runs |
| Tombstones | a `remove` suppression with Episteme's stated basis (02 §2.8) |

## 4.3 The poller

| Item | Rule |
|---|---|
| Schedule | `ccnews_list` hourly at :20 UTC; uploads land at about :05 (01_A1 F2, measured) |
| Listings | `https://data.commoncrawl.org/crawl-data/CC-NEWS/<YYYY>/<MM>/warc.paths.gz` for the current and the previous UTC month, as conditional GETs; a file started late on a month's last day is listed there hours later |
| Accepted line | `^crawl-data/CC-NEWS/\d{4}/\d{2}/CC-NEWS-\d{14}-\d{5}\.warc\.gz$`, in the listing's own month; any other line is counted and ignored |
| Size bound | a listing over 5 MB is refused |
| New file | `INSERT INTO ingest_files (adapter_id, path) … ON CONFLICT (path) DO NOTHING RETURNING file_id`; each returned row enqueues one `ingest_file` job at priority 10 in the same transaction |
| Gaps | sequence numbers reset when the crawler restarts, so they are never used to detect a missing file |
| Rate | one token bucket for `data.commoncrawl.org`, shared with the reader: at most 3 requests a second |
| Streams | one file stream in steady state; two during the pre-launch backfill |
| Backoff | 503, 429, other 5xx and timeouts: full jitter, base 2 s, cap 5 min, 8 tries; then the queue retries |
| User agent | one fixed product string with a contact URL; the contact address is configuration and never in the repository |
| Stall | `ccnews_stalled` fires after 6 h without a new path (uploads take at most 5.3 h, 01_A1, measured) |

Listings are the only discovery. The poller never guesses file names and uses no cloud-vendor API.

**`ingested_through`.** `instance_state.ingested_through` (03 §3.4) is the last WARC-Date of the newest file that has
no unfinished earlier file. A file is unfinished while its `ingest_file` job at priority 10 is not terminal. `done`,
`skipped` and `failed` are finished; `failed` also alerts. Backfill jobs (priority 100) do not hold it back, so it does
not freeze during a newest-first backfill. Except after a restore it never decreases. 01 §1.6 shows it as
`freshness.ingested_through`.

## 4.4 The ranged reader

| Step | Rule |
|---|---|
| HEAD | `HEAD` the file once; store `Content-Length` as `size_bytes` and the `ETag` as `etag` |
| Segment | `GET` with `Range: bytes=<resume_offset>-` and `If-Range: <etag>`, streamed through `warcio.ArchiveIterator`. Each record is its own gzip member, so each record offset is a restart point |
| Segment end | the first record boundary after 64 MiB of compressed input or 200 admitted documents, whichever comes first (about 17 segments a file). The batch then commits (4.13) with `resume_offset` = segment start + offset + length of the last record |
| 200 instead of 206 | the object changed: `failed`, `state_reason = object_changed`, alert; nothing of that response is used |
| Memory | only the current record is held; a payload over 16 MiB is skipped and counted (`payload_too_large`) |
| Disk | no temporary file, no WARC copy and no HTML anywhere |
| End of file | clean EOF, or `resume_offset = size_bytes`: `done`, and `source_cursors.cursor = {month, last_path}` in that transaction |
| Corrupt member | skip to the next member boundary within 1 MiB; if none, the file ends as `done` with `state_reason = corrupt_tail` |
| Single record | `Range: bytes=<offset>-<offset + length − 1>` (4.11) |

One `response` record is one capture. Parallel ranges are not used, because Common Crawl answers bursts with 503.

## 4.5 Pre-filter and admission

**Pre-filter (S3)** runs on the host, before any HTML is parsed. The host is matched to an `outlets` row by exact host,
then without `www.`, then by registrable domain. Registrable domains come from `tldextract` with its bundled public
suffix list and updates off; the snapshot is recorded in `pipeline_versions`.

| Outcome | Rule | Action |
|---|---|---|
| `allowlisted` | `in_scope` and not `crawl_blocked` | extracted |
| `denylisted` | not `in_scope` (aggregators and content sites, Q-31; non-English outlets, Q-32; `marketbeat.com` from registry version 2) | skipped |
| `crawl_blocked` | registry evidence that the outlet blocks Common Crawl's crawler (64 rows) | skipped |
| `unlisted` | no row | skipped |

Each outcome is counted per file. No ledger of unlisted domains exists (Q-51). The registry is loaded as 439 rows, 426
in scope (measured). Registry version 2 adds the `marketbeat.com` denylist row (Q-31) and changes nothing else.

**Admission (P2)** applies the checks in this order. A document is counted under the first one that fails.

| # | Check | Rule | Counter | Measured |
|---|---|---|---|---|
| 1 | outlet | the outcome above, re-checked against the current registry version | `denylisted`, `crawl_blocked` | — |
| 2 | language | `py3langid` on the first 2,000 characters of the body returns `en`; title plus body when the body has fewer than 200 characters; title plus description when `body_text` is null | `not_english` | agrees with the declared language on 99.5% |
| 3 | length | at least 100 words of extracted body, for every content class; not applied when `body_text` is null, which CC-NEWS never sends (O2) | `too_short` | removes 22% of allowlisted English pages, mostly repeated audio teasers |
| 4 | window | `published_at + search_window() > now() + interval '1 hour'` (03 §3.5) | `stale` | 0.25% of documents |
| 5 | suppression | no active `remove` suppression covers the `url_key_hash`, the host or the id (02 §2.8); repeated under the rights lock (4.13) | `suppressed` | — |
| 6 | index axis | no `Content-Signal` `search=no` or `index=no` on the outlet row or the page | `index_no` | 0 outlets |

`search_window()` is the only reader of `window_days`. The window check is taken with the value current when the batch
commits; a later shortening hides documents at query time and needs no work here.

## 4.6 Extraction, quality guard and sandbox

**Extractor.** `trafilatura==2.0.0`, hash-locked. The parameters are the immutable set `default-v1`, called as
`bare_extraction(tree, url, with_metadata=False, include_comments=False, include_tables=True, favor_precision=False,
favor_recall=False)`. The recorded version is `trafilatura-2.0.0/default-v1` (`extraction_vid`). Field values come from
the head parser of 4.7; leaving trafilatura's metadata off saves about a third of the extraction CPU (measured).

**Gate.** CI job `extraction-gate` (11 §11.6) ports Episteme-r2's `sidecar/extraction/benchmark_gate.py` and
`gate.json` with their logic and outputs unchanged; the gate's header comment is neutralised and the pin records the
edited file. It fetches the pinned 181-page benchmark by commit and SHA-256 and requires mean body F1 ≥ 0.928
and at most 2% of pages under 0.5. It runs on changes to extraction or the lock file, and weekly.

| Change | Consequence |
|---|---|
| a trafilatura version, any parameter, or a per-host `prune_xpath` profile | a new `extraction_vid`, shipped only with a committed PASS and an A/B on the recorded fixtures |
| trafilatura 2.4.0 | not used: no gate result, and it differs on 11–22% of pages (measured) |
| stored documents | keep the vid they were extracted with and age out |

**Content-quality guard**, a port of `extraction/ContentQualityGuard.scala`, runs on every extracted body:

| Check | Passes when |
|---|---|
| lede agreement | at least 0.3 of the description's character 4-grams occur in the body's first 1,000 characters |
| link density | at most 0.3 of body characters lie in paragraphs that are one link's whole text |
| boilerplate | at most 0.2 of body characters are copied from comment, related, newsletter, promo, sidebar or share containers |

A check without input (no description, for example) neither passes nor fails. The guard passes when at least one check
passes and none fails. A failure admits the document as `teaser_only` with `teaser_reason = extraction`: no body is
stored, and it is embedded and sketched on title plus description. On the sample 16.3% of documents fail, 85% of them
video pages whose body is the site menu (measured). Without the guard, navigation menus enter the index and the
duplicate groups.

**Sandbox.** The reader passes `(uri, headers, payload)` over a Unix socket to the `extract` service (03 §3.1), whose
spawned child returns an `Observation`. A native bug in `lxml` or `libxml2` is therefore met in a container that holds
no secret and has no network; the audit hook is a second line.

| Property | Value |
|---|---|
| Container | `network_mode: none`, read-only, all capabilities dropped, its own uid, no `/run/es` mount; the socket is its only link |
| Environment | empty: no database address, no keys |
| Audit hook | refuses `socket.connect`, `subprocess`, `os.system`, `os.exec*`, `os.posix_spawn` and `ctypes.dlopen` |
| Limits | `RLIMIT_AS` 1 GiB; 10 CPU-seconds a record |
| Recycling | every 5,000 records |
| Crash or hang | the batch is re-run record by record; the fatal record is skipped and counted with its offset (`extract_error`). An unreachable socket fails the batch, which the queue retries |

The worker trusts nothing in an `Observation` beyond its types and bounds. The guard's thresholds are reviewed if one
outlet's failure rate passes 50% on non-video pages.

## 4.7 Metadata and named clocks

Field precedence is Episteme's (`extraction/MetadataExtractor.scala`) plus two named-meta date rungs. The first present
source wins.

| Field | Sources in order | Rule |
|---|---|---|
| `title` | JSON-LD Article `headline` → `og:title` → `<title>` | at most 300 characters; a `<title>` suffix equal to `og:site_name` is stripped; no title → `parse_fail` |
| `authors` | JSON-LD `author[].name` → `article:author` → `meta[name=author]` | names only (02 §2.7): values with `@`, `http` or only digits are dropped; at most 10 of 100 characters |
| `section` | JSON-LD `articleSection` → `article:section` | lowercase slug or null |
| `publisher_description` | JSON-LD `description` → `og:description` → `meta[name=description]` | never from the body; cut at a word to 300 characters; display is 02 §2.3 |
| `blurb_max_chars` | `nosnippet` → 0; `max-snippet:N` → N; `max-snippet:-1` → null | meta robots and `X-Robots-Tag`, most restrictive |
| `published_at`, basis `metadata` | JSON-LD `datePublished` → `article:published_time` → `meta[itemprop=datePublished]` → `meta[name=pubdate]` → `meta[name=parsely-pub-date]` → `meta[name=sailthru.date]` | a value more than 24 h after `crawled_at` is skipped and the next rung is tried |
| `published_at`, basis `url` | a `/YYYY/MM/DD/`, `/YYYY-MM-DD` or `/YYYYMMDD/` path date | the same skip rule |
| `published_at`, basis `crawl` | the WARC-Date | always present |
| `modified_at` | JSON-LD `dateModified` → `article:modified_time` → `meta[itemprop=dateModified]` | may be null |
| `crawled_at` | the record's WARC-Date | Common Crawl's clock |
| `first_seen_at` | the earliest `crawled_at` of any capture of the `url_key` | never the ingest time, so a backfilled document gets no fresh window |
| `indexed_at` | `now()` of the publishing transaction | this service's clock |
| origin | `origin_file_id`, `origin_offset`, `origin_length`, `origin_record_id` (the WARC-Record-ID) | 4.11 |

- **One window date.** `published_at` is never null and is the window date. A date that fails the admission window is
  rejected, not replaced. HTTP `Last-Modified`, bylines, `time` elements and text heuristics are never used.
- **Time zones.** A zoned value converts to UTC. A date without a time is midnight UTC. A date-time without a zone is
  read as UTC and flagged `naive` in `rights_signals.published_precision` (0.44% of documents, typically 4–5 h early,
  measured).
- **Measured coverage** (4,787 documents): title 100%, description 96.9%, published date 96.8% (3.2% fall to the crawl
  date), authors 80.6%, modified time 80.1%, section 63.4%. The date rungs are reviewed when crawl-dated documents or
  naive ones pass 5%.

## 4.8 URL identity

One pure function `canonicalize(raw)` serves ingest and the EP-03 lookup. It ports
`pipeline/frontier/UrlCanonicalizer.scala` rule for rule as version `url_canon/1`. A second pure function applies the
`rel=canonical` rule to the fetched URL and the page's link; only ingest calls it.

| Rule | Behavior |
|---|---|
| Scheme and host | `http` or `https` only; lower-case; IDN to ASCII; a trailing host dot, user info and the default port are dropped |
| Path | percent-encoding hex in upper case; unreserved characters decoded; dot segments removed; an empty path is `/` |
| Fragment | dropped |
| Query | these parameters are dropped: `fbclid gclid dclid gbraid wbraid msclkid yclid igshid mc_cid mc_eid _ga _gl _hsenc _hsmi mkt_tok ref_src cmpid ocid ncid smid sr_share` and every `utm_*`. The others are kept in order, unless the host has an `id_params` rule that names the ones to keep |
| Key | `url_key` = the canonical URL without its scheme; `url_key_hash` = the first 16 bytes of SHA-256(`url_key`) |
| Version | `url_canon/1`, or `url_canon/1+idp.<8 hex>` for a host with an `id_params` rule; stored as `url_canon_vid` |
| `rel=canonical` | adopted on the same registrable domain unless it is a site or section root; adopted across domains for AMP caches (`ampproject.org`, `bing-amp.com`); otherwise a `syndicates_from` hint for 4.9, never a merge |
| `og:url` | not consulted |
| Redirects | none arise: CC-NEWS stores final 200 responses, and nothing is fetched |

- Stored: `url`, `url_key`, `url_key_hash`, `url_canon_vid` and `fetched_url`, which is never rewritten. `www.` and the
  other parameters are never stripped, because that would merge distinct articles.
- EP-03 resolves a caller's URL through `canonicalize()` alone, so a tracking parameter does not change the answer. A
  resolved id is followed through `document_aliases`.
- Ported `UrlCanonicalizerSpec` cases (about 44) are the fixtures.
- Measured outcomes of `rel=canonical`: same as the fetched key 78.1%, `syndicates_from` 21.5% (almost all NPR member
  stations), adopted 0.33%, refused root 0.04%. An `id_params` rule is added when a host merges distinct articles.

## 4.9 The dedup ladder

The ladder is `dedup@1`: the rules of `pipeline/dedup/DedupStage.scala` and `NearDupDecision.scala` with the seeds of
`extraction/ExtractionConfig.scala`, held as versioned configuration. The seeds are unvalidated.

| Rung | Test | Outcome |
|---|---|---|
| 0 `url_key` | the `url_key_hash` is stored | a recapture (below) |
| 1 exact | `body_sha256` equal | link |
| 2 Simhash | Hamming distance ≤ 3 between two documents with at least 20 prose shingles each | link |
| 3 MinHash, **off at launch** | documents of **different outlets**, sharing a band, crawled within 7 days of each other, at most 500 candidates; then the exact decision below | link, review, or nothing |

**Rung 3 is off at launch** (Q-81, Q-86): `dedup.rung3_enabled` is `false` in the versioned configuration. While it is
off, no MinHash value is computed, `dedup_sketches` and `dedup_review_pairs` stay empty and only rungs 0 to 2 run; both
tables, their retention and the rules below stay. Switching it on is a reviewed configuration change with a new `dedup`
version; documents admitted before it have no sketch, so it finds pairs only among later ones. What launch gives up is
small: 12 of 771 links in the measurement below, each between two outlets.

**Fingerprints.** All of them are pure functions of the normalized text (NFC, whitespace collapsed, lower-cased).

| Name | Definition |
|---|---|
| `body_sha256` | SHA-256 of the normalized body |
| shingles | the 5-word shingles of the normalized body |
| prose | the shingles minus those of double-quoted spans of 1 to 600 characters |
| `simhash64` | the 64-bit Charikar Simhash over the prose shingle hashes, fixed seed, stored as a signed `bigint` |
| `minhash_bands` | 64 MinHash values of the shingles from a fixed-seed multiply-shift family, in 16 bands of 4, one `integer` a band; full-text documents only |

- **Short texts.** A document with fewer than 20 prose shingles stores the first 8 bytes of `body_sha256` as
  `simhash64`. Rung 1 then still finds it and rung 2 cannot link it, so neither side needs a stored shingle count.
- **Candidates.** Rungs 1 and 2 probe the four 16-bit block indexes of `simhash64` (03 §3.7). Equal bodies have equal
  Simhashes, so rung 1 needs no index on `body_sha256`. Both rungs search the whole window; rung 3, when on,
  searches `dedup_sketches`, kept 7 days.
- **The exact decision** (rung 3 only) compares the prose sets of two stored bodies: resemblance ≥ 0.70, or containment
  ≥ 0.80 when each side has at least 20 prose shingles. Both thresholds are multiplied by 0.85 when one side's
  `rel=canonical` names the other's `url_key`. If they fail and the larger measure is at least 0.50, the pair is written
  to `dedup_review_pairs` and is not linked. If the raw shingle sets meet the thresholds and the prose sets do not, the
  pair shares a quote (`common_source_overlap`), is counted and is not linked.
- **Which text is sketched.** Wire and paywalled documents are sketched from the transient body (hashes only, then
  discarded), so copies link by rungs 1 and 2. Rung 3 needs both stored bodies, so teaser-only documents skip it.
  Guard-failed documents are sketched and hashed on title plus description, so they match only identical teasers.
- **Stars.** A document joins the group of the document it matched and never becomes a hub. The canonical is elected by
  earliest `published_at`, then `crawled_at`, then `document_id`; no incumbent margin applies. The first link creates
  the group, and every join repeats the election in the same transaction, followed by `sync_search_rows`. Among several
  matches the lowest rung wins, then the smallest election key; groups are never merged. Copies are stored and kept.
  Purge re-elects (03 §3.6). Collapse is 05 §5.5.
- **Review pairs** keep both ids, both measures and the version for 30 days as a calibration sample.
- **Measured** (pass 3 with the guard): 708 exact, 51 Simhash, 12 MinHash links, all 12 cross-outlet; 5 review pairs;
  16.1% of documents linked, in groups of up to 88 copies; linked pairs crawled within 25.5 h. Without the cross-outlet
  rule, 81 of 93 MinHash links were one outlet's own templates. The thresholds are reviewed when review pairs pass 1%
  of documents.

**Recaptures (rung 0).** The reference is the capture last embedded (`doc_embeddings.source_sha256`,
`source_simhash64`); for a document without a vector it is the stored body.

| Class | Test | Effect |
|---|---|---|
| identical | same `body_sha256` | no text change |
| cosmetic | Simhash distance ≤ 3 | no text change |
| material | anything else, and the capture's `crawled_at` is later than the stored one | in one transaction the new text, fields, fingerprints, `origin_*` and `crawled_at` replace the old; `search_text` is rebuilt; the cached summary is deleted (06 §6.8); `sync_search_rows` runs; `search_docs.space_id` and `code` become NULL, so 4.12 embeds the document again |

P3 runs on every capture: a tightening applies whatever the class or the age of the capture, and `search=no` on a
stored document writes a `remove` (02 §2.5, §2.8). A capture older than the stored one, as in a backfill, otherwise
changes only `first_seen_at`, which takes the earlier value. The `document_id` is minted once, from the first stored
capture (03 §3.3), and the group membership is kept. Results are therefore independent of ingest order except for a
`url_key` captured more than once (2 of 4,787 documents, measured) and a document that matches two groups.

## 4.10 Rights at ingest

P3 resolves each document from its outlet row and its page signals, most restrictive first. The policy, the precedence
between document, outlet and default, and the gate in front of Claude are 02 §2.5; this section maps page signals to
columns. Every raw signal is stored with its channel and observation time in `rights_signals`, which P5 always sets (an
empty list when there is none).

| Signal | Effect | Ruling |
|---|---|---|
| outlet `rights_class = metadata_only` | `ai_input = deny`, basis `outlet` | 02 §2.5 |
| outlet `crawl_blocked` | not ingested; documents already stored stay listable with `ai_input = deny` | Q-42 |
| page `noai` (meta robots, a named-bot meta, or `X-Robots-Tag`) | `ai_input = deny`, basis `page_signal` | Q-34 |
| page or header `Content-Signal` with `ai-input`, `ai-use`, `ai`, `genai` or `inference` = `no` | `ai_input = deny`, basis `page_signal` | Q-34 |
| RSL `License:` on the registry row | a prohibition on AI input, or terms that were not parsed, makes the row `metadata_only` | Q-34, 02 §2.5 |
| registry, page or header `Content-Signal` `search=no` or `index=no` | not ingested (4.5) | 02 §2.5 |
| TDMRep `tdm-reservation: 1` (meta, then header); `ai-train=no`; `use=reference`; `use=immediate`; `noimageai`; `noindex`; `noarchive`; AI-crawler robots groups; `LLM-Policy` | recorded only | Q-34 |
| `nosnippet`, `max-snippet:N` | `blurb_max_chars` | Q-22 |
| wire: JSON-LD `sourceOrganization`, `provider` or `copyrightHolder`, a byline, a `PLACE (AGENCY) —` dateline, or AP's footer, for the 14 agencies of `extraction/AccessRouting.scala` (AP, Reuters, AFP, UPI and ten more) | `teaser_only`, reason `wire` | Q-33 |
| JSON-LD `isAccessibleForFree: false` or a paywalled `hasPart`, else Episteme's DOM markers | `teaser_only`, reason `paywall`, `metered` or `registration` | Q-33 |
| content-quality guard fails (4.6) | `teaser_only`, reason `extraction` | 08_C3 F10 |
| suppression `remove`, `ai_off`, `blurb_off` | not ingested; `ai_input = deny` (basis `suppression`); `blurb_allowed = false` | 02 §2.8 |

- **Teaser-only.** The order of reasons and the consequences are 02 §2.6. P5 writes no `document_texts` row; the
  transient body serves only the fingerprints and `word_count`; the embedding input is title plus description.
- **Everything admitted is embedded,** whatever its `ai_input` (Q-35).
- **No robots or `tdmrep.json` read exists.** The registry class as read on 2026-12-01 governs, including the 82 hosts
  whose robots file was INACCESSIBLE. It changes only by a registry version or a publisher request.
- **`noindex`** is recorded only, because Episteme does not read it (0.04% of pages, measured).
- **Measured:** wire 7.8%, paywall 2.6%, metered 2.2% (probably false positives on Future plc sites), registration
  0.1%, `ai_input = deny` 0.8%, `noai` 0%, `tdm-reservation` 0.31%; with the guard, 28.9% of documents are teaser-only.

**Dispositions recorded by this synthesis** (REQ-C3-23):

| Disposition | Ids | Ruling |
|---|---|---|
| void: no robots or `tdmrep.json` reader | REQ-B2-08, REQ-A2-06 | Q-42 |
| void: denied documents are embedded and reranked | REQ-B2-11 | Q-35, Q-63 |
| TDMRep and `use=` no longer deny; recorded only | REQ-B2-09, REQ-A1-07 | Q-34 |
| `search=no` is enforced; `use=immediate` is recorded only | REQ-B2-12 | Q-34 |
| apply from registry evidence or a publisher request, never a robots read | REQ-A2-07, REQ-B2-13 | Q-42 |
| the `og:url` fallback is dropped | REQ-A1-04 | 08_C3 D7 |

## 4.11 What is stored, origin pointers, single-record reads

| Stored | Where | Note |
|---|---|---|
| metadata, rights, fingerprints | `documents` | one row a `url_key` |
| body text of full-text documents | `document_texts` | never returned (02 §2.1) |
| search rows | `search_text`, `search_docs` | built by P5 with 05 §5.1 and §5.3's inputs; `listable` false until publish |
| bands | `dedup_sketches` | 7 days |
| origin pointer | `origin_file_id`, `origin_offset`, `origin_length`, `origin_record_id`, `crawled_at` | a pointer into a public archive, not content |

Never stored: raw HTML, WARC bytes, the transient body of a teaser-only document (hashes only), and any copy of a page
on disk. Retention and purge are 03 §3.6; the personal-data rules are 02 §2.7. `ingest_files` rows live 104 days and
are deleted only when no document references them (REQ-F2-10).

**Re-extraction.** A ranged read at the origin pointer returns one gzip member. Extraction with the document's own
`extraction_vid` reproduces `body_sha256`. The pointer moves with the text on a material change.

**Single-record reads** serve put-back after a lifted suppression and re-extraction.

| Case | Location of the record |
|---|---|
| document removed and purged, then lifted | `suppressions.origin_path`, `origin_offset`, `origin_length` (kept for document and URL scope, never for `privacy_request` or `legal_order`, Q-69) |
| any stored document | `documents.origin_*` |

A lifted record runs S4 and P1–P6 again and gets the same `document_id` (03 §3.3). A record without a pointer is not
put back. No late admission of an unlisted domain exists (Q-51).

## 4.12 The embedding stage

Runs in the worker's embed slot (03 §3.8). The input text, its 512-token cut, the model and the vector space are 05
§5.3; metering, budgets and degradation are 05 §5.11; the cost model is 10 §10.4.

| Item | Rule |
|---|---|
| Opt-out gate | the slot runs no Voyage call until `policy_config.voyage_training_opt_out_at` is set (02 §2.10); documents stay `pending`. The fake client has no gate |
| Queue | embed jobs of 128 documents at most, over the documents that need a vector, in `first_seen_at` order |
| Needs a vector | `pending`, or `live` with `search_docs.space_id` NULL (index `search_docs_unembedded`: published lexical-only, or changed materially); `embed_failed_at` not set; `rights_signals` not NULL (03 §3.5) |
| Request size | at most 128 documents and 100,000 estimated tokens (characters ÷ 5); the provider's limits are 1,000 texts and 1 M tokens |
| Pacing | at most 4 M tokens and 200 requests a minute (Tier 1 documents 16 M and 2,000) |
| Retries | 429, 5xx and 30 s timeouts: full jitter, base 1 s, cap 60 s, 6 tries; then the queue retries the job |
| 400 | bisect the batch; the document that still fails gets `embed_failed_at` |
| Lexical-only | a 6-hour sweep (assumed) publishes `pending` documents without a vector; a later vector bumps `ingest_seq` (03 §3.5) |
| Writes | `doc_embeddings` `ON CONFLICT (document_id) DO UPDATE` with `input_tokens`, `source_sha256`, `source_simhash64`; `search_docs.space_id` and `code`; then publish, taking the clock first (03 §3.4). One transaction, in which 03 §3.10's locking read drops two kinds of document: one deleted since the request, and one whose `body_sha256` changed, which stays unembedded and is taken again. The rest of the batch is written |
| `input_tokens` | the document's share of the batch's reported usage, in proportion to local token counts |
| Spend row | one `spend_calls` row a batch, feature `embed_documents` |
| Budget | before each batch, check `voyage_month`, `variable_month` and, except while a backfill is open (4.14), `voyage_day`, and commit the cost to the budgets so checked; a refusal stops embedding and alerts, and the documents go lexical-only. The order when money runs short is rerank, then query embedding, then this queue (05 §5.11) |
| Free tokens | `instance_state.voyage_free_tokens_remaining` is seeded at deploy with what is left of the account's 200,000,000 (10 §10.4; evaluation spends from the same allowance) and falls by each batch's reported usage; a missing key reads as 0, so cost is never under-counted. Cost accrues at $0.02 per million only after it reaches 0. The allowance is assumed to be one-time |

A crash pays again for at most one batch. A full re-embed of the corpus costs 371 M tokens, $7.41 (derived, 13_D2); the
switch rules are 05 §5.3.

## 4.13 Batches, restart and counters

**The batch transaction (P5)** is one transaction: fence the job (03 §3.8); take the rights lock shared and then re-read
the active suppressions and the outlets' flags, dropping or restricting documents by what they now say (02 §2.8); insert
`documents`, `document_texts`, `search_text`, `search_docs` (`listable` false) and, while rung 3 is on, `dedup_sketches`
and review pairs; write group changes; add the counters; set `resume_offset`; commit. A batch is one segment of 4.4.

| Failure | Behavior |
|---|---|
| worker killed mid-segment | the lease expires, the job is reclaimed at generation + 1 and resumes at `resume_offset`; at most 64 MiB are read again |
| stale worker commits | its fence touches 0 rows and it rolls back |
| record seen twice | same `document_id`; `ON CONFLICT (url_key_hash) DO NOTHING`; a real recapture goes to rung 0 |
| listing read twice | unique `ingest_files.path`, and the job's natural key is the path |
| extraction child crashes or hangs | 4.6 |
| Voyage down or over budget | lexical-only after 6 h; a late vector bumps `ingest_seq` |
| database restored | restore gate (03 §3.11); ingest resumes from the restored cursors with the same ids |
| object changed at the source | `failed`, `object_changed`, alert (4.4) |
| no registry version stored | the job fails `registry_missing` and the file is untouched; `backfill reset` queues it again (02 §2.4, 4.14) |

**Counters** are `ingest_files.counters` (one JSON object a file), exported under the same names as metrics (09 §9.11):

| Group | Keys |
|---|---|
| reading | `captures`, `payload_too_large`, `parse_fail`, `extract_error` |
| pre-filter | `allowlisted`, `denylisted`, `crawl_blocked`, `unlisted` |
| admission | `not_english`, `too_short`, `stale`, `suppressed`, `index_no`, `admitted` |
| content | `guard_fail`, `teaser_wire`, `teaser_paywall`, `teaser_metered`, `teaser_registration`, `teaser_adapter`, `teaser_extraction` |
| rights | `deny_outlet`, `deny_page_signal`, `deny_adapter_rights`, `deny_suppression`, `deny_operator` |
| dedup | `rung0_identical`, `rung0_cosmetic`, `rung0_material`, `rung1`, `rung2`, `rung3`, `common_source_overlap`, `review_pairs` |
| cost | `cpu_stream_ms`, `cpu_filter_ms`, `cpu_extract_ms`, `cpu_guard_ms`, `cpu_sketch_ms` |

A file's counters are added to, never replaced, and are part of the batch transaction, so a resumed file counts each
record once.

## 4.14 Backfill and throughput on the VM

**The backfill** fills the window once before launch, and again after a restore whose corpus is behind (03 §3.11).

| Item | Rule |
|---|---|
| Scope | every listed file whose name time lies within `window_days` of the start (1,071 files, about 1.15 TB at the default `window_days`: files counted, bytes derived) |
| Skipped before extraction | a document whose head's date shows it is already out of the window |
| Seeding | `es-admin backfill seed` (08 §8.12) writes the files and their jobs at priority 100, records the two polled months' files outside the window as `skipped` (`before_window`), and then enables the `ccnews_list` schedule; the first poll therefore adds no old file at priority 10. It refuses while no registry version is stored (02 §2.4) |
| Reset | `es-admin backfill reset` (08 §8.12) returns every file inside the window that is `done`, `processing` or `failed` and was either read before the first registry version was loaded or is the current origin of no stored document, or that is `listed` with its job absent, `failed` or `dead`, to `listed`, offset 0 and counters `{}`, and queues its job afresh. Such a file outside the window that is unfinished is recorded `skipped` (`before_window`) instead. A `skipped` file, a cancelled job and a read in flight under a live lease are left alone. It refuses while no registry version is stored. It serves the cold path (03 §3.11.3) and files read before the registry (Q-110) |
| Order | newest file first, so recent weeks become searchable first |
| Concurrency | two streams and two extraction children before launch; one and one afterwards |
| Embedding | about 371 M tokens: $3.41 after a full free allowance, about $5.10 after the evaluation snapshot's share of it, at most $7.41 (derived, 10 §10.4) |
| Money | while a backfill is open, batches are neither checked against nor committed to `voyage_day`; `voyage_month` and `variable_month` bind as always (10 §10.4) |
| Duration | about 20.5 h (derived; figures in 10 §10.3), which needs 15.6 MB/s sustained (assumed) |
| Open | from the seed until every backfill file is `done`, `skipped` or `failed`, nothing is `pending`, and no document of those files awaits a first vector (`embed_failed_at` excepted) |
| Done | open ends with no `failed` file. A `failed` file is re-run (`backfill seed --file <path>`) or recorded as skipped (`ingest-file skip <path>`) by the operator. The launch gate waits for it (11 §11.9) |
| Recovery | re-run from the restored cursors; results are identical |
| Over 72 h | the launch gate waits; the VM is not resized without an operator ruling (Q-43) |

The backfill command is also used when a file must be read again. Results do not depend on file order, with the two
exceptions stated in 4.9.

**Throughput.** The model is 12.3 CPU-seconds a file plus 47 ms an allowlisted page, measured on a laptop CPU, times
1.5 for an e2-standard-2 vCPU (assumed, 1.0–2.5).

| Work | Steady, a day | Evidence |
|---|---|---|
| Download | 12.3 GB | derived |
| Adapter CPU | about 1,255 CPU-seconds, 0.7% of 2 vCPUs (the whole VM load is 10 §10.3) | derived |
| Database CPU | 2–3 CPU-minutes | measured insert and publish (08_C3 F12) × 1.5 |
| Voyage | 11,800 documents × 349 tokens | derived |

A fixture benchmark (REQ-C3-19) runs on the deployed VM and replaces the factor. It prints CPU per file and per page
for the recorded fixture. A difference of more than 2× changes the figures of 10 §10.3, not this part.

## 4.15 Harvested rules applied by other parts

These requirements are numbered in this part because they were harvested together. Their contract lives where the table
says; the final text is the row in 4.16.

| Id | Rule | Implemented in |
|---|---|---|
| A3-03 | copies are clustered as stars and collapsed after filters | 05 §5.5 |
| A3-04 | removals, eligibility and window inside every candidate query | 05 §5.4, §5.9; 03 §3.5, §3.6; 06 §6.2, §6.8 |
| A3-05 | reciprocal-rank fusion, tie-break and reserved quota | 05 §5.6 |
| A3-06 | no result on a compressed score alone | 05 §5.3; 10 §10.9 |
| A3-07 | every vector names its space | 05 §5.3 |
| A3-10 | `prompt_rights` on the one Claude function | 06 §6.1; 02 §2.5 |
| A3-11 | no response carries article text | 02 §2.1 |
| A3-12 | citations are server pack ids; abstain without evidence | 06 §6.3, §6.4 |
| A3-13 | article text is untrusted data | 06 §6.11 |
| A3-14 | reserve the worst case, then settle | 06 §6.9 |
| A3-15 | an append-only usage ledger with derived counters | 03 §3.9; 08 §8.6 |
| A3-16 | `Idempotency-Key` semantics | 01 §1.8; 03 §3.9 |
| A3-18 | monitors on the ingest sequence with a seen-set | 07 §7.2 |
| A3-19 | signed webhooks behind an SSRF guard | 07 §7.5, §7.6 |
| A3-20 | `/v1` conventions | 01 §1.4, §1.6, §1.7 |
| A3-21 | wire-shape snapshots | 01 §1.4 |
| A3-22 | MCP façade | 07 §7.10, §7.11 |
| A3-23 | key storage, rotation, revocation | 08 §8.3 |
| A3-24 | deadlines and disclosed degradation | 05 §5.11; 06 §6.7 |
| A3-26 | holdout and chronological splits | 10 §10.7, §10.8 |
| A3-27 | restore re-applies removals | 03 §3.11 |
| A3-30 | `provenance` and `derivation` labels | 01 §1.9; 06 §6.12 |

## 4.16 Requirements

| Id | Level | Stage | Requirement | Acceptance | Source |
|---|---|---|---|---|---|
| REQ-A1-01 | MUST | M0 | The CC-NEWS poller discovers files only from the monthly `warc.paths.gz` listings, reading the current and the previous month. Each file is immutable and recorded once processed. HTTP 503 is retried with exponential backoff at no more than about 3 requests a second. | A recorded fixture with a month boundary and an injected 503 processes every file exactly once. | 01_A1; 4.3 |
| REQ-A1-02 | MUST | M0 | Ingest filters records by registrable domain against the admitted-outlet list before any HTML parsing, then confirms English by language detection. | On a recorded WARC fixture, non-admitted domains are never passed to the extractor. | 01_A1; 4.5 |
| REQ-A1-03 | MUST | M0 | A document's publication date follows the rungs of 4.7, with its basis recorded; a rung more than 24 h after `crawled_at` is skipped. Admission uses that date and `window_days`; a stale date is rejected. | Fixtures for each source, a future-dated rung that is skipped, and a stale rejection, at `window_days` 90 and 60. | 01_A1; 08_C3 D6; 17_F2 X7; 18_F3 |
| REQ-A1-04 | MUST | M0 | The document identity key is the adopted `rel=canonical` of 4.8, else the fetched URL, normalized. The fetched URL is kept. | A fixture whose canonical differs from the fetched URL is stored once, under its canonical. | 01_A1; 08_C3 D7 |
| REQ-A1-05 | MUST | M0 | Raw HTML is not stored. Each document records its source WARC filename, record offset, record length and WARC-Date. | The schema has no HTML column; re-extraction at the recorded offset reproduces the text hash. | 01_A1; 4.11 |
| REQ-A1-06 | MUST | M0 | Every document carries an exact-text hash and a 64-bit Simhash over the ported prose shingles with a fixed seed. Near duplicates are pairs at Hamming distance ≤ 3. They are stored and clustered, not dropped. | The same wire story on three domains forms one cluster. | 01_A1; 08_C3 D8 |
| REQ-A1-07 | MUST | M0 | Per-document detection reads `tdm-reservation` (HTTP header and meta) and `noai` and `noimageai` (meta robots, named-bot meta, `X-Robots-Tag`) and records each with its channel. Only `ai-input=no`, an RSL prohibition and a page `noai` exclude a document from LLM input; `tdm-reservation` and `noimageai` are recorded only. | One fixture per channel: `noai` denies, TDMRep allows and is recorded. | 01_A1; Q-34; 08_C3 D9 |
| REQ-A1-08 | SHOULD | spec | The worksheet uses 11,800 unique US documents a day, 1.06 M in the window at the default `window_days` (0.94–2.0 M), 06_C1's metadata bytes (800 B heap, 245 B indexes), 13_D2's per-document bytes, and 12.3 GB a day of download. | `assumptions.csv` rows cite their note and evidence class. | 01_A1; REQ-C3-22; REQ-C1-28; 13_D2 D1 |
| REQ-A1-09 | SHOULD | M4b | Public documentation states that CC-NEWS coverage is roughly 3 hours behind publication at the median, up to a day at p95, and excludes publishers who block Common Crawl's crawler. | The docs page contains both statements. | 01_A1; 08 §8.9 |
| REQ-A1-10 | SHOULD | M0 | Ingest logs per-file counts (captures, admitted, English, extracted, duplicates, opt-outs, stale) so the shares of 4.1 can be measured again. | A metrics test asserts the counters after a fixture. | 01_A1; 4.13 |
| REQ-A3-01 | MUST | M0 | URL canonicalization ports `url_canon/1` rule for rule (4.8), and every document stores the canonicalizer version. | The ported `UrlCanonicalizerSpec` cases give identical outputs. | 03_A3; 08_C3 D7 |
| REQ-A3-02 | MUST | M0 | Dedup runs the `dedup@1` ladder of 4.9 with its seeds as versioned configuration. Rung 3 is off by `dedup.rung3_enabled`; when on it compares only cross-outlet pairs and records review pairs, never linking them. Guard-failed documents use title and description. | Fixtures: mirror (exact); with rung 3 on, reprint with comments (containment), trimmed wire copy (near duplicate) and two originals sharing a long quote (`common_source_overlap`); with it off, no pair is compared and no sketch or review pair is written; the same inputs give the same fingerprints across runs. | 03_A3; 08_C3 D8; Q-81, Q-86 |
| REQ-A3-03 | MUST | M1 | Near-duplicate copies are clustered as stars around an elected canonical and collapsed after filters and before ranks; copies are kept, never dropped. | A query filtered to a syndicating outlet returns that outlet's copy; a story on 20 outlets takes one rerank slot. | 03_A3; 05 §5.5 |
| REQ-A3-04 | MUST | M1 | Removals, LLM-ineligibility where it applies, the `window_days` window and every request filter are applied inside each candidate query before its top-k cut, and re-checked at hydration and on every cache read. Ask's under-fill re-run filters `ai_input` and `NOT teaser_only` inside the candidate query. | A property test on random candidate lists finds no ineligible item holding a rank; remove-then-read turns a cached hit into a miss. | 03_A3; 09_C4 D2; 17_F2 X28; 18_F3 |
| REQ-A3-05 | SHOULD | M1 | Lexical and dense lists are fused by reciprocal rank (k = 60) with a deterministic tie-break and a reserved quota per list in the rerank window. | A rare identifier that only lexical search finds, at rank 3, reaches the rerank window. | 03_A3; 05 §5.6 |
| REQ-A3-06 | MUST | M1 | No result is returned on a compressed (binary or int8) score alone; a quantized path ships only after the retention ratio ρ ≥ 0.97 on the golden set. | A trace shows an exact rescoring step for every returned candidate; the ρ report exists for the shipped configuration. | 03_A3; 05 §5.3 |
| REQ-A3-07 | MUST | M1 | Every vector carries a `space_id` (model, dimension, output type, input-template version); a query uses one space; a model change is a full re-embed and a one-transaction switch. | A query encoder whose space differs from the stored vectors' is refused. | 03_A3; 05 §5.3 |
| REQ-A3-08 | SHOULD | M0 | A new capture of a known `url_key` is classified identical, cosmetic (Simhash distance ≤ 3) or material against the capture last embedded; only material change re-embeds and invalidates the summary cache. | Fixtures for each class; the Voyage call count stays flat on a cosmetic recapture. | 03_A3; 4.9 |
| REQ-A3-09 | MUST | M0 | Rights signals (`Content-Signal`, TDMRep with meta over header, RSL) are parsed per page and per registry row and composed most-restrictive per axis, each axis from its own signals. Named AI-crawler groups, TDMRep and `use=` are recorded only. The effective permission resolves document → outlet → rights-class default, fail-closed. | The ported parser cases; an unclassified outlet resolves `ai_input` to deny. | 03_A3; Q-34; Q-42; 08_C3 D9 |
| REQ-A3-10 | MUST | M3 | The one function that calls Claude requires a `prompt_rights` argument (per-block attributions or an explicit no-document declaration) and refuses before any budget reservation if it is missing, empty or contains a deny. | A CI check fails on a call path without it; a fixture with one opted-out document is refused with no provider call. | 03_A3; 06 §6.1 |
| REQ-A3-11 | MUST | M1 | No response field carries article text, and no configuration raises this (K4). | The schema test of REQ-B2-01 and the canary of REQ-B2-02. | 03_A3; Q-40; 02 §2.1 |
| REQ-A3-12 | MUST | M3 | Answer citations resolve to server-issued context-pack ids; unresolvable markers and links are removed; with no usable evidence the server answers "insufficient evidence" without calling Claude. | A fabricated marker is stripped; an empty retrieval makes no Claude call. | 03_A3; 06 §6.3, §6.4 |
| REQ-A3-13 | MUST | M3 | Article text in prompts is delimited untrusted data under a policy prompt that precedes any caller text. | A prompt-injection fixture does not change the system behavior or the cited set. | 03_A3; 06 §6.11 |
| REQ-A3-14 | MUST | M3 | Before each Claude call the worst-case cost (thinking counted as output) is reserved against `llm_day`, `llm_month` and `variable_month` in one transaction (06 §6.9); the call is refused if any would be exceeded; the reservation settles from reported usage. The account's unit quota is taken separately before it and refunded when the reservation fails (06 §6.10). | A concurrency test at the cap boundary never exceeds it; settled ≤ reserved on every call; a refused reservation leaves the unit quota unchanged. | 03_A3; 09_C4; 17_F2; 06 §6.9, §6.10 |
| REQ-A3-15 | MUST | M3 | Usage is an append-only ledger with a deterministic dedup id and no request content; counters are derived and rebuildable; quota checks read the durable counter; unserved (non-2xx) calls never count, except a summary 409 after its own paid call (01 §1.11). | Rebuilding counters from the ledger reproduces them; a 4xx without a paid call leaves usage unchanged. | 03_A3; 03 §3.9; 06 §6.8 |
| REQ-A3-16 | MUST | M3 | Every mutating POST accepts `Idempotency-Key` with Episteme's semantics (replay; 422 on a different body; 409 while in flight; 24 h retention), stored per REQ-F2-09. | A chaos test that retries creates through injected timeouts, and through a kill between the resource's commit and its record's completion, yields one resource. | 03_A3; 15_E1 D2; Q-65; 17_F2 |
| REQ-A3-17 | MUST | M0 | Background work runs from a Postgres-backed queue with leases and generation fencing; every step is idempotent on a natural key; a cancel or disable is read by the next step. | Kill a worker mid-batch and restart: each document is ingested and embedded once. | 03_A3; 4.2; 03 §3.8 |
| REQ-A3-18 | MUST | M4a | Monitors evaluate on the ingest sequence, not wall-clock windows, and keep a per-monitor seen-set so no document is delivered twice. | A late-ingested match is delivered once; a replayed evaluation delivers nothing new. | 03_A3; 07 §7.2 |
| REQ-A3-19 | MUST | M4a | Webhooks are HMAC-SHA256 signed with a per-monitor secret shown once; URLs must be https without user info; the SSRF guard runs at creation and after DNS resolution at send time. | Private, loopback, link-local and metadata addresses, and a DNS name that resolves to one, are refused. | 03_A3; 07 §7.5, §7.6 |
| REQ-A3-20 | MUST | M1 | `/v1` follows Episteme's conventions: a dated `Episteme-Api-Version` header with current and N−1; at least 180 days of deprecation with `Deprecation` and `Sunset`; RFC 9457 problems under `https://episteme.live/problems/` with `request_id` and `api_version`; Relay cursor pagination (`first` 25 default, 100 maximum; on search and similar 10 and 25); `{data}` envelopes. | Contract tests from the OpenAPI document. | 03_A3; 01 §1.4–1.7 |
| REQ-A3-21 | SHOULD | M1 | CI commits a wire-shape snapshot per dated version and fails on a breaking diff without a new version. | A planted field removal fails CI. | 03_A3; 01 §1.4 |
| REQ-A3-22 | MUST | M4a | Each MCP tool is a façade over exactly one `/v1` endpoint with the same scope, metering and envelope, with explicit annotations (07 §7.10), compact text in `content` and the `/v1` body in `structuredContent`, and an `Origin` allow-list. | One request through MCP and REST produces the same usage row, and `structuredContent` equals the `/v1` body. | 03_A3; 10_C5 D14 |
| REQ-A3-23 | MUST | M4b | API keys are revealed once, stored as a hash of the secret plus a display prefix, scoped, rotatable with a dual-active grace window, and revocable with immediate effect. | The secret cannot be read back; a revoked key fails on its next request. | 03_A3; 08 §8.3 |
| REQ-A3-24 | SHOULD | M1 | While serving a request, each external call has a deadline and at most one bounded retry; a Voyage failure degrades search to lexical-only or no-rerank with a disclosure in the response; filters and removals never degrade. Background embedding follows 4.12 instead. | Fault injection for embedding and rerank failures. | 03_A3; 05 §5.11 |
| REQ-A3-25 | MUST | M0 | Dates name their clock: publication date from the ranked evidence of 4.7 with the crawl date as the last rung, never null and always the window date; capture time from the WARC record; ingest time from the system. HTTP `Last-Modified` is never the publication date. | Fixtures per evidence family and a no-date page. | 03_A3; 08_C3 D6; 17_F2 X7 |
| REQ-A3-26 | SHOULD | M1 | Golden sets use an outlet holdout plus a chronological split over a frozen corpus snapshot. An LLM judge labels only after the calibration against a model-labelled reference (Q-56), and its labels are always reported as "model-labelled, not human-validated". | The evaluation plan shows the split fields and the calibration report. | 03_A3; 15_E1 D2; 18_F3 |
| REQ-A3-27 | MUST | M4c | A restore re-applies the removal set before the restored database serves any request. | A drill with a removal made after the backup does not serve the removed document. | 03_A3; 03 §3.11 |
| REQ-A3-28 | SHOULD | M0 | Extraction uses trafilatura 2.0.0 with the immutable `default-v1` parameters; a changed parameter set is a new `config_id`; CI runs the benchmark gate (mean F1 ≥ 0.928, at most 2% of pages below 0.5). | The CI gate result is committed for each `config_id` in use. | 03_A3; 4.6 |
| REQ-A3-29 | MUST | M0 | The document-source adapter interface accepts a sequenced, at-least-once source: it persists a cursor, dedupes on the source sequence, and upserts by `url_key`, so Episteme's change feed can replace or join CC-NEWS without a schema change. | Tests run a fake change feed alongside the CC-NEWS source. | 03_A3; 15_E1 D2; 03 §3.12 |
| REQ-A3-30 | SHOULD | M2 | Fact-asserting responses carry Episteme's public `provenance` member; an AI summary is labeled `derivation: generated`. | A schema test on the documents endpoint. | 03_A3; 01 §1.9 |
| REQ-C3-01 | MUST | M0 | Ingest splits at the port of 03 §3.12: adapter stages S1–S4, pipeline stages P1–P6 that take only `Observation`s (4.2). | REQ-C1-20's suite runs P1–P6 on a recorded WARC and on a fake change feed; no pipeline module imports warcio or lxml. | 08_C3 D1 |
| REQ-C3-02 | MUST | M0 | The poller follows 4.3 (hourly, two months, validated lines, unique insert, conditional GET, at most 3 requests a second, backoff). | Recorded listings across a month boundary plus an injected 503 enqueue each file once; a bad line is counted. | 08_C3 D2 |
| REQ-C3-03 | MUST | M0 | The reader follows 4.4 (`Range` plus `If-Range` segments, a resume offset per batch, 200 instead of 206 fails the file, 16 MiB cap, nothing on disk). | A fixture server: kill after segment 2, resume, identical rows; a changed ETag fails the file; no temporary file appears. | 08_C3 D3 |
| REQ-C3-04 | MUST | M0 | The registry pre-filter (host, `www.`, pinned-suffix-list domain) runs before parsing and counts each outcome. No ledger of unlisted domains is kept (Q-51). | Extractor calls equal the allowlisted count on a mixed fixture. | 08_C3 D4; Q-51 |
| REQ-C3-05 | MUST | M0 | Admission follows 4.5, with `published_at + search_window() > now() + 1 h` as the window rule; each rejection is counted under its first failing reason. | One fixture per reason, at `window_days` 90 and 60. | 08_C3 D4; 18_F3 |
| REQ-C3-07 | MUST | M0 | `trafilatura==2.0.0` with `default-v1`, hash-locked; `extraction_vid` on every document; the benchmark gate in CI for every vid in use. | A committed gate result per vid; a version change without a new vid fails. | 08_C3 D5 |
| REQ-C3-08 | MUST | M0 | The content-quality guard of 4.6 runs on every body; a failure gives `teaser_only` with reason `extraction`. | A recorded menu-only video page fails and stores no body; an article passes. | 08_C3 D5 |
| REQ-C3-09 | MUST | M0 | The extraction child runs as 4.6 says: spawned with an empty environment, under the audit hook, with memory and CPU limits and recycling, in the `extract` service of 03 §3.1; a poison record is skipped with its offset. | `socket.connect` in the child is refused; with the hook disabled, opening any secret path and connecting out both fail; a looping fixture is killed and counted; the environment holds no secret. | 08_C3 D5; 4.6 |
| REQ-C3-10 | MUST | M0 | Metadata and named clocks follow 4.7, including the named-meta date rungs and `first_seen_at` from the first capture. | Fixtures for each date source, naive, date-only, future-dated, URL and crawl cases; a backfilled fixture keeps its WARC-Date. | 08_C3 D6 |
| REQ-C3-11 | MUST | M0 | `url_canon/1` per 4.8, as one function for ingest and EP-03. | The ported `UrlCanonicalizerSpec` cases match; EP-03 resolves a tracking-parameter URL. | 08_C3 D7 |
| REQ-C3-12 | MUST | M0 | The dedup ladder per 4.9: `dedup@1` seeds as configuration, rung 3 off at launch and cross-outlet only, stars and the election key, the teaser and guard rules, review pairs recorded and never linked. | An AP story on three stations forms one group; menu pages and one outlet's template pages do not link; with rung 3 on, a quote-sharing pair does not link and a review pair writes a row. | 08_C3 D8; Q-81, Q-86 |
| REQ-C3-13 | MUST | M0 | Rights follow the table of 4.10, with raw signals stored with channel and time and no publisher fetch. | Table-driven fixtures (TDMRep → allow and recorded; `noai` → deny; `search=no` → not ingested); an egress test allows only Common Crawl and the services of 03 §3.1. | 08_C3 D9 |
| REQ-C3-14 | MUST | M0 | Teaser-only documents have no text row and are embedded on title plus description. | An AP-dateline fixture's body canary never reaches the fake Voyage client. | 08_C3 D9 |
| REQ-C3-15 | MUST | M1 | Embedding per 4.12: blocked until the opt-out is recorded, the 512-token input of 05 §5.3, batch limits, pacing, retries, 400 bisection, idempotent writes to `doc_embeddings` (`ON CONFLICT (document_id)`), spend rows, the free-token counter, and the budget stop. | Fake-client tests for each behavior; a second run over the same documents writes no second row. | 08_C3 D10; 07_C2 D4; 17_F2 X2 |
| REQ-C3-16 | MUST | M0 | Each batch commits in one fenced transaction with rows, counters and resume offset (4.13). | A killed-and-resumed run equals an uninterrupted one in rows, ids and counters. | 08_C3 D12 |
| REQ-C3-17 | MUST | M0 | The per-file counters of 4.13 are stored and exported as metrics; there is no candidate counter. | A metrics test after a fixture run. | 08_C3 D12; Q-51 |
| REQ-C3-18 | MUST | M4c | The backfill per 4.14, over `window_days` of files, with progress reporting; the launch gate waits for it. | A three-file recorded backfill gives the same rows forwards and backwards, outside the two exceptions of 4.9. For those: a recaptured `url_key` ends with the later capture's text and the earliest `first_seen_at` in both orders (its id may differ), and a document that matches two groups joins one and never merges them. | 08_C3 D11; 18_F3; S-158 |
| REQ-C3-19 | MUST | M4c | A fixture benchmark prints CPU per file and per page on the deployed VM; the worksheet takes its output. | The runbook records the VM's numbers. | 08_C3 D13 |
| REQ-C3-20 | SHOULD | M1 | `freshness.ingested_through` and the 6-hour `ccnews_stalled` alert (4.3). | Clock fixtures. | 08_C3 D2 |
| REQ-C3-21 | SHOULD | M0 | Registry version 2 adds `marketbeat.com` to the denylist (Q-31) and changes nothing else. | The row exists; the in-scope count stays 426. | 08_C3 D4; 15_E1 D2 |
| REQ-C3-22 | MUST | spec | The worksheet uses: 11,800 documents a day; 1.06 M (0.94–2.0 M); 71.1% full text; 349 tokens a document; 12 s a file plus 47 ms an allowlisted page × 1.5 (assumed). | `assumptions.csv` rows cite 08_C3 with their evidence classes. | 08_C3 F2, F5, F10, F11; 13_D2 |
| REQ-C3-23 | MUST | spec | The synthesis records the dispositions of 4.10 for REQ-B2-08, -09, -11, -12, -13, REQ-A2-06, -07 and REQ-A1-07, and drops REQ-A1-04's `og:url` fallback. | The requirement index shows them. | 08_C3 D9; Q-42 |
| REQ-C3-24 | SHOULD | M1 | Single-record reads serve put-back: the location comes from `suppressions.origin_path`, `origin_offset` and `origin_length` for removed documents, and from `documents.origin_*` otherwise. There is no late admission (Q-51). | A lift-and-re-ingest fixture. | 08_C3 D3; 17_F2 X23; Q-51 |

**Withdrawn**

| Id | Was | Reason → replacement |
|---|---|---|
| REQ-C3-06 | SHOULD, M4 | void: no candidate ledger, daily report or late admission; the registry is frozen at 426 in-scope rows until the Episteme adapter (Q-51, 17_F2, 18_F3) → none |

**Open items**

| Item | State | Resolved at |
|---|---|---|
| VM CPU factor 1.5 and the 15.6 MB/s backfill rate | assumed | REQ-C3-19, M4c |
| tokens a document (349) and the free-token balance left after evaluation | derived | `doc_embeddings.input_tokens`, M1 and M4c |
| whether the 200 M allowance renews | UNVERIFIED | Voyage usage page, after the first month |
| the 6-hour sweep delay | assumed | first month of operation |
| `dedup@1` thresholds and the MinHash band | unvalidated; rung 3 is off | REQ-D3-27, before rung 3 is switched on |
| trafilatura 2.4.0 on the gate | unmeasured | only if an upgrade is wanted |
| corpus share across seasons and other outlets' recall | unmeasured outside the sample week | REQ-D2-07, M4c |
| metered false positives on Future plc pages (2.2% of documents) | measured, cause unproven | a later `rights_vid`, not before launch |
| 82 hosts whose robots file was INACCESSIBLE | the registry class governs | unchanged (Q-42) |
