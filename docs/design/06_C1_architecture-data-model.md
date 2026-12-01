# 06_C1 — Single-VM architecture and data model

**Stream:** C
**Ledger rows covered:** C1
**Researched:** 2026-12-01
**Author:** row worker (C1)
**Depends on notes:** 01_A1, 02_A2, 03_A3, 04_B1, 05_B2
**Confidence overall:** high on the schema, the snapshot rule and the measured sizes: the DDL in Appendix A was applied
to PostgreSQL 18.7 and loaded with 15,643 articles re-extracted from A1's sample. Medium on the RAM budget: it combines
measured row sizes with assumed process footprints. Build and vacuum times come from a laptop, so only their ratios
carry over to the VM.

## Summary

One e2-standard-2 runs five Docker Compose services:

| Service | What it is |
|---|---|
| `db` | PostgreSQL 18 with pgvector |
| `migrate` | a one-shot that applies migrations and then runs the restore gate |
| `api` | FastAPI on uvicorn |
| `worker` | one asyncio process draining a Postgres job queue |
| `proxy` | Caddy, terminating TLS behind Cloudflare |

Postgres holds everything: documents, texts, the lexical slot, vectors, accounts, keys, usage, budgets, monitors and
the queue.

| Topic | Decision |
|---|---|
| Layout (D1) | Docker Compose; one app image for `api`, `worker` and `migrate`; images pinned by digest |
| Database (D2) | PostgreSQL 18.7, pgvector 0.8.7, pg_stat_statements; C2 may add one lexical extension |
| Python (D3) | 3.14 · FastAPI, uvicorn and Pydantic v2 · psycopg 3 with raw SQL, no ORM · SQL migrations · an in-repo Postgres queue |
| TLS (D4) | Caddy with a Cloudflare origin certificate; the origin accepts only Cloudflare |
| Ids (D5) | restore-stable UUIDv7: the time of the first capture, plus random bits from SHA-256 of the identity key |
| Snapshot (D6) | a commit-ordered ingest clock; one `REPEATABLE READ READ ONLY` transaction per retrieval, with no external call inside; hydration re-checks removals |
| Visibility (D7) | `pending → live → removed`; two views, `listable_documents` and `llm_eligible_documents`, are the only read predicates |
| Embeddings (D8) | weekly partitions; retention drops whole partitions, because HNSW vacuum is 30–50× dearer per row than GIN (F5) |
| Body (D9) | `text` in a side table, TOAST pglz: 3,299 B/row (lz4 3,522; app-side zstd with a dictionary 2,055) |
| C2's slots (D10) | `documents.lex` (default `tsvector` + GIN) and `embeddings.embedding` (default `halfvec`, binary-code HNSW, exact rescoring) |
| Queue (D11) | natural-key jobs; `SKIP LOCKED` claim with a lease; every committing step re-checks the claim's generation |
| Money (D12) | Claude: reserve before spending, all-or-nothing across budget rows. Voyage: check, then commit |
| Removals (D13) | append-only `suppressions`, applied in the same transaction to flags on `documents`; purged within 24 h |
| Retention (D14) | excluded from reads at exactly 90 days; deleted by window week, at most 97 days |
| Backup (D15) | disk snapshots kept 14 days; an `ops_journal` of user-state row images mirrored to Cloud Storage; a restore gate on every start |
| Adapter (D16) | `DocumentSource.discover/read` yields `Observation` or `Tombstone`; Episteme must add a service-to-service text read |

**Key numbers (measured on US-outlet articles).**
- **The metadata row** is 716 B of tuple data, about 800 B on disk, and **1,045 B with its indexes**: A1's assumed
  600 B was low by about 1.7×.
- **Other per-document costs:**

  | Body | Stored `tsvector` | GIN | `halfvec(1024)`, TOASTed | HNSW on `halfvec` | HNSW on binary codes |
  |---|---|---|---|---|---|
  | 3,299 B | 3,824 B | 490–1,368 B | 2,860 B | 2,731 B | 435 B |

- **The hot set** (metadata, indexes, GIN and the ANN index) is **2.3 GB at 1.0 M documents**, which fits. At
  **3.0 M it is 6.8 GB**, which does not fit the roughly 4 GB of usable cache. T1 holds up to about 1.75 M documents;
  beyond that, C2 shrinks the representation or the VM grows.
- **Disk:** about 20 GB at 1.0 M and 51 GB at 3.0 M. Start with a 50 GB data disk and grow it online.

No paid API calls ($0). No Voyage call (Q-41): the vectors were synthetic.

## Inputs and method

- **Notes read:** 01_A1 (F4, F7–F11, requirements), 02_A2 (F4, F6–F8, rules, requirements), 03_A3 (F2–F9,
  F12–F17, F20–F25, F27), 04_B1 (D1–D16, §4–§9, §12–§13), 05_B2 (D4–D7, D9–D11, the policy table, requirements),
  the ledger's §Q and wave-1 fold, and the seed outlet CSV.
- **Episteme-r2 read at `e1a536ed`:**
  - `src/main/scala/com/episteme/change/`: ChangeFeed, ChangeSeq, ChangeRecord and SourceChange in full, and the
    heads of the rest;
  - `pipeline/version/DocumentChange.scala`;
  - `domain/canonical/CorpusDocument.scala`;
  - `pipeline/jobs/RightsFanOut.scala`;
  - `api/v1/V1ChangesService.scala`;
  - the `body_ref` reads in `pipeline/runtime/ProcessorStages.scala` and `pipeline/version/VersionStage.scala`.
