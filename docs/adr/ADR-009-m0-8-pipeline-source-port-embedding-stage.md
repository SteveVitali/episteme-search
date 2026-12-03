# ADR-009: M0.8: the source port and its checkpoint, the batch transaction, the shared text builders with the offline tokenizer, the fake-recording convention and real-client guard, `es-admin`, and the metrics registry

- **Status:** Accepted
- **Date:** 2026-12-03
- **Ticket:** M0.8
- **Requirement ids:** REQ-A1-05, REQ-A1-10, REQ-A3-29, REQ-B2-41, REQ-C1-05, REQ-C1-20, REQ-C1-21, REQ-C2-07, REQ-C2-27, REQ-C3-01, REQ-C3-14, REQ-C3-16, REQ-C3-17, REQ-E1-06, REQ-E1-15
- **Spec:** Part 03 §3.3, §3.4, §3.5.1, §3.10, §3.12; Part 04 §4.2, §4.9, §4.11, §4.12, §4.13, §4.14; Part 05 §5.2.1, §5.3.1, §5.3.2, §5.6.3 and open item 4; Part 08 §8.12; Part 11 §11.4.5, §11.12

## Context
M0.8 joins S1–S4 (M0.5, M0.6), the registry and resolver (M0.4), the identity and the ladder (M0.7) and the queue
(M0.3) into P1–P6, and builds the embedding stage on FakeVoyage. The contract assigns this ticket six decisions: the
port protocol around M0.4's types; the fake-feed adapter; the shared text builders; the fake-recording convention and
the real-client factory guard; the `es-admin` entry; and the metrics registry. §3.12 defines the port's three calls
but not how a batch boundary and its resume token reach the pipeline. §4.13 orders the batch transaction but leaves
several mechanics open. Part 05 open item 4 asked whether the Voyage tokenizer can ship offline.

## Decision
1. **The port** (`es/sources/port.py`). `DocumentSource` has a read-only `adapter_id`, `scopes()`,
   `discover(scope, cursor)` and `read(unit, resume_token)`. `read` yields observations and tombstones, and a
   `Checkpoint` at each batch end:
   - `resume_token` with `next_seq`, the first source sequence not yet handed over;
   - the adapter's counters for the batch;
   - `done`, `state_reason` and `extraction_vid`;
   - `records`, mapping each `source_seq` to its WARC length and record id.

   The pipeline commits one batch per checkpoint. `next_seq(token)` validates the token, and
   `cursor_advances(adapter_id, stored, new)` keeps a cursor from moving backwards: CC-NEWS by `last_path`, Episteme
   by `change_seq`.
