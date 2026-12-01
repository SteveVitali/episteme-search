# 02_A2 — US outlet scope and rights classes

**Stream:** A
**Ledger rows covered:** A2
**Researched:** 2026-12-01
**Author:** row worker
**Depends on notes:** none (A1 runs in parallel; this note measured its own CC-NEWS sample)
**Confidence overall:** medium. The rights rules come straight from Episteme-r2's code and ADRs, and the robots.txt survey covers 437 domains. But the US-news measurement rests on one CC-NEWS file (about 3 hours, 23,633 pages) labelled by hand by one worker.

## Summary

- **Data file.** [`data/us-outlets.csv`](data/us-outlets.csv) holds 439 rows, one per domain:
  - 174 come from Episteme-r2's vetted pilot list: 119 news outlets and 55 federal government sites.
  - 258 are US-news domains labelled in the CC-NEWS sample.
  - 7 are denylist entries for aggregators and platforms.
  - 3 are wire agencies. Of these, AP is also a pilot row, and Reuters and UPI are added as wire rows.
  - Each row carries its scope (national, state, local, wire, government), whether it is in scope, where the entry came from, its rights class (`llm_input_ok` or `metadata_only`) with the evidence, and the robots.txt signals read on 2026-12-01.
- **What counts as "US news".** A document counts when **its host is on that allowlist and the document is in English**. The heuristics that need no list fail:
  - Dropping foreign ccTLDs and keeping English pages keeps 98% of US news, but only 41% of what it keeps is US news.
  - Two aggregators and one content farm alone are 2,635 of the 23,633 pages (11%).
  - `en-US` locale tags are WordPress defaults, and they mark Indian and Nigerian sites as readily as US ones.
- **The pilot list and CC-NEWS barely overlap.**
  - 60 of the 103 pilot news outlets with a readable robots.txt disallow `CCBot`. None of those 60 appears in the sample.
  - Only 10 pilot domains appear at all, and they are 11% of the sample's US-news pages.
  - 17 of 25 major national US outlets disallow CCBot. They include the NYT, WaPo, CNN, Fox News, NBC News, AP and USA Today.
  - What CC-NEWS actually carries is local TV, public radio, sports, trade and long-tail sites.
- **Opt-outs are rare in what CC-NEWS carries.**
  - In the sample's 3,103 US-news pages: no `Content-Signal`, no `noai`, and `tdm-reservation` on 4 pages from 1 outlet.
  - Among the 313 robots.txt files read, 2 reserve `ai-input` (The Atlantic, Cook Political Report). Neither is in CC-NEWS.
  - The restrictions that matter in practice apply per document:
    - AP and other wire copy on member sites: 4.9% of in-scope US-news pages.
    - Paywall or registration markers: 1.8%.
  - About 93% of in-scope US-news pages can feed LLM input.

## Method and sample

