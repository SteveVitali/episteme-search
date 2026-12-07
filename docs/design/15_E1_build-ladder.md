# 15_E1 — Build ladder, repository, tests and graduation

**Stream:** E
**Ledger rows covered:** E1. Also the wave-1 fold item "Episteme adapter (C1, E1)", and items routed to E1 by 06_C1
(open question 3, REQ-C1-21), 07_C2 (REQ-C2-26), 08_C3 (open question 6), 10_C5 (open question 1), 11_C6 (open
question 7, REQ-C6-33), 12_D1 (runbook placement), 13_D2 (open question 7, REQ-D2-09) and 14_D3 (open questions 4 and 5).
**Researched:** 2026-12-01
**Author:** row worker (E1)
**Depends on notes:** 01_A1, 02_A2, 03_A3, 04_B1, 05_B2, 06_C1, 07_C2, 08_C3, 09_C4, 10_C5, 11_C6, 12_D1, 13_D2, 14_D3
**Confidence overall:** medium-high. The requirement census, the stage map, the Python 3.14 wheel check and the Postgres
isolation timings are measured. The ticket count is an estimate from a seam list; `decompose-spec` owns the partition.
Five schema contradictions between 06_C1 and 07_C2 must be reconciled by O1 before M0 (§5).

## Summary

Five stages; M4 is cut into three sub-milestones. Three build gates sit where real vendor data or the public first meets
the code. No stage before M4c needs a cloud credential.

| Stage | Delivers | Gate after it | Upstream ids |
|---|---|---|---|
| **M0** Skeleton and recorded-sample ingest | Toolchain and CI; migration 0001; queue; registry and rights; the CC-NEWS adapter; P1–P6 on synthetic WARC fixtures with a fake Voyage; the evaluation skeleton | — | 71 |
| **M1** Search | `/v1` framework; keys and limits; display projection; K4 canary; both legs; fusion; rerank; frozen sets; EP-01/07/16/17; removals and retention; S1 and the search golden sets with real Voyage vectors | **GATE-G1** | 97 |
| **M2** Documents and similar | EP-02, EP-03, EP-04; aliases; provenance | — | 6 |
| **M3** Answer, summaries, quotas, shut-off | Admission and metering; EP-15; idempotency; the LLM module; budgets and pacing; Ask (JSON, SSE); summaries; Answer evaluation | **GATE-G2** | 75 |
| **M4a** Monitors and MCP | Monitors; sweep; webhooks; SSRF guard; MCP server | — | 41 |
| **M4b** Public shell | GitHub sign-in; console; docs; coverage page; legal pages and intake | — | 35 |
| **M4c** Deploy, operate, launch | Pulumi; capper; VM; release path; backups and restore gate; runbooks. On the VM: backfill, benchmarks, θ, R6 | **GATE-G3** public launch | 59 |

| Topic | Decision |
|---|---|
| Re-staging (D2) | 30 of the 396 upstream ids change stage, 3 of them to void (Q-35, Q-42). 9 stay `spec`, discharged by O1. |
| Cloud (D3) | No GCP before M4c. S1 is built and evaluated on the build machine, with keys from the operator's local environment file. |
| Layout (D4) | One Python 3.14 project: `es/`, `eval/` (never in the image), `ops/`, `tests/`, `config/`, `legal/`, `data/registry/`. Every planned dependency has 3.14 wheels (F3). |
| Tests (D5–D9) | Unit, Postgres (a template clone per test at **24–34 ms**, F4), synthetic WARC fixtures, locator-materialised real records, deterministic fakes, OpenAPI contract tests, and one K4 canary suite keyed to the endpoint registry. |
| Fixtures (D6) | No third-party article text in git. Real text is materialised by range read and deleted within 97 days. This settles 14_D3 open question 4, pending the operator's confirmation. |
| CI (D10) | `test` on every push (≤ 8 min). Path-filtered `extraction-gate` and `eval-replay`. Images on `main`. Deploy by approval. About 2,100 Actions minutes in the busiest build month, against about 2,000 included. |
| People (D11) | 17 HUMAN rows. H1, the domain renewal (Q-45), is due before 2027-01-07. |
| Decomposition (D13, D14) | `dispatch_target=headless granularity=balanced tail=full`. **About 47 implementation tickets** plus 2 skeletons; **about 35 at `coarse`**. About 78 chain rows in all. |
| Graduation (D15–D17) | Every trigger has a metric the build emits. Leaving one VM is an operator ruling (K7 ⚑). The Episteme adapter waits on E-2, verified absent (F5). OAuth for MCP waits on a host that needs it. The blurb turns on only by an operator ruling. |

No paid API calls ($0). Downloads: PyPI packages into a scratch environment, and the `pgvector/pgvector:0.8.7-pg18-trixie`
image for local measurement. Its container and image were removed afterwards.

---

## 1. What binds this note

| Ruling | Effect on the build |
|---|---|
| K11, K12 ⚑ | Tests, CI, observability, backups and runbooks are tickets; scale machinery is not. |
| K7 ⚑ | One VM. Every move past it is an operator ruling (D15). |
| Q-22, Q-40 | The blurb ships at M1, guarded and **off**. Only a later operator ruling turns it on (D17). |
| Q-30, Q-42, Q-23 | No feed polling, publisher fetching, robots reads or email; out of scope (D13). |
| Q-33, Q-34, Q-35 | Fixtures and canaries cover teaser-only documents, `deny` documents, and documents that are embedded but denied (D9). |
| Q-36 | MCP uses the API key; OAuth 2.1 is a graduation item (D17). |
| Q-37, Q-27 | The OpenAI judge lives only in `eval/`. Its key is never in CI or on the VM (H4). |
| Q-39 | Episteme's entity and its DMCA agent are a HUMAN row before launch (H13). |
| Q-41 | No Voyage call before H3. Every test uses a fake (D7). |
| T7 | "20–35 tickets, buildable without cloud credentials except the deploy stage." Verdict in D14. |
| Q-43 to Q-56 (open) | Placed at the ticket or gate each one blocks (D11, D12). |

---

## 2. Findings

### F1 — 396 upstream requirement ids; their stage tags need 30 changes to form a buildable order

**Claim:** Notes 01–14 emit 396 ids (344 MUST, 51 SHOULD, 1 MAY), tagged M0 66, M1 96, M2 7, M3 72, M4 126 and
`spec` 29. Some ids are staged before what they depend on, and 20 `spec` ids carry a build-time acceptance.
**Status:** VERIFIED (measured)
**Evidence:** a script parsed each note's "Spec requirements emitted" section, keeping only ids that note emits. The
per-note counts match the notes' tables. Examples of ids staged before their dependencies:
- REQ-B2-32 (a restore re-applies suppressions) is at M1; the restore gate (REQ-C1-18) is at M4.
- REQ-C1-30 (an SSE test with a fake Claude) is at M1; SSE arrives at M3.
- REQ-D2-04 (a per-account `rerank_daily` counter) is at M1; account counters (REQ-C1-16) arrive at M3.
- REQ-D1-20 (the migration lint) is at M1; the first migration is at M0.
**Retrieved:** 2026-12-01T21:26Z
**Implication for the spec:** D2 lists the re-staging; D1 shows the result.

### F2 — The wave-2 schemas do not compose as written

**Claim:** 06_C1's migration 0001 and 07_C2's retrieval DDL cannot both be applied. Both create `embedding_spaces`. They
also disagree on the document key and on how embeddings are stored and retained.
**Status:** VERIFIED (measured)
**Evidence:** both DDL blocks (06_C1 Appendix A, 07_C2 §5) were applied in order to PostgreSQL 18.7 with pgvector 0.8.7.
The run failed with `DuplicateTable: relation "embedding_spaces" already exists`. It succeeded only after two edits:
- 07_C2's `embedding_spaces` dropped;
- its `doc_id bigint REFERENCES documents (doc_id)` changed to 06_C1's `uuid` key, since `documents` has no `doc_id`
  column.

The result: 40 tables and 88 indexes. 06_C1 partitions `embeddings` by `window_week` and drops partitions
(REQ-C1-12). 07_C2's `doc_embeddings` is unpartitioned and purged by cascade.
**Retrieved:** 2026-12-01T21:24Z
**Implication for the spec:** O1 reconciles migration 0001 before M0, and one M0 ticket owns it (REQ-E1-18; §5).

### F3 — Every planned dependency has a Python 3.14 binary wheel on both build platforms

**Claim:** The four dependency sets resolve with binary wheels only, for CPython 3.14 on `x86_64-manylinux_2_28` (CI and
the VM) and on `aarch64-apple-darwin` (a laptop). The product and dev sets install and import under 3.14.10.
**Status:** VERIFIED (measured)
**Evidence:** `uv pip compile --python-version 3.14 --only-binary :all:` (uv 0.12.6) gives 101 product pins, 19 dev, 23
eval, 57 ops, and 118 for the union of product, dev and eval. The product set also resolves for 3.13. Pins include:
- **product:** fastapi 0.165.0, uvicorn 0.55.0, pydantic 2.14.4, psycopg 3.3.9 (binary), psycopg-pool 3.3.3,
  httpx 0.29.0, anthropic 2.16.0, voyageai 0.6.0, trafilatura 2.0.0, warcio 1.8.2, lxml 6.2.1, py3langid 0.4.0,
  tldextract 5.4.0, mcp 2.3.0, jsonschema 4.26.0, uvloop 0.23.0;
