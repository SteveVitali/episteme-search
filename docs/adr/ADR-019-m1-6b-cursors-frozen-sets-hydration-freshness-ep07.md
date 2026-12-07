# ADR-019: M1.6b: the cursor codecs and parameter hash, frozen-set expiry, hydration, EP-01's notices and freshness, `ingested_through` and the stall, EP-07's rows, and the services seam

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** M1.6b
- **Requirement ids:** REQ-B1-08, REQ-B1-20, REQ-B1-21, REQ-B1-29, REQ-C1-23, REQ-C2-10, REQ-C2-17, REQ-C2-20, REQ-C3-20, REQ-D2-10
- **Spec:** Part 01 §1.2.3, §1.6.2, §1.6.3, §1.6.4, §1.9.1, §1.10.1, §1.10.5; Part 03 §3.4, §3.6.1; Part 04 §4.3; Part 05 §5.1.3 (steps 10 and 11), §5.7.1

## Context
M1.6b puts M1.6a's pipeline behind EP-01, adds EP-07, and owns the frozen sets, the two cursor codecs, the freshness
block and the CC-NEWS stall. The contract names the cursor codecs as a shared decision (M4a.1, M4a.2 and EP-13 reuse
the keyset codec). The spec leaves these points to the implementation:
- the cursors' byte layout, what the parameter hash covers and how values are made canonical;
- which clock decides a set's expiry, and how `expire_short` runs;
- how a page is hydrated when documents leave `listable_documents` between pages;
- where the parameter notices (`unknown-source`, `window-clamped`) are computed and how later pages repeat them;
- the freshness members when the window is unset or no file has finished;
- how "the newest file with no unfinished earlier file" (§4.3) is read from the tables, who writes it, and how the
  6-hour stall is measured;
- EP-07's sort collation, the jurisdiction mapping from the registry scope, the outlet-default `ai_input`, and the
  `Source.provenance` members;
- how the API process hands the database, pipeline and spend writer to a handler, and how a request tells step 13
  which of EP-01's two metering variants served it.

## Decision
1. **Cursor codecs (`es/api/cursors.py`).** Both are base64url without padding over UTF-8 text that starts with a
   version prefix; the decoder accepts only the canonical encoding (re-encoding must give the same string) and at most
   1,024 characters. *Frozen-set:* `v1s:<set id, 32 lowercase hex>.<rank, 1 to 999999 without a leading zero>.<hash,
   64 hex>`: the cursor follows the item at `rank`. *Keyset:* `v1k:` and the JSON array `[endpoint id, sort key,
   hash hex]`, the sort key being the item's sort values with its id last; the decoder checks the endpoint (an
   integer, never a boolean), the key's length and each value's JSON type. Cursors are opaque, not signed: the frozen
   set is bound to its account (step 2) and to the hash, so a hand-edited rank only moves within the caller's own set;
   EP-13's signed cursor (Part 07 §7.7) wraps the keyset codec later. Every failure is one `ProblemError`
   (`invalid-cursor`).
2. **The parameter hash.** SHA-256 of the canonical JSON (`sort_keys`, no spaces) of `{"endpoint": id, "params": …}`
   over every validated query parameter except `first` and `after`, defaults filled in, instants as RFC 3339 UTC
   (`isoformat` of the parsed value), UUIDs as text. So a client may change `first` while paging; any other change,
   including spelling `sources` as an id on one page and a domain on the next, is `invalid-cursor`. A domain is
   lowercased by validation, so letter case does not change the hash. The hash is compared in constant time.
3. **Frozen-set expiry runs on `es.clock` (I-12).** `created_at` is the handler's `clock.now()`, `expires_at` is it
   plus `search_set_lifetime_s` from `config/quotas.toml` `[service]` (1,800 s; read through M0.2's loader, refused when
   not positive). A lookup matches the set id, the caller's account and `expires_at > now`; another account's, an
   expired and a vanished set are each `invalid-cursor`, never 404. `expire_short` is a `maintenance` kind every 5
   minutes that deletes `expires_at <= now` on a pooled connection (idempotent, nothing fenced), and logs the count;
   M3.2 and M3.6 add their tables to it.