| Item | Value | Evidence class |
|---|---|---|
| CC-NEWS listing read | `https://data.commoncrawl.org/crawl-data/CC-NEWS/2026/11/warc.paths.gz` (341 files in November, 8–13 per day, mean ≈ 11.4 per day) | measured, 2026-12-01T17:26:51Z |
| File parsed | `crawl-data/CC-NEWS/2026/11/CC-NEWS-20261130233832-00136.warc.gz`, 1,073,775,649 bytes, downloaded 2026-12-01T17:26:57Z–17:28:46Z | measured |
| Records | 47,289 WARC records, 23,644 responses, **23,633 HTML 200 pages**; WARC-Date 2026-11-30T23:38:31Z → 2026-12-01T02:30:00Z | measured |
| Parsing | `warcio` 1.8.2 in a scratch virtual environment; regex extraction of `<html lang>`, meta tags (og:locale, og:site_name, geo.region, robots, `tdm-reservation`, `Content-Signal`), WARC-preserved HTTP headers (`X-Robots-Tag`, `Content-Signal`, `tdm-reservation`, `Content-Usage`, `Content-Language`, `Link`), JSON-LD (types, publisher and author names, `isAccessibleForFree`, `hasPart`, address country and region, `inLanguage`). Wire and paywall detection mirror Episteme-r2's `src/main/scala/com/episteme/extraction/AccessRouting.scala`, plus the AP copyright footer from `docs/research/R2-F7-FU2_wire-terms.md`. Registrable domains come from the bundled Public Suffix List snapshot in `tldextract` 5.4.0. | method |
| Ground truth | The row worker labelled all 478 English, non-foreign-TLD domains as US news (with scope), non-US (with country) or not news (aggregator, platform, content farm, brand, team or league, music-format radio, lifestyle, unknown). Four US non-English outlets (worldjournal.com, americateve.com, laopinion.com, elnuevodia.com) were labelled too. All other domains count as non-US. The labels are judgment from the domain, the site name and general knowledge; no pages were fetched for labelling. | assumed (judgment) |
| robots.txt survey | One `GET https://<domain>/robots.txt` per domain for 437 domains, at about 3 requests per second, with the user agent `EpistemeSearchResearch/0.1 (one-time robots.txt policy survey; no article fetches)`, 2026-12-01T17:40:55Z–17:43:34Z. 87 TLS handshakes failed before any HTTP exchange. Those were retried once with curl at 17:44Z, and 10 succeeded. Reuters and UPI were read at 17:46:28Z. Parsing follows Episteme-r2's `src/main/scala/com/episteme/acquisition/RobotsTxt.scala` (its 24 AI-crawler tokens; a group counts as disallowing when it has `Disallow: /` and no root `Allow`), with `License:` lines as in `src/main/scala/com/episteme/pipeline/robots/RightsInputs.scala`. | measured |
| Cost | No paid API calls. About 1.07 GB of free download, plus 439 small robots.txt reads. | measured |

Only one file is in the sample, from the US evening (18:38–21:30 US Eastern). Per-day volumes are A1's to measure. The shares below are shares of this file.

## Findings

### F1 — US news is about 13% of a CC-NEWS file, and mostly local

**Claim:** The file holds 3,103 US-news pages from 268 domains, 13.1% of its 23,633 pages. By pages, 58% are local, 36% national and 6% state.
**Status:** PARTIALLY VERIFIED (one file; hand labels)
**Evidence:**
- Of the 23,633 pages, the labels give 3,103 US news, 16,197 non-US and 4,333 not news.
- The 268 US-news domains split by scope as follows:
  - local: 177 domains, 1,797 pages;
  - national: 71 domains, 1,111 pages;
  - state: 20 domains, 195 pages.
- Local means mainly Scripps, Cox and Gray TV stations and NPR member stations.
- National is led by CBS News (209), CBS Sports (172), SI (139), Heavy (84) and Law360 (65).
- The pages are well formed: 97% have an og/meta description, 95% an `og:site_name`, 79% a publication date (JSON-LD or `article:published_time`) and 74% NewsArticle JSON-LD.
- Derived: 3,103 pages × about 11.4 files per day ≈ 35k US-news pages per day. This is an order of magnitude only; A1 owns the real number.
**Retrieved:** 2026-12-01T17:37:37Z (parse complete); labels 2026-12-01T17:47Z
**Implication for the spec:** Users should expect a local-news-heavy corpus. The capacity worksheet (D2) should take A1's multi-file per-day US count, with this file as a cross-check. Scope (national, state, local) is worth carrying as document metadata.

### F2 — The vetted pilot list and CC-NEWS barely overlap, because big publishers block CCBot

**Claim:** 60 of the 103 pilot news outlets with a readable robots.txt (58%) disallow CCBot, and none of the 60 appears in the sample. Only 10 pilot domains appear (343 pages, 11.1% of US-news pages). No US-news domain in the sample disallows CCBot.
**Status:** VERIFIED (robots.txt read today; sample presence measured)
**Evidence:**
- Major national outlets that disallow CCBot:
  - nytimes.com, washingtonpost.com, cnn.com, foxnews.com, nbcnews.com, abcnews.go.com, usatoday.com;
  - axios.com, thehill.com, nypost.com, newsweek.com, apnews.com, bloomberg.com, cnbc.com;
  - huffpost.com, theatlantic.com, businessinsider.com.
