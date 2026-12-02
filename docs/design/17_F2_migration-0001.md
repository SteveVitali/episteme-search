# 17_F2 — Migration 0001

**Stream:** F
**Ledger rows covered:** F2
**Researched:** 2026-12-02
**Author:** row worker (F2)
**Depends on notes:** 01_A1, 02_A2, 03_A3, 04_B1, 05_B2, 06_C1, 07_C2, 08_C3, 09_C4, 10_C5, 11_C6, 12_D1, 13_D2, 15_E1
**Confidence overall:** high for what was run (apply, lifecycle, query shapes, consistency check); medium for sizes at
production text lengths, because the load was synthetic (F7).

Rulings applied: Q-48, Q-49, Q-51, Q-62, Q-65, with Q-43 and Q-53 respected. **This note supersedes every earlier
definition of a schema object** (section 6). The executable file is `docs/design/schema/0001_init.sql`
(sha256 `3433ffbfed07015ead2ba1f525897310a0c1d4e1fc8c188187929a946dcb7cb8`).

---

## 1. Findings

### F1 — The file applies cleanly to the pinned image

**Claim:** 0001 applies in one transaction, with no output, in 273 to 320 ms (three runs on fresh databases).
**Status:** VERIFIED.
**Evidence:** `pgvector/pgvector:0.8.7-pg18-trixie` at digest
`sha256:ab49524d18df7200b74ac9a475e1db6297fc1eb57da4c214c63d10ecc4b754fa` (the digest 15_E1 names), `SELECT version()` =
PostgreSQL 18.7 (aarch64); `psql -v ON_ERROR_STOP=1 -1 -q`, exit 0; extensions `vector` 0.8.7, `pg_stat_statements` 1.12,
`plpgsql` 1.0. A second apply fails at once (`type "doc_status" already exists`), so re-running is the runner's job
(`schema_migrations`), not the file's. Run as the superuser owner, because `pg_stat_statements` is not a trusted
extension.
**Retrieved:** 2026-12-02T18:04:44Z
**Implication for the spec:** REQ-F2-01, -02. For comparison, E1's composite of 06_C1 and 07_C2 fails
(`relation "embedding_spaces" already exists`), which F2 reproduced.

| Object | Count |
|---|---|
| Tables | 43 (40 logged, 3 UNLOGGED: `rate_limits`, `inflight_leases`, `search_sets`) |
| Indexes | 99 (95 logged, 4 on the UNLOGGED tables) |
| Views / materialised views | 2 / 1 |
| Enum types | 31 |
| Foreign keys / checks | 30 / 30 |
| Functions | 3 (`forbid_mutation`, `sync_search_rows`, `purge_documents`) |
| Triggers | 2 (append-only on `suppressions` and `audit_log`) |

### F2 — 24 objects or rules are named by two or more notes; 16 of them differ

**Claim:** The notes and their prose deltas describe 623 objects. Of the 24 named by two or more notes, 8 agree and 16
differ. With single-note objects that a later note changed, 55 differ from some note. Each is now carried by a recorded
resolution (section 2).
**Status:** VERIFIED by script.
**Evidence:** 06_C1 Appendix A and 07_C2 §5 were applied to two scratch databases and read back from the catalogs
(relations, columns with types, defaults and nullability, enums, indexes, constraints, views, functions). The prose deltas of
08_C3, 09_C4, 10_C5, 11_C6 and 13_D2, and Q-51, Q-62 and Q-65, were transcribed by hand. Names were normalised to
06_C1's (X1). Result against 0001: **0 unresolved, 0 objects of 0001 without a source**.

| Class | Objects |
|---|---|
| Defined identically by two notes, and unchanged | 8 |
| Defined once and kept as it was | 560 |
| Differs from a note, each with a resolution in section 2 | 55 |
| Only in 0001, each with a named source or an F2 reason | 28 |

The script's limits: it compares catalogs and the transcribed deltas, so a difference hidden in prose that I did not
transcribe would not show; it does not read the runtime behaviour of one note against another.
**Retrieved:** 2026-12-02T18:04:44Z
**Implication for the spec:** REQ-F2-02, -14.

### F3 — Every query shape 07_C2 and 10_C5 publish plans and runs against 0001

**Claim:** All 16 shapes run for 07_C2 and 9 for 10_C5 plan and run on a synthetic 50,000-document corpus. So do 18 more
taken from 06_C1 (9), 11_C6 (4), 09_C4 (3), 08_C3 (1) and 04_B1 (1): 43 in all. 13_D2 publishes no SQL.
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

