# ADR-078: M4c.5a: the safety-record function, its store port and record shape, its upload modes, and the Google client

- **Status:** Accepted
- **Date:** 2026-12-23
- **Ticket:** M4c.5a
- **Requirement ids:** REQ-C1-17; discharged here: REQ-B2-27 and REQ-D1-09's Google row (found later, M3.3's)
- **Spec:** Part 03 §3.5.2, §3.6.3, §3.11.1; Part 02 §2.3, §2.8, §2.9; Part 08 §8.3, §8.4, §8.11, §8.12; Part 09
  §9.1 "Storage from containers", §9.7, §9.10; Part 11 §11.4.5

## Context

§3.11.1 fixes what a safety record is: one function, in the change's transaction, inserting the `ops_journal` row,
uploading the record, then setting `mirrored_at` and clearing `row_image`; seven `op`s and their images; the object
name `safety/<seq>-<8 hex>.json`; a store port with `put`, `list` and `get`; a failed upload rolling the change back
except under `--mirror-later` and for a suspension, which the worker retries. The contract
(`docs/tickets/64_M4c.5a__safety-records.md`, Notes) makes three things this ticket's: the store port, the record
shape within §3.11.1's object, and the Google client. The spec leaves open how a process finds its store (the bucket
is operator configuration, never in the repository), what the object's bytes are, how a suspension differs from
`--mirror-later`, where the worker's retry runs, and how a URL leak answers when its revocation's record fails.

## Decision

1. **One function, process store.** `es.shell.safety.SafetyJournal.save` is the function; `JOURNAL` is the default of
   every call point (the shell's revocation and deletion, M4b.4's commands, `write_suppression`, the registry load,
   `outlet flag`, `set_policy`). Its store is the process's, read from the environment on first use:
   `ES_SAFETY_DIR` → `DirectoryStore` (tests, the local stack); else `ES_BACKUP_BUCKET` → `GoogleStore`, outside
   `test` and `drill` (the real-client rule); else a store that refuses every call, so a restriction fails rather
   than commit unrecorded. `UNWIRED` stays as a test double only.