- Of 25 major national outlets checked, 17 disallow CCBot. CBS News, LA Times, ProPublica, WSJ, Reuters and Forbes do not. NPR's and Politico's robots.txt could not be read. Only CBS News, LA Times and ProPublica appear in this file.
- The pilot domains present are breitbart.com, cbsnews.com, elnuevodia.com, latimes.com, law360.com, propublica.org, scrippsnews.com, thedailybeast.com, thenation.com and townhall.com.
- 33 readable pilot outlets allow CCBot but were not in this 3-hour file. One file cannot say whether CC-NEWS ever carries them.
- This matches Episteme-r2's own research (`docs/research/R2-F6_open-registries.md` F4): CC-NEWS "lost about half its domains, largely to CCBot blocks", and BuzzStream found 75% of top US/UK news sites block CCBot. Episteme-r2's channel matrix (`docs/build/reports/R2-channel-matrix.csv`, CH-049) therefore excludes CC-NEWS as a seed.
- Common Crawl's CCBot page says to block it with `User-agent: CCBot` / `Disallow: /` (https://commoncrawl.org/ccbot, read 2026-12-01T17:31Z).
**Retrieved:** 2026-12-01T17:43:34Z
**Implication for the spec:**
- Thesis T2 needs this caveat: a CC-NEWS-seeded corpus lacks most mainstream national brands. Answer and search quality should be judged on local, regional and trade news.
- The pilot list's main value here is its rights posture and its names. It is not coverage.
- CCBot's absence also means the CC-NEWS corpus is, by construction, made of publishers who did not opt out of Common Crawl.

### F3 — Heuristic "US news" rules fail; an allowlist is required

**Claim:** Rules that need no list either keep too much non-US and non-news material or miss most US news. A domain allowlist (the CSV) is the only rule here with both high precision and high recall.
**Status:** VERIFIED on this sample (precision and recall against the hand labels)

| Rule (applied per page) | Pages kept | Share of file | Precision (pages) | Recall (pages) | US-news domains kept |
|---|---:|---:|---:|---:|---:|
| R0 everything | 23,633 | 100% | 0.131 | 1.000 | 268 |
| R1 Episteme-r2 pilot domains only | 343 | 1.5% | 1.000 | 0.111 | 10 |
| R2 drop foreign ccTLDs | 15,288 | 64.7% | 0.203 | 1.000 | 268 |
| R3 R2 + page language English | 7,329 | 31.0% | 0.415 | 0.979 | 264 |
| R4 R3 + page tagged `en-US` or US geo | 4,272 | 18.1% | 0.229 | 0.316 | 91 |
| R5 R3 + domain shows no non-US English locale or foreign geo | 7,063 | 29.9% | 0.430 | 0.978 | 263 |
| R6 R3 + call-sign (K/W…) or public-media domain | 1,308 | 5.5% | 0.992 | 0.418 | 122 |
| R7 allowlist (pilot + labelled), any language | 3,103 | 13.1% | 1.000 | 1.000 | 268 |
| **R8 allowlist, English pages only (recommended)** | 3,038 | 12.9% | 1.000 | 0.979 | 264 |

**Evidence:**
- R3's 4,291 false-positive pages are led by modernfix.com (1,230, a content site), newsbreak.com (1,034, an aggregator) and headtopics.com (371, an aggregator). Next come Indian and Nigerian English sites: indiatimes.com 189, newindianexpress.com 78, punchng.com 60, hindustantimes.com 56. substack.com contributes 46.
- R4 does worse than R3, because `en_US` is the WordPress default locale. modernfix.com and newsbreak.com carry it, while most US local stations use `lang="en"`. Only 975 of 3,103 US pages are tagged `en-US`, and 308 carry US geo.
- R6 is a precise discovery signal for local broadcast and public media.
- R7 and R8 are circular on this sample, since the labels define them. Their real recall on other days is unknown (open question 6).
**Retrieved:** 2026-12-01T17:47Z
**Implication for the spec:**
- The ingest filter (C3) admits a page only when its host maps to an in-scope registry row and the page is in English.
- Unlisted English, non-foreign-TLD domains feed a **candidate report**. Each candidate is scored by R6 and by R5's locale and geo evidence, then admitted by review, with a denylist for aggregators.
- R6 matches (99% precision here) may be admitted automatically if the operator wants growth without review.

