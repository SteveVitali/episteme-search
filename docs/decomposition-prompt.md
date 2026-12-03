# Decomposition prompt: episteme-search

The frozen hand-off from the spec program to `decompose-spec`. The spec
[episteme-search-spec.md](episteme-search-spec.md) was ratified by the operator on 2026-12-03 (Q-94 to Q-96 in the
[research ledger](research-ledger.md), which is now frozen). This file copies Part 11 §11.10 of the spec; if the two
ever differ, the spec wins and this file is corrected.

## Run line

```text
decompose-spec spec=docs/episteme-search-spec.md build_name=episteme-search dispatch_target=headless
  granularity=balanced mode=seed tail=full sequence_prefix=true ledger=true tickets_dir=docs/tickets

req_id_pattern: REQ-(A[1-3]|B[12]|C[1-6]|D[1-3]|E1|F[1-3])-[0-9]{2}
```

| Input | Value |
|---|---|
| `balanced` | about 8 ids a ticket (Q-82, with the full tail) |
| Line required by `tail=full` | "REC.1 reads live state (the deployed service's alerts, uptime check, last restore drill and budget configuration), because the chain ends in a public deploy. REC.2 reads committed state only. REC.3 reads Episteme-r2 at a pinned commit for E-1 to E-7." |
| Markers | the 16 HUMAN rows of §11.8; GATE-G1 to GATE-G3 |
| Landing | chain pull requests land on `main` oldest first, as §11.1 states; tickets never merge and never start `deploy.yml` (Q-77) |
| Skeleton | M4c.8, after GATE-G3. The tail does not wait for it; until it runs, its three ids are reported open (O1) |
| Seams | §11.2, as an input to the partition |
| Revision | the plan is revisable at run time |

**Invariants.** Every ticket carries them.

| Id | Invariant |
|---|---|
| I-1 | No surface or log carries body text; the canary stays green |
| I-2 | Retrieval uses `listable` with the window bound on `published_at`; reads by id and hydration re-check through the views (Part 03 §3.5). Filters apply before any `LIMIT` |
| I-3 | `es/llm` is the only Anthropic importer; `prompt_rights` is mandatory; no call goes out without a reservation |
| I-4 | No real Voyage client without `voyage_training_opt_out_at`. No teaser body reaches Voyage. Documents that deny AI input are embedded and reranked (Q-35, Q-63) |
| I-5 | No network in tests, except the marked steps of §11.6 |
| I-6 | No third-party text in git |
| I-7 | M0.2 owns migration 0001, which is `docs/design/schema/0001_init.sql`. Later migrations are additive and linted |
| I-8 | No secret in environment variables, images, the repository, CI or logs. The local environment file of H3, H4 and H6 belongs to the operator's evaluation runs, outside the repository |
| I-9 | Query text stays in its allowed stores (§11.5) |
| I-10 | One endpoint registry |
| I-11 | Strict input, problem documents, additive wire shapes |
| I-12 | `es.clock` only |
| I-13 | Claude reserves before calling; Voyage checks, then commits |
| I-14 | No feed polling, publisher fetching, robots reads or email |
| I-15 | Only the audited command writes the blurb switch |
| I-16 | Clients are pinned to their hosts; webhooks go only through the SSRF guard |

**Out of scope for this build:**

| Area | Not built |
|---|---|
| Sources | feed polling, publisher fetching, robots and `tdmrep.json` readers (Q-42); the outlet candidate ledger and report (Q-51); non-English outlets and aggregators (Q-31, Q-32); enabling the Episteme adapter (§11.12); a shadow run (Q-60) |
| API | a corpus listing endpoint; monitor writes over MCP; the `sections` filter; OAuth for MCP (Q-36); verbatim display and image URLs (K4); paid tiers |
| Retrieval | BM25 extensions and ANN indexes (graduation, §11.11) |
| Generation | the refusal fallback (Q-52; REQ-C4-26 is a MAY) |
| Accounts | email (Q-23, Q-38); storing GitHub email or tokens |
| Edge | a third-party edge network, IPv6, HTTP/3, bot challenges (Q-44, Q-61); a port-80 redirect (Q-68); automatic blocks, an allow-only mode and an outside probe (Q-81) |
| Operations | zero-downtime deploys and automatic rollback; a real-time copy of user state, safety records apart; web forms for legal notices and domain verification; dedup rung 3 switched on (Q-81, Q-86) |
| Hosting | a staging environment; a second VM; Kubernetes or Cloud Run for the app (the capper is the one function); Terraform; a larger VM or a committed-use discount (Q-26, Q-43, Q-54) |

## Binding constraints

The brief's constraints bind every ticket ([brief.md](brief.md)). Later operator rulings refine them; the decision
register is Appendix B of the spec.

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
| K10 ⚑ | **Unlinked:** nothing the build writes names or links any prior design this project drew on; what it needs is restated in the spec. Contracts are designed for Episteme. |
| K11 ⚑ | **Production-grade:** the demo is meant to be productionized (D17): tests, CI, observability, backups, security, abuse controls and an operations runbook are in scope; scale machinery is not. |
| K12 ⚑ | **Process:** a right-sized synthesize-spec program (about 12–15 rows, three gates, one adversarial review plus a delta round) that ends in a spec `decompose-spec` can turn into an `orchestrate-build` run (D17). |
| K13 | **Privacy:** nothing in this repository carries personal data, local machine paths, secrets or API keys; dates are UTC. |

Also binding on the decomposition:

- **Requirement ids** match `REQ-(A[1-3]|B[12]|C[1-6]|D[1-3]|E1|F[1-3])-[0-9]{2}`. 483 ids are defined, 14 of them
  void; Appendix A indexes them, and `docs/spec_src/requirements.csv` is the machine-readable copy. Each live id
  belongs to exactly one seam of §11.2; 46 acceptance clauses close at a later seam (§11.1).
- **Reserved strings** are Appendix D of the spec.
- **Human steps and gates.** The HUMAN rows of §11.8 and GATE-G1 to GATE-G3 of §11.9 are markers that stop the
  chain; their thresholds were approved at ratification (Q-94) and do not change during the build.
- **Money.** No ticket spends money or calls a vendor except the `ag` seams of §11.2, after their HUMAN rows. No
  ticket merges to `main` or starts `deploy.yml` (Q-77).
- **Privacy.** No personal data, local machine paths, secrets or keys in the repository (K13, I-8).

## Where the evidence is

- Research index: Appendix C of the spec; the notes are in [research/](research/) and [design/](design/).
- Outline coverage: [OUTLINE_TRACE.md](OUTLINE_TRACE.md) and Appendix F.
- Review dispositions: Appendix E (116 findings). Open measurements the build must make: Appendix G.
- Migration 0001: [design/schema/0001_init.sql](design/schema/0001_init.sql), byte for byte, owned by seam M0.2.
- Capacity and cost: [design/capacity/](design/capacity/) (`worksheet.py --check`).
