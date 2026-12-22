# ADR-048: M3.4a: the 6-hour sweep gives a document without a vector a new `embed` job

- **Status:** Accepted
- **Date:** 2026-12-15
- **Ticket:** M3.4a
- **Requirement ids:** REQ-C3-15, REQ-C2-16, REQ-D2-03, REQ-C1-11
- **Spec:** Part 04 §4.12 ("Needs a vector", "Queue", "Lexical-only", "Budget", "Opt-out gate"), §4.14; Part 03 §3.5.1
  (the 6-hour sweep), §3.8, §3.8.1; Part 05 §5.11, §5.11.1

## Context

A document that needs a vector may be held only by a finished `embed` job. The job may be `dead` after its eight claims
(a budget refusal, an unset opt-out, an outage), `failed` (Voyage refuses the key or the account) or `succeeded` (it
skipped a removed document whose removal was later lifted). It may also be `cancelled` by the operator. Nothing gave
such a document another job, so its vector never came (D-M1.5-1). §3.5.1 says `search_docs_unembedded` "finds the
backlog" but names no job that enqueues it.

The operator re-scoped D-M1.5-1 to this ticket (GATE DECISIONS 2026-12-14T16:53:10Z, Q3). The operator then decided
which finished jobs may be replaced: "Yes, except cancelled (Recommended)" (GATE DECISIONS 2026-12-15T07:30:03Z). The
cadence, the batch rule and the budget check are this ticket's to decide.

## Decision

1. **A third clause of `embed_stall`, on its schedule.** Every 15 minutes, after the lexical-only clause and ADR-031's
   orphan clause, the sweep gives an ordinary `embed` job to each document that needs a vector and that no `queued` or
   `running` `embed` job holds. There is no new job kind, schedule or migration.
2. **The newest holder's state decides.** The newest job is the one created last, then the one with the highest
   `job_id`. An older job never releases a document from a newer one.

   | Newest holder | Replaced |
   |---|---|
   | `dead` | at the next sweep |
   | `succeeded` | at the next sweep |
   | `failed` | at the first sweep at least one hour after `finished_at` |
   | `cancelled` | never |
   | purged (none left) | at the next sweep |

   The hour keeps a refused key or account from being called again every 15 minutes. A cancel is the operator's act, so
   the sweep does not undo it. `retention` purges all four states after the same window, so a purged holder's state is
   unknown and any purged holder is accepted, a `cancelled` one included.
3. **A new job is not a retry.** §3.8 says a `failed` job is "not retried". It is not: it stays `failed`, as history,
   until its purge. The new job has a new key, by §3.8.1's unchanged rule.
4. **"Needs a vector" is the stage's own predicate.** Candidates come from two indexed reads (`pending`; `live` with no
   `space_id`), and their texts come from the stage's own step-1 read, so a document that the job would skip is never
   chosen. Otherwise a `succeeded` job that calls nothing would be replaced for ever.
5. **A batch is one request.** §4.12's "Queue" row allows at most 128 documents in `first_seen_at` order. The clause
   also stops a batch at the request limit of 100,000 estimated tokens and puts the rest in the next batch. So the
   estimate it checks covers the whole job. Priority is the orphans' (100).
6. **The slot's own check runs before each batch, and the clause stops at the first refusal.** It reads the opt-out, the
   three Voyage rows, the line's state, the free tokens and whether a backfill is open, through the functions the stage
   uses, on the same `EmbedStage`. `embed_stall` is therefore built by `make_embed_stall_handler(stage)`. Enqueueing
   commits no money, so the clause itself adds up the cost of the batches it has enqueued in the sweep and draws the
   free tokens down across them.

   Without this check, a refusing budget would turn the clause into a loop of dying jobs, each repeating the `ALERT`.
   The stage's check before each request stays the only gate on spending.
7. **The check does not count a refusal.** `VoyageBudget.allows` takes `counted=False`. `voyage_budget_refused` means
   that a stage was refused, and a check every 15 minutes would inflate it. A flag was chosen over comparing `room`
   directly, because `room` is 0 on a closed line, which would admit a batch that free tokens cover. `allows` refuses it.