- **Measurements:** on a local `pgvector/pgvector:0.8.7-pg18-trixie` container (PostgreSQL 18.7, aarch64), in a
  scratch directory outside the repository, 2026-12-01T18:28Z–18:56Z.
  - **Articles.** 15,872 English articles of at least 100 words were re-extracted with trafilatura 2.4.0 under
    Python 3.14.10, at the WARC offsets A1 recorded in its four sample files; 15,643 loaded after URL dedup. Of
    these, **2,047 are US-outlet articles** (A1-labelled US and matched to A2's registry). The article text stayed
    in scratch.
  - **Synthetic data.** Vectors are 100,000 random 1,024-dimension `halfvec`s; operational rows are synthetic too.
  - **Cost.** $0. The container was removed afterwards.

## Findings

### F1 — The metadata row is about 1 KB with its indexes, not 600 B

**Claim:** A US document's `documents` row (without the lexical slot) averages 716 B of tuple data and about 800 B on
disk, and its btree indexes add 245 B.
**Status:** VERIFIED (measured)
**Evidence:**
- **Tuple and heap.** `avg(pg_column_size(row))` is 716 B over 2,047 US rows; heap ÷ rows is 804 B.
- **Largest fields (mean):** `url` 111 B, `url_key` 103, `publisher_description` (≤ 300 characters) 144, `title` 80,
  `authors` 39.
- **Indexes per row:**

  | Primary key | `url_key_hash` (16 B) | `(outlet_id, published_at)` | `ingest_seq` | `published_at` | `window_expires_at` | Four simhash blocks |
  |---|---|---|---|---|---|---|
  | 43 B | 42 B | 38 B | 24 B | 22 B | 22 B | 51 B |

- **Why a hash index.** A text unique index on `url_key` would cost 182 B per row.

**Retrieved:** 2026-12-01T18:37Z
**Implication for the spec:** D2 carries **1,045 B per document** (measured) for metadata and its indexes.

### F2 — pglz beats lz4 on article text; app-side zstd with a dictionary saves a further 38%

**Claim:** Over 1,949 US full-text bodies (mean 4,779 B raw), the cost per row, including heap, TOAST and primary key, is:

| pglz | lz4 | zstd-3 with a 112 KB dictionary (`bytea`, external storage) |
|---|---|---|
| 3,299 B | 3,522 B | 2,055 B |

**Status:** VERIFIED (measured)
**Evidence:**
- **Stored datum (mean):** pglz 2,820 B, lz4 3,012 B, zstd with the dictionary 1,702 B.
- **Small bodies.** 542 rows fell under the 2 KB TOAST threshold and stayed uncompressed.
- **Other codecs (app-side, mean):** gzip-6 1,956 B; zstd-3 2,007 B; zstd-9 with the dictionary 1,575 B.
- **Speed and tooling.** Compressing with the dictionary took 0.15 ms per document and decompressing 0.01 ms. Python
  3.14's standard `compression.zstd` trained the dictionary in 0.8 s on 6,000 non-US articles.

**Retrieved:** 2026-12-01T18:41Z
**Implication for the spec:** Keep `text` with pglz (D9). zstd would save about 1.2 GB per million documents on a cold
table, but neither Postgres nor a BM25 extension could then read the body.

### F3 — The default lexical slot costs more than the body

**Claim:** A stored `tsvector` (title weighted A, body weighted B, English configuration) averages 3,824 B on US
articles. Its GIN index costs 490–1,368 B per row.
**Status:** VERIFIED (measured; the GIN range is derived)
**Evidence:**
- **GIN.** 1,368 B per row at 15,643 distinct rows. 490 B per row at 156,430 rows, made by replicating each row ten
  times, which understates vocabulary growth.
- **`strip()`** cuts the stored value to 1,942 B (all English rows), but not the GIN index (506 B per row).

**Retrieved:** 2026-12-01T18:44Z
**Implication for the spec:** C2 owns this slot (D10). The budget carries 4,520 B for the stored column with TOAST
overhead, plus 800 B for GIN. Dropping the stored column saves about 4.5 GB per million documents.

### F4 — A 1,024-dimension halfvec is TOASTed; binary-code HNSW is about 6× smaller

**Claim:** `halfvec(1024)` is 2,052 B with external storage, so it moves out of line and costs 2,860 B per row. HNSW
(m 16, ef_construction 64) costs 2,731 B per row over `halfvec(1024)` and 435 B over
`binary_quantize(…)::bit(1024)`.
**Status:** VERIFIED (measured on random vectors; laptop timings)
**Evidence:**
- **Storage.** 100,000 rows: `attstorage = e`, 6.0 MB of heap and 278 MB of TOAST.
- **Builds (2 processes):** 3 min 34 s for the `halfvec` HNSW; 37 s for the binary one.
- **pgvector's README** (https://github.com/pgvector/pgvector) documents:
  - expression plus partial indexes for mixed dimensions;
  - `binary_quantize` indexes, with "Re-rank by the original vectors";
  - `halfvec` indexing;
  - iterative index scans for filters.

**Retrieved:** 2026-12-01T18:50Z (measurements); 2026-12-01T18:55Z (README)
**Implication for the spec:** C2 picks the representation. The budget's default is a `halfvec` rescoring copy plus a
binary HNSW, at 3,335 B per row.

### F5 — HNSW vacuum makes row-by-row retention expensive; GIN and btree are cheap

**Claim:** After deleting 1.1% of rows, `VACUUM` took:

| Index | Rows | Time |
|---|---|---|
| HNSW | 100,000 | 2 min 00 s – 2 min 45 s |
| GIN | 156,430 | 4.5 s |
| three btrees | 156,430 | 0.1 s |

**Status:** VERIFIED (measured, laptop)
**Evidence:**
- **Runs.** Two HNSW runs deleted 1,098 and 1,112 rows; the GIN and btree tables got the same 1.1% deletion.
- **pgvector's README:** "Vacuuming can take a while for HNSW indexes."

**Retrieved:** 2026-12-01T18:51Z
**Implication for the spec:** A daily 1.1% delete at 1 M vectors would cost about 20–30 laptop-minutes of vacuum, so
retention drops whole partitions (D8).

### F6 — Operational tables are small per row

**Claim:** Measured total bytes per row (heap plus indexes):

| Table | B/row | Table | B/row |
|---|---|---|---|
| `usage_events` | 263 | `monitor_matches` | 243 |
| `quota_counters` | 130 | `spend_calls` (8 document ids) | 521 |
| `search_sets` (100 ids) | 2,138 | `summaries` (85 words) | 659 |
| `jobs` | 329 | `api_keys` | 516 |
| `monitors` (1,024-dimension query vector) | 3,252 | `outlets` | 707 |
| `dedup_sketches` (16 bands, GIN) | 1,070 | four simhash expression indexes | 51 per document |
| per-key dedup rows (rejected) | 152 per key, 3,040 per document | — | — |

**Status:** VERIFIED (measured, synthetic rows)
**Evidence:** `pg_total_relation_size` ÷ rows after `VACUUM ANALYZE`.
**Retrieved:** 2026-12-01T18:47Z
**Implication for the spec:** Operational state stays under 0.5 GB at free-tier traffic. Dedup uses one sketch row per
document (D17).

### F7 — Python processes are about 90–170 MiB after imports

**Claim:** Peak RSS after imports, under Python 3.14.10 on macOS arm64 (Linux is similar):

| Stack | RSS |
|---|---|
| FastAPI, uvicorn, psycopg, pydantic, numpy, pgvector | 88 MiB |
| the same, plus the `anthropic` and `voyageai` SDKs | 170 MiB |
| the worker stack (warcio, trafilatura, lxml, both SDKs) | 154 MiB |

**Status:** VERIFIED (measured)
**Evidence:** `resource.getrusage` after importing fastapi 0.165.0, anthropic 2.16.0 and voyageai 0.6.0. The Voyage
SDK accounts for most of the 82 MiB gap.
**Retrieved:** 2026-12-01T18:52Z
**Implication for the spec:** The budget allows 250 MiB per API process and 700 MiB for the worker. C2 and C4 may call
Voyage over plain HTTP.

### F8 — PostgreSQL 18.7 and 19.0 both ship with pgvector 0.8.7

**Claim:** Docker Hub lists postgres 19.0, 18.7 and 17.12, updated 2026-11-24 to 26, and pgvector images
`0.8.7-pg19` (pushed 2026-11-20) and `0.8.7-pg18` (2026-11-12). 18.7 provides `uuidv7()`, `io_method = worker` and
lz4 TOAST.
**Status:** VERIFIED
**Evidence:** `https://hub.docker.com/v2/repositories/library/postgres/tags` and `…/pgvector/pgvector/tags`; in the
container, `version()`, `uuidv7()`, `SHOW io_method` and a `COMPRESSION lz4` column.
**Retrieved:** 2026-12-01T18:28Z
**Implication for the spec:** Use 18 (D2). 19.0 is days old.

### F9 — Episteme's feed carries references only, fans Document changes out to their Source, and keeps bodies in object storage

**Claim:** Each entry is `(change_seq, object_type, subject_logical_id, version, change_class, materiality,
scope_refs)` and carries no content. A Document change reaches the Document's own scope and its `source_id` scope.
Only `publisher` and `rights` versions emit. Bodies are read through `body_ref` from Cloud Storage.
**Status:** VERIFIED (read)
**Evidence:**
- **`change/ChangeFeed.scala`:**
  - `readScope(scope, since, limit, materialityMin, entitlement)` returns `ChangeFeedPage(events, nextSince,
    truncated)`;
  - an unauthorised scope yields an empty page;
  - one gapless global counter;
  - delivery is at least once.
- **`pipeline/version/DocumentChange.scala`:** `scopeRefs = field("source_id") + subject`, and
  `Emitting = Set(Publisher, Rights)`.
- **`CorpusDocument.scala`** has `urlKey`, `urlCanonVersion`, `sourceId`, `headline`, `dek`, `bylines`, `bodyRef`,
  `bodySha256`, `simhash64`, `access`, `rights`, `lineage` and `tombstone`.
- **Body reads.** `ProcessorStages.scala` reads bodies with `bodyRef.traverse(bodies.read)`; `VersionStage.scala`
  calls this "the fan-out's GCS leg".
- **Tombstones.** `RightsFanOut.scala` writes them as `rights` versions.

**Retrieved:** 2026-12-01T18:20Z–18:55Z
**Implication for the spec:** Per-Source scopes already deliver every Document change, so an all-documents scope is a
convenience. The real gap is a service-to-service read of a version's fields and body (D16, E-2).

### F10 — Field coverage that other rows need

**Claim:** Over 2,757 re-extracted US articles:

| Field | Coverage |
|---|---|
| Declared description | 94.9% (mean 161 B) |
| **Section** | **57.8%** |
| Author | 90.9% |
| Canonical URL differs from the fetched URL | 9.5% |
| `max-snippet` | 22.2% (almost all `-1`) |
| `nosnippet` | 0% |
| JSON-LD `isAccessibleForFree: false` | 4.0% |

**Status:** VERIFIED (measured)
**Evidence:** head meta, JSON-LD and trafilatura fields counted over the re-extraction.
**Retrieved:** 2026-12-01T18:31Z
**Implication for the spec:** C2's sections filter clears the 50% bar. `blurb_max_chars` stores the snippet directive.

### F11 — The concurrency primitives behave as designed

**Claim:** Three primitives were tested:
- **The clock.** A row-locked clock hands out sequence numbers in commit order.
- **The fence.** A fenced update with a stale generation touches 0 rows.
- **The reservation.** A multi-row budget reservation can partly succeed, so the caller must roll back on a short
  count.

**Status:** VERIFIED (measured)
**Evidence:**
- **Clock.** Session A held `UPDATE ingest_clock … RETURNING` (1005) for 2 s; session B waited 1.5 s and got 1008.
- **Fence.** A claim returned generation 1. Fencing with generation 1 updated 1 row; with generation 0, 0 rows.
- **Reservation.** A second $0.95 reservation against three budgets updated only 2 rows, because the daily $1 cap was
  full.

**Retrieved:** 2026-12-01T18:53Z
**Implication for the spec:** The exact patterns are in D6, D11 and D12.

### F12 — The proxy and the backup method are documented to behave as needed

**Claim:**
- **Caddy** flushes `text/event-stream` immediately on its own, and its `flush_interval -1` mode stops cancelling the
  upstream request on a client disconnect.
- **PostgreSQL** documents frozen-volume snapshots as a valid backup, provided WAL is captured with the data.

**Status:** VERIFIED (read)
**Evidence:**
- **Caddy** (https://caddyserver.com/docs/caddyfile/directives/reverse_proxy): responses "are flushed immediately …
  if" `Content-Type: text/event-stream`; in low-latency mode "the request to the backend is also not canceled if the
  client disconnects early"; `X-Forwarded-*` values are ignored unless `trusted_proxies` matches.
- **PostgreSQL** (https://www.postgresql.org/docs/18/backup-file.html):
  - a snapshot "will work even while the database server is running";
  - on start the server "will replay the WAL log";
  - "be sure to include the WAL files";
  - with data and WAL on different disks, "the snapshots *must* be simultaneous".

**Retrieved:** 2026-12-01T18:55Z
**Implication for the spec:** Leave `flush_interval` unset (D4). Keep the whole cluster on one snapshotted disk (D15).

## Decisions

### D1 — Docker Compose, not systemd units

**Decision:** One Compose project (§ Process layout).
- **Images.** One application image per release, shared by `api`, `worker` and `migrate`, built in CI and pinned by
  digest.
- **Restarts.** Every service runs `restart: unless-stopped`.
- **Memory.** Memory limits apply to the Python services only, so they are killed before Postgres.
- **Startup order.** `api` and `worker` start only after `migrate` exits 0.
- **Logs.** Docker's `local` log driver with rotation; D1 ships logs to Cloud Logging.

**Alternatives rejected:**
- **systemd units** with PGDG packages and a virtual environment. They save the Docker engine (about 100 MiB), but:
  - CI and test parity becomes hand-made;
  - rollback means versioned directories;
  - C2's extension might need building on the VM.
- **Kubernetes or Cloud Run:** scale machinery that K11 excludes.

**Why:**
- **One artifact.** The image that passed CI is the one that runs.
- **Rollback** means redeploying the previous digest.
- **Local parity.** `docker compose up` gives agents the whole stack locally, with no cloud credentials (T7).
- **Ordering.** Compose's `service_completed_successfully` condition enforces "no serving before the restore gate".

**Revisit when:** the engine's RSS on the VM exceeds 300 MiB, or a second VM appears.

### D2 — PostgreSQL 18 with pgvector 0.8.7

**Decision:** PostgreSQL 18 (18.7), with the extensions `vector` 0.8.7 and `pg_stat_statements`.
- **C2's extension.** If C2 adds one, the `db` image is built `FROM` the pgvector image.
- **No pgcrypto.** The built-in `uuidv7()` and `sha256()` replace it.
- **Configuration** (D1 tunes it on the VM):

| Setting | Value |
|---|---|
| `shared_buffers` / `effective_cache_size` | 2GB / 5GB |
| `work_mem` / `maintenance_work_mem` | 16MB / 512MB (a weekly partition's HNSW build fits) |
| `autovacuum_max_workers` / `autovacuum_work_mem` | 2 / 256MB |
| `max_connections` | 50 (api 2 × 8, worker 8, admin) |
| `max_wal_size` / `wal_compression` | 2GB / zstd |
| `random_page_cost` | 1.1 |
| `idle_in_transaction_session_timeout` | 30s (no long snapshots, D6) |
| `statement_timeout` | 5s for `es_api`, 0 for `es_worker` |
| `log_parameter_max_length` and `…_on_error` | 0 (no query text in logs, Q-28) |

**Alternatives rejected:**
- **19.0:** days old, and C2's extension may not support it yet.
- **17:** lacks the built-in `uuidv7()` and asynchronous I/O.

**Why:** F8.
**Revisit when:** 19.2 ships and every extension in use supports 19 (`pg_upgrade --link`).

### D3 — Python 3.14; FastAPI for the API; a plain asyncio worker on an in-repo queue

**Decision:**
- **API.** FastAPI on uvicorn (uvloop), with Pydantic v2 models (strict, `extra='forbid'`).
  - A shared dependency rejects undeclared query parameters (B1 §4.1).
  - SSE uses `StreamingResponse`.
  - FastAPI's OpenAPI 3.1 is post-processed to add `x-episteme-*` and the Problem schema (REQ-B1-14).
  - The same app serves C6's console pages.
- **Database access.** psycopg 3 (async) with `psycopg_pool`; raw SQL in repository modules.
- **Migrations.** Numbered SQL files applied under `pg_advisory_lock`, recorded with checksums.
- **Worker.** One asyncio process.
  - A scheduler loop and a claim loop with slots per kind: ingest 1, embed 1, monitors 1, deliveries 4,
    maintenance 1.
  - Extraction runs in a one-process `ProcessPoolExecutor`.
- **Outbound HTTP:** httpx.

**Alternatives rejected:**
- **Other web stacks:**
  - Litestar: a smaller ecosystem.
  - Django with DRF: built around its ORM and synchronous.
  - Flask: WSGI.
  - aiohttp: no OpenAPI generation.
- **Broker-based queues** (Celery, RQ, Dramatiq, arq): they need Redis or RabbitMQ and have no generation fence.
- **Procrastinate:** a Postgres queue, but it owns its schema and does not express the fenced commit (A3 F8).
- **SQLAlchemy and Alembic:** they would hide the SQL this design depends on: `SKIP LOCKED`, snapshot transactions,
  partition operations and pgvector expressions.

**Why:** K8; the most common async stack keeps an `orchestrate-build` run predictable; every concurrency rule lives in
visible SQL.
**Revisit when:** the queue exceeds about 800 lines, or a dependency lacks 3.14 wheels (fall back to 3.13 plus
`zstandard`).

### D4 — Caddy terminates TLS behind Cloudflare, and only Cloudflare can reach the origin

**Decision:**
- **Certificate.** A Cloudflare Origin CA certificate, with the SSL mode at Full (strict).
- **Lock-down.**
  - Authenticated origin pulls: `client_auth` requires Cloudflare's origin-pull CA.
  - The GCP firewall admits 443 only from Cloudflare's published ranges.
- **Client IP.** `trusted_proxies` lists those ranges, so C6 takes the client IP from Cloudflare's header.
- **Routing.** `reverse_proxy api:8000`, with `flush_interval` unset (F12).
- **Timeouts.** No proxy timeout shorter than Cloudflare's.
- **D1 owns:** DNS, issuing the certificate, and confirming these features on the free plan.

**Alternatives rejected:**
- **nginx:** needs per-route `proxy_buffering off` for SSE.
- **Traefik:** heavier.
- **uvicorn serving TLS directly:** puts Python on the edge.
- **Cloudflare Tunnel:** no inbound port, but a daemon becomes the only way in; D1 may still choose it.

**Why:** Q-24, F12. SSE stays unbuffered, and a disconnect still cancels Ask's Claude call (B1 D6).
**Revisit when:** D1 finds an edge limit the proxy cannot accommodate.

### D5 — Restore-stable UUIDv7 ids

**Decision:**
- **Documents.** `document_id = UUIDv7(ms = crawled_at of the first capture, 74 bits = SHA-256("doc:" ‖ url_key))`.
  Re-ingesting the same WARC record, after a restore for example, mints the same id.
- **Episteme documents** keep Episteme's id (B1 D3).
- **Matches.** `match_id` derives from `"mtc:" ‖ monitor_id ‖ document_id`, so receivers can deduplicate re-sent
  matches.
- **Outlets.** `outlet_id` derives from `"src:" ‖ domain`.
- **Everything else** uses `uuidv7()` and survives a restore through the journal (D15).

**Alternatives rejected:** random ids everywhere. A restore would then re-mint document ids and break clients' stored
ids.
**Why:** B1 D3 (never reassigned), K11. Episteme derives change ids the same way (`PendingChange.idOf`).
**Revisit when:** never. This is part of the identity contract.

### D6 — One consistent snapshot per request

**Decision:** `ingest_clock` is a single row. Every transaction that publishes or bumps documents first runs
`UPDATE ingest_clock SET seq = seq + n RETURNING seq`. The row lock is held until commit, so sequence order is commit
order, and the clock is gapless (F11). Retrieval for search, similar documents, Ask's context and monitor evaluation
runs as:

```sql
BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SELECT seq FROM ingest_clock;   -- W = read_model_watermark: every document with ingest_seq <= W is visible here,
                                --     and no later commit can take a value <= W
-- lexical and dense candidates FROM listable_documents with every filter before LIMIT; rerank inputs
COMMIT;                         -- target < 150 ms; Voyage calls happen before and after, never inside
```

- **After retrieval.** One `READ COMMITTED` transaction writes the frozen set (the ranked ids with W) and hydrates
  page 1 from `listable_documents`. A removal made since the snapshot drops the document; a removal can only shrink a
  result. Later pages hydrate the same way.
- **Monitors** match `ingest_seq` in `(evaluated_through, W]`, then insert the matches and set
  `evaluated_through = W` in one fenced transaction.

**Alternatives rejected:**
- *A sequence's current value:* a concurrent commit leaves a gap, and a monitor misses documents.
- *A snapshot held open across the Voyage calls:* it pins vacuum and a connection.
- *`SERIALIZABLE`:* not needed.

**Why:** B1 D4 and REQ-B1-09, A3 F2, F11.
**Revisit when:** ingest commits exceed about 50 a second.

### D7 — Document lifecycle and the two read predicates

**Decision:**
- **Lifecycle.**
  - A document is inserted `pending`: extracted and deduplicated, not yet embedded.
  - The embed job writes its vector and publishes it: `live`, with an `ingest_seq` from the clock.
  - If embedding stalls for more than 6 h (assumed), a sweep publishes the document lexical-only; the late vector
    later bumps its `ingest_seq`.
  - A `remove` suppression sets `removed`, and the purge deletes the row.
- **The two views.**
  - Every read path uses `listable_documents`: `live`, and not past `window_expires_at`.
  - The prompt builder reads text only through `llm_eligible_documents`, which requires `fulltext` (Q-33),
    `ai_input = 'allow'` (Q-34), and the outlet's current `llm_input_ok`, `summary_disabled` and `crawl_blocked`.
- **`ai_input`** resolves document → outlet → default, failing closed (A3 F17).
  - It is `deny` only for an explicit `ai-input=no`, an RSL prohibition, a page `noai`, `ai_off`, or a
    `metadata_only` outlet.
  - TDMRep and Cloudflare `use=` are recorded in `rights_signals` only (Q-34).
- **Wire and paywalled pages** become `teaser_only`. They have no `document_texts` row, and are embedded on title plus
  description (Q-33, Q-35).

**Alternatives rejected:** repeating the predicates in each query, which is how a path forgets one (REQ-B2-19).
**Why:** A3 F2, B2 D7, Q-33 to Q-35.
**Revisit when:** a predicate needs a parameter; use a SQL function then.

### D8 — Embeddings partitioned by window week

**Decision:**
- **The partitioning.** `embeddings` is `PARTITION BY RANGE (window_week)`, with
  `window_week = date_trunc('week', window_date)`.
- **ANN indexes** are partial on `space_id` and created on the parent, so each partition gets its own.
- **Retention** keeps two future partitions and drops a whole partition at `window_week + 97 d`, before deleting that
  week's documents.
- **Verified locally.** A filtered query pruned one week and merged the other weeks' HNSW scans (`Merge Append`).
- **Side benefits.** Date filters prune partitions, and each partition's index build fits in `maintenance_work_mem`.

**Alternatives rejected:**
- *Daily `DELETE`:* the vacuum cost of F5.
- *Partitioning `documents` too:* `url_key_hash` could not be unique across partitions.

**Why:** F5, B2 D11 (the 97-day bound).
**Revisit when:** C2's latency measurement shows the merged scans are too slow.

### D9 — The body is `text` in `document_texts`, TOAST pglz

**Decision:**
- **Placement.** A 1:1 side table, so the hot `documents` heap stays small.
- **Teaser-only documents** have no row.
- **No HTML** is ever stored (REQ-A1-05). Re-extraction uses `origin_file_id` and `origin_offset`.

**Alternatives rejected:**
- *lz4:* 7% larger.
- *App-side zstd:* 38% smaller, but unreadable to Postgres and to any BM25 extension (F2).

**Why:** F2, and it keeps C2's options open.
**Revisit when:** the data disk passes 70% and C2's index does not read the body.

### D10 — The lexical and vector slots belong to C2; these are the defaults

**Decision:**
- **Lexical.** The default is `documents.lex tsvector` with GIN, written in the publishing transaction from the title
  plus the body, passed as a query parameter. C2 may replace it with an extension index (on `documents`, or on
  `document_texts` with the filter columns it needs), strip it, or drop it.
- **Vector.** `embeddings.embedding halfvec`, with no fixed dimension, keyed by `space_id`.
  - The default index is `hnsw ((binary_quantize(embedding)::bit(D)) bit_hamming_ops) WHERE space_id = s`.
  - Candidates are rescored exactly on the `halfvec`, so no result rides on a compressed score (REQ-A3-06).
  - C2 sets the type, D, the index and the rescoring depth.
- **Spaces.** `embedding_spaces` stores the identity digest. One space is `active`; a model change fills a new
  `space_id` and switches in one transaction (A3 F4).
- **Material-change reference.** Each vector stores `source_sha256` and `source_simhash64` of the input it embedded
  (A3 F5).

**Why:** the row's instructions; F3 and F4.
**Revisit when:** C2's note lands. Only these two slots change.

### D11 — The job queue

**Decision:**
- **Enqueue.** `INSERT … ON CONFLICT (kind, natural_key) DO NOTHING`, keyed for example on the WARC path or
  `embed:<first id>`.
- **Claim:**

```sql
UPDATE jobs SET state='running', generation=generation+1, attempts=attempts+1, lease_owner=$w,
       lease_expires_at=now()+$lease, updated_at=now()
WHERE job_id = (SELECT job_id FROM jobs WHERE state='queued' AND run_after<=now()
                ORDER BY priority, run_after FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING job_id, kind, payload, generation;
```

- **Fence.** Every transaction that commits a step's effects first runs
  `UPDATE jobs SET lease_expires_at=now()+$lease WHERE job_id=$id AND generation=$g AND state='running'`, and rolls
  back on 0 rows. This doubles as the heartbeat.
- **Reaping.** A reaper requeues expired leases with backoff. A job past `max_attempts` becomes `dead`.
- **Cancellation** is a state change the next fence sees.
- **Waking.** `LISTEN jobs`, with a 5 s poll as fallback.
- **Schedules** enqueue with the natural key `<schedule>:<period start>`, so each period fires once.

**Why:** A3 F8, REQ-A3-17, F11.
**Revisit when:** jobs exceed about 100k a day. C5 then evaluates monitors per publish batch.

### D12 — Quotas and spend

**Decision:**
- **Quotas.**
  - Admit with `INSERT … ON CONFLICT DO UPDATE SET used = used + 1 WHERE quota_counters.used < $limit RETURNING used`;
    no row returned means 429.
  - A non-2xx outcome refunds the unit.
  - Each served call appends a `usage_events` row with no query text.
  - A nightly rebuild from the ledger must equal the counters.
- **Claude.**
  1. In one transaction, lock the budget rows in name order with `… ORDER BY budget FOR UPDATE`.
  2. Require `committed + reserved + worst_case ≤ cap` on every row. Otherwise roll back and refuse.
  3. Add the reservation and insert `spend_calls` as `reserved`.
  4. Settle from the reported usage, thinking included.
  5. A sweeper settles stale reservations as `orphaned` at their reserved amount.
- **Voyage.** A per-search reservation is not worth two writes for a fraction of a cent.
  - Before the call, a read checks `voyage_month` and `variable_month`.
  - After it, one `UPDATE` adds the actual cost.
  - Document-embedding batches write `spend_calls` rows.
- **Budget rows:** `llm_month`, `llm_day`, `voyage_month`, `variable_month`. D2 and C4 set the values.

**Why:** A3 F9, REQ-A3-14 and -15, B1 D7, F11.
**Revisit when:** a paid tier appears, or Voyage exceeds 10% of the variable budget.

### D13 — Removals and opt-outs

**Decision:**
- **The log.** `suppressions` is append-only: a trigger refuses `UPDATE` and `DELETE`, except the 3-year retention
  purge under a session flag. It holds B2 D7's fields plus `scope_hash = SHA-256(url_key)[0:16]`, which survives the
  purge.
- **Applying.** In the same transaction:
  - `remove` sets `documents.status = 'removed'`;
  - `ai_off` sets `ai_input = 'deny'` with basis `suppression`;
  - `blurb_off` sets `blurb_allowed = false`;
  - summaries in scope are deleted;
  - the journal entry is mirrored synchronously (D15).
- **Ingest** refuses a suppressed `url_key_hash` or host.
- **Purge.** Every 15 minutes, `removed` rows are deleted, cascading through the document's dependent rows.
- **Lifts.** A lift is a new row; its scope is then recomputed.
- **Check.** A nightly check reconciles the flags with the log.

**Alternatives rejected:** evaluating scopes inside every candidate query (a host-and-prefix join on every search);
deleting at ingest only (B2 D7).
**Why:** B2 D7, REQ-B2-18 to -20, REQ-B1-19.
**Revisit when:** suppressions pass about 10,000 rows.

### D14 — Retention

**Decision:**
- **The window date** is `published_at` when it lies within `[first_seen_at − 90 d, first_seen_at + 24 h]`, and
  `first_seen_at` otherwise.
- **`window_expires_at`** is the window date plus 90 days (B1). Reads exclude a document from that moment.
- **Physical deletion** follows this schedule:

| Data | Rule | Cadence |
|---|---|---|
| `embeddings` partition | drop at `window_week + 97 d` | daily 03:00 UTC |
| `documents` and its cascades (`document_texts`, `summaries`, `monitor_matches`, `document_aliases`, `dedup_sketches`) | delete the same week's rows in batches of 5,000 once its partition is dropped (≤ 97 d) | daily |
| suppressed documents | within 24 h | every 15 min |
| `dedup_sketches` | 7 days | daily |
| `monitor_matches` | 30 days; monitors match only documents published within the last 30 days, so the seen-set stays complete | daily |
| `usage_events` → `usage_daily` | roll up, then delete at 35 days; `usage_daily` kept 13 months | daily |
| `quota_counters` | day windows 35 days; minute windows 2 h | hourly |
| `spend_calls`, `spend_budgets` | 13 months | monthly |
| `idempotency_records`, `search_sets`, `console_sessions` | at `expires_at` (24 h, 10 min, session) | 5–60 min |
| `jobs` (finished), `webhook_deliveries` | 7 days; 30 days | daily |
| `ingest_files` | 70 days | daily |
| `ops_journal` | 15 days after mirroring | daily |
| lifted `suppressions`, `audit_log` | 3 years | monthly |

- **Not in Postgres.** Request logs, which carry query text, live in D1's logging for 30 days (Q-28).

**Why:** B2 D11 and REQ-B2-30, F5.
**Revisit when:** the window changes, or the Episteme adapter brings retention classes.

### D15 — Backup and restore

**Decision:**
- **Cluster backups.**
  - A disk-snapshot schedule on the data disk, which holds the whole data directory including WAL. The default is
    every 4 h, kept 14 days (B2 D11).
  - Snapshots are crash-consistent (F12).
  - Corpus loss is at most 4 h, and it is re-derivable: the restored CC-NEWS ledger makes the worker re-ingest later
    files under the same ids (D5).
- **User state.**
  - Triggers write row images to `ops_journal` from `accounts`, `api_keys`, `monitors` (user-intent columns only),
    `suppressions`, `outlets`, `outlet_registry_versions`, `policy_config` and `banned_identities`.
  - A worker job mirrors new entries to a Cloud Storage bucket within 60 s: newline-delimited JSON named by sequence
    range, with a 15-day lifecycle.
  - Suppressions and key revocations are mirrored synchronously; the action fails if the mirror write fails.
  - Every minute, a `snapshot` entry records `ingest_clock.seq` and the `spend_budgets` rows.
  - User state therefore loses at most about 1 minute.
- **The restore gate** runs in `migrate` on every start. It is idempotent and cheap when there is nothing to do:
  1. Postgres crash recovery runs, then pending migrations.
  2. Replay the mirrored entries whose `seq` exceeds the database's maximum (row-image upserts and deletes), insert
     them with their original `seq`, and restart the identity past the largest.
  3. Set `ingest_clock.seq` to the larger of its restored value and the last mirrored value plus 100,000, so the
     watermark never decreases (REQ-B1-09).
  4. Set each budget's `committed` to the larger of its restored and mirrored values.
  5. Re-apply every suppression to the current documents, then purge.
  6. Run the retention cut (D14).
  7. Write `instance_state.serving_gate = open`.
- **The API** refuses traffic until the gate is open.
- **The runbook (D1)** reconciles the month's Claude spend with Anthropic's usage report after a restore, and
  rehearses a restore monthly.

**Alternatives rejected:**
- *A nightly full `pg_dump`:* a restore rebuilds every HNSW index (hours on 2 vCPUs) and loses up to 24 h of keys.
- *pgBackRest or WAL-G:* another container. The journal already brings user-state loss under a minute.

**Why:**
- A3 F12(d); B2 D11 and REQ-B2-32; K11.
- A restore must never resurrect a revoked key or a deleted account, and must never forget LLM spend.

**Revisit when:** the operator wants point-in-time recovery, or a restore drill takes more than 1 h. Add pgBackRest
then.

### D16 — The document-source adapter interface

**Decision:** The core pipeline (C3) consumes a source through this port. Both adapters emit the same `Observation`,
so the API, schema and index do not change when Episteme replaces or joins CC-NEWS (K3, T6, REQ-A3-29).

```python
class DocumentSource(Protocol):
    adapter_id: int                                   # 1 = CC-NEWS, 2 = Episteme
    def scopes(self) -> list[str]: ...                # [""] for CC-NEWS; Source scope refs or ["corpus"]
    def discover(self, scope: str, cursor: dict | None, limit: int) -> Discovered: ...   # pure read
    def read(self, unit: WorkUnit) -> Iterator[Observation | Tombstone]: ...           # restartable

@dataclass(frozen=True)
class WorkUnit:   adapter_id: int; scope: str; unit_key: str; cursor_after: dict; resume_token: dict | None
@dataclass(frozen=True)
class Discovered: units: list[WorkUnit]; next_cursor: dict; truncated: bool
@dataclass(frozen=True)
class Observation:
    origin: Origin                         # adapter_id, origin_ref (WARC path+offset | doc id+version), source_seq
    fetched_url: str; canonical_url: str | None; host: str
    title: str; authors: tuple[str, ...]; section: str | None; language: str
    published_at: datetime | None; published_at_basis: str; published_at_evidence: str
    modified_at: datetime | None; crawled_at: datetime
    description: str | None; snippet_directive: int | None
    body_text: str | None                  # None: no body supplied (wire, paywall, or withheld)
    access: str; wire_markers: tuple[str, ...]
    page_signals: tuple[RightsSignal, ...]           # with channel and observed_at
    supplied_rights: RightsBlock | None              # Episteme's block; most restrictive wins (REQ-B2-41)
    supplied_document_id: UUID | None                # kept as document_id (B1 D3)
    supplied_fingerprints: Fingerprints | None       # body_sha256, simhash64
@dataclass(frozen=True)
class Tombstone:  origin: Origin; document_id: UUID | None; url_key: str | None; reason: str  # -> suppression
```

- **Contract.**
  - `apply()` is idempotent on `(adapter_id, origin_ref)` and upserts by `url_key_hash`.
  - A unit's `cursor_after` is written to `source_cursors` in the transaction that commits its last batch.
  - When an Episteme document's `url_key` matches a CC-NEWS one, the Episteme id survives and the CC-NEWS id becomes
    a `document_aliases` row.
- **CC-NEWS.**
  - Discovery reads the current and previous months' listings (REQ-A1-01); a unit is one streamed WARC file.
  - The cursor is `{month, last_path}`; `ingest_files` holds the per-file state.
- **Episteme.**
  - The adapter calls `readScope(scope, since, limit, materialityMin = cosmetic)` per Source scope, or per corpus
    scope once Episteme adds one; the cursor is `{change_seq}` per scope.
  - It keeps only Document entries and fetches each version through E-2.
  - Field mapping:

| `CorpusDocument` | `Observation` |
|---|---|
| `urlKey` | re-canonicalized unless its `urlCanonVersion` is `url_canon/1` |
| `headline` | `title` |
| `dek` | `description` |
| `bylines[].rawText` | `authors` |
| `fetchTime` | `crawled_at` |
| no `bodyRef`, or an `access` that is not free | teaser-only |
| `rights` | `supplied_rights` |
| `tombstone` | a `Tombstone` |

- **Episteme-side prerequisites.** Episteme owns them; E1 records them as graduation items:

| Id | Prerequisite |
|---|---|
| E-1 | A corpus-wide Document scope. Per-Source scopes already work (F9), at one cursor per Source. |
| E-2 | A service-to-service read of a version's fields and body text. Today the body sits behind `body_ref` in Cloud Storage, and the public `/v1` serves no verbatim text (A3 F23, F27). It must not be public. |
| E-3 | An entitlement for the service principal on those scopes. A denied scope returns an empty page silently (F9). |
| E-4 | Source id mapping into `outlets.episteme_source_id`. |

**Why:** A3 F20 and F27, F9, B1 D3, REQ-B2-41.
**Revisit when:** E-2 ships; a recorded page of Episteme's feed then becomes a contract fixture.

### D17 — Dedup storage

**Decision:**
- **Simhash.** `documents.simhash64` with four expression btrees on its 16-bit blocks, over the whole window
  (51 B per document). Any pair within Hamming distance 3 shares a block (A3 F6).
- **MinHash.** `dedup_sketches.minhash_bands int4[16]` with GIN, kept 7 days (1,070 B per document).
- **Exact duplicates.** `body_sha256`.
- **C3 owns** the ladder and its values.

**Alternatives rejected:** one row per key, at 3,040 B per document (F6).
**Why:** F6.
**Revisit when:** C3 changes the MinHash step.

## Process layout

```yaml
# compose.yaml (sketch; D1 owns deploy wiring and secrets)
services:
  db:
    image: pgvector/pgvector:0.8.7-pg18-trixie@sha256:<digest>   # or C2's image FROM it
    command: ["postgres", "-c", "config_file=/etc/postgresql/postgresql.conf"]
    volumes: ["/srv/pgdata:/var/lib/postgresql", "./ops/postgresql.conf:/etc/postgresql/postgresql.conf:ro"]
    shm_size: 1g
    healthcheck: {test: ["CMD", "pg_isready", "-U", "es_owner"], interval: 5s}
    restart: unless-stopped
  migrate: {image: "${APP_IMAGE}", command: ["python", "-m", "es.ops.migrate_and_gate"],
            depends_on: {db: {condition: service_healthy}}}
  api:
    image: ${APP_IMAGE}
    command: ["uvicorn", "es.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
    depends_on: {migrate: {condition: service_completed_successfully}}
    mem_limit: 1g
    restart: unless-stopped
  worker:
    image: ${APP_IMAGE}
    command: ["python", "-m", "es.worker"]
    depends_on: {migrate: {condition: service_completed_successfully}}
    mem_limit: 1536m
    restart: unless-stopped
  proxy:
    image: caddy:2@sha256:<digest>
    ports: ["443:443"]
    volumes: ["./ops/Caddyfile:/etc/caddy/Caddyfile:ro", "/srv/tls:/tls:ro"]
    restart: unless-stopped
```

- **Disks.**
  - The boot disk (20 GB) holds the OS, the images and rotated logs.
  - The data disk (50 GB at launch, `/srv/pgdata`) holds the whole cluster, and it is the snapshot target.
- **Ports.** Only `proxy` publishes one.
- **Egress** goes to CC-NEWS, Voyage, Anthropic, GitHub, Cloud Storage, and webhooks through C5's SSRF-guarded client.
- **Database roles.**

| Role | Rights |
|---|---|
| `es_owner` | owns the schema; runs migrations and the gate |
| `es_api` | DML without DDL; only `INSERT` on `suppressions` and `audit_log` |
| `es_worker` | DML; drops partitions through owner-defined `SECURITY DEFINER` functions |

## Data model

Appendix A holds the validated DDL.

| Group | Tables | Notes |
|---|---|---|
| Registries and clocks | `schema_migrations`, `pipeline_versions`, `ingest_clock`, `instance_state`, `policy_config` | version stamps are `smallint` references; `policy_config` changes are audited (REQ-B2-05) |
| Outlets | `outlet_registry_versions`, `outlets`, matview `outlet_window_stats` | seeded from `us-outlets.csv`. Every row has an explicit `rights_class` and switches for `blurb_off`, `summary_disabled` and `crawl_blocked`, plus A2's robots evidence. Under Q-42 nothing re-reads robots.txt, so signals change only through a new registry version or a publisher request. |
| Ingest | `ingest_files`, `source_cursors` | per-file counters (REQ-A1-10); one cursor per adapter and scope |
| Documents | `documents`, `document_texts`, `document_aliases`, `syndication_groups`, `dedup_sketches` | Q-33 (`content_class`, `teaser_reason`); Q-34 (`ai_input`, `ai_input_basis`, `rights_signals`); Q-22 (`publisher_description` ≤ 300 characters, `blurb_max_chars`, `blurb_allowed`); REQ-A2-09 (`registry_version`, `rights_vid`) |
| Embeddings | `embedding_spaces`, `embeddings` (partitioned) | C2's slot; every admitted document has a row (Q-35) |
| Removals | `suppressions`, `audit_log` | append-only by trigger |
| Identity | `accounts`, `banned_identities`, `api_keys`, `console_sessions`, `idempotency_records` | no email and no token (Q-38); keys stored as SHA-256 |
| Metering | `usage_events`, `usage_daily`, `quota_counters` | no query text; the counters can be rebuilt |
| Spend | `spend_budgets`, `spend_calls` | micro-USD integers; document ids with their `ai_input` at call time (REQ-B2-38) |
| Summaries | `summaries` | valid only when `ready`, `source_sha256 = documents.body_sha256`, the model and prompt are current, and the document is LLM-eligible; a leased `generating` row makes generation single-flight |
| Monitors | `monitors`, `monitor_matches`, `webhook_deliveries` | secret = `HMAC(master, monitor_id ‖ secret_version)`, never stored; `prev_secret_valid_until` covers the rotation overlap; matches are the seen-set, with a per-monitor `match_seq` cursor |
| Frozen sets | `search_sets` (UNLOGGED) | ≤ 100 ranked ids with W and a parameter hash; lost on a crash, which answers `invalid-cursor` |
| Queue, restore | `jobs`, `schedules`, `ops_journal` | D11, D15 |

**Never stored in Postgres:**
- HTML;
- article text outside `document_texts`;
- GitHub tokens or email;
- key secrets;
- query text, except a monitor's saved `q` and 24-hour idempotency payloads.

## RAM and disk budget (e2-standard-2: 2 vCPU, 8 GB)

**Per-document bytes** (US articles):

| Item | Bytes | Evidence |
|---|---|---|
| Metadata heap | 800 | measured |
| Metadata indexes | 245 | measured |
| Body: 3,299 × 93.3% full text (A2 F6) | 3,078 | measured, derived |
| Syndication | 10 | assumed |
| Lexical default: stored `tsvector` | 4,520 | measured, derived |
| Lexical default: GIN | 800 (range 490–1,368) | measured, derived |
| Vector: `halfvec(1024)` + primary key | 2,900 | measured |
| Vector: binary HNSW | 435 | measured |
| Vector: or `halfvec` HNSW instead | 2,731 | measured |
| Dedup sketch (kept 7 days) | 1,070 | measured |

Also assumed: operational state about 0.35 GB (20k calls a day; 1,000 monitors at 10 matches a day), bloat +20%, and
4 GB for WAL and temporary files.

| Corpus | Docs/day | Core (metadata + body) | Lexical | Vector (binary ANN) | Data | **Disk** | **Hot set: binary ANN** | Hot set: `halfvec` HNSW |
|---|---|---|---|---|---|---|---|---|
| 0.85 M | 9,444 | 3.5 GB | 4.5 GB | 2.8 GB | 11.3 GB | **17.5 GB** | **1.9 GB** | 3.9 GB |
| 1.0 M | 11,111 | 4.1 GB | 5.3 GB | 3.3 GB | 13.2 GB | **19.9 GB** | **2.3 GB** | 4.6 GB |
| 3.0 M | 33,333 | 12.4 GB | 16.0 GB | 10.0 GB | 39.0 GB | **50.8 GB** | **6.8 GB** | 13.7 GB |

**Memory plan** (MiB):

| Component | MiB | Evidence |
|---|---|---|
| Kernel, OS, Docker | 500 | assumed |
| Caddy | 50 | assumed |
| API (2 × 250) | 500 | F7 + working set |
| Worker + extraction child | 700 | F7 + peak HTML |
| `shared_buffers` | 2,048 | D2 |
| Backends and autovacuum | 800 | derived |
| Page cache | ≈ 3,600 | remainder |

**Usable cache for the hot set is about 4 GB.** The hot set is the metadata heap and indexes, GIN and the ANN index;
bodies, stored `tsvector`s and rescoring vectors are read a few per query.
- **Up to about 1.75 M documents** (4.0 GB ÷ 2,280 B) the default representation fits.
- **At 3.0 M it does not.** C2 must shrink the representation first (512 dimensions, int8, or no stored `tsvector`;
  GIN alone is 1.5–4.1 GB at 3.0 M), or the VM moves to 16 GB, which D2 prices against K6.
- **Disk:** provision 50 GB, alert at 70%, and grow online; 100 GB covers 3.0 M.

## Fold items settled

| Fold item | Resolution |
|---|---|
| Schema: the 600 B metadata row | Measured: 716 B of tuple, about 800 B of heap, **1,045 B with indexes** (F1). D2 uses 1,045 B. |
| Episteme adapter: text read and all-documents scope | Interface D16. Per-Source scopes already deliver Document changes (F9). **E-2, the text read, is the real prerequisite** (Episteme-owned; E1 records it). |
| B1 §13 items left to C1 | Frozen-set store: `search_sets` (UNLOGGED, with a TTL). Merge map: `document_aliases`. Window: D14. Durable counters: `quota_counters` plus `usage_events` (D12). |
| Placeholders: set lifetime, match retention, secret overlap | The storage supports any value. D2 and C5 set them. The 30-day match retention is made safe by matching only documents published within it (D14). |
| Every outlet needs an explicit rights class | `outlets.rights_class` is `NOT NULL` with no default; the loader refuses a row without one. |
| Sections filter (C2) | 57.8% of US documents carry a section (F10). |
| Corpus size (D2) | The budget spans 0.85–3.0 M. T1 holds to about 1.75 M at default sizes. |

## Open questions

1. **(operator, conditional on D2)** If the corpus nears 3.0 M documents, the hot set does not fit an e2-standard-2.
   Is the next step a 16 GB VM (roughly double the VM line), or a corpus held to the allowlist's measured volume? This
   is not needed if C3 lands near A1's 1.0 M.
2. 05_B2 D4 denies hosts whose robots.txt was never read. Q-42 forbids any robots fetcher, and Q-34 matches Episteme,
   which fails closed only for unclassified outlets. This note follows A2: the explicit registry class governs,
   including the 82 unreachable hosts at `llm_input_ok`. C3 should confirm this, and the synthesis should strike
   REQ-B2-08 and REQ-A2-06 as void under Q-42.
3. E-1 and E-2 (D16): will Episteme add a corpus scope, and who builds the text read, and when? E1 records both.
4. If C2's lexical index needs the body in the indexed table, C2 indexes `document_texts` and adds the filter columns
   it needs there (D10).
5. D1 confirms the snapshot interval (4 h default), authenticated origin pulls on the free plan, and the edge
   timeouts for non-streaming Ask.
6. Python 3.14 wheels for C2's and C4's libraries. Without them the build falls back to 3.13 plus `zstandard` (D3).
7. C5: evaluate monitors per publish batch, so that `jobs` does not scale with the number of monitors.

## Spec requirements emitted

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-C1-01 | MUST | M0 | One Compose project with exactly `db`, `migrate`, `api`, `worker` and `proxy`. One app image serves `api`, `worker` and `migrate`. Images are pinned by digest. `api` and `worker` start only after `migrate` succeeds. | `docker compose config` shows the five services, the digests and the `service_completed_successfully` dependencies. |
| REQ-C1-02 | MUST | M0 | PostgreSQL 18 with pgvector 0.8.x, `pg_stat_statements` and at most C2's one extension, configured as in D2. | A startup test asserts `server_version_num ≥ 180000`, the extensions and the D2 settings. |
| REQ-C1-03 | MUST | M0 | The Appendix A schema is applied by numbered SQL migrations under an advisory lock, with checksums. | A fresh migrate matches a schema snapshot; a second run is a no-op; an edited migration fails. |
| REQ-C1-04 | MUST | M0 | Restore-stable ids per D5. Episteme documents keep Episteme's id. | The same WARC record ingested into two empty databases gives identical ids; the version and variant bits are correct. |
| REQ-C1-05 | MUST | M0 | Identity is a unique `url_key_hash`. An adapter document matching an existing `url_key` merges into one survivor, plus a `document_aliases` row that resolves with `document-merged`. | A merge fixture; the alias cascades on the survivor's deletion. |
| REQ-C1-06 | MUST | M1 | Every publish or `ingest_seq` bump updates `ingest_clock` in the same transaction, first. Responses report the clock read in their retrieval snapshot. | Two publishers and a reader: no watermark W is ever observed with an invisible `ingest_seq ≤ W`; W never decreases. |
| REQ-C1-07 | MUST | M1 | Candidates are generated in one `REPEATABLE READ READ ONLY` transaction, with no external call while it is open. Frozen sets keep W. Hydration re-reads `listable_documents`. | An instrumented Voyage client fails the test if a transaction is open; a removal injected after retrieval is absent from pages 1 and 2. |
| REQ-C1-08 | MUST | M1 | Read paths use only `listable_documents`; the prompt builder reads text only through `llm_eligible_documents`. | A lint test finds no `FROM documents` in read or prompt modules. Teaser-only, `deny`, `metadata_only` and `summary_disabled` fixtures never reach the fake Claude client. |
| REQ-C1-09 | MUST | M0 | Documents carry Q-33 `content_class` (with no `document_texts` row when teaser-only), Q-34 `ai_input` and its basis, raw `rights_signals`, `registry_version` and `rights_vid`. Every admitted document is embedded (Q-35). | An AP dateline gives `teaser_only`, no text row and an embedding; a page `noai` gives `deny`; `tdm-reservation` gives `allow`, with the signal recorded. |
| REQ-C1-10 | MUST | M0 | The outlet registry loads from `us-outlets.csv`, versioned, with an explicit class per row. A tightening reload re-resolves the outlet's documents, clears their summaries and audits the change. | 439 rows round-trip; a row with no class is refused; a flip to `metadata_only` denies the outlet's documents. |
| REQ-C1-11 | MUST | M0 | The queue per D11: a `SKIP LOCKED` claim, `generation + 1`, a fenced commit with rollback on 0 rows, a unique `(kind, natural_key)`, and schedules that fire once per period. | Killing a worker mid-job gets the job reclaimed and committed once; a stale commit is rejected; a duplicate enqueue is a no-op. |
| REQ-C1-12 | MUST | M1 | Embeddings are weekly partitions created two weeks ahead. Retention drops a partition at `window_week + 97 d` before deleting that week's documents, and never deletes vector rows one by one. | A clock fixture at 89, 91 and 98 days; the statement log has `DROP TABLE` and no `DELETE FROM embeddings`. |
| REQ-C1-13 | MUST | M1 | The window rule of D14: reads exclude at exactly 90 days; physical deletion within 97 days; an implausible date falls back to `first_seen_at`. | Read and delete fixtures at 89, 91 and 98 days. |
| REQ-C1-14 | MUST | M1 | `suppressions` is append-only by trigger. Effects apply in the same transaction. Ingest refuses a suppressed `url_key_hash` or host. `removed` documents are purged within 24 h. | Update and delete are refused; remove-then-read gives 404; re-ingest is refused; after the purge, the row, text, summary and vector are gone. |
| REQ-C1-15 | MUST | M3 | Claude spend follows D12: lock in name order, reserve all-or-nothing before dispatch, settle from usage, settle orphans at the reserved amount. | Concurrency at the cap never exceeds it; a short count rolls back; a killed call settles as `orphaned`. |
| REQ-C1-16 | MUST | M3 | Quotas are admitted by a guarded upsert, refunded on non-2xx, and rebuilt nightly from `usage_events`. | Counters rebuilt after a mixed workload equal the live ones; a 4xx leaves usage unchanged; counters survive a restart. |
| REQ-C1-17 | MUST | M4 | Journal triggers per D15, excluding volatile columns. The mirror runs within 60 s, and synchronously for suppressions and key revocations. A snapshot entry with the clock and budgets is written every minute. | Per-table trigger tests; a `last_used_at` update alone writes no entry; mirror lag stays under 60 s in a soak; a revocation fails if the mirror write fails. |
| REQ-C1-18 | MUST | M4 | `migrate` runs the restore gate (D15, steps 1–7) on every start. The API serves nothing until the gate is open. | A local drill: copy the data directory, then make a suppression, a revocation, an account deletion and new ingest; restore the copy and start. The removed document is 404, the revoked key 401, the account absent, and the watermark not lower than before. |
| REQ-C1-19 | MUST | M4 | One data disk holds the cluster, WAL included. It is snapshotted on a schedule (default 4 h) kept ≤ 14 days, and a restore is rehearsed monthly. | D1's runbook entry and a drill record with the restore time. |
| REQ-C1-20 | MUST | spec | Sources implement D16's `DocumentSource` and emit `Observation` or `Tombstone`. The cursor commits with its unit; `apply` is idempotent on `(adapter_id, origin_ref)`. | One contract suite runs the CC-NEWS adapter on a recorded WARC and a fake change-feed adapter: equal observations give identical rows, and redelivery changes nothing. |
| REQ-C1-21 | MUST | spec | E-1 to E-4 (D16) are Episteme-owned graduation items. Adapter 2 stays disabled until E-2 exists. | E1's graduation map lists them with owners; a configuration test refuses to enable adapter 2 without E-2. |
| REQ-C1-22 | MUST | M1 | Database roles as in § Process layout. | A privilege test per role. |
| REQ-C1-23 | MUST | M1 | Frozen sets live in UNLOGGED `search_sets` with `expires_at`. A cursor binds `set_id`, rank and the parameter hash. A purge runs every 5 min. | An expired or mismatched cursor gives `invalid-cursor`; page 2 re-applies a later removal. |
| REQ-C1-24 | MUST | M3 | The summary cache follows the § Data model validity rule, with single-flight generation through a leased `generating` row. | A body, model or prompt change invalidates; concurrent requests make one fake-model call; an expired lease is taken over. |
| REQ-C1-25 | MUST | M4 | Monitors match only documents published within the match retention. Matches are unique per (monitor, document) and commit with `evaluated_through` in one fenced transaction. Secrets are derived, never stored. | A replayed evaluation adds nothing; an old re-bumped document is not re-delivered; no secret column exists. |
| REQ-C1-26 | SHOULD | M0 | Dedup storage per D17. | EXPLAIN shows the block indexes in use; sketches are gone at 7 days. |
| REQ-C1-27 | MUST | M0 | No HTML and no key secret in Postgres. Query text appears only in `monitors.q` and in idempotency payloads. | A schema test; after a workload, a canary query string appears only in the allowed tables. |
| REQ-C1-28 | SHOULD | spec | The capacity worksheet uses this note's per-document constants and the rule hot set ≤ 4 GB on 8 GB. | `assumptions.csv` rows cite 06_C1 with values and evidence classes. |
| REQ-C1-29 | MUST | M4 | Alerts fire at 70% data-disk use, and when the hot set (from `pg_relation_size`) exceeds 4 GB. | D1's alert rules, and a test that computes the hot set on a fixture. |
| REQ-C1-30 | MUST | M1 | `proxy` serves an origin certificate, accepts only Cloudflare, trusts forwarded IPs only from Cloudflare ranges, and never sets `flush_interval -1`. | A Caddyfile lint; an unbuffered SSE test; a client disconnect cancels the fake Claude call. |

## Register deltas

- **Glossary:**
  - *ingest clock*: the commit-ordered sequence behind `read_model_watermark`;
  - *window date* and *window week*;
  - *restore-stable id*;
  - *restore gate*;
  - *ops journal*;
  - *listable* and *LLM-eligible* (the two read views);
  - *frozen set*;
  - *hot set*: the relations that must stay in memory.
- **Sources:**
  - https://www.postgresql.org/docs/18/backup-file.html
  - https://github.com/pgvector/pgvector
  - https://caddyserver.com/docs/caddyfile/directives/reverse_proxy
  - Docker Hub tag listings for `library/postgres` and `pgvector/pgvector`
  - Episteme-r2 `change/`, `pipeline/version/DocumentChange.scala` and `domain/canonical/CorpusDocument.scala`
- **Risks:**
  - *R-C1-1 hot set:* above about 1.75 M documents, latency depends on disk reads.
  - *R-C1-2 HNSW maintenance:* removing the partitioning brings back CPU-hours of vacuum a day at 3 M.
  - *R-C1-3 journal lag:* up to a minute of user state is lost with a disk, except suppressions and revocations.
  - *R-C1-4 one disk:* corpus ingest since the last snapshot is lost, though it can be re-derived.
  - *R-C1-5 E-2:* T6 holds only once Episteme ships the text read.

## Appendix A — DDL (migration 0001, validated on PostgreSQL 18.7 + pgvector 0.8.7)

Columns are ordered 8-byte, then `uuid`, then 4-, 2- and 1-byte, then variable-length, which minimises padding.

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TYPE doc_status AS ENUM ('pending','live','removed');
CREATE TYPE content_class AS ENUM ('fulltext','teaser_only');
CREATE TYPE teaser_reason AS ENUM ('wire','paywall','metered','registration','adapter');
CREATE TYPE ai_input_value AS ENUM ('allow','deny');
CREATE TYPE ai_input_basis AS ENUM ('default','outlet','page_signal','adapter_rights','suppression','operator');
CREATE TYPE date_basis AS ENUM ('metadata','url','crawl');
CREATE TYPE outlet_scope AS ENUM ('national','state','local','wire','government');
CREATE TYPE rights_class AS ENUM ('llm_input_ok','metadata_only');
CREATE TYPE supp_scope AS ENUM ('document','url_key','host','host_prefix');
CREATE TYPE supp_effect AS ENUM ('remove','ai_off','blurb_off');
CREATE TYPE supp_basis AS ENUM ('dmca_notice','publisher_request','legal_order','privacy_request','policy',
                                'signal_optout','crawl_blocked');
CREATE TYPE space_status AS ENUM ('building','active','retired');
CREATE TYPE account_status AS ENUM ('active','suspended');
CREATE TYPE key_status AS ENUM ('active','rotating','revoked','expired');
CREATE TYPE quota_class AS ENUM ('rate_minute','search_daily','read_daily','summary_daily','ask_daily');
CREATE TYPE endpoint_class AS ENUM ('cached_read','live_read','list_page','synthesis','unmetered');
CREATE TYPE api_surface AS ENUM ('rest','mcp');
CREATE TYPE spend_provider AS ENUM ('anthropic','voyage');
CREATE TYPE spend_feature AS ENUM ('summary','ask','embed_documents','embed_query','rerank');
CREATE TYPE spend_state AS ENUM ('reserved','settled','released','orphaned');
CREATE TYPE summary_state AS ENUM ('generating','ready');
CREATE TYPE monitor_status AS ENUM ('active','paused','suspended');
CREATE TYPE monitor_channel AS ENUM ('webhook','poll');
CREATE TYPE retrieval_mode AS ENUM ('hybrid','lexical','semantic');
CREATE TYPE delivery_state AS ENUM ('pending','delivering','succeeded','dropped','cancelled');
CREATE TYPE job_state AS ENUM ('queued','running','succeeded','failed','dead','cancelled');
CREATE TYPE file_state AS ENUM ('listed','processing','done','failed','skipped');
CREATE TYPE set_kind AS ENUM ('search','similar');

-- registries and clocks
CREATE TABLE schema_migrations (applied_at timestamptz NOT NULL DEFAULT now(), version integer PRIMARY KEY,
  checksum bytea NOT NULL);
CREATE TABLE pipeline_versions (version_id smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  component text NOT NULL, version text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (component, version));
CREATE TABLE ingest_clock (id boolean PRIMARY KEY DEFAULT true CHECK (id), seq bigint NOT NULL DEFAULT 0);
INSERT INTO ingest_clock DEFAULT VALUES;
CREATE TABLE instance_state (key text PRIMARY KEY, value jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE policy_config (key text PRIMARY KEY, value jsonb NOT NULL, version integer NOT NULL DEFAULT 1,
  changed_by text NOT NULL, changed_at timestamptz NOT NULL DEFAULT now());

-- outlets
CREATE TABLE outlet_registry_versions (registry_version integer PRIMARY KEY,
  loaded_at timestamptz NOT NULL DEFAULT now(), file_sha256 bytea NOT NULL, row_count integer NOT NULL, note text);
CREATE TABLE outlets (
  robots_checked_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  outlet_id uuid PRIMARY KEY, episteme_source_id uuid UNIQUE,
  registry_version integer NOT NULL REFERENCES outlet_registry_versions,
  scope outlet_scope NOT NULL, rights_class rights_class NOT NULL,        -- explicit, no default
  in_scope boolean NOT NULL, crawl_blocked boolean NOT NULL DEFAULT false,
  blurb_off boolean NOT NULL DEFAULT false, summary_disabled boolean NOT NULL DEFAULT false,
  domain text NOT NULL UNIQUE, source_key text NOT NULL UNIQUE, name text NOT NULL, language text NOT NULL,
  exclusion_reason text, entry_source text NOT NULL, rights_evidence text NOT NULL, robots_state text,
  ccbot_disallowed text, ai_crawlers_disallowed text[] NOT NULL DEFAULT '{}', content_signal text, rsl_license text,
  CHECK (source_key = 'domain:' || domain));

-- ingest bookkeeping
CREATE TABLE ingest_files (
  listed_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz, size_bytes bigint,
  file_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY, adapter_id smallint NOT NULL DEFAULT 1,
  state file_state NOT NULL DEFAULT 'listed', path text NOT NULL UNIQUE, counters jsonb NOT NULL DEFAULT '{}');
CREATE TABLE source_cursors (updated_at timestamptz NOT NULL DEFAULT now(), adapter_id smallint NOT NULL,
  scope text NOT NULL DEFAULT '', cursor jsonb NOT NULL, PRIMARY KEY (adapter_id, scope));

-- documents
CREATE TABLE syndication_groups (created_at timestamptz NOT NULL DEFAULT now(), group_id uuid PRIMARY KEY,
  canonical_document_id uuid NOT NULL, member_count integer NOT NULL DEFAULT 1);
CREATE TABLE documents (
  published_at timestamptz NOT NULL, window_expires_at timestamptz NOT NULL,     -- window date + 90 d (D14)
  crawled_at timestamptz NOT NULL, first_seen_at timestamptz NOT NULL,
  indexed_at timestamptz, modified_at timestamptz, removed_at timestamptz,
  ingest_seq bigint,                                                              -- D6
  simhash64 bigint NOT NULL, origin_offset bigint,
  document_id uuid PRIMARY KEY,                                                   -- D5
  outlet_id uuid NOT NULL REFERENCES outlets, syndication_group_id uuid REFERENCES syndication_groups,
  origin_file_id integer REFERENCES ingest_files, origin_version integer,
  registry_version integer NOT NULL REFERENCES outlet_registry_versions, word_count integer NOT NULL,
  status doc_status NOT NULL DEFAULT 'pending',
  content_class content_class NOT NULL, teaser_reason teaser_reason,              -- Q-33
  ai_input ai_input_value NOT NULL, ai_input_basis ai_input_basis NOT NULL,       -- Q-34
  published_at_basis date_basis NOT NULL, adapter_id smallint NOT NULL,          -- 1 CC-NEWS, 2 Episteme
  url_canon_vid smallint NOT NULL REFERENCES pipeline_versions,
  extraction_vid smallint NOT NULL REFERENCES pipeline_versions,
  rights_vid smallint NOT NULL REFERENCES pipeline_versions,
  blurb_max_chars smallint,                     -- max-snippet; 0 = nosnippet; NULL = none (Q-22 guard)
  blurb_allowed boolean NOT NULL DEFAULT true, is_group_canonical boolean NOT NULL DEFAULT true,
  body_sha256 bytea NOT NULL, url_key_hash bytea NOT NULL,                        -- SHA-256(url_key)[0:16]
  url_key text NOT NULL, url text NOT NULL, fetched_url text,
  title text NOT NULL, authors text[] NOT NULL DEFAULT '{}', section text, language text NOT NULL DEFAULT 'en',
  publisher_description text,                   -- declared, <= 300 chars: the blurb and the teaser
  rights_signals jsonb,                         -- raw signals with channel and observed_at
  lex tsvector,                                 -- C2-owned slot (default)
  CHECK (content_class = 'fulltext' OR teaser_reason IS NOT NULL),
  CHECK (status <> 'live' OR ingest_seq IS NOT NULL));
ALTER TABLE syndication_groups ADD FOREIGN KEY (canonical_document_id) REFERENCES documents
  DEFERRABLE INITIALLY DEFERRED;
CREATE UNIQUE INDEX documents_url_key_hash ON documents (url_key_hash);
CREATE UNIQUE INDEX documents_ingest_seq ON documents (ingest_seq);
CREATE INDEX documents_published ON documents (published_at) WHERE status = 'live';
CREATE INDEX documents_outlet_published ON documents (outlet_id, published_at) WHERE status = 'live';
CREATE INDEX documents_window_expires ON documents (window_expires_at);
CREATE INDEX documents_syndication ON documents (syndication_group_id) WHERE syndication_group_id IS NOT NULL;
CREATE INDEX documents_pending ON documents (first_seen_at) WHERE status = 'pending';
CREATE INDEX documents_removed ON documents (removed_at) WHERE status = 'removed';
CREATE INDEX documents_simhash_b0 ON documents (((simhash64 >> 48) & 65535));
CREATE INDEX documents_simhash_b1 ON documents (((simhash64 >> 32) & 65535));
CREATE INDEX documents_simhash_b2 ON documents (((simhash64 >> 16) & 65535));
CREATE INDEX documents_simhash_b3 ON documents ((simhash64 & 65535));
CREATE INDEX documents_lex ON documents USING gin (lex);                         -- C2 may replace
CREATE TABLE document_texts (document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE,
  body text NOT NULL);                          -- absent for teaser-only documents (Q-33)
CREATE TABLE document_aliases (merged_at timestamptz NOT NULL DEFAULT now(), alias_id uuid PRIMARY KEY,
  survivor_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE, reason text NOT NULL);
CREATE TABLE dedup_sketches (created_at timestamptz NOT NULL DEFAULT now(),
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE, minhash_bands integer[] NOT NULL);
CREATE INDEX dedup_sketches_bands ON dedup_sketches USING gin (minhash_bands);
CREATE INDEX dedup_sketches_created ON dedup_sketches (created_at);

-- embeddings (C2 finalises type, dimension and index)
CREATE TABLE embedding_spaces (
  created_at timestamptz NOT NULL DEFAULT now(), activated_at timestamptz, retired_at timestamptz,
  dimension integer NOT NULL, space_id smallint PRIMARY KEY, status space_status NOT NULL DEFAULT 'building',
  provider text NOT NULL, model text NOT NULL, output_dtype text NOT NULL, input_template_version text NOT NULL,
  digest bytea NOT NULL UNIQUE);
CREATE UNIQUE INDEX embedding_spaces_one_active ON embedding_spaces ((true)) WHERE status = 'active';
CREATE TABLE embeddings (
  window_week date NOT NULL, embedded_at timestamptz NOT NULL DEFAULT now(), source_simhash64 bigint NOT NULL,
  document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE, input_tokens integer,
  space_id smallint NOT NULL REFERENCES embedding_spaces, source_sha256 bytea NOT NULL,
  embedding halfvec NOT NULL,                   -- C2-owned slot
  PRIMARY KEY (document_id, space_id, window_week)
) PARTITION BY RANGE (window_week);
-- The retention job creates partitions ahead, and the per-space index lives on the parent, e.g.:
-- CREATE TABLE embeddings_2026w49 PARTITION OF embeddings FOR VALUES FROM ('2026-11-30') TO ('2026-12-07');
-- CREATE INDEX embeddings_s1_bq ON embeddings
--   USING hnsw ((binary_quantize(embedding)::bit(1024)) bit_hamming_ops) WHERE space_id = 1;

-- removals and audit
CREATE TABLE suppressions (
  received_at timestamptz NOT NULL, effective_at timestamptz NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  suppression_id uuid PRIMARY KEY, scope supp_scope NOT NULL, effect supp_effect NOT NULL, basis supp_basis NOT NULL,
  is_lift boolean NOT NULL DEFAULT false, scope_document_id uuid,
  scope_hash bytea,                             -- SHA-256(url_key)[0:16]; survives the purge
  scope_host text, scope_path_prefix text, lifts uuid[] NOT NULL DEFAULT '{}',
  request_ref text, actor text NOT NULL, reason text);
CREATE INDEX suppressions_hash ON suppressions (scope_hash) WHERE scope_hash IS NOT NULL;
CREATE INDEX suppressions_host ON suppressions (scope_host) WHERE scope_host IS NOT NULL;
CREATE TABLE audit_log (at timestamptz NOT NULL DEFAULT now(),
  audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor text NOT NULL, action text NOT NULL,
  object_kind text NOT NULL, object_id text NOT NULL, old_value jsonb, new_value jsonb);
CREATE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('app.retention_purge', true) = 'on' AND TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;
CREATE TRIGGER suppressions_append_only BEFORE UPDATE OR DELETE ON suppressions
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- accounts and keys
CREATE TABLE accounts (
  created_at timestamptz NOT NULL DEFAULT now(), last_sign_in_at timestamptz NOT NULL DEFAULT now(),
  tos_accepted_at timestamptz NOT NULL, eligibility_affirmed_at timestamptz NOT NULL, suspended_at timestamptz,
  github_user_id bigint NOT NULL UNIQUE, account_id uuid PRIMARY KEY,
  status account_status NOT NULL DEFAULT 'active', github_login text NOT NULL, plan text NOT NULL DEFAULT 'free',
  tos_version text NOT NULL, suspended_reason text);
CREATE TABLE banned_identities (banned_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
  github_id_hash bytea PRIMARY KEY);
CREATE TABLE api_keys (
  created_at timestamptz NOT NULL DEFAULT now(), last_used_at timestamptz, expires_at timestamptz,
  revoked_at timestamptz, grace_until timestamptz,
  key_id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  replaced_by uuid REFERENCES api_keys, status key_status NOT NULL DEFAULT 'active',
  secret_sha256 bytea NOT NULL UNIQUE, display_prefix text NOT NULL, name text NOT NULL, scopes text[] NOT NULL,
  CHECK (scopes <@ ARRAY['read:documents','summarize:documents','ask:query','read:monitors','write:monitors',
                         'read:usage']));
CREATE INDEX api_keys_account ON api_keys (account_id);
CREATE TABLE console_sessions (created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
  account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE, session_hash bytea PRIMARY KEY);
CREATE TABLE idempotency_records (created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
  account_id uuid NOT NULL, status_code smallint, scope_hash bytea NOT NULL, fingerprint bytea NOT NULL,
  response bytea, PRIMARY KEY (account_id, scope_hash));

-- usage, quotas, spend
CREATE TABLE usage_events (
  called_at timestamptz NOT NULL, call_id uuid PRIMARY KEY,                       -- = Episteme-Request-Id
  account_id uuid NOT NULL, key_id uuid NOT NULL,             -- no FK: outlives a deleted account until aged out
  units integer NOT NULL, latency_ms integer NOT NULL, api_version date NOT NULL,
  endpoint_class endpoint_class NOT NULL, endpoint_id smallint NOT NULL, status smallint NOT NULL,
  surface api_surface NOT NULL, quota quota_class);
CREATE INDEX usage_events_account_time ON usage_events (account_id, called_at);
CREATE INDEX usage_events_time ON usage_events (called_at);
CREATE TABLE usage_daily (day date NOT NULL, account_id uuid NOT NULL, key_id uuid NOT NULL, calls integer NOT NULL,
  units bigint NOT NULL, endpoint_class endpoint_class NOT NULL,
  PRIMARY KEY (day, account_id, key_id, endpoint_class));
CREATE TABLE quota_counters (window_start timestamptz NOT NULL, account_id uuid NOT NULL,
  used integer NOT NULL DEFAULT 0, quota quota_class NOT NULL, PRIMARY KEY (account_id, quota, window_start));
CREATE TABLE spend_budgets (period_start date NOT NULL, cap_micro_usd bigint NOT NULL,
  committed_micro_usd bigint NOT NULL DEFAULT 0, reserved_micro_usd bigint NOT NULL DEFAULT 0,
  budget text NOT NULL,                         -- llm_month | llm_day | voyage_month | variable_month
  PRIMARY KEY (budget, period_start), CHECK (reserved_micro_usd >= 0 AND committed_micro_usd >= 0));
CREATE TABLE spend_calls (
  created_at timestamptz NOT NULL DEFAULT now(), settled_at timestamptz,
  reserved_micro_usd bigint NOT NULL, settled_micro_usd bigint,
  call_id uuid PRIMARY KEY, request_id uuid, turn_id uuid, account_id uuid, key_id uuid,
  input_tokens integer, output_tokens integer, cache_read_tokens integer, cache_write_tokens integer,
  provider spend_provider NOT NULL, feature spend_feature NOT NULL, state spend_state NOT NULL DEFAULT 'reserved',
  budgets text[] NOT NULL, model text NOT NULL,
  document_ids uuid[] NOT NULL DEFAULT '{}', document_ai_input ai_input_value[] NOT NULL DEFAULT '{}',
  provider_request_id text, error text);
CREATE INDEX spend_calls_open ON spend_calls (created_at) WHERE state = 'reserved';

-- summaries
CREATE TABLE summaries (
  lease_expires_at timestamptz, generated_at timestamptz,
  document_id uuid PRIMARY KEY REFERENCES documents ON DELETE CASCADE, spend_call_id uuid, owner_request_id uuid,
  prompt_version smallint NOT NULL, guard_version smallint NOT NULL, state summary_state NOT NULL,
  source_sha256 bytea NOT NULL, model text NOT NULL, text text);

-- monitors
CREATE TABLE monitors (
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  last_evaluated_at timestamptz, last_match_at timestamptz, prev_secret_valid_until timestamptz,
  last_success_at timestamptz, failing_since timestamptz, evaluated_through bigint NOT NULL,
  monitor_id uuid PRIMARY KEY, account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  secret_version integer,                       -- secret = HMAC(master, monitor_id || version); never stored
  consecutive_failures integer NOT NULL DEFAULT 0, query_space_id smallint REFERENCES embedding_spaces,
  status monitor_status NOT NULL DEFAULT 'active', channel monitor_channel NOT NULL,
  retrieval retrieval_mode NOT NULL DEFAULT 'hybrid',
  name text NOT NULL, q text NOT NULL, sources uuid[] NOT NULL DEFAULT '{}',
  exclude_sources uuid[] NOT NULL DEFAULT '{}', sections text[] NOT NULL DEFAULT '{}',
  webhook_url text, secret_prefix text, status_reason text, last_failure_reason text, query_embedding halfvec,
  CHECK ((channel = 'webhook') = (webhook_url IS NOT NULL)));
CREATE INDEX monitors_account ON monitors (account_id);
CREATE INDEX monitors_active ON monitors (evaluated_through) WHERE status <> 'paused';
CREATE TABLE monitor_matches (                  -- also the seen-set
  matched_at timestamptz NOT NULL DEFAULT now(), match_seq bigint NOT NULL, match_id uuid NOT NULL UNIQUE,
  monitor_id uuid NOT NULL REFERENCES monitors ON DELETE CASCADE,
  document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE, score real NOT NULL,
  PRIMARY KEY (monitor_id, match_seq), UNIQUE (monitor_id, document_id));
CREATE TABLE webhook_deliveries (
  created_at timestamptz NOT NULL DEFAULT now(), next_attempt_at timestamptz, last_attempt_at timestamptz,
  first_match_seq bigint NOT NULL, last_match_seq bigint NOT NULL,
  delivery_id uuid PRIMARY KEY, monitor_id uuid NOT NULL REFERENCES monitors ON DELETE CASCADE,
  attempts integer NOT NULL DEFAULT 0, last_status smallint, state delivery_state NOT NULL DEFAULT 'pending',
  last_error text);
CREATE INDEX webhook_deliveries_due ON webhook_deliveries (next_attempt_at) WHERE state = 'pending';

-- frozen search sets
CREATE UNLOGGED TABLE search_sets (
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, watermark bigint NOT NULL,
  set_id uuid PRIMARY KEY, account_id uuid NOT NULL, anchor_id uuid, kind set_kind NOT NULL,
  retrieval retrieval_mode NOT NULL, params_hash bytea NOT NULL,
  document_ids uuid[] NOT NULL, scores real[] NOT NULL, notices jsonb NOT NULL DEFAULT '[]');
CREATE INDEX search_sets_expires ON search_sets (expires_at);

-- job queue and restore journal
CREATE TABLE jobs (
  run_after timestamptz NOT NULL DEFAULT now(), lease_expires_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz, job_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  generation integer NOT NULL DEFAULT 0, attempts integer NOT NULL DEFAULT 0, max_attempts integer NOT NULL DEFAULT 8,
  priority smallint NOT NULL DEFAULT 100, state job_state NOT NULL DEFAULT 'queued',
  kind text NOT NULL, natural_key text NOT NULL, lease_owner text, payload jsonb NOT NULL DEFAULT '{}',
  last_error text, UNIQUE (kind, natural_key));
CREATE INDEX jobs_ready ON jobs (priority, run_after) WHERE state = 'queued';
CREATE INDEX jobs_leases ON jobs (lease_expires_at) WHERE state = 'running';
CREATE INDEX jobs_finished ON jobs (finished_at) WHERE finished_at IS NOT NULL;
CREATE TABLE schedules (next_run_at timestamptz NOT NULL, last_run_at timestamptz, every interval NOT NULL,
  name text PRIMARY KEY, kind text NOT NULL, payload jsonb NOT NULL DEFAULT '{}', enabled boolean NOT NULL DEFAULT true);
CREATE TABLE ops_journal (at timestamptz NOT NULL DEFAULT now(), mirrored_at timestamptz,
  seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, op text NOT NULL, table_name text NOT NULL,
  pk jsonb NOT NULL, row_image jsonb);
CREATE INDEX ops_journal_unmirrored ON ops_journal (seq) WHERE mirrored_at IS NULL;

-- read helpers
CREATE MATERIALIZED VIEW outlet_window_stats AS
  SELECT outlet_id, count(*)::integer AS document_count, max(published_at) AS newest_published_at
  FROM documents WHERE status = 'live' GROUP BY outlet_id;
CREATE UNIQUE INDEX outlet_window_stats_pk ON outlet_window_stats (outlet_id);
CREATE VIEW listable_documents AS
  SELECT d.* FROM documents d WHERE d.status = 'live' AND d.window_expires_at > now();
CREATE VIEW llm_eligible_documents AS
  SELECT d.*, t.body FROM documents d JOIN outlets o USING (outlet_id) JOIN document_texts t USING (document_id)
  WHERE d.status = 'live' AND d.window_expires_at > now() AND d.content_class = 'fulltext'
    AND d.ai_input = 'allow' AND o.rights_class = 'llm_input_ok' AND NOT o.summary_disabled AND NOT o.crawl_blocked;
```

Migration 0002 holds the journal triggers (D15), the role grants (§ Process layout) and the `SECURITY DEFINER`
partition functions. They follow mechanically from D13–D15, and the build writes them.