**Claim:** A document at 89 days stays; 91 and 98 days are invisible at once and gone after the purge; no dependent row
survives, and nothing older than 97 days remains.
**Status:** VERIFIED on 900 cohort documents with rows in all nine dependent tables.
**Evidence:** `purge_documents` deleted 600 documents in 115 ms and 5,000 in 0.4 s; a plain 5,000-row `DELETE` took
0.5 s. The cascade times by constraint (0.02 to 0.10 s for 5,000 rows each) show that every child is reached by an index. A
second purge of the same ids is a no-op. The purge also re-elects a surviving group's canonical document, or deletes
the empty group (X24).
**Retrieved:** 2026-12-02T18:04:10Z
**Implication for the spec:** REQ-F2-04, -05, -06. Retention is `window_expires_at <= now()`, daily, in batches of at most
5,000, and replaces REQ-C1-12.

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
**Implication for the spec:** 13_D2's hot-tier figure (2,734 B a document, 1.46 M documents on 8 GB) becomes about
2,860 B (+4.6%, counting about 12 B for `documents_origin_file`) and about 1.40 M. F3 and O1 decide whether `assumptions.csv` moves; F2 does not edit it.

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
| X4 | 06_C1 · 07_C2 | read predicate | `listable` flag on both search tables for retrieval; `listable_documents` for the re-check and for reads by id |
| X5 | 06_C1 · 07_C2 | extensions | `pg_stat_statements` stays; REQ-C2-01 changes |
| X6 | 06_C1 · 07_C2 | lexical column | `documents.lex` and its GIN index are dropped: `search_text` replaces them |
| X7 | 06_C1 D14 · 01_A1 · 08_C3 · 07_C2 | window date | a date that fails the rules is rejected at admission, so `published_at` is always the window date. The note's "fall back to `first_seen_at`" is removed. No extra column is needed and `window_expires_at = published_at + window_days` |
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
| X23 | 05_B2 D7.3 · D7.7 | contradiction | the put-back needs the WARC location after the row is purged, and D7.3 says only the hashed key remains. `suppressions` may carry `origin_path, origin_offset, origin_length` (a pointer into a public archive, not content), only for document and URL scope, **never for `privacy_request` or `legal_order`** (CHECK). Open question 1 |
| X24 | 06_C1 | deferred FK | deleting a canonical document violates `syndication_groups.canonical_document_id`: `purge_documents` re-elects the earliest listable member, or deletes the empty group |
| X25 | 12_D1 | dump list | user-state dumps are restored data-only into a migrated database and include `embedding_spaces` (restored first) and `legal_requests` (F8) |
| X26 | 07_C2 D10 | retrieval mode | `search_sets.retrieval` is the mode actually served (after a degradation) |
| X27 | 06_C1 Appendix A | check | `documents`'s `content_class` check is 06_C1's, unchanged (a stricter form was tried and reverted: no note needs it) |
| X28 | 09_C4 | fallback | the hard-predicate re-run filters `ai_input` **and** `NOT teaser_only` on `search_docs` |