2. **CC-NEWS adapter** (`es/sources/ccnews/adapter.py`).
   - A unit is one file. `unit_key` is the path; the cursor is `{month, last_path}`.
   - `source_seq` is the record's offset, and `next_seq` is S2's segment `resume_offset`. The 200-document bound of a
     segment counts the observations extraction returned.
   - Extraction runs in chunks of 16 captures (`CHUNK_RECORDS`) through `ExtractClient.extract`; tests run S4 in
     process.
   - A changed ETag fails the file (`ObjectChangedError`). A batch whose observations carry different
     `extraction_vid`s is retried.
   - Production wiring (`production_source`, `ingest_file_handler`) lives here, so `es/ingest/` imports nothing of
     `es.sources.ccnews` (the lint's `import-ingest` rule still holds).
3. **Episteme adapter, contract only** (`es/sources/episteme/adapter.py`).
   - It reads an `EpistemeFeed` protocol (`read_scope`, `read_version`, `ChangeEntry`). §3.12's field names stand in
     for E-2's contract.
   - A unit is one page: `episteme:<scope>:<since>:<last>`, cursor `{change_seq}`, token `{next_seq: last + 1}`.
   - The outlet is the one whose `episteme_source_id` equals the scope, else the host's.
   - Its text is recorded under extraction version `episteme-supplied/1`. S4's content-quality guard is not run, since
     there is no DOM (D-M0.8-2).
   - `config/sources.toml` ships `enabled = false`. The worker exits 2 at start-up if it is enabled without E-2's
     version and E-5's hash, or on a hash mismatch (`es/config/sources.py`).
   - The fake feed redelivers every other entry and reorders the page (seeded).
4. **The batch transaction** (`es/ingest/write.py`), in §4.13's order:
   - First the fence, then the rights lock (shared), then the outlets' flags and active suppressions re-read.
   - Then the clock. `n` is the count of stored `pending` or `live` rows among the batch's `url_key_hash`es: an upper
     bound read before the lock (§3.4 lets a value go unused). The clock is taken even when `n` is 0, so ladders run
     one at a time.
   - Then the unit's `ingest_files` row. An observation whose `source_seq` is below the committed `resume_offset` is
     dropped.
   - Each observation then runs P2 and P3 (most restrictive of the page and the adapter block), then insert, rung 0
     or the §3.3 merge, then the ladder. Then come the embed jobs, the counters (added, never replaced), the resume
     offset, and at the unit's end its state and cursor.
   - A redelivery is skipped before admission and not counted: the same file and offset, or an Episteme version not
     newer than the stored one.
   - A batch delivered again whole (`0 < next_seq ≤ applied`) counts nothing.
   - A live document republished twice in one batch takes one value.
   - Publication gives each live or republished document a new clock value. A document whose `rights_signals` is null
     is refused, logged and counted (`publish_refused_null_rights`).
   - A material recapture, or a fulltext-to-teaser tightening, rebuilds the text rows, deletes the summary and clears
     the vector; the document is re-embedded.
   - An Episteme id already stored under another `url_key` is set aside and counted (`episteme_url_key_changed`),
     rather than failing the unit (D-M0.8-4).
   - Units of both adapters are `ingest_files` rows.
   - Tombstones and the removal of a stored document by a `search=no` registry change are M1.7b's (D-M0.8-1).
5. **P6** (`es/ingest/embed.py`).
   - Space 1 is `voyage`, `voyage-4-lite`, 1024, `float`, template `title\n\ndescription\n\nbody|cap=512|v1`. Its
     digest is the SHA-256 of the five fields. `migrate_and_gate`'s seed step inserts the space and refuses on a
     mismatch.
   - The handler reads the inputs, calls the client outside any transaction, then in one fenced transaction takes the
     clock and locks the rows. It keeps a document only if its body hash and `content_class` are unchanged and it is
     still publishable. It then writes `doc_embeddings` (`input_tokens` are shares of the reported usage, split by
     largest remainder), `search_docs.space_id` and `code`, and publishes.
   - Production registers only `ingest_file`. The `embed` kind joins with M1.5's real client and opt-out gate
     (D-M0.8-3).
6. **Shared text builders and the tokenizer** (`es/ingest/texts.py`, `es/ingest/tokenizer.py`). `lexical_parts`
   (`tsv`, `tsv_head`), `embedding_text`/`embedding_input` (cut after the 512th token) and `rerank_text` are the one
   source of the four inputs. A teaser-only `DocumentText` refuses a body. Open item 4's answer: the tokenizer ships
   offline. `voyage-4-lite`'s `tokenizer.json` (Apache-2.0) is committed gzipped under `data/tokenizers/` with its
   licence and notice, pinned by both SHA-256s, and loaded from disk with the locked `tokenizers`.
7. **Fakes and the real-client guard.**
   - `tests/fakes/recording.py` records every call before it answers.
   - FakeVoyage provides a deterministic projection, usage from the real tokenizer, strict replay that fails
     `unrecorded-call`, and the four faults.
   - `es/vendors/factory.require_real_client` refuses unless `ES_MODE=production` and the secret file exists. The
     CC-NEWS client goes through it. `voyage_client` refuses past the rule until M1.5.
8. **`es-admin`** is `python -m es.ops.admin`: `backfill seed [--file]`, `ingest-file skip --reason` and
   `job cancel --reason`. Each writes an `audit_log` row (actor `es-admin`). `backfill seed` queues the window's files
   newest first at priority 100. Older files of the polled months are recorded `skipped`/`before_window`. The seed
   also enables `ccnews_list`.
9. **Metrics** (`es/obs/metrics.py`). One process registry of declared monotonic counters. The §4.13 keys
   (`es/ingest/counters.py`, 39 keys, no candidate counter) are declared there and exported under the stored names.

## Consequences
- **Resume.** A killed run resumes at the last committed checkpoint and ends equal to an uninterrupted run: rows, ids
  and counters, with cost keys excluded (they are timings).
- **Ingest without embedding.** Production ingests but does not embed until M1.5: documents stay `pending` and embed
  jobs stay queued, which is what the opt-out gate requires before launch.
- **Shared builders.** M1.4's lexical rows and M1.6a's rerank input must use these builders; a second builder would
  diverge.
- **Clock values.** An upper-bound clock take leaves unused values; §3.4 allows that.
- **Size.** About 2,400 product and configuration lines and 1,950 test lines (excluding fixtures), over the 1,900
  budget. Not split: the run fitted one context.

## Alternatives considered
- **A batch-end callback instead of a `Checkpoint` item.** It hides the order of observations and boundaries, and
  makes the kill test harder to write.
- **Taking the clock for the live count only.** The review showed that an embed publishing a pending document between
  the count and the lock, or one URL twice in a batch, made the batch fail on every retry.
- **A word-count cut when the tokenizer is absent.** Not needed: the tokenizer ships offline.
- **Registering `embed` in production now.** It would embed before the opt-out gate (M1.5).

## Revisit trigger
- E-2's real contract replaces §3.12's stand-in fields.
- M1.5 builds the real Voyage client and registers `embed`.
- A spec amendment rules on an Episteme `url_key` change.
- A future space changes the input template.