- **eval:** openai 3.61.0, bm25s 0.3.17, tiktoken 0.14.0;
- **ops:** pulumi 3.278.0, pulumi-gcp 10.5.0, functions-framework 3.10.2;
- **dev:** pytest 9.2.0, hypothesis 6.170.27, ruff 0.17.6, mypy 2.4.1, trustme 1.2.1.

All product and dev modules imported in a 3.14.10 environment (10.6 s cold).
**Retrieved:** 2026-12-01T21:12:47Z
**Implication for the spec:** Pin 3.14. This settles 06_C1 open question 6: no 3.13 fallback is needed.

### F4 — A fresh Postgres database per test costs tens of milliseconds

**Claim:** On the pinned image, with F2's composed schema, cloning a migrated template takes a median 24–34 ms and
dropping it 7–16 ms. Applying the schema takes about 60 ms; truncating all tables about 20 ms.
**Status:** VERIFIED (measured)
**Evidence:** image `pgvector/pgvector:0.8.7-pg18-trixie` (digest `sha256:ab49524d…54fa`) on a 12-core laptop under
Docker Desktop. Medians are over 20 clones or 10 truncations.

| Configuration | Ready | Apply | Clone `WAL_LOG` median / max | Clone `FILE_COPY` median / max | Drop | Truncate |
|---|---|---|---|---|---|---|
| default | 1.3 s | 65 ms | 34 / 63 ms | 84 / 148 ms | 16 ms | 17 ms |
| `fsync`, `synchronous_commit`, `full_page_writes` off | 1.4 s | 61 ms | 24 / 42 ms | 17 / 21 ms | 7 ms | 23 ms |

**Retrieved:** 2026-12-01T21:24:37Z
**Implication for the spec:** Give every database test its own clone, at about 40 ms a test (D5). The queue, the
snapshot clock, the triggers and the concurrency tests need real commits, so rollback isolation cannot serve them.

### F5 — Episteme's `/v1` has no document route, and its change feed has no corpus scope

**Claim:** At Episteme-r2 `7f69402d`, the endpoint registry has no `/v1/documents` route. `/v1/changes` accepts only the
scopes `story`, `entity`, `source` and `watchlist`. So E-2 (a text read) and E-1 (a corpus scope) do not exist yet,
which agrees with 06_C1 F9 and 03_A3 F27.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `src/main/scala/com/episteme/api/v1/V1Endpoints.scala`. It contains no `documents`, and
defines `Changes` = `GET /v1/changes`, `scope` = `"<story|entity|source|watchlist>:<ref>"`.
**Retrieved:** 2026-12-01T21:07:16Z
**Implication for the spec:** The adapter is a graduation item behind E-1 to E-5, which Episteme owns (D16).

### F6 — Episteme's extraction gate fetches its benchmark by commit and hash, then tests offline

**Claim:** Episteme-r2's CI fetches the Zyte article-extraction benchmark (181 pages) at setup. It fetches by commit and
checks the files' SHA-256. It then runs the gate with networking disabled: mean F1 ≥ 0.928, page F1 ≥ 0.5, at most 2%
of pages below that.
**Status:** VERIFIED (read)
**Evidence:** Episteme-r2 `.github/workflows/ci.yml` (job `extraction-gate`), `sidecar/extraction/fetch_benchmark.sh`
and `sidecar/extraction/gate.json`.
**Retrieved:** 2026-12-01T21:05Z
**Implication for the spec:** REQ-C3-07's gate runs as a path-filtered job in the same pattern (D10).

### F7 — What `decompose-spec` needs from the spec

**Claim:** `decompose-spec` takes `spec`, `build_name`, `dispatch_target` (which sets the size ceiling), `granularity`,
`mode`, `tail` (`full` needs a line naming the REC rows that read live state), `sequence_prefix`, `ledger` and
`tickets_dir`. It also:
- writes HUMAN and GATE marker files;
- never pre-answers a gate;
- writes post-gate tickets as skeletons;
- checks coverage on stable requirement ids.
**Status:** VERIFIED (read)
**Evidence:** agent-skills `skills/decompose-spec/SKILL.md`; `skills/build-memory/templates/{HUMAN,GATE}.md` and
`templates/tail/` (REC.1 readiness, REC.2 reconciliation, REC.3 integration plan); `skills/orchestrate-build/SKILL.md`
(`headless` recommended); `skills/synthesize-spec/modes/ratify.md`.
**Retrieved:** 2026-12-01T20:55Z–21:05Z
**Implication for the spec:** D11 to D14 are written as those inputs.

---

## 3. Decisions

### D1 — The build ladder

**Decision:** The chain runs M0, M1, M2, M3, M4a, M4b, M4c. Stage tags stay `M0`…`M4`; the requirement index records
`M4 (a|b|c)`. The ids each stage carries, after D2, are:

| Stage | Entry | Exit (all hold) | Ids carried |
|---|---|---|---|
| **M0** | Spec canonical (G2), the decomposition validated, H2 done, migration 0001 reconciled (§5 items 1–5) | (1) `make up` migrates on a clean machine and passes the startup test (REQ-C1-02). (2) The synthetic fixtures ingest end to end through S1–S4 and P1–P6 with FakeVoyage. Ids match across two databases (REQ-C1-04); kill-and-resume matches an uninterrupted run (REQ-C3-16). (3) The adapter contract suite passes (REQ-C1-20). (4) The extraction gate passes (REQ-C3-07). (5) `test` is green with a median ≤ 8 min, no test touches the network, and the worksheet check passes. (6) Tests cannot reach a real vendor client. | A1 01–07, 10 · A2 01–03, 05, 07, 09–10 · A3 01–02, 08–09, 17, 25, 28–29 · B2 07, 09, 12–17, 41 · C1 01–05, 09–11, 20–21, 26–27 · C2 01, 07, 27 · C3 01–05, 07–14, 16–17, 21 · D1 20 · D2 01 · D3 02, 04–05, 08, 20, 26 · E1 02–06, 09–10, 15, 18, 21 |
| **M1** | M0. For the evaluation tickets: H3 before the first real Voyage call, plus H4 and H5. | (1) EP-01, 07, 16 and 17 pass the contract tests; the canary is green on every M1 entry. (2) Removal and filter property tests pass (REQ-C2-10), as do the window fixtures at 89, 91 and 98 days (REQ-C1-13). (3) The 200-query replay is deterministic (REQ-C2-20). (4) S1 is built (REQ-D3-01); the relevance judge is calibrated or fallback A applies (REQ-D3-10); ρ is reported (REQ-C2-09); known-item MRR@10 ≥ 0.80 (REQ-C2-04). (5) `eval-replay` is live (REQ-D3-21). | A3 03–07, 11, 20–21, 24, 26 · B1 01–16, 20–22, 29, 43–44 · B2 01–03, 06, 18–20, 26, 30–31, 37, 42 · C1 06–08, 12–14, 22–23 · C2 02–06, 08–17, 19–21, 24–25 · C3 15, 20, 24 · C6 09–10, 12, 15–18, 22 · D2 03, 10 · D3 01, 03, 06–07, 09–10, 12, 14–15, 21–22, 24 · E1 07–08, 17, 20 |
| **M2** | GATE-G1 | EP-02, 03 and 04 pass the contract and canary tests. A merged id resolves with `document-merged`. Similar documents make zero Voyage calls (REQ-B1-24). The GS-M report is committed. | A3 30 · B1 18–19, 23–24 · C2 18 |
| **M3** | M2. For the evaluation tickets: H6 and H7. | (1) Fake-client suites pass with egress blocked (REQ-C4-28); the canary covers EP-05 and EP-06 in JSON and SSE, with the copy fixtures (REQ-B2-04). (2) Concurrency at the cap never exceeds it (REQ-C1-15). At a zero budget, Ask and summaries return 503 while search works (REQ-C4-20). (3) Counters rebuild to the live values (REQ-C1-16); refunds work (REQ-C6-19); EP-15 equals the headers (REQ-C6-23). (4) Floors and the faithfulness judge are calibrated (REQ-D3-16, -11); R1–R3 are reported; the rerank default is decided (REQ-D3-13); Ask replay is in CI (REQ-D3-23). | A2 04 · A3 10, 12–16 · B1 17, 25–28, 33–37 · B2 04–05, 10, 27, 33–35, 38 · C1 15–16, 24 · C2 22, 28 · C4 01–21, 23–24, 26–28, 31–32 · C6 19–21, 23 · D1 04, 09, 13 · D2 02, 04–05 · D3 11, 13, 16, 18–19, 23, 30 |
| **M4a** | GATE-G2 | C5's suites pass: the state machine, the sweep kill test, the SSRF table, the signature vector, MCP conformance through the SDK client, and the footprint budgets. The canary covers webhooks and MCP `content` and `structuredContent`. | A3 18–19, 22 · B1 30–32, 38–42 · C1 25 · C5 01–17, 19–29, 31 |
| **M4b** | M4a (the console lists monitors; MCP shares the admission order) | OAuth works against FakeGitHub; sessions and CSRF pass; the console has no `<script>`; deletion and export work; the docs build from the OpenAPI. REQ-C6-27's launch check fails while H13 and H14 are open, as intended. | A1 09 · A2 08 · A3 23 · B2 21–22, 24–25, 28–29, 36, 39–40, 43–44 · C3 06 · C6 01–08, 11, 13–14, 24–31, 33 |
| **M4c** | M4b; H2's `production` environment; H8–H12; H15 | GATE-G3's readout is complete (D12). | A3 27 · B1 45 · B2 23, 32 · C1 17–19, 29–30 · C2 23, 26 · C3 18–19 · C4 22, 25, 29 · C5 30 · C6 32, 34 · D1 01–03, 05–08, 10–12, 14–19, 21–33 · D2 06–09, 11–13 · D3 17, 25, 27, 29 · E1 14, 19, 22 |

