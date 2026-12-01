# episteme-search — founding brief

Frozen at program start (2026-12-01). It records the operator's founding request and the decisions the operator
made interactively before the program began. Square brackets mark an editorial redaction or a clarification; the
quoted text is otherwise verbatim.

## The request (operator, 2026-12-01, chat)

> If we were to decompose the final prod [prior exa-scale design] spec into tickets and try to implement it, we
> would be on the hook for millions in GCP spend, and we'd be starting out with highly optimized complex systems
> even before achieving any amount of scale, right? Basically, I'm wondering if we can think about how to translate
> our final rigorous canonical production-grade exa-scale spec into a much simpler, maximally-cheap, micro-scale
> live production POC, of sorts. Do some reasoning and critical thinking on this, and let's reason through it
> together, with you raising questions/clarifications/judgement calls and so on to me interactively as we go. The
> goal is to produce a spec that we can plausibly run through [agent-skills] orchestrate-build program to produce a
> live, small-scale clone of Exa's core functionality, but without boiling the ocean on implementation complexity,
> and while ideally keeping costs under $100/mo, or on the order of 100s of dollars per month, basically as low as
> possible

## Decisions made before the program (operator, 2026-12-01, AskUserQuestion unless noted)

Each row gives the question in brief and the operator's answer verbatim. Later rows refine earlier ones.

| # | Question (abridged) | Answer (verbatim) |
|---|---|---|
| D1 | Who uses the live POC? | "Public free tier" |
| D2 | What should it index? | "Perhaps we can just focus on US news? We may have a look at the work currently in progress in [the Episteme-r2 repository] and see if anything could be reused. I believe the crawler is being spun up at staging.episteme.live now." |
| D3 | How should models run? | "Hosted APIs (Recommended)" |
| D4 | Where should it run? | "GCP single VM (Recommended)" |
| D5 | What may the public tier return for news text? | "Full text, opt-out aware" (superseded by D9) |
| D6 | Which surfaces in the first live release? | "Search + Contents + Find Similar, Answer, Monitors, MCP server" |
| D7 | Hard spending ceiling? | "~$100/mo total (Recommended)" |
| D8 | How to use Episteme-r2, given it has no live corpus yet? | "hmm, not even in staging? we may consider just seeding our initial corpus with some cheap / readily available data and swap in the episteme corpus later when it's ready?" |
| D9 | What counts as an opt-out, given full text? | "Match Episteme" [Episteme's posture: store full text internally; display only a summary plus a link; zero verbatim text until counsel signs off] |
| D10 | Language and stack? | "Python (Recommended)" |
| D11 | Where the spec and code live? | "New repo for spec + code (Recommended)", then "Under the Episteme name", then "episteme-search at [the local episteme-search folder] (Recommended)" |
| D12 | Seed corpus? | "CC-NEWS only (Recommended)" |
| D13 | What fills the summary slot? | "Publisher blurb + on-demand AI (Recommended)" |
| D14 | Searchable window? | "90 days (Recommended)" |
| D15 | Public sign-up? | "GitHub OAuth (Recommended)" |
| D16 | Which Claude model for Answer and summaries? | "Claude Opus 5.5" |
| D17 | How to produce the spec? | "probably somewhere between Lean draft + review and full synthesize-spec program. I'm leaning towards full synthesize-spec program, though. I want to actually productionize this demo", then "Right-sized program (Recommended)" |
| D18 | Service name and host? | "let's host it at an episteme.live subdomain", then "search.episteme.live (Recommended)" |
| D19 | Opus 5.5 under the budget? | "Tight quotas, keep $100 cap (Recommended)" |
| D20 | May this project cite the prior design spec publicly? | "No, keep them unlinked" |
| D21 | API shape under the Episteme brand? | "Episteme-native API (Recommended)" |

Context the operator was given before answering (coordinator's notes, not decisions):
- Embeddings and reranking: Anthropic offers no embedding model and points to Voyage AI (MongoDB). `voyage-4-lite`
  and `rerank-3-lite` list at $0.02 per million tokens with 200M free tokens each (MongoDB pricing page, read
  2026-12-01). Claude Opus 5.5 lists at $4 / $20 per million input / output tokens; thinking cannot be disabled on
  it, and thinking tokens bill as output.
- Episteme-r2 (read-only exploration, 2026-12-01): its new crawler has not yet fetched a real publisher; staging
  replays synthetic sources; its planned production costs about $1.1k/month. Reusable: a vetted US source list
  (~141 outlets), a feed catalog, designs for polling cadence, URL canonicalization, robots and AI-use opt-out
  handling and a dedup cascade, and a Python trafilatura extraction sidecar. Its planned `/v1` API is story-centred
  (stories, claims, disagreements, watchlists, feed, per-story ask, MCP) and has no document-search endpoints.

## Key points (the constraints the program works within)

| Id | Constraint |
|---|---|
| K1 ⚑ | **Product:** episteme-search, a public, Episteme-branded US-news **document search API** with Episteme-native contracts (not a drop-in clone of any other vendor's wire format), offering search, document contents, similar documents, Answer, Monitors and an MCP server (D6, D21). Its contracts follow Episteme's `/v1` conventions so the service can merge into Episteme later. |
| K2 ⚑ | **Users:** a public free tier with GitHub OAuth sign-up and API keys (D1, D15). |
| K3 ⚑ | **Corpus:** US news only, a 90-day searchable window, seeded from Common Crawl's CC-NEWS only; Episteme's corpus replaces or joins it later through a document-source adapter, without changing the API or index (D2, D8, D12, D14). |
| K4 ⚑ | **Content:** match Episteme. Full text is stored internally for indexing and for Answer; outputs carry no verbatim article text, only metadata, the link, the publisher's own blurb and an on-demand AI summary; Answer outputs synthesized prose with citations. Explicit AI-use opt-out signals exclude a document from LLM input (D9, D13). Whether the publisher blurb counts as verbatim text is open (Q-22). |
| K5 ⚑ | **Models:** hosted APIs: Voyage AI for embeddings and reranking; Claude Opus 5.5 for Answer and on-demand summaries (D3, D16). |
| K6 ⚑ | **Cost:** a hard cap of about $100 per month in total, enforced in software; tight per-user quotas on LLM features; a global monthly LLM budget with an automatic shut-off (D7, D19). |
| K7 ⚑ | **Hosting:** one GCP VM (us-central1 unless a row finds a reason otherwise), at `search.episteme.live` (D4, D18). |
| K8 ⚑ | **Stack:** Python (D10). |
| K9 ⚑ | **Repository:** `episteme-search`, private (D11). |
| K10 ⚑ | **Unlinked:** the program may read the prior exa-scale design spec as a private input, but nothing it writes names or links that spec or its repository; whatever this project needs from it is restated (D20). Contracts are designed for Episteme, not copied from any other vendor's API documentation. |
| K11 ⚑ | **Production-grade:** the demo is meant to be productionized (D17): tests, CI, observability, backups, security, abuse controls and an operations runbook are in scope; scale machinery is not. |
| K12 ⚑ | **Process:** a right-sized synthesize-spec program (about 12–15 rows, three gates, one adversarial review plus a delta round) that ends in a spec `decompose-spec` can turn into an `orchestrate-build` run (D17). |
| K13 | **Privacy:** nothing in this repository carries personal data, local machine paths, secrets or API keys; dates are UTC. |
