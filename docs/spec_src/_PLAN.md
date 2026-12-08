# Synthesis plan (row O1)

**Inputs:** the brief (D1–D21, K1–K13), the Q register (Q-1 to Q-72), notes 01–18, `docs/design/schema/0001_init.sql`
and `docs/design/capacity/`.
**Outputs:** eleven part files in `docs/spec_src/`, assembled into `docs/episteme-search-spec.md`.
**Companion:** [requirements.csv](requirements.csv), one row per requirement id, generated from the notes.

**Authority, highest first:** operator rulings (later beat earlier); 16_F1, 17_F2, 18_F3; 15_E1; notes 04–14; notes
01–03. Inside one level, the row that owns the subject governs. 17_F2 and 0001 are read **as amended** (a concurrent
row): `leak_http` is in the `api_keys.revoked_reason` CHECK, and the window is read from `policy_config.window_days` at
query time through `search_window()`, with no stored expiry.

## 1. Parts

| Part | File | Content | Owns ids | Ids (void) |
|---|---|---|---|---|
| 01 | `01_product-api.md` | product, API contract | B1 | 45 |
| 02 | `02_content-policy.md` | content, rights and legal policy | B2, A2 | 54 (4) |
| 03 | `03_architecture-data.md` | architecture, data model | C1, F2 | 47 (1) |
| 04 | `04_ingest.md` | ingest | A1, A3, C3 | 64 (1) |
| 05 | `05_retrieval.md` | retrieval and ranking | C2 | 28 |
| 06 | `06_llm-features.md` | summaries and Ask | C4 | 32 |
| 07 | `07_monitors-mcp.md` | monitors, webhooks, MCP server | C5 | 31 |
| 08 | `08_platform-shell.md` | accounts, keys, limits, metering, console | C6 | 34 (1) |
| 09 | `09_edge-deployment-ops.md` | edge, deployment, operations | D1, F1 | 60 (3) |
| 10 | `10_capacity-cost-evaluation.md` | capacity, cost, evaluation | D2, D3, F3 | 65 (1) |
| 11 | `11_build-ladder.md` | ladder, tests, human prerequisites, graduation | E1 | 22 |

The assembler adds the front matter (how to read, the id convention, glossary), section 4 of this file as the decision
register, and the appendices: requirement index (from the CSV), operator decisions, research index, review dispositions
(filled by O2 and O3), capacity worksheet (by reference).

### 1.1 Outline trace (for the assembler to write into `OUTLINE_TRACE.md`)

| id | Discharged by |
|---|---|
| OL-1 | Parts 03, 09, 10 |
| OL-2 | Parts 01, 05, 06, 07 |
| OL-3 | Part 10 §10.4–10.5; Part 06 §6.9–6.10; Part 09 §9.2 |
| OL-4 | Part 11 §11.1, §11.10 (out-of-scope list), §11.11 |
| OL-5 | Part 11; `requirements.csv` |
| OL-6 | Part 08 §8.1, §8.3 |
| OL-7 | Part 04; Part 03 §3.5, §3.12; Part 11 §11.12 |
| OL-8 | Part 02 §2.1–2.3; Part 01 §1.9; Part 06 §6.5 |
| OL-9 | Part 01; Part 09 §9.3 |
| OL-10 | Parts 08, 09, 11; Part 10 §10.6–10.15 |

### 1.2 Counts (from `requirements.csv`, checked by script)

482 ids, none missing, none duplicated (REQ-F2-16 and REQ-F2-17 joined with 17_F2 as amended). Levels: 422 MUST, 59
SHOULD, 1 MAY.

| Stage | Live | Amended | Void | Total |
|---|---|---|---|---|
| M0 | 50 | 36 | — | 86 |
| M1 | 76 | 45 | — | 121 |
| M2 | 4 | 1 | — | 5 |
| M3 | 58 | 28 | — | 86 |
| M4a | 32 | 9 | — | 41 |
| M4b | 28 | 5 | — | 33 |
| M4c | 50 | 31 | — | 81 |
| spec | 9 | 9 | — | 18 |
| void | — | — | 11 | 11 |
| **Total** | **307** | **164** | **11** | **482** |

A void id keeps its emitted level and carries stage `void`.

## 2. Section outlines

Each numbered heading is a `##` section of its part. **Ids** lists the requirements the section carries: every id
appears once, in its owner part. `v` marks a void id, listed struck with its replacement. The last section of every
part is "Requirements": the table of writing rule 4, in id order.

### Part 01 — Product and API contract

- **1.1** The product, its users and the zero-verbatim rule (K1–K6).
- **1.2** Endpoint catalog, names and the single registry. **Ids:** B1 01, 43
- **1.3** Transport, authentication, scopes, account states. **Ids:** B1 02, 03, 44
- **1.4** Headers, request ids, dated versions, wire shapes, OpenAPI. **Ids:** B1 04, 06, 07, 13, 14
- **1.5** Ids, timestamps, strict input. **Ids:** B1 10, 11, 12
- **1.6** Envelopes, freshness, notices, pagination. **Ids:** B1 08, 09
- **1.7** Problem registry. **Ids:** B1 05
- **1.8** Idempotency. **Ids:** B1 36
- **1.9** Shared objects and the field catalog with verbatim classes. **Ids:** B1 15, 16, 17, 18
- **1.10** Search, documents, similar, sources (EP-01 to EP-04, EP-07). **Ids:** B1 19, 20, 21, 22, 23, 24, 29
- **1.11** Generation (EP-05, EP-06 JSON and SSE). **Ids:** B1 25, 26, 27, 28
- **1.12** Monitors and webhooks on the wire (EP-08 to EP-14, WH-1). **Ids:** B1 30, 31, 32
- **1.13** Usage, quotas, metering (EP-15). **Ids:** B1 33, 34, 35, 37, 45
- **1.14** MCP on the wire (EP-18). **Ids:** B1 38, 39, 40, 41, 42
- **1.15** Merge alignment with Episteme's `/v1`.
- **1.16** Requirements.

### Part 02 — Content, rights and legal policy