4. **Hydration.** Two statements per page: an id-only probe of `listable_documents` over every id after the cursor's
   rank (at most 100) picks, in set order, the first `first` listable ids and whether one more follows
   (`has_next_page`); only those get cards (`load_cards`, M1.3's projection, through the view again), with their
   original ranks. A document that left the view is skipped (including one that leaves between the two statements),
   its rank is a gap, the page fills from later ranks, and nothing is re-ranked, embedded or sent anywhere. `score` is rounded to 4
   decimal places on the wire; `total_results` is the set's size at freezing. Step 10 (freeze, then hydrate page 1)
   runs in one `READ COMMITTED` transaction, so a removal committed after the pipeline ranked is absent from page 1.
5. **Notices and freshness.** The parameter notices are computed on the first page: `unknown-source` per parameter
   (`path` = `sources` or `exclude_sources`, `details.values` = the values that matched nothing, in request order) and
   `window-clamped` when `published_after` falls before the snapshot's window start or `published_before` is at or
   before it (that result is empty). A value is known only when it names an EP-07 source (in scope, current registry
   version); `sources` that resolve to nothing give an empty result, never an unfiltered one (the pipeline still runs,
   so its Voyage calls are made and metered: one code path, for a request that is rare).
   They are stored in the set with the pipeline's notices (`retrieval-degraded`, `rerank-skipped`), and every later
   page repeats the set's notices. Freshness: page 1 reports the snapshot's window start and `ingested_through`; a
   later page reads both in its own statement, so it pairs the set's watermark with freshness as of that page (the
   set's ids are fixed; what can change is only which of them are still listable, which is now). With `window_days`
   unset the window start is now; with no file finished yet `ingested_through` is reported as the window start, which
   no document precedes.
6. **`ingested_through` (`es/ingest/freshness.py`).** A CC-NEWS (adapter 1) file is unfinished while its
   `ingest_file` job at priority 10 is `queued` or `running`; a backfill job (priority 100) never holds the value
   back, and a file whose job is `dead` does not hold it back forever (its job alert covers it). The newest file whose
   state is `done`, `skipped` or `failed`, whose job is terminal or gone, and whose path sorts before the first
   unfinished live path, and which stored a document, is the candidate; the value is the latest `crawled_at` (the
   record's WARC-Date, §4.7) of its documents. It is stored as an ISO-8601 instant (ADR-018 §10's shape) and only ever
   moves forward: the update locks the row, and the upsert itself refuses a smaller instant, so two first writes
   (nothing to lock yet) cannot store the smaller one. It is written after a file's last checkpoint (`es.ingest.run`, where the job is
   already `succeeded` in that transaction) and after every `ccnews_list`, both through `after_progress`, which logs a
   database error rather than raise it into a finished job; the next hourly poll retries.
7. **The stall.** `record_listings` stamps `instance_state.ccnews_last_new_path_at` in the transaction that records a
   new live path; the stall is that stamp's age against `es.clock` (before the first stamp, the newest CC-NEWS file
   listed with a priority-10 job). Strictly over 6 hours fires (exactly 6 does not); nothing fires before the first
   live path. `check_stall` runs after every `ccnews_list`, a failed one included (in a `finally`), and logs
   `ALERT ccnews_stalled` while the condition holds; the alert rule that pages on it is M4c.3b's.
8. **EP-07's rows.** The in-scope outlets of the newest registry version, ordered and paged by
   `(lower(name), name, outlet_id)`, each in the `C` collation: names sort without regard to case, and the order and
   the keyset comparison agree on every server. The keyset cursor carries the name as raw UTF-8 (no `\u` escapes), so a
   long non-ASCII name stays within the 1,024-character cap. `q` is a case-insensitive
   substring of the name; `domain` an exact registrable domain; both combine with AND. `home_jurisdiction`: country
   `US`, `subdivision` null, level from the registry scope (`national`, `government`, `wire` → `federal`; `state`;
   `local`). `rights.ai_input` is the outlet default: `deny` for a `metadata_only`, `crawl_blocked` or
   `summary_disabled` outlet, else `allow`. `provenance`: `derivation` `resolved`, `method_kind` `human` (the registry is
   hand-curated), `retrieved_at` null. `document_count` and `newest_published_at` come from `outlet_window_stats` as
   last refreshed by its owner. No `/v1/sources/{source_id}` route exists.
