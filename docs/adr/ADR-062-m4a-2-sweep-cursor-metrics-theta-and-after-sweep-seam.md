# ADR-062: M4a.2: the sweep, the EP-13 cursor, the monitor metrics, the θ command and the after-sweep seam

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M4a.2
- **Requirement ids:** REQ-A3-18, REQ-B1-31, REQ-C1-25, REQ-C5-01, REQ-C5-02, REQ-C5-03, REQ-C5-06, REQ-C5-15,
  REQ-C5-17
- **Spec:** Part 07 §7.1, §7.2, §7.3, §7.7, §7.8; Part 01 §1.12.4; Part 03 §3.6.1, §3.8.1, §3.10; Part 09 §9.8;
  Part 10 §10.8, §10.15

## Context

M4a.2 builds the global sweep (`monitors_eval`), EP-13 and the monitor metrics, on M4a.1's rule expressions, cap rule
and transitions (ADR-061). The contract (Notes, "Decisions owned here") asks for a record of four decisions: the EP-13
cursor's byte layout, which §7.7 leaves O1 and M4a.4's payload `resume_after` and ping will reuse; the monitor metrics
module M4a.4 adds its counters to; the θ command and how its write of `monitor_theta` is recorded; and the call point
after the sweep that M4a.4 fills with the outbox. A few points the spec leaves open are recorded as well.

## Decision

1. **The EP-13 cursor (`es/monitors/cursor.py`).** 52 bytes, base64url without padding (70 characters):
   `v1k:` (4 bytes) ‖ the monitor's UUID (16) ‖ `match_seq` (u64, big-endian) ‖ `issued_at` (Unix seconds, u64,
   big-endian) ‖ the first 16 bytes of HMAC-SHA256 over the first 36 bytes, keyed by `cursor_key`. Decoding refuses,
   as `invalid-cursor`: another length, a non-canonical encoding, another prefix, a tag that does not verify (compared
   in constant time), another monitor's cursor, and `issued_at` more than 30 days before the request. The cursor is
   opaque and carries no account id, query or URL. `cursor_key` is its own `es-app-keys` member, read through M1.2a's
   secret-file reader, mounted in the `api` service only; M4a.4, whose worker writes the payload's `resume_after`,
   mounts it in the worker. A missing key fails the API's start-up like the other members.
2. **`resume_after`.** A page with edges returns its last edge's cursor. An empty page returns a cursor at
   max(`after`'s `match_seq`, `monitor_eval_through`) issued now, so a poller that saw nothing does not re-read the
   window already swept. The page, the cursor's bound and the freshness fields come from one snapshot.
3. **The sweep (`es/monitors/sweep.py`).** As §7.2 states, with these choices:
   - the 30-day bound is on `search_text.published_at` (the indexed copy), independent of `window_days`;
   - the cap reads the monitor owner's plan (`quotas.plan(plan).integer("monitor_matches_daily")`, 200 on every plan
     today), so a plan with another cap needs no code change; drops are counted through M4a.1's `caps.record_day`;
   - `REPEATABLE READ` is set by `JobContext.step(isolation=…)`, a new keyword on M0.3's `fenced_step`, which restores
     the connection's level afterwards; the fence stays the transaction's first statement;
   - a conflict (40001, 23503) retries the window at once, at most 3 times, then raises `SweepConflictError`, a
     `PermanentJobError`: the next minute's job resumes from the unchanged cursor.
4. **The after-sweep seam.** `make_monitors_eval(after_sweep=…)` calls `after_sweep(job)` once, after the last window,
   in no transaction of the sweep's. The default `no_outbox` does nothing. M4a.4 passes its outbox step at the
   registration in `es/worker/kinds.py`.
