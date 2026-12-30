# Part 03 — Architecture and data model

This part states which processes run, how the one database is built and kept, and the rules that every other part's code
follows when it reads, writes, deletes or restores rows. It holds because of rulings Q-22, Q-28, Q-33 to Q-35, Q-41 to
Q-43, Q-50, Q-51, Q-60 to Q-62, Q-65, Q-69, Q-72, Q-73, Q-78, Q-81, Q-86, Q-90 and Q-93. "O1" marks a point that no
note settles and the synthesis decided; "O2" one that the review, or the fold of its rulings, decided.

**Owned here:** the Compose project, the migrations and roles, `config/policy_defaults.toml`,
`policy_config.window_days`, the `instance_state` keys `serving_gate` and `ingested_through`, the job kinds and worker
slots, the safety records and restore gate, the document-source port, and the rules of `schema_migrations`,
`pipeline_versions`, `ingest_clock`, `instance_state`, `policy_config`, `jobs`, `schedules` and `ops_journal`.

| Term | Meaning |
|---|---|
| 0001 | `docs/design/schema/0001_init.sql`, the only definition of the schema (§3.2) |
| window | `window_days` × 24 h back from the transaction clock, as `search_window()` returns it (§3.5) |
| watermark, W | the value of `ingest_clock.seq` read in a request's snapshot (§3.4) |
| mirror row | a row of `search_docs` or `search_text`, which repeats document fields for filtering |
| fenced transaction | one whose first statement proves that its job claim is still current (§3.8) |
| safety record | a row of `ops_journal` and its copy in object storage, made before the change commits (§3.11) |
| user-state copy | the hourly dump in `userstate/` (§3.11.3) |
| gate | the restore gate: the checks and repairs of `migrate` before the API may serve (§3.11) |

## 3.1 Processes, images and network shape

One VM runs one Docker Compose project. Postgres holds all state except the files named at the end of this section.

| Service | Image | Command | Starts after | Memory limit |
|---|---|---|---|---|
| `db` | `docker/db`, built from `pgvector/pgvector:0.8.7-pg18-trixie` by digest | `postgres` with `ops/postgresql.conf` | — | none; `shm_size` 1 GiB |
| `migrate` | app image | `python -m es.ops.migrate_and_gate`, one shot | `db` healthy | — |
| `api` | app image | `uvicorn es.api:app`, 2 workers (uvloop), port 8000 | `migrate` exited 0 | 1 GiB |
| `worker` | app image | `python -m es.worker` | `migrate` exited 0 | 1.5 GiB |
| `extract` | app image | `python -m es.extract`, the extraction children of Part 04 §4.6 | — | 1 GiB (assumed) |
| `proxy` | official Caddy image by digest | Part 09 §9.5 | — | 192 MiB |

- **Base image digest:** `sha256:ab49524d18df7200b74ac9a475e1db6297fc1eb57da4c214c63d10ecc4b754fa`, on which 0001 was
  applied (17_F2 F1).
- **One app image per release** serves `migrate`, `api`, `worker` and `extract`, so the image that passed CI is the one
  that runs, and a rollback is the previous digest. Part 11 §11.3 says what the image excludes.
- **`extract`** parses untrusted HTML, so it has nothing to steal and nowhere to send it (O2): `network_mode: none`, a
  read-only root file system, all capabilities dropped, its own uid, no secret and no `/run/es` mount. Its only link is
  a Unix socket on a tmpfs volume shared with `worker`. It has no state and restarts freely.
- **Two files.** `compose.prod.yaml` has the six services, file secrets and the `journald` log driver. `compose.yaml` is
  the local stack, with no cloud credential (15_E1 D4).
- **One `api`** (Q-81). A deploy restarts it and may hold or fail requests for about 10 s (Part 09 §9.9).
- **Restarts.** Long-running services use `restart: unless-stopped`. Memory limits sit on the Python services and the
  proxy only, so the kernel kills those before Postgres.
- **Ports and networks.** Only `proxy` publishes a port. `proxy` and `api` share one private network; `db`, `migrate`,
  `api` and `worker` share another, so `proxy` and `db` have no common network (REQ-F1-07). Part 09 §9.4 owns addresses
  and firewalls.
- **Edge.** Part 09 §9.5 owns the Caddyfile. `flush_interval` stays unset, because −1 stops the proxy from cancelling
  the upstream request when a client disconnects (06_C1 F12).

**Disks.** The boot disk (20 GB) holds the OS, images, logs and the proxy's certificate state (Part 09 §9.3). The data
disk (50 GiB, mounted at `/srv`) holds `/srv/pgdata`: the whole cluster with its WAL. It is the only snapshot target,
because a crash-consistent snapshot is a valid backup only when data and WAL are captured together (06_C1 F12).

### 3.1.1 PostgreSQL

PostgreSQL 18 with `vector` 0.8.x (0.8.7 at launch) and `pg_stat_statements`. `uuidv7()` and `sha256()` are built in, so
`pgcrypto` is not installed.

| Setting | Value | Reason |
|---|---|---|
| `shared_buffers`; `effective_cache_size` | 2 GB; 5 GB | §3.13 |
| `work_mem`; `maintenance_work_mem` | 16 MB; 512 MB | the API role raises `work_mem` (below) |
| `autovacuum_max_workers`; `autovacuum_work_mem` | 2; 256 MB | 2 vCPUs |
| `max_connections` | 50 | 24 pooled at most (2 API workers × 8, plus worker 8); the rest for migrate, the hourly copy and operator commands |
| `max_wal_size`; `wal_compression` | 2 GB; `zstd` | |
| `random_page_cost` | 1.1 | SSD-class disk |
| `idle_in_transaction_session_timeout` | 30 s | no long snapshots (§3.4) |
| `log_parameter_max_length`, `log_parameter_max_length_on_error` | 0, 0 | no query text in logs (Q-28) |
| `shared_preload_libraries` | `pg_stat_statements` | |

| Role setting (migration 0002) | `es_api` | `es_worker` |
|---|---|---|
| `statement_timeout` | 5 s | 0 |
| `work_mem` | 64 MB, so GIN bitmaps stay exact (07_C2 §5) | server default |
| `max_parallel_workers_per_gather`; `jit` | 1; off | server default |

Every value is a design value; Part 09 §9.1 tunes them on the VM at M4c. **Upgrade trigger:** 19.2 has shipped and every
extension in use supports 19. Until then 18.x minor releases only (Part 09 §9.12).

### 3.1.2 Application stack

| Concern | Choice |
|---|---|
| Language | Python 3.14, hash-locked dependencies (all wheels verified, 15_E1 F3) |
| API | FastAPI on uvicorn with uvloop; Pydantic v2 models, strict, `extra='forbid'` |
| Database | psycopg 3 (async) with `psycopg_pool`; raw SQL in repository modules; numbered SQL migrations; no ORM, so `SKIP LOCKED`, snapshot transactions and pgvector expressions stay visible |
| Outbound HTTP | httpx, through the pinned clients of Part 09 §9.7 |
| Worker | one asyncio process; extraction in the `extract` service, over its socket (Part 04 §4.6) |

**Where state lives outside Postgres:** the backup bucket (§3.11), the proxy's certificate state, request logs (Part 09
§9.11) and the host's edge state (Part 09 §9.6). In-process state is limited to the query-embedding cache (Part 05 §5.3)
and the coarse throttles (Part 08 §8.5, Part 09 §9.6). All of it can be lost without losing user data.

## 3.2 The schema by reference, migrations and roles

**0001 is the only definition.** This part and every other part describe rules over its objects and never restate a
column list. SHA-256 of the file as amended for Q-73, with two comments corrected for Q-81:
`dbb717a55244a7f22b3ff5aadc90e224986e5a8353ae52f424b91ed7745bf609`.

The applied catalog (17_F2 F1, as amended) has 43 tables (40 logged, 3 UNLOGGED), 98 indexes (94 and 4), 2 views, 1
materialized view, 31 enum types, 30 foreign keys, 4 functions, 2 triggers and 31 checks. `pg_constraint` counts 29
checks on these tables and 2 that `information_schema` brings (recounted while writing this part), so a test scoped to
the schema `public` pins 29.

0001 applied three times on the pinned image in 154 to 229 ms, with no output (measured, 17_F2 section 8). The
consistency check of 17_F2 F2 compared 625 objects with the notes and left 0 unresolved. It re-runs whenever a later
change adds a column.

### 3.2.1 Tables and where their rules live

| Rules in | Tables |
|---|---|
| Part 01 §1.8 | `idempotency_records` |
| Part 02 §2.4, §2.8, §2.9 | `outlets`, `outlet_registry_versions`, `suppressions`, `audit_log`, `legal_requests` |
| Part 03 | `schema_migrations`, `pipeline_versions`, `ingest_clock`, `instance_state`, `policy_config`, `jobs`, `schedules`, `ops_journal` |
| Part 04 | `ingest_files`, `source_cursors`, `documents`, `document_texts`, `document_aliases`, `syndication_groups`, `dedup_sketches`, `dedup_review_pairs` |
| Part 05 | `embedding_spaces`, `search_docs`, `search_text`, `doc_embeddings`, `lexeme_df`, `search_sets` (UNLOGGED) |
| Part 06 | `spend_budgets`, `spend_calls`, `summaries`, `inflight_leases` (UNLOGGED) |
| Part 07 | `monitors`, `monitor_matches`, `webhook_deliveries` |
| Part 08 | `accounts`, `banned_identities`, `api_keys`, `console_sessions`, `rate_limits` (UNLOGGED), `usage_events`, `usage_daily`, `quota_counters` |

An UNLOGGED table is empty after a crash. That costs an `invalid-cursor` (`search_sets`), a fresh burst (`rate_limits`)
or a freed lease (`inflight_leases`), and nothing else.

| View or function | Contract |
|---|---|
| `search_window()` | `window_days` × 24 h as an interval; NULL when the key is missing. The only reader of the key (§3.5) |
| `listable_documents` | every `documents` column plus the computed `window_expires_at`; `status = 'live'` and inside the window |
| `llm_eligible_documents` | `documents` columns plus `body`; adds `fulltext`, `ai_input = 'allow'`, and the outlet's `llm_input_ok`, not `summary_disabled`, not `crawl_blocked` |
| `outlet_window_stats` | materialized: per outlet, the count and newest `published_at` of `listable_documents` |
| `sync_search_rows(uuid[])` | the only writer of the mirror rows' document columns after insert |
| `purge_documents(uuid[])` | the only deleter of `documents` (§3.6) |
| `forbid_mutation()` | trigger function: refuses UPDATE and DELETE on `suppressions` and `audit_log`, with two exceptions: DELETE under `app.retention_purge = 'on'`, and on `suppressions` an UPDATE that only sets the three pointer columns to NULL while a `privacy_request` or `legal_order` row that is not a lift holds the same `scope_hash` (Q-73) |

**Versions.** `pipeline_versions` holds one row per `(component, version)`; documents and dedup rows carry the
`smallint` ids. Code inserts a missing pair on start and never edits one.

### 3.2.2 The migration runner

1. The build places 0001 byte for byte at `es/db/migrations/0001_init.sql`; a test compares the SHA-256 of both files.
2. `migrate` connects as `es_owner` and takes `pg_advisory_lock` on one constant key. A second runner waits.
3. It lists `es/db/migrations/NNNN_*.sql` in order. A gap in the numbers, or an applied version whose SHA-256 differs
   from `schema_migrations.checksum`, fails the run. An absent `schema_migrations` table means nothing is applied.
4. Each unapplied file runs in one transaction together with its `schema_migrations` row. The files contain no
   transaction control. 0001 refuses to run twice; skipping it is the runner's job.
5. The lock is released and the gate follows (§3.11).

- **Owner.** `es_owner` is a superuser, because `pg_stat_statements` is not a trusted extension, and because a restore
  loads rows with triggers off (§3.11). The cluster is single-tenant; application roles are never superusers.
- **Later migrations are additive** (REQ-E1-18). Part 09 §9.9 owns expand-then-contract and its lint; Part 11 §11.7 owns
  which ticket carries which file.

