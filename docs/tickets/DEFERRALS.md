<!--
  Template: docs/tickets/DEFERRALS.md (BM-DEFER-01). Seeded by build-memory init; rows
  appended by implement-spec (and closed by later runs). Append-only companion — NOT a
  chain ticket, never overwritten or deleted. The rules below are stated verbatim (rule 5
  since build-memory 0.3.0; an existing file adopts it by appending it).
-->
# Deferred obligations ledger

> **Maintained companion — NOT a generated ticket.** Committed and hand-maintained; preserved
> across any ticket regeneration; never overwritten or deleted. It has no `NN_` sequence prefix
> so it is not mistaken for a chain ticket.

The rules:
1. **Every run, first:** read this file. If the ticket you are about to implement — or a
   prerequisite it depends on — unblocks any `OPEN` row, **closing that row is part of your
   run**: verify it for real, then flip it to `DONE` with the `date -u +%F` date and evidence.
2. **Never delete a row.** Flip `OPEN` → `DONE` (verified) or `WONTFIX` (with a reason).
   History stays.
3. **When you defer something new,** append a row here in the same run that defers it. A
   deferral that is not in this file did not happen.
4. **Gates refuse to pass** while any `OPEN` row scoped to that phase remains. Treat an open
   row as gate-blocking.
5. **Human work is scheduled, not deferred by default.** A `P` (human-prerequisite) row, or any
   row whose `unblocked by` names a person, carries:
   - `owner: <who>` and `trigger: <date -u +%F | ticket id>` in `unblocked by`;
   - `withholds: <claim>` in `why deferred`.
   The same obligation deferred a second time (an appended `DEFERRED-AGAIN <date -u +%F>` note)
   stops the chain for the operator's explicit choice: keep with a plan (a new trigger), amend
   the spec, or waive by ADR. (`H` is a handoff seam, not human work.)

Status values: `OPEN` (owed) · `PARTIAL` · `DONE` (verified — add `date -u +%F` + evidence) ·
`WONTFIX` (add reason) · `ACCEPTED-SKELETON` (intentionally minimal for now; revisit at the
named ticket). Optional `kind`: V (verification) | F (functionality) | D (deviation) |
H (handoff seam) | P (human prerequisite) | X (other).

Pre-existing normalized debt is tracked in `docs/build/BACKLOG.csv`; a row here cites its
`BL-` id where one exists (no duplication).

| id | item | why deferred | unblocked by | how to verify | proxy now | status |
|---|---|---|---|---|---|---|
| D-M0.1-1 | (V) `nightly`'s minutes report runs for real on `main`: the jobs API answers the workflow's own read token, the step summary shows the month's figure, and the throttle decides (REQ-E1-10; M0.1 AC 13) | scheduled workflows run only on the default branch, and M0.1 does not merge (Q-77); this PR cannot run `nightly` | M0.1 landed on `main` by the operator's merge tool, then the first scheduled `nightly` (trigger: M0.9, the M0 exit reader) | the first `nightly` run on `main`: job `minutes` succeeds and its summary names a minute count and a cadence; `nightly` runs or is skipped as the summary says | engineered: `decide`, `month_minutes` and `last_completed_sha` tested against a fake GitHub API (`tests/unit/test_minutes.py`); the workflow shape tested (`tests/unit/test_workflows.py`) | OPEN |
| D-M0.1-2 | (V) A docs-only change reports a successful `test` without running its work, live on GitHub (REQ-E1-09; M0.1 AC 11) | M0.1's own pull request changes code, so its `test` runs in full; no docs-only change reaches CI before it lands | the first docs-only pull request or push to `main` after M0.1 lands (trigger: M0.9, the M0 exit reader) | that run's `test` check is green, its "Classify the change" step printed `docs_only=true`, and every later step shows as skipped | engineered: the docs rule tested on paths and on a real git diff (`tests/unit/test_docs_only.py`); every work step gated on the classifier (`tests/unit/test_workflows.py`) | OPEN |
| D-M0.4-1 | (H) A registry version that newly gives an already-stored outlet `search=no` or `index=no` (its `content_signal` line) removes that outlet's stored documents with a `remove` suppression, basis `signal_optout` (spec §2.5's table, "a stored document is removed"; §2.8 "Automatic rows"; REQ-B2-12) | the removal is a suppression write and its purge, which M1.7b builds (§2.8, §3.6.3); M0.4's loader has no suppression path, so it records the outlet change (`registry.update` audit row) and resolves new captures as not ingested, but leaves stored documents live | M1.7b (suppressions, purge, put-back) | a test loads a registry version adding `search=no` to an outlet with stored documents: one `signal_optout` `remove` per document (or per host scope), the documents `removed`, then purged within 24 h; the audit rows name the registry version | engineered: the resolver gives `signal_optout` for a registry `search=no`/`index=no` (`tests/unit/test_rights_resolver.py`); neither registry version 1 nor 2 gives an in-scope outlet such a line, so no stored document is affected today | OPEN |
| D-M0.6-1 | (H) S4's output reaches the stored document. P5 writes `documents.extraction_vid` from `register_extraction_vid`, so every document carries it (REQ-C3-07). A guard-failed capture is stored `teaser_only`, reason `extraction`, with no body, i.e. no `document_texts` row (REQ-C3-08). `first_seen_at` is the earliest capture's WARC-Date across recaptures (REQ-C3-10, §4.7). The `published_precision` `naive` signal and the other page signals land in `rights_signals` with their channel and time (§4.7). The CC-NEWS adapter feeds `from_capture` records to `ExtractClient` and adds its counters to `ingest_files.counters` (§4.13). | M0.6 builds S4 and returns an `Extracted` envelope; documents are written only by M0.8's P5 batch transaction, which does not exist yet (the contract's "Out of scope": "Writing documents, `first_seen_at` across captures, P6 — M0.8") | M0.8 (the port, P5's batch transaction) | M0.8's pipeline tests over `extract.warc.gz`: each stored document's `extraction_vid` is the registered `trafilatura-2.0.0/default-v1` id; the menu-only video page is stored `teaser_only`/`extraction` with no `document_texts` row; a recapture keeps the first `first_seen_at`; the naive page's `rights_signals` holds `published_precision` = `naive`; the file's counters include `guard_fail` and `extract_error` | engineered: the envelope, the guard signal and the resolver's `teaser_only`/`extraction` (`tests/unit/test_s4_guard_and_signals.py`); `register_extraction_vid` (`tests/db/test_extraction_vid_row.py`); the naive signal (`tests/unit/test_s4_metadata.py`); the client counters (`tests/unit/test_extract_protocol.py`, `tests/pipeline/test_extract_service.py`) | OPEN |