5. **The metrics module (`es/monitors/metrics.py`).** Counters live in the process registry (`es.obs.metrics`):
   sweeps, windows, window time and windows over 30 s, conflicts, pairs checked, matches stored and dropped, and one
   `monitor_deliveries_<outcome>_total` series per delivery outcome (`DELIVERY_OUTCOMES`), incremented by M4a.4
   through `delivery_outcome`. The gauges (evaluation lag in `ingest_seq`, age of `monitor_eval_at`, suspended
   monitors by reason) are read from the database when reported (`gauges`, `report`), not kept in memory. Part 09
   §9.11 makes every such metric "a log line or a database check": the sweep writes one `monitors_eval done:` line a
   sweep (windows, cursor, documents, pairs, matches, drops, milliseconds), a window over 30 s logs
   `ALERT monitors_eval_window_slow`, and the gauges are the database check that M4c.3b's ops check reads for the
   15-minute lag alert. No series name, value or line carries `q`, a URL or an account id.
6. **θ (`eval/es_eval/theta.py`, `es-eval theta`).** §7.1's table as pure functions: `calibrate` (the median of each
   query's fifth semantic-only cosine that day), `draw` (at most 100 matches at θ in a seeded order, denied
   documents left out, so never sent or judged), `procedure` (check, then +0.02 until precision ≥ 0.7; a document
   graded once is not sent again; no θ once no candidate is left). Candidates are the day's listable documents in the
   active space that the head's lexical leg does not match, by `published_at` within the UTC day. A candidate is
   "denied" (never drawn) unless `es_eval.audit` would send it for relevance: an `llm_eligible_documents` row, or a
   teaser-only document with `ai_input = allow`. The command reads each query's nearest five to calibrate, then
   every candidate at or above the calibrated θ to check, so the draw is not cut to the nearest documents and does
   not overstate precision. The command embeds the GS-T queries
   on Voyage and grades on Luna through M1.8a's `judge_pools`; it writes the report (JSON and markdown, marked
   "model-labelled, not human-validated") before anything else, and writes θ only on `--write`.
   **The write is audited**: `write_theta` updates the active space's `monitor_theta` and appends an `audit_log` row
   (`monitor_theta.set`, object `embedding_space`, the old and new θ and the report's SHA-256) in one transaction.
   θ is operator-visible policy that changes what every hybrid and semantic monitor matches, so it gets the same
   record as a policy write. In this ticket the command runs only on fakes; M4c.7 (or a run after opening) runs it.
7. **Retention.** `retention` deletes `monitor_matches` 720 hours after `matched_at` and terminal `webhook_deliveries`
   (succeeded, dropped, cancelled) 720 hours after `coalesce(last_attempt_at, created_at)`. The M1 retention ticket
   had not added them.
8. **Size.** The ticket's budget is 1,700 lines; the diff adds about 2,640 lines of product and test code (986 source
   with `Makefile` and `compose.yaml`, 1,653 tests), plus the regenerated OpenAPI snapshot (224) and this record. The excess is tests (the per-mode fixtures, the suppression property test
   over two read paths, the canary case and the θ procedure); no scope was added.

## Consequences

- M4a.4 reuses the cursor layout for `resume_after` and the ping, and must mount `cursor_key` in the worker.
- A key rotation of `cursor_key` invalidates every outstanding cursor; pollers restart from their monitor's
  beginning (at most 30 days of matches, the retention).
- The θ write leaves an audit trail tying θ to the calibration report's digest.
- The gauges cost one small query each time they are reported.

## Alternatives considered

- **A JSON cursor like EP-01's keyset cursor**: longer, and it would expose the monitor id in clear; the binary form
  is fixed-length and sealed.
- **Encrypting the cursor**: it holds nothing secret (the monitor id is the caller's own, `match_seq` is a counter);
  a MAC is enough to stop tampering.
- **An unaudited `UPDATE` of `monitor_theta` by the operator**: no record of which report set θ.
- **In-memory gauges updated by the sweep**: they would be wrong in every process that did not run the sweep.

## Revisit trigger

- A second embedding space becomes active (θ per space, the migration of §5.3.6), or `cursor_key` needs rotating
  without invalidating cursors (a key id in the layout).
- A plan's `monitor_matches_daily` differs from 200 and §7.2's statement needs a per-plan `day_rank` bound in SQL.
- The sweep's conflict failures exceed one a day in production.
