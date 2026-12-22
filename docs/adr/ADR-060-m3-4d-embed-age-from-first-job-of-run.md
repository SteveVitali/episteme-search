# ADR-060: M3.4d: the sweep's 6-hour age runs from the first job of the document's run (Q-107)

- **Status:** Accepted
- **Date:** 2026-12-22
- **Ticket:** M3.4d
- **Requirement ids:** REQ-C3-15, REQ-C2-16 (cited; none owned)
- **Spec:** Part 03 §3.5.1 ("The 6-hour sweep", as amended by Q-107, spec v1.6); Part 04 §4.12 ("Lexical-only", the
  failure table's "Voyage down or over budget" row); Appendix B Q-107. Supersedes ADR-048 decision 9.

## Context

ADR-048 decision 9 aged a `pending` document by its newest `embed` job. Since M3.4a the sweep gives a document whose job
ended without a vector a new job, so each replacement restarted the 6-hour age. During a Voyage outage, or while Voyage
refuses the key or the account, each job ends before its 6 hours and is replaced, and the document was never published
lexical-only. Search did not find it, contrary to §3.5.1's "lets search work through an embedding outage" (D-M3.4a-1).

At GATE-G2 the operator ruled: **"Run from the first job (Recommended)"** (ledger GATE DECISIONS 2026-12-22T04:15:13Z,
D-M3.4a-1). §3.5.1 now reads (Q-107, wording only): the age is "the `created_at` of the first `embed` job of the
document's run"; a job that ends without a vector and is followed by a new one, "from the sweep or from a recapture
that rewrites the text, does not restart the age"; "only the operator's cancel of a job starts a new run".

## Decision

1. **The run and its first job.** Take the surviving `embed` jobs whose payload lists the document, in any state,
   ordered by (`created_at`, `job_id`) as ADR-048 decision 2 orders them. The run's first job is the newest of them that
   is `cancelled`, if there is one; otherwise the oldest of them. The sweep's first clause publishes a `pending`
   document with `rights_signals` not NULL lexical-only once that job's `created_at` is more than 6 hours old, whatever
   the state of the newest job: a run whose newest job is still `queued` or `running` ages from its first job too.
2. **One aggregate over the same read.** `_STALE` keeps its expansion of the `embed` jobs' payloads and its
   `GROUP BY` document; its `HAVING` reads
   `coalesce(max(created_at) FILTER (WHERE state = 'cancelled'), min(created_at)) < now() - interval '6 hours'`.
   The age is a `created_at`, and `job_id` only breaks ties between equal `created_at` values, which give the same age;
   so no window and no `job_id` read are needed. It stays its own query, one read a batch, `SWEEP_BATCH` a fenced step.
   It does not share `_unheld`'s `needing`, which leaves out `embed_failed_at` documents; such a document still ages at
   once.
3. **Read from current states, with no stored link between a job and the next.** The stored rows do not say which path
   enqueued a job, and none is needed: every job that ends without a vector, other than a cancelled one, is followed by
   a new one once the precheck admits it (a refusing budget or an unset opt-out enqueues nothing, and the old job's
   age runs on), so the document has waited for a vector since the first job. `dead` and `succeeded` jobs are replaced at
   the next sweep and `failed` ones after an hour (ADR-048 decision 2). No table, column, index or migration.
4. **A recapture's job continues the run.** When a recapture rewrites the text of a `pending` document, ingest enqueues
   a new job (`_replaced`, `write_texts`, `_enqueue_embeds`). The document has been unsearchable since its first job,
   and the new text does not make that wait shorter; §3.5.1 names this path.
5. **A `succeeded` job is in the run.** Such a job skipped a document that a suppression removed; after the lift the
   sweep replaces it. Before this ADR, a document lifted long after that job was published at the first sweep too,
   since the job was then its newest; the run keeps that.
6. **Only a `cancelled` job starts a run.** The cancel is the operator's act, and the sweep never replaces it (ADR-048
   decision 2), so a document behind one ages from the cancelled job, as M3.4a's AC-9 pins. A job enqueued after the
   cancel (a recapture's) joins that run: the age stays the cancelled job's until the cancelled job is purged. An
   older job still `queued` or `running` (a document placed in a queued job it does not head, then given a new job by
   a recapture's batch, ADR-031) is part of the run: the document has waited since it was enqueued.
7. **Purge bound.** A purged job is not part of the run, which then starts at the oldest surviving job. That cannot
   shorten a run that matters: `retention` purges a job 7 days after it finished, and a `pending` document is published
   6 hours after its first job.
8. **ADR-048's decisions 1 to 8 and 10 stand.** Which finished jobs are replaced and when, the purged-holder case, the
   batch rule, the per-batch non-counting precheck that stops at the first refusal, one read of the backlog a sweep and
   the second read under the clock, the clause order, and `embed_backlog_enqueued`, `embed_held_by_cancelled` and
   `embed_published_lexical_only` (names, descriptions, when they count) are unchanged.

## Consequences

- During an outage or behind a refused key, a `pending` document is published lexical-only 6 hours after its first
  job. Its replacements go on, so the vector lands when Voyage answers and bumps `ingest_seq` (§3.5.1); monitors
  evaluate it again (M4a.2). D-M3.4a-1 closes.
- A document published by the first clause is `live` with `space_id` NULL and still needs a vector, so the backlog
  clause gives it a new job in the same sweep when its job is finished, as before.
- A refusing budget or an unset opt-out behaves as before: nothing is enqueued, and the old job's age runs on.
- A document whose first job was created more than 6 hours ago and is still `queued` (the embed slot far behind) is
  published lexical-only while its job waits, as it was before, when that job was also its newest.
- The sweep's cost is unchanged in shape: the same expansion and grouping, one aggregate changed (timings in
  `docs/build/runs/M3.4d.md`).

## Alternatives considered

- **Keep the restart (ADR-048 decision 9).** Lost: the operator ruled otherwise; it kept documents out of search for as
  long as an outage lasted.
- **Store the run's start** (a column on `documents`, or a link from a job to the one it replaces). Lost: a migration
  and a write on every enqueue path for a value the jobs already hold; the contract forbids a migration.
- **The oldest surviving job, ignoring `cancelled`.** Lost: a document behind a recent cancel would be published at
  once because of an older replaced job, against M3.4a's `cancelled` rule (AC-9).
- **A recapture starts a new run.** Lost: the stored rows cannot tell a recapture's job from the sweep's without new
  provenance, and the document had waited all the same.

## Revisit trigger

- A path appears that enqueues an `embed` job for a `pending` document other than admission, the sweep, a recapture's
  batch or the orphan clause (for example an operator re-embed command), whose job should restart the age.
- `retention`'s window for finished jobs falls below 6 hours.
- `STALL_AFTER` is tuned (§4.12's assumption table) to a value near `retention`'s window.