**Added without a note behind them** (F2's own, all rejected-state guards found by the consistency check): `window_expires_at > published_at`;
`search_sets` ids and scores have equal length; a monitor's `query_space_id` and `query_embedding` are both set or both
null; `legal_requests.closed_at` is set exactly when `state = 'closed'`; `quota_counters.used >= 0` (compatible with
11_C6's `WHERE used > 0` refund); three `suppressions` shape checks; a key's `secret_sha256` is 32 bytes and its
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
`config/policy_defaults.toml`, not by DDL.
**Why:** 06_C1's migration 0002 paragraph; REQ-E1-18.
**Revisit when:** never, for 0001.

## 4. Mapping of affected requirements

Ids not listed are **kept**. "Text" is the new wording where the change is to the text.

| Id | Fate | New text or reason |
|---|---|---|
| REQ-C1-02 | keep | extensions `vector`, `pg_stat_statements` and at most C2's one more; unchanged |
| REQ-C1-03 | amend | "The schema is `docs/design/schema/0001_init.sql`, applied by numbered migrations under an advisory lock, with checksums." Acceptance: a fresh migrate matches the snapshot; a second run is a no-op; an edited migration fails |
| REQ-C1-08 | amend | "Candidate generation reads `search_docs` and `search_text` with `listable`; hydration and reads by id read only `listable_documents` and `llm_eligible_documents`; the lint names these four relations." |
| REQ-C1-09 | keep | columns unchanged |
| REQ-C1-12 | **void** | partitions are gone (X2); replaced by REQ-F2-04 |
| REQ-C1-13 | amend | "Reads exclude a document at exactly `window_expires_at` (90 days after `published_at`, X7); physical deletion happens within 97 days; a document whose date fails the window rules is rejected at admission." |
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
| REQ-C2-03, -08, -12, -18 | amend (names) | `doc_id` reads `document_id`; `syn_group_id` reads `syndication_group_id`; behaviour unchanged |
| REQ-C2-06, -07, -10, -11, -17, -24, -26 | keep | REQ-C2-11's "one function" is `sync_search_rows` |
| REQ-C2-22 | keep | with X28 |
| REQ-C3-05, -13, -15, -16 | keep | -15's write target: `doc_embeddings`, `ON CONFLICT (document_id)` (X2) |
| REQ-C3-06 | **void** | Q-51 |
| REQ-C3-12 | keep | `dedup_review_pairs` stays |
| REQ-C3-24 | amend | "… the WARC location comes from `suppressions.origin_path, _offset, _length` (X23) for removed documents, and from `documents.origin_*` otherwise" |
| REQ-C4-13, -14, -15 | keep | — |
| REQ-C4-17 | amend | `route` reads `feature` (X15) |
| REQ-C4-30 | keep (done) | the C1 part of 09_C4's amendments is in 0001 |
| REQ-C5-01, -02, -03, -04, -06, -09, -10 | keep | the cursor is an `instance_state` key (X8); θ is `embedding_spaces.monitor_theta` (X9) |
| REQ-C5-07 | keep | NULL embedding and space while the leg is pending; the CHECK allows it |
| REQ-C5-18 | keep (done) | applied here |
| REQ-C6-04 | keep | Q-48: 30 days |
| REQ-C6-06, -10, -11, -18, -20, -21, -24, -28 | keep | `rate_limits`, `legal_requests` and the 13 other columns are in 0001 |
| REQ-C6-09 | amend | "Keys use F2 D1's format." Drop "or B1 D9's" |
| REQ-C6-15 | amend | Q-49: "a live key in a URL is **revoked at once**" |
| REQ-B1-02 | amend | the key is `esk_` + 43 base62 + 6 checksum characters (D1), replacing "43 base64url characters" in D9 |
| REQ-B1-31, -42 | keep | — |
| REQ-B1-36 | amend | "the stored response lives 24 h, then is purged (Q-65); the privacy policy says so; a replay that returned a webhook secret re-derives it" |
| REQ-B2-17 | amend | "… and a suppression of a document records its WARC location, except for privacy requests and legal orders" (X23) |
| REQ-B2-18, -19, -29, -30, -36 | keep | — |
| REQ-B2-20 | amend (**operator**, question 1) | "… only the hashed scope key, effect, basis **and, except for `privacy_request` and `legal_order`, the WARC location** remain" |
| REQ-A1-03, -05, -A2-09, -A3-16 | keep | — |
| REQ-D1-20 | keep | the lint applies to later migrations |
| REQ-D1-22 | amend | the table list adds `embedding_spaces` and `legal_requests`; the restore is data-only into a migrated database (X25) |
| REQ-D2-03, -04, -10 | keep | — |
| REQ-D2-08 | keep | the hot-tier relations are unchanged; the figure changes with F7 (F3 and O1) |
| REQ-E1-18 | amend | "… 0001 is `docs/design/schema/0001_init.sql`, applied as F1 records; later migrations are additive" |

## 5. New requirements

| Id | Level | Stage | Requirement | Acceptance |
|---|---|---|---|---|
| REQ-F2-01 | MUST | M0 | `docs/design/schema/0001_init.sql` is the only definition of these objects; it is applied by the runner in one transaction on the pinned image by the superuser owner. | It applies on the pinned digest with exit 0; a second run is a no-op through `schema_migrations`. |
| REQ-F2-02 | MUST | M0 | A snapshot test pins the applied catalog: 43 tables, 99 indexes, 31 enums, 30 foreign keys, 30 checks, and every column's type, default and nullability. | CI compares the applied catalog with the snapshot; an edited 0001 fails. |
| REQ-F2-03 | MUST | M1 | `sync_search_rows` is the only writer of the mirrored columns of `search_docs` and `search_text`. | A lint finds no other `UPDATE` of those columns; the flag equals the document's state after every status, rights, window, outlet or group change. |
| REQ-F2-04 | MUST | M1 | The daily retention job deletes documents with `window_expires_at <= now()` through `purge_documents`, in batches of at most 5,000; replaces REQ-C1-12. | Clock fixtures at 89, 91 and 98 days: 89 stays, the others are unreadable at once and gone after the run; a second run deletes nothing. |
| REQ-F2-05 | MUST | M1 | `purge_documents` re-elects the canonical of a group whose canonical is deleted (earliest listable member) and deletes a group with no member. | The three group fixtures of F4; no row violates the deferred FK. |
| REQ-F2-06 | MUST | M1 | Every foreign key to `documents` cascades or is a restrict, and each referencing column is index-leading; the deletion of a document leaves no row in its nine dependent tables. | The F4 fixture; a catalog test that lists the referencing columns. |
| REQ-F2-07 | MUST | M1 | A `remove` runs in one transaction: the suppression, `status = 'removed'`, the flags through `sync_search_rows`, the summary deletion; the purge runs within 24 h; suppressions and `audit_log` refuse UPDATE and DELETE except under the retention flag. | F5's checks, in CI. |
| REQ-F2-08 | MUST | M1 | `suppressions.origin_*` may be set only for document and URL scope and never for `privacy_request` or `legal_order` (CHECK); put-back reads it. | The CHECK fixtures of F5 and REQ-C3-24's fixture. |
| REQ-F2-09 | MUST | M3 | The idempotency store (Q-65): 24 h from `created_at` at most (CHECK); in-flight claim 2 min; replay of the stored status and body; 409 while in flight; 422 on another fingerprint; purge every 5 min; a stored body never holds a webhook secret. | F6's checks; a canary secret is absent from `idempotency_records`. |
| REQ-F2-10 | MUST | M1 | `ingest_files` rows live 104 days and are deleted only when no document references them. | A referenced file cannot be deleted; an unreferenced old file is deleted. |
| REQ-F2-11 | MUST | M1 | API keys follow D1, with the vector of D1 in the test suite; the checksum is verified before any database read. | The vector reproduces byte for byte; a one-character change gives 401 with zero SQL statements. |
| REQ-F2-12 | MUST | M4 | The `userstate/` dump covers D1's list plus `embedding_spaces` and `legal_requests`; the cold path restores data-only into a migrated database, `embedding_spaces` first. | The D1 drill also counts the monitors after the restore (F8). |
| REQ-F2-13 | MUST | M1 | 07_C2 §4 and 10_C5 D2 and D5 use 0001's names (section 6); each has a test that runs it. | One integration test per shape of F3. |
| REQ-F2-14 | MUST | spec | O1 folds section 6, 2 and 4 and adds no definition of these objects elsewhere; the catalog comparison of F2 re-runs whenever a note adds a column. | Review; the check's output with 0 unresolved. |
| REQ-F2-15 | SHOULD | M0 | `pg_stat_statements` is created by the superuser owner; the application roles are never superusers (REQ-C1-22). | A privilege test per role after 0002. |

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

The lexical leg reads as follows; level 2 substitutes the relaxed query. The dense leg and 10_C5's `new_window`
(restated with `t.listable`, X4) differ only in names:

```sql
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
WHERE d.ingest_seq > $lo AND d.ingest_seq <= $hi AND t.listable AND d.window_expires_at > now() + interval '60 days';
```

`window_expires_at > now() + 60 days` is 10_C5's "window date within 30 days". The sweep's crossed join and
its post-filters (θ, `lex`) are unchanged from 10_C5 D2. 10_C5 D5's outbox and delivery claim keep their text: their tables have the same
column names in 0001 (F3).

## Open questions

1. **(operator)** Put-back (X23, REQ-B2-17 and -20). Recommendation: let a suppression keep the WARC location (path,
   offset, length) so a lifted removal can be restored, except for `privacy_request` and `legal_order`, where nothing but the hashed key
   is kept. The alternative keeps B2 D7.3 literally, and then a put-back must re-read the whole CC-NEWS file.
2. **(operator)** Q-65 says the answer is purged at 24 hours. The live database does that. The disk snapshots
   (REQ-C1-19, kept up to 14 days) can hold a copy of the row for that long. Recommendation: accept it and say so in the privacy
   policy, as B2 already does for logs and backups. The alternative is to exclude the table from snapshots, which snapshots
   of a single disk cannot do.
3. For F3 and O1: should `assumptions.csv` move to about 2,860 B a document (F7)?
4. For D1: the dump list changes as REQ-F2-12 says; D1's note is frozen, so the change arrives by O1's fold.
5. `pg_stat_statements` needs a superuser owner (F1). If 0002 gives migrations a non-superuser role, the extension must
   be created before it. Recommendation: keep `es_owner` superuser on a single-tenant cluster.

## Spec requirements emitted

REQ-F2-01 to REQ-F2-15 (section 5).

## Register deltas

- **Glossary:** *mirror row* (a row of `search_docs` or `search_text` that repeats document fields); *put-back*
  (lift plus re-ingest from a recorded WARC location); *user-state dump* (12_D1's `userstate/`).
- **Risks:** RK-F2-1 the size of the search tables under real text is an extrapolation of F7's synthetic load;
  RK-F2-2 the consistency check transcribes prose deltas by hand (F2); RK-F2-3 a restore that omits
  `embedding_spaces` loses monitors silently (F8).
- **Sources:** the pinned image was pulled in this session (F1); no vendor fact or price is used here.