- **Left at `spec`,** discharged by O1: A1 08 · C1 28 · C3 22–23 · C4 30 · C5 18 · D1 34 · D2 14 · D3 28 ·
  E1 01, 11–13, 16.
- **Void:** A2 06 and B2 08 (Q-42); B2 11 (Q-35).

**Alternatives rejected:**
- *One M4 stage:* 135 ids across four concerns, with no checkpoint before the deploy.
- *An M5 for the deploy:* every note already tags deploy work M4.
- *A dark VM at M1:* about $15 a week sooner, and the ops machinery would be built before there is a product (D3).
**Why:** F1, row E1's example ladder, and the order: data, then reads, then money, then the public, then the deploy.
**Revisit when:** an exit criterion needs a later stage's work. Then move the id, and record the move under the
manifest's `## Spec amendments applied`.

### D2 — Re-staging and void ids

| Id | From → to | Why |
|---|---|---|
| REQ-B2-30 | M0 → M1 | Retention deletes with C1's design (REQ-C1-12, -13) |
| REQ-B2-32 | M1 → M4c | The restore gate and backups (REQ-C1-17 to -19, REQ-D1-21 to -23) are M4c |
| REQ-C1-30 | M1 → M4c | Needs SSE (M3) and the production Caddyfile (REQ-D1-14) |
| REQ-D1-20 | M1 → M0 | The lint precedes the first migration |
| REQ-D2-04 | M1 → M3 | A per-account counter; until M3, `voyage_day` bounds rerank (REQ-D2-03) |
| REQ-A3-11 | M2 → M1 | The display ceiling of 0 belongs to the M1 projection |
| REQ-A3-16 | M4 → M3 | Idempotency arrives with REQ-B1-36 |
| REQ-A2-10, B2-41, A3-29, C1-20, C1-21, C3-21, D2-01 | spec → M0 | Code or data acceptance tests |
| REQ-B2-26, A3-26, B1-43, C2-21 | spec → M1 | The opt-out guard; the splits; the name lint; the no-`sections` test |
| REQ-C4-31 | spec → M3 | A pack test |
| REQ-B2-23, D1-01, D1-30–32, C6-34, D2-09 | spec → M4c | DMCA expiry alert, IaC, runbooks, checklist, edge probe, RB-8 |
| REQ-C6-33 | spec → M4b | The merge-key lint |
| REQ-B2-08, REQ-A2-06 | → void | Q-42: no robots fetcher (08_C3 D9, REQ-C3-23) |
| REQ-B2-11 | → void | Q-35: every admitted document is embedded and reranked |

REQ-B2-09, -12, -13, REQ-A1-04, -07 and REQ-A2-07 are built at M0 in the form 08_C3 D9 amended.

### D3 — No cloud before M4c; S1 on the build machine

**Decision:**
- **Before M4c,** no stage needs a cloud credential.
- **S1** (14_D3 D1) is built by `es-eval s1 build` on the build machine. It streams about 258 GB with nothing stored,
  takes about 7.6 CPU-hours, and fills an evaluation database of about 4.5 GB (13_D2 §3's 19.8 GB × 0.24 M ÷ 1.06 M,
  derived).
- **Evaluation** runs there too, with keys from the operator's local environment file, as 14_D3 D5 requires for the
  judge.
- **S1's vectors and rerank scores** wait in a local directory outside the repository until M4c.1 creates the
  evaluation bucket.
- **A spot VM for S1** remains optional if bandwidth is short. It needs H8 early, and the database then moves to the
  build machine by `pg_dump`.
- **VM-class measurements** (REQ-C3-19, REQ-C2-23, REQ-D3-25) run on the production VM at M4c.

**Alternatives rejected:**
- *A spot VM by default* (14_D3 D1): evaluation must sit beside the agents and the operator's keys, and a remote database
  needs cloud credentials and IAP.
- *An "M0 deploy"* (08_C3 open question 6): see D1.
**Why:** T7, 14_D3 D5, F4.
**Revisit when:** S1 passes the 97-day bound (D6), or the build machine cannot hold 5 GB.

### D4 — Repository layout

```
pyproject.toml, uv.lock     Python 3.14; extras dev, eval, ops; hash-locked
Makefile                    up, test, lint, fixtures, openapi, eval-replay, s1
Dockerfile                  app image (api, worker, migrate); excludes eval/, tests/, ops/infra/
compose.yaml                local stack; compose.prod.yaml: api_blue/api_green, file secrets, journald (12_D1 D10, D12)
docker/db/                  FROM pgvector/pgvector:0.8.7-pg18-trixie@sha256:… + postgresql.conf
es/clock.py                 the only wall-clock reader
es/config/                  settings, policy_config, quotas.toml loader
es/ids.py                   restore-stable UUIDv7, typed prefixes
es/db/                      pool, roles, snapshot transactions, raw-SQL repositories, migrations/NNNN_*.sql, migrate.py
es/domain/                  Observation, Tombstone, rights types (06_C1 D16)
es/registry/                outlet registry versions
es/sources/port.py          DocumentSource; sources/ccnews/ (S1–S4); sources/episteme/ (contract only, refuses to enable)
es/ingest/                  canon, admission, rights, dedup, write, embed, publish (P1–P6)
es/search/                  lexical, dense, fuse, collapse, rerank, recency, frozen, similar, pipeline
es/guard/                   verbatim normaliser and guard (14_D3 D10)
es/llm/                     the only `anthropic` importer: client, prompts/, pack, gate, stream, summaries, spend
es/vendors/                 voyage (opt-out guard), github, host-pinned http clients
es/monitors/  es/mcp/       10_C5
es/shell/                   keys, oauth, sessions, csrf, limits, admission, metering, usage, accounts, legal (11_C6)
es/api/                     app, registry (the endpoint registry), envelope, problems, versioning, openapi, routes/
es/console/  es/worker/  es/ops/  es/obs/   console pages; queue and jobs; migrate_and_gate, journal, healthz, es-admin; logging and metrics
config/                     quotas.toml, prices.toml, policy_defaults.toml
data/registry/              us-outlets v1 (from docs/research/data/us-outlets.csv), v2 (Q-31 row)
legal/<doc>/<date>.md       terms, acceptable use, privacy
docs/                       spec, ledgers, notes, build/, tickets/, adr/, api/ (OpenAPI per version), site/
eval/                       package es_eval: harness, golden/, manifests/, fixtures/ci/, reports/, ledger.jsonl
tests/                      unit/, db/, pipeline/, contract/, canary/, fixtures/{warc,locators,listings,streams}, fakes/
ops/                        infra/ (Pulumi), capper/, vm/ (cloud-init, es-secrets, es-converge, ops-check), Caddyfile,
                            runbook/RB-01…RB-12.md, launch-checklist.md
.github/workflows/          ci, extraction-gate, eval-replay, images, deploy, rollback, cf-ranges, nightly
```

**Ownership rules:**
- **Imports.** Only `es/llm` imports `anthropic`, and only `eval/` imports `openai`. `es/ingest` imports neither
  `warcio` nor `lxml` (REQ-C3-01).
- **Clock.** Only `es/clock.py` reads the wall clock.
- **Public surface.** Routes, OpenAPI operations, MCP tools and metering ids appear only through `es/api/registry.py`.
- **Name.** The evaluation package is `es_eval`, so it does not shadow the built-in `eval`.

This tree doubles as the spec's integration anchors (re-confirm at build time).

**Alternatives rejected:**
- *Several distributions:* there is one deployable.
- *A separate ops repository:* the chain stacks in one repository.
**Why:** 06_C1 D1 and D3; 12_D1 D1 and D10; 14_D3 D5; F3.

### D5 — The test strategy