8. **One read of the backlog a sweep, and a second read of each batch under the clock.** The sweep lists the waiting
   documents once. Before each batch it reads the budget and the batch's texts, with no lock held. The fenced step then
   takes the ingest clock with no values and reads again which documents of the batch are still unheld. An ingest
   batch takes the same clock before it enqueues, so the two never give one document two live jobs.
9. **The sweep's age follows the newest holder.** §3.5.1 reads: "Its age is the `created_at` of the `embed` job that
   holds the document". The code aged a document by any `embed` job that listed it. After a replacement the dead job would
   still count, and the sweep would publish the document lexical-only at once. The job that holds the document is now
   read as its newest one. A document with `embed_failed_at` still ages at once.
10. **Two counters and two log lines.** `embed_backlog_enqueued` counts documents given a new job.
    `embed_held_by_cancelled` counts documents left behind a `cancelled` job. It counts them again at every sweep, also
    while the budget refuses. Both log a warning with the number only. Neither is in a spec table or an alert policy.

No spec row changes. §4.12, §3.5.1, §3.8 and §3.8.1 stand as written.

## Consequences

- A document whose job finished without a vector gets one once the budget and the opt-out allow. The vector bumps
  `ingest_seq` and closes a backfill that `backfill_open`'s second clause held open. D-M1.5-1 closes.
- **A loop remains during an outage, and is accepted.** The budget admits, the job dies after its retries in about 1 to
  1.5 hours (longer when many batches wait for the one-place slot), and the next sweep replaces it. A refused key or
  account fails a job at once, so each batch makes about one refused call an hour until the key works. The code records
  no spend for such a call.
- **Both loops hold back lexical-only publication.** Each new job restarts the 6-hour age. While the outage or the
  refused key lasts, and each job ends before its 6 hours, a `pending` document caught in the loop is not published, and
  search does not find it. §3.5.1 says the sweep "lets search work through an embedding outage"; for these documents it
  does not. A refusing budget or an unset opt-out has no such effect: nothing is enqueued and the old job's age runs on.
  Whether the age should run on across replacements is the operator's question (D-M3.4a-1, GATE-G2).
- A call that times out after sending records orphaned spend (§5.11.2), so a long outage can end in a budget refusal.
- A `cancelled` job's document from a backfill file keeps `backfill_open` true, with its `voyage_day` exemption, until
  the file's `ingest_file` job is purged, as before.
- The check covers this clause's batches in one sweep. It does not count jobs already queued: an earlier sweep's that
  have not run, ingest's, or the orphan clause's a moment before. More can then be queued than the budget holds, and the
  stage refuses the excess, as for any queued job.
- **A large backlog takes minutes to enqueue, and nothing embeds meanwhile**, because the sweep runs in the one-place
  embed slot. On the build machine, under heavy load, 20,000 waiting documents took 43 s and 100,000 took 155 s (782
  jobs). Reading the whole backlog again for each batch was tried first and did not finish the second case in 200 s;
  hence decision 8's single read.

## Alternatives considered

- **A new job kind or an operator command.** Lost: the sweep already runs at the right cadence, and the backlog should
  not wait for a person.
- **Requeueing the finished job.** Lost: it would change the queue's state machine, and the job's payload may hold
  documents that no longer need a vector.
- **Enqueueing without the check.** Lost: see decision 6.
- **Waiting for the purge for every state but `dead`.** Lost: the operator decided otherwise. A document would wait up
  to about 8 days for its vector.

## Revisit trigger

- The operator answers D-M3.4a-1 (decision 9).
- An `embed` job can end `succeeded` again and again over a document that still needs a vector.
- An embedding-space switch (§5.3) comes to rely on `live` documents with no `space_id` being left alone.
- `jobs` grows past §3.8's revisit point (100,000 jobs a day); then index the payload lookup.
- A sweep over a real backlog holds the embed slot for longer than its 15-minute period; then cap the batches a sweep.

Superseded by ADR-060 (2026-12-22) in part, M3.4d: decision 9. The sweep's 6-hour age runs from the first job of the document's run (§3.5.1 as amended by Q-107), not from its newest job.
