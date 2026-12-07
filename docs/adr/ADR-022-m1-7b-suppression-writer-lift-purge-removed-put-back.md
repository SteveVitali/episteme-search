# ADR-022: M1.7b: the suppression writer, the lift, `purge_removed` and put-back

- **Status:** Accepted
- **Date:** 2026-12-07
- **Ticket:** M1.7b
- **Requirement ids:** REQ-B2-18, REQ-B2-19, REQ-B2-20, REQ-C1-14, REQ-C3-24, REQ-F2-07, REQ-F2-08; REQ-B2-12's purge
  lag (discharged for M0.4)
- **Spec:** Part 02 §2.5, §2.7, §2.8, §2.12; Part 03 §3.3, §3.4, §3.5.1, §3.6.1, §3.6.3, §3.8.1; Part 04 §4.2,
  §4.5, §4.11, §4.13; 17_F2 F5 and section 8 (Q-69, Q-73)

## Context
0001 holds `suppressions` (its CHECKs, `forbid_mutation` with the Q-73 clause), `purge_documents`, `sync_search_rows`
and the two views; 0002 grants `es_api` the pointer UPDATE and nothing else on the table. M0.4 built the rights lock,
the resolver's suppression inputs and admission's `suppressed` check; M0.8 the batch's shared lock and its re-read of
the active rows (exact host only, no `/` boundary); M1.3 the fresh re-resolution of `outlet flag`; M1.7a `purge` and
`retention_monthly`. No code wrote a suppression. The manifest gives M1.7b two decisions (the write function M4b.4's
commands and M4c.5a's safety records wrap, and `purge_removed`); the spec leaves open how ingest writes its automatic
rows under a lock it holds shared, what a tombstone's basis is when Episteme's reason is not one of 0001's, which rows
keep the pointer, how often `purge_removed` takes what, what a lift does to a document still stored, who owns the
nightly `suppression_check` and `reingest_record`, and how long a lifted row lives.

## Decision
1. **One writer:** `es.db.suppressions.write_suppression(conn, Suppression)` runs §3.6.3's storage transaction in the
   caller's transaction and refuses (`LockOrderError`) unless that transaction holds the rights lock **exclusively**
   (checked in `pg_locks`); `apply_suppression` opens one and takes it first. Steps: the row (`uuidv7()`,
   `effective_at = now()`); the Q-73 erase with one `suppression.erase_pointer` audit row per erased row; the scope's
   stored documents; the effect (`remove`: `status = 'removed'`, `removed_at`; `ai_off`: `deny`, basis `suppression`;
   `blurb_off`: `blurb_allowed = false`) with `sync_search_rows`; the summaries (`remove`, `ai_off`); one
   `suppression.apply` audit row. Free-text fields refuse a URL (with or without its scheme), a newline and more than
   200 characters (the row outlives the content, §2.8). A host is stored lower-cased in its IDNA (ASCII) form, the form
   a url_key carries.
2. **Scope matching is one rule read from two sides:** `ACTIVE_SUPPRESSIONS` (a document's covering rows: ingest,
   admission, the lift, `outlet flag`) and `SCOPE_DOCUMENTS` (a row's stored documents). `host` is the host and its
   subdomains (`.`-boundary); `host_prefix` is that exact host with the path equal to the prefix or continuing at `/`
   or `?`; a prefix is stored without a trailing `/` (`/` alone covers the host). The url_key's host is lower-cased and
   its port dropped. M0.8's exact-host read moves here and gains both rules. A row is active once
   `effective_at <= statement_timestamp()` and while no lift of it is: `now()` is the reading transaction's start, so
   a batch that began before a row committed and took the lock after it would not see the row. Every reader shares the
   one fragment (`ACTIVE`).
3. **The pointer** is copied only for a `remove` of scope `document` or `url_key` of a stored document, never for
   `privacy_request` or `legal_order` (Q-69) and never while an active row of those bases holds the same `scope_hash`
   (else a later row would re-create what Q-73 erased). Both scopes record the stored document's id in
   `scope_document_id` (0001 allows it for `url_key`), so put-back keeps the id. `ai_off` and `blurb_off` keep none: no
   put-back follows them.
4. **Ingest's automatic rows** (§2.8, D-M0.8-1). A batch takes the rights lock exclusively when it carries a tombstone
   or a capture whose own page signals opt out of the index (decided from the items before the lock), shared
   otherwise. A stored document whose capture now says `search=no`/`index=no` gets a `document` `remove`, basis
   `signal_optout`, actor `system:ingest`, whichever admission check the capture fails (a stub counted `too_short`
   still carries its page's opt-out), unless a `remove` already covers the document. A tombstone becomes a `remove` of
   the stored document (`document` scope) or, unstored, of its `url_key`, with Episteme's reason as the basis when it
   names one of 0001's and `policy` otherwise, actor `system:ingest`, reason `source tombstone`. Only that row, active,
   makes a tombstone a redelivery that writes nothing: another row covering the document (an operator's, a host's) may
   be lifted later, and the source's demand must outlive it. An outlet-level opt-out is not written by ingest: the
   registry load writes it (5.); a stored document the batch finds uncovered under it is logged
   `ALERT ingest_optout_unsuppressed`.
5. **The registry load** (step 6, D-M0.4-1) writes one `host` `remove`, basis `signal_optout`, for each existing outlet
   whose row newly denies the index axis, in the load's transaction (which holds the lock exclusively); its reason
   names the registry version. A version that keeps the opt-out writes nothing more.
6. **`purge_removed`** (every 15 minutes, maintenance slot) purges every `removed` document each run, through M1.7a's
   `purge`, at most 5,000 a fenced transaction, oldest `removed_at` first, until a batch comes back short. Each batch
   holds the rights lock **shared**, so it waits for a lift (exclusive) and cannot delete a document a lift is
   returning. After the batches it counts documents removed more than 24 h ago; any → `ALERT purge_removed_overdue`
   and the job fails (`PermanentJobError`).
7. **The lift** is `write_lift` / `lift_suppressions`: a new row (`is_lift`, `lifts`) copying the lifted rows' scope,
   effect and basis; the lifted rows must exist, be distinct, be neither lifts nor already lifted, and share one
   scope and effect. Every stored document in scope is resolved afresh (§2.5: the stored signals, the outlet now, the
   remaining active rows), so a lift may loosen but never past another active row or the page's own signal. A
   `removed` document returns unless an active `remove` still covers it or its outlet or stored page signals opt out of
   the index: `live` with a new clock value (the clock taken after the rights lock, §3.4) or `pending` when it never had
   one (§3.5.1). The test reads the covering rows and the opt-out directly, not the fresh record's first refusal
   reason, which an earlier check (a crawl-blocked outlet) would mask.
8. **Put-back** (§4.11): for each lifted row with a pointer whose `scope_hash` has no stored document, the lift
   enqueues `reingest_record` (ingest slot, natural key the suppression id, payload the id). The handler reads the
   location (`putback_location`: a stored document's `documents.origin_*`, else the newest row that kept one), reads
   the one record by `Range` (S2), extracts it (S4) and writes it through the batch as a **single-record unit** under
   the row's `scope_document_id` (§3.3: the id the document had, kept even where the record read again would derive
   another); the unit leaves the file's resume point, counters and cursor alone. Admission runs in full, so an outlet
   no longer listed is refused (Q-51). No pointer, a stored document or a missing `ingest_files` row: nothing to do.
9. **`suppression_check`** (§3.6.3; nightly, 02:00 UTC, §3.8.1's assumed time): no ticket names it and the contract's
   deliverable 1 cites §3.6.3 whole, so it lands here. One fenced step, the lock exclusive: for each active row, the
   documents in scope whose flags drifted get the effect again (restrictive only); any repair → `ALERT
   suppression_drift`.
10. **`retention_monthly`** deletes a lift whose `effective_at` is 3 years old together with the rows it lifted, under
   the retention flag (§2.12). A row nothing lifted is never deleted: it blocks re-ingest.
11. **Import cycle:** `es.registry.loader` imports the writer and the writer reads outlet rows with the loader's
   `outlet_rights_from_row`; both import lazily inside the function that needs the other (`# noqa: PLC0415`).

## Consequences
- A suppression and an ingest batch serialize on the rights lock in either order (tested with two sessions, both
  effects): whichever commits first, no document in a `remove`'s scope is readable and none escapes an `ai_off`.
- A batch with a tombstone or a page opt-out excludes every other rights-lock holder for its duration (seconds); the
  common batch stays shared.
- A document under a `signal_optout` row keeps its pointer, so its lift can put it back; the re-read capture carries the
  same signal, so a lift of a page's own opt-out returns it only if the page changed.
- Put-back needs the file's `ingest_files` row, which lives 104 days and only while referenced (REQ-F2-10): a record
  purged and lifted after its file row went is not put back. Such a record is older than the 97-day maximum window
  and admission would refuse it as stale anyway.
- `suppression_check` and a lift hold the rights lock exclusively while they walk their scope. At M1's fixture scale
  that is milliseconds; a host-scope lift or the nightly check over a full corpus excludes every ingest batch and
  `purge_removed` for its duration (the revisit trigger names it).
- The writer hashes the url_key it is given: M4b.4's commands must pass the canonical form (Part 04 §4.8), or the row
  matches nothing. `Scope.url` refuses a key with a scheme; it cannot tell other non-canonical forms.
- At M1 no route reads a document by id, so "remove-then-read gives 404" is checked through `listable_documents` (the
  view every read goes through); the HTTP leg is a late clause (§11.1, M2.1), tracked as D-M1.7b-1.

## Alternatives considered
- *Writing ingest's automatic rows from a second transaction after the batch:* the window between the batch's commit
  and the row would leave an opted-out document readable; the row must commit with the batch.
- *Taking the lock exclusively in every batch:* serializes ingest against reads of the lock by every other writer for
  no benefit; the items say beforehand whether a row may be written.
- *A host row written by ingest for an outlet opt-out:* ingest learns of it only on a capture; the registry load knows
  at the moment the evidence changes, and REQ-B2-12 counts its 24 h from that observation.
- *Purging only documents removed more than N minutes ago:* nothing gains from waiting, and the 24 h bound is easier to
  hold with a margin.
- *A lift restoring the pre-suppression record:* §2.5 asks for `resolve` afresh, which also honours what changed since.
- *Refusing a tombstone whose reason is not one of 0001's bases:* the document would stay readable against the
  source's wish; `policy` records it without storing the source's text.

## Revisit trigger
M4b.4's commands or M4c.5a's safety records need a field the writer does not take; a host- or prefix-scope lift must
put documents back (no pointer exists for those scopes today); the ingest batch's, the lift's or `suppression_check`'s
exclusive holds are seen to delay ingest, purges or lifts measurably; or Episteme's tombstone reasons gain values that
map to 0001's bases differently.
