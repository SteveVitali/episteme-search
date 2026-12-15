# ADR-031: M1.9a: `enqueue_embed` never drops a batch, the sweep finds orphans, and S1 is repaired and re-pinned

- **Status:** Accepted
- **Date:** 2026-12-09
- **Ticket:** M1.9a
- **Requirement ids:** REQ-C1-11, REQ-C3-15, REQ-C1-09, REQ-A3-17, REQ-D3-01, REQ-B2-26
- **Spec:** Part 03 §3.5 (lifecycle, the 6-hour sweep, "Every admitted document is embedded"), §3.8.1 (`embed`,
  `embed_stall`); Part 04 §4.2 (queue discipline, the `embed` key), §4.12; Part 10 §10.6, §10.14

## Context
M1.9 pass 1 built S1 and left 7,222 of 186,078 documents (3.9%) `pending`, with no vector and in no `embed` job
(OPEN FINDING 2026-12-09; D-M1.9-4 (a)). `enqueue_embed` inserted under `embed:<first document_id>:<n>`, n one more
than the largest suffix among that document's terminal embed jobs, with `ON CONFLICT (kind, natural_key) DO NOTHING`
(ADR-004 decision 7: "a live job holding the computed key makes the enqueue a no-op"). A later batch whose first
document already headed a live job, a recapture or merge re-queuing that document with new ones, was dropped whole:
its other documents were never embedded, and the 6-hour sweep, which reads only documents an embed job holds, never
saw them. Production loses documents the same way whenever embedding lags ingest (the backfill most of all). The
operator ruled "Fix + repair S1 (Recommended)" (GATE DECISIONS 2026-12-09T06:10:18Z). The key's form and rule are the
spec's (§3.8.1, §4.2, S-143) and the ruling does not authorize changing them.

## Decision
1. **The invariant.** When `enqueue_embed` (and so `_enqueue_embeds`) returns, every document of the batch is in
   the payload of a job that reads it after the transaction commits. A collision it cannot resolve raises the
   retryable `EmbedKeyBusyError` (`embed_key_busy`); it never returns without placing every document.
2. **The design, within the key rule.** `enqueue_embed(conn, document_ids)` reads, in the caller's `first_seen_at`
   order, each document's computed key (`next_embed_key`, unchanged) until one is free. One new job carries
   **every** document of the batch, headed by that document (`{"document_ids": [head, …the rest in order]}`); step 1
   of the handler reads in `first_seen_at` order whatever the payload's order, so the head is only the key. A
   document another job also holds is read twice and embedded once: a second run over an embedded document calls
   nothing (§4.12). If the insert meets a key inserted since it was read as free, the call raises.
3. **Every document heads a live job** (a one-document batch: put-back's `single_record`, a recapture). Each holder
   that is `queued` and holds the document is locked in this transaction (`FOR UPDATE SKIP LOCKED`) and relied on:
   `claim` skips a locked row, so the job is claimed only after commit and its step 1 reads the document then. A
   `running` holder (its step 1 may have read the document before this change), or one another transaction holds,
   raises the retryable error. The return value (`EmbedEnqueue`) names, per document, the new key or the locked
   job (`HeldBy`).
4. **The retry bound.** The error rolls back the enclosing batch transaction, so nothing of the batch is committed
   and nothing is orphaned. The queue retries the ingest (or put-back) job under §3.8's backoff: 30 s doubling, at
   most 8 claims (the column default), about 64 minutes (±20%) before `dead`. A running embed job holds its key
   for one batch of at most 128 documents, seconds to minutes, so the first or second retry finds it terminal and
   the next suffix free. A job that still goes `dead` is recovered as any dead job of its kind is today; this ADR
   adds no recovery path.
5. **The sweep's orphan clause** (`embed_stall`; supersedes in part ADR-017 decision 6, the sweep's scope). After
   the lexical-only pass, the sweep finds every **orphan** (`pending`, `rights_signals` set, no
   `embed_failed_at`, in no `embed` job's payload in any state; `es.ingest.embed.ORPHANS_SQL`, defined once and
   read by `es-eval s1 repair`) and gives it an ordinary `embed` job through the fixed `enqueue_embed`, 128 a job,
   at the default priority, under §4.12's budget rule. Its 6-hour age then starts at that job's `created_at` (§3.5).
   It counts orphans (`embed_orphans_enqueued`) and warns with the count only (I-1). It never publishes an orphan
   lexical-only. No migration or index is added: the query reads `jobs` once per run.
6. **Not D-M1.5-1.** The clause leaves alone a `pending` document whose job is terminal and a `live` document
   without a vector (lexical-only or rewritten). That backlog stays D-M1.5-1's (OPEN, the operator's, GATE-G1); a
   test plants both and the clause enqueues neither. Only the defect makes an orphan: a `pending` document with a
   job is published lexical-only within 6 hours, long before the 7-day purge removes its job.
7. **The repair.** `es-eval s1 repair` (a new command; `s1 build` still refuses any commit but its pin) refuses
   unless the database is an evaluation database, the opt-out is recorded, the working tree is clean and
   `--fix-commit` (this ADR's fix) is an ancestor of HEAD. It refuses when any other document needs a vector (a
   `live` one without a vector, a `pending` one held only by a terminal job); a halted repair's own queued jobs are
   drained by its rerun. It enqueues the orphans through the shared query and the fixed `enqueue_embed`, drains
   `embed` with the product's handler (as `s1 build` does) and the real client behind a cap that refuses a request
   whose estimate would take the run past $0.50, then checks that no embed job is open and every orphan has a vector
   or a recorded `embed_failed_at`. It never ingests, re-fetches or publishes lexical-only. `s1 repair --plan`
   counts and projects with no call. A run that embedded writes the manifest's repair record (its commit, `date -u`,
   embedded, failed) to the work directory; `s1 manifest` adds it to the header as `repair`, the ingest pins
   unchanged; `read_manifest` reads a header with or without it. `s1 compare` counts added, removed and changed
   rows by field.
