# Episteme Search

A news search API on one machine, under \$100 a month.

Episteme Search is a public, Episteme-branded search API over recent US news, for developers and AI agents, at
`search.episteme.live`. It indexes Common Crawl's CC-NEWS, answers questions with cited sentences from Claude Opus 5.5,
and never shows article text. Everything runs on one Google Cloud VM with Postgres, inside hard spending caps. It is
part of Episteme, and it is built so that it can merge into Episteme later.

**Status:** the spec is canonical (v1.1, ratified 2026-12-03, rulings Q-1 to Q-102) and decomposed into tickets; the
build has not started. No code yet.

This page summarises [the spec](docs/episteme-search-spec.md). Where the two differ, the spec governs. A richer version
of this page is in [`docs/overview/`](docs/overview/episteme-search-overview.html) (download it and open it in a browser).

| 18 | about 1.06 M | 426 | \$93.81 | 1.2 s | 57 |
|---|---|---|---|---|---|
| endpoints under `/v1`, plus signed webhooks | articles searchable, a 90-day window | US outlets, about 11,800 articles a day | expected monthly bill, \$100 hard cap | p95 target for a reranked first page | build tickets in 7 stages, 3 gates |

**Contents:** [Architecture](#architecture) · [API](#api) · [Ingest](#ingest) · [Search](#search) ·
[Ask and summaries](#ask-and-summaries) · [Monitors and MCP](#monitors-and-mcp) · [Content rules](#content-rules) ·
[Money](#money) · [Operations](#operations) · [Build plan](#build-plan) · [Not built, and later](#not-built-and-later) ·
[Repository map](#repository-map)

## Architecture

One VM holds every service and all the state. Six containers run in one Docker Compose project. Postgres stores
everything: article text, vectors, jobs, accounts and the usage ledger. Only port 443 serves; port 80 is refused. The VM
calls out to five outside services. Backups, the spend capper and the image registry sit outside the VM, so they
survive it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview/architecture-dark.svg">
  <img alt="Architecture: callers reach a Caddy proxy on port 443 of one Google Cloud VM. Inside, the API and the worker share one Postgres with pgvector, and a sandboxed extract service parses HTML for the worker over a Unix socket. The API calls Anthropic, GitHub and Voyage; the worker calls Voyage and Common Crawl and posts webhooks. Snapshots, a backup bucket, a budget capper and an image registry sit outside the VM." src="docs/overview/architecture-light.svg">
</picture>

The green lines carry public requests: callers to the proxy, the proxy to `api`, `api` to Postgres. The proxy and
Postgres share no network. `extract` has no network at all and talks only to `worker`. Dashed boxes are outside
vendors, each reached through a client pinned to its host.

| Service | What it does | Memory limit |
|---|---|---|
| `proxy` | Caddy terminates TLS (Let's Encrypt), enforces request limits and deadlines, streams answers, writes the request log. | 192 MiB |
| `api` | FastAPI on uvicorn: the 18 endpoints, MCP, sign-in and the console. One endpoint registry drives routes, OpenAPI, MCP tools and metering. A deploy restarts it and can hold requests for about 10 s. | 1 GiB |
| `worker` | One asyncio process: polls CC-NEWS, runs the ingest pipeline and embedding, the monitor sweep, webhook delivery, retention and the Postgres job queue. | 1.5 GiB |
| `extract` | Parses untrusted publisher HTML into text and metadata. No network, read-only filesystem, no secrets, its own user. | 1 GiB |
| `db` | Postgres 18.7 with pgvector 0.8.7: 43 tables from migration 0001, full-text indexes and vectors side by side. | none |
| `migrate` | Applies numbered SQL migrations and checks the restore gate, once per release, before `api` and `worker` start. | — |

Stack: Python 3.14, FastAPI, psycopg 3 with raw SQL (no ORM), httpx. One app image per release serves four of the
services, so a rollback is the previous image digest.

## API

Six capabilities share one contract in Episteme's `/v1` style. Callers sign in with GitHub, create `esk_` API keys,
and work within per-account daily quotas. Every success, error and quota header follows Episteme's own `/v1`
conventions, so the service can merge into Episteme later.

| Capability | Endpoints | What a caller gets |
|---|---|---|
| Search | EP-01 `GET /v1/search`, EP-07 sources | Hybrid keyword and meaning search, syndicated copies merged, reranked, with a recency boost; stable pages from a frozen result set. |
| Documents | EP-02, EP-03, EP-04 similar | Metadata, the link, provenance and freshness clocks, a cached AI summary if one exists; lookup by URL; similar articles from stored vectors. |
| Summaries | EP-05 | A two-to-three-sentence AI summary, made once per article on request, then cached for everyone. |
| Ask | EP-06, JSON or stream | A short answer, one sentence per line, each citing articles; it says "insufficient evidence" rather than guess. |
| Monitors | EP-08 to EP-14, WH-1 | Saved queries whose new matches are polled or pushed by signed webhook. |
| MCP | EP-18 `POST /v1/mcp` | Nine tools for AI agents, each a façade over one endpoint, with the same keys, quotas and rules. |

Also: EP-15 usage, EP-16 versions and EP-17 the OpenAPI document. Daily quotas per account: 3 Asks and 10 generated
summaries (Q-55); 20 stored monitors (Q-74).

## Ingest

An article takes ten steps from CC-NEWS to searchable. The worker reads each new CC-NEWS file by byte ranges and keeps
only pages from the 426 registered US outlets. The first four steps know about WARC files and HTML. The last six are
shared, so a different source can feed them later.

```mermaid
flowchart TB
  CC[("Common Crawl<br>CC-NEWS WARC files")]
  subgraph AD["CC-NEWS adapter"]
    direction LR
    S1["S1 Discover<br>new WARC files become jobs"] --> S2["S2 Stream<br>byte-range segments"] --> S3["S3 Pre-filter<br>one of the 426 outlets"] --> S4["S4 Extract<br>HTML to text, sandboxed"]
  end
  subgraph PL["Shared pipeline"]
    direction LR
    P1["P1 Identity<br>canonical URL, document id"] --> P2["P2 Admit<br>outlet, language, length,<br>window, removals"] --> P3["P3 Rights<br>AI-use opt-outs,<br>teaser-only pages"] --> P4["P4 Dedup<br>same URL, same body,<br>Simhash near-copies"] --> P5["P5 Write<br>rows and resume point<br>in one transaction"] --> P6["P6 Embed, publish<br>Voyage vectors,<br>then the article goes live"]
  end
  EP["Episteme adapter<br>later, joins at P1"]
  CC --> AD
  AD --> PL
  EP -.-> PL
```

- **Ported from Episteme.** The rights-signal parser, the extraction quality guard, the URL canonicalizer and the
  dedup rules are ported from Episteme at commit `7f69402d`. The port keeps the rules and values, not the Scala code.
  Both systems then agree on identity and rights, which makes the later switch clean.
- **Freshness.** About 3 hours behind publication at the median, up to a day at p95.
- **Volume.** About 11,800 English articles a day; 11% are syndicated copies.
- **Resumable.** Every step is an idempotent job, so a killed worker resumes where it stopped.
- **Backfill.** On first deploy, a backfill loads 90 days, about \$3.41 of embedding.

## Search

Search runs two legs in parallel, then fuses, reranks and freezes.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview/search-dark.svg">
  <img alt="Search pipeline: a query runs a keyword leg in Postgres and a vector leg in parallel; results are collapsed, fused by reciprocal rank, reranked by Voyage, boosted for recency and frozen into a stable set." src="docs/overview/search-light.svg">
</picture>

Removals and filters apply inside both legs, before any limit, so a removed article can never appear. Similar
documents reuse the stored vector of the anchor article and make no Voyage call.

- **hybrid** (default): both legs, fused and reranked.
- **lexical**: Postgres full text only, no vendor call.
- **semantic**: vectors only, reranked.

If Voyage fails, search degrades to keyword or unreranked results and says so in the response. Filters and removals
never degrade.

| First page, p95 on the VM | Target |
|---|---:|
| keyword only | 450 ms |
| hybrid, no rerank | 0.8 s |
| hybrid, reranked | 1.2 s |
| later pages | 100 ms |

Measured once early on a throwaway VM (Q-78). Keyword-only may miss 450 ms: it measured 494 ms on a laptop.

## Ask and summaries

Ask cites every sentence and refuses before it pays to guess.

```mermaid
flowchart TD
  Q(["Question"]) --> AD["Admit<br>one Ask at a time, 3 a day,<br>monthly Claude budget left"]
  AD --> RT["Retrieve<br>hybrid search, copies merged,<br>up to 100 candidates"]
  RT --> EL["Keep allowed sources<br>skip AI-use opt-outs and teaser-only pages,<br>count them in the response"]
  EL --> EV{"Usable evidence?"}
  EV -->|no| AB(["Answer: insufficient evidence<br>no Claude call, no cost"])
  EV -->|yes| RS["Reserve the worst-case cost<br>in the ledger"]
  RS --> GN["Claude Opus 5.5<br>one sentence per line,<br>each ending in citation markers"]
  GN --> GT["Gate each sentence<br>citations resolve, links stripped,<br>no 10-word run from a source,<br>numbers found in the cited source"]
  GT --> PS{"Passes?"}
  PS -->|no| DR["Sentence dropped"]
  PS -->|yes| ST["Stream it<br>SSE or one JSON reply,<br>90 s deadline"]
  ST --> SE(["Settle: the real cost<br>replaces the reservation"])
```

**Summaries** are made only on request, once per article, and cached for every caller: two or three sentences, at
most 90 words, through the same verbatim guard. A cache hit costs a read, not a generation. Each account gets 10
generations a day.

**Spending guards on Claude:**

- `llm_month` is \$20, paced daily by `llm_day`.
- At zero budget, Ask and summaries answer 503 while search keeps working.
- A dedicated Anthropic workspace with a \$22 spend limit is the vendor-side backstop.
- Answers are labelled as generated, with the model named.

## Monitors and MCP

Monitors sweep every minute; MCP wraps the same engine.

**Monitors**

- One global sweep every 60 s matches new articles against every active monitor. There is no job per monitor.
- Matches are kept 30 days. Delivery is by polling with a signed cursor, or by signed webhook: up to 25 matches a
  delivery, at most 6 attempts, no redirects followed.
- Webhooks leave through an SSRF guard that refuses private and internal addresses.
- Up to 20 monitors per account in every state together. A failing webhook suspends its monitor.

**MCP for AI agents**

- One endpoint, `POST /v1/mcp`, with the same `esk_` key as a bearer token, never in the URL.
- Nine tools, including `search_news`, `get_document`, `find_similar_documents` and `ask_news`. Each is a façade over
  one endpoint, with its scope, quota and ledger row.
- Monitors are not writable over MCP; OAuth for MCP is a later item.

## Content rules

Article text is stored to search and ground answers, and never shown.

- **Outputs** carry metadata, the link and generated prose only. A 10-word verbatim guard runs on everything
  generated.
- **The publisher's own description** is built with guards but ships off, until a later ruling (Q-22).
- **An AI-use opt-out** keeps an article away from Claude and from evaluation vendors. It is still indexed, embedded
  and reranked (Q-35, Q-63).
- **Removals** apply on every read path within 60 s of the operator's command. A privacy request or legal order also
  erases the archive pointer.
- **Legal intake is by email.** A publisher request passes if it comes from the outlet's own domain and passes DMARC.
  The one outbound mail is a fixed reply to an incomplete DMCA notice (Q-91, Q-92).
- **No email is stored for users.** Sign-in is GitHub with no scope. Accounts can be exported and deleted.
- **Query text is kept 30 days,** in the request log only (Q-28). The usage ledger and error logs never hold it.
- **Coverage gap, stated publicly:** most national papers are absent until Episteme's corpus arrives, because many ask
  Common Crawl not to crawl them.

## Money

The \$100 cap is split before any money is spent. Each line has its own budget, enforced in software before a call goes
out. Vendor limits and a GCP capper sit behind that.

| Line | Month |
|---|---:|
| GCP and edge, expected | \$63.50 |
| Claude cap, `llm_month` | \$20.00 |
| Voyage cap, `voyage_month` | \$11.00 |
| Other fixed | \$0.27 |
| Headroom | \$5.23 |
| **Total** | **\$100.00** |

Four layers, in the order they act:

| Layer | What it does |
|---|---|
| 1 · Software budgets | Claude money is reserved before each call; daily pacing (`llm_day`, `voyage_day`) and monthly caps refuse work, never overspend. |
| 2 · Vendor limits | Anthropic workspace spend limit \$22; Voyage rate limits, lowered after the backfill. |
| 3 · GCP budget \$64 | At 100% of the GCP budget, AI spend for the month is cut to \$22.93. An egress ceiling of 60 GiB closes the port. |
| 4 · Capper | A Cloud Run function stops the VM at \$76.80 (120%). Requests stop; data is kept. |

| Case | Month |
|---|---:|
| Expected bill at the design point | \$93.81 |
| Every software cap reached, GCP as expected | \$94.77 |
| Worst modelled month: GCP runs to the capper's stop, AI spend cut, the stopped VM billed to month end (accepted, Q-79) | about \$106.80 |

Demand for Claude at the design point is \$42.70 a month, so the \$20 cap and the 3-Ask quota bind. Evaluation during
the build is capped at \$20 in total.

## Operations

One operator runs it, and every deploy is started by hand.

**Deploy and rollback**

1. Every push runs lint and tests with no cloud credentials. Pushes to `main` also build the `app` and `db` images
   and push them by digest.
2. The operator starts `deploy.yml`. Google gives its deploy token only to that workflow, on `main`, started by the
   operator (Q-77).
3. `es-deploy` runs over IAP SSH: a snapshot if migrations are pending, then pull, migrate, restart (about 10 s of
   held requests) and a probe.
4. Rollback is the same workflow with the previous digest.

**Edge without a CDN.** Caddy and Let's Encrypt on port 443 only; port 80 refused; no HTTP/3. Connection limits in
nftables, per-IP and per-account limits in the app. A large flood can take the service down, and that is accepted
(Q-61).

**Backups and restore**

| Copy | Schedule |
|---|---|
| Data-disk snapshots | every 4 h, kept 11 days |
| User-state copy to the bucket | hourly |
| Safety records | before each restricting change commits |

Safety records cover every change that restricts: suppressions, summary purges, key revocations, account deletions,
bans, outlet and policy tightenings. On restore, a gate re-applies them before the service opens, so an old backup can
never bring back removed content or a revoked key. A restore drill is part of the launch gate.

**Watching it.** Cloud Monitoring alerts to a role address, an uptime check, journald logs, and metrics on cost,
latency and gate drops.

## Build plan

57 tickets in seven stages, stopped by three quality gates. The order is data, then reads, then money, then the
public, then the deploy. Each ticket is sized to one fresh agent session. Human steps (H) are things only the operator
can do. A gate stops the build until the operator rules on its readout.

```mermaid
flowchart TB
  subgraph R1["Data and search"]
    direction LR
    M0["M0 data · 9 tickets<br>schema, queue, registry,<br>ingest, extraction, dedup<br>H2 repo, H21 Episteme"] --> M1["M1 search · 16 tickets<br>API, keys, retrieval,<br>removals, search evaluation<br>H20, H3, H4, H5"] --> G1{{"GATE-G1<br>search quality"}}
  end
  subgraph R2["Documents and generation"]
    direction LR
    M2["M2 documents · 1 ticket<br>document reads, similar"] --> M3["M3 generation · 9 tickets<br>quotas, Claude module, Ask,<br>summaries, answer evaluation<br>H6, H7"] --> G2{{"GATE-G2<br>answer quality"}}
  end
  subgraph R3["The public and the deploy"]
    direction LR
    M4a["M4a · 6 tickets<br>monitors, webhooks, MCP"] --> M4b["M4b · 4 tickets<br>sign-in, console,<br>docs, legal<br>H13, H14"] --> M4c["M4c · 12 tickets<br>infrastructure, capper,<br>deploy, backups, launch run<br>H8, H11, H12, H15, H18, H19"] --> G3{{"GATE-G3<br>launch"}} --> OP(["Sign-ups open"])
  end
  R1 --> R2 --> R3
```

After GATE-G3 the operator opens sign-ups. A first-month ticket follows within 30 days, and nine closing tickets
(capstone, reconciliation, docs) end the chain: 87 rows in all, in
[`docs/tickets/00_MANIFEST.md`](docs/tickets/00_MANIFEST.md).

| Gate | What must hold |
|---|---|
| GATE-G1 · search quality | Known-item MRR@10 at least 0.80; compressed-vector agreement ρ at least 0.97; the relevance judge calibrated against Opus labels. |
| GATE-G2 · answer quality | Unsupported plus contradicted sentences at most 3%; at most one confirmed contradiction, read by the operator; no contradiction about a named person; citation precision at least 0.90; rerank on only if it earns it. |
| GATE-G3 · launch | The full answer evaluation re-run, ρ on the production corpus, VM latency, backfill complete, a timed restore drill, the capper tested live, budgets matching the worksheet, the human steps done. Then the operator opens sign-ups. |

## Not built, and later

**Not built in this release**

- Feed polling, publisher fetching, robots and `tdmrep.json` readers; CC-NEWS is the only source.
- A CDN or other edge network, IPv6, HTTP/3, bot challenges; a larger VM or a committed-use discount.
- Zero-downtime deploys, automatic rollback, a real-time copy of user state, web forms for legal notices, cross-outlet
  MinHash dedup, automatic flood blocks.
- Vector ANN indexes and BM25 extensions; they are graduation steps with stated triggers.
- Verbatim display, image URLs, paid tiers, email to users, MCP OAuth, the refusal fallback.

**The Episteme switch-on.** When Episteme's corpus is ready, an Episteme adapter enters the pipeline at P1 and replaces
CC-NEWS at once, with no shadow run. Stored CC-NEWS articles are removed (Q-60, Q-76). The API does not change.

**When it outgrows the VM.** Nothing grows. The searchable window shortens from 90 days, to no less than 30 without a
new ruling (Q-43).

## Repository map

| Path | What it is |
|---|---|
| [`docs/episteme-search-spec.md`](docs/episteme-search-spec.md) | The canonical spec, built from `docs/spec_src/`. Part 0 is the place to start; rulings are in Appendix B. |
| [`docs/overview/`](docs/overview/) | The visual overview page and the diagrams on this page (`build_svgs.py` regenerates the SVGs from the page). |
| [`docs/tickets/00_MANIFEST.md`](docs/tickets/00_MANIFEST.md) | The 87-row build chain: tickets, human steps and gates. |
| [`docs/build/LEDGER.md`](docs/build/LEDGER.md) | The build ledger: where the build stands. |
| [`docs/adr/`](docs/adr/) | Decision records. |
| [`docs/README.md`](docs/README.md) | The map of the documentation tree, and how each part may change. |