### F4 — Episteme's rights posture, restated for this project

**Claim:** Under "match Episteme" (D9), only an explicit AI-input reservation, wire copy, a non-free page, or an unparsed licence keeps a document out of LLM input. Robots groups naming AI crawlers are recorded only. A TDMRep reservation affects training only.
**Status:** VERIFIED (read in Episteme-r2's code and ADRs)
**Evidence:**
- **Named AI crawlers.** `docs/adr/ADR-0525-acquisition-access-floor.md` decision 4 rules as follows:
  - (a) "A robots.txt group naming an AI crawler (GPTBot, ClaudeBot, CCBot, Google-Extended, …) is recorded in `rights_signals` and is a **signal only** … It stops neither fetching, storage, embedding nor use in Episteme's AI features."
  - (b) "An explicit `Content-Signal` `ai-input`/`ai-train` value, a TDMRep reservation or an RSL term keeps Round-1 composition: most-restrictive per axis. For an explicit `ai-input=no` that means LLM prompt input is blocked, while storage and the local embedding are unaffected."
  - (c) `LLM-Policy` values are recorded only.
- **TDMRep maps to training only.** `src/main/scala/com/episteme/rights/RightsSignalParser.scala` maps a TDMRep reservation to `aiTrain = deny` alone: "TDMRep reservation is a TDM (training) opt-out → aiTrain=deny (its own axis only)". `Content-Signal` keys `ai-input`, `ai-use`, `ai`, `genai` and `inference` map to the AI-input axis, and RSL prohibits map by the same tokens.
- **Default class.** The default class is `crawled_fulltext` with `aiInput = allow`, `aiTrain = deny` and `redistributeVerbatim = deny` (`src/main/scala/com/episteme/source/RightsUsage.scala`, `RightsClassifier.scala`).
- **Fail-closed gate.** The prompt gate is fail-closed: an `unspecified` or `deny` AI-input becomes `Denied`, and the gateway refuses a request without an attribution or an explicit `no_document_content` declaration (`src/main/scala/com/episteme/rights/AiInputGate.scala`; `docs/adr/ADR-0657-mandatory-prompt-rights-at-the-gateway.md`).
- **Wire copy.** Wire copy on member sites is "link, headline, teaser; no storage" until a licence (`docs/build/planning/2026-10-01_CP-F-decision-packet.md` ruling 5). The wire list `wire-agencies@1` is AP and Reuters (`docs/adr/ADR-0889-…-the-curated-wire-list-….md` DD2). The per-document detector covers AP, Reuters, AFP, UPI and ten more agencies by JSON-LD, byline or dateline (`AccessRouting.scala`). AP's member-site notice says "No Associated Press materials nor any portion thereof may be stored in a computer except for personal and non-commercial use" (`docs/research/R2-F7-FU2_wire-terms.md` F7).
- **Paywalled pages.** A page whose access is not `free` (from JSON-LD `isAccessibleForFree`/`hasPart`, or DOM markers for metered, registration or hard paywalls) keeps "metadata and teaser only", with "only headline and dek embedded" (`AccessRouting.scala`; ADR-0525 CP1-18 (ii)).
- **Public sources.**
  - Cloudflare's Content Signals Policy (https://blog.cloudflare.com/content-signals-policy/, dated 2025-09-24, read 2026-12-01T17:31Z) defines `ai-input` as "inputting content into one or more AI models … retrieval augmented generation, grounding, or other real-time taking of content for generative AI search answers".
  - It defines `search` as "building a search index and providing search results … Search does not include providing AI-generated search summaries".
  - On an absent signal, it says the site owner "neither grants nor restricts permission".
- **Prior private design input.** It treats an "express machine-readable TDM reservation" like `ai-input=no`: excluded from generative inputs, kept in search. It differs from Episteme on that one point.
**Retrieved:** 2026-12-01T17:31Z (web); repository reads 2026-12-01T17:20–17:30Z
**Implication for the spec:**
- `metadata_only` here means **excluded from every LLM prompt** (Answer, on-demand summaries, MCP tools that call the model). The document stays searchable from its stored text and its Voyage embedding. That matches Episteme's "storage and the local embedding are unaffected" and the Content Signals definition of `search`.
- Wire copy and non-free pages are stricter in Episteme: no body is stored, and only the headline and dek are embedded. See open question 1.

### F5 — Explicit reservations are rare in the outlets CC-NEWS carries

**Claim:** In the sample's US-news pages, page-level opt-out markers are nearly absent. Among 313 readable robots.txt files, only 2 outlets reserve `ai-input`, and neither is in CC-NEWS.
**Status:** VERIFIED (this sample and today's robots.txt)
**Evidence:**
- **Page level, over 3,103 US-news pages:**
  - `Content-Signal` (header or meta) 0;
  - `noai` meta 0;
  - `X-Robots-Tag` with `noai` 0;
  - `Content-Usage` header 0;
  - a `Link` licence header 0;
  - `noindex` 1;
  - `tdm-reservation: 1` meta 4, all on pymnts.com.
- **Page level, across the whole file:** `Content-Signal` appears only on three Turkish sites (`search=yes, ai-input=yes, ai-train=no`). `tdm-reservation` appears on two European sites.
- **robots.txt, 313 readable:**
  - 138 disallow at least one AI crawler at root. Most often GPTBot (112), Google-Extended (98), Bytespider (70), CCBot (64), and ClaudeBot and anthropic-ai (61 each).
  - 13 carry `Content-Signal`. Only theatlantic.com and cookpolitical.com reserve `ai-input`. cookpolitical.com has two lines, one `ai-input=no` and one `ai-input=yes`; the most restrictive wins.
  - Seven (cftc.gov, ewtn.com, leftvoice.org, mediapost.com, oann.com, statesnewsroom.com, upi.com) carry `search=yes,ai-train=no,use=reference`.
  - One carries a `License:` (RSL) line: thedailybeast.com. None carries `LLM-Policy`.
  - 4 disallow `*` at root.
- **Cross-check.** For GPTBot, the root-disallow reading agrees with the pilot's recorded posture for 109 of 115 hosts. The 6 differences come from two months of drift or from simplified group matching.
**Retrieved:** 2026-12-01T17:43:34Z; 17:46:28Z
**Implication for the spec:**
- The rights reader is cheap to build and rarely fires. It must still exist: it is what "match Episteme" means, and the Episteme adapter will bring outlets with explicit reservations.
- Outlet-level `metadata_only` rows today are:
  - apnews.com, reuters.com and upi.com (wire);
  - theatlantic.com and cookpolitical.com (`ai-input=no`);
  - thedailybeast.com (RSL licence declared, unread: fail closed until it is parsed).

### F6 — Per-document wire and paywall rules matter more than outlet rules

**Claim:** In the 3,048 in-scope US-news pages, wire copy is 4.9%, non-free access is 1.8% and outlet-level `metadata_only` is 0.07%. 205 pages (6.7%) have at least one restriction. 2,843 (93.3%) can feed LLM input.
**Status:** PARTIALLY VERIFIED (heuristic detectors; one file)
**Evidence:**
- **Wire copy.** 148 in-scope wire pages: 150 AP and 8 UPI over all US-news pages. They were found by JSON-LD author (108), dateline `(AP) —` (35), byline (14) and the AP copyright footer (1). The AP footer string appears on 81 pages.
- **Where wire copy concentrates:**
  - Cox stations: wsoctv.com (50% of its pages), boston25news.com, actionnewsjax.com, wpxi.com, wftv.com, wsbradio.com, wokv.com;
  - mymotherlode.com (19 of 28);
  - breitbart.com (14 of 26);
  - americateve.com.
- **Non-free access, 56 in-scope pages:**
  - Most hits are on space.com, tomshardware.com, tomsguide.com (metered) and si.com, latimes.com, pymnts.com (hard).
  - The Future-plc "metered" hits may be false positives of the `tp-modal`/`metered` class markers. The marker list is Episteme's.
**Retrieved:** 2026-12-01T17:47Z
**Implication for the spec:** The per-document rules run in the ingest pipeline (C3), before storage. A document's effective class is the most restrictive of its outlet row, its wire detection and its access detection. The wire detector should cover at least AP, Reuters and UPI, plus the AP footer.

### F7 — Common Crawl's terms put the rights burden on the user

**Claim:** Common Crawl grants only a limited licence. It disclaims third-party rights and asks for indemnity for AI use, so the rights decision belongs to this project.
**Status:** VERIFIED
**Evidence:** Common Crawl's terms of use (https://commoncrawl.org/terms-of-use, last updated 2024-03-07, read 2026-12-01T17:31Z):
- a "limited, non-assignable, non-transferable, non-sublicensable, non-exclusive, limited license";
- Crawled Content "may be subject to separate terms of use or terms of service from the owners";
- "BY USING THE CRAWLED CONTENT, YOU AGREE TO RESPECT THE COPYRIGHTS AND OTHER APPLICABLE RIGHTS OF THIRD PARTIES";
- "CC strongly recommends that you obtain the advice of legal counsel before making any use, including commercial use";
- §9(ii) indemnity covers "use of Crawled Content in connection with artificial intelligence, machine learning, or other similar technologies".
**Retrieved:** 2026-12-01T17:31Z
**Implication for the spec:** The per-outlet registry and the per-document rules are this project's own rights controls. Each document should record which registry version and which signals decided its class, for audit and replay, as Episteme's replay does.

### F8 — robots.txt could not be read for 82 domains from the survey host

**Claim:** 82 of 437 domains (mostly NPR member stations and some .gov sites) failed at the TLS layer from the survey host, twice, with two different TLS stacks. Their rights class is the default (`llm_input_ok`) and needs a re-check at first ingest.
**Status:** INACCESSIBLE (for those 82)
**Evidence:**
- **First attempt (urllib).** `SSL: UNEXPECTED_EOF_WHILE_READING` on 73 domains, `CERTIFICATE_VERIFY_FAILED` on 10, DNS failure on 5, timeouts on 2.
- **curl retry.** curl reported, for example, "HTTP/2 stream 1 was not closed cleanly: INTERNAL_ERROR" (npr.org) and "certificate has expired" (wvia.org). This may be a quirk of the survey host's network rather than of the sites.
- **Other states.** 12 returned HTTP 403, 11 a 403 challenge, 9 an HTML body, 8 had no robots.txt (404, allow), 2 a 301 loop, 1 a 406 and 1 a 429.
- None of these outlets showed a page-level opt-out in the sample.
**Retrieved:** 2026-12-01T17:44Z
**Implication for the spec:** The production rights reader re-reads robots.txt from the VM before an outlet's first document is admitted, with a cache of at most 24 h at read time, as in Episteme's `RobotsTxt.CacheTtl`. It records an unreadable result as such, which leaves the default class in place.

## Recommended rules (for C3 and the spec)

1. **Outlet registry.** The CSV is the seed of a versioned registry table, keyed by registrable domain or host. Rows carry:
   - `scope` ∈ {national, state, local, wire, government};
   - `in_scope` and `language`;
   - `rights_class` ∈ {`llm_input_ok`, `metadata_only`};
   - the robots signals, with the time they were read.
2. **"US news" filter.** A CC-NEWS page is admitted when all of the following hold:
   - (a) its host maps to an `in_scope=yes` row;
   - (b) it is in English (`<html lang>`, `og:locale`, `Content-Language` or JSON-LD `inLanguage`, with text-based language detection as fallback);
   - (c) it is not on the denylist.

   Everything else is counted. Unlisted English pages from non-foreign TLDs feed the candidate report.
3. **Effective rights class per document.** A document is `metadata_only` when any of the following holds; otherwise it is `llm_input_ok`:
   - its outlet row is `metadata_only`;
   - it carries wire copy (JSON-LD author, provider or sourceOrganization; byline; dateline; AP footer);
   - its access is not `free`;
   - the page itself carries `Content-Signal ai-input=no`.
4. **Robots reading.** Signals are recorded and composed as in F4:
   - `Content-Signal ai-input=no` anywhere in robots.txt makes the class `metadata_only` (most restrictive wins);
   - named AI-crawler groups, `ai-train`, TDMRep and `LLM-Policy` are recorded only;
   - an RSL `License:` makes the class `metadata_only` until its terms are parsed.

   Re-read robots.txt every 7 days per outlet (Episteme's reference-tier horizon in ADR-0889 DD6) and on an outlet's first document. A tightening applies at once to stored documents.
5. **CCBot guard.** If an outlet's current robots.txt disallows CCBot, its CC-NEWS pages are not ingested. This is a defensive guard: it cost 0 pages in the sample (F2), and it respects the publisher's wish about this very dataset.

## Open questions

1. **(operator)** Episteme stores no body for wire copy or paywalled pages, and embeds only the headline and dek. K4 says full text is stored internally for indexing. Which applies here?
   - *Working default:* match Episteme. Wire and non-free pages keep metadata, headline and dek only, which is about 6.7% of in-scope US-news pages.
2. **(operator)** Should a TDMRep `tdm-reservation: 1` exclude a document from LLM input?
   - Episteme maps it to training only. The prior private design input treated it as an AI-use reservation.
   - *Working default:* match Episteme (record only). Measured impact: 1 outlet, 4 of 3,103 US-news pages.
3. **(operator)** Should US non-English outlets be in scope? These are Spanish- and Chinese-language outlets: worldjournal.com, americateve.com, laopinion.com and elnuevodia.com, plus the pilot's univision.com and telemundo.com.
   - *Working default:* English only at launch. These outlets are 65 pages (2.1% of US-news pages). The CSV keeps them with `in_scope=no`.
4. **(operator)** Should aggregators and syndicators be out of scope? These are news.yahoo.com and msn.com (pilot "outlets") and newsbreak.com and headtopics.com (CC-NEWS).
   - *Working default:* out. Index the originating publisher.
5. How should new outlets be admitted: automatically for call-sign and public-media matches (R6, 99% precision), or only by review from the candidate report? *Working default:* review weekly; R6 matches pre-ticked.
6. The allowlist's recall on other days is unmeasured. A1's multi-file sample should report the share of English, non-foreign-TLD pages from unlisted domains per day. The hand labels need a second pass for the uncertain cases (for example thedirect.com, meaww.com, essentiallysports.com, mashed.com).
7. Does the publisher blurb (og/meta description) of wire copy count as verbatim AP text? This feeds Q-22.

## Spec requirements emitted

- **REQ-A2-01 (MUST, M0)** — An outlet registry, loaded from a versioned data file seeded by `docs/research/data/us-outlets.csv`, maps each registrable domain or host to `scope`, `in_scope`, `language` and `rights_class` with evidence. *Acceptance:* a load test round-trips every CSV row; an unknown host resolves to "unlisted".
- **REQ-A2-02 (MUST, M0)** — The CC-NEWS ingest admits a page only when its host maps to an `in_scope=yes` registry row, it is not on the denylist, and its language is English. Rejections are counted by reason. *Acceptance:* a recorded WARC fixture with one listed English page, one listed Spanish page, one unlisted page and one denylisted aggregator page indexes only the first; the counters show 1, 1, 1 and 1.
- **REQ-A2-03 (MUST, M0)** — Every stored document carries an effective `rights_class`: the most restrictive of its outlet row, per-document wire detection (AP, Reuters and UPI at least, by JSON-LD author, provider or sourceOrganization; byline; dateline; the AP copyright footer), per-document access detection (`isAccessibleForFree=false`, a paywalled `hasPart`, metered, registration or hard-paywall markers) and a page-level `Content-Signal ai-input=no`. *Acceptance:* fixtures for each trigger produce `metadata_only`; a plain local-news fixture produces `llm_input_ok`.
- **REQ-A2-04 (MUST, M3)** — Every LLM call (Answer, on-demand summary, any MCP tool that calls the model) builds its context only from `llm_input_ok` documents. The call path refuses a request that does not attribute its document content or declare that it carries none, as in Episteme's ADR-0657. *Acceptance:* a test that passes a `metadata_only` document to Answer gets a refusal or exclusion and no model call; a request with no attribution is refused.
- **REQ-A2-05 (MUST, M0)** — The robots rights reader records named AI-crawler groups, `Content-Signal`, `License:` (RSL) and `LLM-Policy`. It sets `metadata_only` on an explicit `ai-input=no` (most restrictive across lines) or on an unparsed RSL licence, and treats the rest as record-only. *Acceptance:* fixtures with GPTBot disallow only → `llm_input_ok`; with `Content-Signal: search=yes, ai-input=no` → `metadata_only`; with two conflicting `Content-Signal` lines → `metadata_only`; with a `License:` URL → `metadata_only`.
- **REQ-A2-06 (SHOULD, M1)** — robots.txt is re-read per in-scope outlet at least every 7 days and before an outlet's first document is admitted, with one identified request and at most a 24 h cache. A change to `metadata_only` applies to that outlet's stored documents from then on. *Acceptance:* a clock-driven test shows the re-read and the retroactive exclusion from LLM context.
- **REQ-A2-07 (SHOULD, M0)** — CC-NEWS pages from an outlet whose current robots.txt disallows CCBot at root are not ingested. *Acceptance:* a fixture outlet with `User-agent: CCBot` / `Disallow: /` ingests 0 pages.
- **REQ-A2-08 (SHOULD, M4)** — A weekly candidate-outlet report lists unlisted English, non-foreign-TLD domains by page volume, with the call-sign and public-media match and the locale and geo evidence, for review into the registry. *Acceptance:* the report runs on a fixture and lists the unlisted domains in volume order.
- **REQ-A2-09 (MUST, M0)** — Each document records the registry version and the rights evidence (signal source and time) that decided its class, so the decision can be audited and replayed. *Acceptance:* a stored-document query returns the version and evidence fields; replaying with the same registry version reproduces the class.
- **REQ-A2-10 (SHOULD, spec)** — `scope` (national, state, local, wire, government) is carried as document metadata so contracts (B1) can expose it as a filter. *Acceptance:* the document schema has the field, filled from the registry.

## Register deltas

- **Glossary.**
  - *Outlet registry*: the versioned per-domain table of scope and rights.
  - *Rights class*: `llm_input_ok` (may enter LLM prompts) or `metadata_only` (searchable from stored text, never in a prompt; for wire and paywalled pages, no body stored).
  - *Wire copy*: AP, Reuters or UPI material on a member site.
- **Sources.**
  - Common Crawl terms of use (2024-03-07);
  - the CCBot page;
  - Cloudflare's Content Signals Policy (2025-09-24);
  - Episteme-r2 ADR-0525, ADR-0657 and ADR-0889, plus `RightsSignalParser.scala`, `AccessRouting.scala` and `RobotsTxt.scala`;
  - Episteme-r2 `docs/build/reports/R2-source-pilot.csv` and `R2-channel-matrix.csv`.
- **Risks.**
  - *Coverage skew:* CC-NEWS lacks most mainstream national US brands because they block CCBot (F2). This affects T2 and the product pitch.
  - *Label drift:* the hand-labelled allowlist will miss new outlets without the candidate report (F3).
  - *Detector error:* the wire and paywall heuristics have false positives and negatives (F6).