| Migration | Stage | Content |
|---|---|---|
| 0001 | M0 | the whole schema |
| 0002 | M1 | roles, grants and role settings |

### 3.2.3 Roles

Until 0002 the M0 stack connects as `es_owner`. From M1:

| Role | Rights |
|---|---|
| `es_owner` | owns every object; runs migrations and the gate, and nothing else |
| `es_api` | SELECT, INSERT, UPDATE, DELETE on tables, no DDL; on `suppressions` and `audit_log` SELECT and INSERT only, plus UPDATE of the columns `origin_path`, `origin_offset` and `origin_length` of `suppressions` (Q-73); MAINTAIN on `outlet_window_stats`, which the `window_days` command refreshes (§3.5.3) |
| `es_worker` | SELECT, INSERT, UPDATE, DELETE on tables, no DDL; MAINTAIN on `outlet_window_stats`, which a refresh needs (run while writing this part) |

- Every role that reads the views needs SELECT on `policy_config`, because a function inside a view runs with the
  caller's rights (17_F2 A4).
- `es-admin` runs in the API container as `es_api` (Part 08 §8.12), so no container that serves requests holds
  `es_owner`'s password.
- Neither application role is a superuser or owns an object. `es_worker` deletes append-only rows only with `SET LOCAL
  app.retention_purge = 'on'` (§3.6).

### 3.2.4 Policy defaults and volatile state

`config/policy_defaults.toml` seeds `policy_config` with one entry per key below. Seeding runs after the migrations, and
after any user-state restore (§3.11), as `INSERT … ON CONFLICT (key) DO NOTHING` with `changed_by = 'seed'`, so an
operator's value is never overwritten. Seeding before a restore loses the operator's policy (measured, 17_F2 A4).

| Key | Seed | Rule in |
|---|---|---|
| `window_days` | 90 | §3.5 |
| `display_publisher_description`, `blurb_cap_chars`, `verbatim_guard_k` | Part 02 §2.3 | Part 02 §2.3 |
| `signup_open`, `signup_min_github_age_days`, `console_banner`, `terms_version`, `aup_version`, `privacy_version`, `secret_scanning_enabled` | Part 08 | Part 08 |
| `voyage_training_opt_out_at` | none: absent until the operator records it (Q-41) | Part 02 §2.10 |

Every later change goes through the audited operator command (Part 02 §2.3, Part 08 §8.12); the restore gate applies a
`restrict_policy` record through that command's write function, without the ruling check or a new record (§3.11.1).

`instance_state` is volatile: it is neither audited nor in the user-state copy.

| Key | Value | Rule in |
|---|---|---|
| `serving_gate` | `{"state": "open" \| "closed", "reason": text, "at": time}` (shape O1) | §3.11 |
| `userstate_copy`, `restored` | the number of the last user-state copy started; `{"at": time, "copy": number}` between a restore and the next open gate (O2) | §3.11 |
| `ingested_through` | the newest `crawled_at` for which ingest is complete (Part 04 §4.3) | §3.4 |
| `monitor_eval_through`, `monitor_eval_at` | seeded `0` and `null` | Part 07 §7.2 |
| `voyage_free_tokens_remaining` | integer | Part 04 §4.12 |
| `llm_vendor_block` | the time it was set | Part 06 §6.10 |

## 3.3 Document identity and restore-stable ids

An id that a client may hold must come out the same when the same capture is ingested again, for example after a
restore. Such ids are derived; all others are `uuidv7()` and survive through the user-state copy (§3.11).

| Id | Milliseconds field | Hashed name (UTF-8) |
|---|---|---|
| `document_id` (CC-NEWS) | `crawled_at` of the document's first capture | `"doc:" ‖ url_key` |
| `document_id` (Episteme) | — | Episteme's own id, kept unchanged |
| `match_id` | the first 48 bits of `document_id` (O1) | `"mtc:" ‖ monitor_id ‖ document_id` (O1: lower-case hyphenated text forms) |
| `outlet_id` | the constant 1796083200000, 2026-12-01T00:00:00Z (O1) | `"src:" ‖ domain` |

**Construction.** A UUIDv7: 48 bits of Unix milliseconds, version 7, 12 bits, variant `10`, 62 bits. The 74 free bits
are the first 74 bits of SHA-256 of the name, most significant first: 12 into the first field and 62 into the second.

| Test vector (derived; synthetic) | Value |
|---|---|
| `url_key` | `example.com/a` |
| `url_key_hash` = the first 16 bytes of SHA-256(`url_key`) | `036cbe16b0015b0a30d733ca981c8ebb` |
| `document_id`, crawled 2026-12-01T00:00:00Z | `01a22ee6-b000-7f77-bb69-9cbe1719c2da` |
| `outlet_id` for `example.com` | `01a22ee6-b000-78fd-ad65-f75b35866f1e` |
| `match_id` of monitor `01a23267-e780-7a59-a3ff-0238e38acf3f` and that document | `01a22ee6-b000-727e-ac97-d06ffcf11e08` |

- **Identity** is the unique `documents.url_key_hash`. Part 04 §4.8 owns the canonicalization that yields `url_key`.
- **The first stored capture fixes the id.** An earlier capture that arrives later, as in a backfill, lowers
  `first_seen_at` and never changes `document_id`. A cold rebuild (§3.11) reads files in another order, so a document
  captured more than once can get a different id there: 2 of 4,787 documents were (measured, 08_C3; Part 04 §4.9).
- **Aliases.** `document_aliases` maps a retired id to its survivor. A read of an alias answers with the survivor and
  the notice `document-merged` (Part 01 §1.6). Aliases cascade when the survivor is deleted; ids are never reassigned.

**Merge.** An Episteme observation whose `url_key` matches a stored CC-NEWS document produces one survivor with
Episteme's id, in one fenced transaction (steps O1, locks and step 3's flag O2):

```text
0  take the rights lock shared (Part 02 §2.8), then one clock value (§3.4)
1  lock the stored row by url_key_hash FOR UPDATE; read its first_seen_at, its aliases and its matches; re-read the
   active suppressions and the outlet's flags
2  free the key: set the stored row's url_key_hash to the first 16 bytes of SHA-256("merged:" ‖ document_id)
3  insert the Episteme document (first_seen_at = the earlier of the two; the stored row's group, is_group_canonical
   false with a group and true without), its text, search rows
4  move monitor_matches and document_aliases from the stored id to the survivor
5  purge_documents([stored id]); insert document_aliases(stored id → survivor, reason 'merged')
6  publish the survivor with the clock value of step 0; the embed stage writes its vector (Part 04 §4.12)
```

Step 4 keeps the monitor seen-set, so a merge re-delivers nothing. With step 3's flag, step 5 leaves exactly one
canonical: it elects an heir when the stored row was canonical, and touches nothing when it was not.

## 3.4 The ingest clock, snapshots and frozen sets

**The clock.** `ingest_clock` is one row. A transaction that makes documents visible, or changes what a search may
return for them, first takes `n` values:

```sql
UPDATE ingest_clock SET seq = seq + $n RETURNING seq;
```

The documents get the values `(seq − n, seq]` as `ingest_seq`; a document dropped from its batch (§3.10) leaves its
value unused. The row lock is held to commit, so the order of values is the order of commits (measured, 06_C1 F11). One
lock order holds everywhere (O2): the job fence, the rights lock (Part 02 §2.8), the clock, then document rows. That
gives the guarantee every reader relies on:

> A reader that reads W in its snapshot sees every document with `ingest_seq ≤ W`, and no later commit can take a
> value at or below W.

| Takes clock values | Does not |
|---|---|
| publication (`pending` → `live`) | a removal, `ai_off` or `blurb_off`: they only shrink results |
| a late vector (§3.5) | retention and purge |
| a material re-capture that replaces text and vector (O1; REQ-C2-20 needs it) | a change of `window_days` |
| a lift that makes a stored document live again (O1) | dedup group changes of already live documents, which travel with the publication that causes them |

**Retrieval.** Search, similar documents and Ask's retrieval each use one snapshot. A hybrid request runs its two legs
on it at the same time (Q-78):

```sql
-- first connection
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT seq, now() - search_window() AS window_start, pg_export_snapshot() FROM ingest_clock;  -- W, the bound, the snapshot
-- lexical leg, then (after the join) rerank inputs (§3.10)
COMMIT;

-- second connection, while the first is open
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET TRANSACTION SNAPSHOT '<the exported id>';        -- before any query
-- dense leg, with the same $lo as a parameter
COMMIT;
```

- `seq` is `read_model_watermark`; `window_start` is `freshness.window_start` and the lower bound of `published_at`
  (§3.5). Both are read once, on the first connection: `now()` differs between two transactions, so the second never
  calls `search_window()`. `freshness.ingested_through` is `instance_state.ingested_through`, read in the same snapshot.
- **The second connection** is taken only when one is free at once. Otherwise the dense leg runs on the first connection
  after the lexical one, over the same snapshot and with the same result (O2, Part 05 §5.1.3). The same rule holds when
  the import fails. Export, import and an import after the exporter ended were run on the pinned image (O2): both
  connections read the older clock after a commit in between, and the late import is refused.
- **No external call runs while the snapshot is open.** The query embedding completes before `BEGIN`; rerank and Claude
  calls start after the first `COMMIT` (Part 05 §5.1.3). A snapshot held through a vendor call would hold back vacuum
  for its length.
- **After retrieval,** one READ COMMITTED transaction writes the frozen set and hydrates page 1 from
  `listable_documents`. A document removed since the snapshot drops out, so a result can shrink and never grow.
- A single-document read returns the clock value of its own statement's snapshot.
- Latency budgets are Part 05 §5.12's.

**Frozen sets** (`search_sets`, UNLOGGED). A first page stores at most 100 ids and scores with W, the served mode, the
notices, the parameter hash and, for similar documents, the anchor. Part 05 §5.7 owns the contents.

| Rule | Value |
|---|---|
| Lifetime | 30 minutes from creation (configuration; REQ-D2-10) |
| Cursor binds | `set_id`, rank, parameter hash; the row's `account_id` must equal the caller's |
| Missing, expired or mismatched set | `invalid-cursor` (Part 01 §1.7) |
| Purge | every 5 minutes; a crash empties the table |

## 3.5 Document lifecycle, the window and read predicates

### 3.5.1 States

| From | Event | To | In the same transaction |
|---|---|---|---|
| none | admitted observation (Part 04 §4.13) | `pending` | `documents`, `document_texts` (full text only), `search_text` and `search_docs` with `listable = false`, dedup rows, counters, resume point |
| `pending` | the embed stage writes the vector (Part 04 §4.12) | `live` | the clock (§3.4), `ingest_seq`, `indexed_at`, `doc_embeddings`, `search_docs.space_id` and `code`, `sync_search_rows` |
| `pending` | no vector 6 h (assumed) after the first embed job of its run was enqueued (below), or `embed_failed_at` set; `rights_signals` not NULL | `live`, lexical only | the clock, `ingest_seq`, `indexed_at`, `sync_search_rows` |
| `live` without a vector | the vector arrives late | `live` | the clock, a new `ingest_seq`, the vector columns |
| `pending`, `live` | `remove` suppression (§3.6) | `removed` | `removed_at`, `sync_search_rows`, summary deletion |
| `removed`, not purged | lift | `live`, or `pending` if it never had an `ingest_seq` | the clock if live, `sync_search_rows` |
| any | outside the window (§3.6), or removed and purged | row deleted | `purge_documents` |

- A `live` row always has an `ingest_seq` (CHECK); the column is unique.
- A row whose `rights_signals` is NULL is never chosen by the embed stage or the sweep and never published (Part 02
  §2.5); it is counted and alerts.
- **The 6-hour sweep** lets search work through an embedding outage. Its age is the `created_at` of the first `embed`
  job of the document's run (O1, Q-107): 0001 stores no ingest time, and `first_seen_at` is the capture time, which a
  backfill would exceed at once. A job that ends without a vector and is followed by a new one, from the sweep or from
  a recapture that rewrites the text, does not restart the age, so a document caught in an outage or behind a refused
  key is still published 6 hours after its first job. Only the operator's cancel of a job starts a new run.
  `search_docs_unembedded` finds the backlog. A late vector bumps `ingest_seq`, so monitors evaluate the
  document again; the seen-set stops a second match.