- **2.1** The display contract and the one projection. **Ids:** B2 01, 02, 03, 37, 42
- **2.2** The verbatim guard (k = 10). **Ids:** B2 04
- **2.3** Publisher blurb and audited policy configuration. **Ids:** B2 05, 06
- **2.4** Outlet registry, scope, admission policy. **Ids:** A2 01, 02, 06v, 07, 08v, 10
- **2.5** Rights resolution and the AI-use gate. **Ids:** A2 03, 04, 05, 09; B2 07, 08v, 09, 10, 11v, 12, 13, 14, 41
- **2.6** Wire and paywalled pages: teaser only. **Ids:** B2 15
- **2.7** Personal data in articles; provenance for put-back. **Ids:** B2 16, 17
- **2.8** Suppression, removal, purge. **Ids:** B2 18, 19, 20
- **2.9** Notices, publisher requests, AI-output reports, audit, transparency. **Ids:** B2 21, 22, 23, 36, 39, 40
- **2.10** Vendors and text flows, evaluation vendors included. **Ids:** B2 26, 27, 38
- **2.11** Account data, deletion, eligibility. **Ids:** B2 28, 29, 44
- **2.12** Retention schedule. **Ids:** B2 30, 31, 32
- **2.13** AI output: labels, limits on input, attribution. **Ids:** B2 33, 34, 35
- **2.14** Terms, acceptable use, privacy, credits. **Ids:** B2 24, 25, 43
- **2.15** Defaults C-1 to C-15, accepted by operator ruling (Q-40).
- **2.16** Requirements.

### Part 03 — Architecture and data model

- **3.1** Processes, images, network shape. **Ids:** C1 01, 02, 30
- **3.2** The schema by reference, migrations, roles. **Ids:** C1 03, 22; F2 01, 02, 06, 14, 15
- **3.3** Document identity and restore-stable ids. **Ids:** C1 04, 05
- **3.4** Ingest clock, snapshots, frozen sets. **Ids:** C1 06, 07, 23
- **3.5** Document lifecycle, the window, read predicates. **Ids:** C1 08, 09, 10, 13; F2 03, 16, 17
- **3.6** Retention, removal, purge. **Ids:** C1 12v, 14; F2 04, 05, 07, 08, 10
- **3.7** Dedup storage; what Postgres never stores. **Ids:** C1 26, 27
- **3.8** The job queue and schedules. **Ids:** C1 11
- **3.9** Quotas, spend, caches, monitor state, idempotency, keys: storage rules. **Ids:** C1 15, 16, 24, 25; F2 09, 11
- **3.10** Published query shapes in 0001's names. **Ids:** F2 13
- **3.11** Journal, restore gate, backup set. **Ids:** C1 17, 18, 19; F2 12
- **3.12** The document-source port. **Ids:** C1 20, 21
- **3.13** Memory and disk plan. **Ids:** C1 28, 29
- **3.14** Requirements.

### Part 04 — Ingest

- **4.1** The source and its coverage. **Ids:** A1 08, 09; C3 22
- **4.2** Two halves behind the port; queue discipline; adapter contract. **Ids:** A3 17, 29; C3 01
- **4.3** The poller. **Ids:** A1 01; C3 02, 20
- **4.4** The ranged reader. **Ids:** C3 03
- **4.5** Pre-filter and admission. **Ids:** A1 02; C3 04, 05, 06v, 21
- **4.6** Extraction, quality guard, sandbox. **Ids:** A3 28; C3 07, 08, 09
- **4.7** Metadata and named clocks. **Ids:** A1 03; A3 25; C3 10
- **4.8** URL identity. **Ids:** A1 04; A3 01; C3 11
- **4.9** The dedup ladder. **Ids:** A1 06; A3 02, 08; C3 12
- **4.10** Rights at ingest. **Ids:** A1 07; A3 09; C3 13, 14, 23
- **4.11** What is stored, origin pointers, single-record reads. **Ids:** A1 05; C3 24
- **4.12** The embedding stage. **Ids:** C3 15
- **4.13** Batches, restart, counters. **Ids:** A1 10; C3 16, 17
- **4.14** Backfill and throughput on the VM. **Ids:** C3 18, 19
- **4.15** Harvested rules applied by other parts (one line each, naming the part that implements it). **Ids:** A3 03,
  04, 05, 06, 07, 10, 11, 12, 13, 14, 15, 16, 18, 19, 20, 21, 22, 23, 24, 26, 27, 30
- **4.16** Requirements.

### Part 05 — Retrieval and ranking

- **5.1** Engine, tables, the one flag writer. **Ids:** C2 01, 02, 11
- **5.2** The lexical leg. **Ids:** C2 03, 04, 05, 06, 19
- **5.3** Embedding input and the dense leg. **Ids:** C2 07, 08, 09, 24, 27
- **5.4** Filters, the window bound, removals. **Ids:** C2 10
- **5.5** Syndication collapse. **Ids:** C2 12
- **5.6** Fusion, rerank, recency. **Ids:** C2 13, 14, 15, 28
- **5.7** Frozen sets, determinism, `score`. **Ids:** C2 17, 20, 25
- **5.8** Similar documents. **Ids:** C2 18
- **5.9** Retrieval for Ask. **Ids:** C2 22
- **5.10** No `sections` filter. **Ids:** C2 21
- **5.11** Voyage metering and degradation order. **Ids:** C2 16
- **5.12** Latency budget, VM benchmark, graduation. **Ids:** C2 23, 26
- **5.13** Requirements.

### Part 06 — LLM features

- **6.1** The one module, request shape, price table. **Ids:** C4 01, 02, 06, 18
- **6.2** The context pack. **Ids:** C4 03, 04, 31
- **6.3** Abstaining before a call. **Ids:** C4 05
- **6.4** Line protocol and citations. **Ids:** C4 07
- **6.5** The per-unit gate and streaming. **Ids:** C4 08, 09
- **6.6** Refusals, declines, fallback (off). **Ids:** C4 10, 11, 26
- **6.7** Deadlines, retries, concurrency. **Ids:** C4 12, 13
- **6.8** Summaries and their cache. **Ids:** C4 14, 15
- **6.9** Reserve and settle. **Ids:** C4 16, 17
- **6.10** Quotas, pacing, shut-off, vendor limit. **Ids:** C4 19, 20, 21, 22
- **6.11** Injection defence and prompt privacy. **Ids:** C4 23, 24
- **6.12** AI labels and provenance. **Ids:** C4 32
- **6.13** Fakes, metrics, launch thresholds, reconciliation. **Ids:** C4 25, 27, 28, 29
- **6.14** Amendments discharged by the synthesis. **Ids:** C4 30
- **6.15** Appendix: system prompt v1 (normative baseline, copied from 09_C4 appendix A).
- **6.16** Requirements.

### Part 07 — Monitors and MCP

