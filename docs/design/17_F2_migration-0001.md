# 17_F2 — Migration 0001

**Stream:** F
**Ledger rows covered:** F2
**Researched:** 2026-12-02
**Author:** row worker (F2)
**Depends on notes:** 01_A1, 02_A2, 03_A3, 04_B1, 05_B2, 06_C1, 07_C2, 08_C3, 09_C4, 10_C5, 11_C6, 12_D1, 13_D2, 15_E1;
16_F1, 18_F3 (section 7)
**Confidence overall:** high for what was run (apply, lifecycle, query shapes, consistency check); medium for sizes at
production text lengths, because the load was synthetic (F7).

**Amended:** 2026-12-02, before the synthesis (section 7). The search window is read from `policy_config.window_days`
at read time and no expiry is stored (REQ-F3-03, Q-43); `leak_http` joins the key revocation reasons (16_F1); Q-66 to
Q-69 and Q-72 are applied. Rows marked **(am.)** changed. Amended again the same day, in the review: Q-73 (section 8).

Rulings applied: Q-43, Q-48, Q-49, Q-51, Q-62, Q-65 to Q-69 and Q-72, with Q-53 respected. **This note supersedes every
earlier definition of a schema object** (section 6). The executable file is `docs/design/schema/0001_init.sql`
(sha256 `dbb717a55244a7f22b3ff5aadc90e224986e5a8353ae52f424b91ed7745bf609`; earlier versions were `3433ffbf…`,
`4ae4333e…` and `4652b843…`).

---

## 1. Findings

### F1 — The file applies cleanly to the pinned image

**Claim (am.):** 0001 applies in one transaction, with no output, in 155 to 271 ms (three runs on fresh databases).
**Status:** VERIFIED.
**Evidence:** `pgvector/pgvector:0.8.7-pg18-trixie` at digest
`sha256:ab49524d18df7200b74ac9a475e1db6297fc1eb57da4c214c63d10ecc4b754fa` (the digest 15_E1 names), `SELECT version()` =
PostgreSQL 18.7 (aarch64); `psql -v ON_ERROR_STOP=1 -1 -q`, exit 0; extensions `vector` 0.8.7, `pg_stat_statements` 1.12,
`plpgsql` 1.0. A second apply fails at once (`type "doc_status" already exists`), so re-running is the runner's job
(`schema_migrations`), not the file's. Run as the superuser owner, because `pg_stat_statements` is not a trusted
extension.
**Retrieved:** 2026-12-02T18:37:00Z (amended file)
**Implication for the spec:** REQ-F2-01, -02. For comparison, E1's composite of 06_C1 and 07_C2 fails
(`relation "embedding_spaces" already exists`), which F2 reproduced.

| Object | Count |
|---|---|
| Tables | 43 (40 logged, 3 UNLOGGED: `rate_limits`, `inflight_leases`, `search_sets`) |
| Indexes **(am.)** | 98 (94 logged, 4 on the UNLOGGED tables) |
| Views / materialised views | 2 / 1 |
| Enum types | 31 |
| Foreign keys / checks **(am.)** | 30 / 31 |
| Functions **(am.)** | 4 (`search_window`, `forbid_mutation`, `sync_search_rows`, `purge_documents`) |
| Triggers | 2 (append-only on `suppressions` and `audit_log`) |

### F2 — 25 objects or rules are named by two or more notes; 17 of them differ

**Claim (am.):** The notes and their prose deltas, now with 16_F1's and 18_F3's, describe 625 objects. Of the 25 named by
two or more notes, 8 agree and 17 differ. With single-note objects that a later note changed, 62 differ from some note.
Each is carried by a recorded resolution (section 2).
**Status:** VERIFIED by script.
**Evidence:** 06_C1 Appendix A and 07_C2 §5 were applied to two scratch databases and read back from the catalogs
(relations, columns with types, defaults and nullability, enums, indexes, constraints, views, functions). The prose deltas of
08_C3, 09_C4, 10_C5, 11_C6 and 13_D2, and Q-51, Q-62 and Q-65, were transcribed by hand. Names were normalised to
06_C1's (X1). Result against the amended 0001, re-run: **0 unresolved, 0 objects of 0001 without a source**.

| Class | Objects |
|---|---|
| Defined identically by two notes, and unchanged | 8 |
| Defined once and kept as it was **(am.)** | 555 |
| Differs from a note, each with a resolution in section 2 **(am.)** | 62 |
| Only in 0001, each with a named source or an F2 reason **(am.)** | 30 |

The script's limits: it compares catalogs and the transcribed deltas, so a difference hidden in prose that I did not
transcribe would not show; it does not read the runtime behaviour of one note against another.
**Retrieved:** 2026-12-02T18:36Z (amended file)
**Implication for the spec:** REQ-F2-02, -14.

### F3 — Every query shape 07_C2 and 10_C5 publish plans and runs against 0001

**Claim:** All 16 shapes run for 07_C2 and 9 for 10_C5 plan and run on a synthetic 50,000-document corpus. So do 18 more
taken from 06_C1 (9), 11_C6 (4), 09_C4 (3), 08_C3 (1) and 04_B1 (1): 43 in all. 13_D2 publishes no SQL. All 43, and
four more for the window, ran again on the amended file (section 7, A4); the times below are the first run's.
**Status:** VERIFIED, with the load below. Times are one run on a 2-CPU container, not a target.
**Evidence:** 439 outlets loaded from the registry CSV; 50,000 documents (29% teaser-only), 1,071 files, zipfian
outlet mix, random bodies of 260 words, unit vectors clustered by story; 7,066 documents in stars of 2 to 20 copies;
`work_mem` 64 MB, 1 parallel worker, `jit` off. 1,000 monitors.

| Note | Shapes | Result |
|---|---|---|
| 07_C2 | lexical leg at L1, L2, with outlet include and exclude, date range, phrase and negation; dense leg unfiltered, 7 days, 3 small outlets, exclusion; similar; hydration; `copy_count`; `lexeme_df`; frozen-set write | run; 0.1 to 20 ms except `lexeme_df` (225 ms) |
| 06_C1 | clock read and advance, job claim, quota admit, LLM hydration, outlet stats, both dedup paths, URL lookup | run; ≤ 34 ms |
| 08_C3 | late-vector backlog | run through `search_docs_unembedded` |
| 09_C4 | `ask_concurrent` lease, budget reservation, summary single flight | run |
| 10_C5 | sweep core, sweep insert, cursor advance, dry run, outbox, delivery claim, reaper, payload, EP-13 page | run; 250 new documents crossed with 1,000 monitors in 607 ms (7,345 matches kept); the replay of the same window inserts 0 |
| 11_C6 | key lookup, GCRA, settlement, nightly counter check | run |
| 04_B1 | idempotency claim, replay, takeover | run (F6) |