9. **The services seam and the metering variant.** `ApiServices` (connections, `SearchPipeline`, `SpendLedger`, the
   lifetime, the clock) is built once per process (`production_services` on the API pool, one `OptOutGate` shared by
   the query embedding and rerank, the Voyage client built lazily behind the real-client rule) and placed in each
   request's `ctx.extras`; an application built without it answers EP-01 and EP-07 with 503 `service-unavailable`.
   EP-01's handler sets `ctx.extras[METERING_VARIANT]` to `first_page` (`search_daily`, `live_read`) or `later_page`
   (`read_daily`, `list_page`) for step 13, whose counting is M3.1's; a step that must choose before the handler runs
   can read it from the request (`after` given or not). Step 11's Voyage metering never fails a search, and it runs on
   every path once a call was made: after step 10 whether or not it succeeded, and on a leg failure after the query
   embedding (`RetrievalUnavailableError.calls`).
10. **Import order.** `es.api.routes.search` imports `es.shell.auth` inside the function that reads the key, because
    `es.shell.keys` imports the registry, which imports the route modules.

## Consequences
- M4a.1, M4a.2 and EP-13 reuse `KeysetCursor` with their own sort key types; M2.1's similar-documents sets reuse
  `freeze`, `lookup` and `hydrate` with `kind = 'similar'` and an anchor.
- A client that pages with a different spelling of the same source gets `invalid-cursor` and must restart; the error
  is the documented one.
- A later page can be shorter than `first` only at the end of the set; gaps show as missing ranks.
- `ingested_through` can lag by up to an hour when a file finishes by a permanent failure (the poll picks it up), and
  never advances past an unfinished live file, so a stuck live file shows as a stale value and, without new paths, as
  the stall.
- EP-07's counts are as fresh as the last refresh of `outlet_window_stats`.
- Registry-driven tests build their applications over a test database (`tests.support.api.db_app`) since EP-01 and
  EP-07 read it.

## Alternatives considered
- *Signed (HMAC) cursors now*: needs a key and its rotation in the API process; the account binding and the hash
  already refuse every misuse §1.6.4 names. EP-13 needs signing and adds it.
- *Database `now()` for expiry*: it would split expiry between two clocks and break the 29- and 31-minute fixtures on
  `FakeClock`; I-12 asks for `es.clock`.
- *Hydrating in fixed windows of `first` ids*: a page could come back short in the middle of a set. *Building cards for
  every remaining id*: up to 100 cards for a page of 10 on the latency-bound first page; the id probe keeps pages full
  at the cost of one cheap statement.
- *Measuring the stall from job rows alone*: finished jobs are deleted after 7 days, so a long stall would read as "no
  path yet" and go silent.
- *Short-circuiting a search whose `sources` resolve to nothing*: it still needs the snapshot's watermark and window,
  so it would duplicate step 4 for a rare request.
- *Recomputing the parameter notices on every page*: needs the window start again and could change between pages; the
  set's stored notices keep every page of one result consistent.
- *Deriving `ingested_through` from `ingest_files.finished_at`*: that is processing time, not the WARC-Date §4.3
  names.
- *Holding the value behind a dead live file*: freshness would freeze until an operator acts; the dead-job alert is the
  signal for that file.
- *Locale collation for EP-07*: the order would depend on the server's ICU version, and a keyset cursor issued on one
  server could skip rows on another.

## Revisit trigger
- EP-13 or another surface needs signed cursors, or M4a.1/M4a.2 need a sort key type the keyset decoder cannot check;
- the spec or a client report asks that equivalent `sources` spellings share a cursor;
- M3.1 meters by something other than the handler-named variant, or its pre-handler quota check needs the variant
  from the registry;
- a second adapter feeds `ingested_through`, or live files start finishing out of path order;
- `outlet_window_stats` refresh moves or EP-07 must show counts fresher than it.