- **7.1** The match rule and θ. **Ids:** C5 01, 06, 07
- **7.2** The global sweep. **Ids:** C5 02, 03
- **7.3** Caps, dry run, limits. **Ids:** C5 04, 05, 16
- **7.4** Lifecycle, suspension, re-activation. **Ids:** C5 08, 12
- **7.5** Outbox, signatures, retries. **Ids:** C5 09, 10, 11
- **7.6** The SSRF guard. **Ids:** C5 13, 14
- **7.7** Polling. **Ids:** C5 15
- **7.8** Monitor metrics. **Ids:** C5 17
- **7.9** MCP transport and authentication. **Ids:** C5 19, 20, 21, 22
- **7.10** Tool catalog, façade, errors, resources. **Ids:** C5 23, 24, 27, 31
- **7.11** Rendering and footprint. **Ids:** C5 25, 26
- **7.12** `ask_news`. **Ids:** C5 28
- **7.13** Limits and the hosted-client check. **Ids:** C5 29, 30
- **7.14** Contract deltas discharged by the synthesis. **Ids:** C5 18
- **7.15** Requirements.

### Part 08 — Platform shell

- **8.1** GitHub identity and sign-up gates. **Ids:** C6 01, 02, 03, 04, 05
- **8.2** Sessions, CSRF, console headers. **Ids:** C6 06, 07, 08
- **8.3** API keys. **Ids:** C6 09, 10, 11, 12
- **8.4** Leaked keys. **Ids:** C6 13, 14, 15
- **8.5** Client IP, throttles, GCRA. **Ids:** C6 16, 17, 18
- **8.6** Admission order, settlement, reconciliation, endpoint registry. **Ids:** C6 19, 20, 21, 22
- **8.7** Quota headers and EP-15. **Ids:** C6 23
- **8.8** Notices and terms changes without email. **Ids:** C6 29, 30
- **8.9** Console, docs, coverage, changelog. **Ids:** C6 25, 26
- **8.10** Legal pages and intake. **Ids:** C6 27, 28
- **8.11** What is stored about users; deletion; export. **Ids:** C6 24
- **8.12** Operator commands and abuse alerts. **Ids:** C6 31, 32
- **8.13** Merge alignment. **Ids:** C6 33, 34v
- **8.14** Requirements.

### Part 09 — Edge, deployment and operations

- **9.1** Project, infrastructure as code, VM. **Ids:** D1 01, 05
- **9.2** The spend-cap layers. **Ids:** D1 02, 03, 04, 33, 34
- **9.3** DNS and certificates. **Ids:** D1 10, 11v; F1 01, 03, 04
- **9.4** Firewalls, container network, port 80. **Ids:** D1 06, 07v, 08, 12v; F1 05, 06, 07, 11
- **9.5** The proxy: limits, deadlines, streaming, logs, compression. **Ids:** D1 13, 14; F1 02, 13, 14, 15, 16
- **9.6** Client IP, request-rate layers, plain HTTP, incident controls. **Ids:** F1 08, 09, 10, 12, 18, 19, 25
- **9.7** Outbound clients, egress shaper and ceiling. **Ids:** D1 09; F1 17
- **9.8** Secrets. **Ids:** D1 15
- **9.9** Build, deploy, migration safety, probe. **Ids:** D1 16, 17, 18, 19, 20; F1 20, 21
- **9.10** Snapshots, dumps, drills. **Ids:** D1 21, 22, 23
- **9.11** Logs, metrics, uptime, alerts. **Ids:** D1 24, 25, 26, 27; F1 22
- **9.12** Upgrades. **Ids:** D1 28, 29, 30
- **9.13** Runbooks and launch checklist. **Ids:** D1 31, 32; F1 23
- **9.14** Edge privacy and the naming rule. **Ids:** F1 24, 26
- **9.15** Requirements.

### Part 10 — Capacity, cost and evaluation