| Layer | Runs | Covers | Rules |
|---|---|---|---|
| Unit | every push | canonicalizer, fingerprints, RRF, GCRA, guard, line protocol, pacing, signatures, SSRF tables | pytest and hypothesis; no I/O; fake clock |
| Postgres | every push | migrations, roles, queue fences, snapshot clock, triggers, quotas and spend at the edges, retention, sweep | the pinned `db` image as a CI service with durability off; one template per session, rebuilt on a migration checksum change; **a clone per test** (F4) |
| Pipeline | every push | S1–S4 and P1–P6 end to end; kill-and-resume; the adapter contract with a fake change feed | a fixture server with `Range` and `If-Range`; FakeVoyage |
| Contract | every push | OpenAPI, wire shapes, problems, the registry three-way check, MCP conformance | D8 |
| Canary | every push | every registry entry, surface and sink | D9 |
| Real text | nightly, `eval-replay` | extraction realism, rights shares, the dedup defect (08_C3 F10), REQ-C2-04's MRR fixture, search regression | locator fixtures (D6); recorded vendor responses |
| On the VM | M4c and triggers | CPU, latency per mode, Voyage latency, time to first sentence, restore time, the edge stream | REQ-C3-19, REQ-C2-23, REQ-D3-25, REQ-C1-19, REQ-D1-16 |

- **The socket guard** refuses any socket that is not loopback (REQ-E1-03).
- **Randomness and the clock** are seeded and injected.
- **Latency is measured on the VM.** CI checks only plan shapes and buffer counts (REQ-D3-24).

**Alternatives rejected:**
- *Rollback isolation:* needs real commits it cannot give (F4).
- *SQLite or mocks:* the design is Postgres SQL.
- *A container per test:* 1.3 s against about 40 ms (F4).
**Revisit when:** the database layer exceeds about 3 minutes in CI. Then add `pytest-xdist` with one template per
worker.

### D6 — The fixture policy (settles 14_D3 open question 4)

**Decision:** No third-party article text, HTML or headline is committed.

| Class | What | Lifetime |
|---|---|---|
| **Synthetic WARC** | Pages authored for the project, over reserved names (`*.example`, `*.test`) mapped by a **test registry**. Built byte-identically by a committed generator. They cover: hosts listed, unlisted and denylisted; languages; wire datelines; paywall JSON-LD; `noai` and `X-Robots-Tag`; `Content-Signal`; snippet directives; cross-domain canonicals; menu pages; every date source; mirror, reprint, shared-quote and trimmed-wire pairs; canaries. | committed |
| **Locator** | Real CC-NEWS records named by WARC path, offset, length and payload SHA-256, with no text. Materialised by range read into a cache. Used for realism tests and 14_D3's CI slice. | each copy deleted **within 97 days of materialisation**; never committed, backed up or uploaded |
| **Recorded vendor output** | `warc.paths.gz` listings; FakeVoyage vectors; up to 30 Claude streams (14_D3 D11); GitHub and webhook exchanges | committed |

- The real registry is tested by round-tripping its rows (REQ-C1-10). No fixture page imitates a real outlet.
- "Recorded WARC" in 06_C1, 08_C3 and 02_A2 means a synthetic fixture for behaviour tests and a locator fixture for
  realism tests.
- The 97-day bound applies **per copy**. S1, the month-keyed CI cache and developer caches are all copies.
  `es-eval cache purge` deletes any copy past 97 days.
- B2 D11's rule for the serving corpus is unchanged: 97 days per document, counted from its window date.

**Alternatives rejected:**
- *Committing small real WARC records:* text kept forever, against B2 D11 and REQ-D3-02.
- *Applying the per-document rule to evaluation copies:* S2 and its relabelling (about 5 hours, Q-56) every quarter.
- *Exempting fixtures from B2 D11:* the same objection as committing real records.
**Revisit when:** the operator answers open question 1; until then this is the working default.

### D7 — Fakes

Real clients are built only outside the test mode, and only when their secret file exists. Every fake records its
inputs for the canary.

| Fake | Behaviour |
|---|---|
| FakeVoyage | **Projection mode:** 1,024-dimension vectors from a seeded random projection of hashed token counts, so overlapping text scores a higher cosine; rerank scores by lexical overlap. **Replay mode** (strict): keyed by `sha256(model, dims, input_type, text)`; a miss fails `unrecorded-call`. Faults: timeout, 429, 5xx, a 400 batch. |
| FakeClaude | Replays recorded event streams (09_C4 §8, 14_D3 R1). Scripted cases: copied spans, fabricated markers, URLs, normative cues, unsupported numbers, sentinels, refusals before and after output, `max_tokens`, 529, mid-word deltas, disconnects. Exact `count_tokens`; request snapshots. |
| FakeGitHub | Authorize, token, `GET /user`, revoke; a secret-scanning sender with a test key pair |
| Receiver and resolver | Webhook receiver (2xx, 4xx, 410, `Retry-After`, a redirect to the metadata address); a rebinding resolver; trustme certificates |
| Clock; GCP | `es.clock` time travel; Pulumi mocks and sample budget messages |

**Alternatives rejected:** *Live sandbox keys in CI* (REQ-C4-28, REQ-D3-08).

### D8 — Contract tests from the OpenAPI document

The OpenAPI 3.1 document the app generates and post-processes (06_C1 D3) is the contract.
1. **Registry check:** registry ↔ route ↔ operation ↔ MCP tool (REQ-B1-01, REQ-C6-22, REQ-C5-23).
2. **Response validation:** every response in the integration tests is validated against its schema with JSON Schema
   2020-12. Errors are validated against the Problem schema, SSE events against their event schemas.
3. **Wire shapes:** `docs/api/openapi-<version>.json` is committed per dated version. CI regenerates it and fails any
   non-additive diff (REQ-B1-07, REQ-A3-21).
4. **Verbatim classes:** every response field carries `x-episteme-verbatim` (04_B1 D15). A lint fails on a missing class,
   a field fed from the body, a float array or an image URL (REQ-B2-01, -37, -42).
5. **Registry snapshots:** problem slugs and notice codes (REQ-B1-05).

### D9 — The K4 canary suite

One M1 ticket owns `tests/canary/`; later tickets add cases. A registry entry, MCP tool, webhook event, console route or
log sink with no case fails the suite (REQ-E1-08). It runs at every stage exit, and each gate quotes its result.

| Canary | Planted in | May reach | Must never reach |
|---|---|---|---|
| `BODY` | full-text bodies | FakeClaude (LLM-eligible only); FakeVoyage (Q-35) | REST, SSE, MCP, webhooks, console, problems, logs, metrics, `usage_events`, `spend_calls`; any scripted copy (the gate must drop it) |
| `TEASER_BODY` | bodies seen at extraction for wire or paywall pages | nothing | all of the above, plus FakeVoyage and FakeClaude (REQ-C3-14, REQ-C4-31) |
| `DENY_BODY` | `ai_input = deny` bodies | FakeVoyage | FakeClaude, every surface |
| `DESC` | publisher descriptions | `publisher_blurb` only, truncated, with the flag on | every surface while the flag is off |
| `QUERY` | `q`, `question`, `query.q` | the request log (30 d), `monitors.q`, idempotency (24 h) | usage tables, metrics, webhooks, `spend_calls` |
| `KEY`, `TOKEN`, `SECRET` | an `esk_` key, a GitHub token, a secret file | nothing | tables, logs, headers, `docker inspect` |

### D10 — CI

GitHub Actions on `ubuntu-24.04` 2-core runners, cancelling in-progress runs per ref. Changes only under `docs/` (except
`docs/api/` and `docs/site/`) skip `test`; that covers the ledger and ticket commits.

| Job | Trigger | Content | Network | Budget |
|---|---|---|---|---|
| `test` | every push and PR | `uv sync --locked`, ruff, mypy, the D4 import lints, the migration lint, `worksheet.py --check`, unit, Postgres, pipeline, contract, canary, MCP conformance | PyPI cache only | ≤ 8 min |
| `extraction-gate` | PRs touching extraction or `uv.lock`; weekly | F6's pattern (REQ-C3-07) | GitHub at setup | ≤ 4 min |
| `eval-replay` | PRs touching `es/search`, `es/llm`, `es/ingest`, migrations or `eval/`; nightly when `main` changed | 14_D3 D11 | Common Crawl in the materialise step | ≤ 6 min |
| `images` | `main` (pushes by digest via Workload Identity Federation from M4c) | build `app` and `db`; image content test | registries | ≤ 5 min |
| `deploy`, `rollback` | dispatch, environment `production` | write `desired.json` (12_D1 D10) | GCS | < 1 min |
| `cf-ranges` | weekly | REQ-D1-07 | Cloudflare | < 1 min |
| `nightly` | when `main` changed | locator tests; the blue/green Compose test (REQ-D1-19); the minutes report | Common Crawl | ≤ 15 min |

**Minutes (derived):**