- A teaser-only document has no `document_texts` row and is embedded on title and declared description. Every admitted
  document is embedded, whatever its `ai_input` (Q-35). Part 04 §4.10 sets the rights columns.
- **Denial is not removal.** `ai_input = deny` keeps a document out of Claude prompts (Part 02 §2.5) and changes nothing
  in search.

### 3.5.2 The registry load

The loader reads a registry file, inserts one `outlet_registry_versions` row with its SHA-256 and row count, and upserts
`outlets` by `domain`. Each row states `scope`, `rights_class` and `in_scope` explicitly; a row without a class refuses
the whole file, because the columns have no default. The seed file round-trips 439 rows, 426 of them in scope; Q-51
freezes that set, so a later version may only deny or tighten (Part 02 §2.4).

A change that tightens an outlet (`metadata_only`, `crawl_blocked`, `summary_disabled`, `blurb_off`, `in_scope = false`)
runs in one transaction that takes the rights lock exclusively first (Part 02 §2.8): the outlet row, the re-resolved
`ai_input` of its documents, `sync_search_rows`, deletion of their summaries, one `audit_log` row and, from M4c, one
`restrict_outlet` safety record (§3.11.1), whose failed upload rolls the transaction back.

### 3.5.3 The window

`policy_config.window_days` (default 90, range 30 to 90 by CHECK) is the searchable window in days (Q-43). No expiry is
stored on any row.

- **One reader.** `search_window()` converts it to hours, so its length does not move with daylight saving. In a filter
  it is called as a scalar subquery: a bare call runs once per row (81 to 84 ms against 16 to 17 ms for the dense leg on
  50,000 rows; measured, 17_F2 A2).
- **Once per request.** A request reads `now() - search_window()` with the clock, in one snapshot, and uses that one
  value for the retrieval bound, `freshness.window_start` and `window-clamped`. Nothing caches it.
- **`published_at` is the window date.** Admission rejects a document whose date fails the rules of Part 04 §4.7, so no
  fallback date exists.

| Place | Rule |
|---|---|
| Candidate queries on `search_docs`, `search_text` | `listable AND published_at >= $lo`, `$lo` = the later of `window_start` and the request's own bound |
| Reads by id, hydration, polls, webhook payloads, summaries | through `listable_documents` or `llm_eligible_documents` |
| Monitor sweep | `listable_documents`, plus the 30-day match bound (Part 07 §7.1) |
| Admission (Part 04 §4.5) | `published_at + search_window() > now() + 1 h` |
| Backfill (Part 04 §4.14) | the last `window_days` of files |
| Retention (§3.6) | `published_at <= now() - search_window()` |
| API field | `window_expires_at`, a computed column of `listable_documents` |

| Event | Effect |
|---|---|
| `window_days` is shortened | one row update. Documents past it are hidden on every path in the next transaction, with no row rewritten (measured, 17_F2 A4), and deleted within 7 days. Their deletion cannot be undone |
| `window_days` is lengthened | stored documents show again until they are deleted; deleted ones do not return |
| the key is missing | reads show nothing, retention deletes nothing, `migrate` and the API refuse to start |
| a value outside 30 to 90, or not a number | refused by the CHECK. A lower floor needs an operator ruling and a migration (Q-43) |

The audited command that changes the key also refreshes `outlet_window_stats` (CONCURRENTLY, in the same transaction),
because that view is the one stored count. A scheduled job refreshes it too (§3.8). The ladder that decides when to
shorten is Part 10 §10.2. Evaluation databases may replace `search_window()` to fix the clock (Part 10 §10.6); the
product database never does.

### 3.5.4 Who may read what

| Reader | Relations |
|---|---|
| Candidate generation (both legs, similar, Ask, dry run) | `search_docs`, `search_text` with `listable` and the window bound; `doc_embeddings` by candidate id |
| Hydration, documents by id or URL, copies, polls, webhook payloads | `listable_documents` |
| Prompt builder, summary input, summary validity | `llm_eligible_documents` |
| Rerank input builder only (Part 05 §5.1.3) | `document_texts` joined to `listable_documents`: Q-63 lets every listable document be reranked |
| Ingest, embedding, dedup, retention, gate | `documents` and its side tables directly |

A lint over the read and prompt modules accepts only `search_docs`, `search_text`, `listable_documents` and
`llm_eligible_documents` as sources of article rows, with the rerank input builder as its one named exception (O1: the
notes give the rerank body no reader). `outlets`, `outlet_window_stats`, `document_aliases`, `doc_embeddings`,
`embedding_spaces` and `lexeme_df` hold no article text and are free to read. The `lexeme_df` rebuild and the
late-vector backlog are the only unbounded queries on the search tables, and they serve no request.

**One writer of the mirror.** `sync_search_rows(ids)` runs in the transaction that changes a document's status, rights,
publication date, outlet or group. `listable` means `status = 'live'` and nothing else; time is never mirrored, so
neither retention nor a window change needs a call. A lint rejects any other UPDATE of the mirrored columns. `space_id`
and `code` are not mirrored; the embed stage writes them.

## 3.6 Retention, removal and purge

### 3.6.1 What is deleted, when and by which job

Periods are upper bounds. Part 02 §2.12 is the legal schedule; this table is its implementation.

| Rows | Rule | Job (§3.8) |
|---|---|---|
| `documents` and everything that cascades | `published_at <= now() - search_window()`, through `purge_documents`, at most 5,000 ids a batch until none is left | `retention`, daily |
| `documents` with `status = 'removed'` | always within 24 h of `effective_at` | `purge_removed`, every 15 min |
| `dedup_sketches`; `dedup_review_pairs` | 7 days; 30 days | `retention` |
| `monitor_matches`; `webhook_deliveries` (terminal states) | 30 days | `retention` |
| `usage_events` | rolled into `usage_daily`, then deleted at 35 days | `retention` |
| `quota_counters` | 35 days | `retention` |
| finished `jobs` | 7 days after `finished_at` | `retention` |
| `ingest_files` | 104 days after `listed_at` (97 + 7), and only when no document references the file | `retention` |
| `ops_journal` | 13 days after its upload (§3.11) | `retention` |
| `search_sets`, `idempotency_records`, expired `inflight_leases` | at `expires_at` | `expire_short`, every 5 min |
| `console_sessions` | at `expires_at` | `purge_sessions`, every 15 min |
| `rate_limits`; `banned_identities` | 48 h idle; at `expires_at` | `purge_limits`, hourly |
| `spend_calls`, `spend_budgets`, `usage_daily` | 13 months | `retention` |
| lifted `suppressions` with their lifts, `audit_log`; closed `legal_requests` | 3 years | `retention_monthly`, under the retention flag |

- **The order in `retention`:** documents first, then `ingest_files`, then the rest. Each step and each batch commits on
  its own behind the job fence, so a killed run resumes.
- **The 97-day bound.** The window is at most 90 days by CHECK and the job runs daily, so deletion follows expiry well
  within 7 days. After its last batch the job alerts if any `published_at` is older than 97 days, and it fails with an
  alert, deleting nothing, when `search_window()` is NULL.
- **Cost** (measured on the pinned image, 17_F2 F4 and A4): 5,000 documents in 0.4 s; 9,627 documents in 2 batches in
  1.3 s. The plan is an index scan of `documents_published`, which covers every status. Vectors are unpartitioned,
  because launch has no ANN index and the vacuum cost that justified partitions came from one (15_E1 §5 item 2);
  partitions return only with REQ-C2-26.

### 3.6.2 `purge_documents`

The function deletes the given documents and, by cascade, their rows in nine tables: `document_texts`,
`document_aliases`, `dedup_sketches`, `dedup_review_pairs`, `search_docs`, `search_text`, `doc_embeddings`, `summaries`
and `monitor_matches`. Every referencing column is index-leading, so each cascade is an index lookup.

Groups are kept whole first. A group whose canonical document leaves gets an heir: not removed before removed, inside
the window before outside, then the earliest `published_at`, `crawled_at` and `document_id`. An empty group is deleted,
member counts are recomputed, and the heirs are synced. The group's foreign key is deferred to commit. A second call
with the same ids does nothing.

### 3.6.3 Removal

Part 02 §2.8 owns what a suppression means and which rows are active. The storage transaction is:

```text
0  take the rights lock exclusively (Part 02 §2.8)
1  insert the suppressions row; copy origin_path, origin_offset and origin_length from documents and ingest_files
   only for scope document or url_key and never for basis privacy_request or legal_order (CHECKs; Q-69), nor while an
   active row of those bases holds the same scope_hash. For those bases, set the pointer of every other row with the
   same scope_hash to NULL, with one audit_log row each (Q-73)
2  resolve the scope to document ids: scope_hash to url_key_hash; host and host_prefix over documents.url_key
3  remove: status = 'removed', removed_at = now(); ai_off: ai_input = 'deny', basis 'suppression';
   blurb_off: blurb_allowed = false; the declared description stays stored and is never shown (Q-88, Part 02 §2.8)
4  delete the summaries in scope (remove, ai_off); sync_search_rows(ids)
5  insert the audit_log row
6  unless the row is a lift, save its safety record (§3.11, from M4c); a failed upload rolls the transaction back,
   unless the operator gave --mirror-later
```

- A lift is a new row. Every row outlives the content: `scope_hash` blocks re-ingest; the pointer, where allowed, is
  what put-back reads.
- **Put-back,** a lift after the purge, re-reads one WARC record from the pointer (Part 04 §4.11) and mints the same id
  (§3.3).
- **Nightly check.** `suppression_check` compares flags with the active rows and repairs in the restrictive direction
  (Part 02 §2.8).

## 3.7 Dedup storage, and what Postgres never stores

| Structure | Storage | Cost (measured, 06_C1 F6) |
|---|---|---|
| Simhash | `documents.simhash64` with four expression B-trees on its 16-bit blocks, over the whole window. Any pair within Hamming distance 3 shares a block | 51 B a document |
| MinHash, only while rung 3 is on (off at launch, Part 04 §4.9) | `dedup_sketches.minhash_bands`, 16 band hashes, GIN, kept 7 days | 1,070 B a document |
| Exact duplicate | `documents.body_sha256` of the normalized body | in the row |
| Review pairs, the same | `dedup_review_pairs`, 30 days, never linked | one row a pair |
| Groups | `syndication_groups` with a canonical document; `syndication_group_id` and `is_group_canonical` on the document | about 10 B a document (assumed) |

The ladder, its thresholds and what each rung writes are Part 04 §4.9's.

**The body** is `text` in `document_texts`, one row per full-text document, TOAST-compressed with pglz (3,299 B a row
against 3,522 B with lz4; measured, 06_C1 F2). The side table keeps the `documents` heap small. Re-extraction reads the
archive again through `origin_file_id`, `origin_offset` and `origin_length`.

| Never in Postgres | Where it is instead |
|---|---|
| HTML, or a WARC record | the public archive, by pointer |
| article text outside `document_texts` (apart from the text vectors, the declared description and the title) | — |
| a key or webhook secret | SHA-256 of keys; webhook secrets are derived (Part 07 §7.5) |
| a GitHub token, email address or profile | nowhere (Part 08 §8.11) |
| a raw IP address | an HMAC in `rate_limits` (Part 08 §8.5); request logs (Q-28) |
| prompt text, thinking, an Ask answer | nowhere, except the 24 h `idempotency_records.response` (Q-65) |
| query text | `monitors.q` with its derived `query_tsq` and vector; the 24 h idempotency response; request logs outside Postgres (Q-28) |

## 3.8 The job queue and schedules

One table (`jobs`), one worker process, no broker. A job is found by its natural key, claimed with a lease, and commits
its effects only while its claim is current.