2. **The record.** The body is the canonical JSON (sorted keys, no spaces, UTF-8) of `op`, `table_name`, `pk`, the
   image and `at` (the row's time, in UTC), so a retry rebuilds the same bytes from the row and writes the same name.
   Images: `suppress` the whole `suppressions` row (`to_jsonb`); `purge_output` the document id; `revoke_key` the key
   id, reason and time; `delete_account` the account id; `ban` the `banned_identities` row (`to_jsonb`, `banned_at` included), or a suspension's account id and reason;
   `restrict_outlet` the outlet id, domain and the tightened columns at their new values; `restrict_policy` the key
   and its old and new values. A record holds ids, flags, reasons and values, never a document's text.
3. **One place for `suppress`.** The record is saved inside `write_suppression`, the one writer of non-lift rows, so
   the automatic suppressions (ingest's opt-outs and tombstones, the registry's opt-outs) and `ai-output purge
   --ai-off` write it too, and `suppression apply` no longer has its own call point.
4. **Three upload modes.** `NOW` (default): a failure raises and the change rolls back with its row. `LATER`
   (`--mirror-later`): the row commits with its image and no upload is tried. `TRY` (a suspension): the upload is
   tried, and on failure the row commits with its image. `save` returns whether it uploaded, which
   `account suspend` records. `policy set` gains `--mirror-later`; `key revoke`'s flag now reaches the function.
5. **The retry** is a resident worker loop every 60 s (`Worker(mirror=…)`, `es.shell.safety.mirror_pending`), beside
   the ops check: it locks waiting rows `FOR UPDATE SKIP LOCKED`, uploads them oldest first and marks each uploaded;
   the first failed upload ends the pass, so a pass holds its locks for one timeout at most. The alerts: a `NOW`
   failure writes the `safety-record-unsaved` `ALERT` line and rolls back (§8.4 "rolls back and alerts"); a
   `--mirror-later` row writes it and commits; a suspension writes none, and the ops check's row (M4c.3b) alerts
   after its 5 minutes, which the retry gets first (ADR-075 decision 9).
6. **The Google client** (`es.vendors.google`) is pinned to `storage.googleapis.com` (§9.7's `*.googleapis.com`),
   uses the JSON API with `ifGenerationMatch=0` (no overwrite), and reads `es-gcp-token`'s token from
   `/run/es/gcp/token` on every call. 412 on a `put` is success, because the name carries the content's hash. Errors
   name the call and its class, never the token or a body.
7. **The bucket name** reaches the containers as `ES_BACKUP_BUCKET`, which `es-deploy` writes into `release.env` as
   `<project>-es-backup` from the registry path it already derives from the metadata server; `compose.prod.yaml`
   requires it for `migrate`, `api` and `worker`, and never sets `ES_SAFETY_DIR`, which would win
   (`tests/unit/test_compose.py::test_the_safety_store_is_the_bucket_in_prod_and_a_directory_locally`). The local
   stack mounts a `safety` tmpfs volume at `/run/es-safety` as `ES_SAFETY_DIR`, so the image is unchanged.
8. **A URL or plain-HTTP leak** whose record fails is still refused (400 or 403) with no revocation claimed, and logs
   the function's `safety-record-unsaved` `ALERT` (§8.4 "Upload failure"); before this ticket only a database error
   took that path.
9. **Retention** gains the `ops_journal` step: rows uploaded more than 13 days ago (a waiting row is kept).
10. **Uploads come after the checks.** In a writer, every validation runs before its first upload (`ai-output purge
    --ai-off` writes its suppression, whose citation check can refuse, before its `purge_output` record). A writer
    with several records (self-deletion and `terminate`, a registry load tightening several outlets) uploads them in
    turn, so a later upload's failure can leave earlier objects behind a rolled-back change.
11. **Evaluation's records go to a scratch directory.** `es_eval.cli.main` installs a `DirectoryStore` in a temporary
    directory for the command's life, so the replay's injected suppressions, an S1 registry load and ingest's
    automatic suppressions save their records there. An evaluation database is throwaway and never restored, and an
    eval command must never write to the production bucket.

## Consequences

- Every restricting change now depends on the bucket. Before M4c.10's live test no token exists, so a production
  stack started before then refuses every restriction except a suspension and `--mirror-later`, which is §9.1's
  stated behaviour for a stale token.
- A self-deletion's records name the account in `ops_journal` until 13 days after the upload (D-M4b.2-4), inside
  §8.11's 14-day disclosure.
- Ingest's automatic suppressions make one upload each, inside the batch's transaction.
- `--mirror-later` rows hold their image in the live table until the worker uploads them, so a disk snapshot taken
  meanwhile holds it (§3.11.1 "Kept" says so).
- An object left by a rolled-back change (decision 10) is applied by the next start (§3.11.2 step 4), the case
  §3.11.1 names for a commit that fails after its upload, on the safe side: a self-deletion whose `ban` upload failed
  is reported unchanged, and the next start revokes the keys and deletes the account the user asked to delete.
- The gate (M4c.5b) reads these objects through the same port and applies each `op` from the image shapes above.

## Alternatives considered

- **Pass the function to every caller explicitly** (no process store): rejected, because ingest's automatic
  suppressions sit several calls below any process entry, and a forgotten argument would silently skip records.
- **Upload under `--mirror-later` first, then fall back**: rejected; the operator chose to commit without the bucket,
  and a hanging upload would delay a switch-off the flag exists to make quick.
- **Collect a writer's records and upload them together before commit**: rejected; a partial failure among them
  still leaves objects behind, which §3.11.1 already accepts, and it would need a per-transaction queue of uploads.
- **The retry as a scheduled job**: rejected; a resident loop needs no `jobs` rows and matches the ops check's
  cadence, which Q-93's 5 minutes assumes.
- **A bucket setting derived inside the container from `ES_REGISTRY`**: rejected for an explicit variable written by
  the one host program that already knows the project.

## Revisit trigger

M4c.10's live run shows the token, the grant or the JSON API refusing a `put` that the mock accepts; ingest's
upload per automatic suppression measurably slows a batch; or M4c.5b's gate needs an image member this record lacks.