| Item | Runs | Minutes |
|---|---|---|
| `test` | about 45 tickets × 4 pushes × 8 min | about 1,440 |
| `eval-replay` | about 60 runs × 6 min | about 360 |
| `extraction-gate` | about 10 runs × 4 min | about 40 |
| `nightly` | about 20 runs × 12 min | about 240 |
| **Busiest build month** | | **about 2,100** |
| Typical build month | | about 1,600 |
| After launch | | under 600 |

About 2,000 minutes are included (14_D3 F7). Past 1,800 minutes in a month, nightly jobs drop to weekly (REQ-E1-10).
Open question 3 covers the rest.

### D11 — Human prerequisites (HUMAN rows)

One marker file per row, scheduled at the ticket it blocks. The owner is the operator. A ticket that runs before its
row is ticked opens a deferral and withholds the claim. For example, M1.9 without H3 reports "gate pending", not a ρ.

| H | Action | 12_D1 HP · ruling | Blocks | When |
|---|---|---|---|---|
| H1 | Renew `episteme.live` with auto-renew | HP-1 · Q-45 | GATE-G3, and Episteme | **before 2027-01-07**; first row |
| H2 | Repository owner (Q-47), branch protection, Actions spending limit; later the `production` environment with the operator as reviewer | HP-10 | M0; M4c.4 | M0 entry; M4c |
| H3 | Voyage: payment method; *Help Improve Voyage AI Models* off, with the date logged; a dedicated project with TPM and RPM limits; key in the local environment file | HP-8 · Q-41 | the first Voyage call (M1.9); GATE-G1 | before M1.9 |
| H4 | OpenAI judge key in the local environment file only | — · Q-37 | M1.9; GATE-G1 | before M1.9 |
| H5 | Labelling sitting 1 (about 2.75 h) | — · Q-56 | M1.9; GATE-G1 | during M1.9 |
| H6 | An evaluation Anthropic key, separate from the product workspace | — · 14_D3 D13 | M3.9; GATE-G2 | before M3.9 |
| H7 | Labelling sitting 2 (about 2.2 h) | — · Q-56 | M3.9; GATE-G2 | during M3.9 |
| H8 | GCP project on Episteme's billing account with budget rights; `pulumi up` | HP-4 · Q-25 | M4c.1, M4c.7 | project early (no cost); apply at M4c |
| H9 | DNS host (Q-44), Episteme's agreement, the Cloudflare zone, nameservers | HP-2, HP-13 | M4c.4 | before M4c.4 |
| H10 | Origin CA certificate; pull-auth CA generated offline, leaf uploaded | HP-5, HP-6 | M4c.4 | M4c |
| H11 | Secrets: product Anthropic key (workspace limit $22 in phase A, REQ-D2-06), Voyage production key, GitHub OAuth app (no scope), `es-app-keys`, `es-db` | HP-7 | M4c.3, M4c.4 | M4c |
| H12 | Alert address (Q-47) and the Cloud Monitoring app | HP-11 | M4c.3 | M4c |
| H13 | Episteme's entity and DMCA agent registered, with alternate names; registration date in configuration; legal, privacy and abuse addresses; governing law | HP-9 · Q-39 | GATE-G3 (REQ-C6-27, REQ-B2-23) | during M4b |
| H14 | The operator approves the rendered Terms, Acceptable Use and Privacy texts (Q-40) and sets their effective dates | HP-14 | GATE-G3 | after M4b.4 |
| H15 | Add `search.episteme.live` (proxied) once the origin serves its certificate | HP-3 | GATE-G3 | M4c.4 |
| H16 | The committed-use decision; then phase B (REQ-D2-13) | HP-12 · Q-26, Q-54 | nothing | launch + 60 days |
| H17 | GitHub secret-scanning enrolment (11_C6 F4) | — | nothing (REQ-C6-13 stays behind its flag) | post-launch, optional |

### D12 — Build gates (pre-registered)

The build ledger names these GATE-G1 to G3; they are separate from the research program's G0–G2. Their thresholds are
quoted from the notes and fixed before the gated work. Only the operator disposes of a breach.

| Gate | Thresholds | Rulings taken here |
|---|---|---|
| **GATE-G1** (after M1) | ρ ≥ 0.97 on GS-T + GS-K with real vectors on S1, or the rescoring-depth ladder applied and recorded (REQ-C2-09, REQ-D3-14). Known-item MRR@10 ≥ 0.80 (REQ-C2-04). Relevance judge κ ≥ 0.60, or fallback A (14_D3 D6). Identical ranked ids on two passes (REQ-D3-21). Canary green. | — |
| **GATE-G2** (after M3) | Unsupported + contradicted ≤ 3%; citation precision ≥ 0.90; named persons ≤ 1%; false abstains ≤ 5%; true abstains ≥ 80% (14_D3 D8). Verbatim drops ≤ 2%; number drops ≤ 1%; `max_tokens` ≤ 1%; line protocol ≥ 99% (REQ-C4-27). Faithfulness judge sensitivity ≥ 0.80, specificity ≥ 0.90. Rerank on only at Δ nDCG@10 ≥ +0.03 with a one-sided bound > 0 and no slice below −0.03 (REQ-D3-13). | Q-50; Q-53 (only if drops stay above 2% after prompt v2) |
| **GATE-G3** (after M4c) | R6 meets 14_D3 D8 on all items, reserve included (REQ-D3-17). VM p95: `lexical` ≤ 450 ms; `hybrid` with rerank ≤ 1.2 s, or as Q-50 rules; later pages ≤ 100 ms; similar ≤ 400 ms; Ask first sentence ≤ 10 s (14_D3 D12). ρ ≥ 0.97 on the production corpus. θ precision ≥ 0.7, or semantic monitors refused (REQ-C5-06). Backfill complete (REQ-C3-18). Restore drill timed (REQ-C1-18, -19). Edge probe (REQ-D1-16) and capper tests (REQ-D1-03) pass. Budgets equal phase A (REQ-D2-02, -05, -06). H1, H3, H13, H14 and H15 ticked. No rendered `{{`. | Q-46, Q-48, Q-49, Q-52, Q-54, Q-55 (shown at their configured values); a latency breach (open a D15 ticket or accept) |

The service opens after GATE-G3: `signup_open = true`, with a changelog entry.

### D13 — `decompose-spec` parameters and the hand-off

For O4 to write into `docs/decomposition-prompt.md`:

```
decompose-spec spec=docs/episteme-search-spec.md build_name=episteme-search dispatch_target=headless
  granularity=balanced mode=seed tail=full sequence_prefix=true ledger=true tickets_dir=docs/tickets
```

- **`headless`:** the recommended automation (F7). Tickets sit near the subagent ceiling anyway.
- **`balanced`:** about 8 ids a ticket.
- **`tail=full`, with the required line:** "REC.1 reads live state (the deployed service's alerts, uptime check, last
  restore drill and budget configuration), because the chain ends in a public deploy. REC.2 reads committed state
  only. REC.3 reads Episteme-r2 at a pinned commit for E-1 to E-7."
- **`req_id_pattern`:** `REQ-(A[1-3]|B[12]|C[1-6]|D[1-3]|E1)-[0-9]{2}`.
- **Markers:** H1–H17 (D11) and GATE-G1–G3 (D12).
- **Skeletons:** M4b.5 after Q-51; M4c.8 after GATE-G3.
- **The plan is revisable at run time.**

**Cross-cutting invariants:**
- **I-1** No surface or log carries body text; the canary stays green.
- **I-2** Reads use only the reconciled predicates. Filters apply before any `LIMIT`. Hydration re-checks.
- **I-3** `es/llm` is the only Anthropic importer. `prompt_rights` is mandatory. No call goes out without a reservation.
- **I-4** No real Voyage client without `voyage_optout_recorded_at`. No teaser body reaches Voyage. Denied documents are
  embedded.
- **I-5** No network in tests except D10's marked steps.
- **I-6** No third-party text in git.
- **I-7** M0.2 owns migration 0001. Later migrations are additive and linted.
- **I-8** No secret in environment variables, images, the repository, CI or logs.
- **I-9** Query text stays in D9's allowed stores.
- **I-10** One endpoint registry.
- **I-11** Strict input, RFC 9457 problems, additive wire shapes.
- **I-12** `es.clock` only.
- **I-13** Claude reserves before calling; Voyage checks, then commits.
- **I-14** No feed polling, publisher fetching, robots reads or email.
- **I-15** Only the audited admin command writes the blurb flag.
- **I-16** Clients are pinned to their hosts; webhooks go only through the SSRF guard.

**Out of scope:**
- feed polling, publisher fetching, robots and `tdmrep.json` readers;
- email;
- OAuth for MCP;
- enabling the Episteme adapter;
- BM25 extensions and ANN indexes;
- the `sections` filter;
- enabling refusal fallback;
- verbatim display and image URLs;
- paid tiers;
- a staging environment;
- a second VM, Kubernetes or Cloud Run for the app;
- Terraform;
- non-English outlets and aggregators;
- storing GitHub email or tokens.

### D14 — Ticket seams and the count estimate

The seam list is an input to `decompose-spec`, not the partition. Where two seams share a decision, the earlier one owns
it.