| State | Meaning |
|---|---|
| `queued` | waiting; `run_after` delays it |
| `running` | claimed: `generation` is the claim's number, `lease_expires_at` its end |
| `succeeded` | finished; the last effects and this state commit together |
| `failed` | a permanent error (for example a changed WARC object); not retried (O1) |
| `dead` | `max_attempts` (8) claims used, by lost leases or retryable errors; alerts. An operator requeue resets `attempts` to 0 |
| `cancelled` | set by an operator; the running holder's next fence fails |

**Enqueue** is a no-op when the key exists. The enqueuing transaction also runs `NOTIFY jobs`.

```sql
INSERT INTO jobs (kind, natural_key, priority, run_after, payload)
VALUES ($kind, $key, $priority, $run_after, $payload)
ON CONFLICT (kind, natural_key) DO NOTHING;
```

**Claim**, one statement per free slot, with the slot's kinds:

```sql
UPDATE jobs SET state = 'running', generation = generation + 1, attempts = attempts + 1, lease_owner = $worker,
       lease_expires_at = now() + $lease, updated_at = now()
WHERE job_id = (SELECT job_id FROM jobs WHERE state = 'queued' AND run_after <= now() AND kind = ANY ($kinds)
                ORDER BY priority, run_after FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING job_id, kind, payload, generation;
```

**Fence.** Every transaction that commits a step's effects starts with the fence, and rolls back when it touches 0 rows.
The same statement in its own transaction is the heartbeat, every third of the lease.

```sql
UPDATE jobs SET lease_expires_at = now() + $lease, updated_at = now()
WHERE job_id = $job AND generation = $generation AND state = 'running';
```

**Finish** sets `succeeded` and `finished_at` with the same predicate, in the transaction of the last effects. A
retryable error runs the reaper's SET list below with the fence's predicate, so it ends in `queued` with a backoff or,
at `max_attempts`, in `dead`; it also sets `last_error` (an error class and code, never article or query text).

**Reaper**, every 15 s (assumed):

```sql
UPDATE jobs SET state = CASE WHEN attempts >= max_attempts THEN 'dead'::job_state ELSE 'queued'::job_state END,
       finished_at = CASE WHEN attempts >= max_attempts THEN now() END, lease_owner = NULL, lease_expires_at = NULL,
       run_after = now() + least(interval '30 seconds' * 2 ^ (attempts - 1), interval '1 hour'), updated_at = now()
WHERE state = 'running' AND lease_expires_at < now();
```

| Constant | Value (assumed unless noted) |
|---|---|
| Lease | 5 min; 15 min for `retention` |
| Backoff | 30 s × 2^(attempts − 1), at most 1 h, ±20% jitter on application retries |
| `max_attempts`; default priority | 8; 100 (0001) |
| Wake-up | `LISTEN jobs`, with a 5 s poll as the fallback (06_C1 D11) |
| Revisit when | more than 100,000 jobs a day |

**Schedules.** The scheduler loop locks due rows of `schedules` with SKIP LOCKED, enqueues kind and payload under the
natural key `<name>:<period start, RFC 3339 UTC>`, and moves `next_run_at` by `every` until it lies in the future, all
in one transaction. Each period fires once; after downtime only the most recent missed period runs.

**Resident loops** are not jobs, because a busy slot must not delay them (O1): the scheduler, the claim loop, the
reaper, the delivery claim, the retry of safety records not yet uploaded (§3.11), and the worker half of the ops check
(Part 09 §9.11). Only one worker process runs; the queue stays correct if a second one starts during a deploy, since
every effect is fenced or idempotent.

### 3.8.1 Job kinds and worker slots

| Slot (size) | Kind | Natural key; cadence; priority | Work defined in | Stage |
|---|---|---|---|---|
| ingest (1) | `ccnews_list` | schedule, hourly at :20; 10 | Part 04 §4.3 | M0 |
| | `ingest_file` | the WARC path; enqueued per new file; 10 live, 100 backfill | Part 04 §4.4, §4.13 | M0 |
| | `reingest_record` | `<suppression id>` | Part 04 §4.11 | M1 |
| embed (1) | `embed` | `embed:<first document_id>:<n>` (Part 04 §4.2) | Part 04 §4.12 | M0 |
| | `embed_stall` | schedule, every 15 min (assumed) | §3.5: the 6-hour sweep | M1 |
| | `monitor_embed` | schedule, hourly (assumed); in this slot so that it never delays the sweep (O1) | Part 07 §7.1 | M4a |
| monitors (1) | `monitors_eval` | schedule, every 60 s | Part 07 §7.2, §7.5 | M4a |
| deliveries (4) | — | no `jobs` row: the slots claim `webhook_deliveries` | Part 07 §7.5 | M4a |
| maintenance (1) | `retention`; `retention_monthly` | 03:00 UTC daily; the 1st, 04:00 UTC | §3.6 | M1 |
| | `purge_removed` | every 15 min | §3.6 | M1 |
| | `expire_short`; `purge_sessions`; `purge_limits` | every 5 min; every 15 min; hourly | §3.6 | M1, M4b, M1 |
| | `suppression_check` | nightly, 02:00 UTC (assumed) | §3.6; Part 02 §2.8 | M1 |
| | `lexeme_df`; `outlet_stats` | daily; hourly (assumed) | Part 05 §5.2; §3.5 | M1 |
| | `budget_pacing` | 00:00 UTC daily, and on a cap change | Part 06 §6.10, Part 05 §5.11 | M1 |
| | `spend_sweep` | every 60 s (assumed) | Part 06 §6.9 | M3 |
| | `quota_check` | 03:30 UTC daily | §3.9; Part 08 §8.6 | M3 |
| | `summary_sweep` | nightly | Part 06 §6.8 | M3 |
| | `key_expiry` | daily | Part 08 §8.3 | M1 |

- **The `embed` key carries a counter** (O1), because a finished row is kept for 7 days and the bare key would refuse a
  second attempt at the same first document until then. It is one more than the largest suffix among that document's
  terminal embed jobs, or 0 with none (O2): a count would fall when the purge deletes rows and repeat a live key.
- A new kind needs a row here. A slot is a concurrency limit, not a priority.

## 3.9 Storage rules for quotas, spend, caches, monitors, idempotency and keys

Values, order of checks and problem responses belong to the part named. This section fixes the statements that make each
store correct under concurrency.

### 3.9.1 Daily quotas (`quota_counters`; Part 08 §8.6)

```sql
INSERT INTO quota_counters (account_id, quota, window_start, used) VALUES ($account, $quota, $day, 1)
ON CONFLICT (account_id, quota, window_start) DO UPDATE SET used = quota_counters.used + 1
WHERE quota_counters.used < $limit RETURNING used;                      -- no row: refused
UPDATE quota_counters SET used = used - 1
WHERE account_id = $account AND quota = $quota AND window_start = $day AND used > 0;   -- refund (Part 08 §8.6)
```

- Each statement runs in autocommit, before and after the handler; `$day` is 00:00 UTC. A limit of 0 is refused before
  the insert. `rate_minute` never reaches the table (CHECK); it lives in `rate_limits`.
- **The ledger.** Every served authenticated call, and every summary 409 after its own paid call (Part 06 §6.8), appends
  one `usage_events` row with no query text. `called_at` is the
  admission time, so the event and the counter fall on the same UTC day (O1).
- **The rebuild** (`quota_check`, and the gate after a restore) recomputes a day's counters:

```sql
SELECT u.account_id, u.quota, count(*) AS used FROM (
  SELECT account_id, quota FROM usage_events
   WHERE called_at >= $day AND called_at < $day + interval '1 day' AND quota IS NOT NULL
  UNION ALL
  SELECT account_id, 'search_daily'::quota_class FROM usage_events              -- an Ask charges both (S-62)
   WHERE called_at >= $day AND called_at < $day + interval '1 day' AND quota = 'ask_daily'
  UNION ALL
  SELECT account_id, 'rerank_daily'::quota_class FROM spend_calls               -- S-63
   WHERE created_at >= $day AND created_at < $day + interval '1 day'
     AND feature = 'rerank' AND state = 'settled' AND account_id IS NOT NULL
) u JOIN accounts USING (account_id) GROUP BY u.account_id, u.quota;           -- skips deleted accounts
```

The nightly check compares the closed day and alerts beyond the drift bound of Part 08 §8.6. It does not rewrite
counters.

### 3.9.2 Spend (`spend_budgets`, `spend_calls`; Part 06 §6.9, Part 05 §5.11)

Amounts are integer micro-USD. `period_start` is the UTC day for the `_day` budgets and the first of the month for the
others. `budget_pacing` creates the rows; the first reservation that finds its row missing inserts it (Part 06 §6.10).

**Claude: reserve, then call, then settle.**

```sql
-- one transaction; the application requires one row per named budget and committed + reserved + worst <= cap on each.
-- DAY is (now() AT TIME ZONE 'UTC')::date, MONTH is date_trunc('month', now() AT TIME ZONE 'UTC')::date, in this SQL
SELECT budget, period_start, cap_micro_usd, committed_micro_usd, reserved_micro_usd FROM spend_budgets
WHERE (budget, period_start) IN (('llm_day', DAY), ('llm_month', MONTH), ('variable_month', MONTH))
ORDER BY budget, period_start FOR UPDATE;
UPDATE spend_budgets SET reserved_micro_usd = reserved_micro_usd + $worst
WHERE (budget, period_start) IN (('llm_day', DAY), ('llm_month', MONTH), ('variable_month', MONTH));
INSERT INTO spend_calls (call_id, provider, feature, state, reserved_micro_usd, budgets, model)
VALUES ($call, 'anthropic', $feature, 'reserved', $worst, ARRAY['llm_day','llm_month','variable_month'], $model);
```

A short count or a cap overrun rolls the whole transaction back: a multi-row update can otherwise succeed in part
(measured, 06_C1 F11). Locks are taken in name order, so reservations cannot deadlock.

Settlement, release and the sweep first run the same ordered `SELECT … FOR UPDATE` over the call's budgets and periods,
so they cannot deadlock with a reservation either. Settlement then updates the `spend_calls` row
`WHERE state = 'reserved'` and touches the budgets only when one row changed, so it applies once:
`reserved −= reserved amount`, `committed += settled amount`, on the rows named in `budgets` for the periods of
`created_at`, computed with the expressions above over `created_at`. Reservation and settlement therefore name the same
rows around 00:00 UTC. The sweep settles one call per transaction, so one bad row cannot block the rest. A call that was
not billed is `released` at 0; one whose outcome is unknown, or a reservation older than its deadline + 60 s, is
`orphaned` at the reserved amount (O1 for `released`). Part 06 §6.9 owns the amounts.

**Voyage: check, then commit.** Before a call a read checks `voyage_day`, `voyage_month` and `variable_month`. After it
one transaction locks those rows in name order, adds the actual cost to `committed`, and inserts a `settled`
`spend_calls` row with the tokens (`orphaned` after a timeout, Part 05 §5.11). A batch of documents from an open
backfill is committed to `voyage_month` and `variable_month` only, and its `budgets` column names those two (Part 04
§4.14), so a backfill never uses up the day's allowance for live traffic. Every Voyage call writes its row, because
`rerank_daily` is rebuilt from them (S-63) and REQ-C2-16 compares the ledger with reported tokens. A reservation would
cost two writes for a fraction of a cent.

**Never in `spend_calls`:** prompt text, query text, article text. `document_ids` and `document_ai_input` record which
documents a Claude call carried.

### 3.9.3 The summary cache (`summaries`; Part 06 §6.8)

Validity, the states and what ends each are Part 06 §6.8's. Text exists exactly when the state is `ready` (CHECK). The
claim of the single-flight row is one statement:

```sql
INSERT INTO summaries AS s (document_id, state, lease_expires_at, owner_request_id, source_sha256, model,
                            prompt_version, guard_version)
VALUES ($doc, 'generating', now() + $lease, $request, $sha, $model, $prompt, $guard)
ON CONFLICT (document_id) DO UPDATE SET state = 'generating', lease_expires_at = excluded.lease_expires_at,
  owner_request_id = excluded.owner_request_id, source_sha256 = excluded.source_sha256, model = excluded.model,
  prompt_version = excluded.prompt_version, guard_version = excluded.guard_version, text = NULL, generated_at = NULL,
  spend_call_id = NULL
WHERE (s.state = 'generating' AND s.lease_expires_at <= now())
   OR (s.state <> 'generating' AND (s.source_sha256, s.model, s.prompt_version, s.guard_version)
       IS DISTINCT FROM (excluded.source_sha256, excluded.model, excluded.prompt_version, excluded.guard_version))
   OR (s.state = 'failed' AND s.generated_at <= now() - interval '7 days')
RETURNING document_id;                                                  -- no row: someone else holds it, or it is valid
```