8. **The re-pin and the draw watermark.** `es-eval repin gs-t` checks every draft anchor against the rewritten
   manifest and the database (listed, listable, `ingest_seq` at or below the draw's watermark, 179236) and rewrites
   only the drafts header's `manifest_sha256` and the drafting report's pin fields (`manifest_sha256`, and
   `previous_manifest_sha256` listing the earlier digests); the item lines stay byte-identical, and any failed check
   stops it with nothing written. `es-eval draft gs-t` draws at the watermark the drafting report recorded
   (`draw_watermark`), not at the manifest's, and its draw record (`drawn`, `top_up_rounds`) counts every
   anchor drawn so far, so a rerun plans the same anchors, pays for none and leaves the record as it was.
9. **Determinism metering.** The determinism driver meters each run's Voyage calls through the product's
   `SpendLedger` (§5.1.3 step 11), so every call of the rerun is a `spend_calls` row of the evaluation database.
10. **The 97-day bound.** The repair embeds text already in the evaluation database and copies nothing into it, so
   the database's bound stays 2027-03-15T08:49:56Z (D-M1.9-5), neither restarted nor extended. The re-materialization
   writes new copies to the text store, each expiring 97 days from its own fetch.

## Survey: who relied on the old behaviour
| Caller or later contract | Could it hit the collision? | Relied on the no-op? | What changes |
|---|---|---|---|
| `es.ingest.write._enqueue_embeds` (every ingest batch, merges, recaptures; M0.8) | yes: a document re-queued while its first job lives | yes (silently) | every document placed; a busy key retries the batch |
| put-back (`single_record`, M1.7b; `es/ingest/run.py`) | yes: a one-document batch whose document heads a live job | yes: "that job will embed it" was true only for a queued job not yet read | relies on a queued holder under its lock; a running holder retries |
| `embed_stall` (M1.5, ADR-017) | no (it enqueued nothing) | no | gains the orphan clause (decision 5) |
| `es-eval s1 build` (M1.8b, M1.9; pinned at 6a4b746) | yes: it made S1's 7,222 orphans | no | unchanged at its pin; `s1 repair` repairs |
| The backfill (Part 04 §4.14; `es-admin backfill seed`, HUMAN-H19, M4c rows) | yes, most of all (embedding lags a 20-hour ingest) | no | fixed by decision 2 before any production run |
| The space migration (REQ-D2-12, M4c.6) | yes if it re-embeds through `enqueue_embed` | no | inherits the fix; nothing built yet |
| M1.11 and M1.11a (the VM corpus) | no: the seeded generator writes synthetic vectors directly, never through `enqueue_embed` | no | their measured counts were not short; not re-run |
| Tests (`tests/db/test_queue.py` AC 4) | n/a | asserted the no-op | amended to the new invariant |

## Consequences
- No admitted document is left without a job (REQ-C1-09, Q-35): a dropped batch is impossible and a leftover is
  swept. A busy key costs a batch retry, at most about an hour of backoff.
- A document may sit in two jobs' payloads; the second finds it embedded and calls nothing. A rare race can embed it
  twice (two jobs running at once), paying twice for its tokens and bumping `ingest_seq` twice; both are bounded by
  the batch and harmless to correctness.
- S1 is repaired at the rewritten manifest; pass 2 freezes GS-T on it. The GS-T drafts are re-pinned, not redrawn.
- **Superseded in part:** ADR-004 decision 7's no-op sentence; ADR-017 decision 6 (the sweep's scope); ADR-028
  decision 3 (S1 is built at its pin and repaired by the fixed code, not kept at the pin); ADR-029 decision 3 (the size,
  now ruled under Q-105, ADR-032). Each carries one appended line naming this ADR.

## Alternatives considered
- **A key rule counting live jobs (`n` past every live suffix):** the simplest fix, but it changes §3.8.1's rule
  and §4.2's key, a spec change the ruling does not authorize.
- **Appending to a queued job's payload:** a queued job may be claimed between the read and the update, and its
  step 1 may have read already; the lock would have to cover the payload's reader too, and a running job could not
  take documents at all.
- **Dropping the batch and relying on the sweep:** a document would wait up to a sweep period with no job and, under
  §3.5, could not be published lexical-only (it has no job to age from); it also keeps the silent drop.
- **Publishing orphans lexical-only at once:** skips the embedding §3.5 requires of every admitted document.

## Revisit trigger
A spec amendment changes the `embed` key's form or rule; the queue's `max_attempts` or backoff changes; the sweep
ever counts an orphan in production (a second defect); D-M1.5-1's ruling names the backlog's job; or the `jobs` table
grows past §3.8's revisit point (then index the payload lookup the orphan query makes).

Superseded by ADR-033 (2026-12-09), in part: decision 5 (the query count), decision 6 (the orphan sources), decision 7 (a resumed repair)

Superseded by ADR-048 (2026-12-15) in part, M3.4a: decision 6 (D-M1.5-1's backlog stays the operator's: the sweep now gives those documents a new `embed` job, behind the embed slot's own budget and opt-out check).