**Kinds:**
- **d:** a deterministic acceptance;
- **ag:** runs with real vendors and operator time;
- **sk:** a skeleton;
- **⊕:** merge at `coarse`.

| Seam | Scope | Anchor ids | Kind |
|---|---|---|---|
| M0.1 | Toolchain, `es.clock`, socket guard, `test` job, `db` pin | C1-01, -02; C2-01; D2-01; E1-02, -03, -09, -10, -21 | d |
| M0.2 | Migration 0001, roles, ids, schema tests, clone harness, migration lint | C1-03, -04, -26, -27; D1-20; A2-10; E1-04, -18 | d |
| M0.3 | Queue and worker | C1-11; A3-17 | d ⊕ M0.2 |
| M0.4 | Registry and rights resolution | C1-09, -10; A1-07; A2-01–03, -05, -07, -09; A3-09; B2-07, -09, -12–17; C3-13, -21 | d |
| M0.5 | Discovery, ranged reader, prefilter, fixture generator, fixture server, locator tool | C3-02–05; A1-01, -02; E1-05 | d |
| M0.6 | Extraction child, guard, metadata and clocks, `extraction-gate` | C3-07–10; A1-03; A3-25, -28 | d |
| M0.7 | `url_canon/1` and the dedup ladder | C3-11, -12; A1-04, -06; A3-01, -02, -08 | d |
| M0.8 | P1–P6, source port, embed stage on FakeVoyage, counters, fakes | C3-01, -14, -16, -17; C1-05, -20, -21; A1-05, -10; A3-29; B2-41; C2-07, -27; E1-06, -15 | d |
| M0.9 | Evaluation skeleton, shared guard normaliser | D3-02, -04, -05, -08, -20, -26 | d |
| M1.1 | API framework, endpoint registry, EP-16/17, contract tests | B1-01, -04–07, -09–14, -43; A3-20, -21; C6-22; C2-21; E1-07 | d |
| M1.2 | Keys, scopes, throttles, GCRA, client IP, redaction | B1-02, -03, -44; C6-09, -10, -12, -15–18; C1-22 | d |
| M1.3 | Projection, blurb flag (off), canary harness | B2-01–03, -06, -37, -42; B1-15, -16; A3-11; E1-08, -17 | d ⊕ M1.7 |
| M1.4 | Retrieval tables, `listable` writer, lexical leg | C2-02–06, -11; A3-04 | d |
| M1.5 | Voyage client, embedding worker, dense leg, Voyage budget | C2-08, -16, -19, -24; C3-15; B2-26; D2-03; A3-06, -07, -24; B1-22 | d |
| M1.6 | Collapse, fusion, rerank, recency, frozen sets, EP-01, EP-07 | C2-10, -12–15, -17, -20, -25; C1-06, -07, -23; A3-03, -05; B1-08, -20, -21, -29; D2-10; C3-20 | d |
| M1.7 | Read predicates, suppressions, purge, retention | C1-08, -12–14; B2-18–20, -30, -31; C3-24 | d |
| M1.8 | Search evaluation tooling | D3-03, -06, -07, -09, -10, -12; A3-26; E1-20 | d |
| M1.9 | Search evaluation run (S1, sitting 1, ρ, baseline, recordings) | D3-01, -14, -15; C2-09 | ag (H3–H5) ⊕ M1.10 |
| M1.10 | `eval-replay` CI gate | D3-21, -22, -24 | d |
| M2.1 | EP-02, EP-03, aliases, provenance | B1-18, -19, -23; A3-30 | d ⊕ M2.2 |
| M2.2 | EP-04 similar documents; GS-M | C2-18; B1-24 | d |
| M3.1 | Admission, quotas, metering, `rerank_daily` | C6-19–21; B1-34, -37; C1-16; A3-15; D2-04, -05 | d |
| M3.2 | EP-15, quota headers, idempotency | B1-33, -35, -36; C6-23; A3-16 | d ⊕ M3.1 |
| M3.3 | LLM module, prices, reserve and settle, pinned clients | C4-01, -02, -04, -06, -16–18, -26; C1-15; A3-10, -14; A2-04; B2-10, -27, -38; D1-04, -09 | d |
| M3.4 | LLM budgets, pacing, shut-off | C4-19–21; D2-02; B1-28 | d ⊕ M3.3 |
| M3.5 | Ask (JSON): pack, abstain, protocol, citations, gate, refusals, injection | C4-03, -05, -07, -08, -10, -11, -23, -24, -31, -32; C2-22; B1-17, -26; B2-04, -33, -34; A3-12, -13 | d |
| M3.6 | Ask streaming, deadlines, leases, disconnect | C4-09, -12, -13, -28; B1-27; D1-13 | d |
| M3.7 | Summaries and the audited policy config | C4-14, -15; C1-24; B1-25; B2-05, -35 | d |
| M3.8 | Answer evaluation tooling | D3-11, -16, -18, -19, -23, -30 | d |
| M3.9 | Answer evaluation run (pilot, sitting 2, R1–R3, prompt v2, recordings) | D3-13; C2-28; C4-27 | ag (H6, H7) ⊕ M3.8 |
| M4a.1 | Monitors API, lifecycle, dry run, limits | C5-04, -05, -07, -08, -16; B1-30 | d |
| M4a.2 | Sweep, match rule, polling | C5-01–03, -06, -15, -17; C1-25; A3-18; B1-31 | d |
| M4a.3 | SSRF-guarded client | C5-13, -14 | d ⊕ M4a.4 |
| M4a.4 | Outbox, signing, retries, suspension | C5-09–12; A3-19; B1-32 | d |
| M4a.5 | MCP transport, auth, catalog, errors, limits | C5-19–24, -27, -29; B1-38, -40, -42; A3-22 | d ⊕ M4a.6 |
| M4a.6 | MCP rendering, `ask_news`, resources, footprint | C5-25, -26, -28, -31; B1-39, -41 | d |
| M4b.1 | GitHub sign-in, sign-up gates | C6-01–05; B2-28, -44 | d |
| M4b.2 | Sessions, CSRF, key and account pages, deletion, export | C6-06–08, -11, -24, -33; B2-29; A3-23 | d |
| M4b.3 | Docs, coverage page, changelog, notices | C6-25, -26, -29, -30; A1-09; B2-43 | d ⊕ M4b.4 |
| M4b.4 | Legal pages, intake, verification, leak report, operator commands | C6-13, -14, -27, -28, -31; B2-21, -22, -24, -25, -36, -39, -40 | d |
| M4b.5 | Outlet candidate ledger and report | C3-06; A2-08 | sk (Q-51) |
| M4c.1 | IaC; evaluation bucket | D1-01, -02, -05, -06, -17, -18, -21, -25; D2-06 | d |
| M4c.2 | Budget capper | D1-03 | d ⊕ M4c.1 |
| M4c.3 | VM bootstrap, secrets, health, logs, alerts | D1-08, -15, -24, -26–29; C1-29; C4-25; C6-32; B1-45; D2-08; E1-14 | d |
| M4c.4 | Release path, Caddy, edge probe, workflows | D1-07, -10–12, -14, -16, -19; C1-30; C6-34 | d |
| M4c.5 | Journal, restore gate, user-state dump, snapshots, drill mode | C1-17–19; D1-21–23; B2-32; A3-27 | d |
| M4c.6 | Runbooks, launch checklist, reconciliations | D1-30–33; D2-09, -11–13; B2-23; C4-22, -29; E1-19 | d ⊕ M4c.4 |
| M4c.7 | Launch readiness run on the VM | C3-18, -19; C2-23, -26; D3-17, -25, -29; C5-06, -30 | ag (H8–H15) |
| M4c.8 | First-month measurement fold | D2-07; D3-27; E1-22 | sk (GATE-G3) |

**Count:**
- **`balanced`:** 47 runnable seams plus 2 skeletons.
- **`coarse`:** the 12 ⊕ merges give about **35**.
- **The chain:** 47 + 2 + 3 gates + 17 HUMAN markers + 9 tail rows ≈ **78 rows**.

**T7 holds in part:**
- 35 tickets at `coarse`; 47 at `balanced`.
- Only M4c needs cloud credentials.
- M1.9 and M3.9 need the operator's vendor keys and time.

**Alternatives rejected:** *20–35 at `balanced`:* about 12 ids a ticket would overflow the Ask, MCP and pipeline
seams.
**Why:** F1, F7.

### D15 — Graduation map: performance, capacity and cost triggers

Leaving one VM is an operator ruling under K7 ⚑. Every trigger's metric is already a requirement (REQ-E1-14), and RB-8
carries the ladder (REQ-D2-09).