Completion sets the state, `generated_at` and, for `ready`, the text, `WHERE document_id = $doc AND state = 'generating'
AND owner_request_id = $request`, so a holder whose lease was taken over writes nothing. The lease is the summary
deadline plus 10 s (Part 06 §6.8).

### 3.9.4 Monitor state (Part 07)

Matches, the seen-set and the sweep cursor `instance_state.monitor_eval_through` commit together; the rules are Part 07
§7.1, §7.2 and §7.5 and REQ-C1-25. The match window (30 days) equals the match retention, so the seen-set is complete.

### 3.9.5 Idempotency records (Part 01 §1.8)

```sql
INSERT INTO idempotency_records AS r (account_id, scope_hash, fingerprint, created_at, expires_at)
VALUES ($account, $scope, $fingerprint, now(), now() + interval '2 minutes')
ON CONFLICT (account_id, scope_hash) DO UPDATE SET fingerprint = excluded.fingerprint,
  created_at = excluded.created_at, expires_at = excluded.expires_at, status_code = NULL, response = NULL
WHERE r.expires_at <= now()
RETURNING created_at;                                                   -- no row: read the record and decide
UPDATE idempotency_records SET status_code = $status, response = $response, expires_at = created_at + interval '24 hours'
WHERE account_id = $account AND scope_hash = $scope AND created_at = $claimed AND status_code IS NULL;
```

For EP-08 and EP-14 the second statement is the last one of the transaction that creates or rotates, which rolls back
when it changes 0 rows; a crash or a lost claim therefore leaves either both or neither (O2). EP-05 and EP-06 complete
after their vendor call, in their own transaction.

A record never lives past `created_at` + 24 h (CHECK). A status without a response, or the reverse, is refused. A
replayed response that returned a webhook secret re-derives it. `expire_short` deletes rows at `expires_at`.

### 3.9.6 API keys (Part 08 §8.3)

A key is `esk_`, 43 characters of the alphabet `0-9A-Za-z` (256 random bits) and a 6-character checksum: the CRC32 of
the 43 characters in base 62, left-padded with `0`. It has 53 characters.

| Use | Value |
|---|---|
| Scanner pattern | `\besk_[0-9A-Za-z]{49}\b` |
| Display prefix | the first 12 characters |
| Stored | `secret_sha256`, the SHA-256 of the whole key's UTF-8 bytes; never the key |
| Malformed key, or wrong checksum | 401 before any SQL statement |

| Test vector (synthetic; it can never be issued) | Value |
|---|---|
| Body | `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefg` |
| Checksum; display prefix | `37cCQ0`; `esk_01234567` |
| SHA-256 | `043a463f15aa19828c3dcb5552e37f1c146e54c2fdf3de2c9b867037a6a67af5` |

Revocation reasons are the CHECK list of `api_keys.revoked_reason`. Nothing caches a key, so a revocation holds from the
next request.

## 3.10 Published query shapes in 0001's names

The notes published their statements in names that 0001 replaced. Each stands once in 0001's names, here or where the
table says, and has an integration test that runs it (REQ-F2-13). 17_F2 F3 and A4 ran 47 shapes on a synthetic corpus of
50,000 documents; their times are not targets. The `$names` are bind parameters. §3.4 reads the clock and the window
bound.

**Similar anchor, hydration, copies, `copy_count`, prompt reads:**

```sql
SELECT d.document_id, d.syndication_group_id, e.space_id, e.emb
FROM listable_documents d LEFT JOIN doc_embeddings e USING (document_id) WHERE d.document_id = $self;
SELECT d.*, o.name AS outlet_name, o.domain, o.blurb_off
FROM listable_documents d JOIN outlets o USING (outlet_id) WHERE d.document_id = ANY ($ids);
SELECT document_id, outlet_id, published_at FROM listable_documents
WHERE syndication_group_id = $group AND document_id <> $self ORDER BY published_at, document_id LIMIT 20;
SELECT syndication_group_id, count(*) FROM search_docs
WHERE listable AND published_at > now() - (SELECT search_window()) AND syndication_group_id = ANY ($groups) GROUP BY 1;
SELECT document_id, title, publisher_description, body FROM llm_eligible_documents WHERE document_id = ANY ($ids);
```

**Lookup by URL,** then by alias (Part 01 §1.10):

```sql
SELECT document_id FROM listable_documents WHERE url_key_hash = $hash;
SELECT d.document_id FROM document_aliases a JOIN listable_documents d ON d.document_id = a.survivor_id
WHERE a.alias_id = $id;
```

**Publication of a batch** (§3.5), after the fence and the clock. The first statement keeps only the ids that still
exist with the `body_sha256` that was embedded; the others are dropped (Part 04 §4.12):

```sql
SELECT document_id, body_sha256 FROM documents WHERE document_id = ANY ($ids) ORDER BY document_id FOR NO KEY UPDATE;
UPDATE documents d SET status = 'live', ingest_seq = v.seq, indexed_at = now()
FROM unnest($ids::uuid[], $seqs::bigint[]) AS v (document_id, seq)
WHERE d.document_id = v.document_id AND d.status = 'pending' AND d.rights_signals IS NOT NULL;
SELECT sync_search_rows($ids);
INSERT INTO doc_embeddings (document_id, space_id, emb, input_tokens, source_sha256, source_simhash64)
VALUES ($doc, $space, $qv::halfvec(1024), $tokens, $sha, $simhash) ON CONFLICT (document_id) DO UPDATE SET
  space_id = excluded.space_id, emb = excluded.emb, input_tokens = excluded.input_tokens,
  source_sha256 = excluded.source_sha256, source_simhash64 = excluded.source_simhash64;
UPDATE search_docs SET space_id = $space, code = binary_quantize($qv::halfvec(1024))::bit(1024)
WHERE document_id = $doc;
```

**Retention,** repeated until no row (§3.6):

```sql
SELECT document_id FROM documents WHERE published_at <= now() - (SELECT search_window())
ORDER BY published_at LIMIT 5000;
SELECT purge_documents($ids);
```

| Shape | Published in |
|---|---|
| Lexical leg, levels 1 and 2; dense leg; rerank inputs; `lexeme_df` rebuild | Part 05 §5.2, §5.3, §5.1.3, §5.2.5 |
| Dense leg for similar documents (adds `document_id <> $self` inside, and `syndication_group_id IS DISTINCT FROM $group` only for an anchor with a group) and the Ask re-run (adds `ai_input AND NOT teaser_only`) | Part 05 §5.3.5, §5.8, §5.9 |
| Frozen-set write and read | Part 05 §5.7 |
| Monitor sweep (`new_window`, `evaluated_monitors`, the crossed join), match insert, outbox, delivery claim, match page, dry run | Part 07 §7.2, §7.5, §7.7 |
| `ask_concurrent` and Claude-slot lease | Part 06 §6.7 |
| GCRA; key lookup; settlement of a call | Part 08 §8.5, §8.3, §8.6 |
| Dedup candidates | Part 04 §4.9 |
| Job enqueue, claim, fence, reaper | §3.8 |
| Quota admit, refund, rebuild; reservation; summary claim; idempotency claim and completion | §3.9 |

## 3.11 Safety records, restore gate and backup set

Corpus rows can be derived again from the archive. User state cannot, so it is copied every hour, and the changes that
protect a person or a publisher are saved one by one before they commit (Q-81, Q-86, Q-90). A restore loads the newest
copy and applies every later safety record. From M0 to M4b the gate runs steps 1, 6 and 7 only.

### 3.11.1 Safety records

One application function writes a safety record, in the transaction of the change: it inserts the `ops_journal` row,
uploads the record, then sets `mirrored_at` and clears `row_image`. No trigger and no background mirror exists. Every
change that restricts content writes one (Q-90): a document is tightened by a suppression, and its summary alone by an
AI-output purge; an outlet by a registry load or `outlet flag`; and every document at once by a restricting
`policy_config` change.

| `op` | Written for | `row_image` (cleared once uploaded) | Applied by the gate as |
|---|---|---|---|
| `suppress` | every new `suppressions` row that is not a lift, the automatic ones of Part 02 §2.8 included | the row | insert the row if absent, then steps 1 to 4 of §3.6.3, the erase of Q-73 included |
| `purge_output` | every `ai-output purge` (Part 02 §2.9) | document id | delete that document's `summaries` row unless its `generated_at` is later than the record's time |
| `revoke_key` | every key revocation (Part 08 §8.3, §8.4) | key id, reason, time | revoke the key if it exists and is live |
| `delete_account` | every account deletion | account id | steps 1 to 3 of Part 08 §8.11's self-deletion, if the account exists; the ban has its own record |
| `ban` | a new or extended row of `banned_identities`, and an account suspension (O2) | the row, or the account id and reason | upsert with the later `expires_at`, or suspend the account |
| `restrict_outlet` | each outlet that a registry load or an `outlet flag` command tightens (§3.5.2, Part 02 §2.4) | outlet id and the tightened columns | set those columns, then §3.5.2's tightening transaction |
| `restrict_policy` | a `policy_config` change that restricts what is shown: the global blurb switch-off (`display_publisher_description` set to false), a lower `blurb_cap_chars` or a lower `verbatim_guard_k` (Q-90; Part 02 §2.3) | the key and its old and new values | the write function of Part 02 §2.3's audited command with the recorded value, without its ruling check, unless the stored one already restricts as much |

- **They only restrict.** A lift, a reinstatement, an unsuspension, a loosened flag or a loosened policy value (the
  blurb switched on, a higher cap or `verbatim_guard_k`) writes none, and neither does a change to any other
  `policy_config` key, a lower `window_days` included (a capacity change, Part 02 §2.3): these wait for the hourly copy
  (Q-90). A restore can lose one made since the newest copy; the restriction then stands until the
  operator repeats it, so a restore errs restrictive. No record can loosen anything, whoever wrote it, and a forged one
  does only what a container with database access can do already.
- **The gate's applications write no safety record**, `restrict_policy` included: the gate calls the command's write
  function, not the command.
- **The object** is `safety/<seq, 12 digits>-<8 hex digits of the content's SHA-256>.json`, holding `op`, `table_name`,
  `pk`, the image and the time. The hash lets a retry write again without an overwrite right, and keeps two objects with
  one `seq` apart.
- **A failed upload** rolls the transaction back, and the request or command reports it. An operator may repeat a key
  revocation, a suppression, an AI-output purge, an `outlet flag` or a restricting `policy set` with the audited
  `--mirror-later`: it commits, the worker retries the upload, and an alert stands until it is done (RB-6, RB-12), so
  the global blurb switch-off still works while the bucket is unreachable (O2). A suspension always behaves that way
  (O2, Q-93), because it is the way to stop an account's keys while the bucket is unreachable (Part 08 §8.12). If the
  upload succeeds and the commit fails, the next start applies the record: it removes, revokes or restricts something,
  so the error is on the safe side.
- **Kept.** `retention` deletes an uploaded row after 13 days, and the gate reads no object older than 12, so a deleted
  row is never applied again. The image leaves the live table with the upload, so it reaches no disk snapshot, except
  under `--mirror-later`.
- **Bucket.** Lifecycle delete at 13 days, soft delete 0, versioning off, so lifecycle lag keeps every copy inside 14
  days (Part 09 §9.10).
- **Store port.** The function and the gate use an interface with `put`, `list` and `get`. Cloud Storage implements it
  in production and a directory in tests and the local stack. Part 09 §9.1 gives containers a token that may create,
  list and read objects and never delete or overwrite one.

### 3.11.2 The gate

`python -m es.ops.migrate_and_gate` runs on every start. It is idempotent. `--migrate-only` stops after step 1.