The delivery claim, the job claim and the GCRA statement are unchanged text. 07_C2 §4 and 10_C5 D2 are the same SQL
with the X1 names (section 6). `delivery reaper` and the monitors scan are sequential by design (small tables). The lexical
L1 leg on three keywords uses `search_text_tsv`.
**Not run:** the per-day match counters of 10_C5 D3 (`day_match_count`, `day_matches_dropped`), an ordinary UPDATE.
**Retrieved:** 2026-12-02T18:03:49Z
**Implication for the spec:** REQ-F2-13.

### F4 — Retention deletes exactly what it should and cannot strand a row

**Claim (am.):** At `window_days` 90, a document at 89 days stays; 91 and 98 days are invisible at once and gone after the
purge; no dependent row survives, and nothing older than 97 days remains. The same holds at 60 (A4).
**Status:** VERIFIED on 900 cohort documents with rows in all nine dependent tables.
**Evidence:** `purge_documents` deleted 600 documents in 115 ms and 5,000 in 0.4 s; a plain 5,000-row `DELETE` took
0.5 s. The cascade times by constraint (0.02 to 0.10 s for 5,000 rows each) show that every child is reached by an index. A
second purge of the same ids is a no-op. The purge also re-elects a surviving group's canonical document, or deletes
the empty group (X24).
**Retrieved:** 2026-12-02T18:04:10Z
**Implication for the spec (am.):** REQ-F2-04, -05, -06. Retention is `published_at <= now() - search_window()`, daily, in
batches of at most 5,000 until none is left, and replaces REQ-C1-12.

### F5 — Removal and the append-only log work end to end

**Claim:** A `remove` takes effect in one transaction, drops the document from search and from the next page of an older
frozen set, and the content is gone after the purge; the suppression remains and blocks re-ingest.
**Status:** VERIFIED (13 checks of the 34).
**Evidence:** the flags on `search_docs` and `search_text` turned false and `listable_documents` became empty at commit;
page 2 of a frozen set that held the document returned the other two; after `purge_documents` the row, text, summary, vector and
matches were gone while the `suppressions` row and its `scope_hash` remained. UPDATE and DELETE on `suppressions` and
`audit_log` are refused; a DELETE under `app.retention_purge = 'on'` succeeds. `ai_off` reached `search_docs.ai_input`
and removed the document from `llm_eligible_documents`.
**Retrieved:** 2026-12-02T18:04:10Z
**Implication for the spec:** REQ-F2-07, -08.

### F6 — Q-65's store: 24 hours, enforced by the database

**Claim:** A record older than 24 h cannot exist, a replay finds the completed response, a duplicate sees "in progress",
and a lapsed claim is taken over.
**Status:** VERIFIED (6 checks of the 34).
**Evidence:** the claim upsert returns a row to the first caller and none to the second; completion sets `expires_at` = `created_at` + 24 h
and 24 h + 1 s is refused by CHECK; a status without a response is refused; the purge deletes by `expires_at`; an
in-flight claim older than 2 min is taken over by a later request.
**Retrieved:** 2026-12-02T18:04:10Z
**Implication for the spec:** REQ-F2-09.

### F7 — The uuid key costs about 35 B a document in the scan table

**Claim:** On the same 50,000 rows, `search_docs` is 249 B heap + 98 B indexes under 0001 against 232 + 79 in 07_C2's
bigint shape: **+36 B a document**, of which +17 B is heap. `search_text` grows by 61 B of heap and 18 B of non-GIN
indexes (page packing: rows are about 1.8 KB).
**Status:** VERIFIED for the delta; the absolute sizes are synthetic (260-word bodies). 07_C2's shape on these rows measures
232 B heap, close to the 234 B that 13_D2 measured on real text.
**Evidence:** the same rows copied into both shapes, vacuumed, `pg_relation_size`.
**Retrieved:** 2026-12-02T17:57Z (tables unchanged by later edits to `documents` and `suppressions`)
**Implication for the spec (am.):** 13_D2's hot-tier figure (2,734 B a document, 1.46 M documents on 8 GB) becomes about
2,837 B (+3.8%) and about 1.41 M: the first version's 2,860 B less the 22.8 B measured for `documents_window_expires`,
which is gone (A3). F3 kept 1.46 M; O1 decides whether `assumptions.csv` moves; F2 does not edit it.

### F8 — 12_D1's user-state dump loses every monitor

**Claim:** A data-only restore of 12_D1's 15 tables into a migrated database drops all monitors, because
`monitors.query_space_id` references `embedding_spaces`, which is not in the list. A restore into an empty database
fails on every table (`pg_dump -t` omits enum types).
**Status:** VERIFIED.
**Evidence:** 1,000 monitors in the source, 0 after the restore; the error names `monitors_query_space_id_fkey`. Adding
`embedding_spaces` (restored first) gives 1,000. Restored identity sequences do not collide with the restored rows
(an insert after the restore took 1074, above the maximum of 1071).
**Retrieved:** 2026-12-02T18:05:09Z
**Implication for the spec:** REQ-F2-12. `legal_requests` (3-year retention, 11_C6) should join the list too.

### F9 — Method notes and interruptions

**Claim:** The container stopped at 18:00:49Z and restarted at 18:01:08Z during a load. The cause is unknown: Docker reported
no out-of-memory and no exit error, and this row did not stop it. The interrupted database was dropped and the load repeated from the applied 0001 (105 s); every number
in F3 to F6 comes from the repeated load, and F7's size comparison from an earlier one. The two test harness defects found on the way (a fixture
that did not contain the removed document, and a restore script whose argument did not split under `zsh`) were fixed
and re-run before any result was recorded.
**Status:** VERIFIED.
**Evidence:** `docker inspect` (StartedAt, OOMKilled false) and the server log (automatic recovery).
**Retrieved:** 2026-12-02T18:01:31Z
**Implication for the spec:** none. After a crash, UNLOGGED tables are empty: 07_C2 and 11_C6 already accept that for
`search_sets`, `rate_limits` and `inflight_leases`.

## 2. Conflicts and resolutions

Q-62's five are X1 to X5. The rest are beyond the five, resolved with best judgement as Q-62 allows. "Kind" says what differed.