| Component | Trigger | Metric | Move | Owner and cost |
|---|---|---|---|---|
| Dense leg | VM p95 > 350 ms, or corpus > 1.5 M | REQ-C2-23, REQ-D3-25 | HNSW on `halfvec(512)` for requests with ≥ 150 k eligible rows (REQ-C2-26). Embedding partitions return with it (§5 item 2). | C2; about 1.3 GB hot |
| Lexical leg | VM p95 > 400 ms, or BM25 gap ≥ 0.03 | REQ-D3-25, -15 | spike `pg_textsearch` | C2; $0 |
| Rescoring | ρ < 0.97 | REQ-C2-09, REQ-D3-14 | C up to 1,000, then HNSW | C2 |
| Hot set | ≥ 3.5 GB (ticket); ≥ 4.0 GB (alert) | REQ-D2-08, REQ-C1-29 | 13_D2 D3: confirm, C2's levers (to about 2.15 M), then e2-highmem-2 ($65.99 on demand, $41.57 with CUD; 12_D1 F6) | operator (Q-43) |
| Disk | ≥ 70% | REQ-C1-29 | resize online (RB-8) | operator |
| CPU | sustained > 70% | REQ-D1-27 | t2d-standard-2 ($61.68; 12_D1 F6) | operator |
| Rerank spend | refused on > 10% of eligible pages for a month | REQ-C2-16 | rebalance `voyage_month` against `llm_month` (13_D2 D5) | operator |
| LLM budget | exhausted on > 5 days a month | REQ-C4-25 | weigh a higher cap against K6 | operator |
| Ask latency | p99 > 80 s | REQ-C4-25 | lower the deadline (12_D1 D8) | C4 |
| Refusals | `model_declined` > 0.5% | REQ-C4-25 | refusal fallback (Q-52) | operator |
| Monitors | lag > 15 min, or a window > 30 s | REQ-C5-17 | smaller windows, then step 1 below | C5 |
| **Past one VM, step 1** | API p95 over budget during ingest, embedding or sweeps, after the CPU step | REQ-D3-25, REQ-D1-27 | `worker` moves to a second VM: e2-medium $24.46 to e2-standard-2 $48.92 on demand (12_D1 F6) | **operator (K7, K6)** |
| **Past one VM, step 2** | hot set beyond the largest VM the cap affords (the worksheet re-derives it), or an availability target | REQ-D2-08 | Postgres on its own VM, or a standby | **operator**, with a new cap |
| **Past one VM, step 3** | the index must leave Postgres (03_A3 F13) | — | the Episteme merge | Episteme |

### D16 — How the Episteme adapter switches on (settles the fold item)

| Id | Prerequisite (owned by Episteme) | At `7f69402d` (F5) |
|---|---|---|
| E-1 | A corpus-wide Document change scope | absent; per-Source scopes work |
| E-2 | A non-public service-to-service read of a version's fields and body text | absent |
| E-3 | An entitlement for this service's principal (a denied scope returns an empty page) | to add |
| E-4 | Source ids mapped into `outlets.episteme_source_id` | to add |
| E-5 (new) | E-2's published contract, with a recorded feed page and version read as a contract fixture (06_C1 D16) | absent |
| E-6, E-7 | GitHub identity in Episteme; `esk_` keys imported without re-issue (11_C6 D14) | merge only |

**Sequence** (a later round, `decompose-spec mode=extend`):
1. E-2 and E-5 land. The flag stays refused until the configuration records E-2's contract version and E-5's fixture
   hash (REQ-E1-15).
2. Build adapter 2 against the fixture: entry at P1, Episteme's id kept, the most restrictive rights of both sources
   applied (08_C3 D14, REQ-B2-41).
3. Shadow run for at least 7 days, with documents `pending` and not listable. The report covers `url_key` overlap and
   aliases, rights parity, the teaser-only share, and volume against the worksheet.
4. Re-run the worksheet with Episteme's volume. D15's hot-set row comes first.
5. Build S2 and re-draw the golden set (14_D3 D14).
6. The operator rules: join or replace (K3 allows either).
7. Flip `listable`; update the coverage page and docs; post a changelog notice. Q-42 still holds: Episteme fetches,
   this service does not.

### D17 — OAuth for MCP, the blurb flag and other switches

