<!--
  docs/research-ledger.md (BM-SYNTH-01). Written by synthesize-spec mode=plan; driven row by row by mode=run;
  frozen at mode=ratify. One writer (the coordinating session) touches CURRENT STATE, statuses, §Q and the change
  log; every stamp is `date -u` at writing (BM-CLOCK-01). Freshness check (V14):
    bash <agent-skills>/skills/build-memory/scripts/check-build-memory.sh . --planning docs/research-ledger.md
  (agent-skills: https://github.com/SteveVitali/agent-skills)
-->
# episteme-search — research & design ledger

The program that specifies **episteme-search**: a public, Episteme-branded US-news document search API (search,
documents, similar documents, Answer, Monitors, MCP) that runs on one GCP VM for about $100 a month. Brief:
[brief.md](brief.md). Note format: [research/CONVENTIONS.md](research/CONVENTIONS.md). Outline obligations:
[OUTLINE_TRACE.md](OUTLINE_TRACE.md).

- **Status vocabulary:** `open` → `in-progress` → `done` | `blocked-on-operator` | `dropped(reason)`. A `done` row
  carries its note path as evidence.
- **Owner vocabulary:** `R` research · `D` design · `A` architecture · `P` product · `S` synthesis.
- **⚑** marks an operator-fixed constraint (brief K1–K12); research within it, never relitigate it.
- **Nothing cited that was not read.** A source that could not be read is recorded `INACCESSIBLE`.
- **Private inputs.** Row workers may read two private inputs whose paths their prompt gives: a private input and
  the Episteme-r2 repository. Under K10, nothing written here names or links the former or its repository; a note
  restates what it takes from it and cites it only as "a private input". Episteme-r2 may be cited by
  repository-relative path.

## CURRENT STATE

```
projectStatus:   DONE        # NOT_STARTED | IN_PROGRESS | BLOCKED | PAUSED | DONE
nextUnit:        (none: hand-off to decompose-spec)
lastCompleted:   O4
blockedOn:       (nothing)
pauseRequested:  false
brief:           docs/brief.md
specOut:         docs/episteme-search-spec.md
memoryRoot:      docs
autonomy:        checkpoint
round:           1
updatedAt:       2026-12-03T00:43:44Z
```

## Program shape (right-sized, K12)

- **Gates.** **G0** plan approval (this ledger and the brief), before any row runs. **G1** mid-design: after wave 1
  (streams A and B), the operator rules on the contract, content-policy and scope questions those rows raise, before
  the design rows run. **G2** ratification: after the review and delta rounds, the operator answers the open §Q rows
  and the spec goes canonical.
- **Waves.** Wave 1: A1, A2, A3, B1, B2 in parallel. G1. Wave 2: C1–C6, D1–D3 and E1, ordered by their `dep:`
  lists (C1 and C2 first, since most rows depend on them). Then O1 synthesis, O2 review, O3 delta round, O4
  ratification and hand-off.
- **Execution.** Fan-out workflows run one fresh context per row; a row writes exactly one note; one coordinator
  folds results and owns this ledger. Effort: `xhigh` for design and review rows, `high` for research rows,
  `medium` or lower for folds and checks.
- **Budget for the program itself.** About a day of agent time. Paid API calls made by rows (Voyage, Claude) are
  limited to small measured samples, each listed in its note with its cost, and stay under $5 in total unless the
  operator raises it.

## 0. Working theses (to be tested, not assumed)

- **T1 — One small VM is enough.** A single e2-standard-2-class VM (2 vCPU, 8 GB) running Postgres serves hybrid
  search over a 90-day US-news corpus at p95 under ~500 ms at free-tier traffic. (A1, C1, C2, D2)
- **T2 — CC-NEWS is a credible seed.** CC-NEWS yields enough US-English articles per day, with usable publication
  dates, outlets and extractable text, to make news search worth using. (A1, A2)
- **T3 — The money works.** Infrastructure, embeddings and reranking fit in about $70 a month, leaving about $30 for
  Claude Opus 5.5. (D2, D1)
- **T4 — Opus fits under quotas.** Answer and on-demand summaries on Opus 5.5, at low effort with prompt caching and
  tight quotas, stay inside a ~$30 monthly LLM budget while the free tier remains useful. (C4, D2)
- **T5 — Zero-verbatim output is still useful.** Results and answers built from metadata, the link, a summary and
  synthesized prose (never article text) still serve developers and agents well. (B1, B2, C4, D3)
- **T6 — The corpus is swappable.** A document-source adapter lets Episteme's corpus replace or join CC-NEWS
  without changing the API, the schema or the index. (A3, C1, C3)
- **T7 — It decomposes small.** The system decomposes into roughly 20–35 tickets that coding agents can build and
  test without cloud credentials, except for the deploy stage. (E1)

## A. Ground truth and inputs (wave 1)

| id | item | owner | status | evidence |
|---|---|---|---|---|
| A1 | **CC-NEWS ground truth.** Measure from real data (a sample of recent CC-NEWS WARC files, fetched free over HTTPS): files and bytes per day, total articles per day, publication lag behind real time, the share that is US English after a first-cut outlet filter, extraction yield and quality with trafilatura, availability of publication date, author, outlet name, canonical URL and the publisher's description (og/meta), duplicate and syndication rates, and which opt-out signals appear in the HTML (meta robots, `noai`, `X-Robots-Tag` in WARC headers, TDMRep). Read Common Crawl's terms of use. Output the measured numbers the capacity worksheet (D2) needs, with the sample size and method. ⚑ K3 | R | done | [01_A1](research/01_A1_cc-news-ground-truth.md) |
| A2 | **US outlet scope and rights classes.** Build the seed outlet list and the rules that decide "US news": start from Episteme-r2's vetted pilot list and feed catalog (repository-relative paths in the prompt), add domain and metadata heuristics, and measure how much of A1's sample each rule keeps. Classify each outlet's rights and opt-out posture the way Episteme does (robots groups naming AI crawlers, `ai-input` and TDMRep reservations, paywall class) into "may feed LLM input" and "metadata only". Output a seed data file (CSV, committed under `docs/research/data/`) and the rules. ⚑ K3, K4 | R | done | [02_A2](research/02_A2_us-outlet-scope.md), [us-outlets.csv](research/data/us-outlets.csv) |
| A3 | **Harvest from the private inputs.** From a private input (path in prompt), restate every idea worth keeping at micro scale (hybrid lexical-plus-dense retrieval and rank fusion; binary vector codes with rescoring; re-embedding only on material change; simhash near-duplicate detection; removal and opt-out enforced before the top-k cut; grounded answers that never fabricate; idempotent jobs; metering; the evaluation method) and every idea to drop, with the reason. From Episteme-r2, restate its URL canonicalization, dedup cascade, opt-out handling, extraction sidecar, `/v1` API conventions (versioning, problems and errors, paging, API keys and metering, watchlists and alerts, MCP) and content-display policy. Under K10, never name or link the private input. ⚑ K10 | R | done | [03_A3](research/03_A3_harvest.md) |

## B. Product contracts and policy (wave 1)

| id | item | owner | status | evidence |
|---|---|---|---|---|
| B1 | **API product contract.** Specify the public `/v1` surface in Episteme's conventions: search (query, filters for date range, outlets, topics or sections where available; result fields under K4), documents (metadata, publisher blurb, on-demand summary; no article text), similar documents, Answer (streaming, citations), Monitors (saved searches with delivery, aligned with Episteme's watchlists and alerts), API keys and usage, errors, paging, rate-limit and quota headers, OpenAPI, and the MCP server's tools. Each field states its source and whether it may contain verbatim text. ⚑ K1, K4 | P | done | [04_B1](design/04_B1_api-contract.md) |
| B2 | **Content, rights and legal policy.** Within K4 (match Episteme): exactly what may be displayed (titles; whether the publisher's og/meta description counts as verbatim text — Q-22; summaries; quotations inside Answer), what may feed the LLM (AI-use opt-out signals), the removal and takedown flow, the DMCA designated-agent registration, terms of service, acceptable-use policy and privacy policy for a public tier, GitHub OAuth data handling, retention of documents (90 days) and of query logs, and Common Crawl's terms. Episteme-r2's own policy documents are inputs. Engineering policy, not legal advice; its operating defaults are listed as such. ⚑ K4, K2 | P | done | [05_B2](design/05_B2_content-legal-policy.md) |

## C. Architecture and design (wave 2)

| id | item | owner | status | evidence |
|---|---|---|---|---|
| C1 | **Single-node architecture and data model.** One VM running Postgres, the API, one worker and a TLS front end (Docker Compose or systemd): the process layout, the Postgres schema (documents, outlets, embeddings, removals and opt-outs, keys, usage, quotas, monitors, the summary cache), how a request reads one consistent snapshot, the **document-source adapter** interface (CC-NEWS now; an Episteme change-feed adapter later), the 90-day retention job, and backup and restore. `dep: A1, A3, B1` ⚑ K3, K7 | A | done | [06_C1](design/06_C1_architecture-data-model.md) |
| C2 | **Retrieval and ranking.** Lexical search on Postgres (built-in full-text search versus a BM25 extension: availability on a self-managed Postgres, licence, quality), dense search with Voyage (`voyage-4-lite`; dimension and output type, binary codes with rescoring versus pgvector), rank fusion, a recency prior, collapsing syndicated wire copies, reranking with `rerank-3-lite` (when, on how many candidates), filters applied before the top-k cut (removals, opt-outs, date and outlet filters), similar documents, latency budget, and measurement on A1's sample. `dep: A1, A3, B1` ⚑ K5 | D | done | [07_C2](design/07_C2_retrieval-ranking.md) |
| C3 | **Ingest pipeline.** The CC-NEWS poller (listing, new-file detection, resumable streaming of WARC files), the US-outlet filter (A2), extraction (Episteme-r2's trafilatura sidecar or the library in-process), metadata, URL canonicalization, the dedup cascade, opt-out detection, embedding batches (Voyage free allowance first), the 90-day backfill, idempotency and restart, and throughput on 2 vCPUs. Same output whether the adapter is CC-NEWS or Episteme. `dep: A1, A2, A3, C1` ⚑ K3 | D | done | [08_C3](design/08_C3_ingest-pipeline.md) |
| C4 | **LLM features under the cap.** Answer on Claude Opus 5.5 (retrieval to a context pack within K4; citations; streaming; effort; prompt caching; refusal handling; treating article text as data, not instructions) and on-demand summaries (effort, cache, invalidation). Cost accounting from response usage, per-key daily quotas, the global monthly LLM budget and the automatic shut-off. Measure real per-call cost on a small sample (cost listed in the note). `dep: B1, B2, C2` ⚑ K4, K5, K6 | D | done | [09_C4](design/09_C4_llm-features.md) (paid sample: $1.49 on Claude Opus 5.5) |
| C5 | **Monitors and MCP.** Monitors: saved query plus filters, evaluated against newly ingested documents, delivered by signed webhook with retries and an SSRF guard, or by polling (Q-23), with quotas. The MCP server: transport, tools (search, get document, similar, answer), auth by API key, limits. `dep: B1, C1, C2` ⚑ K1 | D | done | [10_C5](design/10_C5_monitors-mcp.md) |
| C6 | **Platform shell.** GitHub OAuth sign-up, API key issue, rotation and revocation, per-key and per-IP rate limits, quotas, metering and the usage endpoint, a minimal web page (sign in, key, usage, docs), abuse controls (Cloudflare free tier in front, Q-24), and what is stored about users. `dep: B1, B2, C1` ⚑ K2, K6 | D | done | [11_C6](design/11_C6_platform-shell.md) |

## D. Operations, cost and quality (wave 2)

| id | item | owner | status | evidence |
|---|---|---|---|---|
| D1 | **GCP deployment and operations.** The GCP project and billing budget (Q-25), the VM shape and disk, DNS and TLS for `search.episteme.live` (find where `episteme.live` DNS is managed, from Episteme-r2's infrastructure code), secrets, the deploy path (CI, image registry, rollout, rollback), backups to Cloud Storage, monitoring, uptime checks, logs, alerts, the billing-budget hard-cap automation, upgrades and an operations runbook. Committed-use discount: Q-26. `dep: C1` ⚑ K7, K6, K11 | A | done | [12_D1](design/12_D1_gcp-deployment-ops.md) |
| D2 | **Capacity and cost worksheet.** A small, regenerable worksheet (`docs/design/capacity/`: an assumptions CSV with value, unit, evidence and source; a dependency-free Python script; a generated output) covering corpus size, storage, RAM, ingest CPU, embedding, rerank and LLM tokens and cost, VM, disk, egress and backups, the $100 cap split by line, per-feature quotas, and a sensitivity sweep. Inputs come from A1, C2, C3 and C4 measurements. `dep: A1, C2, C3, C4` ⚑ K6 | A | done | [13_D2](design/13_D2_capacity-cost.md), [capacity/](design/capacity/output.md) |
| D3 | **Quality and evaluation.** A golden query set for US news (how it is built and labelled), metrics for search (nDCG@10 with an LLM judge, calibrated on a hand-labelled slice), Answer faithfulness and citation precision, latency benchmarks, a small regression gate for CI and the eval budget (Q-27). `dep: C2, C4` ⚑ K11 | D | done | [14_D3](design/14_D3_quality-eval.md) |

## E. Build shaping (wave 2)

| id | item | owner | status | evidence |
|---|---|---|---|---|
| E1 | **Build ladder, repository and tests.** Stages (for example M0 skeleton and ingest of a sample; M1 search; M2 documents and similar; M3 Answer, summaries and quotas; M4 Monitors, MCP, the public shell and deploy), the repository layout, the test strategy (unit tests, Postgres in tests, recorded CC-NEWS fixtures, fake Voyage and Claude clients, contract tests from the OpenAPI document), CI, the `decompose-spec` parameters, and the graduation map: which trigger moves which component past one VM, and how the Episteme adapter switches on. `dep: C1–C6, D1` ⚑ K11, K12 | S | done | [15_E1](design/15_E1_build-ladder.md) |

## Wave 1 fold: items routed to wave 2

Cross-row findings from wave 1 that are not operator decisions. Each names the wave-2 row that settles it.

- **Corpus size (D2, C3).** A1 puts the US share at about 5.4% of captures (about 1.0 million documents over 90
  days, planning range 0.85–2.5 million). A2's exhaustively labelled allowlist found 13.1% in one US-evening file.
  C3 re-runs A2's allowlist (`docs/research/data/us-outlets.csv`) over A1's four time slices and reconciles the two
  figures, including the pilot-outlet presence count (A1: 6 of 136; A2: 10 in one file); D2 carries 0.85–3.0 million
  documents until then.
- **Verbatim-run guard (C4, D3).** B1 assumed 12 tokens; B2 sets 10 consecutive words (proposed). B2 governs; C4 and
  D3 tune it on fixtures.
- **Syndicated copies in results (C2, B1).** One result with alternates, or separate results after the
  representative? Episteme has no precedent.
- **Dedup and admission (C3).** With no human reviewer, near-duplicate pairs between the review floor (0.5) and the
  link thresholds are recorded, not linked (confirm or add a second bar). New outlets: auto-admit call-sign and
  public-media domains (99% precise in A2) or admit only by review of a weekly candidate report. Every seed outlet
  needs an explicit rights class or it fails closed to `metadata_only`. Pin a trafilatura version (Episteme-r2 pins
  2.0.0; A1 measured 2.4.0) behind the benchmark gate (mean F1 at least 0.928). Re-measure parse and extraction CPU
  on the VM class (A1 measured on a laptop).
- **Episteme adapter (C1, E1).** The adapter needs a service-to-service read of document text and an all-documents
  change scope that Episteme's public `/v1` does not offer. C1 designs the adapter interface around it; E1 records
  it as a graduation prerequisite owned by Episteme.
- **Schema (C1).** The 600-byte metadata row is an assumption; measure it once the schema is fixed.
- **Placeholders (D2, C4, C5).** Quota values, the frozen search-set lifetime (10 min), monitor match retention
  (30 days), webhook-secret overlap (24 h) and the webhook suspension threshold (72 h) are assumed in B1.
- **Sections filter (C2).** Keep the filter only if section metadata covers about half the documents; otherwise drop
  it from v1 or document partial coverage.
- **Merge alignment (C6).** How a GitHub-user account maps to an Episteme org at merge, whether `esk_` keys become
  Episteme keys, and whether the Source list item is a subset of Episteme's public Source projection.
- **MCP footprint (C5).** Full `/v1` JSON with provenance on every result may be heavy in model context; measure and
  decide on a compact text rendering.
- **Edge timeouts (D1).** Non-streaming Ask at an assumed 90 s deadline must finish inside the edge proxy's response
  timeout; otherwise stream progress or lower the deadline.

## F. Ruling deltas (before synthesis)

Small rows that apply the Q-43 to Q-65 rulings to finished notes. Each note states which requirements it amends,
replaces or voids; on any conflict it supersedes the earlier note.

| id | item | owner | status | evidence |
|---|---|---|---|---|
| F1 | **Edge without Cloudflare.** Redesign what 06_C1 D4, 11_C6 D6 and 12_D1 D5 to D8 rested on Cloudflare: DNS record, Caddy with Let's Encrypt, firewall, client IP, host connection limits, rate-limit layers, timeouts, deploy probe, runbooks, privacy processors, and every affected requirement. `dep: D1, C1, C6` ⚑ Q-44, Q-61 | A | done | [16_F1](design/16_F1_edge-without-cloudflare.md) |
| F2 | **Migration 0001.** One reconciled, executable schema from 06_C1 and 07_C2 plus the deltas in 08_C3, 09_C4, 10_C5, 11_C6 and 13_D2, under Q-51 and Q-62, applied to a clean Postgres; also the API key format. `dep: C1 to C6, D2` ⚑ Q-62 | A | done | [17_F2](design/17_F2_migration-0001.md), [0001_init.sql](design/schema/0001_init.sql) |
| F3 | **Cost and evaluation.** Re-run the worksheet for Q-43, Q-54, Q-55 and Q-61, and re-derive the evaluation design and its cost for Q-56, Q-63 and Q-64; update the gates' and human prerequisites' affected items. `dep: D2, D3, E1` ⚑ Q-27 | D | done | [18_F3](design/18_F3_cost-and-evaluation.md), [capacity/](design/capacity/output.md) |

## Wave 2 fold: items for the synthesis (O1)

Found by the design wave; O1 settles each one in the spec, and O2 checks it.

- **Schema reconciliation (blocks M0).** 06_C1's DDL and 07_C2's retrieval DDL do not apply together: both create
  `embedding_spaces`, and they differ on the document key (uuid or bigint), on whether embeddings are partitioned, on
  the read predicate (views or flags) and on `pg_stat_statements`. 15_E1 recommends a resolution for each; O1 writes
  one migration 0001.
- **Void requirements.** Under Q-35 and Q-42, REQ-B2-08 and REQ-A2-06 (robots-unread hosts denied; a robots fetcher)
  and the requirements 15_E1 lists as void are struck; the explicit registry class governs (06_C1).
- **Sessions.** 12_D1 (D9, RB-6) still describes a session-signing key; fold in 11_C6's server-side sessions and
  their keys.
- **Evaluation key on the VM.** Where the launch-check evaluation and the Ask latency bench run (14_D3 against
  12_D1); 15_E1 recommends running them through the product path with the product key.
- **Stage map.** Amend REQ-C1-01 for 12_D1's two blue/green API services; carry 13_D2's stage changes and 15_E1's
  M4a/M4b/M4c split and requirement map into the requirement index.
- **API key format.** Decide it (11_C6 open question 4) before the first key is minted in M1.

- **Migration follow-ups (before synthesis).** 0001 gains `leak_http` (F1) and takes the window from `window_days` at
  read time, with no stored fixed expiry (F3, Q-43); 17_F2 records the change and the re-test.

## O. Spec synthesis, review and ratification

| id | item | owner | status | evidence |
|---|---|---|---|---|
| O1 | Synthesize `docs/episteme-search-spec.md` from the notes: front matter, how to read it and the requirement-id convention, the decision register, the Parts, and appendices (requirement index, decisions, research index, review dispositions, capacity worksheet); discharge `OUTLINE_TRACE.md` | S | done | [episteme-search-spec.md](episteme-search-spec.md), [spec_src/](spec_src/_PLAN.md) |
| O2 | Fresh-context adversarial review (consistency, coverage of every row, cost realism against the cap, security and abuse, decomposability); findings dispositioned in an appendix | S | done | Appendix E of [episteme-search-spec.md](episteme-search-spec.md) (80 findings) |
| O3 | Delta round on what O2 changed (delta-only review) | S | done | Appendix E of [episteme-search-spec.md](episteme-search-spec.md) (36 delta findings) |
| O4 | **G2 ratification:** present the open §Q rows, record answers, flip the spec to canonical, freeze this ledger, write `docs/decomposition-prompt.md` | S | done | [episteme-search-spec.md](episteme-search-spec.md) (canonical), [decomposition-prompt.md](decomposition-prompt.md) |

## Q. Operator decisions register

Answers are recorded verbatim with the UTC date and channel. Q-1 to Q-21 are the brief's decisions D1–D21.

| id | question (abridged) | decision | unblocks / new rows |
|---|---|---|---|
| Q-1 … Q-21 | The founding decisions (users, corpus, models, hosting, content, surfaces, cap, reuse, opt-outs, stack, repository, seed corpus, summaries, window, sign-up, LLM, process, host, budget, linking, API shape) | Recorded verbatim in [brief.md](brief.md) as D1–D21 (operator, 2026-12-01, AskUserQuestion and chat) | K1–K12 |
| Q-22 | Under "match Episteme" (zero verbatim text), may results show the publisher's own og/meta description (the "publisher blurb" of D13)? | The field is built with the guards of 05_B2 (publisher-declared description only; `nosnippet` and `max-snippet` honoured; 300-character cap; labelled; per-outlet off switch) and ships **off**. **"Build it guarded, off until a later ruling"** [reworded for publication, OSS.1, 2026-12-07] (operator, 2026-12-01, AskUserQuestion, gate G1). With Q-40, it turns on only by a later operator ruling. | B1, B2 |
| Q-23 | Monitors delivery: signed webhooks and polling only, with no email? (working default: yes) | Signed webhooks and polling only, no email. **"Accept all (Recommended)"** (operator, 2026-12-01, AskUserQuestion, with the working defaults stated in the question) | C5 |
| Q-24 | Put Cloudflare's free plan in front of the VM for DDoS protection and rate limiting? (working default: yes) | **Overridden by Q-44 (no Cloudflare).** Original answer: Cloudflare's free plan in front of the VM. **"Accept all (Recommended)"** (operator, 2026-12-01, AskUserQuestion, with the working defaults stated in the question) | C6, D1 |
| Q-25 | Which GCP project: a new project on the same billing account as Episteme, with its own budget (working default), or inside an Episteme project? | A new GCP project on Episteme's billing account, with its own budget. **"Accept all (Recommended)"** (operator, 2026-12-01, AskUserQuestion, with the working defaults stated in the question) | D1 |
| Q-26 | Buy a 1-year committed-use discount on the VM to stay under the cap? (decided at deploy time) | Never: the VM stays on demand. **"Never commit"** (operator, 2026-12-02, AskUserQuestion), asked with Q-54. | D1, D2 |
| Q-27 | Budget for LLM-judged evaluation runs during the build (working default: under $20 total) | Under $20 in total for LLM-judged eval runs during the build. **"Accept all (Recommended)"** (operator, 2026-12-01, AskUserQuestion, with the working defaults stated in the question) | D3 |
| Q-28 | Retention of API request logs and query text (working default: 30 days, no query text in long-term analytics) | API request logs kept 30 days; no query text in long-term analytics. **"Accept all (Recommended)"** (operator, 2026-12-01, AskUserQuestion, with the working defaults stated in the question) | B2, C6 |
| Q-29 | **Gate G0:** approve the program plan (brief, 15 rows, two waves, gates G0/G1/G2, about a day of agent time, at most ~$5 in paid API samples) and launch wave 1 | **"Approve, launch wave 1 (Recommended)"** (operator, 2026-12-01, AskUserQuestion) | Wave 1: A1, A2, A3, B1, B2 |
| Q-30 | Corpus coverage: launch on CC-NEWS's US slice, which lacks most national papers and wires (they block Common Crawl's crawler) and leans toward local TV and radio, public radio, sports and trade, with national coverage waiting for the Episteme adapter? | **"Also poll feeds of willing outlets"** (operator, 2026-12-01, AskUserQuestion, gate G1); **withdrawn by Q-42** in the same gate: no feed polling. The corpus stays CC-NEWS only (K3 and D12 stand); a public coverage page states plainly which outlets are in and that national outlets arrive with the Episteme backend. | A1, A2; T2; C3 |
| Q-31 | Exclude aggregators and automated feeds (Yahoo News, MSN, NewsBreak, Head Topics, MarketBeat) and index the originating publishers instead? (working default: yes) | Yes: aggregators and automated feeds are excluded; the originating publishers are indexed. **"Accept all six (Recommended)"** (operator, 2026-12-01, AskUserQuestion, gate G1), with the six defaults stated in the question. | A1, A2; C3 |
| Q-32 | English only at launch, with US Spanish- and Chinese-language outlets listed but out of scope? (working default: yes) | Yes: English only at launch. **"Accept all six (Recommended)"** (operator, 2026-12-01, AskUserQuestion, gate G1). | A2; C3 |
| Q-33 | Wire copy and paywalled or metered pages: store metadata, headline and teaser only, never the body, matching Episteme's rulings (the literal reading of K4 would store the body)? (working default: yes) | Yes: wire copy and paywalled or metered pages store metadata, headline and teaser only, never the body, and never feed Answer or summaries. **"Accept all six (Recommended)"** (operator, 2026-12-01, AskUserQuestion, gate G1). | A2, B2; C1, C3, C4 |
| Q-34 | AI-use gate: do a TDMRep reservation, a page `noai` and Content-Signal `use=reference` or `use=immediate` also keep a document out of LLM input (stricter than Episteme, which maps TDMRep to training only)? | Match Episteme exactly: a TDMRep reservation counts for training only (recorded, not enforced); only an explicit `ai-input=no`, an RSL prohibition or a page `noai` keeps a document out of Claude input; signals Episteme does not map are recorded, not enforced. **"Match Episteme exactly"** (operator, 2026-12-01, AskUserQuestion, gate G1). This overrides 05_B2's stricter recommendation. | A2, A3, B2; C3, C4 |
| Q-35 | Does an AI-use opt-out also keep a document from Voyage embedding (keyword search only, no similar documents), or only from Claude input? | No: every admitted document is embedded with Voyage; the AI-use gate applies to Claude input only. Same answer as Q-34: **"Match Episteme exactly"** (operator, 2026-12-01, AskUserQuestion, gate G1). | B1, B2; C2, C3 |
| Q-36 | MCP authentication at launch: the same API key as a bearer token, with OAuth 2.1 (Episteme's convention) as a graduation item? (working default: yes) | Yes: MCP authenticates with the same API key as a bearer token at launch; OAuth 2.1 is a graduation item. **"Accept all six (Recommended)"** (operator, 2026-12-01, AskUserQuestion, gate G1). | A3, B1; C5 |
| Q-37 | Answer-faithfulness evaluation with no independent model family under K5: deterministic checks plus a Claude judge calibrated on an operator-labelled slice, or a non-Claude judge for offline evaluation only, within Q-27? | A judge from a non-Claude model family grades Answer faithfulness in offline evaluation only, never in the product path; K5 holds for the product; within Q-27's $20; D3 picks the model, and the operator provides its key at build time. **"Non-Claude judge, offline only"** (operator, 2026-12-01, AskUserQuestion, gate G1). | A3; D3 |
| Q-38 | GitHub sign-in with no OAuth scope (public profile only), storing no email, with notices through the dashboard and changelog? (working default: yes) | Yes: GitHub sign-in with no scope, storing no email; notices through the dashboard and changelog. **"Accept all six (Recommended)"** (operator, 2026-12-01, AskUserQuestion, gate G1). | B2; C6 |
| Q-39 | Which legal entity operates search.episteme.live, and who is the DMCA designated agent (the street address stays out of the repository)? | Episteme's legal entity and DMCA designated agent operate the service; the street address stays out of the repository (a human prerequisite before public launch). **"Accept all six (Recommended)"** (operator, 2026-12-01, AskUserQuestion, gate G1). | B2; D1, E1 |
| Q-40 | B2's operating defaults C-1 to C-15 before public launch: accept the working defaults by operator ruling? [reworded for publication, OSS.1, 2026-12-07] | 05_B2's working defaults are accepted by operator ruling, as Episteme's own CP-F ruling 11 did; the C items become operator-ruled defaults. **"Operator ruling"** [reworded for publication, OSS.1, 2026-12-07] (operator, 2026-12-01, AskUserQuestion, gate G1). | B2; E1 |
| Q-41 | Paid samples in wave 2 (within the program's $5): a small Claude Opus 5.5 sample for C4's cost measurement; Voyage calls only after the operator switches off Voyage's training on inputs (needs a payment method on file; it does not reach content sent earlier) | C4 may spend about $2 on Claude Opus 5.5 to measure real Answer and summary cost, using the operator's key from a file outside the repository; no Voyage call until the operator switches off Voyage's training on inputs (a human prerequisite before the build's first Voyage call). **"Small Claude sample only (Recommended)"** (operator, 2026-12-01, AskUserQuestion, gate G1). | B2; C2, C4 |
| Q-42 | Publisher feed polling (raised by the Q-30 answer): under which crawler identity, behind which sign-off? | "actually, for the MVP, let's just omit RSS feeds, since we'll eventually just port over to entirely episteme backend when episteme is ready" (operator, 2026-12-01, AskUserQuestion, gate G1), free-text answer. No feed polling or publisher fetching in this product; Q-30's feed-polling answer is withdrawn. | Q-30; C3, E1 |
| Q-43 | Corpus size versus the VM: if the corpus passes about 1.45 million documents and C2's levers are not enough (hot set 2.3 GB at 1.0M, 6.8 GB at 3.0M, against about 4 GB of cache on an e2-standard-2), accept a 16 GB VM (about double the VM line) or cap the corpus, for example with a shorter window? | Shorten the window: keep the 8 GB VM and the Claude line, and drop below 90 days until the corpus fits. D14 and K3 hold until that trigger. **"Shorten the window (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | C1, D2 |
| Q-44 | Where should `episteme.live` DNS live, given Cloudflare Free proxies only zones it hosts in full and the zone is on Google-hosted DNS today: move the whole zone to Cloudflare (working default), Cloudflare for SaaS from a second domain, or no proxy (would override Q-24)? | No proxy; Cloudflare is not used, which overrides Q-24. **"we don't need to use cloudflare"** (operator, 2026-12-02, chat). The zone stays where it is. What replaces it: Q-61. | D1, C5 |
| Q-45 | Operator action: `episteme.live` expires 2027-01-07; confirm auto-renew at the registrar now. | Confirmed: **"episteme.live is not expiring. I have auto-renew."** (operator, 2026-12-02, chat) | D1 |
| Q-46 | Should the GCP budget capper automatically stop the VM at 120% of the project budget (manual restart), or only alert? | Stop the VM automatically at 120%, with a manual restart. **"Stop the VM automatically (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | D1 |
| Q-47 | Which GitHub account or organization owns the repository and the OAuth app, and which role address receives alerts? | The repository and the OAuth app are owned by the operator's own account; alerts go to a role address supplied at deploy, kept out of the repository. **"Your account now, alerts by role address (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | D1, C6 |
| Q-48 | Sign-up gate: refuse GitHub accounts younger than 30 days (working default), or admit them? | Refuse accounts under 30 days old. **"Accept all six (Recommended)"** (operator, 2026-12-02, AskUserQuestion), with the six defaults stated in the question. | C6 |
| Q-49 | A live API key sent in a URL query: revoke it at once as leaked (working default), or only refuse the request? | Revoke at once. **"Accept all six (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | C6 |
| Q-50 | Search latency: accept about 1.2 s p95 for a reranked hybrid first page (recommended; rerank is the main quality lever) instead of thesis T1's 500 ms, or default to no rerank (about 0.8 s) with rerank opt-in? | Accept about 1.2 s p95, rerank by default; thesis T1's 500 ms is replaced for reranked first pages. **"Accept 1.2 s, rerank by default (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | C2; T1 |
| Q-51 | Outlet admission: will the operator review the daily candidate report about weekly, or should the outlet registry stay frozen at A2's 426 in-scope rows until the Episteme adapter arrives? | Freeze the registry at A2's 426 in-scope rows until the Episteme backend; the candidate report and its tables leave the build. **"Freeze the list until Episteme (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | C3 |
| Q-52 | Allow a server-side fallback to another Claude model when Opus 5.5's safety classifier declines an Ask or a summary? (working default: off, since K5 and D16 name Opus 5.5) | No fallback. **"Accept all six (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | C4 |
| Q-53 | Triggered only if M3 prompt tuning cannot bring verbatim-guard drops to 2% or less of answer sentences: keep the guard at 10 words, or raise it to 12 (measured human base rates 2.06% at 10, 1.44% at 12)? | Keep the guard at 10 words; tune the prompt first, and ask the operator only if drops stay over 2%. **"Accept all six (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | C4, D3 |
| Q-54 | LLM line and committed-use timing (with Q-26): launch on demand (LLM budget $20 a month; daily quotas Ask 2, summary 4), then buy the 1-year E2 resource CUD at deploy + 60 days ($30.82 a month; LLM budget $35; quotas 4 and 8), or buy the CUD at launch? | Launch and stay on demand with the $20 Claude budget. **"Never commit"** (operator, 2026-12-02, AskUserQuestion). | D1, D2; Q-26 |
| Q-55 | Per-account fairness: an account at full quota uses at most 25% of an even LLM day (gives Ask 2 a day at launch), or keep C4's 3 / 10 and accept that about 2.4 fully active accounts use up a day? | 3 Asks and 10 summaries a day per account. **"3 Asks and 10 summaries"** (operator, 2026-12-02, AskUserQuestion); 13_D2's 25% fairness rule is not adopted. | D2, C4 |
| Q-56 | Hand labelling for evaluation: about 4.9 hours in two sittings (about 2.75 h at M1, about 2.2 h at M3), plus about 2 h if a judge fails calibration twice. Confirm? | Model labelling replaces the operator's: **"we can use high-effort frontier models like claude opus 5.5 1M xhigh for this perhaps"** (operator, 2026-12-02, AskUserQuestion), free text; then, on who labels Answer: **"Opus for search, two non-Claude models for Answer (Recommended)"** (operator, 2026-12-02, AskUserQuestion). Opus 5.5 at xhigh labels search relevance; two frontier models from different non-Claude vendors label Answer sentences independently; the operator settles only their disagreements. Reports say "model-labelled, not human-validated". Cost re-derived within Q-27. | D3 |
| Q-57 | Retention of real-text test and evaluation copies (never committed or backed up): apply the 97-day bound to each copy from the time it is fetched (working default), rather than to each document from its window date (which forces a snapshot rebuild and about 5 labelling hours every quarter)? | 97 days from fetch, per copy; never committed. **"Accept all six (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | E1, D3; B2 |
| Q-58 | Approve the three build gates (after M1, after M3, at launch) and their pre-registered thresholds at ratification? | Keep all three gates; the operator approves the exact thresholds at ratification. **"Keep all three (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | E1 |
| Q-59 | CI minutes: the busiest build month needs about 2,100 GitHub Actions minutes against about 2,000 included. Set a spending limit of about $10 a month for the build months, or run the heavy jobs weekly instead of nightly? | Heavy CI jobs run weekly when minutes run short; no spending-limit increase. **"Accept all six (Recommended)"** (operator, 2026-12-02, AskUserQuestion). | E1 |
| Q-60 | Episteme adapter: who at Episteme owns E-1 to E-5 (corpus change scope, service-to-service text read, entitlement, source-id mapping, published contract and fixture), and when? At switch-on, join CC-NEWS first and rule on replacing it after a shadow run (recommended), or replace it at once? | Replace CC-NEWS at once at switch-on, with no shadow trial. **"Replace at once"** (operator, 2026-12-02, AskUserQuestion). The option text left the owner of E-1 to E-5 and the date unstated for this choice: both stay open and block nothing in this build. | E1, C1 |
| Q-61 | What protects the VM without Cloudflare? | Caddy with Let's Encrypt, one A record in the existing DNS zone, host-firewall connection limits and the app's per-IP and per-account limits; accepted risk: a large flood takes the service down until the operator acts. **"Caddy + Let's Encrypt + host limits (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | D1, C1, C6 |
| Q-62 | Schema conflicts between 06_C1 and 07_C2 | Delegated: **"you can use your best judgement on schema incompatibility issues"** (operator, 2026-12-02, chat). Coordinator's choice: 15_E1 section 5 items 1 to 5 as recommended (uuid document key; unpartitioned embeddings; 06_C1's `embedding_spaces` with 07_C2's template field; `listable` flag for retrieval with a view re-check at hydration; keep `pg_stat_statements`). | O1 |
| Q-63 | Does Q-35 cover reranking documents that deny AI input? | Yes: every document may be reranked by Voyage. **"Yes, rerank every document"** (operator, 2026-12-02, AskUserQuestion) | C2; REQ-B2-11 void |
| Q-64 | May evaluation send article text to the non-Claude judge and labelling vendors? | Yes, only AI-eligible documents and never user data, and only vendors whose recorded terms do not train on API data. **"Allow, only where API data isn't used for training (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | D3, B2 |
| Q-65 | May Ask idempotency records keep the question and answer for 24 hours? | Yes, purged at 24 hours and disclosed in the privacy policy. **"Yes, 24 hours, disclosed (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | B1, B2, C6 |
| Q-66 | The 120% VM stop plus every software cap totals $108.07: how is the $100 cap kept? | When the GCP budget feed reads 100%, `variable_month` is cut to $22.93 for the rest of the month; a residual remains only if more is already spent. **"Cut AI spending when GCP runs hot (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F3; D1, C1 |
| Q-67 | Flood egress: close the public port at 60 GiB a month, or alert only? | Close it, with a manual reopen, beside 20 Mbit/s shaping. **"Close the port at 60 GiB (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F1 |
| Q-68 | Port 80 | Refused. **"Refuse port 80 (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F1; B1 |
| Q-69 | May a suppression keep the public-archive location for put-back? | Yes, never for privacy requests or legal orders, enforced by a CHECK. **"Keep the pointer, never for privacy or legal orders (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F2; B2 |
| Q-70 | Answer labellers | Gemini 4 Carbon and gpt-6.2-sol; the cut order C, B, smaller perturbation check, reserve is accepted. **"Gemini 4 Carbon + GPT-6.2 Sol (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F3 |
| Q-71 | Where Opus labels search relevance | Claude Code sessions started by the operator in small batches, with the account's model-improvement setting off before labelling and the date recorded (human prerequisite). **"Sessions, training setting off (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F3, E1 |
| Q-72 | Idempotency answers inside whole-disk snapshots (up to 14 days) | Accepted and disclosed in the privacy policy. **"Accept and disclose it (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | B2, F2 |
| Q-73 | May a later privacy request or legal order clear an earlier suppression's archive pointer? | Yes, by one audited command that nulls only the pointer columns of earlier rows with the same `scope_hash`, the sole exception to the append-only rule. **"Allow one audited erase (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F2, B2; migration 0001 |
| Q-74 | Cap an account's total monitors? | 20 in every state together; one more is refused with 403 `resource-limit-reached`. **"20 in total per account (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | C5, C6, B1 |
| Q-75 | The residual on the $100 cap after Q-66 (worst modelled month $108.07) | Accepted. **"Accept the residual (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F3; K6 |
| Q-76 | Stored CC-NEWS documents at the Episteme switch (Q-60) | Removed at the switch. **"Remove them at the switch"** (operator, 2026-12-02, AskUserQuestion) | E1; a later round |
| Q-77 | Approving production deploys (required reviewers are unavailable on a private repository on Free, Pro or Team) | Deploy and rollback run only when the operator starts the workflow; credentials are bound to that workflow on main; no plan upgrade. **"You start every deploy by hand (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | D1; §9.9 |
| Q-78 | The 1.2 s target against the step sums (about 1.5 s) | Keyword and vector legs run in parallel on one exported snapshot, and one throwaway VM is measured once after the search code exists (about $2-4, at build time). **"Parallel search, measure early (Recommended)"** (operator, 2026-12-02, AskUserQuestion). Keyword-only search may still miss 450 ms; disclosed in the question | C1, C2; §5.12, §11.8 |
| Q-79 | The $100 residual, corrected (replaces the figures of Q-75) | About $106.80 with the Q-66 cut and $108.80 without it, plus feed lag; GCP high with the workspace limit $100.61. No new control. **"Accept the corrected figures (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | F3; §10.5 |
| Q-80 | Gate thresholds finer than their samples | At most 1 confirmed contradicted sentence, and at most 1 confirmed unsupported sentence naming a person, each read by the operator; any contradiction about a named person fails; miss rate reported, not gating; abstain floor = the largest value with at most 2% development false abstains; a failed last funded run goes to the operator. **"Counts you read (Recommended)"** (operator, 2026-12-02, AskUserQuestion), kept after the correction in Q-87 | D3; §11.9 |
| Q-81 | Launch cuts | All four offered cuts taken: zero-downtime deploys, web forms for legal notices, duplicate-detection step 3, and the real-time user-data backup with the extra edge tools (operator, 2026-12-02, AskUserQuestion). The operator also asked for other candidates (Q-84, Q-85). Safeguards: Q-86 | C1, C3, C6, D1, F1, B2 |
| Q-82 | Ticket size | Balanced granularity, full closing steps. **"Balanced, full closing steps (Recommended)"** (operator, 2026-12-02, AskUserQuestion). T7 (20-35 tickets) holds in part | E1; O4 |
| Q-83 | Shrink the evaluation programme? | No; Q-37, Q-56, Q-58, Q-64, Q-70 and Q-71 stand. **"Keep your rulings (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | D3 |
| Q-84 | Other feature cuts offered (webhooks, Ask streaming, similar documents, AI summaries) | Left unanswered by the operator in the question set (operator, 2026-12-02, AskUserQuestion); no cut is applied, and the features stay | O4 |
| Q-85 | Smaller cuts offered (optional extras, semantic monitors, idempotent Ask and summary retries) | Left unanswered by the operator in the question set (operator, 2026-12-02, AskUserQuestion); no cut is applied | O4 |
| Q-86 | Corrections and safeguards on the Q-81 cuts | Keep all four, with: a 10 s drain (a deploy may fail or hold requests for about 10 s and cuts streams); suppressions, key revocations, account deletions, rights changes and bans still saved at once, other user state about hourly; email legal intake with a written checklist; step 3 off by a setting with its tables kept. **"Keep all four cuts (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | C1, C3, C6, D1, B2 |
| Q-87 | Correction to the Q-80 question (the 56% figure holds only at exactly 1%) | **"Keep counts you read (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | D3 |
| Q-88 | Three smaller fixes | A ρ under 0.97 after tuning makes the gate not passable and the operator decides; the switched-off blurb stays stored, as a stated departure from 05_B2 D7.3; no 12-month ban when a suspended account deletes itself. **"Accept all three (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | C2, B2, C6 |
| Q-89 | The Q-81 cuts saved no tickets (49 to 50 seams, with Q-78 adding one); keep them? | Kept, for simpler operation. **"Keep the cuts (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | C1, D1, F1 |
| Q-90 | Which rights changes are saved at once (Q-86)? | Every change that restricts content, the global blurb switch-off included, is saved at once; loosening waits for the hourly copy, so a restore errs restrictive. **"All tightening, incl. blurb off (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | C1, B2; §3.11 |
| Q-91 | Proof for publisher requests | The operator asked: "Do we need to prove this at all? I'd rather not be sending emails". After the trade-off was explained: an email from the outlet's own domain that passes DMARC suffices for every scope (URL, path prefix, host, `crawl_blocked`); no written confirmation, no DNS record, no outbound mail. **"Sender's domain only (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | B2, C6; §2.9 |
| Q-92 | Incomplete DMCA notices that carry elements (ii) to (iv) | The operator replies once with a fixed template listing the missing elements, per §512(c)(3)(B)(ii) as applied by §512(d). This is the only outbound mail. **"Keep it, template reply (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | B2; §2.9 |
| Q-93 | Three defaults from the delta review | A suspension takes effect even if its safety record cannot be uploaded (it is retried); legal-intake mail is kept 3 years after a request closes; the privacy page names the mail provider, supplied at H13. **"Accept all three (Recommended)"** (operator, 2026-12-02, AskUserQuestion) | C1, C6, B2 |
| Q-94 | Ratification of the build gates of §11.9 (Q-58) | Approved as written. **"Approve as written (Recommended)"** (operator, 2026-12-03, AskUserQuestion) | §11.9 |
| Q-95 | Four calls made by the review and fold agents | Accepted: the separate no-network, no-secrets `extract` service; a lower `window_days` is a capacity change and writes no safety record; rejected legal senders are not told; the 2-business-day target is to enter a request and send its one reply if due. **"Accept all four (Recommended)"** (operator, 2026-12-03, AskUserQuestion) | C3, C6, B2 |
| Q-96 | Ratify | Ratify, then run decompose-spec; stop before orchestrate-build. **"Ratify, then decompose (Recommended)"** (operator, 2026-12-03, AskUserQuestion) | O4 |

## Change log

- 2026-12-01T17:24:09Z — Ledger created by synthesize-spec mode=plan from the brief (decisions D1–D21, constraints K1–K13): streams A (ground truth), B (contracts and policy), C (design), D (operations, cost, quality) and E (build shaping), 15 rows; process rows O1–O4; open questions Q-22 to Q-28. Waiting on the operator's plan approval before row A1 runs.
- 2026-12-01T17:25:37Z — Gate G0 passed: the operator approved the plan (Q-29) and accepted the working defaults Q-23, Q-24, Q-25, Q-27 and Q-28; Q-22 and Q-26 stay open. Wave 1 (A1, A2, A3, B1, B2) dispatched as a fan-out workflow.
- 2026-12-01T18:11:18Z — Wave 1 finished: rows A1, A2, A3, B1 and B2 are done (notes 01–05 and the seed outlet list), with no paid API calls. Fold recorded (items routed to wave 2); operator questions Q-30 to Q-41 added. Waiting on the mid-design gate before row C1 runs.
- 2026-12-01T18:19:26Z — Mid-design gate passed: the operator ruled Q-22 and Q-30 to Q-42 (blurb built but off; no feed polling, CC-NEWS only; AI-use gate matches Episteme; non-Claude offline judge for Answer faithfulness; working defaults by ruling [reworded for publication, OSS.1, 2026-12-07]; six defaults accepted; a small Claude cost sample allowed). Design wave next, starting with row C1. (retro: wording edited by OSS.1, the spec amendment of 2026-12-07; the act and its date unchanged)
- 2026-12-01T18:21:53Z — Design wave dispatched as one dependency-ordered workflow: C1 and C2 first; C3, C5, C6 and D1 after C1 (C5 also after C2); C4 after C2; D2 after C3, C4 and D1; D3 after C2 and C4; E1 last. Only C4 may make paid calls (Claude, at most $3, Q-41).
- 2026-12-01T21:27:40Z — Design rows C1, C2, C3, C4, C5, C6, D1, D2 and D3 are done (notes 06–14 and the capacity worksheet); C4 spent $1.49 on its Claude sample, within Q-41. Their operator questions are recorded as Q-43 to Q-56 for the next gate. Row E1 is still running.
- 2026-12-01T21:40:33Z — Row E1 is done (note 15, the build ladder); the design wave is complete, with $1.49 of paid calls in total. Fold for the synthesis recorded; E1's operator questions added as Q-57 to Q-60. Program paused at the operator's request; the synthesis (O1) is next on resume.
- 2026-12-02T17:37:53Z — Pause lifted. The operator ruled Q-26 and Q-43 to Q-65 (no Cloudflare, no committed use, 3 and 10 quotas, frozen outlet list, model labelling, replace at once at switch-on). Ruling-delta rows F1 to F3 added before the synthesis and dispatched.
- 2026-12-02T18:14:57Z — Ruling-delta rows F1, F2 and F3 are done (notes 16–18, migration 0001, regenerated worksheet; no paid calls). The operator ruled Q-66 to Q-72. Two migration follow-ups and the synthesis dispatched.
- 2026-12-02T19:32:05Z — Synthesis done (row O1): a draft spec of 482 requirement ids (11 withdrawn), its sources, build script and checker; migration 0001 follow-ups re-tested. The operator ruled Q-73 to Q-76. Adversarial review dispatched.
- 2026-12-02T20:37:17Z — Review (row O2) returned 80 findings, all dispositioned in Appendix E. The operator ruled Q-77 to Q-83 and Q-86 to Q-88; Q-84 and Q-85 were left unanswered, so nothing is cut from them. The rulings fold into the spec next, then the delta review.
- 2026-12-02T21:34:06Z — O2 done: findings dispositioned in Appendix E and Q-77 to Q-88 folded in. O3 delta review: 28 findings, 12 accepted, 13 adapted, 3 deferred; the open ones go to the operator. O3 stays in progress until they are settled.
- 2026-12-03T00:16:52Z — Operator ruled Q-89 to Q-93 on the O3 questions. Coordinator decision: the four L2 throttles that the fold removed are restored, because the Q-81 option text ("Fewer incident commands too", under the backup-and-edge-tools option) never named them.
- 2026-12-03T00:42:13Z — O3 done: Q-89 to Q-93 and the throttle restore folded in; a fresh delta check found 8 more, all applied. Appendix E holds 116 findings. Ratification (G2) begins.
- 2026-12-03T00:43:44Z — Ratified (row O4, gate G2): the operator ruled Q-94 to Q-96; the spec is canonical and docs/decomposition-prompt.md is written. Ledger frozen at ratification, round 1.