| Step | Action |
|---|---|
| 1 | Crash recovery has run; apply the pending migrations (§3.2) |
| 2 | Read `safety/` and the newest manifest of `userstate/` (§3.11.3). The database is **restored** when `instance_state.restored` is set. When it is not set and the manifest's copy number is above `instance_state.userstate_copy`, the data is older than its newest copy and no restore was recorded: set `serving_gate` to `closed`, exit non-zero and name RB-4 |
| 3 | If restored: set `serving_gate` to `closed`, and delete every row of `console_sessions`, so a session ended after the copy was made stays ended |
| 4 | On every start: in `seq` order, for each `seq` that is absent, insert a row from the first object by name (`OVERRIDING SYSTEM VALUE`, `ON CONFLICT DO NOTHING`, image NULL, `mirrored_at` set) and, when the insert took, apply every object that carries that `seq`, as §3.11.1 says. Raise the identity to the larger of its own value and the largest `seq`; never lower it |
| 5 | If restored: raise the clock to `greatest(database, manifest) + 1,000,000` (margin assumed), so the watermark never falls and no exposed value is reused; delete rows whose parent is gone (below); re-apply every active suppression, re-resolve every outlet's documents from its stored row (§3.5.2, no record), and purge what they remove; run the retention cut of §3.6; rebuild today's `quota_counters` from §3.9.1; clear `restored` |
| 6 | Seed `policy_config` and load the registry (§3.2.4, §3.5.2); refuse to continue without `window_days` |
| 7 | Set `serving_gate` to `open` and exit 0 |

- **Serving.** The API answers 503 `service-unavailable` on every route unless `serving_gate.state` is `open`, and
  `/healthz` reports it (Part 09 §9.9). The stack is stopped during a restore (Part 09 §9.10), so no process reads the
  restored `open` before step 2 or 3 closes it. A normal start closes nothing.
- **A start beside a live API** (a deploy) can meet a record whose transaction is still open. The insert of step 4 then
  waits for it and does nothing once it commits.
- **Parents.** A load with triggers off skips `ON DELETE CASCADE` (run while writing this part), so step 5 deletes the
  rows of `console_sessions`, `idempotency_records`, `api_keys`, `monitors`, `monitor_matches` and `webhook_deliveries`
  whose parent is gone, those of `quota_counters`, `search_sets` and `inflight_leases` whose account is gone (they have
  no foreign key), and clears a monitor's `query_space_id` and `query_embedding` when its space is absent (Part 07
  §7.1 embeds it again). Then every foreign key of the loaded tables is checked; a violation fails the gate and leaves
  it closed.
- **Older schema** (O2). A record that names a column the schema lacks, or that the schema refuses, fails the gate; the
  next step is to fix forward (RB-2). The operator clears a gate stuck on a bad object by deleting that object with the
  operator's own credentials; no container can.
- **Failure.** If the bucket cannot be read, `migrate` exits non-zero: without it, it cannot tell a restored database
  from a current one. A running `api` keeps serving; a starting host stays closed and alerts.
- **Guard.** An empty database (no `policy_config` row) with a manifest in `userstate/` is refused unless
  `--migrate-only` is given: the cold path has not been followed.

### 3.11.3 Backups

| Copy | Content | Made | Kept |
|---|---|---|---|
| Disk snapshots | the whole data disk | every 4 h | 11 days plus the 3-day recycle bin, so at most 14 days |
| `safety/` | the safety records | before the change commits | 13 days |
| `userstate/` | `pg_dump -Fc --data-only` of the 17 tables below, and a manifest, by a host timer (Part 09 §9.10) | hourly | `hourly/` 2 days; the first of each day also in `daily/`, 13 days |

`userstate/` holds `embedding_spaces`, `accounts`, `api_keys`, `monitors`, `suppressions`, `audit_log`, `outlets`,
`outlet_registry_versions`, `policy_config`, `banned_identities`, `legal_requests`, `spend_budgets`, `spend_calls`,
`usage_daily`, `ops_journal`, `ingest_files` and `source_cursors`. `schema_migrations` is not dumped, because it
collides with the migrated database's own row. Without `embedding_spaces` a cold restore loses every monitor (measured:
0 of 1,000; 17_F2 F8).