| Switch | Today | Trigger | Move |
|---|---|---|---|
| **OAuth 2.1 for MCP** (Q-36) | The `esk_` Bearer key. `/.well-known/oauth-protected-resource` answers 404 (REQ-C5-22). | A target host that can only use OAuth (REQ-C5-30's probe, or a report), or the merge | **Standalone:** a resource server per Episteme's convention (RFC 9728 metadata, RFC 8707 audience, PKCE S256; 03_A3 F25), with an authorization server backed by 11_C6's GitHub identity, a consent page, and tokens mapped to `account_id` under the same admission order. About 2–3 tickets (04_B1 open question 3). **At the merge:** Episteme's authorization server. |
| **Publisher blurb** (Q-22, Q-40) | Built and guarded, **off**. Both states are tested from M1 (REQ-B2-06, REQ-B1-16). | **Only a later operator ruling**, recorded in §Q or an ADR | Run a blurb-overlap report on the live corpus (05_B2 open question 8). Then make the audited `es-admin` change (REQ-B2-05). The canary's `DESC` row allows the blurb, the privacy and terms text change (11_C6 D11), and a changelog notice goes out. No API version change. |
| Refusal fallback | built, off | `model_declined` > 0.5% (Q-52) | configuration (REQ-C4-26) |
| Phase B quotas | phase A | the committed-use discount (H16, Q-54) | one configuration change (REQ-D2-13) |
| Verbatim display | ceiling 0 | never under K4 | — |

---

## 4. Fold items and routed items settled

| Item | Settlement |
|---|---|
| Fold: the Episteme adapter's missing text read | E-2 verified absent (F5); E-1 to E-7 with owners, and the sequence (D16) |
| 06_C1 open question 3; REQ-C1-21 | D16; REQ-E1-15 |
| 06_C1 open question 6 (3.14 wheels) | All present (F3); no fallback needed |
| 07_C2 REQ-C2-26 | D15 |
| 08_C3 open question 6 ("M0 deploy") | No early deploy; VM measurements at M4c (D3) |
| 10_C5 open question 1 (θ) | Calibrated in M4c.7, before GATE-G3; until then semantic monitors are refused |
| 11_C6 open question 7; REQ-C6-33 | E-6 and E-7 (D16) |
| 12_D1: runbook placement | `ops/runbook/`, `ops/launch-checklist.md` (D4) |
| 13_D2 open question 7; REQ-D2-09 | D10; D15's hot-set row |
| 14_D3 open questions 4 and 5 | D6 (with open question 1); D3 (the build machine; the evaluation bucket at M4c.1) |

## 5. Contradictions between wave-2 notes (for O1)

Items 1–5 block M0 (F2).

| # | Notes | Contradiction | E1's recommendation |
|---|---|---|---|
| 1 | 06_C1 · 07_C2 (10_C5 open question 4) | Document key: `document_id uuid` against `doc_id bigint` | `uuid` throughout. One restore-stable id; about 8 B more a row in two narrow tables. |
| 2 | 06_C1 · 07_C2 | Embeddings: weekly partitions dropped whole (REQ-C1-12) against an unpartitioned `doc_embeddings` purged by cascade | 07_C2's table. 06_C1 F5's reason, HNSW vacuum cost, needs an ANN index, which launch does not have. Partitions return with REQ-C2-26. |
| 3 | 06_C1 · 07_C2 | `embedding_spaces` defined twice, with different columns. Applying both fails (F2). | 06_C1's definition, with 07_C2's template string as `input_template_version` |
| 4 | 06_C1 · 07_C2 | Read predicate: REQ-C1-08 (the `listable_documents` view only) against REQ-C2-10 and -11 (a `listable` flag on the retrieval tables) | The flag is the retrieval predicate. REQ-C1-08's lint names the allowed relations. Hydration re-checks through the view. |
| 5 | 06_C1 · 07_C2 | Extensions: REQ-C1-02 includes `pg_stat_statements`; REQ-C2-01 allows only `plpgsql` and `vector` | Keep `pg_stat_statements`; amend REQ-C2-01's acceptance |
| 6 | 12_D1 · 11_C6 | `es-app-keys` holds a session-signing key that RB-6 rotates (12_D1 D9), against server-side sessions with `cookie_key`, `ip_key` and `identity_key` (11_C6) | Fold 11_C6's delta into D9 and RB-6 |
| 7 | 14_D3 · 12_D1 | R6's streamed Asks and the latency bench run from the VM with an evaluation key (14_D3 D12, D13). 12_D1 D9 provides no such secret. | Run them before opening, through the product path with the product key, and ledger about $1.2 in evaluation. Or use a key file in tmpfs for that session only. |
| 8 | 12_D1 · 14_D3 | 12_D1's prerequisites omit the judge key, the evaluation key and the labelling sittings | Added as H4–H7 |
| 9 | 14_D3 · 08_C3 · 12_D1 | The first VM: a spot VM at M1, an "M0 deploy", and the first deploy at M4 | Settled by D3 |
| 10 | 09_C4 · 13_D2 | Quotas: 3 and 10 against 2 and 4 | 13_D2 governs, since 09_C4 deferred to it; the operator's choice is Q-55 |
| 11 | 06_C1 · 12_D1 | One `api` service (REQ-C1-01) against two colours (12_D1 D10) | Settled by 12_D1; O1 amends REQ-C1-01 |

---

## Open questions

1. **(operator)** **Retention of test and evaluation copies.** Read B2 D11's 97-day bound per materialised copy (D6),
   rather than per document from its window date? Article text is still never committed or backed up. The working
   default is yes. The strict reading forces an S2 rebuild and about 5 labelling hours every quarter.
2. **(operator)** Approve the three build gates and their pre-registered thresholds (D12) at ratification. They pause the
   chain after M1, M3 and M4c.
3. **(operator)** **CI minutes.** The busiest build month needs about 2,100 Actions minutes, against about 2,000
   included. Set a spending limit of about $10 a month for the build months (H2)? The alternative is weekly instead of
   nightly jobs.
4. **(operator)** **The Episteme adapter.** Who at Episteme owns E-1 to E-5, and when? At switch-on, join CC-NEWS first
   and rule on replacing it after the shadow run (recommended), or replace it at once (D16)?
5. O1: reconcile §5 items 1–5 into migration 0001 before M0, and apply items 6, 7 and 11.
6. O1: carry D2's stage changes and the M4 sub-milestones into the requirement index.
7. O1: decide the key format (11_C6 open question 4) before M1.2 mints the first key.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-E1-01 | MUST | spec | The ladder is D1's: M0 to M4, with M4 cut into a, b and c; each stage has D1's entry and exit criteria. Every id has one stage under D1 and D2, or `spec` or `void`. | A script over the requirement index finds no unstaged id and none of D2's conflicts. |
| REQ-E1-02 | MUST | M0 | Layout per D4: one Python 3.14 project with a hash-locked lock file. The image excludes `eval/`, `tests/` and `ops/infra/`. | A layout test; an image content test; `uv lock --check` in CI. |
| REQ-E1-03 | MUST | M0 | Tests make no network call. A socket guard admits only loopback. Network tests are marked, and only D10's jobs run them. | An external socket in a test fails; a marker audit passes. |
| REQ-E1-04 | MUST | M0 | Database tests run on the production `db` digest. Each test gets a clone of a session template, rebuilt when the migration checksum changes. | The fixture clones and drops per test; two committing tests pass in either order; CI logs the digest. |
| REQ-E1-05 | MUST | M0 | Fixtures per D6. No third-party text in git. Synthetic WARC fixtures come from a committed generator over reserved domains. Locator copies are deleted within 97 days. | A scan of `tests/` and `eval/` finds no WARC payload outside the generator's manifest; the cache refuses entries older than 97 days. |
| REQ-E1-06 | MUST | M0 | D7's fakes record their inputs. FakeVoyage has projection and strict replay modes. Real clients cannot be built in tests. | Building a real client in a test fails; a replay miss fails `unrecorded-call`. |
| REQ-E1-07 | MUST | M1 | Contract tests per D8. | A deleted operation, an undeclared field, a retyped field, or a field without a verbatim class each fails CI. |
| REQ-E1-08 | MUST | M1 | One canary suite (D9) covers every registry entry, tool, webhook event, console route and log sink. It runs at each stage exit. | The stage-exit report shows full coverage, and every canary only in its allowed stores. |
| REQ-E1-09 | MUST | M0 | CI per D10. | The workflow files; a median `test` run ≤ 8 min over 10 runs; docs-only changes skip `test`. |
| REQ-E1-10 | SHOULD | M0 | A monthly minutes report. Above 1,800 minutes, nightly jobs become weekly. | The report job and a threshold test. |
| REQ-E1-11 | MUST | spec | H1–H17 (D11) are marker files naming the tickets they block. H1 falls before 2027-01-07. | The validator exits 0; the manifest lists them. |
| REQ-E1-12 | MUST | spec | GATE-G1 to G3 carry D12's thresholds verbatim, fixed before the gated work. | The gate files quote D12. |
| REQ-E1-13 | MUST | spec | `docs/decomposition-prompt.md` carries D13's invocation, the id pattern, I-1 to I-16 and the out-of-scope list. | O4 reviews the file. |
| REQ-E1-14 | MUST | M4 | Every D15 trigger has its metric emitted, and an alert or report configured, before GATE-G3. | GATE-G3's readout lists each trigger's current value. |
| REQ-E1-15 | MUST | M0 | `sources.episteme.enabled` is refused without E-2's contract version and E-5's fixture hash (extends REQ-C1-21). | A configuration test. |
| REQ-E1-16 | MUST | spec | The Episteme switch-on follows D16's seven steps. | The later round's tickets and shadow report follow them. |
| REQ-E1-17 | MUST | M1 | The blurb flag is tested in both states from M1. Only the audited admin command writes it, and only after a recorded operator ruling. | A lint finds no other writer; tests run with the flag on and off. |
| REQ-E1-18 | MUST | M0 | One M0 ticket owns migration 0001, reconciled by O1 from 06_C1 Appendix A, 07_C2 §5 and the deltas in 08_C3, 09_C4, 10_C5 and 11_C6. Later migrations are additive. | 0001 applies on the pinned image (the composite fails today, F2); later migrations pass the lint. |
| REQ-E1-19 | MUST | M4 | Runbooks are at `ops/runbook/RB-01…RB-12.md`. The launch checklist at `ops/launch-checklist.md` maps HP-1 to HP-14 and H1 to H17. | REQ-D1-31's documentation test; a checklist test. |
| REQ-E1-20 | SHOULD | M1 | S1 and evaluation run on the build machine with local keys. No workflow before M4c uses a cloud credential. | `eval/README`; a workflow lint. |
| REQ-E1-21 | MUST | M0 | Only `es.clock` reads the wall clock. | A lint rejects `datetime.now`, `time.time` and their kin elsewhere in `es/`. |
| REQ-E1-22 | MUST | M4 | A skeleton ticket after GATE-G3 runs REQ-D2-07 and REQ-D3-27 within 30 days of opening. | The manifest row and its readout. |

## Register deltas

- **Glossary:**
  - *build gate* (GATE-G1 to G3, not the research gates G0–G2);
  - *seam*;
  - *M4a/b/c*;
  - *synthetic WARC fixture*;
  - *locator fixture*;
  - *transient copy*;
  - *test registry*;
  - *projection* and *replay* modes;
  - *K4 canary suite*;
  - *template clone*;
  - *E-5*.
- **Sources:**
  - agent-skills `decompose-spec`, `orchestrate-build`, `build-memory` templates and `synthesize-spec` ratify;
  - Episteme-r2 at `7f69402d`: `V1Endpoints.scala`, `ci.yml`, `fetch_benchmark.sh`, `gate.json`;
  - PyPI metadata via uv;
  - Docker Hub `pgvector/pgvector:0.8.7-pg18-trixie`.
- **Risks:**

| Id | Risk | Mitigation |
|---|---|---|
| R-E1-1 | Migration 0001 is blocked on §5 items 1–5 | O1 reconciles first |
| R-E1-2 | Labelling sittings and vendor keys gate M1 and M3 | HUMAN rows; deferral rule |
| R-E1-3 | CI minutes overrun in the busiest month | minutes report; open question 3 |
| R-E1-4 | VM latency is known only at M4c | GATE-G3's graduation path; the CI plan proxy (REQ-D3-24) |
| R-E1-5 | `episteme.live` lapses on 2027-01-07 | H1 first |
| R-E1-6 | T6 waits on E-2 and E-5 | D16; open question 4 |

## Appendix — Method

- **Census:**
  - A standard-library script read every note's requirement section in its three forms:
    - table rows;
    - B1's `**REQ-B1-nn (LEVEL, stage)**`;
    - A1's `**REQ-A1-nn** (LEVEL, stage)`.
  - It kept only ids the emitting note owns, applied D2 and the M4 split, and printed D1's ranges (2026-12-01T21:26Z).
- **Schema and isolation:**
  - The SQL blocks of 06_C1 Appendix A and 07_C2 §5 were extracted unchanged. The first apply failed on
    `embedding_spaces`.
  - For the timed run, 07_C2's `embedding_spaces` was removed and its `bigint` keys became `uuid`.
  - It was applied with psycopg 3.3.9 to the pgvector container.
  - Measured: 20 clones per strategy, their drops, 10 truncations, and 200 savepoint round trips, under two
    configurations.
  - The container and image were removed afterwards.
- **Wheels:**
  - `uv pip compile --python-version 3.14 --only-binary :all:` was run for two platforms and four sets plus their union.
  - The product set was also compiled for 3.13.
  - The product and dev sets were installed into 3.14.10 and imported with `-I`.
- **Reads:**
  - Notes 06–14 and `capacity/output.md`: summaries, decisions, open questions and requirements.
  - 04_B1 §5, §13 and its requirements; 05_B2 D11, its operating defaults and requirements.
  - 03_A3 F13, F20, F25, F27, F28 and its requirements; 01_A1's requirements.
  - The ledger, with Q-43 to Q-56 as registered at 2026-12-01T21:27:40Z.
- **Paid calls:** none ($0).