- **10.1** The worksheet as a build artifact. **Ids:** D2 01, 07, 14
- **10.2** Corpus, storage, hot set, the window ladder. **Ids:** D2 08, 09; F3 03, 04
- **10.3** CPU and backfill time (figures only; the rules are Part 04's).
- **10.4** Voyage: cost, pacing, what yields. **Ids:** D2 03, 04, 12; F3 05
- **10.5** Claude cost, the $100 cap, budgets and quotas. **Ids:** D2 02, 05, 06, 10, 11, 13v; F3 01, 02, 06, 07
- **10.6** Snapshot S1 and evaluation assets. **Ids:** D3 01, 02, 04; F3 08
- **10.7** Golden sets and splits. **Ids:** D3 03, 05, 27
- **10.8** Relevance labels and judge calibration. **Ids:** D3 06, 07, 09, 10, 12; F3 09, 10, 11, 19
- **10.9** Search metrics and gates. **Ids:** D3 13, 14, 15; F3 12
- **10.10** Answer labels and gates. **Ids:** D3 11, 16, 17, 18, 19; F3 13, 14, 15
- **10.11** The shared guard normaliser. **Ids:** D3 20
- **10.12** `eval-replay` in CI. **Ids:** D3 21, 22, 23, 24
- **10.13** Benchmarks on the VM. **Ids:** D3 25
- **10.14** Evaluation spend, reports, re-run triggers. **Ids:** D3 26, 29, 30; F3 18
- **10.15** Evaluation isolation and vendor rules. **Ids:** D3 08; F3 16, 17
- **10.16** Amendments discharged by the synthesis. **Ids:** D3 28; F3 20, 21
- **10.17** Requirements.

### Part 11 — Build ladder, tests, human prerequisites, graduation

- **11.1** Stages with entry and exit criteria. **Ids:** E1 01
- **11.2** Stage map and ticket seams (section 5 of this plan).
- **11.3** Repository layout, import and clock rules. **Ids:** E1 02, 21
- **11.4** Tests, fixtures, fakes, where evaluation runs. **Ids:** E1 03, 04, 05, 06, 20
- **11.5** Contract tests, the canary, the blurb flag in both states. **Ids:** E1 07, 08, 17
- **11.6** CI and its minutes. **Ids:** E1 09, 10
- **11.7** Migration ownership. **Ids:** E1 18
- **11.8** Human prerequisites. **Ids:** E1 11
- **11.9** Build gates GATE-G1 to GATE-G3. **Ids:** E1 12
- **11.10** `decompose-spec` parameters, invariants I-1 to I-16, out of scope. **Ids:** E1 13
- **11.11** Graduation map and the first-month fold. **Ids:** E1 14, 22
- **11.12** Episteme switch-on. **Ids:** E1 15, 16
- **11.13** Runbook and checklist placement. **Ids:** E1 19
- **11.14** Requirements.

## 3. Shared symbols

The **definer** states the symbol in full; other parts cite the definer's section and never restate values.

### 3.1 Endpoints (definer: Part 01 §1.2; behaviour in the named part)

| Id | Route | Scope | Behaviour |
|---|---|---|---|
| EP-01 | `GET /v1/search` | `read:documents` | 05 |
| EP-02 | `GET /v1/documents/{document_id}` | `read:documents` | 01 |
| EP-03 | `GET /v1/documents` (lookup) | `read:documents` | 01, 04 §4.8 |
| EP-04 | `GET /v1/documents/{document_id}/similar` | `read:documents` | 05 |
| EP-05 | `POST /v1/documents/{document_id}/summary` | `summarize:documents` | 06 |
| EP-06 | `POST /v1/ask` (JSON, SSE) | `ask:query` | 06 |
| EP-07 | `GET /v1/sources` | `read:documents` | 01, 08 §8.9 |
| EP-08 to EP-12 | `/v1/monitors` create, list, get, patch, delete | `read:monitors`, `write:monitors` | 07 |
| EP-13 | `GET /v1/monitors/{monitor_id}/matches` | `read:monitors` | 07 |
| EP-14 | `POST /v1/monitors/{monitor_id}/rotate-secret` | `write:monitors` | 07 |
| EP-15 | `GET /v1/usage` | `read:usage` | 08 |
| EP-16, EP-17 | `GET /v1/versions`, `GET /v1/openapi.json` (public) | — | 01 |
| EP-18 | `POST /v1/mcp` | per tool | 07 |
| WH-1 | outbound `monitor.matches`, `monitor.ping` | — | 07 |

Outside the catalog and OpenAPI: `/healthz`, the probe stream and log events (09); console, `/docs`, `/coverage`,
`/changelog`, `/legal`, `/auth`, `/signup`, `/signin`, `/account`, `/keys/report-leak`,
`/internal/github/secret-scanning` (08). Scopes: 01 §1.3. Id prefixes (`doc_`, `src_`, `mon_`, `mtc_`, `dlv_`,
`turn_`, `acc_`, `key_`, `syn_`): 01 §1.5. SSE events (`turn`, `documents`, `sentence`, `refusal`, `done`, `error`):
01 §1.11. MCP tools (`search_news`, `get_document`, `find_similar_documents`, `summarize_document`, `ask_news`,
`list_sources`, `get_usage`, `list_monitors`, `list_monitor_matches`): 07 §7.10.

### 3.2 Problem slugs (definer: Part 01 §1.7)

`invalid-request`, `invalid-cursor`, `unsupported-api-version`, `unauthenticated`, `invalid-credential`,
`insufficient-scope`, `account-suspended`, `resource-limit-reached`, `not-found`, `method-not-allowed`,
`not-acceptable`, `idempotency-in-flight`, `summary-not-available`, `similar-not-available`, `api-version-retired`,
`payload-too-large`, `unsupported-media-type`, `idempotency-key-reuse`, `rate-limited`, `quota-exceeded`, `internal`,
`contract-violation`, `llm-budget-exhausted`, `service-unavailable` (24).

| Open set | Values | Values defined by |
|---|---|---|
| `summary-not-available.reason` | `ai_input_denied`, `text_unavailable`, `quality_gate_failed`, `not_summarizable` | 06 |
| Ask refusal reason | `ungrounded_no_context`, `citation_gate_failed`, `out_of_scope_normative_arbitration`, `low_confidence_partial`, `model_declined` | 06 |
| `resource-limit-reached.limit` | `monitors_active`, `monitors_global` | 07 |
| URL-guard reason codes | `scheme`, `userinfo`, `length`, `port`, `host_syntax`, `ip_literal`, `host_not_allowed` (at send: `ssrf_refused`) | 07 |
| Notices | `retrieval-degraded`, `rerank-skipped` (reason `quota` included), `unknown-source`, `window-clamped`, `ids-not-found`, `document-merged` | 01, 05 |
| | `ai-input-excluded`, `teaser-only-excluded` | 06 |
| | `monitor-preview`, `monitor-match-cap-reached` | 07 |
| | `credential-rotating`, `credential-expiring`, `terms-update`, `service-notice` | 08 |

### 3.3 Quotas, limits and budgets (values: Part 10 §10.5; enforcement: the named part)

| Symbol | Value | Enforced by |
|---|---|---|
| `rate_minute` (GCRA class `api_rate`) | 60 a minute, burst 10, per account | 08 §8.5 |
| `search_daily`, `read_daily` | 500; 5,000 | 08 §8.6 |
| `summary_daily`, `ask_daily`, `ask_concurrent` | 10; 3; 1 | 06 §6.10, §6.7 |
| `rerank_daily` (soft; never a 429) | 250 | 05 §5.11 |
| `monitors_active`, `monitors_global` | 3; 5,000 | 07 §7.3 |
| matches per monitor and UTC day | 200 | 07 §7.3 |
| `keys_active`; `key_mint` | 3; 10 a day | 08 §8.3 |
| sign-up budgets | per IP T 8 h burst 3; global T 1 min burst 60 | 08 §8.1 |
| L1a connections | per IP 64 open, 20 new a second; total 2,000 and 200 a second | 09 §9.4 |
| L1b `ip_rate`, `ip_inflight` | 100 per 10 s and 32, per process | 09 §9.6 |
| L2 throttles | failed auth 30 a minute, and 11_C6 D6's other rows | 08 §8.5 |
| `llm_month`, `llm_day` | $20; 1.5 × remaining ÷ days left | 06 §6.9–6.10 |
| `voyage_month`, `voyage_day` | $11; the same pacing | 05 §5.11 |
| `variable_month` | $31; $22.93 once the GCP feed reads 100% | 10 §10.5, 09 §9.2 |
| GCP budget, capper stop, workspace limit | $64; $76.80; $22 | 09 §9.2 |
| egress ceiling, shaper | alert 30 GiB, shut 60 GiB; 20 Mbit/s | 09 §9.7 |

### 3.4 Configuration, state and secrets

| Store | Keys | Definer |
|---|---|---|
| `config/quotas.toml`, by `accounts.plan` | section 3.3's account quotas | 10 §10.5 |
| `config/prices.toml` | Claude and Voyage prices | 06 §6.1 |
| `config/policy_defaults.toml` | seeds for `policy_config` | 03 §3.2 |
| `policy_config` (audited, journaled) | `window_days` | 03 §3.5 |
| | `display_publisher_description`, blurb cap 300, guard k | 02 §2.3 |
| | `voyage_training_opt_out_at` | 02 §2.10 |
| | `signup_open`, `signup_min_github_age_days`, `console_banner`, `terms_version`, `aup_version`, `privacy_version`, `secret_scanning_enabled` | 08 |
| `instance_state` (volatile) | `serving_gate`, `ingested_through` | 03 |
| | `monitor_eval_through`, `monitor_eval_at` | 07 |
| | `voyage_free_tokens_remaining` | 04 |
| | `llm_vendor_block` | 06 |
| application settings | `ask.min_rerank_score`, `ask.min_dense_cosine`, `ask.min_pack_score`, `ask.effort`, `summary.effort`, `llm.fallback_models` (empty) | 06 |
| | `ask_deadline_s` (90), `ip_rate`, `ip_inflight`, `shared_egress_cidrs`, `ES_ACME_DIR`, `ES_MODE=drill` | 09 |
| | `sources.episteme.enabled` (refused) | 11 §11.12 |
| secrets (five) | `es-db`, `es-anthropic`, `es-voyage`, `es-github-oauth`, `es-app-keys` | 09 §9.8 |
| `es-app-keys` members | `cookie_key`, `ip_key`, `identity_key` (08); webhook master (07); `cursor_key` (07 §7.7); `probe_key` (09 §9.9) | 09 §9.8 |

### 3.5 Tables (definition: `0001_init.sql` only; Part 03 lists them; rules in the owner part)

| Rules in | Tables |
|---|---|
| 01 | `idempotency_records` |
| 02 | `outlets`, `outlet_registry_versions`, `suppressions`, `audit_log`, `legal_requests` |
| 03 | `schema_migrations`, `pipeline_versions`, `ingest_clock`, `instance_state`, `policy_config`, `jobs`, `schedules`, `ops_journal` |
| 04 | `ingest_files`, `source_cursors`, `documents`, `document_texts`, `document_aliases`, `syndication_groups`, `dedup_sketches`, `dedup_review_pairs` |
| 05 | `embedding_spaces`, `search_docs`, `search_text`, `doc_embeddings`, `lexeme_df`, `search_sets` |
| 06 | `spend_budgets`, `spend_calls`, `summaries`, `inflight_leases` |
| 07 | `monitors`, `monitor_matches`, `webhook_deliveries` |
| 08 | `accounts`, `banned_identities`, `api_keys`, `console_sessions`, `rate_limits`, `usage_events`, `usage_daily`, `quota_counters` |

43 tables. Views and functions: `listable_documents`, `llm_eligible_documents`, `outlet_window_stats`,
`search_window()`, `sync_search_rows()`, `purge_documents()`, `forbid_mutation()` (Part 03).

### 3.6 Metrics, log events and alerts

Names below are the notes' own. Where a requirement describes a metric without naming it, its part describes it and
leaves the name to the build.

| Symbol | Definer |
|---|---|
| `ccnews_stalled`, per-file counters in `ingest_files.counters` | 04 |
| hot-set bytes (ticket 3.5 GB, alert 4.0 GB) | 10 §10.2 |
| `answer_gate_drops{reason}`; cost per call, time to first sentence, stop-reason rates (REQ-C4-25) | 06 |
| `citation_health` (a response member, not a metric) | 01 |
| evaluation lag, sweep duration (REQ-C5-17: 15 min, 30 s) | 07 |
| `usage-write-failed`, counter drift, abuse alerts of 11_C6 D13 | 08 |
| `ops.alert`, `deploy.applied`, `deploy.rolled_back`, `capper.stopped`, `probe.ok` | 09 |
| `web_tx`, `d_syn`, `d_conn`, `d_total`, `d_block` (host counters) | 09 |
| `cert-days-left`, `egress-half`, `egress-shut`, `edge-flood`, `edge-autoblock`, `edge-mode`, `client-ip-lost`; policies A1 to A6 | 09 |

Runbooks RB-1 to RB-13 and RB-C6-1: 09 §9.13. HUMAN rows: 11 §11.8. Gates: 11 §11.9. Job kinds and worker slots: 03
§3.8.

## 4. Decision register

The register now lives in Appendix B (`90_appendices.md`), which carries it on to S-329. This copy is the plan-time state.

"O1" marks a point no note settles, decided here by judgement inside the existing scope; O2 checks those first.

### 4.1 Contract

| Id | Conflict | Resolution |
|---|---|---|
| S-01 | `sections` filter: 04_B1 has it; 07_C2 D12 and 10_C5 drop it | Dropped on EP-01, EP-04, EP-06, monitors and MCP. `section` stays a field. |
| S-02 | `max_documents`: 04_B1 default 8, max 10; 09_C4 6 and 8 | 09_C4: default 6, maximum 8. |
| S-03 | Frozen set: 04_B1, 06_C1 and 07_C2 10 min; 13_D2 30 min | 30 min. Purge every 5 min (REQ-C1-23), not every minute. |
| S-04 | Ask and summary quotas: 5/20, 3/10, 2/4 | Q-55: 3 and 10, in every table and example. |
| S-05 | What an Ask counts: 04_B1 `search_daily` only when refused early; 09_C4 always | 09_C4: one `search_daily` unit for every admitted turn, `ask_daily` only when Claude is about to be called. |
| S-06 | Key format: 04_B1 base64url; 11_C6 base62 with checksum | 17_F2 D1. |
| S-07 | Guard length: 04_B1 12 (assumed); 05_B2 10 | k = 10 (Q-53), over body and description of every pack document except headline runs. |
| S-08 | Negative summary cache: 04_B1 caches nothing; 09_C4 caches `unsummarizable` and `failed` | 09_C4. `summary_status` keeps 04_B1's four values; a negative row reads `not_generated`, and EP-05 gives the reason (O1). |
| S-09 | `model_declined` and the retraction of streamed sentences: absent in 04_B1 | 09_C4 D9. |
| S-10 | MCP `content`: serialized JSON (04_B1) or compact text (10_C5) | 10_C5 D14; `structuredContent` is the `/v1` body. |
| S-11 | `Source.home_jurisdiction`: string or object | Object (11_C6 D14). |
| S-12 | `MonitorMatch.score` and match origin | Nullable score plus `match_basis` (10_C5). |
| S-13 | EP-15 and `rate_minute`: 04_B1 lists every quota; 11_C6 D8 only the header | 11_C6. EP-15 lists daily quotas and `monitors_active`. |
| S-14 | `rerank_daily` visibility | Counted like a daily quota; in `Episteme-Quota` only when it bites (13_D2 D5). |
| S-15 | HTTP: 04_B1 redirects pages and answers 403 on `/v1` | Port 80 refused (Q-68); the app's plain-HTTP rule is 16_F1 D8 with `leak_http`. |
| S-16 | REQ-B1-05 covers "every" error; the proxy answers some | Application responses only (16_F1). |
| S-17 | `X-Accel-Buffering: no` was justified by the old edge | Header kept on SSE as a generic no-buffer hint; the reason changes. |
| S-18 | Idempotency retention and Q-28 | 24 h, purged, disclosed (Q-65); snapshots up to 14 days disclosed (Q-72); secrets re-derived on replay. |
| S-19 | REQ-B1-18 at M2, its acceptance needs the LLM client | Moved to M3, seam M3.5 (O1). |
| S-20 | Cross-surface tests staged before their last surface (REQ-B1-03, -19, -44, REQ-B2-02, -19, REQ-F2-13) | They keep their stage and gain cases as surfaces land (the REQ-E1-08 rule). |
| S-21 | Endpoint registry path: 11_C6 `es/metering/endpoints.py`; 15_E1 `es/api/registry.py` | 15_E1. |

### 4.2 Content, rights and legal

| Id | Conflict | Resolution |
|---|---|---|
| S-22 | Denied documents and Voyage: 05_B2 forbids; Q-35, Q-63 allow | Embedded and reranked. REQ-B2-11 void. The gate covers Claude and evaluation vendors. |
| S-23 | TDMRep, `use=`, `ai-train`: 05_B2, 01_A1 and 03_A3 deny or exclude | Recorded only (Q-34). Enforced: `ai-input=no`, RSL prohibition, page `noai`; `search=no` is not ingested. |
| S-24 | Robots reads and a crawler page: 05_B2 D5, D12; 02_A2 | Void (Q-42). Registry evidence governs. REQ-B2-08 and REQ-A2-06 void. |
| S-25 | Never-read hosts: 05_B2 denies; 06_C1 and 08_C3 use the explicit registry class | The registry class. |
| S-26 | Teaser-only text in Answer: 05_B2 D6 and 07_C2 D13 allow a headline line | Never in a pack or a summary (Q-33, REQ-C4-31). |
| S-27 | Blurb switch name: `display.publisher_blurb` (04_B1) or `display_publisher_description` (05_B2) | `policy_config.display_publisher_description`; the response field stays `publisher_blurb` (O1). Off until a later operator ruling (Q-22, Q-40). |
| S-28 | Put-back: 05_B2 D7.3 keeps only a hash, D7.7 needs the WARC location | Pointer kept, never for privacy or legal orders, by CHECK (Q-69). |
| S-29 | Retention of evaluation copies: window date or fetch date | 97 days per copy from fetch (Q-57). |
| S-30 | Privacy processors and edge cookies | GCP, Anthropic, Voyage, GitHub; only the `__Host-` cookies; block list at most 30 days; evaluation vendors stated separately (16_F1 D12, REQ-F3-20). |
| S-31 | Literal "90 days" in legal and coverage text | Renders `window_days`. |
| S-32 | Matches already delivered for a document removed later (10_C5 open question 3) | The terms ask receivers to drop a match whose document answers 404; no recall event. Approved with the legal texts (H14) (O1). |
| S-33 | Defaults C-1 to C-15 | Working defaults by ruling (Q-40). |
| S-34 | Registry frozen (Q-51) against version 2's denylist row (REQ-C3-21) and tightening | 426 in-scope rows never grow; a version may only deny or tighten. |
| S-35 | Egress allow-list: VM firewall (05_B2) or pinned clients (12_D1) | Pinned clients. |

### 4.3 Architecture, schema and data (17_F2 X1–X28 adopted whole)

| Id | Conflict | Resolution |
|---|---|---|
| S-36 | X1 key and names | `uuid`; `document_id`, `outlet_id`, `syndication_group_id`, `is_group_canonical`. |
| S-37 | X2 vector store; REQ-C1-12 | Unpartitioned `doc_embeddings`; partitions return only with REQ-C2-26. |
| S-38 | X3 `embedding_spaces` defined twice | 06_C1's table plus 07_C2's template string. |
| S-39 | X4 read predicate: view or flag | `listable` for retrieval, `listable_documents` to re-check. |
| S-40 | X5 extensions | `pg_stat_statements` stays. |
| S-41 | X6 `documents.lex` | Dropped; `search_text` replaces it. |
| S-42 | X7 window date and fallback | An implausible rung is skipped (08_C3 D6); a date that still fails is rejected; `published_at` is the window date. |
| S-43 | Stored expiry (06_C1, 17_F2 as first written) against REQ-F3-03 | No stored expiry: `search_window()` reads `window_days` at query time; `listable` means live only; the API field `window_expires_at` is computed. Amends REQ-C2-11, REQ-F2-03, -04, -05, -13. |
| S-44 | X8 to X11: monitor state, θ column, match group column, unique order | As 0001. |
| S-45 | X12, X24: unindexed keys; deferred group key | Indexes added; `purge_documents` re-elects or deletes the group. |
| S-46 | X13 `ingest_files` 70 days against documents at 97 | 104 days, deleted only when unreferenced. |
| S-47 | X14 free-token key: policy or state | `instance_state`. |
| S-48 | X15 `route` and `feature`; X16, X18 missing columns; X19 vector type | One `feature` column; columns added; `halfvec(1024)`. |
| S-49 | X17 idempotency store | Serialized response for 24 h, bounded by CHECK. |
| S-50 | X20 minute windows | `rate_limits` (GCRA); `quota_counters` refuses `rate_minute`. |
| S-51 | X21 candidate tables | Not in the schema (Q-51). |
| S-52 | X22 `outlet_window_stats` | Counts `listable_documents`. |
| S-53 | X23, X25 | S-28; the dump adds `embedding_spaces` and `legal_requests`, restored data-only. |
| S-54 | X26 mode in frozen sets; X27 content CHECK; X28 Ask re-run | Served mode; 06_C1's CHECK; filter `ai_input` and `NOT teaser_only`. |
| S-55 | `api` as one service or two colours | `api_blue`, `api_green` (12_D1). |
| S-56 | Log driver `local` or `journald` | `journald`. |
| S-57 | Proxy memory 50 MiB or 192 MiB | 192 MiB (16_F1 D6); the memory plan takes it from page cache. |
| S-58 | `work_mem`: 16 MB (06_C1) or 64 MB (07_C2) | Server default 16 MB; the API role sets 64 MB (O1). |
| S-59 | Journal bucket lifecycle 15 or 13 days; journal table list | 13 days; `legal_requests` joins. |
| S-60 | Roles: partition functions | Void; grants come in migration 0002. |
| S-61 | Catalog counts quoted in REQ-F2-02 | Part 03 quotes 17_F2 as amended at writing time and never recounts by hand. |
| S-62 | `usage_events.quota` holds one class; an Ask charges two | Rebuild rule: an Ask event with `ask_daily` counts one unit of `ask_daily` and one of `search_daily`; one with `search_daily` counts only that (O1). |
| S-63 | `rerank_daily` cannot be rebuilt from `usage_events` | Rebuilt from settled `spend_calls` with feature `rerank` (O1). |
| S-64 | Accounts need a GitHub id, but keys are minted from M1 and benchmarks need raised quotas | `es-admin` takes the operator's own numeric GitHub id; benchmark quotas are a second `plan` in `config/quotas.toml` (O1). |

### 4.4 Ingest and retrieval

| Id | Conflict | Resolution |
|---|---|---|
| S-65 | Metadata order: 04_B1 §7 or 08_C3 D6; `og:url` in 01_A1 | 08_C3 D6; no `og:url`. |
| S-66 | Future dates: 01_A1 rejects, 08_C3 skips the rung | 08_C3. |
| S-67 | Simhash unit: 01_A1 unigrams or Episteme prose shingles | Episteme's, ported (08_C3 D8). |
| S-68 | Embedding input: 08_C3 `t1` (305 tokens) or 07_C2's 512-token lead (349) | 07_C2; cold path 371 M tokens, $7.41 (REQ-D2-14). |
| S-69 | Stale bound at admission: literal 90 days | `window_days`. |
| S-70 | 08_C3 candidate counter and late admission | Void (Q-51). |
| S-71 | First VM at M0, M1 or M4 | No cloud before M4c; S1 on the build machine (15_E1 D3). |
| S-72 | Latency: thesis T1's 500 ms or 1.2 s | 1.2 s p95 with rerank on by default, if REQ-D3-13 holds (Q-50). |
| S-73 | Rerank of denied documents | Allowed (Q-63). |
| S-74 | Order when Voyage money runs short | Rerank, then query embedding, then the document queue; `llm_month` is untouched by volume (18_F3 D3). |

### 4.5 LLM, monitors, MCP, shell

| Id | Conflict | Resolution |
|---|---|---|
| S-75 | Refusal fallback | Off (Q-52). |
| S-76 | Ask deadline 100 s (12_D1) or 90 s | 90 s; startup refuses more (16_F1 D6). |
| S-77 | Monitor sweep bound `window_expires_at > now() + 60 days` (17_F2 section 6) empties when `window_days` is 60 or less | `published_at > now() − 30 days` over `listable_documents`; `window_days` never goes below 30 (O1; adopt 17_F2's wording if its amendment restates it equivalently). |
| S-78 | Cursor signing key for EP-13: "a server key" in no secret list | `cursor_key` in `es-app-keys`; rotating it invalidates open cursors (O1). |
| S-79 | Sessions: signing key (12_D1) or server-side (11_C6) | Server-side; RB-6 deletes rows instead of rotating a key. |
| S-80 | Client IP: an edge header (11_C6) or the TCP peer | TCP peer through the proxy's header (16_F1 D5). |
| S-81 | L1 rows of 11_C6 D6 | 16_F1 D7. |
| S-82 | Key in a URL: refuse or revoke | Revoke at once (Q-49). |
| S-83 | GitHub account age | 30 days (Q-48). |
| S-84 | Counter exactness: REQ-B1-37 "exactly" against 11_C6's fail-open settlement | Exact within the drift bound of 11_C6 D7, alerted. |
| S-85 | MCP clients and bot rules | Direct; no challenge (REQ-F1-25). |

### 4.6 Edge, deployment, operations, cost

| Id | Conflict | Resolution |
|---|---|---|
| S-86 | Third-party edge network (Q-24, 06_C1, 11_C6, 12_D1) | Not used (Q-44, Q-61). 16_F1 replaces every dependent decision. The name appears only as history and in 05_B2's robots-signal terms (REQ-F1-26). |
| S-87 | Secrets: six or five; contents of `es-app-keys` | Five. Members: section 3.4. |
| S-88 | Probe token: 12_D1 and 16_F1 use one, no secret holds it | `probe_key` in `es-app-keys`; the probe stream sits outside `/v1` and OpenAPI and answers 404 without it (O1). |
| S-89 | Domain alert 60 or 14 days; H1 | 14 days; H1 closed (Q-45). |
| S-90 | Certificate, host-firewall and egress controls | 16_F1 D3, D4, D7, D9; port closed at 60 GiB (Q-67). |
| S-91 | Committed use, phase B, 16 GB VM | Void (Q-26, Q-43, Q-54); the window is the last lever. |
| S-92 | RB-8's CPU step to t2d-standard-2 (+$12.76) | Not carried by the $100 cap at the ruled budgets: an operator ruling precedes it. Hot-set resize rows leave RB-8 (O1). |
| S-93 | $100 cap against the 120% stop ($108.07) | `variable_month` cut to $22.93 at 100% (Q-66); REQ-F3-06 is unconditional. |
| S-94 | REQ-D2-12 lowers `llm_month`; 18_F3 D3 says volume never does | Both hold: only a cold-path rebuild or a space migration moves dollars, one for one, for that month. |
| S-95 | GCP budget working value $65 or $64 | $64; stop $76.80; workspace limit $22. |
| S-96 | Hot-set bytes: 2,734 (13_D2) or about 2,860 a document (17_F2 F7) | The worksheet stays as 18_F3 left it; the spec states both; the trigger is the measured metric. |
| S-97 | Runbook set: RB-1 to RB-12, RB-13, RB-C6-1 | RB-1 to RB-13 are required; RB-C6-1 stays as a further file under its own id. |
| S-98 | Weekly or nightly heavy CI | Nightly until 1,800 minutes, then weekly; no spending increase (Q-59). `cf-ranges` leaves. |

### 4.7 Evaluation, ladder, graduation

| Id | Conflict | Resolution |
|---|---|---|
| S-99 | Hand labelling (14_D3) or models | Q-56, Q-70, Q-71 and 18_F3 D4–D6. Reports say "model-labelled, not human-validated". |
| S-100 | Fallback A on judge failure | Replaced by Opus labelling the gate unions (REQ-F3-11). |
| S-101 | Evaluation key on the VM: 14_D3 D12–D13 against 12_D1 D9 and REQ-D3-26 | R6's 30 streamed Asks and the latency bench call the deployed service as an API client, before opening; the harness holds no product key. The spend (about $1.2) is ledgered under Q-27. Batch parts run on the build machine with the evaluation key. `llm_day` starts near $1.00, so the streamed Asks may take two days (O1 on the pacing). |
| S-102 | Import rule: `openai` only | `openai` and `google-genai` only under `eval/` (REQ-F3-17). Superseded by Q-104: `openai` only. |
| S-103 | Opt-out date key: `voyage_optout_recorded_at` (12_D1, 15_E1 I-4) or `voyage_training_opt_out_at` (08_C3, 17_F2) | `voyage_training_opt_out_at`. |
| S-104 | Id pattern lacks F1 to F3 | `REQ-(A[1-3]\|B[12]\|C[1-6]\|D[1-3]\|E1\|F[1-3])-[0-9]{2}`. |
| S-105 | Gates quote 14_D3 thresholds | 15_E1 D12 as amended by 18_F3 D7; the operator approves the thresholds at ratification (Q-58). "Rulings taken here" keeps only Q-53's condition. |
| S-106 | HUMAN rows | H1 closed; H9, H10 removed; H16 void; H4, H5, H7 replaced (18_F3 D7); H15 at M4c.4; H2 without a spending increase; H17 optional. HP-C6-1 → H11, HP-C6-2 → H13, HP-C6-3 → H17, HP-F1-1 → H15 (O1 on the mapping). |
| S-107 | Episteme switch-on: shadow run and join (15_E1 D16) or replace | Replace at once, no shadow run (Q-60). Steps 3 and 6 leave D16. Owner and date of E-1 to E-5 stay open and block nothing. |
| S-108 | Seams C5-06 and D1-21 appear twice | C5-06 belongs to M4a.2, D1-21 to M4c.1; M4c.7 and M4c.5 exercise them. |
| S-109 | Window fixtures at 89, 91 and 98 days | Run at `window_days` 90 and again at 60 (REQ-F3-03). |
| S-110 | Runbook paths RB-01 to RB-12 | RB-01 to RB-13. |

## 5. Ticket seams

15_E1 D14 holds, with these changes. Every id whose stage is M0 to M4c then sits in exactly one seam of that stage.

| Seam | Change |
|---|---|
| M0.2 | + F2 01, 02, 15 |
| M0.9 | + F3 08, 17 |
| M1.2 | + F1 08, 09, 10, 12; F2 11 |
| M1.4 | + F2 03, 13 (the monitor shapes join at M4a.2) |
| M1.7 | + F2 04, 05, 06, 07, 08, 10, 16, 17; F3 03. − C1 12 |
| M1.8 | + F3 10, 16 |
| M1.9 | + F3 09, 11, 19 |
| M2.1 | − B1 18 |
| M3.1 | + F3 02 |
| M3.2 | + F2 09 |
| M3.4 | + F3 01, 05 |
| M3.5 | + B1 18 |
| M3.6 | + F1 13 |
| M3.8 | + F3 13, 14, 15, 18 |
| M3.9 | + F3 12 |
| M4b.5 | removed (Q-51): − C3 06; A2 08 |
| M4c.1 | + F3 07 |
| M4c.2 | + F3 06 |
| M4c.4 | + F1 01, 02, 03, 04, 05, 06, 07, 11, 14, 15, 16, 17, 18, 19, 20, 21, 22, 25. − D1 07, 11, 12; C6 34 |
| M4c.5 | + F2 12. − D1 21 |
| M4c.6 | + F1 23, 24; F3 04. − D2 13 |
| M4c.7 | − C5 06 |

Counts at `balanced`: 47 runnable seams, 1 skeleton (M4c.8), 3 gates, 13 HUMAN markers (H2 to H8, H11 to H15, H17) and
9 tail rows: 73 chain rows. M4c.4 now carries 23 ids; `decompose-spec` may split it into release path and edge.

## 6. Writing rules

1. **Write the result, not the history.** Merge every amendment into the text. A part states what holds; only the
   decision register says what changed.
2. **Follow the CSV.** `governing_note` holds the base text; apply `amended_by` in order; a later note's quoted
   replacement wins. A conflict not in section 4 is reported to the coordinator, not settled silently.
3. **One home per fact.** Cite the definer (section 3) by section number. No part restates a value, enum or list it does
   not own.
4. **Requirement tables** have the columns id, level, stage, requirement, acceptance, source. Every owned id appears in
   id order with its merged text. Void ids appear once, as `REQ-… — void: reason → replacement`. Ids are never
   renumbered, split or reused; nothing new is numbered.
5. **No DDL outside 0001** (REQ-F2-14). Query shapes may be quoted only in 0001's names (Part 03 §3.10).
6. **No literal window.** Write `window_days` (default 90, range 30 to 90); "97 days" only as the deletion bound.
7. **No new scope and no new vendor facts.** Numbers carry their unit, their evidence class (measured, derived,
   assumed) and the note that holds them. `UNVERIFIED` and `INACCESSIBLE` findings stay marked.
8. **Names.** Cloudflare appears only in the decision register and in the robots-signal terms of Part 02 (REQ-F1-26).
   Episteme-r2 is cited by repository-relative path. Brief K10 and K13 bind every line: no earlier design input is named
   or linked; no personal data, machine path, secret, street address, alert address or private link.
9. **Levels.** MUST, SHOULD and MAY only in requirement rows; plain present tense elsewhere.
10. **Stages** are M0, M1, M2, M3, M4a, M4b, M4c or spec. Phase A and phase B do not exist.
11. **Model labels** are always reported as "model-labelled, not human-validated".
12. **Form.** American English, UTC dates, lines of at most 120 characters, tables over prose where a list has three or
    more attributes, one idea per sentence. Relative links only.
13. **Open items.** Each part ends section "Requirements" with the notes' unresolved measurements that fall in its scope
    (for example the first Voyage measurements, θ, VM factors), each with the stage that resolves it.
14. **Check before hand-in.** The part's ids equal its CSV rows; no `TODO`; no quoted `phase`; no `90` in a window rule;
    the naming rule holds.