**A copy** first lists `manifests/` and refuses, with an `ops.alert`, while the newest manifest's number is above
`instance_state.userstate_copy` (absent counts as 0) or `instance_state.restored` is set: the data is then older than its
copies. It raises `userstate_copy`, dumps, reads `ingest_clock.seq`, uploads the dump and, last, the manifest
`manifests/<copy number, 12 digits>.json`: copy number, time, clock value, last applied migration, the dump's SHA-256 and
its object names (two for the day's first, which is also in `daily/`). A dump without a manifest does not exist for a
restore.

**`es-restore`** (host script) runs with only `db` started, after `migrate --migrate-only`:

```text
1  choose the newest manifest whose last migration is not above the database's and whose dump is still in hourly/ or
   daily/ with its SHA-256; none: stop
2  snapshot path, and the chosen copy's number is above the database's userstate_copy: in one transaction with
   session_replication_role = replica, empty and load every table of the list except embedding_spaces, ingest_files and
   source_cursors, which must agree with the restored corpus
   cold path: the same into an empty database, for every table, embedding_spaces first
3  set instance_state.userstate_copy to the newest manifest's number, chosen or not, and instance_state.restored
```

Migrations expand first (Part 09 §9.9), so a copy made under an older schema loads into a newer one; the reverse fails.
Both were run on the pinned image while the review was folded (a few rows of `ops_journal` and `policy_config`, one added
column each). A copy that holds a column dropped since fails to load; the load rolls back and `es-restore` stops.

| Path | When | Steps |
|---|---|---|
| Snapshot | the data disk is lost or corrupt | Part 09 §9.13 RB-4: new disk from the newest snapshot, `es-restore`, then `migrate`, whose gate does steps 1 to 7 |
| Cold | disk and snapshots are both lost | below |

```text
cold path
1  migrate --migrate-only into an empty database: no seeding, no gate
2  es-restore
3  migrate: the gate applies the safety records made since the copy
4  reset ingest_files inside the window to state 'listed', resume_offset 0, counters '{}' (es-admin backfill reset,
   Part 04 §4.14; Q-110) and run the backfill command (O1: the restored 'done' rows would otherwise skip every file)
5  the worker re-ingests the window under the ids of §3.3
```

- **Run on the pinned image** (O2, a few rows a table): both loads above commit, the append-only triggers do not stop
  the first, the tightened outlet and the deleted account survive, and a session whose account is gone stays until step
  5 deletes it. The whole set with real volumes is the drill of REQ-D1-22.
- **What a restore can lose** (Q-81, Q-86). Safety records: none, apart from `--mirror-later` ones not yet uploaded.
  Other user state (accounts, keys created, monitors, policy values that restrict nothing, legal requests, lifts and
  other loosening, usage): at most one hour, as long as the copies run; `userstate-age` alerts at 2 hours (Part 09
  §9.11). A restore that goes back over a migration (RB-2) loses what followed the copy made before it. Corpus rows: at
  most 4 hours, and they are ingested again.
- **Spend.** The ledger can lose at most an hour of calls, so a cap can be passed by what was spent in that hour. Claude
  stays under the vendor's workspace limit ($22, Part 09 §9.2). RB-4 compares the month with the vendor's report and
  raises `committed` (Part 09 §9.13).
- The embedding spend of step 5 is a planned move between budgets: Part 10 §10.4, REQ-D2-12 and REQ-D2-14.
- RPO, RTO, the schedules and the drills are Part 09 §9.10. A drill runs with `ES_MODE=drill`, which disables the worker
  and every vendor and webhook client.
- A restore can re-create matches already delivered; their derived `match_id` (§3.3) lets receivers recognize them.

## 3.12 The document-source port

A source is anything that yields observations. Both adapters implement one port, so the API, the schema and the index do
not change when Episteme's corpus takes over from CC-NEWS (K3; Q-60). That takeover is withdrawn (Q-114): the port
stays, and CC-NEWS is the one source in use.

```python
class DocumentSource(Protocol):
    adapter_id: int                                   # 1 = CC-NEWS, 2 = Episteme
    def scopes(self) -> list[str]: ...                # [""] for CC-NEWS; source scopes or ["corpus"] for Episteme
    def discover(self, scope: str, cursor: dict | None, limit: int) -> Discovered: ...     # a pure read
    def read(self, unit: WorkUnit) -> Iterator[Observation | Tombstone]: ...               # restartable

@dataclass(frozen=True)
class WorkUnit:   adapter_id: int; scope: str; unit_key: str; cursor_after: dict; resume_token: dict | None
@dataclass(frozen=True)
class Discovered: units: list[WorkUnit]; next_cursor: dict; truncated: bool
@dataclass(frozen=True)
class Observation:
    origin: Origin                                    # adapter_id, origin_ref (path + offset, or id + version), source_seq
    fetched_url: str; canonical_url: str | None; host: str
    title: str; authors: tuple[str, ...]; section: str | None; language: str
    published_at: datetime | None; published_at_basis: str; published_at_evidence: str
    modified_at: datetime | None; crawled_at: datetime
    description: str | None; snippet_directive: int | None
    body_text: str | None                             # None: not supplied (wire, paywall, or withheld)
    access: str; wire_markers: tuple[str, ...]
    page_signals: tuple[RightsSignal, ...]            # each with its channel and observed_at
    supplied_rights: RightsBlock | None               # most restrictive wins (REQ-B2-41)
    supplied_document_id: UUID | None                 # kept as document_id (§3.3)
    supplied_fingerprints: Fingerprints | None        # body_sha256, simhash64
@dataclass(frozen=True)
class Tombstone:  origin: Origin; document_id: UUID | None; url_key: str | None; reason: str   # becomes a suppression
```

| Contract | Rule |
|---|---|
| Idempotence | applying an observation twice changes nothing. It is keyed on `(adapter_id, origin_ref)` and lands as an upsert by `url_key_hash`; an Episteme version not newer than the stored `origin_version` is a no-op |
| Progress | a unit's `cursor_after` is written to `source_cursors` in the transaction that commits its last batch; `resume_token` resumes inside a unit |
| Restart | `read` from the same unit and token yields the same observations in the same order |
| Purity | `discover` writes nothing; adapters never touch pipeline tables |

**CC-NEWS (adapter 1).** A unit is one WARC file; the cursor is `{month, last_path}`; per-file state is in
`ingest_files`. Behavior is Part 04 §4.3 to §4.7.

**Episteme (adapter 2)** is a contract with a fake feed, and is refused at configuration until its prerequisites exist.
Its switch-on is withdrawn (Q-114), so it stays a contract with a fake feed, and stays off.
It reads changes per scope with `readScope(scope, since, limit, materialityMin = cosmetic)`, keeps document entries
only, fetches each version through E-2, and stores the cursor `{change_seq}` per scope.

| Episteme field | `Observation` |
|---|---|
| `urlKey` | re-canonicalized unless its `urlCanonVersion` is `url_canon/1` |
| `headline`; `dek`; `bylines[].rawText` | `title`; `description`; `authors` |
| `fetchTime` | `crawled_at` |
| no `bodyRef`, or an `access` that is not free | no body: teaser-only |
| `rights` | `supplied_rights` |
| `tombstone` | a `Tombstone` |

Adapter 2 enters the pipeline at identity (P1): language and length checks, the guard and the sketches still run, and a
supplied fingerprint is recorded and not trusted (08_C3 D14).

| Id | Prerequisite, owned by Episteme | State (15_E1 F5) |
|---|---|---|
| E-1 | a corpus-wide document change scope | absent; per-source scopes work, one cursor each |
| E-2 | a non-public, service-to-service read of a version's fields and body text | absent |
| E-3 | an entitlement for this service's principal; a denied scope returns an empty page | to add |
| E-4 | source ids mapped into `outlets.episteme_source_id` | to add |
| E-5 | E-2's published contract, with a recorded feed page and version read as a fixture | absent |

E-1 to E-5 are withdrawn with the switch-on (Q-114) and stay recorded as above; no ticket or round waits on them. The
switch-on steps, withdrawn, stay in Part 11 §11.12 as ratified.

## 3.13 Memory and disk plan

One e2-standard-2 (2 vCPU, 8,192 MiB). The VM does not grow (Q-43); the window shortens instead (Part 10 §10.2).

| Component | MiB | Evidence |
|---|---|---|
| Kernel, OS, Docker, Ops Agent | 500 | assumed (06_C1) |
| `proxy` | 192 | limit (16_F1 D6) |
| `api`, 2 uvicorn workers × 250 | 500 | derived (06_C1 F7) |
| `worker` and `extract` | 700 | derived (06_C1 F7) |
| Postgres `shared_buffers` | 2,048 | design value |
| Postgres backends and autovacuum | 800 | derived (06_C1) |
| Page cache | 3,452 | remainder |
| **Total** | **8,192** | |

- The worksheet (`docs/design/capacity/assumptions.csv`) still has 50 MiB for the proxy; page cache takes the difference
  (S-57). A deploy needs no more memory than normal running (Q-81).
- **Usable cache for the hot set: about 4.0 GB** (derived, 06_C1; the 142 MiB is inside its rounding).
- **Hot set.** The relations, the metric and the thresholds (ticket 3.5 GB, alert 4.0 GB) are Part 10 §10.2. Two byte
  figures stand and the measured metric decides:

| Figure | Bytes a document | Documents on 8 GB | Source |
|---|---|---|---|
| Worksheet | 2,734 (measured on real text, bigint keys) | 1.46 M | 13_D2 F1; kept by 18_F3 |
| 0001's uuid keys | about 2,837 (derived from a synthetic delta) | about 1.41 M | 17_F2 F7 as amended |

**Disk.** The design point (1.06 M documents) is 19.8 GB on disk (derived, Part 10 §10.2). The data disk is 50 GiB and
alerts at 70% used; it then grows online (Part 09 §9.13 RB-8).

Ledger rows for each Voyage call (§3.9.2) add about 0.3 GB over 13 months at the design traffic (derived: about 1,900
rows a day, from 13_D2's 1,000 searches a day, at about 400 B). The worksheet's 0.012 GB counts Claude calls only.

## 3.14 Requirements

Columns: id, level, stage, requirement with every amendment merged, acceptance, source.

| Id | Level | Stage | Requirement | Acceptance | Source |
|---|---|---|---|---|---|
| REQ-C1-01 | MUST | M0 | The production Compose project has exactly the services `db`, `migrate`, `api`, `worker`, `extract` and `proxy`. One app image serves `api`, `worker`, `extract` and `migrate`. Images are pinned by digest, and every service logs through `journald`. `api` and `worker` start only after `migrate` succeeds. | `docker compose config` on `compose.prod.yaml` shows the six services, the digests, `extract` without a network, secret or writable root, the log driver and the `service_completed_successfully` dependencies; on `compose.yaml` the same. | 06_C1 D1; 12_D1 D12; 15_E1 D4; Q-81; §3.1 |
| REQ-C1-02 | MUST | M0 | PostgreSQL 18 with pgvector 0.8.x, `pg_stat_statements` and at most one further retrieval extension, configured as in §3.1.1. | A startup test asserts `server_version_num` ≥ 180000, the extensions and the settings of §3.1.1. | 06_C1 D2; 17_F2 §4; §3.1 |
| REQ-C1-03 | MUST | M0 | The schema is `docs/design/schema/0001_init.sql`, applied by numbered migrations under an advisory lock, with checksums. | A fresh migrate matches the snapshot; a second run is a no-op; an edited migration fails. | 06_C1; 17_F2 §4; Q-62; §3.2 |
| REQ-C1-04 | MUST | M0 | Ids are restore-stable as in §3.3. Episteme documents keep Episteme's id. | The same WARC record ingested into two empty databases gives identical ids; the version and variant bits are correct; the vectors of §3.3 reproduce. | 06_C1 D5; §3.3 |
| REQ-C1-05 | MUST | M0 | Identity is a unique `url_key_hash`. An adapter document matching an existing `url_key` merges into one survivor, plus a `document_aliases` row that resolves with `document-merged`. | Merge fixtures for a canonical and a non-canonical member: the group ends with exactly one canonical; the alias cascades on the survivor's deletion. | 06_C1 D5, D16; §3.3 |
| REQ-C1-06 | MUST | M1 | Every publish or `ingest_seq` bump updates `ingest_clock` in the same transaction, first. Responses report the clock read in their retrieval snapshot. | Two publishers and a reader: no watermark W is ever observed with an invisible `ingest_seq ≤ W`; W never decreases. | 06_C1 D6; §3.4 |
| REQ-C1-07 | MUST | M1 | Candidates are generated on one snapshot: a `REPEATABLE READ READ ONLY` transaction, with a hybrid request's dense leg in a second one that imports its exported snapshot. No external call runs while either is open. Frozen sets keep W. Hydration re-reads `listable_documents`. | An instrumented Voyage client fails the test if a transaction is open. A document published between the two `BEGIN`s is in neither leg. With no second connection free the ids are the same. A removal injected after retrieval is absent from pages 1 and 2. | 06_C1 D6; Q-78; §3.4 |
| REQ-C1-08 | MUST | M1 | Candidate generation reads `search_docs` and `search_text` with `listable` and the window bound on `published_at`; hydration and reads by id read only `listable_documents`, and the prompt builder reads text only through `llm_eligible_documents`. The read lint names these four relations. | The lint finds no `FROM documents` in read or prompt modules. Teaser-only, `deny`, `metadata_only` and `summary_disabled` fixtures never reach the fake Claude client. | 06_C1 D7; 17_F2 §4; 18_F3; §3.5 |
| REQ-C1-09 | MUST | M0 | Documents carry `content_class` (Q-33; no `document_texts` row when teaser-only), `ai_input` and its basis (Q-34), raw `rights_signals`, `registry_version` and `rights_vid`. Every admitted document is embedded (Q-35). | An AP dateline gives `teaser_only`, no text row and an embedding; a page `noai` gives `deny`; `tdm-reservation` gives `allow`, with the signal recorded. | 06_C1 D7; §3.5 |
| REQ-C1-10 | MUST | M0 | The outlet registry loads from `us-outlets.csv`, versioned, with an explicit class per row. A tightening reload re-resolves the outlet's documents, clears their summaries and audits the change. | 439 rows round-trip; a row with no class is refused; a flip to `metadata_only` denies the outlet's documents. | 06_C1; Q-51; §3.5 |
| REQ-C1-11 | MUST | M0 | The queue of §3.8: a `SKIP LOCKED` claim, `generation + 1`, a fenced commit with rollback on 0 rows, a unique `(kind, natural_key)`, and schedules that fire once per period. | Killing a worker mid-job gets the job reclaimed and committed once; a stale commit is rejected; a duplicate enqueue is a no-op; a job whose every claim ends in a retryable error is `dead` after 8; an `embed` key is not refused after older rows were purged. | 06_C1 D11; §3.8 |
| REQ-C1-13 | MUST | M1 | The window is configuration (`window_days`, default 90, 30 to 90). Reads exclude a document at exactly `window_days` × 24 h after `published_at`; a shorter value hides documents at once on every read path; physical deletion follows within 7 days, so within 97 days; a document outside the window is rejected at admission. | Read and delete fixtures at 89, 91 and 98 days with `window_days` 90, and at 59, 61 and 89 days with `window_days` 60. | 06_C1 D14; 17_F2 §4, X7; 18_F3; §3.5 |
| REQ-C1-14 | MUST | M1 | `suppressions` is append-only by trigger. Effects apply in the same transaction. Ingest refuses a suppressed `url_key_hash` or host, and the rights lock of Part 02 §2.8 joins the two. `purge_documents` deletes removed documents within 24 h. | Update and delete are refused, the erase of Q-73 excepted; two sessions: a suppression committed before or after an open ingest batch commits leaves no readable document and no missed `ai_off`; remove-then-read gives 404; re-ingest is refused; after the purge, the row, text, summary and vector are gone. | 06_C1 D13; 17_F2 §4; §3.6 |
| REQ-C1-15 | MUST | M3 | Claude spend follows §3.9.2: lock in name order, reserve all-or-nothing before dispatch, settle from usage, settle orphans at the reserved amount. | Concurrency at the cap never exceeds it; reservations against settlements show no deadlock; a call reserved at 23:59:59 UTC settles on the day it was reserved; a short count rolls back; a killed call settles as `orphaned`. | 06_C1 D12; §3.9 |
| REQ-C1-16 | MUST | M3 | Quotas are admitted by a guarded upsert, refunded as Part 08 §8.6 states, and rebuilt nightly from `usage_events` and, for `rerank_daily`, from settled `spend_calls`, within the drift bound of Part 08 §8.6. | Counters rebuilt after a mixed workload, with Ask turns, refused Asks, reranked searches and a search that fails after its rerank settled, equal the live ones; a 4xx without a paid call leaves usage unchanged; counters survive a restart. | 06_C1 D12; 11_C6 D7; S-62, S-63; §3.9 |
| REQ-C1-17 | MUST | M4c | Suppressions, key revocations, account deletions, bans and suspensions, and every other change that restricts content (an AI-output purge, an outlet tightened, the global blurb switch-off, a lower blurb cap or `verbatim_guard_k`) are saved as the safety records of §3.11.1 before they commit; with `--mirror-later`, and for a suspension, a failed upload is retried after the commit instead. Records only restrict; loosening waits for the hourly copy. The bucket deletes at 13 days. | One test per `op` and per writer (the registry load, `outlet flag`, `policy set` for the switch-off, a lower cap and a lower `verbatim_guard_k`, `ai-output purge`, each revocation path of Part 08 §8.4, self-deletion, terminate, suspend, an automatic suppression): with the store failing, nothing changes and the command fails; `--mirror-later` (on a revocation, a suppression, a purge, `outlet flag` and a restricting `policy set`) and a suspension commit, alert and are uploaded later; a lift, a cleared flag, the blurb switched on, a higher cap or `verbatim_guard_k` and a lower `window_days` write no record; an uploaded row holds no image. | 06_C1 D15; 11_C6; 12_D1 D11; Q-81, Q-86, Q-90, Q-93; §3.11 |
| REQ-C1-18 | MUST | M4c | `migrate` runs the restore gate of §3.11.2 on every start, including the rebuild of the current day's counters after a restore. The API serves nothing until the gate is open. | A local drill: copy the data directory, then make a user-state copy, a suppression, a revocation, an account deletion, a ban, an outlet tightening and new ingest; restore the copy, run `es-restore` and start. The removed document is 404, the revoked key 401, the account absent with its `quota_counters` rows, the outlet's documents denied (`ai_input`, with their summaries gone), the watermark not lower than before, and today's counters equal the ledger's. Further cases: the copy taken before and after each change, a `rights_class` tightening included; the copy's timer fires before `es-restore` (it writes nothing, and the load still happens); a blurb switch-off after a copy that holds the switch on (it is off after the restore, Q-90); a blurb cap lowered after the copy (it is lower after the restore); a `restrict_policy` record of cap 100 over a stored 50 (50 stays); a summary purged after the snapshot (it is absent after the restore); two objects with one `seq` (both are applied); a lift older than the copy is not undone by the suppression it lifts; a start without `es-restore` stays closed, with `serving_gate` closed; a session ended after the copy; a record whose column the schema lacks (the gate stays closed); a record uploaded without a commit (applied). | 06_C1 D15; 11_C6 D7; Q-81, Q-86, Q-90; §3.11 |
| REQ-C1-19 | MUST | M4c | One data disk holds the cluster, WAL included. It is snapshotted on a schedule (default 4 h) kept ≤ 14 days, and a restore is rehearsed monthly. | The Part 09 runbook entry, and a drill record with the restore time. | 06_C1 D15; 12_D1 D11; §3.11 |
| REQ-C1-20 | MUST | M0 | Sources implement the `DocumentSource` of §3.12 and emit `Observation` or `Tombstone`. The cursor commits with its unit; `apply` is idempotent on `(adapter_id, origin_ref)`. | One contract suite runs the CC-NEWS adapter on a recorded WARC and a fake change-feed adapter: equal observations give identical rows, and redelivery changes nothing. | 06_C1 D16; 15_E1 D2; §3.12 |
| REQ-C1-21 | MUST | M0 | E-1 to E-5 (§3.12) are Episteme-owned prerequisites of a switch-on that is withdrawn (Q-114); they stay recorded. Adapter 2 stays disabled: the configuration refuses to enable it without E-2's contract version and E-5's fixture hash. | §3.12 lists them, marked withdrawn; a configuration test refuses to enable adapter 2 without E-2's contract version and E-5's fixture hash (REQ-E1-15). | 06_C1 D16; 15_E1 D2, D16; §3.12; Q-114 |
| REQ-C1-22 | MUST | M1 | Database roles as in §3.2.3, granted in migration 0002. | A privilege test per role: as `es_api` the `window_days` change with its refresh commits, the pointer erase of Q-73 commits, and any other UPDATE of `suppressions` is refused. | 06_C1; 17_F2 D3; §3.2 |
| REQ-C1-23 | MUST | M1 | Frozen sets live in UNLOGGED `search_sets` with `expires_at` 30 minutes after creation. A cursor binds `set_id`, rank and the parameter hash. A purge runs every 5 min. | An expired or mismatched cursor gives `invalid-cursor`; page 2 re-applies a later removal. | 06_C1 D6; 13_D2 D9; 17_F2 §4; §3.4 |
| REQ-C1-24 | MUST | M3 | The summary cache follows the validity rule of Part 06 §6.8, with single-flight generation through a leased `generating` row and the negative states `unsummarizable` and `failed`, which hold no text. | A body, model, prompt or guard change invalidates; concurrent requests make one fake-model call; an expired lease is taken over; a cached negative answers without a call. | 06_C1; 09_C4 D11; §3.9 |
| REQ-C1-25 | MUST | M4a | Monitors match only documents published within the match retention (30 days). Matches are unique per (monitor, document) and commit with the sweep cursor `instance_state.monitor_eval_through` in one fenced transaction. Secrets are derived, never stored. | A replayed evaluation adds nothing; an old re-bumped document is not re-delivered; no secret column exists. | 06_C1 D6, D14; 10_C5 D2; 17_F2 X8; §3.9 |
| REQ-C1-26 | SHOULD | M0 | Dedup storage as in §3.7. | EXPLAIN shows the block indexes in use; no sketch is written while rung 3 is off, and with it on sketches are gone at 7 days. | 06_C1 D17; Q-81, Q-86; §3.7 |
| REQ-C1-27 | MUST | M0 | No HTML and no key secret in Postgres. Query text appears only in `monitors.q` and, for at most 24 h, in `idempotency_records.response`. A stored response holds no webhook secret. | A schema test; after a workload, a canary query string appears only in the allowed tables. | 06_C1; 17_F2 §4; Q-65; §3.7 |
| REQ-C1-28 | SHOULD | spec | The capacity worksheet uses `worksheet.py` with the window ladder, the measured per-document constants and the rule hot set ≤ 4.0 GB on 8 GB. | `assumptions.csv` rows cite 06_C1 and 13_D2 with values and evidence classes; `worksheet.py --check` passes. | 06_C1; 18_F3; §3.13 |
| REQ-C1-29 | MUST | M4c | Alerts fire at 70% data-disk use, and when the hot set (from `pg_relation_size`) exceeds 4.0 GB. | The alert rules of Part 09 §9.11, and a test that computes the hot set on a fixture. | 06_C1; 13_D2 D3; §3.13 |
| REQ-C1-30 | MUST | M4c | `proxy` serves a Let's Encrypt certificate, discards every client-sent forwarding header and passes the TCP peer, never sets `flush_interval -1`, and meets REQ-F1-02. | A Caddyfile lint; an unbuffered SSE test; a client disconnect cancels the fake Claude call. | 06_C1 D4; 15_E1 D2; 16_F1; §3.1 |
| REQ-F2-01 | MUST | M0 | `docs/design/schema/0001_init.sql` is the only definition of its objects; the runner applies it in one transaction on the pinned image as the superuser owner. | It applies on the pinned digest with exit 0; a second run is a no-op through `schema_migrations`. | 17_F2 §5; §3.2 |
| REQ-F2-02 | MUST | M0 | A snapshot test pins the applied catalog: 43 tables, 98 indexes, 31 enums, 30 foreign keys, 31 checks (counted as in §3.2), 4 functions, and every column's type, default and nullability. | CI compares the applied catalog with the snapshot; an edited 0001 fails. | 17_F2 §5 (as amended); S-61; §3.2 |
| REQ-F2-03 | MUST | M1 | `sync_search_rows` is the only writer of the mirrored columns of `search_docs` and `search_text`. | A lint finds no other `UPDATE` of those columns; the mirror equals the document after every status, rights, date, outlet or group change; a window change writes no flag. | 17_F2 §5 (as amended); 18_F3; §3.5 |
| REQ-F2-04 | MUST | M1 | The daily retention job deletes documents with `published_at <= now() - search_window()` through `purge_documents`, in batches of at most 5,000 until none is left. It fails with an alert when `search_window()` is NULL or a document older than 97 days remains. It replaces REQ-C1-12. | Clock fixtures at 89, 91 and 98 days with `window_days` 90: 89 stays, the others are unreadable at once and gone after the run; the same at 59 and 61 days with `window_days` 60; a second run deletes nothing. | 17_F2 §5 (as amended); 18_F3; §3.6 |
| REQ-F2-05 | MUST | M1 | `purge_documents` re-elects the canonical of a group whose canonical is deleted (the earliest member, one inside the window first) and deletes a group with no member. | The three group fixtures of 17_F2 F4, and one whose earliest member is outside the window; no row violates the deferred foreign key. | 17_F2 §5 (as amended); 18_F3; §3.6 |
| REQ-F2-06 | MUST | M1 | Every foreign key to `documents` cascades or is a restrict, and each referencing column is index-leading; the deletion of a document leaves no row in its nine dependent tables. | The fixture of 17_F2 F4; a catalog test that lists the referencing columns. | 17_F2 §5; §3.6 |
| REQ-F2-07 | MUST | M1 | A `remove` runs in one transaction: the suppression, `status = 'removed'`, the flags through `sync_search_rows`, the summary deletion. The purge runs within 24 h. `suppressions` and `audit_log` refuse UPDATE and DELETE except under the retention flag and, on `suppressions`, the erase of Q-73. | The checks of 17_F2 F5 and section 8, in CI. | 17_F2 §5, §8; Q-73; §3.6 |
| REQ-F2-08 | MUST | M1 | `suppressions.origin_path`, `_offset` and `_length` may be set only for document and URL scope and never for `privacy_request` or `legal_order` (CHECKs, Q-69), which also erase them from every other row with the same `scope_hash` (Q-73). Put-back reads them. | The CHECK fixtures of 17_F2 F5, the erase cases of 17_F2 section 8, and the fixture of REQ-C3-24. | 17_F2 §5 (as amended), §8; Q-73; §3.6 |
| REQ-F2-09 | MUST | M3 | The idempotency store (Q-65): 24 h from `created_at` at most (CHECK); in-flight claim 2 min; replay of the stored status and body; 409 while in flight; 422 on another fingerprint; purge every 5 min; a stored body never holds a webhook secret. | The checks of 17_F2 F6; a canary secret is absent from `idempotency_records`. | 17_F2 §5; §3.9 |
| REQ-F2-10 | MUST | M1 | `ingest_files` rows live 104 days and are deleted only when no document references them. | A referenced file cannot be deleted; an unreferenced old file is deleted. | 17_F2 §5; §3.6 |
| REQ-F2-11 | MUST | M1 | API keys follow §3.9.6, with its vector in the test suite; the checksum is verified before any database read. | The vector reproduces byte for byte; a one-character change gives 401 with zero SQL statements. | 17_F2 D1; §3.9 |
| REQ-F2-12 | MUST | M4c | The hourly `userstate/` copy covers the 17 tables of §3.11.3, `embedding_spaces`, `legal_requests` and `ops_journal` included and `schema_migrations` excluded. A restore loads it data-only into a migrated database, `embedding_spaces` first on the cold path, before policy or registry seeding. | The drill of REQ-D1-22 also counts the monitors (17_F2 F8) and checks a non-default `window_days` after the restore. | 17_F2 §5 (as amended); 12_D1 D11; Q-81, Q-86; §3.11 |
| REQ-F2-13 | MUST | M1 | The shapes of 07_C2 §4 and 10_C5 D2 and D5 use 0001's names and the query-time window bound (§3.10); each has a test that runs it. The monitor shapes join at M4a. | One integration test per shape of 17_F2 F3. | 17_F2 §5, §6 (as amended); 18_F3; §3.10 |
| REQ-F2-14 | MUST | spec | The synthesis folds 17_F2 sections 2, 4 and 6 and adds no definition of 0001's objects elsewhere; the catalog comparison of 17_F2 F2 re-runs whenever a later change adds a column. | Review; the check's output with 0 unresolved. | 17_F2 §5; §3.2 |
| REQ-F2-15 | SHOULD | M0 | `pg_stat_statements` is created by the superuser owner; the application roles are never superusers (REQ-C1-22). | A privilege test per role, once 0002 exists. | 17_F2 §5; §3.2 |
| REQ-F2-16 | MUST | M1 | `search_window()` is the only reader of `window_days`. A request reads `now() - search_window()` once, with the ingest clock and in the same snapshot, and uses it for the retrieval bound, `freshness.window_start` and `window-clamped`; nothing caches it. Every query on `search_docs` or `search_text` that serves a request or a monitor bounds `published_at` or joins a view (the `lexeme_df` rebuild and the late-vector backlog serve neither); every other read goes through the two views. In a filter the function is called as a scalar subquery. The command that changes `window_days` is audited and refreshes `outlet_window_stats`. | The checks of 17_F2 A4 in CI: at 90 and then at 60, every read path drops the 61- and 89-day rows in the next transaction with no row rewritten; a lint finds no other reader and no unbounded query on the search tables. | 17_F2 §5 (as amended); §3.5 |
| REQ-F2-17 | MUST | M1 | `window_days` is a number from 30 to 90 (CHECK). With the key missing, reads show nothing and retention deletes nothing; `migrate` and the API refuse to start without it. Seeding is `ON CONFLICT DO NOTHING`. | The refusals of 17_F2 A4; a start with the key deleted fails. | 17_F2 §5 (as amended); §3.5 |

### Withdrawn

| Requirement | Level |
|---|---|
| REQ-C1-12 — void: embeddings are not partitioned (17_F2 X2, X31; 15_E1 §5 item 2) → REQ-F2-04 | MUST |

### Open items

| Item | Resolved at |
|---|---|
| `plan_cache_mode = force_custom_plan` for `es_api`, unmeasured. On 50,000 documents the prepared dense leg took 17 to 19 ms, against 10 to 11 ms when planned for its values (measured, 17_F2 A3); Part 05's open items hold the rule | M1.5, confirmed at M4c.7 |
| `hybrid` latency with parallel legs on two vCPUs (Part 05 §5.12) | M1.11, M4c.7, GATE-G3 |
| Sizes and times of 0001's tables at a million documents, on amd64 and on the VM class (17_F2 A5) | M4c (REQ-C2-23, REQ-D3-25) |
| The window under concurrent writers (17_F2 A5 used one writer and two readers) | M1.7 |
| Migration 0002, the safety records, the gate, `es-restore` and the operator command exist only as rules; some of their predicates ran as SQL (17_F2 A5) | M1.2, M4c.5 |
| The full user-state drill: 17_F2 dumped and restored only part of the set | M4c.5 |
| PostgreSQL settings, the memory plan and usable cache on the VM; kernel, OS and Docker share (assumed) | M4c.10 |
| The 6 h stall, lease and backoff constants and the 1,000,000 clock margin are assumed | M1 and M4c.5, then REQ-D2-07 |
| Rebuild time of the search heaps after a shortened window (Part 10 §10.2) | M4c.6 |