| Id | Notes | Kind | Resolution in 0001 |
|---|---|---|---|
| X1 | 06_C1 · 07_C2 | key and names | `uuid` throughout; `document_id`, `outlet_id`, `syndication_group_id`, `is_group_canonical` (07_C2's `doc_id`, `source_id`, `syn_group_id`, `syn_canonical`) |
| X2 | 06_C1 · 07_C2 · 08_C3 | vector store | unpartitioned `doc_embeddings` (07_C2); the `embeddings` partitions and `window_week` are gone, and return with REQ-C2-26. `source_sha256` and `source_simhash64` (06_C1 D10) are kept in it. 08_C3 D10's insert targets `doc_embeddings` with `ON CONFLICT (document_id)` |
| X3 | 06_C1 · 07_C2 | `embedding_spaces` | 06_C1's table with `status`; 07_C2's template string in `input_template_version`; 07_C2's `active` boolean is gone (`status = 'active'` with a partial unique index) |
| X4 **(am.)** | 06_C1 · 07_C2 | read predicate | `listable` flag (live, no time in it) and the window bound on `published_at` on both search tables for retrieval; `listable_documents` for the re-check and for reads by id (X29) |
| X5 | 06_C1 · 07_C2 | extensions | `pg_stat_statements` stays; REQ-C2-01 changes |
| X6 | 06_C1 · 07_C2 | lexical column | `documents.lex` and its GIN index are dropped: `search_text` replaces them |
| X7 | 06_C1 D14 · 01_A1 · 08_C3 · 07_C2 | window date | a date that fails the rules is rejected at admission, so `published_at` is always the window date. The note's "fall back to `first_seen_at`" is removed. No extra column is needed; admission uses the same window: `published_at + search_window() > now() + 1 h` **(am.)** |
| X8 | 10_C5 · 06_C1 | state | 10_C5's two typed columns become the seeded keys `monitor_eval_through` and `monitor_eval_at` of `instance_state` |
| X9 | 10_C5 | missing column | `embedding_spaces.monitor_theta real`, NULL = unset |
| X10 | 10_C5 | type | `monitor_matches.syndication_group_id uuid`, no FK (group rows can be deleted before matches) |
| X11 | 06_C1 · 10_C5 | index order | `UNIQUE (document_id, monitor_id)`: the cascade from `documents` uses it; `ON CONFLICT (monitor_id, document_id)` works unchanged |
| X12 | all | unindexed foreign keys | added: `documents(origin_file_id)`, `document_aliases(survivor_id)`, `syndication_groups(canonical_document_id)`, `dedup_review_pairs(other_document_id)`, `console_sessions(account_id)`. Left unindexed: references to lookup tables that are never deleted |
| X13 | 06_C1 | retention clash | documents live up to 97 days and reference `ingest_files`, which 06_C1 deletes at 70: the file row is kept 104 days and deleted only when no document references it |
| X14 | 08_C3 | policy vs state | `voyage_free_tokens_remaining` is an `instance_state` key (it changes every batch, and policy is audited and journaled); `voyage_training_opt_out_at` stays in `policy_config` |
| X15 | 09_C4 · 06_C1 | duplicate column | `spend_calls.route` is the existing `feature`; one column |
| X16 | 08_C3 D6 | missing columns | `documents.origin_record_id uuid` (the WARC-Record-ID) and `origin_length` |
| X17 | 04_B1 · 06_C1 · 10_C5 (Q-65) | idempotency store | `idempotency_records` keeps the status and the serialised response (headers, content type and any SSE events) for 24 h; the CHECK bounds it. The response never holds a webhook secret: EP-08 and EP-14 re-derive it on replay (REQ-C1-25, -27) |
| X18 | 08_C3 | missing columns | `ingest_files.state_reason`, `documents.embed_failed_at`, and the partial index on `search_docs` for the late-vector backlog |
| X19 | 10_C5 | type | `monitors.query_embedding` is `halfvec(1024)` (the same type as `doc_embeddings.emb`) |
| X20 | 06_C1 D12 · 11_C6 | rate limits | `rate_limits` (GCRA) replaces minute rows: `quota_counters` refuses `rate_minute` by CHECK |
| X21 | 08_C3 · Q-51 | dropped tables | `candidate_records` and `outlet_candidates` are not in the schema; `dedup_review_pairs` stays (30 days) |
| X22 | 06_C1 | stats | `outlet_window_stats` counts over `listable_documents`, not over `status = 'live'` (which counted expired rows) |
| X23 | 05_B2 D7.3 · D7.7 | contradiction | the put-back needs the WARC location after the row is purged, and D7.3 says only the hashed key remains. `suppressions` may carry `origin_path, origin_offset, origin_length` (a pointer into a public archive, not content), only for document and URL scope, **never for `privacy_request` or `legal_order`** (CHECK; ruled, Q-69). **(am.)** The CHECKs now also refuse an offset or a length without a path |
| X24 | 06_C1 | deferred FK | deleting a canonical document violates `syndication_groups.canonical_document_id`: `purge_documents` re-elects the earliest listable member, or deletes the empty group |
| X25 | 12_D1 | dump list | user-state dumps are restored data-only into a migrated database and include `embedding_spaces` (restored first) and `legal_requests` (F8) |
| X26 | 07_C2 D10 | retrieval mode | `search_sets.retrieval` is the mode actually served (after a degradation) |
| X27 | 06_C1 Appendix A | check | `documents`'s `content_class` check is 06_C1's, unchanged (a stricter form was tried and reverted: no note needs it) |
| X28 | 09_C4 | fallback | the hard-predicate re-run filters `ai_input` **and** `NOT teaser_only` on `search_docs` |
| X29 **(am.)** | 18_F3 (REQ-F3-03) · 06_C1 · 07_C2 · first 0001 | window | `documents.window_expires_at`, its index and its CHECK are gone. `search_window()` reads `policy_config.window_days`; the two views and the retrieval bound use it; `listable` is `status = 'live'`; `documents_published` covers every status, for retention; `window_expires_at` stays as a computed column of `listable_documents` (B1's field) |
| X30 **(am.)** | 16_F1 D8 · 11_C6 | enum-like CHECK | `api_keys.revoked_reason` gains `leak_http` |
| X31 **(am.)** | 18_F3 · 17_F2 | REQ-C1-12 | 18_F3 amends it, this note had voided it: it stays **void** (no partitions); its window text is in REQ-C1-13 and REQ-F2-04 |

**Added without a note behind them** (F2's own, all rejected-state guards found by the consistency check):
`search_sets` ids and scores have equal length; a monitor's `query_space_id` and `query_embedding` are both set or both
null; `legal_requests.closed_at` is set exactly when `state = 'closed'`; `quota_counters.used >= 0` (compatible with
11_C6's `WHERE used > 0` refund); three `suppressions` shape checks (X23's are beside them); a key's
`secret_sha256` is 32 bytes and its
`display_prefix` matches the key alphabet.

## 3. Decisions

### D1 — API key format: `esk_` + 43 base62 + 6-character CRC32

**Decision:**
- Alphabet, in value order: `0-9A-Za-z`. Body: 43 base62 characters from 256 random bits (62^43 ≈ 2^256.03).
- Checksum: the CRC32 of the 43 characters, base62, left-padded with `0` to 6 (62^5 < 2^32 < 62^6, so 6 is enough).
- The key is 53 characters; scanner regex `\besk_[0-9A-Za-z]{49}\b`. Display prefix: the first 12 characters.
- `secret_sha256` = SHA-256 of the UTF-8 bytes of the whole key, 32 bytes.
- **Test vector** (synthetic: it can never be issued, as its body is the sequential alphabet):
  body `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefg`, checksum `37cCQ0`, hash
  `043a463f15aa19828c3dcb5552e37f1c146e54c2fdf3de2c9b867037a6a67af5`, prefix `esk_01234567`.
- A malformed key or a wrong checksum is a 401 before any database read.

**Alternatives rejected:** B1 D9's 43 base64url characters without a checksum (secret scanners cannot validate it
offline, `-` and `_` blur word boundaries, and no key exists yet to migrate).
**Why:** 11_C6 D4, OQ4; 15_E1 OQ7.
**Revisit when:** a scanner programme needs a different shape.

### D2 — One writer per derived fact

**Decision:** `sync_search_rows(uuid[])` is the only writer of `search_docs` and `search_text`'s mirrored columns after insert;
`purge_documents(uuid[])` is the only deleter of `documents`. Both are called in the transaction that changes the document.
A lint rejects any other writer (REQ-C2-11).
**Alternatives rejected:** triggers on `documents` (they fire on every re-capture and every unrelated column, and
06_C1 D11's fenced batches already know the ids); a guard trigger on the search tables.
**Why:** REQ-C2-11, X4, X24; F4, F5.
**Revisit when:** a second writer is needed.

### D3 — What 0001 leaves to later migrations

**Decision:** 0002 (M1) grants roles; the journal triggers come with REQ-C1-17 at M4, with `legal_requests` added to
their table list. 06_C1's SECURITY DEFINER partition functions are void. `policy_config` is seeded from
`config/policy_defaults.toml`, not by DDL: `window_days` 90, with `ON CONFLICT DO NOTHING`, and after any user-state
restore (A4) **(am.)**. 0002 grants `SELECT` on `policy_config` to every role that reads the views **(am.)**.
**Why:** 06_C1's migration 0002 paragraph; REQ-E1-18.
**Revisit when:** never, for 0001.

## 4. Mapping of affected requirements

Ids not listed are **kept**. "Text" is the new wording where the change is to the text.

| Id | Fate | New text or reason |
|---|---|---|
| REQ-C1-02 | keep | extensions `vector`, `pg_stat_statements` and at most C2's one more; unchanged |
| REQ-C1-03 | amend | "The schema is `docs/design/schema/0001_init.sql`, applied by numbered migrations under an advisory lock, with checksums." Acceptance: a fresh migrate matches the snapshot; a second run is a no-op; an edited migration fails |
| REQ-C1-08 **(am.)** | amend | "Candidate generation reads `search_docs` and `search_text` with `listable` and the window bound on `published_at`; hydration and reads by id read only `listable_documents` and `llm_eligible_documents`; the lint names these four relations." |
| REQ-C1-09 | keep | columns unchanged |
| REQ-C1-12 | **void** | partitions are gone (X2); replaced by REQ-F2-04 |
| REQ-C1-13 **(am.)** | amend | "The window is configuration (`window_days`, default 90, 30 to 90). Reads exclude a document at exactly `window_days` × 24 h after `published_at`; a shorter value hides documents at once on every read path; physical deletion follows within 7 days, so within 97 days; a document outside the window is rejected at admission." Fixtures at 89, 91 and 98 days at 90, and at 59, 61 and 89 at 60 |
| REQ-C1-14 | amend | "… `purge_documents` deletes removed documents within 24 h." |
| REQ-C1-17, -18, -22 | keep | `legal_requests` joins the triggers at M4 |
| REQ-C1-23 | amend | expiry is 30 min (REQ-D2-10); otherwise unchanged |
| REQ-C1-24 | keep | states `generating`, `ready`, `unsummarizable`, `failed`; text only when `ready` (CHECK) |
| REQ-C1-25 | amend | "… the sweep cursor is `instance_state.monitor_eval_through`"; `evaluated_through` is gone |
| REQ-C1-26 | keep | the dedup tables and indexes are unchanged |
| REQ-C1-27 | amend | "Query text appears only in `monitors.q` and in `idempotency_records.response` for at most 24 h. A stored response holds no webhook secret" |
| REQ-C1-28, -29 | keep | — |
| REQ-C2-01 | amend | "Retrieval runs on Postgres 18 with pgvector ≥ 0.8.7 (0.8.x); `pg_stat_statements` is also installed; no BM25 extension at launch." Image check: `plpgsql`, `vector`, `pg_stat_statements` |
| REQ-C2-02 | amend | "The retrieval tables are 0001's `search_docs`, `search_text`, `doc_embeddings`, `embedding_spaces` and `lexeme_df`." |
| REQ-C2-03, -08, -18 | amend (names) | `doc_id` reads `document_id`; `syn_group_id` reads `syndication_group_id`; behaviour unchanged |
| REQ-C2-12 **(am.)** | amend | names as above; "`copy_count` = listable members **inside the window**" (the flag alone no longer says so) |
| REQ-C2-06, -07, -17, -24, -26 | keep | — |
| REQ-C2-10 **(am.)** | amend | "Every hard filter (`listable`, window, …)": the window filter is `published_at >= $lo`, with `$lo` the later of the request's bound and `now() - search_window()`, read once per request |
| REQ-C2-11 **(am.)** | amend | the one function is `sync_search_rows`, called in the transaction of each suppression, publication, rights, date, outlet or group change. Retention expiry and a change of `window_days` need no call |
| REQ-C2-22 | keep | with X28 |
| REQ-C3-05 **(am.)** | amend | D4's window row reads "`published_at` + `search_window()` > now + 1 h"; D11's backfill covers `window_days` of files |
| REQ-C3-13, -15, -16 | keep | -15's write target: `doc_embeddings`, `ON CONFLICT (document_id)` (X2) |
| REQ-C3-06 | **void** | Q-51 |
| REQ-C3-12 | keep | `dedup_review_pairs` stays |
| REQ-C3-24 | amend | "… the WARC location comes from `suppressions.origin_path, _offset, _length` (X23) for removed documents, and from `documents.origin_*` otherwise" |
| REQ-C4-13, -14, -15 | keep | — |
| REQ-C4-17 | amend | `route` reads `feature` (X15) |
| REQ-C4-30 | keep (done) | the C1 part of 09_C4's amendments is in 0001 |
| REQ-C5-01 **(am.)** | keep | the 30-day rule is `published_at > now() - interval '30 days'`, beside `listable_documents` (section 6) |
| REQ-C5-02, -03, -04, -06, -09, -10 | keep | the cursor is an `instance_state` key (X8); θ is `embedding_spaces.monitor_theta` (X9) |
| REQ-C5-07 | keep | NULL embedding and space while the leg is pending; the CHECK allows it |
| REQ-C5-18 | keep (done) | applied here |
| REQ-C6-04 | keep | Q-48: 30 days |
| REQ-C6-06, -10, -11, -18, -20, -21, -24, -28 | keep | `rate_limits`, `legal_requests` and the 13 other columns are in 0001 |
| REQ-C6-09 | amend | "Keys use F2 D1's format." Drop "or B1 D9's" |
| REQ-C6-15 **(am.)** | amend | Q-49: "a live key in a URL is **revoked at once**" (`leak_url`); a live key sent in clear, `leak_http` (REQ-F1-12) |
| REQ-B1-02 | amend | the key is `esk_` + 43 base62 + 6 checksum characters (D1), replacing "43 base64url characters" in D9 |
| REQ-B1-31, -42 | keep | — |
| REQ-B1-36 | amend | "the stored response lives 24 h, then is purged (Q-65); the privacy policy says so; a replay that returned a webhook secret re-derives it" |
| REQ-B2-17 | amend | "… and a suppression of a document records its WARC location, except for privacy requests and legal orders" (X23) |
| REQ-B2-18, -19, -29, -36 | keep | — |
| REQ-B2-30 **(am.)** | amend | "A daily job deletes every document (body, vectors, summary, row) whose window date is older than `window_days`; no document survives past 97 days." Clock fixtures as REQ-C1-13 |
| REQ-B2-20 **(am.)** | amend (ruled, Q-69) | "… only the hashed scope key, effect, basis **and, except for `privacy_request` and `legal_order`, the WARC location** remain" |
| REQ-A1-03, -05, -A2-09, -A3-16 | keep | — |
| REQ-D1-20 | keep | the lint applies to later migrations |
| REQ-D1-22 **(am.)** | amend | the table list adds `embedding_spaces` and `legal_requests` and **drops `schema_migrations`**; the restore is data-only into a migrated database (X25), before any seeding (A4) |
| REQ-D2-03, -04, -10 | keep | — |
| REQ-D2-08 **(am.)** | keep | one index of the hot tier is gone (`documents_window_expires`); the figure changes with F7 (O1) |
| REQ-F3-03 **(am.)** | keep (done) | applied here; REQ-F2-16 and -17 carry the mechanism |
| REQ-F3-06 **(am.)** | keep | no schema change: the cut is one update of the month's `variable_month` row (A1) |
| REQ-F1-12 **(am.)** | keep (done) | `leak_http` is in the CHECK |
| REQ-E1-18 | amend | "… 0001 is `docs/design/schema/0001_init.sql`, applied as F1 records; later migrations are additive" |

## 5. New requirements

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-F2-01 | MUST | M0 | `docs/design/schema/0001_init.sql` is the only definition of these objects; it is applied by the runner in one transaction on the pinned image by the superuser owner. | It applies on the pinned digest with exit 0; a second run is a no-op through `schema_migrations`. |
| REQ-F2-02 | MUST | M0 | A snapshot test pins the applied catalog **(am.)**: 43 tables, 98 indexes, 31 enums, 30 foreign keys, 31 checks, 4 functions, and every column's type, default and nullability. | CI compares the applied catalog with the snapshot; an edited 0001 fails. |
| REQ-F2-03 | MUST | M1 | `sync_search_rows` is the only writer of the mirrored columns of `search_docs` and `search_text`. | A lint finds no other `UPDATE` of those columns; the mirror equals the document after every status, rights, date, outlet or group change **(am.)**. |
| REQ-F2-04 **(am.)** | MUST | M1 | The daily retention job deletes documents with `published_at <= now() - search_window()` through `purge_documents`, in batches of at most 5,000 until none is left; it fails with an alert when `search_window()` is NULL or a document older than 97 days remains; replaces REQ-C1-12. | Clock fixtures at 89, 91 and 98 days at `window_days` 90: 89 stays, the others are unreadable at once and gone after the run; the same at 59 and 61 days at 60; a second run deletes nothing. |
| REQ-F2-05 | MUST | M1 | `purge_documents` re-elects the canonical of a group whose canonical is deleted (the earliest member, one inside the window first **(am.)**) and deletes a group with no member. | The three group fixtures of F4, and one whose earliest member is outside the window; no row violates the deferred FK. |
| REQ-F2-06 | MUST | M1 | Every foreign key to `documents` cascades or is a restrict, and each referencing column is index-leading; the deletion of a document leaves no row in its nine dependent tables. | The F4 fixture; a catalog test that lists the referencing columns. |
| REQ-F2-07 | MUST | M1 | A `remove` runs in one transaction: the suppression, `status = 'removed'`, the flags through `sync_search_rows`, the summary deletion; the purge runs within 24 h; suppressions and `audit_log` refuse UPDATE and DELETE except under the retention flag. | F5's checks, in CI. |
| REQ-F2-08 **(am.)** | MUST | M1 | `suppressions.origin_path`, `_offset` and `_length` may be set only for document and URL scope and never for `privacy_request` or `legal_order` (CHECKs, Q-69); put-back reads them. A later suppression of those two bases with the same `scope_hash` sets earlier rows' pointers to NULL, and nothing else on those rows ever changes (Q-73, section 8). | The CHECK fixtures of F5, REQ-C3-24's fixture and section 8's checks. |
| REQ-F2-09 | MUST | M3 | The idempotency store (Q-65): 24 h from `created_at` at most (CHECK); in-flight claim 2 min; replay of the stored status and body; 409 while in flight; 422 on another fingerprint; purge every 5 min; a stored body never holds a webhook secret. | F6's checks; a canary secret is absent from `idempotency_records`. |
| REQ-F2-10 | MUST | M1 | `ingest_files` rows live 104 days and are deleted only when no document references them. | A referenced file cannot be deleted; an unreferenced old file is deleted. |
| REQ-F2-11 | MUST | M1 | API keys follow D1, with the vector of D1 in the test suite; the checksum is verified before any database read. | The vector reproduces byte for byte; a one-character change gives 401 with zero SQL statements. |
| REQ-F2-12 **(am.)** | MUST | M4 | The `userstate/` dump covers D1's list plus `embedding_spaces` and `legal_requests`, less `schema_migrations`; the cold path restores data-only into a migrated database, `embedding_spaces` first, before policy or registry seeding. | The D1 drill also counts the monitors (F8) and checks a non-default `window_days` after the restore. |
| REQ-F2-13 | MUST | M1 | 07_C2 §4 and 10_C5 D2 and D5 use 0001's names (section 6); each has a test that runs it. | One integration test per shape of F3. |
| REQ-F2-14 | MUST | spec | O1 folds section 6, 2 and 4 and adds no definition of these objects elsewhere; the catalog comparison of F2 re-runs whenever a note adds a column. | Review; the check's output with 0 unresolved. |
| REQ-F2-15 | SHOULD | M0 | `pg_stat_statements` is created by the superuser owner; the application roles are never superusers (REQ-C1-22). | A privilege test per role after 0002. |
| REQ-F2-16 **(am.)** | MUST | M1 | `search_window()` is the only reader of `window_days`. A request reads `now() - search_window()` once, with the ingest clock and in the same snapshot, and uses it for the retrieval bound `$lo`, `freshness.window_start` and `window-clamped`; nothing caches it. Every query on `search_docs` or `search_text` that serves a request or a monitor bounds `published_at` or joins a view (the `lexeme_df` rebuild and the late-vector backlog serve neither); every other read goes through the two views. In a filter the function is called as a scalar subquery. The command that changes `window_days` is audited and refreshes `outlet_window_stats`. | A4's checks in CI: at 90 and then at 60, every read path drops the 61- and 89-day rows in the next transaction with no row rewritten; a lint finds no other reader and no unbounded query on the search tables. |
| REQ-F2-17 **(am.)** | MUST | M1 | `window_days` is a number from 30 to 90 (CHECK). With the key missing, reads show nothing and retention deletes nothing; `migrate` and the API refuse to start without it. Seeding is `ON CONFLICT DO NOTHING`. | The refusals of A4; a start with the key deleted fails. |

## 6. Superseded DDL and restated SQL

**Superseded by 0001** (later notes win in the order listed; the owner's text stands only for its *rules*, not its DDL):

| Source | Superseded part |
|---|---|
| 06_C1 | all of Appendix A, and the "migration 0002 partition functions" paragraph |
| 07_C2 | all of §5; §4's SQL, as restated below |
| 08_C3 | the schema delta in open question 3 (candidate tables void by Q-51); D10's conflict target |
| 09_C4 | the schema delta in open question 3 |
| 10_C5 | the §5 DDL delta table; D2 and D5's SQL, as restated below |
| 11_C6 | the schema and secret delta table (DDL rows) |
| 13_D2 | the enum (`rerank_daily`) and budget row (`voyage_day`) |
| 16_F1 **(am.)** | open question 4 (`leak_http`), applied |
| 18_F3 **(am.)** | open question 6 (no stored expiry), applied; "06_C1 `window_expires_at`" is a computed view column |

The lexical leg reads as follows; level 2 substitutes the relaxed query. The dense leg and 10_C5's `new_window`
(restated with `t.listable`, X4) differ only in names. `$lo` is the window bound **(am.)**:

```sql
-- once per request, in the retrieval transaction: $lo = greatest(window_start, the request's published_after)
SELECT seq, now() - search_window() AS window_start FROM ingest_clock;

WITH m AS MATERIALIZED (
  SELECT document_id FROM search_text
  WHERE tsv @@ $tq AND listable AND published_at >= $lo AND published_at < $hi
  ORDER BY published_at DESC LIMIT 5001)
SELECT t.document_id, t.syndication_group_id, t.is_group_canonical, ts_rank(t.tsv_head, $tq, 1) AS r
FROM m JOIN search_text t USING (document_id)
ORDER BY r DESC, t.published_at DESC, t.document_id LIMIT 200;

-- 10_C5 D2: the window's documents
SELECT d.document_id, d.ingest_seq, d.outlet_id, t.syndication_group_id, t.tsv, t.tsv_head, e.emb
FROM listable_documents d JOIN search_text t USING (document_id) LEFT JOIN doc_embeddings e USING (document_id)
WHERE d.ingest_seq > $lo AND d.ingest_seq <= $hi AND t.listable AND d.published_at > now() - interval '30 days';

-- copy_count: the flag no longer carries the window
SELECT syndication_group_id, count(*) FROM search_docs
WHERE listable AND published_at > now() - (SELECT search_window()) AND syndication_group_id = ANY ($groups) GROUP BY 1;

-- retention, repeated until no row
SELECT document_id FROM documents WHERE published_at <= now() - (SELECT search_window()) ORDER BY published_at LIMIT 5000;
SELECT purge_documents($ids);
```

`published_at > now() - 30 days` is 10_C5's "window date within 30 days"; the view adds the window. (In the sweep, `$lo`
and `$hi` are ingest-clock values.) The sweep's crossed join and
its post-filters (θ, `lex`) are unchanged from 10_C5 D2. 10_C5 D5's outbox and delivery claim keep their text: their tables have the same
column names in 0001 (F3).

## 7. Addendum (2026-12-02) — the window at read time, `leak_http`, Q-66 to Q-69

Rows marked **(am.)** above follow from this section. Where it and an older row disagree, it wins.

### A1 — What 16_F1, 18_F3 and Q-66 to Q-69 ask of the schema

| Source | Asks | In 0001 |
|---|---|---|
| 16_F1 D8, OQ4, REQ-F1-12 | revocation reason `leak_http` | **added** to the `api_keys.revoked_reason` CHECK |
| 16_F1 D5, REQ-C6-16 | IP addresses only as an HMAC | nothing to change; no `inet` or `ip` column exists (checked) |
| 16_F1 D7, D9, D12; Q-67 | block list, egress counter, shut flag, shaper | host state, not Postgres: no table, no change |
| 16_F1 D7 (`ip_rate`, `ip_inflight`, failed-auth exemption) | per process, before any SQL | no change |
| Q-68 | port 80 refused | no change |
| 18_F3 REQ-F3-01, -02, -07 | budget names, quotas, limits; no phase | the five budget names stand; quotas are in `config/quotas.toml`; no change |
| 18_F3 REQ-F3-03, Q-43 | window from `window_days`, no stored expiry | **changed** (A2) |
| 18_F3 REQ-F3-06, Q-66 | `variable_month` cut to $22.93 for the rest of the month | no change: one idempotent update of the month's row, `cap = least(cap, greatest(22.93, committed + reserved))`, run by the job that reads the control file; a later write from configuration must not raise it |
| 18_F3 REQ-F3-08 to -19 | labelling, evaluation vendors | outside the product database; no change |
| Q-69 | pointer kept, never for privacy requests or legal orders | the path CHECK stood; **tightened** so an offset or length cannot stay without a path, and a path needs its offset (open question 6 for earlier rows) |
| Q-72 | idempotency answers in snapshots | no change |

### A2 — Mechanism

**Decision:**
- `search_window()` (STABLE, PARALLEL SAFE, SQL-standard body) returns `24 h × window_days` from `policy_config`. It is the
  only reader of the key.
- `listable_documents` and `llm_eligible_documents` filter on `published_at > now() - (SELECT search_window())`.
- Candidate generation binds `published_at >= $lo`, with `$lo` the later of the request's bound and
  `now() - search_window()`, read once in the retrieval transaction (REQ-F3-03: "once per request by a single
  function"). 07_C2's leg text is unchanged; a leg that forgot the bound would lose ranks,
  not leak, because hydration re-checks in the views.
- `listable` is `status = 'live'` only. A change of `window_days` is one row update and rewrites no document row.
- `documents.window_expires_at`, its CHECK and its index are gone. The API field is a computed column of
  `listable_documents`.
- Retention reads `published_at <= now() - search_window()` over `documents_published`, now without a status filter.
- **97 days:** the CHECK holds `window_days` to 30–90, and deletion follows expiry within 7 days (daily job), so 90 + 7.
  The floor is 18_F3 D2's 30; a lower value needs a migration, which is the operator question D2 asks for.
- Hours, not days: `interval '60 days'` moved by one hour across a daylight-saving change in a New York session; the
  function's length did not.

**Alternatives rejected:**
- *The bare call in a filter:* it runs once per row: 81 to 84 ms for the dense leg on 50,000 rows, against 16 to 17 ms
  with the scalar subquery.
- *The scalar subquery inside the legs:* not rejected on speed, which is mixed (A3, run 1). It was faster on both lexical
  legs and on the prepared dense leg, and slower on the dense leg planned each time. Rejected because the request needs
  the value once anyway (`freshness.window_start`, `window-clamped`), one value keeps the two legs consistent, and the
  leg text of 07_C2 stays. M1 may revisit it for the lexical leg.
- *A time-encoding `listable` refreshed by a job:* it hides late, and rewrites a third of the search tables per step.
- *A default in SQL for a missing key:* a stored 90 by another name. NULL hides everything and deletes nothing.
- *A configuration setting (`SET`):* not audited, and it needs a reload on each connection.

**Why:** REQ-F3-03, Q-43. **Revisit when:** the window needs per-source values (the Episteme adapter's retention classes).

### A3 — Read cost against the previous predicate

`pgbench` inside the container, one client, 50,000 synthetic documents per schema (same generator, different samples, so
query vectors and group ids differ), 2 CPUs, both databases vacuumed and analysed first, rounds alternating. Other
containers ran on the machine. Milliseconds, previous → now.

**Run 1** (18:28Z–18:34Z): best average of 5 rounds, every shape.

| Read | Prepared | Extended (planned each time) |
|---|---|---|
| Clock read (now with the window start) | 0.081 → 0.119 | 0.156 → 0.223 |
| Lexical leg, 3 keywords | 0.97 → 1.04 | 1.48 → 1.47 |
| Lexical leg, broad word | 38.0 → 30.7 | 38.3 → 38.4 |
| Dense leg, whole window | 17.2 → 19.2 | 10.5 → 11.2 |
| Dense leg, 7 days | 3.28 → 2.86 | 4.19 → 3.68 |
| Similar documents | 16.3 → 11.6 | 10.5 → 11.0 |
| Hydration of 10 cards | 0.290 → 0.287 | 0.760 → 0.791 |
| `llm_eligible_documents`, 10 documents | 0.336 → 0.281 | 0.734 → 0.695 |
| URL lookup | 0.156 → 0.164 | 0.262 → 0.314 |
| `copy_count`, 10 groups (new predicate) | 0.261 → 0.335 | 0.345 → 0.384 |
| Matches poll | 0.503 → 0.572 | 0.634 → 0.718 |
| Whole request: clock, both legs, hydration | 17.2 → 17.9 | **12.6 → 15.3** |
| *New only:* scalar subquery inside the leg: 3 keywords / broad / dense | 0.93 / 25.8 / 17.0 | 1.29 / 24.1 / 16.0 |
| *New only:* dense, bare call per row | 80.9 | 84.0 |

**Run 2** (18:37Z–18:38Z): because the parts of run 1 do not add up to its whole-request row, seven shapes were run again,
extended only, median of 8 rounds. `es` had been changed by the lifecycle checks, so the new schema was read from a clone
of it taken before them. Within one shape the slowest round was up to 1.4 times the fastest.

| Read | Extended |
|---|---|
| Clock read | 0.153 → 0.197 |
| Dense leg, whole window | 10.49 → 10.00 |
| Similar documents | 9.15 → 9.37 |
| Hydration of 10 cards | 0.615 → 0.696 |
| `llm_eligible_documents`, 10 documents | 0.653 → 0.643 |
| `copy_count`, 10 groups | 0.318 → 0.386 |
| Whole request | 12.90 → 12.39 |

**Reading:** the two runs use different statistics and databases and are not pooled. The clock read, `copy_count` and the
poll cost 0.04 to 0.08 ms more in every measurement taken. The legs and the whole request show no consistent sign (the
whole request is +2.7 ms in one run and −0.5 ms in the other, inside the spread of the rounds), so no leg cost is
established, and one of up to a few ms is not excluded. `documents` indexes shrink by 22.8 B a document.

### A4 — Checks run

| Set | Result |
|---|---|
| Apply: 3 fresh databases, the final file | exit 0, no output, 155 to 271 ms; a second apply fails (`type "doc_status" already exists`). The rows below ran on the file before its last edit, which changed comments only: the two schema dumps are identical |
| F2's 34 retention and removal checks | all pass; two read the flag **and** the window bound, since the flag no longer carries time, and the 97-day check reads `published_at` |
| F3's 43 query shapes plus 4 (clock and window start, similar anchor, copies, retention batch) | all 47 plan and run; `copy_count`, the sweep and the leg bound are the restated text; the retention batch uses `documents_published` |
| Window, 67 checks on a clone | all pass, below |
| Schema items, 30 checks | all pass: the 8 revocation reasons (and an unknown one refused), Q-69's CHECKs by basis and scope, Q-66's cut, the absences of A1 |
| Consistency script | first 5 unresolved (the objects X29 removes or changes); 0 unresolved and 0 without a source once 16_F1's and 18_F3's deltas, X29 and X30 were entered in it (F2) |
| Dump and restore | a full `pg_dump` and restore works with the materialised view (the function body is bound at creation); user-state restore below |

Window checks, in order: at 90, cohorts of 59, 61, 89 and 91 days with rows in every dependent table; every path shows 59, 61
and 89 and hides 91. Then `UPDATE policy_config` to 60 (1.4 ms), and in the next transaction of the same and of other
connections, including prepared generic plans, the 61- and 89-day rows are hidden on every path: search (both
legs and page 2 of an older frozen set), similar (candidates and the anchor lookup), documents (by id, URL, merged alias
and copies), `copy_count`, the cached summary, `llm_eligible_documents`, the matches poll, the webhook payload and the
sweep's window rows. No document, `search_docs` or `search_text` row was rewritten. A snapshot that was open keeps its old view, and its
next transaction hides. Lengthening back to 90 shows the rows again until they are deleted, and not after. Retention at 60
deleted 9,627 documents (6,000 of them aged by the fixture) in 2 batches of at most 5,000 in 1.3 s, with nothing inside the window lost, no dependent row
left, the groups consistent and nothing past 60 days stored. 29, 91, 0, −60 and every non-number are refused. With the key
missing, nothing is readable and nothing is deleted. Excluded at exactly `window_days`, included 1 µs later. A reader role
needs `SELECT` on `policy_config` besides the views, because a function in a view runs with the caller's rights.

Findings from the restore test, not from the window itself:
- Seeding before the user-state restore loses the operator's policy: the `policy_config` COPY fails on the seeded key,
  so `window_days` 60 came back as 90 and the dump's other policy row was lost too. Restore first, then seed with
  `ON CONFLICT DO NOTHING` (60 stayed 60).
- `schema_migrations` in 12_D1's list fails the same way in any migrated database. It leaves the list (REQ-F2-12).

`outlet_window_stats` is the one derived store: counts stay at the old window until refreshed (`CONCURRENTLY` works inside
the transaction that changes the policy), so the command that changes `window_days` refreshes it (REQ-F2-16).

### A5 — Not run

- Sizes and times at a million documents, on amd64, and on the VM class. F7's `search_docs` and `search_text` comparison
  was not repeated (those tables are unchanged); only the `documents` indexes were measured.
- The full user-state drill of F8; only `policy_config` and `schema_migrations` were dumped and restored.
- Migration 0002, the journal triggers, the admission code and the operator command: they do not exist yet; their
  predicates were run as SQL.
- The window under concurrent writers. The change is one row; the checks used one writing and two reading connections.
- A window run stopped at 18:34:39Z because Docker Desktop restarted (exit 0, not out of memory; this row did not restart
  it). The container was started again and the window checks repeated on a fresh clone. In an earlier window run, one
  check failed on its fixture (too few documents past 60 days for a second batch); the fixture was enlarged. Every
  number above is from a complete run. The container has been removed.
**Retrieved:** 2026-12-02T18:20Z–18:38Z

### A6 — Conflicts settled

| Conflict | Settled |
|---|---|
| 18_F3 amends REQ-C1-12; this note voided it | void stands (X31) |
| REQ-F3-03 (no stored expiry) against 04_B1's `window_expires_at` field and 06_C1's column | the field stays, computed; the column goes |
| REQ-C2-11 and REQ-F2-03 (the flag written at retention expiry) against REQ-F3-03 | the flag carries no time |
| `copy_count` = listable members (07_C2 D6) | listable **and** inside the window |
| 08_C3 D4 and D11, 06_C1 D14 (literal 90 d at admission and backfill) | `search_window()` |
| F2's "`listable` member first" in the group election | inside the window first, then the earliest |
| 12_D1's dump list and 17_F2 D3's seeding order | restore, then seed; `schema_migrations` out |
| 18_F3's "30–90" against a free `policy_config` value | CHECK, with 90 as a ceiling, not an expiry |

## 8. Addendum (2026-12-02, review) — Q-73, the one audited erase

**Decision:** `forbid_mutation()` allows one UPDATE: on `suppressions`, when the new row equals the old one except that
`origin_path`, `origin_offset` and `origin_length` are NULL, and a row with the same `scope_hash`, basis
`privacy_request` or `legal_order` and `is_lift = false` exists. No setting opens it: the condition is in the data. The
command that records such a suppression runs the erase in its own transaction, for every row of that `scope_hash` that
holds a pointer, and writes one `audit_log` row for each. Migration 0002 grants `es_api`
`UPDATE (origin_path, origin_offset, origin_length)` on `suppressions` and no other update. A host-scope order has no
`scope_hash` and erases nothing. Copies in the journal and the dumps age out on their own lifecycles.
**Alternatives rejected:** *a setting like `app.retention_purge`* (any session that sets it could edit any pointer);
*a SECURITY DEFINER function* (a fifth function, owned by a superuser, for a rule that the trigger and a column grant
hold).
**Why:** Q-73. REQ-F2-08 and REQ-B2-17 carry it.

| Set | Result |
|---|---|
| Apply: 3 fresh databases, pinned image, PostgreSQL 18.7 | exit 0, no output, 154 to 229 ms; a second apply fails (`type "doc_status" already exists`) |
| Catalog | unchanged: 43 tables (3 UNLOGGED), 98 indexes (4), 2 views, 1 materialized view, 31 enums, 30 foreign keys, 31 checks (29 in `public`), 4 functions, 2 triggers |
| `pg_dump -s` against the previous file | only the body of `forbid_mutation()` differs |
| Q-73, 23 checks | all pass: refused before a qualifying row exists, on a host-scope legal order alone, and on a privacy **lift** alone; the insert, the erase and its audit rows commit together as `es_api`; nothing but the pointer columns changes; another `scope_hash`, a new pointer value, any other column and a mixed update are refused; without the column grant, and for any other column, `es_api` is denied; DELETE and the audit log stay closed; the purge setting still deletes and still refuses an update; Q-69's CHECKs hold |
| Dump and restore | `pg_dump -Fc` and restore of the whole database, and a data-only restore of `suppressions` after the erase, exit 0 |

The other removal, retention, shape and window checks (F2, F3, A4) were not run again: the schema dump shows that nothing
they read changed.
**Retrieved:** 2026-12-02T19:56Z–19:57Z

**Comments only (2026-12-02, review of the fold).** Two comments now follow Q-81: the keys of `instance_state`, and what
copies `policy_config`. On the pinned image the file and its predecessor apply to fresh databases without output, their
`pg_dump -s` outputs are identical, and the catalog still has 43 tables and 98 indexes.
**Retrieved:** 2026-12-02T21:27Z

## Open questions

1. **Closed (Q-69):** the pointer is kept, never for privacy requests or legal orders (X23).
2. **Closed (Q-72):** idempotency answers inside disk snapshots are accepted and disclosed.
3. For O1: should `assumptions.csv` move to about 2,837 B a document (F7)?
4. For D1: the dump list changes as REQ-F2-12 says; D1's note is frozen, so the change arrives by O1's fold.
5. `pg_stat_statements` needs a superuser owner (F1). If 0002 gives migrations a non-superuser role, the extension must
   be created before it. Recommendation: keep `es_owner` superuser on a single-tenant cluster.
6. **Closed (Q-73, section 8).** Q-69 across rows. The CHECK is per row and the log is append-only: when a privacy
   request or a legal order arrives for a document that an earlier suppression (for example a publisher request) already covers, the
   earlier row keeps its pointer (verified: the later row holds none, and clearing the earlier one is refused).
   Recommendation: let that one command clear the three pointer columns of earlier rows with the same `scope_hash`, as
   the only exception in `forbid_mutation`, audited; copies in the journal and the dumps age out on their own
   lifecycles. The alternative keeps the log strictly append-only and accepts the old pointer.
7. For O1 and M1 (not caused by the window): on 50,000 documents the prepared dense leg ran through `search_docs_pub`
   and took 17 to 19 ms, against 10 to 11 ms when planned each time (sequential scan), before and after this change.
   07_C2's session settings may want `plan_cache_mode = force_custom_plan` for `es_api`; that setting itself was not
   measured, and planning each time costs the short reads 0.1 to 0.5 ms (A3).

## Spec requirements emitted

REQ-F2-01 to REQ-F2-17 (section 5).

## Register deltas

- **Glossary:** *mirror row* (a row of `search_docs` or `search_text` that repeats document fields); *put-back*
  (lift plus re-ingest from a recorded WARC location); *user-state dump* (12_D1's `userstate/`); *search window*
  (`window_days` × 24 h back from the transaction clock, as `search_window()` returns it).
- **Risks:** RK-F2-1 the size of the search tables under real text is an extrapolation of F7's synthetic load;
  RK-F2-2 the consistency check transcribes prose deltas by hand (F2); RK-F2-3 a restore that omits
  `embedding_spaces` loses monitors silently (F8); RK-F2-4 shortening `window_days` is irreversible once the next daily
  retention run has deleted the documents (the CHECK's floor of 30 bounds a typing error).
- **Sources:** the pinned image was pulled in this session (F1); no vendor fact or price is used here.
